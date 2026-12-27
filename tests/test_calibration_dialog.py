"""較正ダイアログ: 撮影日時の自動推定・未設定時の実行不可・地平線下警告（offscreen）。"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")


@pytest.fixture()
def dialog(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))  # 実ユーザーの設定を触らない
    from PySide6.QtWidgets import QApplication

    from ui.widgets.calibration_dialog import CalibrationDialog, _ControlPoint

    app = QApplication.instance() or QApplication([])
    dlg = CalibrationDialog()
    dlg._ControlPoint = _ControlPoint  # テストから使うため保持
    yield dlg
    dlg.close()
    app.processEvents()


def _png(path, w=640, h=480):
    from PySide6.QtGui import QColor, QImage

    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor(0, 0, 0))
    assert img.save(str(path))
    return path


def _assign_six_points(dlg, dec_deg):
    coords = [(100, 100), (500, 120), (300, 300), (120, 420), (520, 400), (320, 50)]
    for i, (x, y) in enumerate(coords):
        dlg._points.append(
            dlg._ControlPoint(x, y, star_name=f"S{i}", ra_deg=20.0 + 50.0 * i, dec_deg=dec_deg + i)
        )
    dlg._update_button_states()


def _set_site(dlg):
    dlg.latitude_edit.setText("40.0")  # ダミー値
    dlg.longitude_edit.setText("0.0")
    dlg.tz_offset_spin.setValue(0.0)


def test_datetime_estimated_from_filename(dialog, tmp_path):
    assert not dialog.has_observation_datetime()  # 既定は未設定（現在時刻を使わない）
    assert dialog.load_image_file(_png(tmp_path / "20240812030510.png"))
    assert dialog.has_observation_datetime()
    assert dialog.obs_datetime_edit.dateTime().toString("yyyy-MM-dd HH:mm:ss") == "2024-08-12 03:05:10"
    assert "推定" in dialog.obs_datetime_note.text()


def test_datetime_required_when_not_inferable(dialog, tmp_path):
    assert dialog.load_image_file(_png(tmp_path / "sky.png"))
    assert not dialog.has_observation_datetime()
    assert "推定できません" in dialog.obs_datetime_note.text()
    _set_site(dialog)
    _assign_six_points(dialog, 30.0)
    assert not dialog.run_calibration_btn.isEnabled()
    dialog._on_run_calibration()
    assert "未設定" in dialog.calibration_result_label.text()
    assert dialog._fitted_model is None

    # 明示入力後は実行可能になる
    from PySide6.QtCore import QDate, QDateTime, QTime

    dialog.obs_datetime_edit.setDateTime(QDateTime(QDate(2024, 8, 12), QTime(20, 0, 0)))
    assert dialog.has_observation_datetime()
    assert dialog.run_calibration_btn.isEnabled()
    dialog._on_run_calibration()
    assert dialog._fitted_model is not None


def test_below_horizon_warning(dialog, tmp_path):
    assert dialog.load_image_file(_png(tmp_path / "20240812200000.png"))
    _set_site(dialog)
    _assign_six_points(dialog, -80.0)  # 緯度 40° では常に地平線下
    dialog._on_run_calibration()
    assert "地平線下" in dialog.calibration_result_label.text()


def test_no_warning_for_stars_above_horizon(dialog, tmp_path):
    assert dialog.load_image_file(_png(tmp_path / "20240812200000.png"))
    _set_site(dialog)
    _assign_six_points(dialog, 60.0)  # 緯度 40° では周極星（常に地平線上）
    dialog._on_run_calibration()
    assert dialog._fitted_model is not None
    assert "地平線下" not in dialog.calibration_result_label.text()
