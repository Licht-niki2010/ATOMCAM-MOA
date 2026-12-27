"""星空静止画を用いた手動星同定・天球較正ダイアログモジュール。"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QDate, QDateTime, QPointF, QRectF, QTime, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import astro
from astro.astro_coords import (
    CalibrationModel,
    ObserverSite,
    StarCorrespondence,
    stars_below_horizon,
    to_utc,
)
from core.scanner import infer_capture_datetime
from services.calibration_store import (
    CalibrationSummary,
    delete_calibration,
    list_calibrations,
    save_calibration,
)


@dataclass
class _ControlPoint:
    """画像上のクリック点と割り当てられた星情報を保持する内部データ。"""

    pixel_x: float
    pixel_y: float
    star_name: str = ""
    ra_deg: float | None = None
    dec_deg: float | None = None

    @property
    def is_assigned(self) -> bool:
        return self.ra_deg is not None and self.dec_deg is not None


def load_bright_stars_catalog() -> list[dict[str, Any]]:
    """astro パッケージ内の bright_stars.json を等級順で読み込む。失敗時は空リストを返す。"""
    try:
        catalog_path = Path(astro.__file__).resolve().parent / "bright_stars.json"
        if not catalog_path.exists() or not catalog_path.is_file():
            return []

        raw = json.loads(catalog_path.read_text(encoding="utf-8"))
        stars = raw.get("stars", []) if isinstance(raw, dict) else []
        if not isinstance(stars, list):
            return []

        valid_stars: list[dict[str, Any]] = []
        for entry in stars:
            if not isinstance(entry, dict):
                continue
            try:
                valid_stars.append(
                    {
                        "name_ja": str(entry.get("name_ja", "")),
                        "name_en": str(entry.get("name_en", "")),
                        "ra_deg": float(entry["ra_deg"]),
                        "dec_deg": float(entry["dec_deg"]),
                        "mag": float(entry.get("mag", 99.0)),
                    }
                )
            except (KeyError, TypeError, ValueError):
                continue
        valid_stars.sort(key=lambda item: item["mag"])
        return valid_stars
    except Exception:
        return []


class _StarImageCanvas(QWidget):
    """アスペクト比を保って星空画像と番号付き基準点マーカーを描画するキャンバス。"""

    point_clicked = Signal(float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image: QImage | None = None
        self._points: list[_ControlPoint] = []
        self._selected_index: int | None = None
        self.setMinimumSize(460, 340)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def set_image(self, image: QImage | None) -> None:
        self._image = image
        self.update()

    def set_points(
        self,
        points: list[_ControlPoint],
        selected_index: int | None,
    ) -> None:
        self._points = points
        self._selected_index = selected_index
        self.update()

    def _compute_draw_rect(self) -> QRectF:
        """描画領域を計算する。描画変換とクリック変換で必ず同じ式を使用する。"""
        if self._image is None or self._image.isNull():
            return QRectF()
        img_w = float(self._image.width())
        img_h = float(self._image.height())
        if img_w <= 0.0 or img_h <= 0.0:
            return QRectF()

        avail = QRectF(self.rect()).adjusted(4.0, 4.0, -4.0, -4.0)
        if avail.width() <= 1.0 or avail.height() <= 1.0:
            return QRectF()

        scale = min(avail.width() / img_w, avail.height() / img_h)
        draw_w = img_w * scale
        draw_h = img_h * scale
        left = avail.x() + (avail.width() - draw_w) * 0.5
        top = avail.y() + (avail.height() - draw_h) * 0.5
        return QRectF(left, top, draw_w, draw_h)

    def image_to_widget(self, pixel_x: float, pixel_y: float) -> QPointF | None:
        """元画像ピクセル座標をウィジェット座標へ変換する。"""
        draw_rect = self._compute_draw_rect()
        if draw_rect.isNull() or self._image is None:
            return None
        img_w = float(self._image.width())
        img_h = float(self._image.height())
        wx = draw_rect.x() + (pixel_x / img_w) * draw_rect.width()
        wy = draw_rect.y() + (pixel_y / img_h) * draw_rect.height()
        return QPointF(wx, wy)

    def widget_to_image(self, widget_x: float, widget_y: float) -> tuple[float, float] | None:
        """ウィジェット座標を元画像ピクセル座標へ変換する。画像外は None。"""
        draw_rect = self._compute_draw_rect()
        if draw_rect.isNull() or self._image is None:
            return None
        pos = QPointF(widget_x, widget_y)
        if not draw_rect.contains(pos):
            return None
        img_w = float(self._image.width())
        img_h = float(self._image.height())
        px = (pos.x() - draw_rect.x()) / draw_rect.width() * img_w
        py = (pos.y() - draw_rect.y()) / draw_rect.height() * img_h
        px = max(0.0, min(img_w, px))
        py = max(0.0, min(img_h, py))
        return px, py

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._image is not None:
            pos = event.position()
            converted = self.widget_to_image(pos.x(), pos.y())
            if converted is not None:
                self.point_clicked.emit(converted[0], converted[1])
                event.accept()
                return
        super().mousePressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        painter.fillRect(self.rect(), QColor("#0f172a"))
        if self._image is None or self._image.isNull():
            painter.setPen(QColor("#94a3b8"))
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "「画像を開く...」から星空の静止画（JPG / PNG）を読み込んでください。\n"
                "画像上の明るい星をクリックすると基準点が追加されます。",
            )
            return
        draw_rect = self._compute_draw_rect()
        painter.drawImage(draw_rect, self._image)

        font = QFont(self.font())
        font.setPointSize(9)
        font.setBold(True)
        painter.setFont(font)
        for idx, pt in enumerate(self._points):
            wpt = self.image_to_widget(pt.pixel_x, pt.pixel_y)
            if wpt is None:
                continue
            is_selected = idx == self._selected_index
            if is_selected:
                color = QColor("#facc15")
            elif pt.is_assigned:
                color = QColor("#22d3ee")
            else:
                color = QColor("#fb923c")

            radius = 8.0 if is_selected else 6.0
            cross = radius + 4.0
            # 視認性向上のため黒縁を描画してから色付きマーカーを重ねる
            painter.setPen(QPen(QColor("#000000"), 3.0))
            painter.drawEllipse(wpt, radius, radius)
            painter.drawLine(QPointF(wpt.x() - cross, wpt.y()), QPointF(wpt.x() + cross, wpt.y()))
            painter.drawLine(QPointF(wpt.x(), wpt.y() - cross), QPointF(wpt.x(), wpt.y() + cross))

            painter.setPen(QPen(color, 1.8 if not is_selected else 2.4))
            painter.drawEllipse(wpt, radius, radius)
            painter.drawLine(QPointF(wpt.x() - cross, wpt.y()), QPointF(wpt.x() + cross, wpt.y()))
            painter.drawLine(QPointF(wpt.x(), wpt.y() - cross), QPointF(wpt.x(), wpt.y() + cross))

            label_text = f"#{idx + 1} "
            if pt.star_name:
                label_text = f"#{idx + 1} {pt.star_name} "
            text_x = wpt.x() + radius + 5.0
            text_y = wpt.y() - radius - 2.0
            painter.setPen(QColor("#000000"))
            painter.drawText(QPointF(text_x + 1.0, text_y + 1.0), label_text)
            painter.setPen(color)
            painter.drawText(QPointF(text_x, text_y), label_text)


# 撮影日時が「未設定」であることを表す番兵値（QDateTimeEdit の最小値と同一）
_OBS_DT_UNSET = QDateTime(QDate(1990, 1, 1), QTime(0, 0, 0))


class CalibrationDialog(QDialog):
    """星空静止画から手動で星を同定し、天球較正プロファイルを作成・管理するダイアログ。"""

    profiles_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("天球較正")
        self.resize(1180, 780)
        self.setMinimumSize(940, 640)

        self._image: QImage | None = None
        self._image_path: Path | None = None
        self._points: list[_ControlPoint] = []
        self._fitted_model: CalibrationModel | None = None
        self._last_saved_profile_name: str | None = None
        self._setting_obs_datetime = False
        self._catalog_stars: list[dict[str, Any]] = load_bright_stars_catalog()

        self._build_ui()
        self._populate_star_combo()
        self._refresh_profiles_list()
        self._update_button_states()

    @property
    def last_saved_profile_name(self) -> str | None:
        """直近に保存成功したプロファイル名を返す。"""
        return self._last_saved_profile_name

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(10)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        root_layout.addWidget(splitter, 1)
        # 左ペイン: 画像操作バー + 星空キャンバス
        left_pane = QWidget(splitter)
        left_layout = QVBoxLayout(left_pane)
        left_layout.setContentsMargins(0, 0, 6, 0)
        left_layout.setSpacing(8)

        image_bar = QHBoxLayout()
        self.open_image_btn = QPushButton("画像を開く...", left_pane)
        self.open_image_btn.clicked.connect(self._on_open_image)
        image_bar.addWidget(self.open_image_btn)

        self.image_info_label = QLabel("画像未読込", left_pane)
        self.image_info_label.setWordWrap(True)
        image_bar.addWidget(self.image_info_label, 1)
        left_layout.addLayout(image_bar)

        self.image_canvas = _StarImageCanvas(left_pane)
        self.image_canvas.point_clicked.connect(self._on_canvas_point_clicked)
        left_layout.addWidget(self.image_canvas, 1)

        hint_label = QLabel(
            "使い方: ① 静止画を開く → ② 画像上の星を6個以上クリック → "
            "③ 右側で各点に星（または RA/Dec）を割り当て → ④ 観測地と撮影日時を入力して「較正を実行」",
            left_pane,
        )
        hint_label.setWordWrap(True)
        left_layout.addWidget(hint_label)

        splitter.addWidget(left_pane)
        # 右ペイン: スクロール可能な操作パネル群
        right_scroll = QScrollArea(splitter)
        right_scroll.setWidgetResizable(True)
        right_container = QWidget(right_scroll)
        right_layout = QVBoxLayout(right_container)
        right_layout.setContentsMargins(6, 0, 6, 0)
        right_layout.setSpacing(10)
        # 1. 基準点リスト
        points_group = QGroupBox("1. 基準点リスト（6点以上推奨・全画面に散らす）", right_container)
        points_layout = QVBoxLayout(points_group)

        self.points_table = QTableWidget(0, 4, points_group)
        self.points_table.setHorizontalHeaderLabels(["#", "ピクセル (x, y)", "星名", "RA / Dec (度)"])
        self.points_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.points_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.points_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.points_table.verticalHeader().setVisible(False)
        self.points_table.setMinimumHeight(140)
        header = self.points_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.points_table.itemSelectionChanged.connect(self._on_point_selection_changed)
        points_layout.addWidget(self.points_table)

        points_btn_row = QHBoxLayout()
        self.remove_point_btn = QPushButton("選択点を削除", points_group)
        self.remove_point_btn.setProperty("variant", "danger")
        self.remove_point_btn.clicked.connect(self._on_remove_selected_point)
        points_btn_row.addWidget(self.remove_point_btn)

        self.clear_points_btn = QPushButton("全点をクリア", points_group)
        self.clear_points_btn.clicked.connect(self._on_clear_points)
        points_btn_row.addWidget(self.clear_points_btn)
        points_btn_row.addStretch(1)
        points_layout.addLayout(points_btn_row)
        right_layout.addWidget(points_group)
        # 2. 星の割り当て
        assign_group = QGroupBox("2. 選択中の基準点へ星を割り当て", right_container)
        assign_layout = QVBoxLayout(assign_group)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("カタログ検索:", assign_group))
        self.star_filter_edit = QLineEdit(assign_group)
        self.star_filter_edit.setPlaceholderText("和名 / 英名で絞り込み（空で全件・等級順）")
        self.star_filter_edit.textChanged.connect(self._on_star_filter_changed)
        filter_row.addWidget(self.star_filter_edit, 1)
        assign_layout.addLayout(filter_row)

        catalog_row = QHBoxLayout()
        self.star_combo = QComboBox(assign_group)
        catalog_row.addWidget(self.star_combo, 1)
        self.assign_catalog_btn = QPushButton("カタログから割り当て", assign_group)
        self.assign_catalog_btn.clicked.connect(self._on_assign_from_catalog)
        catalog_row.addWidget(self.assign_catalog_btn)
        assign_layout.addLayout(catalog_row)

        manual_form = QFormLayout()
        self.manual_name_edit = QLineEdit(assign_group)
        self.manual_name_edit.setPlaceholderText("例: 任意の星名（省略可）")
        manual_form.addRow("星名:", self.manual_name_edit)

        manual_coord_row = QHBoxLayout()
        self.manual_ra_edit = QLineEdit(assign_group)
        self.manual_ra_edit.setPlaceholderText("RA (0〜360)")
        manual_coord_row.addWidget(self.manual_ra_edit)

        self.manual_dec_edit = QLineEdit(assign_group)
        self.manual_dec_edit.setPlaceholderText("Dec (-90〜+90)")
        manual_coord_row.addWidget(self.manual_dec_edit)

        self.assign_manual_btn = QPushButton("RA/Dec 手入力で割り当て", assign_group)
        self.assign_manual_btn.clicked.connect(self._on_assign_manual)
        manual_coord_row.addWidget(self.assign_manual_btn)
        manual_form.addRow("RA / Dec (度):", manual_coord_row)
        assign_layout.addLayout(manual_form)
        right_layout.addWidget(assign_group)
        # 3. 観測地と撮影日時
        site_group = QGroupBox("3. 観測地・静止画の撮影日時", right_container)
        site_form = QFormLayout(site_group)

        self.site_name_edit = QLineEdit(site_group)
        self.site_name_edit.setPlaceholderText("例: 自宅ベランダ（任意）")
        self.site_name_edit.textChanged.connect(self._on_calibration_inputs_changed)
        site_form.addRow("観測地名:", self.site_name_edit)

        self.latitude_edit = QLineEdit(site_group)
        self.latitude_edit.setPlaceholderText("例: 35.6762（北緯は正、南緯は負）")
        self.latitude_edit.textChanged.connect(self._on_calibration_inputs_changed)
        site_form.addRow("緯度 (度):", self.latitude_edit)

        self.longitude_edit = QLineEdit(site_group)
        self.longitude_edit.setPlaceholderText("例: 139.6503（東経は正、西経は負）")
        self.longitude_edit.textChanged.connect(self._on_calibration_inputs_changed)
        site_form.addRow("経度 (度):", self.longitude_edit)

        self.tz_offset_spin = QDoubleSpinBox(site_group)
        self.tz_offset_spin.setRange(-12.0, 14.0)
        self.tz_offset_spin.setSingleStep(0.5)
        self.tz_offset_spin.setDecimals(1)
        self.tz_offset_spin.setValue(9.0)
        self.tz_offset_spin.setSuffix(" 時間")
        self.tz_offset_spin.valueChanged.connect(self._on_calibration_inputs_changed)
        site_form.addRow("UTC 時差:", self.tz_offset_spin)

        # 撮影日時は「現在時刻」を既定にせず、ファイル名/ATOM パスから推定できた場合のみ自動設定する。
        # 推定できない場合は未設定のままとし、明示入力があるまで較正を実行できない。
        self.obs_datetime_edit = QDateTimeEdit(site_group)
        self.obs_datetime_edit.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
        self.obs_datetime_edit.setCalendarPopup(True)
        self.obs_datetime_edit.setMinimumDateTime(_OBS_DT_UNSET)
        self.obs_datetime_edit.setDateTime(_OBS_DT_UNSET)
        self.obs_datetime_edit.setSpecialValueText("未設定（入力必須）")
        self.obs_datetime_edit.dateTimeChanged.connect(self._on_obs_datetime_changed)
        site_form.addRow("撮影日時 (現地時刻):", self.obs_datetime_edit)
        self.obs_datetime_note = QLabel("画像を読み込むとファイル名から撮影日時を推定します。", site_group)
        self.obs_datetime_note.setWordWrap(True)
        site_form.addRow("", self.obs_datetime_note)
        right_layout.addWidget(site_group)
        # 4. 較正実行・保存
        calib_group = QGroupBox("4. 較正実行・プロファイル保存", right_container)
        calib_layout = QVBoxLayout(calib_group)

        run_row = QHBoxLayout()
        self.run_calibration_btn = QPushButton("較正を実行", calib_group)
        self.run_calibration_btn.setProperty("variant", "primary")
        self.run_calibration_btn.clicked.connect(self._on_run_calibration)
        run_row.addWidget(self.run_calibration_btn)

        self.assigned_count_label = QLabel("割り当て済み: 0 / 6点以上必要", calib_group)
        run_row.addWidget(self.assigned_count_label, 1)
        calib_layout.addLayout(run_row)

        self.calibration_result_label = QLabel("未較正", calib_group)
        self.calibration_result_label.setWordWrap(True)
        calib_layout.addWidget(self.calibration_result_label)

        save_row = QHBoxLayout()
        self.profile_name_edit = QLineEdit(calib_group)
        self.profile_name_edit.setPlaceholderText("プロファイル名（例: ベランダ_北東）")
        save_row.addWidget(self.profile_name_edit, 1)

        self.save_btn = QPushButton("プロファイル保存", calib_group)
        self.save_btn.setProperty("variant", "primary")
        self.save_btn.clicked.connect(self._on_save_profile)
        save_row.addWidget(self.save_btn)
        calib_layout.addLayout(save_row)

        self.save_status_label = QLabel("", calib_group)
        self.save_status_label.setWordWrap(True)
        calib_layout.addWidget(self.save_status_label)
        right_layout.addWidget(calib_group)
        # 5. 保存済みプロファイル一覧
        profiles_group = QGroupBox("5. 保存済み較正プロファイル", right_container)
        profiles_layout = QVBoxLayout(profiles_group)

        self.profiles_list = QListWidget(profiles_group)
        self.profiles_list.setMinimumHeight(110)
        self.profiles_list.itemSelectionChanged.connect(self._update_button_states)
        profiles_layout.addWidget(self.profiles_list)

        profiles_btn_row = QHBoxLayout()
        self.delete_profile_btn = QPushButton("選択プロファイルを削除", profiles_group)
        self.delete_profile_btn.setProperty("variant", "danger")
        self.delete_profile_btn.clicked.connect(self._on_delete_profile)
        profiles_btn_row.addWidget(self.delete_profile_btn)
        profiles_btn_row.addStretch(1)
        profiles_layout.addLayout(profiles_btn_row)
        right_layout.addWidget(profiles_group)

        right_layout.addStretch(1)
        right_scroll.setWidget(right_container)
        splitter.addWidget(right_scroll)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        # 下部閉じるボタン
        bottom_row = QHBoxLayout()
        bottom_row.addStretch(1)
        self.close_btn = QPushButton("閉じる", self)
        self.close_btn.clicked.connect(self.accept)
        bottom_row.addWidget(self.close_btn)
        root_layout.addLayout(bottom_row)

    def _populate_star_combo(self, filter_text: str = "") -> None:
        query = filter_text.strip().lower()
        self.star_combo.clear()
        if not self._catalog_stars:
            self.star_combo.addItem("（カタログ未読込 / 手入力を使用）", None)
            return
        for star in self._catalog_stars:
            name_ja = star["name_ja"]
            name_en = star["name_en"]
            if query and query not in name_ja.lower() and query not in name_en.lower():
                continue
            label = (
                f"{name_ja} ({name_en}) [{star['mag']:+.2f} 等] "
                f"RA {star['ra_deg']:.2f}° / Dec {star['dec_deg']:+.2f}°"
            )
            self.star_combo.addItem(label, star)
        if self.star_combo.count() == 0:
            self.star_combo.addItem("（一致する星がありません）", None)

    def _on_star_filter_changed(self, text: str) -> None:
        self._populate_star_combo(text)
        self._update_button_states()

    def _on_open_image(self) -> None:
        file_path_str, _ = QFileDialog.getOpenFileName(
            self,
            "星空の静止画を選択",
            str(self._image_path.parent) if self._image_path is not None else "",
            "画像ファイル (*.jpg *.jpeg *.png);;すべてのファイル (*.*)",
        )
        if not file_path_str:
            return
        path = Path(file_path_str)
        if not self.load_image_file(path):
            QMessageBox.warning(
                self,
                "画像読み込みエラー",
                f"画像を読み込めませんでした:\n{path}",
            )

    def load_image_file(self, path: Path) -> bool:
        """日本語パスでも壊れないようバイト列経由で画像を読み込む。"""
        try:
            raw_bytes = path.read_bytes()
        except OSError:
            return False
        image = QImage.fromData(raw_bytes)
        if image.isNull() or image.width() <= 0 or image.height() <= 0:
            return False
        self._image = image
        self._image_path = path
        self._estimate_observation_datetime(path)
        self._points.clear()
        self._invalidate_fit()
        self.image_info_label.setText(f"{path.name} ({image.width()} x {image.height()} px)")
        self.image_canvas.set_image(image)
        self._refresh_points_table()
        self._update_button_states()
        return True

    def has_observation_datetime(self) -> bool:
        """撮影日時が設定済み（推定または明示入力）かどうか。"""
        return self.obs_datetime_edit.dateTime() > self.obs_datetime_edit.minimumDateTime()

    def _estimate_observation_datetime(self, path: Path) -> None:
        """画像パスから撮影日時を推定して設定する。推定できなければ未設定へ戻す。"""
        inferred = infer_capture_datetime(path)
        self._setting_obs_datetime = True
        try:
            if inferred is None:
                self.obs_datetime_edit.setDateTime(_OBS_DT_UNSET)
                self.obs_datetime_note.setStyleSheet("color: #fbbf24;")
                self.obs_datetime_note.setText(
                    "警告: ファイル名・パスから撮影日時を推定できません。"
                    "現地時刻で明示的に入力してください（入力するまで較正を実行できません）。"
                )
            else:
                dt, basis = inferred
                self.obs_datetime_edit.setDateTime(
                    QDateTime(
                        QDate(dt.year, dt.month, dt.day),
                        QTime(dt.hour, dt.minute, dt.second),
                    )
                )
                self.obs_datetime_note.setStyleSheet("")
                self.obs_datetime_note.setText(
                    f"{basis}から推定しました。実際の撮影日時と異なる場合は修正してください。"
                )
        finally:
            self._setting_obs_datetime = False

    def _on_obs_datetime_changed(self) -> None:
        if not self._setting_obs_datetime:
            if self.has_observation_datetime():
                self.obs_datetime_note.setStyleSheet("")
                self.obs_datetime_note.setText("撮影日時: 手入力")
        self._on_calibration_inputs_changed()
        self._update_button_states()

    def _invalidate_fit(self) -> None:
        self._fitted_model = None
        self.calibration_result_label.setStyleSheet("")
        self.calibration_result_label.setText("未較正")
        self.save_status_label.setStyleSheet("")
        self.save_status_label.setText("")

    def _on_calibration_inputs_changed(self) -> None:
        if self._fitted_model is not None:
            self._invalidate_fit()
            self._update_button_states()

    def _on_canvas_point_clicked(self, pixel_x: float, pixel_y: float) -> None:
        self._points.append(_ControlPoint(pixel_x=pixel_x, pixel_y=pixel_y))
        self._invalidate_fit()
        new_index = len(self._points) - 1
        self._refresh_points_table(select_index=new_index)
        self._update_button_states()

    def _selected_point_index(self) -> int | None:
        selected_rows = self.points_table.selectionModel().selectedRows()
        if not selected_rows:
            return None
        row = selected_rows[0].row()
        if 0 <= row < len(self._points):
            return row
        return None

    def _refresh_points_table(self, select_index: int | None = None) -> None:
        self.points_table.blockSignals(True)
        try:
            self.points_table.setRowCount(len(self._points))
            for idx, pt in enumerate(self._points):
                num_item = QTableWidgetItem(str(idx + 1))
                px_item = QTableWidgetItem(f"({pt.pixel_x:.1f}, {pt.pixel_y:.1f})")
                name_item = QTableWidgetItem(pt.star_name or "（未割り当て）")
                coord_text = (
                    f"{pt.ra_deg:.3f}°, {pt.dec_deg:+.3f}°" if pt.is_assigned else "-"
                )
                coord_item = QTableWidgetItem(coord_text)

                self.points_table.setItem(idx, 0, num_item)
                self.points_table.setItem(idx, 1, px_item)
                self.points_table.setItem(idx, 2, name_item)
                self.points_table.setItem(idx, 3, coord_item)
            if select_index is not None and 0 <= select_index < len(self._points):
                self.points_table.selectRow(select_index)
        finally:
            self.points_table.blockSignals(False)

        self.image_canvas.set_points(self._points, self._selected_point_index())
        assigned_count = sum(1 for pt in self._points if pt.is_assigned)
        self.assigned_count_label.setText(f"割り当て済み: {assigned_count} / 6点以上必要")

    def _on_point_selection_changed(self) -> None:
        idx = self._selected_point_index()
        self.image_canvas.set_points(self._points, idx)
        if idx is not None:
            pt = self._points[idx]
            if pt.is_assigned:
                self.manual_name_edit.setText(pt.star_name)
                self.manual_ra_edit.setText(f"{pt.ra_deg:.4f}")
                self.manual_dec_edit.setText(f"{pt.dec_deg:.4f}")
        self._update_button_states()

    def _on_remove_selected_point(self) -> None:
        idx = self._selected_point_index()
        if idx is None:
            return
        del self._points[idx]
        self._invalidate_fit()
        next_idx = min(idx, len(self._points) - 1) if self._points else None
        self._refresh_points_table(select_index=next_idx)
        self._update_button_states()

    def _on_clear_points(self) -> None:
        if not self._points:
            return
        self._points.clear()
        self._invalidate_fit()
        self._refresh_points_table()
        self._update_button_states()

    def _on_assign_from_catalog(self) -> None:
        idx = self._selected_point_index()
        if idx is None:
            return
        star_data = self.star_combo.currentData()
        if not isinstance(star_data, dict):
            return
        pt = self._points[idx]
        pt.star_name = star_data["name_ja"] or star_data["name_en"]
        pt.ra_deg = float(star_data["ra_deg"])
        pt.dec_deg = float(star_data["dec_deg"])

        self._invalidate_fit()
        self._refresh_points_table(select_index=idx)
        self._on_point_selection_changed()

    def _on_assign_manual(self) -> None:
        idx = self._selected_point_index()
        if idx is None:
            return
        ra_text = self.manual_ra_edit.text().strip()
        dec_text = self.manual_dec_edit.text().strip()
        try:
            ra_deg = float(ra_text)
            dec_deg = float(dec_text)
        except ValueError:
            self._set_calibration_message(
                "警告: 手入力の RA / Dec には有効な数値を入力してください。",
                is_error=True,
            )
            return
        if not (math.isfinite(ra_deg) and 0.0 <= ra_deg <= 360.0):
            self._set_calibration_message(
                "警告: RA（赤経）は 0.0〜360.0 度の範囲で入力してください。",
                is_error=True,
            )
            return
        if not (math.isfinite(dec_deg) and -90.0 <= dec_deg <= 90.0):
            self._set_calibration_message(
                "警告: Dec（赤緯）は -90.0〜+90.0 度の範囲で入力してください。",
                is_error=True,
            )
            return
        name_text = self.manual_name_edit.text().strip() or f"手動点#{idx + 1}"
        pt = self._points[idx]
        pt.star_name = name_text
        pt.ra_deg = ra_deg
        pt.dec_deg = dec_deg

        self._invalidate_fit()
        self._refresh_points_table(select_index=idx)
        self._update_button_states()

    def _set_calibration_message(self, message: str, is_error: bool) -> None:
        if is_error:
            self.calibration_result_label.setStyleSheet("color: #f87171;")
        else:
            self.calibration_result_label.setStyleSheet("color: #4ade80;")
        self.calibration_result_label.setText(message)

    def _set_save_message(self, message: str, is_error: bool) -> None:
        if is_error:
            self.save_status_label.setStyleSheet("color: #f87171;")
        else:
            self.save_status_label.setStyleSheet("color: #4ade80;")
        self.save_status_label.setText(message)

    def _parse_observer_site(self) -> ObserverSite | None:
        lat_text = self.latitude_edit.text().strip()
        lon_text = self.longitude_edit.text().strip()
        if not lat_text or not lon_text:
            self._set_calibration_message(
                "警告: 観測地の緯度・経度を入力してください。",
                is_error=True,
            )
            return None
        try:
            lat_deg = float(lat_text)
            lon_deg = float(lon_text)
        except ValueError:
            self._set_calibration_message(
                "警告: 観測地の緯度・経度には有効な数値を入力してください。",
                is_error=True,
            )
            return None
        if not (math.isfinite(lat_deg) and -90.0 <= lat_deg <= 90.0):
            self._set_calibration_message(
                "警告: 緯度は -90.0〜+90.0 度の範囲で入力してください。",
                is_error=True,
            )
            return None
        if not (math.isfinite(lon_deg) and -180.0 <= lon_deg <= 360.0):
            self._set_calibration_message(
                "警告: 経度は -180.0〜+360.0 度の範囲で入力してください。",
                is_error=True,
            )
            return None
        return ObserverSite(
            latitude_deg=lat_deg,
            longitude_deg=lon_deg,
            timezone_offset_hours=float(self.tz_offset_spin.value()),
            name=self.site_name_edit.text().strip(),
        )

    def _get_observation_utc(self, tz_offset_hours: float) -> datetime:
        qdt = self.obs_datetime_edit.dateTime()
        if hasattr(qdt, "toPython"):
            local_dt = qdt.toPython()
        else:
            d = qdt.date()
            t = qdt.time()
            local_dt = datetime(
                d.year(),
                d.month(),
                d.day(),
                t.hour(),
                t.minute(),
                t.second(),
            )
        if local_dt.tzinfo is not None:
            local_dt = local_dt.replace(tzinfo=None)
        return to_utc(local_dt, tz_offset_hours)

    def _on_run_calibration(self) -> None:
        if self._image is None:
            return
        assigned_points = [pt for pt in self._points if pt.is_assigned]
        if len(assigned_points) < 6:
            self._set_calibration_message(
                "警告: 較正には星を割り当てた基準点が6個以上必要です。",
                is_error=True,
            )
            return
        if not self.has_observation_datetime():
            self._set_calibration_message(
                "警告: 撮影日時が未設定です。現地時刻で撮影日時を入力してください。",
                is_error=True,
            )
            return
        site = self._parse_observer_site()
        if site is None:
            return
        obs_utc = self._get_observation_utc(site.timezone_offset_hours)
        correspondences = [
            StarCorrespondence(
                star_name=pt.star_name or f"Star#{idx + 1}",
                pixel_x=pt.pixel_x,
                pixel_y=pt.pixel_y,
                ra_deg=float(pt.ra_deg),  # type: ignore[arg-type]
                dec_deg=float(pt.dec_deg),  # type: ignore[arg-type]
            )
            for idx, pt in enumerate(assigned_points)
        ]
        try:
            model = CalibrationModel.fit_from_stars(
                stars=correspondences,
                image_width=self._image.width(),
                image_height=self._image.height(),
                site=site,
                calibrated_at_utc=obs_utc,
                degree=None,
                profile_name=self.profile_name_edit.text().strip(),
            )
        except ValueError as exc:
            self._fitted_model = None
            self._set_calibration_message(f"警告: 較正に失敗しました: {exc}", is_error=True)
            self._update_button_states()
            return
        except Exception as exc:
            self._fitted_model = None
            self._set_calibration_message(
                f"警告: 較正中に予期しないエラーが発生しました: {exc}",
                is_error=True,
            )
            self._update_button_states()
            return
        self._fitted_model = model
        summary = model.summary
        message = (
            f"較正成功: 次数={summary.degree}次 / 星数={summary.star_count}個 / "
            f"RMS={summary.rms_error_deg:.3f}° / 最大残差={summary.max_error_deg:.3f}°"
        )
        below = stars_below_horizon(correspondences, site, obs_utc)
        if below:
            names = ", ".join(f"{name}(高度 {alt:.1f}°)" for name, alt in below)
            message += (
                f"\n警告: 地平線下の基準星があります: {names}。"
                "撮影日時・UTC 時差・観測地（緯度経度の符号）を確認してください。"
            )
        self._set_calibration_message(message, is_error=bool(below))
        self._update_button_states()

    def _on_save_profile(self) -> None:
        if self._fitted_model is None:
            return
        name = self.profile_name_edit.text().strip()
        if not name:
            self._set_save_message("警告: プロファイル名を入力してください。", is_error=True)
            return
        ok, message = save_calibration(self._fitted_model, name)
        self._set_save_message(message, is_error=not ok)
        if ok:
            self._last_saved_profile_name = name
            self._refresh_profiles_list()
            self.profiles_changed.emit()

    def _format_profile_summary(self, summary: CalibrationSummary) -> str:
        if summary.error:
            return f"{summary.name} [エラー: {summary.error}]"
        cal_dt = summary.calibrated_at
        if isinstance(cal_dt, datetime):
            cal_str = cal_dt.strftime("%Y-%m-%d %H:%M")
        elif cal_dt:
            cal_str = str(cal_dt)
        else:
            cal_str = "-"
        star_str = str(summary.star_count) if summary.star_count is not None else "-"
        deg_str = f"{summary.degree}次" if summary.degree is not None else "-"
        rms_str = f"{summary.rms_deg:.3f}°" if summary.rms_deg is not None else "-"
        return f"{summary.name} (星数: {star_str} / {deg_str} / RMS: {rms_str} / 較正: {cal_str})"

    def _refresh_profiles_list(self) -> None:
        self.profiles_list.clear()
        for summary in list_calibrations():
            item = QListWidgetItem(self._format_profile_summary(summary))
            item.setData(Qt.ItemDataRole.UserRole, summary.name)
            if summary.error:
                item.setForeground(QColor("#f87171"))
            self.profiles_list.addItem(item)
        self._update_button_states()

    def selected_saved_profile_name(self) -> str | None:
        """保存済みプロファイル一覧で現在選択中のプロファイル名を返す。"""
        current = self.profiles_list.currentItem()
        if current is None:
            return None
        name = current.data(Qt.ItemDataRole.UserRole)
        return str(name) if name else None

    def _on_delete_profile(self) -> None:
        name = self.selected_saved_profile_name()
        if not name:
            return
        answer = QMessageBox.question(
            self,
            "削除の確認",
            f"較正プロファイル「{name}」を削除しますか？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        ok, message = delete_calibration(name)
        self._set_save_message(message, is_error=not ok)
        if ok:
            self._refresh_profiles_list()
            self.profiles_changed.emit()

    def _update_button_states(self) -> None:
        has_image = self._image is not None
        has_point_sel = self._selected_point_index() is not None
        has_points = len(self._points) > 0
        assigned_count = sum(1 for pt in self._points if pt.is_assigned)
        has_valid_catalog = isinstance(self.star_combo.currentData(), dict)
        has_fitted = self._fitted_model is not None
        has_profile_sel = self.selected_saved_profile_name() is not None
        self.remove_point_btn.setEnabled(has_image and has_point_sel)
        self.clear_points_btn.setEnabled(has_image and has_points)
        self.assign_catalog_btn.setEnabled(has_image and has_point_sel and has_valid_catalog)
        self.assign_manual_btn.setEnabled(has_image and has_point_sel)
        self.run_calibration_btn.setEnabled(
            has_image and assigned_count >= 6 and self.has_observation_datetime()
        )
        self.save_btn.setEnabled(has_image and has_fitted)
        self.delete_profile_btn.setEnabled(has_profile_sel)
