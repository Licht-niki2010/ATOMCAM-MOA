"""検出画像（JPG）の拡大表示および切り出し動画（MP4）再生用モーダルダイアログ。

日本語・空白を含むファイルパスでも読み込みが失敗しないよう、
Path.read_bytes() で読み込んだバイト列から QImage.fromData() で復元する。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.models import DetectionRecord


def _load_pixmap_from_path(image_path: Path) -> tuple[QPixmap | None, str | None]:
    """日本語パス対応で画像ファイルを読み込み、(QPixmap, エラーメッセージ) を返す。"""
    if not image_path.exists() or not image_path.is_file():
        return None, f"画像ファイルが見つかりません:\n{image_path}"

    try:
        raw_bytes = image_path.read_bytes()
    except OSError as exc:
        return None, f"画像ファイルを読み込めませんでした:\n{exc}"

    qimage = QImage.fromData(QByteArray(raw_bytes))
    if qimage.isNull():
        return None, f"画像データのデコードに失敗しました:\n{image_path.name}"

    return QPixmap.fromImage(qimage), None


class ImagePreviewDialog(QDialog):
    """1件の DetectionRecord を拡大確認し、対応 MP4 を既定プレイヤーで開くダイアログ。"""

    def __init__(
        self,
        record: DetectionRecord,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._record = record
        self._raw_pixmap, self._load_error = _load_pixmap_from_path(record.output_jpg)

        self.setWindowTitle(f"検出結果プレビュー - {record.output_jpg.name}")
        self.setModal(True)
        self.resize(920, 640)
        self.setMinimumSize(560, 420)

        self._build_ui()
        self._connect_signals()
        self._render_scaled_image()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(12, 12, 12, 12)

        # 拡大画像表示エリア
        self._image_label = QLabel(self)
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Ignored,
        )
        self._image_label.setMinimumSize(480, 270)
        self._image_label.setStyleSheet(
            "background-color: #070A0F; border: 1px solid #293549; border-radius: 5px;"
        )
        layout.addWidget(self._image_label, 1)

        # 情報カード
        info_frame = QFrame(self)
        info_frame.setProperty("panelCard", True)
        info_grid = QGridLayout(info_frame)
        info_grid.setContentsMargins(10, 8, 10, 8)
        info_grid.setHorizontalSpacing(14)
        info_grid.setVerticalSpacing(4)

        lbl_time_title = QLabel("検出日時:", info_frame)
        lbl_time_title.setProperty("role", "muted")
        lbl_time_val = QLabel(self._record.detected_at_str, info_frame)

        lbl_src_title = QLabel("元動画:", info_frame)
        lbl_src_title.setProperty("role", "muted")
        lbl_src_val = QLabel(self._record.source_mp4.name, info_frame)
        lbl_src_val.setToolTip(str(self._record.source_mp4))

        lbl_jpg_title = QLabel("出力 JPG:", info_frame)
        lbl_jpg_title.setProperty("role", "muted")
        lbl_jpg_val = QLabel(self._record.output_jpg.name, info_frame)
        lbl_jpg_val.setToolTip(str(self._record.output_jpg))

        lbl_mp4_title = QLabel("切り出し MP4:", info_frame)
        lbl_mp4_title.setProperty("role", "muted")
        mp4_exists = self._record.output_mp4.is_file()
        mp4_text = (
            self._record.output_mp4.name
            if mp4_exists
            else f"{self._record.output_mp4.name}（ファイルなし）"
        )
        lbl_mp4_val = QLabel(mp4_text, info_frame)
        lbl_mp4_val.setToolTip(str(self._record.output_mp4))

        info_grid.addWidget(lbl_time_title, 0, 0)
        info_grid.addWidget(lbl_time_val, 0, 1)
        info_grid.addWidget(lbl_src_title, 0, 2)
        info_grid.addWidget(lbl_src_val, 0, 3)
        info_grid.addWidget(lbl_jpg_title, 1, 0)
        info_grid.addWidget(lbl_jpg_val, 1, 1)
        info_grid.addWidget(lbl_mp4_title, 1, 2)
        info_grid.addWidget(lbl_mp4_val, 1, 3)
        info_grid.setColumnStretch(1, 1)
        info_grid.setColumnStretch(3, 1)

        # v1.1: 天球較正が適用されたレコードでは座標・角速度・流星群推定も表示する
        rec = self._record
        extra_row = 2
        if rec.start_radec is not None and rec.end_radec is not None:
            lbl_start_title = QLabel("始点 RA/Dec:", info_frame)
            lbl_start_title.setProperty("role", "muted")
            lbl_start_val = QLabel(
                f"{rec.start_radec[0]:.3f}°, {rec.start_radec[1]:+.3f}°", info_frame
            )
            lbl_end_title = QLabel("終点 RA/Dec:", info_frame)
            lbl_end_title.setProperty("role", "muted")
            lbl_end_val = QLabel(
                f"{rec.end_radec[0]:.3f}°, {rec.end_radec[1]:+.3f}°", info_frame
            )
            info_grid.addWidget(lbl_start_title, extra_row, 0)
            info_grid.addWidget(lbl_start_val, extra_row, 1)
            info_grid.addWidget(lbl_end_title, extra_row, 2)
            info_grid.addWidget(lbl_end_val, extra_row, 3)
            extra_row += 1
        if rec.duration_sec is not None or rec.angular_speed_deg_s is not None:
            dur_text = f"{rec.duration_sec:.2f} 秒" if rec.duration_sec is not None else "-"
            spd_text = (
                f"{rec.angular_speed_deg_s:.2f} °/秒"
                if rec.angular_speed_deg_s is not None
                else "-"
            )
            lbl_dur_title = QLabel("継続時間:", info_frame)
            lbl_dur_title.setProperty("role", "muted")
            lbl_dur_val = QLabel(dur_text, info_frame)
            lbl_spd_title = QLabel("角速度:", info_frame)
            lbl_spd_title.setProperty("role", "muted")
            lbl_spd_val = QLabel(spd_text, info_frame)
            info_grid.addWidget(lbl_dur_title, extra_row, 0)
            info_grid.addWidget(lbl_dur_val, extra_row, 1)
            info_grid.addWidget(lbl_spd_title, extra_row, 2)
            info_grid.addWidget(lbl_spd_val, extra_row, 3)
            extra_row += 1
        if rec.shower_name:
            lbl_shower_title = QLabel("流星群推定:", info_frame)
            lbl_shower_title.setProperty("role", "muted")
            lbl_shower_val = QLabel(rec.shower_name, info_frame)
            lbl_shower_val.setWordWrap(True)
            info_grid.addWidget(lbl_shower_title, extra_row, 0)
            info_grid.addWidget(lbl_shower_val, extra_row, 1, 1, 3)
            extra_row += 1
        # v1.2: 精密出現・消失時刻（ミリ秒）と統合数
        if rec.appeared_at is not None:
            app_text = rec.appeared_at.strftime("%H:%M:%S.%f")[:-3]
            dis_text = (
                rec.disappeared_at.strftime("%H:%M:%S.%f")[:-3]
                if rec.disappeared_at is not None
                else "-"
            )
            lbl_app_title = QLabel("出現時刻:", info_frame)
            lbl_app_title.setProperty("role", "muted")
            lbl_app_val = QLabel(app_text, info_frame)
            lbl_dis_title = QLabel("消失時刻:", info_frame)
            lbl_dis_title.setProperty("role", "muted")
            lbl_dis_val = QLabel(dis_text, info_frame)
            info_grid.addWidget(lbl_app_title, extra_row, 0)
            info_grid.addWidget(lbl_app_val, extra_row, 1)
            info_grid.addWidget(lbl_dis_title, extra_row, 2)
            info_grid.addWidget(lbl_dis_val, extra_row, 3)
            extra_row += 1
        if rec.merged_count > 1:
            lbl_merged_title = QLabel("重複統合:", info_frame)
            lbl_merged_title.setProperty("role", "muted")
            lbl_merged_val = QLabel(
                f"{rec.merged_count} 件の候補を統合（チャンク境界またぎ）", info_frame
            )
            info_grid.addWidget(lbl_merged_title, extra_row, 0)
            info_grid.addWidget(lbl_merged_val, extra_row, 1, 1, 3)
            extra_row += 1

        layout.addWidget(info_frame, 0)

        # 操作ボタン行
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self._btn_open_mp4 = QPushButton("動画を既定プレイヤーで開く", self)
        self._btn_open_mp4.setProperty("variant", "primary")
        self._btn_open_mp4.setEnabled(mp4_exists)
        if not mp4_exists:
            self._btn_open_mp4.setToolTip("切り出し MP4 ファイルが存在しないため開けません。")

        self._btn_open_folder = QPushButton("保存先フォルダを開く", self)
        target_dir = self._resolve_output_dir()
        self._btn_open_folder.setEnabled(target_dir is not None)

        self._btn_close = QPushButton("閉じる", self)

        btn_row.addWidget(self._btn_open_mp4)
        btn_row.addWidget(self._btn_open_folder)
        btn_row.addStretch(1)
        btn_row.addWidget(self._btn_close)
        layout.addLayout(btn_row)

    def _connect_signals(self) -> None:
        self._btn_open_mp4.clicked.connect(self._on_open_mp4)
        self._btn_open_folder.clicked.connect(self._on_open_folder)
        self._btn_close.clicked.connect(self.accept)

    def _resolve_output_dir(self) -> Path | None:
        for candidate in (self._record.output_jpg.parent, self._record.output_mp4.parent):
            if candidate.exists() and candidate.is_dir():
                return candidate
        return None

    def _render_scaled_image(self) -> None:
        if self._raw_pixmap is None or self._raw_pixmap.isNull():
            self._image_label.setPixmap(QPixmap())
            self._image_label.setText(self._load_error or "画像を読み込めませんでした。")
            return

        target_w = max(100, self._image_label.width() - 8)
        target_h = max(100, self._image_label.height() - 8)
        scaled = self._raw_pixmap.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._image_label.setText("")
        self._image_label.setPixmap(scaled)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._render_scaled_image()

    def _on_open_mp4(self) -> None:
        mp4_path = self._record.output_mp4
        if not mp4_path.is_file():
            QMessageBox.warning(
                self,
                "ファイルが見つかりません",
                f"切り出し MP4 ファイルが見つかりません:\n{mp4_path}",
            )
            self._btn_open_mp4.setEnabled(False)
            return

        url = QUrl.fromLocalFile(str(mp4_path.resolve()))
        if not QDesktopServices.openUrl(url):
            QMessageBox.warning(
                self,
                "再生に失敗しました",
                f"既定のプレイヤーで動画を開けませんでした:\n{mp4_path}",
            )

    def _on_open_folder(self) -> None:
        folder = self._resolve_output_dir()
        if folder is None:
            QMessageBox.warning(
                self,
                "フォルダが見つかりません",
                "保存先フォルダが存在しません。",
            )
            self._btn_open_folder.setEnabled(False)
            return

        url = QUrl.fromLocalFile(str(folder.resolve()))
        if not QDesktopServices.openUrl(url):
            QMessageBox.warning(
                self,
                "フォルダを開けませんでした",
                f"保存先フォルダを開けませんでした:\n{folder}",
            )
