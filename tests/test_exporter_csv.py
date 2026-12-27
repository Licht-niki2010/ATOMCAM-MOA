"""CSV 追加列（末尾追加・既存列は不変）のテスト。"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path

from core.models import DetectionRecord
from services.exporter import CSV_HEADERS, export_detections_csv



def _rec(**kw):
    t = datetime(2024, 8, 12, 3, 5, 10)
    base = dict(
        detected_at=t,
        source_mp4=Path("a.mp4"),
        output_jpg=Path("a.jpg"),
        output_mp4=Path("movie-a.mp4"),
        start_px=(100.5, 50.0),
        end_px=(300.5, 80.75),
        direction_known=True,
        appeared_at=t - timedelta(seconds=0.4),
        disappeared_at=t + timedelta(milliseconds=123),
        merged_count=2,
    )
    base.update(kw)
    return DetectionRecord(**base)


def test_csv_old_columns_unchanged_and_new_appended(tmp_path):
    old_headers = [
        "検出時刻", "元MP4", "出力JPG", "出力MP4", "始点RA(度)", "始点Dec(度)",
        "終点RA(度)", "終点Dec(度)", "継続時間(秒)", "角速度(度/秒)", "軌跡長(度)",
        "流星群コード", "流星群", "輻射点距離(度)", "出現時刻(精密)", "統合数",
    ]
    assert CSV_HEADERS[: len(old_headers)] == old_headers
    assert CSV_HEADERS[len(old_headers):] == [
        "向き確定", "消失時刻(精密)", "始点X(px)", "始点Y(px)", "終点X(px)", "終点Y(px)",
    ]

    path = tmp_path / "r.csv"
    assert export_detections_csv([_rec(), _rec(start_px=None, end_px=None, direction_known=False,
                                              disappeared_at=None)], path) == 2
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == CSV_HEADERS
    row = dict(zip(CSV_HEADERS, rows[1]))
    assert row["向き確定"] == "1"
    assert row["消失時刻(精密)"] == "2024-08-12 03:05:10.123"
    assert row["出現時刻(精密)"] == "2024-08-12 03:05:09.600"
    assert (row["始点X(px)"], row["始点Y(px)"]) == ("100.5", "50.0")
    assert (row["終点X(px)"], row["終点Y(px)"]) == ("300.5", "80.8")
    assert row["統合数"] == "2"
    empty = dict(zip(CSV_HEADERS, rows[2]))
    assert empty["向き確定"] == "0"
    assert empty["消失時刻(精密)"] == "" and empty["始点X(px)"] == "" and empty["終点Y(px)"] == ""
    assert len(rows[1]) == len(CSV_HEADERS) == len(rows[2])

