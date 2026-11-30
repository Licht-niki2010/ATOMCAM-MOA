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
from datetime import timedelta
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
from .vendor_meteor.atomcam_engine import DetectMeteor, build_auto_mask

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

        start_ra, start_dec = calibration_model.pixel_to_radec(
            rec.start_px[0],
            rec.start_px[1],
            obs_dt_utc,
        )
        end_ra, end_dec = calibration_model.pixel_to_radec(
            rec.end_px[0],
            rec.end_px[1],
            obs_dt_utc,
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


def _apply_precise_timing(rec: DetectionRecord, exposure: int) -> None:
    """v1.2: 出現・消失フレームと FPS から秒以下の精密時刻を算出する。

    detected_at は検出チャンクの終端時刻なので、チャンク開始時刻は
    detected_at - exposure 秒。出現フレームはファイル先頭からの絶対番号
    (appear_frame) で、チャンク先頭フレーム (chunk_start_frame) との差を
    FPS で割るとチャンク開始からの経過秒になる。
    """
    if (
        rec.appear_frame is None
        or rec.disappear_frame is None
        or rec.chunk_start_frame is None
        or rec.fps is None
        or rec.fps <= 0
    ):
        return
    chunk_start_at = rec.detected_at - timedelta(seconds=exposure)
    rec.appeared_at = chunk_start_at + timedelta(
        seconds=(rec.appear_frame - rec.chunk_start_frame) / rec.fps
    )
    rec.disappeared_at = chunk_start_at + timedelta(
        seconds=(rec.disappear_frame - rec.chunk_start_frame) / rec.fps
    )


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


def _is_boundary_duplicate(a: DetectionRecord, b: DetectionRecord, exposure: int) -> bool:
    """b が a の直後チャンクで検出された同一流星の重複候補かどうかを判定する。

    条件: 検出時刻差が露出2回分以内、軌跡の角度差 15° 以内、b の両端点が
    a の軌跡直線から 32px 以内、軸方向の区間ギャップが 160px 以内。
    """
    dt = (b.detected_at - a.detected_at).total_seconds()
    if dt <= 0 or dt > max(2 * exposure, 2):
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


def _absorb_duplicate(
    a: DetectionRecord,
    b: DetectionRecord,
    *,
    calibration_model: CalibrationModel | None,
    max_perp_deg: float,
    log: LogCallback,
) -> None:
    """重複候補 b を a へ統合する（軌跡の外側端点・時刻範囲・件数を引き継ぐ）。"""
    # 軌跡端点: a の軸方向で最も外側の端点を新しい始点・終点とする
    ax, ay = a.end_px[0] - a.start_px[0], a.end_px[1] - a.start_px[1]
    la = math.hypot(ax, ay)
    if la > 0:
        ux, uy = ax / la, ay / la

        def proj(p: tuple[float, float]) -> float:
            return (p[0] - a.start_px[0]) * ux + (p[1] - a.start_px[1]) * uy

        points = [a.start_px, a.end_px, b.start_px, b.end_px]
        a.start_px = min(points, key=proj)
        a.end_px = max(points, key=proj)
    # 時刻範囲: フレーム番号は同一ファイル内の絶対番号なので直接 min/max できる
    if a.appear_frame is not None and b.appear_frame is not None:
        a.appear_frame = min(a.appear_frame, b.appear_frame)
    if a.disappear_frame is not None and b.disappear_frame is not None:
        a.disappear_frame = max(a.disappear_frame, b.disappear_frame)
    if (
        a.appear_frame is not None
        and a.disappear_frame is not None
        and a.fps
        and a.fps > 0
    ):
        a.duration_sec = (a.disappear_frame - a.appear_frame) / a.fps
    if a.appeared_at is not None and b.appeared_at is not None:
        a.appeared_at = min(a.appeared_at, b.appeared_at)
    if a.disappeared_at is not None and b.disappeared_at is not None:
        a.disappeared_at = max(a.disappeared_at, b.disappeared_at)
    a.direction_known = a.direction_known or b.direction_known
    a.merged_count += b.merged_count
    # 軌跡が伸びたため、天球情報は統合後の端点で再計算する
    if calibration_model is not None:
        _apply_celestial_postprocess(
            rec=a,
            calibration_model=calibration_model,
            max_perp_deg=max_perp_deg,
            log=log,
        )


def _merge_duplicate_records(
    records: list[DetectionRecord],
    *,
    exposure: int,
    calibration_model: CalibrationModel | None,
    max_perp_deg: float,
    log: LogCallback,
) -> list[DetectionRecord]:
    """v1.2: 同一ファイル内でチャンク境界をまたいだ重複候補を統合する。"""
    if len(records) < 2:
        return records
    ordered = sorted(records, key=lambda r: r.detected_at)
    merged: list[DetectionRecord] = []
    for rec in ordered:
        if merged and _is_boundary_duplicate(merged[-1], rec, exposure):
            _absorb_duplicate(
                merged[-1],
                rec,
                calibration_model=calibration_model,
                max_perp_deg=max_perp_deg,
                log=log,
            )
            log(
                f"重複統合: {rec.detected_at_str} の候補は直前の候補と同一流星とみなし"
                f"統合しました（出力ファイルは両方とも残ります）"
            )
        else:
            merged.append(rec)
    return merged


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

        for rec in file_records:
            _apply_precise_timing(rec, config.exposure)  # v1.2
            if calibration_model is not None:
                _apply_celestial_postprocess(
                    rec=rec,
                    calibration_model=calibration_model,
                    max_perp_deg=max_perp_deg,
                    log=_log,
                )
        # v1.2: チャンク境界をまたいだ重複候補を統合してから通知する
        if config.dedup_enabled:
            file_records = _merge_duplicate_records(
                file_records,
                exposure=config.exposure,
                calibration_model=calibration_model,
                max_perp_deg=max_perp_deg,
                log=_log,
            )
        for rec in file_records:
            all_records.append(rec)
            if record_callback is not None:
                record_callback(rec)

    _log(f"検出完了: 合計 {len(all_records)} 件の候補を検出しました。")
    return all_records
