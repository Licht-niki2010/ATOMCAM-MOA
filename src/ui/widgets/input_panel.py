"""入力ソース選択パネル（ドラッグ＆ドロップ、ATOM Cam 階層ツリー、単体 MP4 選択）。

公開 API（メインウィンドウおよび他パネルとの接続契約）:
    シグナル:
        - input_changed() -> None
            入力ソースの変更、クリア、またはチェックボックスの ON/OFF 時に送出される。
            選択中ファイル件数や「検出開始」ボタンの有効／無効更新に使用する。
        - path_loaded(str) -> None
            有効な入力フォルダまたはファイルが読み込まれた際、基準フォルダパスを送出する。
            メインウィンドウ側で設定（last_input_path）へ保存するために使用する。
        - warning_logged(str) -> None
            一部ファイルの除外など、処理続行可能な警告メッセージを送出する。

    メソッド:
        - get_selected_items() -> list[VideoTaskItem]
            ATOM Cam 階層ではチェック状態 (Checked) の「時」ノード配下に属する
            VideoTaskItem をすべて昇順で集約して返す。
            単体 MP4 の場合は表示中の全 VideoTaskItem を返す。
        - get_scan_result() -> ScanResult | None
            現在読み込まれている ScanResult（未読込時は None）を返す。
        - clear_input() -> None
            入力内容およびツリー表示をクリアし、input_changed を送出する。
        - set_initial_browse_dir(path: str | Path) -> None
            フォルダ／ファイル選択ダイアログの初期フォルダを設定する。
        - load_from_path(path: str | Path) -> bool
            指定パスをスキャンしてツリーへ反映する。1件以上読み込めた場合 True。
        - load_mp4_files(paths: list[str | Path]) -> bool
            複数の単体 MP4 パスをスキャンしてツリーへ反映する。1件以上読み込めた場合 True。
        - set_controls_enabled(enabled: bool) -> None
            検出実行中の操作ロック／解除を切り替える。

注意:
    本パネル単体では設定の JSON 保存を行わない（保存はメインウィンドウの責務）。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import (
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.models import ScanResult, SourceKind, VideoTaskItem
from core.scanner import scan_input_path, scan_mp4_files

_ROLE_ITEM_DATA = Qt.ItemDataRole.UserRole


class _DropZoneLabel(QLabel):
    """ドラッグ＆ドロップを受け付ける専用ラベル。"""

    paths_dropped = Signal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumHeight(64)
        self.setText(
            "ここに ATOM Cam フォルダ または MP4 ファイルをドラッグ＆ドロップ\n"
            "（日付階層フォルダ／日付フォルダ単体／複数 MP4 ファイルに対応）"
        )
        self._set_active(False)

    def _set_active(self, active: bool) -> None:
        self.setProperty("role", "dropzoneActive" if active else "dropzone")
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if not self.isEnabled():
            event.ignore()
            return
        mime = event.mimeData()
        if mime.hasUrls():
            local_urls = [u for u in mime.urls() if u.isLocalFile()]
            if local_urls:
                self._set_active(True)
                event.acceptProposedAction()
                return
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_active(False)
        if not self.isEnabled():
            event.ignore()
            return
        mime = event.mimeData()
        if not mime.hasUrls():
            event.ignore()
            return

        paths = [Path(u.toLocalFile()) for u in mime.urls() if u.isLocalFile()]
        if not paths:
            event.ignore()
            return

        event.acceptProposedAction()
        self.paths_dropped.emit(paths)


class InputPanel(QGroupBox):
    """入力ソース選択パネルウィジェット。"""

    input_changed = Signal()
    path_loaded = Signal(str)
    warning_logged = Signal(str)

    def __init__(
        self,
        initial_browse_dir: str | Path = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("1. 入力ソース選択", parent)
        self._initial_browse_dir = str(initial_browse_dir or "")
        self._scan_result: ScanResult | None = None
        self._populating_tree = False

        self._build_ui()
        self._connect_signals()
        self._update_summary_label()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        # ドラッグ＆ドロップ領域
        self._drop_zone = _DropZoneLabel(self)
        layout.addWidget(self._drop_zone)

        # 操作ボタン行
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self._btn_select_folder = QPushButton("フォルダ選択", self)
        self._btn_select_mp4 = QPushButton("MP4選択", self)
        self._btn_clear = QPushButton("クリア", self)

        btn_row.addWidget(self._btn_select_folder)
        btn_row.addWidget(self._btn_select_mp4)
        btn_row.addWidget(self._btn_clear)
        layout.addLayout(btn_row)

        # 入力ソース情報・選択件数表示
        info_row = QHBoxLayout()
        self._source_label = QLabel("未選択", self)
        self._source_label.setProperty("role", "muted")
        self._source_label.setWordWrap(True)

        self._count_label = QLabel("対象: 0 本", self)
        self._count_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        info_row.addWidget(self._source_label, 1)
        info_row.addWidget(self._count_label, 0)
        layout.addLayout(info_row)

        # 対象ツリー
        self._tree = QTreeWidget(self)
        self._tree.setColumnCount(2)
        self._tree.setHeaderLabels(["対象（日付 / 時 / ファイル）", "内訳 / 基準日時"])
        self._tree.setAlternatingRowColors(True)
        self._tree.setUniformRowHeights(True)
        self._tree.setMinimumHeight(180)

        header = self._tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)

        layout.addWidget(self._tree, 1)

        # 注記（単体 MP4 仕様・RTSP/YouTube 将来対応）
        note_label = QLabel(
            "※ 単体 MP4 はファイルの更新日時を観測開始時刻の基準として使用します。\n"
            "※ RTSP リアルタイム検出 / YouTube ライブ入力：将来対応（v1 では対象外）",
            self,
        )
        note_label.setProperty("role", "muted")
        note_label.setWordWrap(True)
        layout.addWidget(note_label)

    def _connect_signals(self) -> None:
        self._drop_zone.paths_dropped.connect(self._on_paths_dropped)
        self._btn_select_folder.clicked.connect(self._on_browse_folder)
        self._btn_select_mp4.clicked.connect(self._on_browse_mp4)
        self._btn_clear.clicked.connect(self.clear_input)
        self._tree.itemChanged.connect(self._on_tree_item_changed)

    def set_initial_browse_dir(self, path: str | Path) -> None:
        """ダイアログ初期フォルダを更新する。"""
        self._initial_browse_dir = str(path or "")

    def _resolve_browse_dir(self) -> str:
        """現在有効なダイアログ初期フォルダを返す。"""
        raw = self._initial_browse_dir.strip()
        if not raw:
            return ""
        p = Path(raw)
        if p.is_dir():
            return str(p)
        if p.is_file() and p.parent.is_dir():
            return str(p.parent)
        if p.parent.is_dir():
            return str(p.parent)
        return ""

    def set_controls_enabled(self, enabled: bool) -> None:
        """検出実行中の入力変更を禁止／許可する。"""
        self._drop_zone.setEnabled(enabled)
        self._btn_select_folder.setEnabled(enabled)
        self._btn_select_mp4.setEnabled(enabled)
        self._btn_clear.setEnabled(enabled)
        self._tree.setEnabled(enabled)

    def _on_browse_folder(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "ATOM Cam フォルダまたは MP4 フォルダを選択",
            self._resolve_browse_dir(),
        )
        if selected:
            self.load_from_path(selected)

    def _on_browse_mp4(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "MP4 ファイルを選択（複数選択可）",
            self._resolve_browse_dir(),
            "MP4 動画 (*.mp4);;すべてのファイル (*.*)",
        )
        if files:
            if len(files) == 1:
                self.load_from_path(files[0])
            else:
                self.load_mp4_files(files)

    def _on_paths_dropped(self, paths: list[Path]) -> None:
        if len(paths) == 1:
            self.load_from_path(paths[0])
            return

        # 複数ドロップ時はすべてファイルであれば MP4 一括として処理する
        if any(p.is_dir() for p in paths):
            QMessageBox.information(
                self,
                "入力の選択",
                "複数項目の同時ドロップは MP4 ファイルのみ対応しています。\n"
                "フォルダを読み込む場合は 1 つずつドロップしてください。",
            )
            return

        self.load_mp4_files(paths)

    def load_from_path(self, path: str | Path) -> bool:
        """単一フォルダまたは単体ファイルをスキャンしてツリーへ反映する。"""
        result, message = scan_input_path(path)
        return self._apply_scan_result(result, message, loaded_path=Path(path))

    def load_mp4_files(self, paths: list[str | Path]) -> bool:
        """複数の MP4 ファイルをスキャンしてツリーへ反映する。"""
        result, message = scan_mp4_files(paths)
        first_parent = Path(paths[0]).parent if paths else Path(".")
        return self._apply_scan_result(result, message, loaded_path=first_parent)

    def _apply_scan_result(
        self,
        result: ScanResult,
        message: str | None,
        loaded_path: Path,
    ) -> bool:
        # total_files > 0 なら成功扱いとし、警告文はログ通知へ回す
        if result.total_files == 0:
            QMessageBox.warning(
                self,
                "入力を読み込めませんでした",
                message or "対象となる MP4 ファイルが見つかりませんでした。",
            )
            return False

        if message:
            self.warning_logged.emit(f"警告: {message}")

        self._scan_result = result
        self._populate_tree(result)

        browse_dir = loaded_path if loaded_path.is_dir() else loaded_path.parent
        self._initial_browse_dir = str(browse_dir)
        self.path_loaded.emit(str(browse_dir))

        self._update_summary_label()
        self.input_changed.emit()
        return True

    def _populate_tree(self, result: ScanResult) -> None:
        self._populating_tree = True
        try:
            self._tree.clear()

            if result.source_kind == SourceKind.ATOMCAM:
                self._source_label.setText(f"ATOM Cam 階層: {result.root_path}")
                for date_group in result.date_groups:
                    date_item = QTreeWidgetItem(
                        self._tree,
                        [
                            date_group.date_str,
                            f"{len(date_group.hours)} 時間 / {date_group.total_files} 本",
                        ],
                    )
                    date_item.setFlags(
                        Qt.ItemFlag.ItemIsEnabled
                        | Qt.ItemFlag.ItemIsSelectable
                        | Qt.ItemFlag.ItemIsUserCheckable
                        | Qt.ItemFlag.ItemIsAutoTristate
                    )
                    date_item.setCheckState(0, Qt.CheckState.Checked)

                    for hour_group in date_group.hours:
                        hour_item = QTreeWidgetItem(
                            date_item,
                            [
                                f"{hour_group.hour_str} 時",
                                f"{hour_group.file_count} 本",
                            ],
                        )
                        hour_item.setFlags(
                            Qt.ItemFlag.ItemIsEnabled
                            | Qt.ItemFlag.ItemIsSelectable
                            | Qt.ItemFlag.ItemIsUserCheckable
                        )
                        hour_item.setCheckState(0, Qt.CheckState.Checked)
                        hour_item.setData(0, _ROLE_ITEM_DATA, hour_group.items)

                        # ファイル単位はチェックボックスを付けず、確認用子ノードとして並べる
                        for task in hour_group.items:
                            file_item = QTreeWidgetItem(
                                hour_item,
                                [
                                    task.mp4_path.name,
                                    task.base_datetime.strftime("%Y-%m-%d %H:%M")
                                    if task.base_datetime is not None
                                    else "",
                                ],
                            )
                            file_item.setFlags(
                                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                            )

                    date_item.setExpanded(True)
            else:
                self._source_label.setText(f"単体 MP4: {result.root_path}")
                for task in result.single_items:
                    base_str = (
                        f"基準: {task.base_datetime.strftime('%Y-%m-%d %H:%M:%S')}"
                        if task.base_datetime is not None
                        else "基準: 不明"
                    )
                    item = QTreeWidgetItem(
                        self._tree,
                        [task.display_label, base_str],
                    )
                    item.setFlags(
                        Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                    )
                    item.setData(0, _ROLE_ITEM_DATA, task)
        finally:
            self._populating_tree = False

    def _on_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._populating_tree or column != 0:
            return
        self._update_summary_label()
        self.input_changed.emit()

    def _update_summary_label(self) -> None:
        count = len(self.get_selected_items())
        self._count_label.setText(f"対象: {count} 本")

    def get_scan_result(self) -> ScanResult | None:
        """現在の ScanResult を返す。"""
        return self._scan_result

    def get_selected_items(self) -> list[VideoTaskItem]:
        """現在処理対象として選択されている VideoTaskItem の一覧を返す。"""
        if self._scan_result is None:
            return []

        if self._scan_result.source_kind == SourceKind.SINGLE_MP4:
            return list(self._scan_result.single_items)

        selected: list[VideoTaskItem] = []
        top_count = self._tree.topLevelItemCount()
        for i in range(top_count):
            date_item = self._tree.topLevelItem(i)
            if date_item is None:
                continue
            for j in range(date_item.childCount()):
                hour_item = date_item.child(j)
                if hour_item is None:
                    continue
                if hour_item.checkState(0) == Qt.CheckState.Checked:
                    hour_tasks = hour_item.data(0, _ROLE_ITEM_DATA)
                    if isinstance(hour_tasks, list):
                        selected.extend(hour_tasks)
        return selected

    def clear_input(self) -> None:
        """入力ツリーおよび内部状態をクリアする。"""
        self._populating_tree = True
        try:
            self._tree.clear()
        finally:
            self._populating_tree = False

        self._scan_result = None
        self._source_label.setText("未選択")
        self._update_summary_label()
        self.input_changed.emit()
