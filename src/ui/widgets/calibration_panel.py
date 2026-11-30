"""メイン画面に配置する天球較正プロファイル選択・輻射点許容角設定パネル。"""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from services.calibration_store import CalibrationSummary, list_calibrations

MIN_MAX_PERP_DEG = 1.0
MAX_MAX_PERP_DEG = 45.0
DEFAULT_MAX_PERP_DEG = 12.0


class CalibrationPanel(QWidget):
    """天球較正プロファイルの選択と流星群判定パラメータを設定するパネル。"""

    settings_changed = Signal()
    open_calibration_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._updating = False
        self._summaries_by_name: dict[str, CalibrationSummary] = {}

        self._build_ui()
        self.refresh_profiles()

    def _build_ui(self) -> None:
        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        self.group_box = QGroupBox("天球較正（任意）", self)
        group_layout = QVBoxLayout(self.group_box)
        group_layout.setSpacing(8)

        form_layout = QFormLayout()
        form_layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        profile_row = QHBoxLayout()
        self.profile_combo = QComboBox(self.group_box)
        self.profile_combo.currentIndexChanged.connect(self._on_user_combo_changed)
        profile_row.addWidget(self.profile_combo, 1)

        self.manage_btn = QPushButton("較正を作成・管理...", self.group_box)
        self.manage_btn.clicked.connect(self.open_calibration_requested.emit)
        profile_row.addWidget(self.manage_btn)
        form_layout.addRow("較正プロファイル:", profile_row)

        self.summary_label = QLabel("較正なし（検出のみ・天球座標計算なし）", self.group_box)
        self.summary_label.setWordWrap(False)
        form_layout.addRow("状態:", self.summary_label)

        self.max_perp_spin = QDoubleSpinBox(self.group_box)
        self.max_perp_spin.setRange(MIN_MAX_PERP_DEG, MAX_MAX_PERP_DEG)
        self.max_perp_spin.setSingleStep(0.5)
        self.max_perp_spin.setDecimals(1)
        self.max_perp_spin.setValue(DEFAULT_MAX_PERP_DEG)
        self.max_perp_spin.setSuffix(" °")
        self.max_perp_spin.valueChanged.connect(self._on_user_spin_changed)
        form_layout.addRow("輻射点許容角:", self.max_perp_spin)

        group_layout.addLayout(form_layout)
        outer_layout.addWidget(self.group_box)

    def _on_user_combo_changed(self, _index: int) -> None:
        self._update_summary_label()
        if not self._updating:
            self.settings_changed.emit()

    def _on_user_spin_changed(self, _value: float) -> None:
        if not self._updating:
            self.settings_changed.emit()

    def _update_summary_label(self) -> None:
        profile_name = self.get_profile_name()
        if not profile_name:
            self.summary_label.setText("較正なし（検出のみ・天球座標計算なし）")
            return
        summary = self._summaries_by_name.get(profile_name)
        if summary is None:
            self.summary_label.setText(f"{profile_name} （要約情報なし）")
            return
        star_str = f"{summary.star_count} 星" if summary.star_count is not None else "-星"
        deg_str = f"{summary.degree} 次" if summary.degree is not None else "-次"
        rms_str = f"{summary.rms_deg:.3f} °" if summary.rms_deg is not None else "-"
        self.summary_label.setText(f"星数: {star_str} / 次数: {deg_str} / RMS: {rms_str}")

    def _select_profile_index_no_signal(self, profile_name: str) -> None:
        target = (profile_name or "").strip()
        if target:
            idx = self.profile_combo.findData(target)
            if idx >= 0:
                self.profile_combo.setCurrentIndex(idx)
                return
        self.profile_combo.setCurrentIndex(0)

    def get_profile_name(self) -> str:
        """現在選択中の較正プロファイル名を返す。較正なしの場合は空文字。"""
        data = self.profile_combo.currentData()
        return str(data) if isinstance(data, str) else ""

    def get_max_perp_deg(self) -> float:
        """輻射点許容角（度）を返す。"""
        return float(self.max_perp_spin.value())

    def set_values(self, profile_name: str, max_perp_deg: float) -> None:
        """プロファイル名と輻射点許容角をシグナルを出さずに反映する。"""
        clamped_perp = max(MIN_MAX_PERP_DEG, min(MAX_MAX_PERP_DEG, float(max_perp_deg)))
        self._updating = True
        self.profile_combo.blockSignals(True)
        self.max_perp_spin.blockSignals(True)
        try:
            self._select_profile_index_no_signal(profile_name)
            self.max_perp_spin.setValue(clamped_perp)
            self._update_summary_label()
        finally:
            self.max_perp_spin.blockSignals(False)
            self.profile_combo.blockSignals(False)
            self._updating = False

    def refresh_profiles(self) -> None:
        """保存済み較正プロファイル一覧を再読込し、可能な限り現在の選択を維持する。"""
        previous_name = self.get_profile_name()
        summaries = list_calibrations()
        valid_summaries = [s for s in summaries if s.error is None]

        self._updating = True
        self.profile_combo.blockSignals(True)
        try:
            self._summaries_by_name = {s.name: s for s in valid_summaries}
            self.profile_combo.clear()
            self.profile_combo.addItem("（較正なし）", "")
            for summary in valid_summaries:
                self.profile_combo.addItem(summary.name, summary.name)

            self._select_profile_index_no_signal(previous_name)
            self._update_summary_label()
        finally:
            self.profile_combo.blockSignals(False)
            self._updating = False

    def set_controls_enabled(self, enabled: bool) -> None:
        """実行中ロック等のために操作コントロールの有効/無効を切り替える。"""
        self.profile_combo.setEnabled(enabled)
        self.max_perp_spin.setEnabled(enabled)
        self.manage_btn.setEnabled(enabled)
