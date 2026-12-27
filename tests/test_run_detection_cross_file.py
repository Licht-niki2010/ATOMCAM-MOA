"""run_detection 結合テスト: ファイル境界をまたぐ流星が 1 件に統合され、全件が通知される。"""

from __future__ import annotations

from datetime import datetime, timedelta

from conftest import blank, with_streak, write_video
from core.detector_adapter import run_detection
from core.models import DetectionConfig, SourceKind, VideoTaskItem

T = datetime(2024, 8, 12, 3, 5, 0)  # ダミー日時


def _items(tmp_path, streaks1, streaks2, line1, line2):
    b = blank()
    f1 = [with_streak(b, *line1) if i in streaks1 else b for i in range(30)]
    f2 = [with_streak(b, *line2) if i in streaks2 else b for i in range(30)]
    v1 = write_video(tmp_path / "a.mp4", f1)
    v2 = write_video(tmp_path / "b.mp4", f2)
    return [
        VideoTaskItem(v1, SourceKind.SINGLE_MP4, base_datetime=T),
        VideoTaskItem(v2, SourceKind.SINGLE_MP4, base_datetime=T + timedelta(seconds=2)),
    ]


def _run(tmp_path, items, dedup=True):
    emitted = []
    cfg = DetectionConfig(output_dir=tmp_path / "out", exposure=1, min_length=30, dedup_enabled=dedup)
    result = run_detection(cfg, items, log_callback=lambda m: None, record_callback=emitted.append)
    return result, emitted


def test_meteor_across_file_boundary_is_merged(tmp_path):
    line1 = ((40, 100), (120, 120))
    line2 = ((125, 121), (205, 141))
    items = _items(tmp_path, {27, 28, 29}, {1, 2, 3}, line1, line2)
    result, emitted = _run(tmp_path, items)
    assert len(result) == 1
    assert emitted == result  # 保留分も含めて通知される
    assert result[0].merged_count == 2
    # 左→右へ進む流星: 始点が左、終点が右
    assert result[0].start_px[0] < result[0].end_px[0]
    assert result[0].direction_known is True


def test_without_dedup_both_are_reported(tmp_path):
    line1 = ((40, 100), (120, 120))
    line2 = ((125, 121), (205, 141))
    items = _items(tmp_path, {27, 28, 29}, {1, 2, 3}, line1, line2)
    result, emitted = _run(tmp_path, items, dedup=False)
    assert len(result) == 2 and len(emitted) == 2


def test_distant_files_not_merged_and_all_emitted(tmp_path):
    line = ((40, 100), (120, 120))
    items = _items(tmp_path, {27, 28, 29}, {1, 2, 3}, line, line)
    items[1].base_datetime = T + timedelta(minutes=5)
    result, emitted = _run(tmp_path, items)
    assert len(result) == 2 and emitted == result
