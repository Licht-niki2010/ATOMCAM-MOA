"""GUI / ワーカー設定と DetectMeteor 検出エンジンを接続するアダプタモジュール。

進捗コールバックおよび通知コールバックの契約（ステップ6 worker / ステップ9 progress_panel が準拠）:
    - log_callback(message: str) -> None
        エンジンおよびアダプタからのログ1行を受け取る。
    - file_progress_callback(current_index: int, total_files: int, item: VideoTaskItem) -> None
        ファイル単位の進捗通知。1本目の開始時に (1, total_files, item) が呼ばれる。
        全体プログレスバーの更新および処理中ファイル名表示に使用する。
    - frame_progress_callback(read_frames: int, total_frames: int | None) -> None
        現在処理中ファイル内部のフレーム単位進捗通知（概算）。
        total_frames が None（取得不可）の場合は不確定進捗として扱う。
    - record_callback(record: DetectionRecord) -> None
        1ファイル分の処理が完了し検出結果が得られた際、1件ずつ即座に通知する。
    - cancel_event: threading.Event | None
        セットされている場合はファイル境界およびエンジン内部のフレーム組境界で安全停止する。

元の不具合への対策:
    元の atomcam.py の 1時間一括処理ループでは min_length / exposure / opencl が
    DetectMeteor へ渡されていなかったが、本アダプタでは全ファイルで必ず
    minLineLength / exposure / opencl / mask / base_datetime / is_atomcam_hierarchy
    を明示的に渡す。

v1.1 拡張:
    run_detection に任意キーワード引数 calibration_model / max_perp_deg を追加し、
    較正モデルが渡された場合のみ、検出後の各 DetectionRecord に対して
    天球座標（始点・終点 RA/Dec）、角速度、および流星群推定（direction_known=True のみ）
    を後処理で付与する。calibration_model=None の場合は v1 と完全に同一の挙動となる。
"""

from __future__ import annotations

import math
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

import numpy as np

from astro.astro_coords import CalibrationModel, angular_distance_deg, to_utc
from astro.shower_matcher import match_meteor_shower

from .models import (
    DetectionConfig,
    DetectionRecord,
    MaskMode,
    SourceKind,
    VideoTaskItem,
)
from .vendor_meteor.atomcam_engine import DetectMeteor, build_auto_mask, frame_to_datetime

LogCallback = Callable[[str], None]
FileProgressCallback = Callable[[int, int, VideoTaskItem], None]
FrameProgressCallback = Callable[[int, int | None], None]
RecordCallback = Callable[[DetectionRecord], None]


def get_auto_mask_preview_image(width: int = 1920, height: int = 1080) -> np.ndarray:
    """自動マスク（黒地に白(255)で塗られた領域＝検出から除外）のプレビュー用画像を返す。"""
    return build_auto_mask(width=width, height=height)


def _resolve_mask_path(
    config: DetectionConfig,
    log: LogCallback,
) -> Path | None:
    """設定に応じたマスク画像パスを解決する。自動マスク時は None を返す。"""
    if config.mask_mode != MaskMode.CUSTOM:
        return None

    if config.custom_mask_path is None:
        log("情報: カスタムマスクが未選択のため、自動マスク（右下タイムスタンプ除外）を使用します。")
        return None

    if not config.custom_mask_path.exists() or not config.custom_mask_path.is_file():
        log(
            f"警告: カスタムマスク画像が見つからないため自動マスクを使用します: "
            f"{config.custom_mask_path}"
        )
        return None

    return config.custom_mask_path


def _is_unknown_datetime(detected_at: object) -> bool:
    """日時不明モード（1970年代フォールバック日時）のレコードかを判定する。"""
    year = getattr(detected_at, "year", None)
    if year is None:
        return True
    return 1970 <= int(year) < 1980


def _apply_celestial_postprocess(
    rec: DetectionRecord,
    calibration_model: CalibrationModel,
    max_perp_deg: float,
    log: LogCallback,
) -> None:
    """較正モデルを用いて単一レコードの天球座標・角速度・流星群推定を付与する。"""
    if _is_unknown_datetime(rec.detected_at):
        log(
            f"情報: 撮影日時が不明（1970年代）のため天球座標・流星群判定をスキップします "
            f"({rec.output_jpg.name})"
        )
        return
    if rec.start_px is None or rec.end_px is None:
        return
    try:
        # record.detected_at は現地時刻（naive datetime）のため、
        # 必ず観測地の timezone_offset_hours を使って tz-aware な UTC へ変換する。
        obs_dt_utc = to_utc(
            rec.detected_at,
            calibration_model.site.timezone_offset_hours,
        )

        # 較正画像と動画の解像度が異なる場合は、動画座標を較正画像の座標系へ比率換算する
        frame_size = (
            (rec.frame_width, rec.frame_height)
            if rec.frame_width and rec.frame_height
            else None
        )
        start_ra, start_dec = calibration_model.pixel_to_radec(
            rec.start_px[0],
            rec.start_px[1],
            obs_dt_utc,
            frame_size,
        )
        end_ra, end_dec = calibration_model.pixel_to_radec(
            rec.end_px[0],
            rec.end_px[1],
            obs_dt_utc,
            frame_size,
        )

        rec.start_radec = (float(start_ra), float(start_dec))
        rec.end_radec = (float(end_ra), float(end_dec))
        if rec.duration_sec is not None and rec.duration_sec > 0.0:
            angular_length_deg = angular_distance_deg(
                rec.start_radec[0],
                rec.start_radec[1],
                rec.end_radec[0],
                rec.end_radec[1],
            )
            rec.track_length_deg = float(angular_length_deg)  # v1.2
            rec.angular_speed_deg_s = float(angular_length_deg / rec.duration_sec)
        if rec.direction_known:
            match_result = match_meteor_shower(
                rec.start_radec[0],
                rec.start_radec[1],
                rec.end_radec[0],
                rec.end_radec[1],
                obs_dt_utc,
                max_perp_deg=max_perp_deg,
            )
            if match_result.is_sporadic:
                rec.shower_code = "SPO"
                rec.shower_name = match_result.summary_text
                rec.shower_perp_deg = None
            else:
                rec.shower_code = match_result.shower_code
                rec.shower_name = match_result.summary_text
                rec.shower_perp_deg = (
                    float(match_result.perp_distance_deg)
                    if match_result.perp_distance_deg is not None
                    else None
                )
    except Exception as exc:
        log(
            f"警告: 天球処理中に例外が発生したため該当レコードの天球情報をスキップしました "
            f"({rec.output_jpg.name}): {exc}"
        )


def _log_resolution_mismatch(
    calibration_model: CalibrationModel,
    rec: DetectionRecord,
    log: LogCallback,
) -> None:
    """較正画像と動画の解像度が異なる場合に、比率換算する旨（縦横比が違えば警告）をログへ出す。"""
    fw, fh = rec.frame_width, rec.frame_height
    cw, ch = calibration_model.image_width, calibration_model.image_height
    if not fw or not fh or (fw == cw and fh == ch):
        return
    log(
        f"情報: 較正画像 ({cw}x{ch}) と動画 ({fw}x{fh}) の解像度が異なるため、"
        f"座標を比率換算して天球座標へ変換します"
    )
    if abs((fw / fh) - (cw / ch)) / (cw / ch) > 0.01:
        log(
            "警告: 較正画像と動画の縦横比が異なります。単純な比率換算では誤差が大きくなる"
            "可能性があるため、同じ縦横比の画像で較正し直すことを推奨します"
        )


def _apply_precise_timing(
    rec: DetectionRecord, base_datetime: datetime | None
) -> None:
    """v1.2: 出現・消失フレームと FPS から秒以下の精密時刻を算出する。

    appear_frame / disappear_frame はファイル先頭からの絶対フレーム番号なので、
    精密時刻は「ファイル先頭の基準日時 + フレーム番号 / FPS」で直接算出する
    （検出時刻 detected_at やチャンク長の名目値には依存しない）。
    基準日時が無い（日時不明モード）場合は算出しない。
    """
    if (
        base_datetime is None
        or rec.appear_frame is None
        or rec.disappear_frame is None
        or rec.fps is None
        or rec.fps <= 0
    ):
        return
    rec.appeared_at = frame_to_datetime(base_datetime, rec.appear_frame, rec.fps)
    rec.disappeared_at = frame_to_datetime(base_datetime, rec.disappear_frame, rec.fps)


def _track_angle_deg(a: DetectionRecord, b: DetectionRecord) -> float:
    """2本の軌跡ベクトルのなす角（0〜90°、向きは不問）を返す。"""
    ax, ay = a.end_px[0] - a.start_px[0], a.end_px[1] - a.start_px[1]
    bx, by = b.end_px[0] - b.start_px[0], b.end_px[1] - b.start_px[1]
    la = math.hypot(ax, ay)
    lb = math.hypot(bx, by)
    if la <= 0 or lb <= 0:
        return 90.0
    cos_v = abs((ax * bx + ay * by) / (la * lb))
    return math.degrees(math.acos(max(-1.0, min(1.0, cos_v))))


def _point_line_distance(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    """点 p と直線 ab の距離を返す。"""
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    length = math.hypot(dx, dy)
    if length <= 0:
        return math.hypot(p[0] - ax, p[1] - ay)
    return abs((p[0] - ax) * dy - (p[1] - ay) * dx) / length


def _dedup_window_sec(exposure: int) -> float:
    """重複候補とみなす検出時刻差の上限（秒）。"""
    return float(max(2 * exposure, 2))


def _is_boundary_duplicate(
    a: DetectionRecord,
    b: DetectionRecord,
    exposure: int,
    a_time: datetime | None = None,
) -> bool:
    """b が a の後続チャンクで検出された同一流星の重複候補かどうかを判定する。

    条件: 検出時刻差が露出2回分以内、軌跡の角度差 15° 以内、b の両端点が
    a の軌跡直線から 32px 以内、軸方向の区間ギャップが 160px 以内。
    a_time には a が最後に統合した候補の検出時刻を渡す（未指定なら a.detected_at）。
    """
    dt = (b.detected_at - (a_time or a.detected_at)).total_seconds()
    if dt <= 0 or dt > _dedup_window_sec(exposure):
        return False
    if a.start_px is None or a.end_px is None or b.start_px is None or b.end_px is None:
        return False
    if _track_angle_deg(a, b) > 15.0:
        return False
    if _point_line_distance(b.start_px, a.start_px, a.end_px) > 32.0:
        return False
    if _point_line_distance(b.end_px, a.start_px, a.end_px) > 32.0:
        return False
    # 軸方向の射影区間の重なり／ギャップ
    ax, ay = a.end_px[0] - a.start_px[0], a.end_px[1] - a.start_px[1]
    la = math.hypot(ax, ay)
    if la <= 0:
        return False
    ux, uy = ax / la, ay / la

    def proj(p: tuple[float, float]) -> float:
        return (p[0] - a.start_px[0]) * ux + (p[1] - a.start_px[1]) * uy

    a_lo, a_hi = min(0.0, la), max(0.0, la)
    b_lo, b_hi = sorted((proj(b.start_px), proj(b.end_px)))
    gap = max(b_lo - a_hi, a_lo - b_hi)
    return gap <= 160.0


def _resolve_merged_axis(
    a: DetectionRecord, b: DetectionRecord
) -> tuple[tuple[float, float], bool]:
    """統合後の進行方向の単位ベクトルと、時系列から向きを確定できたかを返す。

    a は時間的に先、b は後のチャンクなので、a の中点 → b の中点のベクトルが
    流星の進行方向を表す。軌跡の軸 (a の始点→終点) との内積が負なら反転する。
    中点間距離が小さく信頼できない場合は、既知の向き (a → b の順) を優先し、
    それも無ければ向きは未確定 (False) とする。
    """
    ax, ay = a.end_px[0] - a.start_px[0], a.end_px[1] - a.start_px[1]
    bx, by = b.end_px[0] - b.start_px[0], b.end_px[1] - b.start_px[1]
    la, lb = math.hypot(ax, ay), math.hypot(bx, by)
    if la <= 0 and lb <= 0:
        return (1.0, 0.0), False
    # 軸の基準は長い方の軌跡（a の向きが不定でも b を使える）
    if la >= lb:
        ux, uy = ax / la, ay / la
    else:
        ux, uy = bx / lb, by / lb

    mid_a = ((a.start_px[0] + a.end_px[0]) / 2.0, (a.start_px[1] + a.end_px[1]) / 2.0)
    mid_b = ((b.start_px[0] + b.end_px[0]) / 2.0, (b.start_px[1] + b.end_px[1]) / 2.0)
    vx, vy = mid_b[0] - mid_a[0], mid_b[1] - mid_a[1]
    v_len = math.hypot(vx, vy)
    min_shift = max(5.0, 0.1 * min(x for x in (la, lb) if x > 0))
    if v_len >= min_shift:
        if ux * vx + uy * vy < 0:
            ux, uy = -ux, -uy
        return (ux, uy), True

    # 時系列方向が信頼できない: エンジンが確定していた向きを使う（a を優先）
    for rec, (dx, dy, length) in ((a, (ax, ay, la)), (b, (bx, by, lb))):
        if rec.direction_known and length > 0:
            return (dx / length, dy / length), True
    return (ux, uy), False


def _absorb_duplicate(
    a: DetectionRecord,
    b: DetectionRecord,
    *,
    calibration_model: CalibrationModel | None,
    max_perp_deg: float,
    log: LogCallback,
) -> None:
    """重複候補 b を a へ統合する（軌跡の外側端点・時刻範囲・件数を引き継ぐ）。

    a が時間的に先、b が後のチャンクであることを前提に、a 中点 → b 中点で
    進行方向を確定してから、軸方向の最も外側の点を始点・終点とする。
    """
    if a.start_px is not None and a.end_px is not None and b.start_px is not None and b.end_px is not None:
        (ux, uy), known = _resolve_merged_axis(a, b)
        points = [a.start_px, a.end_px, b.start_px, b.end_px]

        def proj(p: tuple[float, float]) -> float:
            return p[0] * ux + p[1] * uy

        a.start_px = min(points, key=proj)
        a.end_px = max(points, key=proj)
        a.direction_known = known
    else:
        a.direction_known = a.direction_known or b.direction_known

    same_file = a.source_mp4 == b.source_mp4
    # フレーム番号はファイル内の番号なので、同一ファイルのときだけ統合する
    if same_file:
        if a.appear_frame is not None and b.appear_frame is not None:
            a.appear_frame = min(a.appear_frame, b.appear_frame)
        if a.disappear_frame is not None and b.disappear_frame is not None:
            a.disappear_frame = max(a.disappear_frame, b.disappear_frame)
    # 時刻範囲は絶対時刻 (appeared_at / disappeared_at) で統合する（ファイル境界をまたいでも有効）
    if a.appeared_at is not None and b.appeared_at is not None:
        a.appeared_at = min(a.appeared_at, b.appeared_at)
    if a.disappeared_at is not None and b.disappeared_at is not None:
        a.disappeared_at = max(a.disappeared_at, b.disappeared_at)
    if a.appeared_at is not None and a.disappeared_at is not None:
        a.duration_sec = (a.disappeared_at - a.appeared_at).total_seconds()
    elif (
        same_file
        and a.appear_frame is not None
        and a.disappear_frame is not None
        and a.fps
        and a.fps > 0
    ):
        a.duration_sec = (a.disappear_frame - a.appear_frame) / a.fps
    a.merged_count += b.merged_count
    # 軌跡が伸びたため、天球情報は統合後の端点で再計算する
    if calibration_model is not None:
        _apply_celestial_postprocess(
            rec=a,
            calibration_model=calibration_model,
            max_perp_deg=max_perp_deg,
            log=log,
        )


class _DuplicateMerger:
    """チャンク境界・ファイル境界をまたぐ重複候補を逐次統合する。

    直近 (数秒以内) の全候補を「統合先候補」として保持し、新しい候補 b を
    新しい順に全候補と比較して、最初に重複と判定したものへ統合する。
    統合先が後続候補を受け取るたびに「最後に統合した時刻」を更新するため、
    3 チャンク以上にまたがる長い流星も 1 件にまとまる。
    ファイル境界をまたぐ統合のため、まだ後続候補を受け取り得る候補は確定せずに
    保持し、feed() / finish() の戻り値として確定済みのものだけを返す。
    """

    def __init__(
        self,
        *,
        exposure: int,
        calibration_model: CalibrationModel | None,
        max_perp_deg: float,
        log: LogCallback,
    ) -> None:
        self._exposure = exposure
        self._calibration_model = calibration_model
        self._max_perp_deg = max_perp_deg
        self._log = log
        self._recent: list[DetectionRecord] = []
        self._last_seen: dict[int, datetime] = {}

    def _can_merge_pair(self, a: DetectionRecord, b: DetectionRecord) -> bool:
        if a.source_mp4 != b.source_mp4 and (
            _is_unknown_datetime(a.detected_at) or _is_unknown_datetime(b.detected_at)
        ):
            # 日時不明モードの時刻はファイルごとの相対値なので、ファイル間では統合しない
            return False
        return _is_boundary_duplicate(
            a, b, self._exposure, a_time=self._last_seen.get(id(a))
        )

    def feed(
        self,
        records: list[DetectionRecord],
        next_file_start: datetime | None = None,
    ) -> list[DetectionRecord]:
        """1 ファイル分の候補を投入し、確定した（もう統合されない）候補を返す。

        next_file_start: 今回のファイルの基準日時。これ以降のファイルの候補は
        この時刻より前には現れないため、窓外になった保持候補を確定できる。
        """
        for rec in sorted(records, key=lambda r: r.detected_at):
            target = None
            for cand in reversed(self._recent):
                if self._can_merge_pair(cand, rec):
                    target = cand
                    break
            if target is None:
                self._recent.append(rec)
                self._last_seen[id(rec)] = rec.detected_at
                continue
            _absorb_duplicate(
                target,
                rec,
                calibration_model=self._calibration_model,
                max_perp_deg=self._max_perp_deg,
                log=self._log,
            )
            self._last_seen[id(target)] = rec.detected_at
            self._log(
                f"重複統合: {rec.detected_at_str} の候補は直前の候補と同一流星とみなし"
                f"統合しました（出力ファイルは両方とも残ります）"
            )
        return self._finalize(next_file_start)

    def _finalize(self, boundary: datetime | None) -> list[DetectionRecord]:
        if boundary is None:
            return []
        window = _dedup_window_sec(self._exposure)
        done: list[DetectionRecord] = []
        keep: list[DetectionRecord] = []
        for rec in self._recent:
            last = self._last_seen.get(id(rec), rec.detected_at)
            if (boundary - last).total_seconds() > window:
                done.append(rec)
                self._last_seen.pop(id(rec), None)
            else:
                keep.append(rec)
        self._recent = keep
        return done

    def finish(self) -> list[DetectionRecord]:
        """保持中の全候補を確定して返す（処理終了・中断時）。"""
        done = list(self._recent)
        self._recent = []
        self._last_seen.clear()
        return done


def _merge_duplicate_records(
    records: list[DetectionRecord],
    *,
    exposure: int,
    calibration_model: CalibrationModel | None,
    max_perp_deg: float,
    log: LogCallback,
) -> list[DetectionRecord]:
    """v1.2: 候補リスト内の重複候補（チャンク・ファイル境界）を統合して返す。"""
    if len(records) < 2:
        return records
    merger = _DuplicateMerger(
        exposure=exposure,
        calibration_model=calibration_model,
        max_perp_deg=max_perp_deg,
        log=log,
    )
    merger.feed(records)
    return sorted(merger.finish(), key=lambda r: r.detected_at)


def run_detection(
    config: DetectionConfig,
    items: list[VideoTaskItem],
    log_callback: LogCallback | None = None,
    file_progress_callback: FileProgressCallback | None = None,
    frame_progress_callback: FrameProgressCallback | None = None,
    record_callback: RecordCallback | None = None,
    cancel_event: threading.Event | None = None,
    calibration_model: CalibrationModel | None = None,
    max_perp_deg: float = 12.0,
) -> list[DetectionRecord]:
    """選択された全 MP4 タスクを順次検出し、DetectionRecord の集約リストを返す。"""

    def _log(msg: str) -> None:
        if log_callback is not None:
            log_callback(msg)
        else:
            print(msg)

    all_records: list[DetectionRecord] = []
    total_files = len(items)
    if total_files == 0:
        _log("情報: 処理対象のファイルがありません。")
        return all_records

    config.output_dir.mkdir(parents=True, exist_ok=True)
    mask_path = _resolve_mask_path(config, _log)

    _log(
        f"検出開始: 対象={total_files}本 / 露出={config.exposure}秒 / "
        f"min_length={config.min_length}px / "
        f"マスク={'自動' if mask_path is None else mask_path.name} / "
        f"OpenCL={'ON' if config.use_opencl else 'OFF'}"
    )
    if calibration_model is not None:
        profile_name = getattr(calibration_model, "profile_name", "") or "(名称未設定)"
        site_name = getattr(getattr(calibration_model, "site", None), "name", "") or "-"
        _log(
            f"較正モデル適用: プロファイル={profile_name} / "
            f"観測地={site_name} / 輻射点許容角={max_perp_deg:.1f}°"
        )
    merger = (
        _DuplicateMerger(
            exposure=config.exposure,
            calibration_model=calibration_model,
            max_perp_deg=max_perp_deg,
            log=_log,
        )
        if config.dedup_enabled
        else None
    )

    def _emit(recs: list[DetectionRecord]) -> None:
        for rec in recs:
            all_records.append(rec)
            if record_callback is not None:
                record_callback(rec)

    try:
        for index, item in enumerate(items, start=1):
            if cancel_event is not None and cancel_event.is_set():
                _log("情報: 中断要求を検出したため、後続ファイルの処理を停止します。")
                break

            if file_progress_callback is not None:
                file_progress_callback(index, total_files, item)

            if frame_progress_callback is not None:
                frame_progress_callback(0, None)

            if not item.mp4_path.exists() or not item.mp4_path.is_file():
                _log(f"警告: ファイルが見つからないためスキップします: {item.mp4_path}")
                continue

            _log(f"[{index}/{total_files}] Processing: {item.mp4_path}")

            engine: DetectMeteor | None = None
            try:
                engine = DetectMeteor(
                    file_path=item.mp4_path,
                    mask=mask_path,
                    minLineLength=config.min_length,
                    opencl=config.use_opencl,
                    base_datetime=item.base_datetime,
                    log_callback=_log,
                    progress_callback=frame_progress_callback,
                    cancel_event=cancel_event,
                    is_atomcam_hierarchy=(item.source_kind == SourceKind.ATOMCAM),
                )
                file_records = engine.meteor(
                    exposure=config.exposure,
                    output=config.output_dir,
                )
            except Exception as exc:
                _log(f"エラー: ファイル処理中に例外が発生したためスキップします ({item.mp4_path.name}): {exc}")
                if engine is not None:
                    engine.release()
                continue

            if calibration_model is not None and file_records:
                _log_resolution_mismatch(calibration_model, file_records[0], _log)
            for rec in file_records:
                _apply_precise_timing(rec, item.base_datetime)  # v1.2
                if calibration_model is not None:
                    _apply_celestial_postprocess(
                        rec=rec,
                        calibration_model=calibration_model,
                        max_perp_deg=max_perp_deg,
                        log=_log,
                    )
            # v1.2: チャンク境界・ファイル境界をまたいだ重複候補を統合してから通知する。
            #       ファイル末尾の候補は次ファイルの先頭候補と統合され得るため、
            #       窓外になるまで確定（通知）を保留する。
            if merger is not None:
                _emit(merger.feed(file_records, next_file_start=item.base_datetime))
            else:
                _emit(file_records)
    finally:
        # 中断・例外でも保留中の候補を必ず通知する
        if merger is not None:
            _emit(merger.finish())

    _log(f"検出完了: 合計 {len(all_records)} 件の候補を検出しました。")
    return all_records
