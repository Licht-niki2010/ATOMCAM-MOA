"""検出・出力設定パネルおよびマスク画像プレビューウィジェット。

公開 API（メインウィンドウとの接続契約）:
    シグナル:
        - settings_changed() -> None
            ユーザー操作によって設定項目が変更された際のみ送出される。
            apply_settings() によるプログラム的な反映時には送出されない。
            メインウィンドウ側でこのシグナルを受信し、JSON 自動保存を行う。

    メソッド:
        - get_config() -> DetectionConfig
            現在の UI 入力値から core.models.DetectionConfig を構築して返す。
            カスタムマスク欄が未選択（空）の場合は custom_mask_path=None とする
            （フォールバック処理は detector_adapter 側の責務）。
        - apply_settings(settings: AppSettings) -> None
            AppSettings の内容を全ウィジェットへ反映し、マスクプレビューを更新する。
            反映処理中は settings_changed シグナルを送出しない。
        - set_controls_enabled(enabled: bool) -> None
            検出実行中の操作ロック／解除を切り替える。

注意:
    本パネル単体では settings.json の読み書きを行わない（永続化はメインウィンドウの責務）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.detector_adapter import get_auto_mask_preview_image
from core.models import DetectionConfig, MaskMode
from services.settings_store import AppSettings, default_output_dir


def _numpy_bgr_to_qpixmap(img_bgr: np.ndarray) -> QPixmap:
    """OpenCV の BGR/GRAY/BGRA numpy 配列を安全なコピー付きで QPixmap へ変換する。"""
    if img_bgr.ndim == 2:
        rgb = cv2.cvtColor(img_bgr, cv2.COLOR_GRAY2RGB)
    elif img_bgr.shape[2] == 4:
        rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGRA2RGB)
    else:
        rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)

    rgb_contiguous = np.ascontiguousarray(rgb)
    height, width, channels = rgb_contiguous.shape
    bytes_per_line = channels * width
    # numpy 配列のバッファ寿命切れによる描画化けを防ぐため必ず .copy() を取得する
    qimage = QImage(
        rgb_contiguous.data,
        width,
        height,
        bytes_per_line,
        QImage.Format.Format_RGB888,
    ).copy()
    return QPixmap.fromImage(qimage)


def _find_bundled_masks_dir() -> Path | None:
    """同梱参考マスクフォルダ (assets/masks) が存在すれば返す。"""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "masks")
    candidates.append(Path(__file__).resolve().parents[3] / "assets" / "masks")
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


class SettingsPanel(QGroupBox):
    """検出・出力設定パネルウィジェット。"""

    settings_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("2. 検出・出力設定", parent)
        self._applying_settings = False
        self._controls_enabled = True
        self._raw_preview_pixmap: QPixmap | None = None

        self._build_ui()
        self._connect_signals()
        self._sync_mask_controls_state()
        self._update_mask_preview()

    def _build_ui(self) -> None:
        root_layout = QVBoxLayout(self)
        root_layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        # 1. 出力先フォルダ
        out_row = QHBoxLayout()
        out_row.setSpacing(6)
        self._output_edit = QLineEdit(self)
        self._output_edit.setText(default_output_dir())
        self._output_edit.setPlaceholderText("検出画像・切り出し動画の出力先フォルダ")
        self._btn_browse_output = QPushButton("参照", self)
        out_row.addWidget(self._output_edit, 1)
        out_row.addWidget(self._btn_browse_output, 0)
        form.addRow("出力先フォルダ:", out_row)

        # 2. 露出時間（整数・秒）
        exp_row = QHBoxLayout()
        exp_row.setSpacing(8)
        self._exposure_spin = QSpinBox(self)
        self._exposure_spin.setRange(1, 5)
        self._exposure_spin.setValue(1)
        self._exposure_spin.setSuffix(" 秒")
        self._exposure_spin.setFixedWidth(90)
        exp_note = QLabel("（整数 / 1〜3秒推奨）", self)
        exp_note.setProperty("role", "muted")
        exp_row.addWidget(self._exposure_spin, 0)
        exp_row.addWidget(exp_note, 1)
        form.addRow("露出時間 (-e):", exp_row)

        # 3. min_length（スライダー＋数値スピンボックス同期）
        min_len_container = QVBoxLayout()
        min_len_container.setSpacing(4)
        min_len_row = QHBoxLayout()
        min_len_row.setSpacing(8)

        self._min_length_slider = QSlider(Qt.Orientation.Horizontal, self)
        self._min_length_slider.setRange(5, 150)
        self._min_length_slider.setValue(30)

        self._min_length_spin = QSpinBox(self)
        self._min_length_spin.setRange(5, 150)
        self._min_length_spin.setValue(30)
        self._min_length_spin.setSuffix(" px")
        self._min_length_spin.setFixedWidth(90)

        min_len_row.addWidget(self._min_length_slider, 1)
        min_len_row.addWidget(self._min_length_spin, 0)
        min_len_container.addLayout(min_len_row)

        min_len_note = QLabel(
            "目安: 小さい＝微光に敏感だが誤検出増 ／ 大きい＝厳選だが短い流星を取りこぼす",
            self,
        )
        min_len_note.setProperty("role", "muted")
        min_len_note.setWordWrap(True)
        min_len_container.addWidget(min_len_note)
        form.addRow("最小線分長:", min_len_container)

        root_layout.addLayout(form)

        # 4. マスク方式＋カスタム指定＋プレビュー
        mask_box = QGroupBox("マスク設定", self)
        mask_layout = QVBoxLayout(mask_box)
        mask_layout.setSpacing(6)

        self._mask_btn_group = QButtonGroup(self)
        self._radio_mask_auto = QRadioButton("自動（既定：右下タイムスタンプを除外）", mask_box)
        self._radio_mask_custom = QRadioButton("カスタム画像を指定", mask_box)
        self._mask_btn_group.addButton(self._radio_mask_auto)
        self._mask_btn_group.addButton(self._radio_mask_custom)
        self._radio_mask_auto.setChecked(True)

        mask_layout.addWidget(self._radio_mask_auto)
        mask_layout.addWidget(self._radio_mask_custom)

        custom_row = QHBoxLayout()
        custom_row.setSpacing(6)
        self._custom_mask_edit = QLineEdit(mask_box)
        self._custom_mask_edit.setPlaceholderText("カスタムマスク画像（PNG 等）のパス")
        self._btn_select_mask = QPushButton("選択", mask_box)
        custom_row.addWidget(self._custom_mask_edit, 1)
        custom_row.addWidget(self._btn_select_mask, 0)
        mask_layout.addLayout(custom_row)

        self._preview_label = QLabel(mask_box)
        self._preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_label.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Fixed,
        )
        self._preview_label.setFixedHeight(140)
        self._preview_label.setStyleSheet(
            "background-color: #070A0F; border: 1px solid #293549; border-radius: 4px;"
        )
        mask_layout.addWidget(self._preview_label)

        self._preview_caption = QLabel(
            "プレビュー: 黒地に白く塗られた領域＝検出から除外されます（黒領域が検出対象）",
            mask_box,
        )
        self._preview_caption.setProperty("role", "muted")
        self._preview_caption.setWordWrap(True)
        mask_layout.addWidget(self._preview_caption)

        root_layout.addWidget(mask_box)

        # 5. OpenCL・注記（-s は未実装）
        self._opencl_check = QCheckBox(
            "OpenCL を有効にする（--opencl / 対応環境のみ）",
            self,
        )
        root_layout.addWidget(self._opencl_check)

        # v1.2: チャンク境界の重複候補統合
        self._dedup_check = QCheckBox(
            "チャンク境界をまたいだ重複候補を統合する（同一流星の二重数え防止）",
            self,
        )
        self._dedup_check.setChecked(True)
        root_layout.addWidget(self._dedup_check)

        note_label = QLabel(
            "※ 警告抑制 (-s) はログ表示維持のため v1 GUI では未実装です（ログ欄へそのまま出力されます）。",
            self,
        )
        note_label.setProperty("role", "muted")
        note_label.setWordWrap(True)
        root_layout.addWidget(note_label)

    def _connect_signals(self) -> None:
        self._btn_browse_output.clicked.connect(self._on_browse_output_dir)
        self._output_edit.editingFinished.connect(self._emit_settings_changed)
        self._exposure_spin.valueChanged.connect(self._on_value_changed)

        self._min_length_slider.valueChanged.connect(self._on_slider_changed)
        self._min_length_spin.valueChanged.connect(self._on_spin_changed)

        self._radio_mask_auto.toggled.connect(self._on_mask_mode_toggled)
        self._radio_mask_custom.toggled.connect(self._on_mask_mode_toggled)
        self._custom_mask_edit.editingFinished.connect(self._on_custom_mask_edited)
        self._btn_select_mask.clicked.connect(self._on_select_custom_mask)

        self._opencl_check.toggled.connect(self._on_value_changed)
        self._dedup_check.toggled.connect(self._on_value_changed)

    def _emit_settings_changed(self) -> None:
        if not self._applying_settings:
            self.settings_changed.emit()

    def _on_value_changed(self, *_args: object) -> None:
        self._emit_settings_changed()

    def _on_slider_changed(self, value: int) -> None:
        self._min_length_spin.blockSignals(True)
        try:
            self._min_length_spin.setValue(value)
        finally:
            self._min_length_spin.blockSignals(False)
        self._emit_settings_changed()

    def _on_spin_changed(self, value: int) -> None:
        self._min_length_slider.blockSignals(True)
        try:
            self._min_length_slider.setValue(value)
        finally:
            self._min_length_slider.blockSignals(False)
        self._emit_settings_changed()

    def _on_browse_output_dir(self) -> None:
        current = self._output_edit.text().strip()
        initial_dir = current if current and Path(current).is_dir() else str(Path.home())
        selected = QFileDialog.getExistingDirectory(
            self,
            "出力先フォルダを選択",
            initial_dir,
        )
        if selected:
            self._output_edit.setText(selected)
            self._emit_settings_changed()

    def _on_mask_mode_toggled(self, checked: bool) -> None:
        if not checked:
            return
        self._sync_mask_controls_state()
        self._update_mask_preview()
        self._emit_settings_changed()

    def _on_custom_mask_edited(self) -> None:
        self._update_mask_preview()
        self._emit_settings_changed()

    def _on_select_custom_mask(self) -> None:
        current = self._custom_mask_edit.text().strip()
        initial_dir = ""
        if current:
            p = Path(current)
            if p.parent.is_dir():
                initial_dir = str(p.parent)
        if not initial_dir:
            bundled = _find_bundled_masks_dir()
            if bundled is not None:
                initial_dir = str(bundled)

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "カスタムマスク画像を選択",
            initial_dir,
            "画像ファイル (*.png *.jpg *.jpeg *.bmp);;すべてのファイル (*.*)",
        )
        if file_path:
            self._custom_mask_edit.setText(file_path)
            self._update_mask_preview()
            self._emit_settings_changed()

    def _sync_mask_controls_state(self) -> None:
        is_custom = self._radio_mask_custom.isChecked()
        allow_custom_edit = self._controls_enabled and is_custom
        self._custom_mask_edit.setEnabled(allow_custom_edit)
        self._btn_select_mask.setEnabled(allow_custom_edit)

    def _update_mask_preview(self) -> None:
        """現在のマスク方式に応じてプレビュー画像を更新する。"""
        if self._radio_mask_auto.isChecked():
            try:
                auto_bgr = get_auto_mask_preview_image()
                self._raw_preview_pixmap = _numpy_bgr_to_qpixmap(auto_bgr)
                self._preview_caption.setText(
                    "自動マスク（1920×1080基準）：白く塗られた領域＝検出から除外されます"
                )
            except Exception as exc:
                self._raw_preview_pixmap = None
                self._preview_label.setPixmap(QPixmap())
                self._preview_label.setText(f"プレビュー生成エラー: {exc}")
                return
            self._render_scaled_preview()
            return

        # カスタムマスク指定時
        path_text = self._custom_mask_edit.text().strip()
        if not path_text:
            self._raw_preview_pixmap = None
            self._preview_label.setPixmap(QPixmap())
            self._preview_label.setText(
                "カスタムマスク画像が未選択です\n（未選択のまま実行すると自動マスクが使われます）"
            )
            self._preview_caption.setText(
                "カスタムマスク：白く塗られた領域＝検出から除外されます"
            )
            return

        mask_path = Path(path_text)
        if not mask_path.exists() or not mask_path.is_file():
            self._raw_preview_pixmap = None
            self._preview_label.setPixmap(QPixmap())
            self._preview_label.setText(f"指定されたマスク画像が見つかりません:\n{mask_path.name}")
            self._preview_caption.setText(
                "カスタムマスク：白く塗られた領域＝検出から除外されます"
            )
            return

        try:
            # Windows 日本語パス対応のため fromfile + imdecode を使用
            raw_bytes = np.fromfile(str(mask_path), dtype=np.uint8)
            img_bgr = cv2.imdecode(raw_bytes, cv2.IMREAD_COLOR)
            if img_bgr is None:
                raise ValueError("画像をデコードできませんでした。")
            self._raw_preview_pixmap = _numpy_bgr_to_qpixmap(img_bgr)
            self._preview_caption.setText(
                f"カスタムマスク ({mask_path.name}, {img_bgr.shape[1]}×{img_bgr.shape[0]}): "
                "白く塗られた領域＝検出から除外されます"
            )
        except Exception as exc:
            self._raw_preview_pixmap = None
            self._preview_label.setPixmap(QPixmap())
            self._preview_label.setText(f"マスク画像を読み込めません: {exc}")
            return

        self._render_scaled_preview()

    def _render_scaled_preview(self) -> None:
        if self._raw_preview_pixmap is None or self._raw_preview_pixmap.isNull():
            return
        target_w = max(80, self._preview_label.width() - 8)
        target_h = max(60, self._preview_label.height() - 8)
        scaled = self._raw_preview_pixmap.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._preview_label.setText("")
        self._preview_label.setPixmap(scaled)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._render_scaled_preview()

    def get_config(self) -> DetectionConfig:
        """現在の入力値から DetectionConfig を構築して返す。"""
        out_text = self._output_edit.text().strip() or default_output_dir()
        mask_mode = (
            MaskMode.CUSTOM if self._radio_mask_custom.isChecked() else MaskMode.AUTO
        )
        custom_text = self._custom_mask_edit.text().strip()
        custom_path = Path(custom_text) if custom_text else None

        return DetectionConfig(
            output_dir=Path(out_text),
            exposure=self._exposure_spin.value(),
            min_length=self._min_length_spin.value(),
            mask_mode=mask_mode,
            custom_mask_path=custom_path,
            use_opencl=self._opencl_check.isChecked(),
            dedup_enabled=self._dedup_check.isChecked(),
        )

    def apply_settings(self, settings: AppSettings) -> None:
        """AppSettings の内容を UI へ反映する（settings_changed は送出しない）。"""
        self._applying_settings = True
        widgets_to_block = [
            self._output_edit,
            self._exposure_spin,
            self._min_length_slider,
            self._min_length_spin,
            self._radio_mask_auto,
            self._radio_mask_custom,
            self._custom_mask_edit,
            self._opencl_check,
            self._dedup_check,
        ]
        for w in widgets_to_block:
            w.blockSignals(True)
        try:
            self._output_edit.setText(settings.output_dir.strip() or default_output_dir())
            self._exposure_spin.setValue(max(1, min(5, int(settings.exposure))))

            min_len = max(5, min(150, int(settings.min_length)))
            self._min_length_slider.setValue(min_len)
            self._min_length_spin.setValue(min_len)

            is_custom = settings.mask_mode == MaskMode.CUSTOM.value
            self._radio_mask_custom.setChecked(is_custom)
            self._radio_mask_auto.setChecked(not is_custom)
            self._custom_mask_edit.setText(settings.custom_mask_path.strip())
            self._opencl_check.setChecked(bool(settings.use_opencl))
            self._dedup_check.setChecked(bool(settings.dedup_enabled))
        finally:
            for w in widgets_to_block:
                w.blockSignals(False)
            self._applying_settings = False

        self._sync_mask_controls_state()
        self._update_mask_preview()

    def set_controls_enabled(self, enabled: bool) -> None:
        """検出実行中のロック／解除を切り替える。"""
        self._controls_enabled = enabled
        self._output_edit.setEnabled(enabled)
        self._btn_browse_output.setEnabled(enabled)
        self._exposure_spin.setEnabled(enabled)
        self._min_length_slider.setEnabled(enabled)
        self._min_length_spin.setEnabled(enabled)
        self._radio_mask_auto.setEnabled(enabled)
        self._radio_mask_custom.setEnabled(enabled)
        self._opencl_check.setEnabled(enabled)
        self._dedup_check.setEnabled(enabled)
        self._sync_mask_controls_state()
