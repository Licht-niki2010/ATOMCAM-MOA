"""検出結果サムネイルギャラリーおよび CSV 書き出しパネルウィジェット。

公開 API（メインウィンドウとの接続契約）:
    シグナル:
        - preview_requested(object) -> None
            サムネイル項目がダブルクリックされた際、対応する DetectionRecord を送出する。
            拡大プレビューダイアログの起動はメインウィンドウ側の責務。
        - status_message(str) -> None
            CSV 書き出し成功・失敗などの通知メッセージを送出する。

    メソッド:
        - add_record(record: DetectionRecord) -> None
            検出結果を1件ギャラリーへ追加する（日本語パス対応でサムネイルを生成）。
        - clear_results() -> None
            表示中の全記録とサムネイル一覧を消去する。
        - get_records() -> list[DetectionRecord]
            現在保持・表示している DetectionRecord を追加順のまま返す。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.models import DetectionRecord
from services import exporter as _exporter

_THUMB_WIDTH = 192
_THUMB_HEIGHT = 108  # 16:9 サムネイル
_ROLE_RECORD = Qt.ItemDataRole.UserRole


def _call_csv_exporter(records: list[DetectionRecord], csv_path: Path) -> int:
    """services.exporter の CSV 書き出し関数を呼び出す。"""
    export_fn = getattr(_exporter, "export_records_to_csv", None) or getattr(
        _exporter, "export_detections_csv"
    )
    return int(export_fn(records, csv_path))


def _create_thumbnail_pixmap(jpg_path: Path) -> QPixmap:
    """日本語パス対応で JPG を読み込み、16:9 キャンバスに収めたサムネイルを生成する。"""
    canvas = QPixmap(_THUMB_WIDTH, _THUMB_HEIGHT)
    canvas.fill(QColor("#070A0F"))

    loaded_img: QImage | None = None
    if jpg_path.is_file():
        try:
            raw_bytes = jpg_path.read_bytes()
            candidate = QImage.fromData(QByteArray(raw_bytes))
            if not candidate.isNull():
                loaded_img = candidate
        except OSError:
            loaded_img = None

    painter = QPainter(canvas)
    try:
        if loaded_img is not None:
            pix = QPixmap.fromImage(loaded_img).scaled(
                _THUMB_WIDTH,
                _THUMB_HEIGHT,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (_THUMB_WIDTH - pix.width()) // 2
            y = (_THUMB_HEIGHT - pix.height()) // 2
            painter.drawPixmap(x, y, pix)
        else:
            painter.setPen(QColor("#90A0B7"))
            painter.drawText(
                canvas.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "プレビュー不可",
            )
    finally:
        painter.end()

    return canvas


class ResultsPanel(QGroupBox):
    """検出結果ギャラリーおよび CSV 書き出しパネル。"""

    preview_requested = Signal(object)
    status_message = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("4. 検出結果", parent)
        self._records: list[DetectionRecord] = []

        self._build_ui()
        self._connect_signals()
        self._sync_view_state()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        # 上段: 件数表示・操作ヒント・CSV書き出しボタン
        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self._count_label = QLabel("検出: 0 件", self)
        self._hint_label = QLabel(
            "※ ダブルクリックで拡大表示・切り出し MP4 再生（出力: JPG ＋ movie-*.mp4）",
            self,
        )
        self._hint_label.setProperty("role", "muted")
        self._hint_label.setWordWrap(True)

        self._btn_export_csv = QPushButton("CSV書き出し", self)
        self._btn_export_csv.setEnabled(False)

        self._btn_clear = QPushButton("結果をクリア", self)
        self._btn_clear.setToolTip("表示中の検出結果を消去します（出力済みの JPG / MP4 ファイルは削除されません）")
        self._btn_clear.setEnabled(False)

        top_row.addWidget(self._count_label, 0)
        top_row.addWidget(self._hint_label, 1)
        top_row.addWidget(self._btn_clear, 0)
        top_row.addWidget(self._btn_export_csv, 0)
        layout.addLayout(top_row)

        # 空状態案内とギャラリーリストの切り替え
        self._stack = QStackedWidget(self)

        self._empty_label = QLabel(
            "検出された候補はまだありません。\n"
            "「▶ 検出開始」を実行すると、検出された比較明合成画像（JPG）がここに並びます。",
            self,
        )
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setProperty("role", "muted")
        self._empty_label.setWordWrap(True)
        self._empty_label.setStyleSheet(
            "background-color: #0A0E15; border: 1px solid #293549; border-radius: 4px; padding: 16px;"
        )

        self._list_widget = QListWidget(self)
        self._list_widget.setViewMode(QListView.ViewMode.IconMode)
        self._list_widget.setResizeMode(QListView.ResizeMode.Adjust)
        self._list_widget.setMovement(QListView.Movement.Static)
        self._list_widget.setWrapping(True)
        self._list_widget.setWordWrap(True)
        self._list_widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._list_widget.setIconSize(QSize(_THUMB_WIDTH, _THUMB_HEIGHT))
        self._list_widget.setGridSize(QSize(_THUMB_WIDTH + 20, _THUMB_HEIGHT + 46))
        self._list_widget.setSpacing(6)
        self._list_widget.setMinimumHeight(190)

        self._stack.addWidget(self._empty_label)
        self._stack.addWidget(self._list_widget)
        layout.addWidget(self._stack, 1)

    def _connect_signals(self) -> None:
        self._list_widget.itemDoubleClicked.connect(self._on_item_double_clicked)
        self._btn_export_csv.clicked.connect(self._on_export_csv_clicked)
        self._btn_clear.clicked.connect(self._on_clear_clicked)

    def _on_clear_clicked(self) -> None:
        count = len(self._records)
        self.clear_results()
        self.status_message.emit(
            f"検出結果 {count} 件を画面からクリアしました（出力済みファイルは削除していません）"
        )

    def _sync_view_state(self) -> None:
        count = len(self._records)
        self._count_label.setText(f"検出: {count} 件")
        self._btn_export_csv.setEnabled(count > 0)
        self._btn_clear.setEnabled(count > 0)
        self._stack.setCurrentIndex(1 if count > 0 else 0)

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        record = item.data(_ROLE_RECORD)
        if isinstance(record, DetectionRecord):
            self.preview_requested.emit(record)

    def _on_export_csv_clicked(self) -> None:
        if not self._records:
            return

        first = self._records[0]
        if first.output_jpg.parent.is_dir():
            initial_dir = first.output_jpg.parent
        elif first.output_mp4.parent.is_dir():
            initial_dir = first.output_mp4.parent
        else:
            initial_dir = Path.home()

        default_path = str(initial_dir / "detections.csv")
        selected_file, _ = QFileDialog.getSaveFileName(
            self,
            "検出結果を CSV で保存",
            default_path,
            "CSV ファイル (*.csv);;すべてのファイル (*.*)",
        )
        if not selected_file:
            return

        csv_path = Path(selected_file)
        try:
            written_count = _call_csv_exporter(self._records, csv_path)
        except Exception as exc:
            err_msg = f"CSV の書き出しに失敗しました: {exc}"
            QMessageBox.warning(self, "CSV 書き出しエラー", err_msg)
            self.status_message.emit(err_msg)
            return

        self.status_message.emit(
            f"CSV を書き出しました（{written_count} 件）: {csv_path}"
        )

    def add_record(self, record: DetectionRecord) -> None:
        """検出結果を1件ギャラリーへ追加する。"""
        self._records.append(record)

        thumb = _create_thumbnail_pixmap(record.output_jpg)
        caption = f"{record.detected_at.strftime('%m/%d %H:%M:%S')}\n{record.output_jpg.name}"
        item = QListWidgetItem(QIcon(thumb), caption)
        item.setData(_ROLE_RECORD, record)
        tooltip_lines = [
            f"検出日時: {record.detected_at_str}",
            f"元動画: {record.source_mp4}",
            f"JPG: {record.output_jpg}",
            f"MP4: {record.output_mp4}",
        ]
        # v1.1: 天球較正が適用されたレコードでは座標と流星群推定もツールチップへ
        if record.start_radec is not None and record.end_radec is not None:
            tooltip_lines.append(
                f"始点 RA/Dec: {record.start_radec[0]:.3f}°, {record.start_radec[1]:+.3f}°"
            )
            tooltip_lines.append(
                f"終点 RA/Dec: {record.end_radec[0]:.3f}°, {record.end_radec[1]:+.3f}°"
            )
        if record.angular_speed_deg_s is not None:
            tooltip_lines.append(f"角速度: {record.angular_speed_deg_s:.2f} °/秒")
        # v1.2: 精密出現時刻と統合数
        if record.appeared_at is not None:
            tooltip_lines.append(
                "出現時刻: " + record.appeared_at.strftime("%H:%M:%S.%f")[:-3]
            )
        if record.merged_count > 1:
            tooltip_lines.append(f"重複統合: {record.merged_count} 件を統合")
        if record.shower_name:
            tooltip_lines.append(f"流星群推定: {record.shower_name}")
        item.setToolTip("\n".join(tooltip_lines))
        self._list_widget.addItem(item)
        self._sync_view_state()

    def clear_results(self) -> None:
        """表示中の検出結果をすべて消去する。"""
        self._records.clear()
        self._list_widget.clear()
        self._sync_view_state()

    def get_records(self) -> list[DetectionRecord]:
        """保持している DetectionRecord の一覧を追加順で返す。"""
        return list(self._records)
