"""元リポジトリ (kin-hasegawa/meteor-detect) 由来のファイル方式流星検出エンジン（v1.1 計測対応版）。

出典:
    リポジトリ名: meteor-detect
    作者: kin-hasegawa
    URL: https://github.com/kin-hasegawa/meteor-detect
    元ファイル: atomcam.py（ファイル方式 DetectMeteor 相当部分を抽出・移植）

ライセンス注意:
    元リポジトリには明示的な LICENSE ファイルが含まれていません。
    検出アルゴリズム（brightest / diff / detect / 露出単位フレーム処理 / 出力仕様）は
    元リポジトリに準拠し、GUI アプリ統合および v1.1 計測のために下記の変更を加えています。

元コード（atomcam.py）からの変更点一覧:
    1. RTSP / YouTube ライブ関連（AtomCam クラス、queue_streaming / dequeue_streaming、
       telnetlib、pafy / apafy）および cv2.imshow / cv2.waitKey、stderr dup2 (-s) を除外。
    2. フレーム読み込みを imutils.video.FileVideoStream から cv2.VideoCapture に置き換え。
       CAP_PROP_FRAME_COUNT で総フレーム数を取得し、進捗コールバックへ通知する。
    3. 日時解決をパス決め打ちのみに依存させず、コンストラクタ引数 base_datetime（任意）および
       is_atomcam_hierarchy（任意）を追加。
    4. 中断制御のため threading.Event 型の cancel_event（任意）を受け取り、
       フレーム組の境界で確認して安全停止し、try/finally で VideoCapture を確実に release() する。
    5. print の代わりに log_callback（任意）へ出力し、各検出イベントを構造化データ
       core.models.DetectionRecord として収集し、meteor(exposure, output) の戻り値を
       list[DetectionRecord] に変更。
    6. コンストラクタ引数一覧:
       DetectMeteor(
           file_path,
           mask=None,
           minLineLength=30,
           opencl=False,
           base_datetime=None,
           log_callback=None,
           progress_callback=None,
           cancel_event=None,
           is_atomcam_hierarchy=None,
       )
    7. マスク画像未指定時の自動マスクは、1920x1080 時に元座標 (1390,1010)-(1920,1080) を
       白 (255) で塗り、他解像度では解像度比で換算する。日本語パス対応のため
       fromfile / imdecode および imencode / tofile を使用。
    8. opencl=True 時、JPG/MP4 書き出し直前に UMat を numpy 配列へ戻す。
    9. OpenCV 5.x で HoughLinesP が空配列を返すケースに対応し、detect() で None へ正規化。
   10. [v1.1 追加] 検出ロジック（detect）の感度は一切変えず、検出が確定したチャンクに対してのみ
       後処理として「共線線分の統合＋diff_list 内の輝度重心追跡」を行い、
       start_px, end_px, appear_frame, disappear_frame, chunk_start_frame, fps,
       direction_known, duration_sec を推定して DetectionRecord へ記録する。
       計測処理でエラーが起きても検出結果自体は破棄せず返却する。
   11. [バッチA] diff() が前チャンク最終フレームを持ち越して全隣接遷移を差分に含め、
       減算方向を出現基準 (現 - 前) に統一した。旧挙動は diff_legacy() に残している
       （検出件数が変わるため比較検証用）。FPS は 1〜120 にクランプし、精密時刻は
       基準日時 + フレーム番号 / FPS で算出する。破損・途中 EOF の MP4 は警告ログを出す。
"""

from __future__ import annotations

import math
import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from ..models import DetectionRecord

# コールバック型定義
LogCallback = Callable[[str], None]
ProgressCallback = Callable[[int, int | None], None]

# 元実装の自動マスク基準解像度と右下タイムスタンプ領域座標
_BASE_MASK_WIDTH = 1920
_BASE_MASK_HEIGHT = 1080
_BASE_MASK_X1 = 1390
_BASE_MASK_Y1 = 1010
_BASE_MASK_X2 = 1920
_BASE_MASK_Y2 = 1080

# ATOM Cam 階層フォルダ判定用パターン (YYYYMMDD / HH / MM.mp4)
_RE_DATE_DIR = re.compile(r"^\d{8}$")
_RE_HOUR_DIR = re.compile(r"^\d{2}$")
_RE_MIN_STEM = re.compile(r"^\d{2}$")

# v1.1 線分統合・追跡用パラメータ
_MERGE_MAX_ANGLE_DEG = 12.0
_MERGE_MAX_PERP_PX = 16.0
_MERGE_MAX_AXIAL_GAP_PX = 80.0
_TRACK_CORRIDOR_HALF_WIDTH_PX = 12.0
_TRACK_MIN_DISPLACEMENT_PX = 3.0


@dataclass(slots=True)
class _TrackMeasurement:
    start_px: tuple[float, float] | None = None
    end_px: tuple[float, float] | None = None
    appear_frame: int | None = None
    disappear_frame: int | None = None
    direction_known: bool = False
    duration_sec: float | None = None


def brightest(img_list: list[np.ndarray | cv2.UMat]) -> np.ndarray | cv2.UMat:
    """比較明合成処理（元の atomcam.py の実装をそのまま維持）。"""
    output = img_list[0]
    for img in img_list[1:]:
        output = cv2.max(img, output)
    return output


FPS_MIN = 1.0
FPS_MAX = 120.0
FPS_FALLBACK = 15.0
# 想定総フレーム数に対し、これを下回る読み込みは「途中で終了」とみなす
_TRUNCATION_RATIO = 0.95


def normalize_fps(raw_fps: float) -> tuple[float, str | None]:
    """VideoCapture が返した FPS を 1〜120 に収め、(FPS, 警告文 or None) を返す。

    取得不能 (NaN / 0 以下) は ATOM Cam 標準の 15 を使う。それ以外は 1〜120 へクランプする。
    """
    try:
        value = float(raw_fps)
    except (TypeError, ValueError):
        value = float("nan")
    if not math.isfinite(value) or value <= 0.0:
        return FPS_FALLBACK, f"FPS を取得できなかったため {FPS_FALLBACK:g} fps として扱います (取得値: {raw_fps})"
    if value < FPS_MIN:
        return FPS_MIN, f"FPS が範囲外 ({value:g}) のため {FPS_MIN:g} fps に補正しました"
    if value > FPS_MAX:
        return FPS_MAX, f"FPS が範囲外 ({value:g}) のため {FPS_MAX:g} fps に補正しました"
    return value, None


def frame_to_offset_sec(frame_no: int, fps: float) -> float:
    """ファイル先頭からのフレーム番号を経過秒へ変換する（FPS から直接算出）。"""
    return float(frame_no) / float(fps)


def frame_to_datetime(base_datetime: datetime, frame_no: int, fps: float) -> datetime:
    """基準日時 (ファイル先頭の時刻) + フレーム番号 / FPS の精密時刻を返す。"""
    return base_datetime + timedelta(seconds=frame_to_offset_sec(frame_no, fps))


def check_truncated_read(
    read_frames: int, total_frames: int | None, fps: float
) -> str | None:
    """読み込めたフレーム数が想定より極端に少ない（破損・途中 EOF）場合の警告文を返す。"""
    if total_frames is None or total_frames <= 0:
        if read_frames <= 0:
            return "フレームを 1 枚も読み込めませんでした（ファイル破損の可能性）"
        return None
    missing = total_frames - read_frames
    if read_frames <= 0:
        return f"フレームを 1 枚も読み込めませんでした（想定 {total_frames} フレーム／ファイル破損の可能性）"
    if read_frames < total_frames * _TRUNCATION_RATIO and missing > fps:
        return (
            f"動画が途中で終了しました（読み込み {read_frames} / 想定 {total_frames} フレーム、"
            f"約 {missing / fps:.1f} 秒分が未処理）。ファイル破損・転送途中の可能性があります"
        )
    return None


def diff_legacy(
    img_list: list[np.ndarray | cv2.UMat],
    mask: np.ndarray | cv2.UMat | None,
) -> list[np.ndarray | cv2.UMat]:
    """【旧実装・比較検証専用】元の atomcam.py の差分処理（バッチA以前の挙動）。

    チャンク末尾の遷移を落とし (zip(img_list[:-2], img_list[1:]))、
    減算方向は「消滅側」(前フレーム - 次フレーム) だった。
    本番の検出では使用せず、検出件数の変化を比較するテスト・検証スクリプト用に残している。
    """
    diff_list: list[np.ndarray | cv2.UMat] = []
    for img1, img2 in zip(img_list[:-2], img_list[1:]):
        if mask is not None:
            img1 = cv2.bitwise_or(img1, mask)
            img2 = cv2.bitwise_or(img2, mask)
        diff_list.append(cv2.subtract(img1, img2))
    return diff_list


def diff(
    img_list: list[np.ndarray | cv2.UMat],
    mask: np.ndarray | cv2.UMat | None,
    prev_frame: np.ndarray | cv2.UMat | None = None,
) -> list[np.ndarray | cv2.UMat]:
    """画像リストから、隣接フレーム全遷移の差分画像リストを作成する。

    - prev_frame を渡すと「前チャンクの最終フレーム」を先頭へ連結して差分を取るため、
      チャンク境界の遷移 (前チャンク最終 → 今チャンク先頭) も欠落しない。
      prev_frame が None の場合 (ファイル先頭のチャンク) は img_list 内の遷移のみ。
    - 結果は len(frames) - 1 枚（frames = [prev_frame] + img_list）。diff_list[k] は
      frames[k] → frames[k+1] の遷移。
    - 減算方向は出現基準: cv2.subtract(現フレーム, 前フレーム)。
      新しく明るくなった画素（流星の現在位置）だけが残り、消えた側は 0 になる。

    黒地に白 (255) で塗られた mask 領域は bitwise_or によって両フレームとも 255 となり、
    subtract 後に 0（黒）となることで検出対象から除外される。
    """
    frames = list(img_list) if prev_frame is None else [prev_frame, *img_list]
    if len(frames) < 2:
        return []
    if mask is not None:
        frames = [cv2.bitwise_or(f, mask) for f in frames]
    return [cv2.subtract(curr, prev) for prev, curr in zip(frames[:-1], frames[1:])]


def detect(
    img: np.ndarray | cv2.UMat,
    min_length: int,
) -> np.ndarray | None:
    """画像上の線状のパターンを流星として検出する（元の検出感度をそのまま維持）。

    OpenCV 4.x では線なし時に None、OpenCV 5.x では空配列を返すため None へ正規化する。
    """
    blur_size = (5, 5)
    blur = cv2.GaussianBlur(img, blur_size, 0)
    canny = cv2.Canny(blur, 100, 200, 3)
    lines = cv2.HoughLinesP(
        canny,
        1,
        np.pi / 180,
        25,
        minLineLength=min_length,
        maxLineGap=5,
    )
    if isinstance(lines, cv2.UMat):
        lines = lines.get()
    if lines is None or len(lines) == 0:
        return None
    return lines


def _to_numpy(img: np.ndarray | cv2.UMat) -> np.ndarray:
    """cv2.UMat を通常の numpy.ndarray へ変換する（書き出し・計測互換用）。"""
    if isinstance(img, cv2.UMat):
        return img.get()
    return img


def _point_to_line_perp_distance(
    px: float,
    py: float,
    origin_x: float,
    origin_y: float,
    ux: float,
    uy: float,
) -> float:
    """点 (px, py) と、点 (origin_x, origin_y) を通る単位方向 (ux, uy) の直線との垂線距離。"""
    dx = px - origin_x
    dy = py - origin_y
    return abs(dx * uy - dy * ux)


def _merge_collinear_segments(
    lines: np.ndarray,
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float]] | None:
    """HoughLinesP の線分群からほぼ共線な線分を統合し、最長端点と主軸単位ベクトルを返す。

    Returns:
        (pt_a, pt_b, axis_unit) ただし pt_a -> pt_b が axis_unit の正方向。
        有効な線分が無い場合は None。
    """
    raw = np.asarray(lines, dtype=np.float64).reshape(-1, 4)
    segments: list[tuple[float, float, float, float, float, float, float]] = []
    for x1, y1, x2, y2 in raw:
        dx = float(x2 - x1)
        dy = float(y2 - y1)
        length = math.hypot(dx, dy)
        if length < 1.0:
            continue
        segments.append((float(x1), float(y1), float(x2), float(y2), length, dx / length, dy / length))

    if not segments:
        return None

    # 長い線分から順にクラスタの種にし、共線線分を統合して最大の総延長を持つクラスタを選ぶ
    segments.sort(key=lambda s: s[4], reverse=True)
    cos_threshold = math.cos(math.radians(_MERGE_MAX_ANGLE_DEG))
    used = [False] * len(segments)
    clusters: list[list[int]] = []

    for i in range(len(segments)):
        if used[i]:
            continue
        used[i] = True
        cluster = [i]
        x1, y1, x2, y2, _, ux, uy = segments[i]
        ox, oy = 0.5 * (x1 + x2), 0.5 * (y1 + y2)

        # クラスタに属する既存線分の軸範囲を更新しながら拡張
        changed = True
        while changed:
            changed = False
            proj_vals = []
            for idx in cluster:
                sx1, sy1, sx2, sy2, _, _, _ = segments[idx]
                proj_vals.append((sx1 - ox) * ux + (sy1 - oy) * uy)
                proj_vals.append((sx2 - ox) * ux + (sy2 - oy) * uy)
            c_min, c_max = min(proj_vals), max(proj_vals)

            for j in range(len(segments)):
                if used[j]:
                    continue
                tx1, ty1, tx2, ty2, _, tux, tuy = segments[j]
                if abs(ux * tux + uy * tuy) < cos_threshold:
                    continue
                perp1 = _point_to_line_perp_distance(tx1, ty1, ox, oy, ux, uy)
                perp2 = _point_to_line_perp_distance(tx2, ty2, ox, oy, ux, uy)
                if max(perp1, perp2) > _MERGE_MAX_PERP_PX:
                    continue

                p1 = (tx1 - ox) * ux + (ty1 - oy) * uy
                p2 = (tx2 - ox) * ux + (ty2 - oy) * uy
                t_min, t_max = min(p1, p2), max(p1, p2)
                axial_gap = max(0.0, max(c_min, t_min) - min(c_max, t_max))
                if axial_gap <= _MERGE_MAX_AXIAL_GAP_PX:
                    used[j] = True
                    cluster.append(j)
                    changed = True

        clusters.append(cluster)

    # 最も長い総合スパン（総線分長優先）となるクラスタを採用する
    best_cluster = max(clusters, key=lambda cl: sum(segments[idx][4] for idx in cl))

    pts: list[tuple[float, float]] = []
    weights: list[float] = []
    for idx in best_cluster:
        sx1, sy1, sx2, sy2, length, _, _ = segments[idx]
        pts.append((sx1, sy1))
        pts.append((sx2, sy2))
        weights.append(length)
        weights.append(length)

    pts_arr = np.asarray(pts, dtype=np.float64)
    w_arr = np.asarray(weights, dtype=np.float64)
    w_sum = float(np.sum(w_arr))
    mean_pt = np.sum(pts_arr * w_arr[:, None], axis=0) / w_sum

    centered = pts_arr - mean_pt
    cov = (centered * w_arr[:, None]).T @ centered
    eigvals, eigvecs = np.linalg.eigh(cov)
    axis = eigvecs[:, int(np.argmax(eigvals))]
    axis_norm = float(np.hypot(axis[0], axis[1]))
    if axis_norm < 1e-12:
        return None
    ux = float(axis[0] / axis_norm)
    uy = float(axis[1] / axis_norm)

    projs = centered[:, 0] * ux + centered[:, 1] * uy
    s_min = float(np.min(projs))
    s_max = float(np.max(projs))

    pt_a = (float(mean_pt[0] + s_min * ux), float(mean_pt[1] + s_min * uy))
    pt_b = (float(mean_pt[0] + s_max * ux), float(mean_pt[1] + s_max * uy))
    return pt_a, pt_b, (ux, uy)


def _measure_track_and_timing(
    lines: np.ndarray,
    diff_list: list[np.ndarray | cv2.UMat],
    chunk_start_frame: int,
    fps: float,
    frame_width: int,
    frame_height: int,
    diff_frame_offset: int = 0,
) -> _TrackMeasurement:
    """検出確定チャンクの線分統合・差分フレーム追跡により端点と出現/消滅フレームを求める。

    diff_frame_offset: diff_list[0] の「現フレーム」(出現基準の差分で光点が現れる側) の
    グローバルフレーム番号 = chunk_start_frame + diff_frame_offset。
    前チャンク最終フレームを持ち越した場合は 0、ファイル先頭チャンクのように持ち越しが
    無い場合は 1（diff_list[0] が frames[0]→frames[1] の遷移のため）。
    """
    merged = _merge_collinear_segments(lines)
    if merged is None:
        return _TrackMeasurement()

    pt_a, pt_b, (ux, uy) = merged
    track_len = math.hypot(pt_b[0] - pt_a[0], pt_b[1] - pt_a[1])

    # diff_list が無い場合は端点のみ埋め、向きは不定とする
    if not diff_list or frame_width <= 0 or frame_height <= 0:
        return _TrackMeasurement(
            start_px=pt_a,
            end_px=pt_b,
            direction_known=False,
        )

    pad = int(math.ceil(_TRACK_CORRIDOR_HALF_WIDTH_PX)) + 4
    x0 = max(0, int(math.floor(min(pt_a[0], pt_b[0]))) - pad)
    y0 = max(0, int(math.floor(min(pt_a[1], pt_b[1]))) - pad)
    x1 = min(frame_width, int(math.ceil(max(pt_a[0], pt_b[0]))) + pad + 1)
    y1 = min(frame_height, int(math.ceil(max(pt_a[1], pt_b[1]))) + pad + 1)

    if x1 <= x0 or y1 <= y0:
        return _TrackMeasurement(start_px=pt_a, end_px=pt_b, direction_known=False)

    # ROI 内の各ピクセルについて、pt_a 基準の軸方向射影 s と垂線距離を計算する
    xs = np.arange(x0, x1, dtype=np.float64)[None, :]
    ys = np.arange(y0, y1, dtype=np.float64)[:, None]
    dx = xs - pt_a[0]
    dy = ys - pt_a[1]
    s_grid = dx * ux + dy * uy
    perp_grid = np.abs(dx * uy - dy * ux)

    corridor_mask = (
        (perp_grid <= _TRACK_CORRIDOR_HALF_WIDTH_PX)
        & (s_grid >= -_TRACK_CORRIDOR_HALF_WIDTH_PX)
        & (s_grid <= track_len + _TRACK_CORRIDOR_HALF_WIDTH_PX)
    )
    if not np.any(corridor_mask):
        return _TrackMeasurement(start_px=pt_a, end_px=pt_b, direction_known=False)

    s_corridor = s_grid[corridor_mask]
    roi_intensities: list[np.ndarray] = []
    global_max = 0.0

    for d_frame in diff_list:
        d_np = _to_numpy(d_frame)
        roi = d_np[y0:y1, x0:x1]
        if roi.ndim == 3:
            intensity = np.max(roi, axis=2).astype(np.float64)
        else:
            intensity = roi.astype(np.float64)
        vals = intensity[corridor_mask]
        roi_intensities.append(vals)
        if vals.size > 0:
            f_max = float(np.max(vals))
            if f_max > global_max:
                global_max = f_max

    if global_max < 15.0:
        return _TrackMeasurement(start_px=pt_a, end_px=pt_b, direction_known=False)

    active_thresh = max(18.0, 0.20 * global_max)
    active_samples: list[tuple[int, float, float]] = []

    for k, vals in enumerate(roi_intensities):
        weights = vals - active_thresh
        pos_mask = weights > 0.0
        if int(np.count_nonzero(pos_mask)) < 2:
            continue
        w_pos = weights[pos_mask]
        w_sum = float(np.sum(w_pos))
        if w_sum <= 0.0:
            continue
        s_centroid = float(np.sum(s_corridor[pos_mask] * w_pos) / w_sum)
        active_samples.append((k, s_centroid, w_sum))

    if not active_samples:
        return _TrackMeasurement(start_px=pt_a, end_px=pt_b, direction_known=False)

    k_first = active_samples[0][0]
    k_last = active_samples[-1][0]
    # 出現基準の差分 diff_list[k] は「現フレームで新たに明るくなった画素」を示す。
    # 現フレーム番号 = chunk_start_frame + diff_frame_offset + k。
    # 出現は k_first の現フレーム、消滅は最後の活性フレームの次 (k_last + 1) とする
    first_cur_frame = chunk_start_frame + diff_frame_offset
    appear_frame = first_cur_frame + k_first
    disappear_frame = first_cur_frame + k_last + 1
    duration_sec = round((disappear_frame - appear_frame) / fps, 3) if fps > 0 else None

    if len(active_samples) < 2 or k_last <= k_first:
        return _TrackMeasurement(
            start_px=pt_a,
            end_px=pt_b,
            appear_frame=appear_frame,
            disappear_frame=disappear_frame,
            direction_known=False,
            duration_sec=duration_sec,
        )

    ks = np.asarray([sample[0] for sample in active_samples], dtype=np.float64)
    ss = np.asarray([sample[1] for sample in active_samples], dtype=np.float64)
    ws = np.asarray([sample[2] for sample in active_samples], dtype=np.float64)

    w_tot = float(np.sum(ws))
    k_mean = float(np.sum(ws * ks) / w_tot)
    s_mean = float(np.sum(ws * ss) / w_tot)
    denom = float(np.sum(ws * (ks - k_mean) ** 2))
    if denom <= 1e-9:
        return _TrackMeasurement(
            start_px=pt_a,
            end_px=pt_b,
            appear_frame=appear_frame,
            disappear_frame=disappear_frame,
            direction_known=False,
            duration_sec=duration_sec,
        )

    slope = float(np.sum(ws * (ks - k_mean) * (ss - s_mean)) / denom)
    displacement = slope * float(k_last - k_first)
    min_required = max(_TRACK_MIN_DISPLACEMENT_PX, 0.05 * track_len)

    if abs(displacement) < min_required:
        return _TrackMeasurement(
            start_px=pt_a,
            end_px=pt_b,
            appear_frame=appear_frame,
            disappear_frame=disappear_frame,
            direction_known=False,
            duration_sec=duration_sec,
        )

    if displacement > 0.0:
        # 時間経過とともに +axis 方向へ移動 → pt_a が始点、pt_b が終点
        start_px, end_px = pt_a, pt_b
    else:
        # 時間経過とともに -axis 方向へ移動 → pt_b が始点、pt_a が終点
        start_px, end_px = pt_b, pt_a

    return _TrackMeasurement(
        start_px=start_px,
        end_px=end_px,
        appear_frame=appear_frame,
        disappear_frame=disappear_frame,
        direction_known=True,
        duration_sec=duration_sec,
    )


def parse_atomcam_datetime_from_path(file_path: str | Path) -> datetime | None:
    """ATOM Cam 形式のパス (YYYYMMDD/HH/MM.mp4) から開始日時を解釈する。

    解釈できない場合は None を返す。
    """
    path = Path(file_path)
    if len(path.parts) < 3:
        return None
    date_part = path.parent.parent.name
    hour_part = path.parent.name
    min_part = path.stem

    if not (
        _RE_DATE_DIR.match(date_part)
        and _RE_HOUR_DIR.match(hour_part)
        and _RE_MIN_STEM.match(min_part)
    ):
        return None

    try:
        return datetime.strptime(f"{date_part}{hour_part}{min_part}", "%Y%m%d%H%M")
    except ValueError:
        return None


def build_auto_mask(width: int, height: int) -> np.ndarray:
    """自動マスク画像（黒地に白(255)=除外領域）を生成する。

    1920x1080 の場合は元コード通り (1390,1010)-(1920,1080) を白く塗る。
    それ以外の解像度の場合は 1920x1080 に対する解像度比で座標を換算して塗る。
    """
    mask = np.zeros((height, width, 3), dtype=np.uint8)
    if width == _BASE_MASK_WIDTH and height == _BASE_MASK_HEIGHT:
        x1, y1, x2, y2 = _BASE_MASK_X1, _BASE_MASK_Y1, _BASE_MASK_X2, _BASE_MASK_Y2
    else:
        # 1920x1080 以外の解像度では、元座標 (1390,1010)-(1920,1080) を解像度比で換算する
        scale_x = width / _BASE_MASK_WIDTH
        scale_y = height / _BASE_MASK_HEIGHT
        x1 = max(0, min(width, int(round(_BASE_MASK_X1 * scale_x))))
        y1 = max(0, min(height, int(round(_BASE_MASK_Y1 * scale_y))))
        x2 = max(0, min(width, int(round(_BASE_MASK_X2 * scale_x))))
        y2 = max(0, min(height, int(round(_BASE_MASK_Y2 * scale_y))))

    cv2.rectangle(mask, (x1, y1), (x2, y2), (255, 255, 255), -1)
    return mask


def binarize_mask(mask_img: np.ndarray) -> np.ndarray:
    """マスク画像を {0, 255} の 3ch 画像へ二値化する。

    JPG 保存などで中間調 (1〜254) が混じったマスクでも、bitwise_or / subtract による
    除外が「完全に 255 の領域のみ」になるよう、グレースケール化して 127 を閾値に分ける。
    """
    if mask_img.ndim == 3:
        gray = cv2.cvtColor(mask_img, cv2.COLOR_BGR2GRAY)
    else:
        gray = mask_img
    _, binary = cv2.threshold(gray, 127, 255, cv2.THRESH_BINARY)
    return cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)


def unique_output_stem(output_dir: Path, stem: str) -> str:
    """出力先に同名の JPG / movie-*.mp4 が既にある場合、連番サフィックス (_2, _3, …) を付ける。

    既存ファイルが無ければ stem をそのまま返すため、初回出力の命名は従来と同一。
    """
    def _taken(name: str) -> bool:
        return (output_dir / f"{name}.jpg").exists() or (output_dir / f"movie-{name}.mp4").exists()

    if not _taken(stem):
        return stem
    n = 2
    while _taken(f"{stem}_{n}"):
        n += 1
    return f"{stem}_{n}"


class DetectMeteor:
    """ATOM Cam MP4 動画ファイルおよび単体 MP4 からの流星検出クラス。"""

    def __init__(
        self,
        file_path: str | Path,
        mask: str | Path | None = None,
        minLineLength: int = 30,
        opencl: bool = False,
        base_datetime: datetime | None = None,
        log_callback: LogCallback | None = None,
        progress_callback: ProgressCallback | None = None,
        cancel_event: threading.Event | None = None,
        is_atomcam_hierarchy: bool | None = None,
    ) -> None:
        self.file_path = Path(file_path)
        self.mask_path = Path(mask) if mask is not None and str(mask).strip() else None
        self.min_length = max(1, int(minLineLength))
        self.opencl = bool(opencl)
        self.log_callback = log_callback
        self.progress_callback = progress_callback
        self.cancel_event = cancel_event

        # OpenCL の有効化設定（元の --opencl 指定に対応）
        if self.opencl:
            try:
                if cv2.ocl.haveOpenCL():
                    cv2.ocl.setUseOpenCL(True)
                else:
                    self._log("OpenCL デバイスが利用できないため CPU 処理で続行します。")
                    self.opencl = False
            except cv2.error as exc:
                self._log(f"OpenCL 初期化に失敗したため CPU 処理で続行します: {exc}")
                self.opencl = False
        else:
            try:
                cv2.ocl.setUseOpenCL(False)
            except cv2.error:
                pass

        # 変更点: imutils.video.FileVideoStream ではなく cv2.VideoCapture を使用
        self.capture: cv2.VideoCapture | None = cv2.VideoCapture(str(self.file_path))
        self.is_opened = bool(self.capture is not None and self.capture.isOpened())
        if not self.is_opened:
            self._log(f"エラー: 動画ファイルを開けませんでした: {self.file_path}")
            if self.capture is not None:
                self.capture.release()
                self.capture = None
            self.WIDTH = 0
            self.HEIGHT = 0
            self.FPS = 15.0
            self.total_frames: int | None = None
            self.mask: np.ndarray | cv2.UMat | None = None
            self._datetime_mode = "unknown"
            self.base_datetime: datetime | None = None
            return

        self.WIDTH = int(self.capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.HEIGHT = int(self.capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        if self.WIDTH <= 0 or self.HEIGHT <= 0:
            # 破損ファイル等でサイズが取得できない場合はマスク生成・書き出しが不可能なため中止
            self._log(
                f"エラー: 動画の解像度を取得できませんでした（破損の可能性）: {self.file_path.name}"
            )
            self.capture.release()
            self.capture = None
            self.is_opened = False
            self.FPS = FPS_FALLBACK
            self.total_frames = None
            self.mask = None
            self._datetime_mode = "unknown"
            self.base_datetime = None
            return

        raw_fps = float(self.capture.get(cv2.CAP_PROP_FPS))
        # FPS は 1〜120 にクランプ（取得不能 = 0 / NaN は元実装どおり 15 fps）
        self.FPS, fps_warning = normalize_fps(raw_fps)
        if fps_warning is not None:
            self._log(f"警告: {fps_warning}: {self.file_path.name}")

        raw_frame_count = int(self.capture.get(cv2.CAP_PROP_FRAME_COUNT))
        self.total_frames = raw_frame_count if raw_frame_count > 0 else None

        # 日時解決の分岐判定（コード上でどの分岐に入ったか明示）
        parsed_atomcam_dt = parse_atomcam_datetime_from_path(self.file_path)
        if base_datetime is not None:
            self.base_datetime = base_datetime
            if is_atomcam_hierarchy is True or (
                is_atomcam_hierarchy is None and parsed_atomcam_dt is not None
            ):
                # 分岐 1: ATOM Cam 階層で base_datetime が明示的に渡された場合（元互換の命名）
                self._datetime_mode = "atomcam"
            else:
                # 分岐 2: 単体 MP4 で base_datetime（更新時刻等）が渡された場合（日時繰り上げ＋YYYYMMDDHHMMSS）
                self._datetime_mode = "single_rollover"
        else:
            if parsed_atomcam_dt is not None:
                # 分岐 3: base_datetime 未指定だが ATOM Cam 階層パスから解釈できた場合（元互換）
                self.base_datetime = parsed_atomcam_dt
                self._datetime_mode = "atomcam"
            else:
                # 分岐 4: base_datetime 未指定かつ ATOM Cam 階層解釈も不可（現在時刻は使わず日時不明・連番命名）
                self.base_datetime = None
                self._datetime_mode = "unknown"
                self._log(
                    f"情報: ファイルパスから観測日時を解釈できないため「日時不明」として連番ファイル名で出力します: {self.file_path.name}"
                )

        # マスク画像の構築
        mask_np = self._load_or_build_mask()
        self.mask = cv2.UMat(mask_np) if self.opencl else mask_np

    def _log(self, message: str) -> None:
        if self.log_callback is not None:
            self.log_callback(message)
        else:
            print(message)

    def _report_progress(self, read_frames: int) -> None:
        if self.progress_callback is not None:
            self.progress_callback(read_frames, self.total_frames)

    def _load_or_build_mask(self) -> np.ndarray:
        """マスク画像を読み込むか、未指定時は自動マスクを生成する。

        黒地に白 (255) で塗られた領域が検出から除外される。
        """
        if self.mask_path is not None:
            try:
                # Windows 日本語・空白含むパス対策: cv2.imread ではなく fromfile + imdecode を使用
                raw_bytes = np.fromfile(str(self.mask_path), dtype=np.uint8)
                loaded = cv2.imdecode(raw_bytes, cv2.IMREAD_COLOR)
                if loaded is None:
                    raise ValueError("画像のデコード結果が None です。")
                if loaded.shape[1] != self.WIDTH or loaded.shape[0] != self.HEIGHT:
                    self._log(
                        f"情報: マスク画像サイズ ({loaded.shape[1]}x{loaded.shape[0]}) を動画サイズ "
                        f"({self.WIDTH}x{self.HEIGHT}) にリサイズして適用します。"
                    )
                    loaded = cv2.resize(
                        loaded,
                        (self.WIDTH, self.HEIGHT),
                        interpolation=cv2.INTER_NEAREST,
                    )
                return binarize_mask(loaded)
            except Exception as exc:
                self._log(
                    f"警告: マスク画像の読み込みに失敗したため自動マスクへフォールバックします "
                    f"({self.mask_path}): {exc}"
                )

        return build_auto_mask(self.WIDTH, self.HEIGHT)

    def _build_output_timestamp_and_stem(
        self,
        elapsed_sec: int,
        output_dir: Path,
        unknown_seq_counter: list[int],
    ) -> tuple[datetime, str, str]:
        """検出時刻 (datetime)、ログ表示用時刻文字列、出力ファイル名 stem を組み立てる。"""
        if self._datetime_mode == "atomcam" and self.base_datetime is not None:
            # ATOM Cam 階層モード:
            # 出力ファイル名は元ツールとの互換を優先し、日付(YYYYMMDD)+時(HH)+分(MM)+経過秒(SS) とする。
            # DetectionRecord 用の datetime オブジェクト自体は有効な日時へ繰り上げる。
            detected_dt = self.base_datetime + timedelta(seconds=elapsed_sec)
            stem = (
                f"{self.base_datetime.strftime('%Y%m%d%H%M')}"
                f"{elapsed_sec:02d}"
            )
            obs_time_str = detected_dt.strftime("%Y/%m/%d %H:%M:%S")
            return detected_dt, obs_time_str, unique_output_stem(output_dir, stem)

        if self._datetime_mode == "single_rollover" and self.base_datetime is not None:
            # 単体 MP4 モード:
            # 基準時刻 + 経過秒数で分・時・日を正しく繰り上げ、YYYYMMDDHHMMSS 形式で命名する。
            detected_dt = self.base_datetime + timedelta(seconds=elapsed_sec)
            stem = detected_dt.strftime("%Y%m%d%H%M%S")
            obs_time_str = detected_dt.strftime("%Y/%m/%d %H:%M:%S")
            return detected_dt, obs_time_str, unique_output_stem(output_dir, stem)

        # 日時不明モード:
        # 現在時刻は使用せず、出力先フォルダ内の既存ファイルと衝突しない連番を使用する。
        while True:
            unknown_seq_counter[0] += 1
            stem = f"unknown_{unknown_seq_counter[0]:04d}"
            jpg_candidate = output_dir / f"{stem}.jpg"
            mp4_candidate = output_dir / f"movie-{stem}.mp4"
            if not jpg_candidate.exists() and not mp4_candidate.exists():
                break
        # DetectionRecord.detected_at は datetime 型必須のため、基準日(1970-01-01)+経過秒を格納
        fallback_dt = datetime(1970, 1, 1) + timedelta(seconds=elapsed_sec)
        obs_time_str = f"日時不明 (+{elapsed_sec:02d}s)"
        return fallback_dt, obs_time_str, stem

    def save_movie(
        self,
        img_list: list[np.ndarray | cv2.UMat],
        movie_path: Path,
    ) -> bool:
        """検出フレーム列を mp4v 形式で切り出し動画として保存する。"""
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(
            str(movie_path),
            fourcc,
            self.FPS,
            (self.WIDTH, self.HEIGHT),
        )
        if not writer.isOpened():
            self._log(f"警告: 切り出し動画の書き出し先を開けませんでした: {movie_path}")
            writer.release()
            return False

        try:
            for frame in img_list:
                # 変更点: OpenCL 有効時は UMat を必ず numpy 配列に戻してから書き出す
                writer.write(_to_numpy(frame))
        finally:
            writer.release()
        return True

    def save_jpg(
        self,
        composite_img: np.ndarray | cv2.UMat,
        jpg_path: Path,
    ) -> bool:
        """比較明合成画像を JPG として保存する（日本語パス対応）。"""
        # 変更点: OpenCL 有効時は UMat を必ず numpy 配列に戻してから書き出す
        img_np = _to_numpy(composite_img)
        ok, encoded = cv2.imencode(".jpg", img_np)
        if not ok:
            self._log(f"警告: JPG エンコードに失敗しました: {jpg_path}")
            return False
        try:
            encoded.tofile(str(jpg_path))
            return True
        except OSError as exc:
            self._log(f"警告: JPG の保存に失敗しました ({jpg_path}): {exc}")
            return False

    def release(self) -> None:
        """VideoCapture リソースを安全に解放する。"""
        if self.capture is not None:
            try:
                self.capture.release()
            finally:
                self.capture = None
        self.is_opened = False

    def meteor(
        self,
        exposure: int = 1,
        output: str | Path = ".",
    ) -> list[DetectionRecord]:
        """動画ファイルを露出秒数ごとに走査し、流星候補を検出・保存して DetectionRecord の一覧を返す。

        変更点: 元の meteor(exposure, output) は戻り値なし (None) だったが、
        GUI・CSV 出力連携のため list[DetectionRecord] を返すよう変更している。
        """
        records: list[DetectionRecord] = []
        if not self.is_opened or self.capture is None or self.mask is None:
            return records

        exposure_sec = max(1, int(exposure))
        output_dir = Path(output)
        output_dir.mkdir(parents=True, exist_ok=True)

        num_frames = int(self.FPS * exposure_sec)
        if num_frames < 3:
            num_frames = 3

        read_frames = 0
        chunk_count = 0
        unknown_seq_counter = [0]
        # 前チャンクの最終フレーム（チャンク境界の遷移を差分に含めるための持ち越し）
        prev_tail: np.ndarray | cv2.UMat | None = None

        self._report_progress(0)

        try:
            while True:
                # 中断対応: フレーム組の境界でキャンセルフラグを確認する
                if self.cancel_event is not None and self.cancel_event.is_set():
                    self._log(f"処理を安全に中断しました: {self.file_path.name}")
                    break

                chunk_start_frame = read_frames
                img_list: list[np.ndarray | cv2.UMat] = []
                reached_eof = False

                for _ in range(num_frames):
                    ret, frame = self.capture.read()
                    if not ret or frame is None:
                        reached_eof = True
                        break
                    read_frames += 1
                    if self.opencl:
                        img_list.append(cv2.UMat(frame))
                    else:
                        img_list.append(frame)

                self._report_progress(read_frames)

                # 持ち越しフレームがあれば len(img_list) 枚で len(img_list) 本の遷移、
                # 無ければ len(img_list) - 1 本。遷移が 1 本以上あれば差分検出を行う
                carried_tail = prev_tail
                if img_list:
                    prev_tail = img_list[-1]
                if img_list:
                    diff_list = diff(img_list, self.mask, carried_tail)
                    diff_frame_offset = 0 if carried_tail is not None else 1
                    if diff_list:
                        diff_img = brightest(diff_list)
                        detected = detect(diff_img, self.min_length)
                        if detected is not None:
                            # 元の 1 始まり count と一致させるため (chunk_count + 1) * exposure を使用
                            elapsed_sec = (chunk_count + 1) * exposure_sec
                            detected_dt, obs_time_str, stem = (
                                self._build_output_timestamp_and_stem(
                                    elapsed_sec=elapsed_sec,
                                    output_dir=output_dir,
                                    unknown_seq_counter=unknown_seq_counter,
                                )
                            )
                            # 元のログ文言をそのまま出力する
                            self._log(f"{obs_time_str} A possible meteor was detected.")

                            jpg_path = output_dir / f"{stem}.jpg"
                            mp4_path = output_dir / f"movie-{stem}.mp4"

                            composite_img = brightest(img_list)
                            jpg_saved = self.save_jpg(composite_img, jpg_path)
                            self.save_movie(img_list, mp4_path)

                            # v1.1 後処理計測: 失敗しても検出そのものは成功として記録を残す
                            measurement = _TrackMeasurement()
                            try:
                                measurement = _measure_track_and_timing(
                                    lines=detected,
                                    diff_list=diff_list,
                                    chunk_start_frame=chunk_start_frame,
                                    fps=self.FPS,
                                    frame_width=self.WIDTH,
                                    frame_height=self.HEIGHT,
                                    diff_frame_offset=diff_frame_offset,
                                )
                            except Exception as exc:
                                self._log(f"警告: 光跡・フレーム計測に失敗しました（検出記録は保持）: {exc}")

                            # 計測完了後はこのチャンクの diff_list を即時解放する
                            del diff_list

                            if jpg_saved:
                                records.append(
                                    DetectionRecord(
                                        detected_at=detected_dt,
                                        source_mp4=self.file_path,
                                        output_jpg=jpg_path,
                                        output_mp4=mp4_path,
                                        start_px=measurement.start_px,
                                        end_px=measurement.end_px,
                                        appear_frame=measurement.appear_frame,
                                        disappear_frame=measurement.disappear_frame,
                                        chunk_start_frame=chunk_start_frame,
                                        fps=self.FPS,
                                        direction_known=measurement.direction_known,
                                        duration_sec=measurement.duration_sec,
                                        frame_width=self.WIDTH,
                                        frame_height=self.HEIGHT,
                                    )
                                )
                    else:
                        del diff_list

                chunk_count += 1

                if reached_eof:
                    break

            cancelled = self.cancel_event is not None and self.cancel_event.is_set()
            if not cancelled:
                truncated_msg = check_truncated_read(
                    read_frames, self.total_frames, self.FPS
                )
                if truncated_msg is not None:
                    self._log(f"警告: {truncated_msg}: {self.file_path.name}")
        finally:
            self.release()

        return records
