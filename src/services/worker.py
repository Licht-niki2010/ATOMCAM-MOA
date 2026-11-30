"""PySide6 QThread ベースの非同期流星検出ワーカーモジュール。

スレッド設計とシグナル契約:
    - DetectionWorker は GUI スレッドから直接 UI ウィジェットを操作せず、
      すべての状態通知を Qt シグナル経由で行う。
    - log_emitted(str): ログ出力1行
    - file_progress(int, int, object): (現在ファイル番号[1始まり], 総ファイル数, VideoTaskItem)
    - frame_progress(int, object): (読込フレーム数, 総フレーム数または None)
    - record_detected(object): 1件分の DetectionRecord
    - finished_summary(object): 正常完了または安全中止時の RunSummary
    - fatal_error(str): run_detection 全体の初期化失敗（出力先作成不可等）時のエラーメッセージ
      ※ fatal_error 発生時も run() 全体は try/except で捕捉し、スレッドをクラッシュさせず終了する。

RunSummary.processed_files（処理したファイル数）の数え方:
    - 通常完了時: 対象ファイル総数（処理直前に存在せずスキップされたファイルも含め、
      全ループを走査した数 = len(items)）を計上する。
    - 安全中止（cancel_event セット）時: file_progress コールバックによって処理開始に到達した
      ファイル数（中断時点で処理中だったファイルを含む）を計上する。
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QThread, Signal

from core.detector_adapter import run_detection
from core.models import DetectionConfig, DetectionRecord, RunSummary, VideoTaskItem

if TYPE_CHECKING:  # v1.1: 型注釈のみ（実行時 import を避ける）
    from astro.astro_coords import CalibrationModel


class DetectionWorker(QThread):
    """別スレッドで複数 MP4 の流星検出を実行するワーカースレッド。"""

    log_emitted = Signal(str)
    file_progress = Signal(int, int, object)
    frame_progress = Signal(int, object)
    record_detected = Signal(object)
    finished_summary = Signal(object)
    fatal_error = Signal(str)

    def __init__(
        self,
        config: DetectionConfig,
        items: list[VideoTaskItem],
        parent: QObject | None = None,
        calibration_model: CalibrationModel | None = None,  # v1.1
        max_perp_deg: float = 12.0,  # v1.1
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._items = list(items)
        self._calibration_model = calibration_model  # v1.1
        self._max_perp_deg = float(max_perp_deg)  # v1.1
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        """安全中止フラグをセットする（GUI スレッドから呼び出し可能）。"""
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        """中止要求が発行済みかどうかを返す。"""
        return self._cancel_event.is_set()

    def run(self) -> None:
        """ワーカースレッドのエントリーポイント。"""
        start_time = time.monotonic()
        total_files = len(self._items)
        reached_files = 0
        records: list[DetectionRecord] = []

        def on_log(message: str) -> None:
            self.log_emitted.emit(message)

        def on_file_progress(current_index: int, total: int, item: VideoTaskItem) -> None:
            nonlocal reached_files
            reached_files = current_index
            self.file_progress.emit(current_index, total, item)

        def on_frame_progress(read_frames: int, total_frames: int | None) -> None:
            self.frame_progress.emit(read_frames, total_frames)

        def on_record(record: DetectionRecord) -> None:
            self.record_detected.emit(record)

        try:
            if self._calibration_model is not None:  # v1.1
                profile_name = self._calibration_model.profile_name or "(名称未設定)"
                on_log(
                    f"天球較正あり: プロファイル={profile_name} / "
                    f"輻射点許容角={self._max_perp_deg:.1f}°"
                )
            records = run_detection(
                config=self._config,
                items=self._items,
                log_callback=on_log,
                file_progress_callback=on_file_progress,
                frame_progress_callback=on_frame_progress,
                record_callback=on_record,
                cancel_event=self._cancel_event,
                calibration_model=self._calibration_model,  # v1.1
                max_perp_deg=self._max_perp_deg,  # v1.1
            )
        except Exception as exc:
            error_message = f"検出処理中に致命的なエラーが発生しました: {exc}"
            self.log_emitted.emit(f"エラー: {error_message}")
            self.fatal_error.emit(error_message)
            return

        elapsed = max(0.0, time.monotonic() - start_time)
        cancelled = self._cancel_event.is_set()
        processed_files = reached_files if cancelled else total_files

        summary = RunSummary(
            total_files=total_files,
            processed_files=processed_files,
            detected_count=len(records),
            cancelled=cancelled,
            elapsed_seconds=elapsed,
        )
        self.finished_summary.emit(summary)
