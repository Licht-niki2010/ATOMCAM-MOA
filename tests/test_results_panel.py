"""結果パネルの「結果をクリア」ボタンのテスト（offscreen）。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from core.models import DetectionRecord


def _rec():
    return DetectionRecord(
        detected_at=datetime(2024, 8, 12, 3, 5, 10),
        source_mp4=Path("a.mp4"),
        output_jpg=Path("a.jpg"),
        output_mp4=Path("movie-a.mp4"),
    )



def test_results_panel_clear_button(monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from ui.widgets.results_panel import ResultsPanel

    app = QApplication.instance() or QApplication([])
    panel = ResultsPanel()
    msgs: list[str] = []
    panel.status_message.connect(msgs.append)
    assert not panel._btn_clear.isEnabled()
    panel.add_record(_rec())
    panel.add_record(_rec())
    assert len(panel.get_records()) == 2
    assert panel._btn_clear.isEnabled()
    panel._btn_clear.click()
    assert panel.get_records() == []
    assert not panel._btn_clear.isEnabled()
    assert msgs and "2 件" in msgs[-1]
    app.processEvents()
