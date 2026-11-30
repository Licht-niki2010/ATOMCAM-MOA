"""MeteorDetect Desktop メインウィンドウ統合モジュール。

テーマ QSS の適用方針:
    テーマ QSS (ui.theme.get_stylesheet()) は src/main.py 側で QApplication へ一括適用する。
    MainWindow 側では二重適用を避けるため setStyleSheet() を呼ばない。

構成と責務:
    - 左カラム: 入力パネル (InputPanel) ＋ 設定パネル (SettingsPanel)
    - 右カラム: 進捗パネル (ProgressPanel) ＋ 結果パネル (ResultsPanel)
    - 設定の読み込み／自動保存 (services.settings_store)
    - 非同期検出ワーカー (DetectionWorker) の生成・状態遷移・安全停止管理
    - finished_summary および fatal_error の双方で実行状態の解除を保証
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QCloseEvent, QIcon
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app_info import APP_WINDOW_TITLE, MANUAL_REVIEW_NOTICE, OFFLINE_NOTICE
from core.models import DetectionRecord, RunSummary
from services.calibration_store import load_calibration
from services.settings_store import AppSettings, load_settings, save_settings
from services.worker import DetectionWorker
from ui.widgets.about_dialog import AboutDialog
from ui.widgets.calibration_dialog import CalibrationDialog
from ui.widgets.calibration_panel import CalibrationPanel
from ui.widgets.image_preview_dialog import ImagePreviewDialog
from ui.widgets.input_panel import InputPanel
from ui.widgets.progress_panel import ProgressPanel
from ui.widgets.results_panel import ResultsPanel
from ui.widgets.settings_panel import SettingsPanel


def _find_app_icon_path() -> Path | None:
    """実行環境に応じたアプリアイコン (assets/app_icon.ico) を探索する。"""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "app_icon.ico")
    candidates.append(Path(__file__).resolve().parents[2] / "assets" / "app_icon.ico")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


class MainWindow(QMainWindow):
    """MeteorDetect Desktop のメインウィンドウ。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(APP_WINDOW_TITLE)
        self.resize(1280, 800)
        self.setMinimumSize(900, 600)

        icon_path = _find_app_icon_path()
        if icon_path is not None:
            self.setWindowIcon(QIcon(str(icon_path)))

        self._worker: DetectionWorker | None = None
        self._last_input_path: str = ""

        # 起動時フロー: 設定を読み込んでから各パネルへ反映する
        initial_settings = load_settings()
        self._last_input_path = initial_settings.last_input_path

        self._build_menu_bar()
        self._build_central_ui()
        self._apply_initial_settings(initial_settings)
        self._connect_signals()
        self._update_start_enabled()

    def _build_menu_bar(self) -> None:
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("ファイル(&F)")
        self._action_open_folder = QAction("入力フォルダを開く(&O)...", self)
        self._action_exit = QAction("終了(&X)", self)
        file_menu.addAction(self._action_open_folder)
        file_menu.addSeparator()
        file_menu.addAction(self._action_exit)

        help_menu = menu_bar.addMenu("ヘルプ(&H)")
        self._action_about = QAction("このアプリについて(&A)", self)
        help_menu.addAction(self._action_about)

    def _build_central_ui(self) -> None:
        central = QWidget(self)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(10, 8, 10, 10)
        root_layout.setSpacing(8)

        # 上部バナー（目視確認前提・完全オフライン明記）
        notice_banner = QLabel(
            f"【目視確認のお願い】{MANUAL_REVIEW_NOTICE}  （{OFFLINE_NOTICE}）",
            central,
        )
        notice_banner.setProperty("role", "notice")
        notice_banner.setWordWrap(True)
        root_layout.addWidget(notice_banner, 0)

        # メイン 2 カラムスプリッタ
        main_splitter = QSplitter(Qt.Orientation.Horizontal, central)
        main_splitter.setChildrenCollapsible(False)

        # 左カラム（スクロール対応により最小ウィンドウサイズでも操作可能に保つ）
        left_scroll = QScrollArea(main_splitter)
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)

        left_container = QWidget(left_scroll)
        left_layout = QVBoxLayout(left_container)
        left_layout.setContentsMargins(0, 0, 4, 0)
        left_layout.setSpacing(8)

        self._input_panel = InputPanel(
            initial_browse_dir=self._last_input_path,
            parent=left_container,
        )
        self._settings_panel = SettingsPanel(parent=left_container)
        self._calibration_panel = CalibrationPanel(parent=left_container)  # v1.1

        left_layout.addWidget(self._input_panel, 1)
        left_layout.addWidget(self._settings_panel, 0)
        left_layout.addWidget(self._calibration_panel, 0)  # v1.1
        left_scroll.setWidget(left_container)

        # 右カラム（実行・進捗 ＋ 検出結果）
        right_splitter = QSplitter(Qt.Orientation.Vertical, main_splitter)
        right_splitter.setChildrenCollapsible(False)

        self._progress_panel = ProgressPanel(right_splitter)
        self._results_panel = ResultsPanel(right_splitter)

        right_splitter.addWidget(self._progress_panel)
        right_splitter.addWidget(self._results_panel)
        right_splitter.setStretchFactor(0, 1)
        right_splitter.setStretchFactor(1, 1)

        main_splitter.addWidget(left_scroll)
        main_splitter.addWidget(right_splitter)
        main_splitter.setStretchFactor(0, 5)
        main_splitter.setStretchFactor(1, 6)
        main_splitter.setSizes([540, 720])

        root_layout.addWidget(main_splitter, 1)
        self.setCentralWidget(central)

    def _apply_initial_settings(self, settings: AppSettings) -> None:
        self._settings_panel.apply_settings(settings)
        # v1.1: 較正プロファイルと輻射点許容角も復元する
        self._calibration_panel.set_values(
            settings.calibration_profile, settings.max_perp_deg
        )
        self._input_panel.set_initial_browse_dir(settings.last_input_path)

    def _connect_signals(self) -> None:
        # メニューアクション
        self._action_open_folder.triggered.connect(self._on_menu_open_folder)
        self._action_exit.triggered.connect(self.close)
        self._action_about.triggered.connect(self._on_show_about)

        # 入力パネル
        self._input_panel.input_changed.connect(self._update_start_enabled)
        self._input_panel.path_loaded.connect(self._on_input_path_loaded)
        self._input_panel.warning_logged.connect(self._progress_panel.append_log)

        # 設定パネル
        self._settings_panel.settings_changed.connect(self._save_current_settings)

        # v1.1: 較正パネル
        self._calibration_panel.settings_changed.connect(self._save_current_settings)
        self._calibration_panel.open_calibration_requested.connect(
            self._on_open_calibration_dialog
        )

        # 進捗パネル
        self._progress_panel.start_requested.connect(self._on_start_requested)
        self._progress_panel.cancel_requested.connect(self._on_cancel_requested)

        # 結果パネル
        self._results_panel.preview_requested.connect(self._on_preview_requested)
        self._results_panel.status_message.connect(self._progress_panel.append_log)

    def _update_start_enabled(self) -> None:
        has_items = len(self._input_panel.get_selected_items()) > 0
        self._progress_panel.set_start_enabled(has_items)

    def _save_current_settings(self) -> None:
        config = self._settings_panel.get_config()
        app_settings = AppSettings.from_detection_config(
            config,
            last_input_path=self._last_input_path,
        )
        # v1.1: from_detection_config は較正項目を持たないため、パネルの現在値を補う
        app_settings.calibration_profile = self._calibration_panel.get_profile_name()
        app_settings.max_perp_deg = self._calibration_panel.get_max_perp_deg()
        try:
            save_settings(app_settings)
        except OSError as exc:
            self._progress_panel.append_log(f"警告: 設定ファイルの保存に失敗しました: {exc}")

    def _on_input_path_loaded(self, path_str: str) -> None:
        self._last_input_path = path_str
        self._save_current_settings()

    def _on_menu_open_folder(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        initial_dir = ""
        if self._last_input_path:
            p = Path(self._last_input_path)
            if p.is_dir():
                initial_dir = str(p)
            elif p.parent.is_dir():
                initial_dir = str(p.parent)

        selected = QFileDialog.getExistingDirectory(
            self,
            "ATOM Cam フォルダまたは MP4 フォルダを選択",
            initial_dir,
        )
        if selected:
            self._input_panel.load_from_path(selected)

    def _on_show_about(self) -> None:
        dialog = AboutDialog(self)
        dialog.exec()

    def _on_open_calibration_dialog(self) -> None:  # v1.1
        """天球較正ダイアログを開き、閉じた後にプロファイル一覧と選択を最新化する。"""
        dialog = CalibrationDialog(self)
        dialog.profiles_changed.connect(self._calibration_panel.refresh_profiles)
        dialog.exec()
        self._calibration_panel.refresh_profiles()
        saved_name = dialog.last_saved_profile_name
        if saved_name:
            self._calibration_panel.set_values(
                saved_name, self._calibration_panel.get_max_perp_deg()
            )
            self._save_current_settings()

    def _on_preview_requested(self, record: object) -> None:
        if isinstance(record, DetectionRecord):
            dialog = ImagePreviewDialog(record, parent=self)
            dialog.exec()

    def _set_running_ui_locked(self, running: bool) -> None:
        """実行中の UI ロック／解除を一括で切り替える。"""
        self._input_panel.set_controls_enabled(not running)
        self._settings_panel.set_controls_enabled(not running)
        self._calibration_panel.set_controls_enabled(not running)  # v1.1
        self._action_open_folder.setEnabled(not running)
        self._progress_panel.set_running(running)

    def _on_start_requested(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return

        items = self._input_panel.get_selected_items()
        if not items:
            self._update_start_enabled()
            QMessageBox.information(
                self,
                "対象ファイルがありません",
                "処理対象の MP4 ファイルが選択されていません。",
            )
            return

        config = self._settings_panel.get_config()
        self._save_current_settings()

        # 再実行時は結果パネルをクリアせず追記式とし、前回分がある場合はログに区切りを入れる
        if len(self._results_panel.get_records()) > 0:
            self._progress_panel.append_log(
                "------------------------------------------------------------"
            )

        self._progress_panel.reset_progress()
        self._set_running_ui_locked(True)

        # v1.1: 較正プロファイルが選択されていれば読み込んでワーカーへ渡す。
        # 読み込みに失敗した場合は警告ログを残し、較正なしで検出を続行する。
        calibration_model = None
        profile_name = self._calibration_panel.get_profile_name()
        if profile_name:
            calibration_model, reason = load_calibration(profile_name)
            if calibration_model is None:
                self._progress_panel.append_log(
                    f"警告: 較正プロファイル「{profile_name}」を読み込めなかったため、"
                    f"較正なしで検出します: {reason}"
                )

        worker = DetectionWorker(
            config=config,
            items=items,
            parent=self,
            calibration_model=calibration_model,
            max_perp_deg=self._calibration_panel.get_max_perp_deg(),
        )
        self._worker = worker

        worker.log_emitted.connect(self._progress_panel.append_log)
        worker.file_progress.connect(self._progress_panel.set_file_progress)
        worker.frame_progress.connect(self._progress_panel.set_frame_progress)
        worker.record_detected.connect(self._results_panel.add_record)
        worker.finished_summary.connect(self._on_worker_finished_summary)
        worker.fatal_error.connect(self._on_worker_fatal_error)
        worker.finished.connect(worker.deleteLater)

        worker.start()

    def _on_cancel_requested(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()

    def _release_worker_state(self) -> None:
        """finished_summary / fatal_error 共通の実行状態解除処理。"""
        self._worker = None
        self._set_running_ui_locked(False)
        self._update_start_enabled()

    def _on_worker_finished_summary(self, summary: object) -> None:
        if isinstance(summary, RunSummary):
            self._progress_panel.show_summary(summary)
        self._release_worker_state()

    def _on_worker_fatal_error(self, message: str) -> None:
        self._progress_panel.show_fatal(message)
        self._release_worker_state()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._worker is not None and self._worker.isRunning():
            answer = QMessageBox.question(
                self,
                "処理中の終了確認",
                "流星検出の処理を実行中です。\n処理を安全に中止してアプリを終了しますか？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return

            self._worker.request_cancel()
            # フレーム組境界での安全停止・VideoCapture 解放を短時間待機する
            self._worker.wait(5000)

        event.accept()
