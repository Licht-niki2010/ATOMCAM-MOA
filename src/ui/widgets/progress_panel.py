"""検出実行・進捗モニター・ログ表示パネルウィジェット。

公開 API（メインウィンドウとの接続契約）:
    シグナル:
        - start_requested() -> None
            「検出開始」ボタン押下時に送出される。ワーカーの生成・開始はメインウィンドウの責務。
        - cancel_requested() -> None
            「安全中止」ボタン押下時に送出される。ワーカーへのキャンセル通知はメインウィンドウの責務。

    メソッド:
        - append_log(message: str) -> None
            ログ表示欄へ1行追記し、末尾へ自動スクロールする（上限行数あり）。
        - set_file_progress(current: int, total: int, item: VideoTaskItem) -> None
            全体ファイル進捗バー（current / total 本）と現在処理中ファイル名表示を更新する。
        - set_frame_progress(read_frames: int, total_frames: int | None) -> None
            現在ファイル内のフレーム進捗バー（概算）を更新する。
            total_frames が None または 0 以下の場合は不定表示（ビジー表示）へ切り替える。
        - set_running(running: bool) -> None
            実行中／非実行中の状態に応じて開始・中止ボタン、経過時間タイマー、状態ラベルを切り替える。
        - set_start_enabled(enabled: bool) -> None
            開始ボタン単体の有効／無効を制御する（対象が0本のとき無効化する用途等）。
            実行中の場合は状態のみ記憶し、set_running(False) 復帰時に反映する。
        - show_summary(summary: RunSummary) -> None
            完了または安全中止時の要約（処理本数・検出件数・所要時間・中止有無）を
            状態ラベルとログ表示へ出力する。
        - show_fatal(message: str) -> None
            致命的エラー発生時に状態ラベルを「エラー」へ更新し、ログ表示へ出力する。
        - reset_progress() -> None
            ファイル進捗・フレーム進捗・現在ファイル名・経過時間を初期状態へ戻す。
"""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.models import RunSummary, VideoTaskItem

_MAX_LOG_LINES = 3000


def _format_elapsed(seconds: float) -> str:
    """経過秒数を HH:MM:SS 形式へ整形する。"""
    total_sec = max(0, int(seconds))
    hours, rem = divmod(total_sec, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class ProgressPanel(QGroupBox):
    """実行・進捗・ログ表示パネルウィジェット。"""

    start_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("3. 実行・進捗", parent)
        self._is_running = False
        self._start_allowed = False
        self._run_started_monotonic: float | None = None

        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(1000)
        self._elapsed_timer.timeout.connect(self._on_elapsed_tick)

        self._build_ui()
        self._connect_signals()
        self.reset_progress()
        self.set_running(False)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        # 上段: 操作ボタン＋状態＋経過時間
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self._btn_start = QPushButton("▶ 検出開始", self)
        self._btn_start.setProperty("variant", "primary")
        self._btn_start.setMinimumWidth(120)

        self._btn_cancel = QPushButton("■ 安全中止", self)
        self._btn_cancel.setProperty("variant", "danger")
        self._btn_cancel.setMinimumWidth(110)

        self._status_label = QLabel("状態: 待機中", self)
        self._elapsed_label = QLabel("経過時間: 00:00:00", self)
        self._elapsed_label.setProperty("role", "muted")
        self._elapsed_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )

        top_row.addWidget(self._btn_start)
        top_row.addWidget(self._btn_cancel)
        top_row.addSpacing(8)
        top_row.addWidget(self._status_label, 1)
        top_row.addWidget(self._elapsed_label, 0)
        layout.addLayout(top_row)

        # 現在処理中ファイル名
        self._current_file_label = QLabel("現在: ---", self)
        self._current_file_label.setProperty("role", "muted")
        self._current_file_label.setWordWrap(True)
        layout.addWidget(self._current_file_label)

        # 全体ファイル進捗バー
        file_prog_row = QHBoxLayout()
        file_prog_row.setSpacing(8)
        file_prog_caption = QLabel("全体進捗:", self)
        file_prog_caption.setFixedWidth(105)
        self._file_progress_bar = QProgressBar(self)
        self._file_progress_bar.setRange(0, 1)
        self._file_progress_bar.setValue(0)
        self._file_progress_bar.setFormat("0 / 0 本")
        file_prog_row.addWidget(file_prog_caption)
        file_prog_row.addWidget(self._file_progress_bar, 1)
        layout.addLayout(file_prog_row)

        # フレーム進捗バー（概算／不定表示対応）
        frame_prog_row = QHBoxLayout()
        frame_prog_row.setSpacing(8)
        frame_prog_caption = QLabel("現在処理(概算):", self)
        frame_prog_caption.setFixedWidth(105)
        self._frame_progress_bar = QProgressBar(self)
        self._frame_progress_bar.setRange(0, 100)
        self._frame_progress_bar.setValue(0)
        self._frame_progress_bar.setFormat("0%")
        frame_prog_row.addWidget(frame_prog_caption)
        frame_prog_row.addWidget(self._frame_progress_bar, 1)
        layout.addLayout(frame_prog_row)

        # ログヘッダ＋クリアボタン
        log_header_row = QHBoxLayout()
        log_title = QLabel("ログ出力", self)
        log_title.setProperty("role", "muted")
        self._btn_clear_log = QPushButton("ログをクリア", self)
        log_header_row.addWidget(log_title, 1)
        log_header_row.addWidget(self._btn_clear_log, 0)
        layout.addLayout(log_header_row)

        # ログ表示欄
        self._log_view = QPlainTextEdit(self)
        self._log_view.setReadOnly(True)
        self._log_view.setProperty("role", "log")
        self._log_view.setMaximumBlockCount(_MAX_LOG_LINES)
        self._log_view.setMinimumHeight(140)
        layout.addWidget(self._log_view, 1)

    def _connect_signals(self) -> None:
        self._btn_start.clicked.connect(self.start_requested)
        self._btn_cancel.clicked.connect(self._on_cancel_clicked)
        self._btn_clear_log.clicked.connect(self._log_view.clear)

    def _on_cancel_clicked(self) -> None:
        self._btn_cancel.setEnabled(False)
        self._status_label.setText("状態: 中止要求中...")
        self.cancel_requested.emit()

    def _on_elapsed_tick(self) -> None:
        if self._run_started_monotonic is None:
            return
        elapsed = time.monotonic() - self._run_started_monotonic
        self._elapsed_label.setText(f"経過時間: {_format_elapsed(elapsed)}")

    def append_log(self, message: str) -> None:
        """ログ欄へ1行追加し、末尾へ自動スクロールする。"""
        self._log_view.appendPlainText(message)
        scrollbar = self._log_view.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(scrollbar.maximum())

    def set_file_progress(
        self,
        current: int,
        total: int,
        item: VideoTaskItem,
    ) -> None:
        """ファイル単位の進捗バーと処理中ファイル名を更新する。"""
        safe_total = max(1, int(total))
        safe_current = max(0, min(safe_total, int(current)))
        self._file_progress_bar.setRange(0, safe_total)
        self._file_progress_bar.setValue(safe_current)
        self._file_progress_bar.setFormat(f"{safe_current} / {safe_total} 本 (%p%)")
        self._current_file_label.setText(f"現在: {item.display_label}")

    def set_frame_progress(
        self,
        read_frames: int,
        total_frames: int | None,
    ) -> None:
        """現在ファイル内のフレーム進捗を更新する（total_frames=None で不定表示）。"""
        if total_frames is None or total_frames <= 0:
            # 総フレーム数不明時は Qt 標準の不定（ビジー）プログレス表示へ切り替える
            self._frame_progress_bar.setRange(0, 0)
            self._frame_progress_bar.setFormat("解析中...")
            return

        safe_total = int(total_frames)
        safe_read = max(0, min(safe_total, int(read_frames)))
        self._frame_progress_bar.setRange(0, safe_total)
        self._frame_progress_bar.setValue(safe_read)
        self._frame_progress_bar.setFormat("%p% (概算)")

    def set_start_enabled(self, enabled: bool) -> None:
        """開始ボタン単体の有効／無効を設定する。"""
        self._start_allowed = bool(enabled)
        if not self._is_running:
            self._btn_start.setEnabled(self._start_allowed)

    def set_running(self, running: bool) -> None:
        """実行状態に応じてボタン有効化・タイマー・状態ラベルを切り替える。"""
        self._is_running = bool(running)
        if self._is_running:
            self._btn_start.setEnabled(False)
            self._btn_cancel.setEnabled(True)
            self._status_label.setText("状態: 実行中...")
            self._run_started_monotonic = time.monotonic()
            self._elapsed_label.setText("経過時間: 00:00:00")
            self._elapsed_timer.start()
        else:
            self._elapsed_timer.stop()
            self._run_started_monotonic = None
            self._btn_cancel.setEnabled(False)
            self._btn_start.setEnabled(self._start_allowed)
            if self._status_label.text() in ("状態: 実行中...", "状態: 中止要求中..."):
                self._status_label.setText("状態: 待機中")

    def show_summary(self, summary: RunSummary) -> None:
        """完了または安全中止時の要約を状態ラベルとログへ表示する。"""
        self._elapsed_timer.stop()
        self._run_started_monotonic = None
        elapsed_str = _format_elapsed(summary.elapsed_seconds)
        self._elapsed_label.setText(f"経過時間: {elapsed_str}")

        if summary.cancelled:
            self._status_label.setText("状態: 中止しました")
            self.append_log(
                f"=== 中止しました（処理: {summary.processed_files}/{summary.total_files} 本 / "
                f"検出: {summary.detected_count} 件 / 所要時間: {elapsed_str}）==="
            )
            # 中止時は不定表示のまま残らないよう確定ゲージへ戻す
            if self._frame_progress_bar.maximum() == 0:
                self._frame_progress_bar.setRange(0, 100)
                self._frame_progress_bar.setValue(0)
                self._frame_progress_bar.setFormat("中止")
        else:
            self._status_label.setText("状態: 完了")
            if summary.total_files > 0:
                self._file_progress_bar.setRange(0, summary.total_files)
                self._file_progress_bar.setValue(summary.total_files)
                self._file_progress_bar.setFormat(
                    f"{summary.total_files} / {summary.total_files} 本 (100%)"
                )
            self._frame_progress_bar.setRange(0, 100)
            self._frame_progress_bar.setValue(100 if summary.total_files > 0 else 0)
            self._frame_progress_bar.setFormat("100%" if summary.total_files > 0 else "0%")
            self.append_log(
                f"=== 処理完了（処理: {summary.processed_files}/{summary.total_files} 本 / "
                f"検出: {summary.detected_count} 件 / 所要時間: {elapsed_str}）==="
            )

    def show_fatal(self, message: str) -> None:
        """致命的エラー発生時の状態とログを表示する。"""
        self._elapsed_timer.stop()
        self._run_started_monotonic = None
        self._status_label.setText("状態: エラー")
        if self._frame_progress_bar.maximum() == 0:
            self._frame_progress_bar.setRange(0, 100)
            self._frame_progress_bar.setValue(0)
            self._frame_progress_bar.setFormat("エラー")
        self.append_log(f"致命的エラー: {message}")

    def reset_progress(self) -> None:
        """進捗表示を初期状態へリセットする。"""
        self._elapsed_timer.stop()
        self._run_started_monotonic = None
        self._status_label.setText("状態: 待機中")
        self._elapsed_label.setText("経過時間: 00:00:00")
        self._current_file_label.setText("現在: ---")
        self._file_progress_bar.setRange(0, 1)
        self._file_progress_bar.setValue(0)
        self._file_progress_bar.setFormat("0 / 0 本")
        self._frame_progress_bar.setRange(0, 100)
        self._frame_progress_bar.setValue(0)
        self._frame_progress_bar.setFormat("0%")
