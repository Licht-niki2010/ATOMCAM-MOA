"""重複統合: 進行方向（a中点→b中点）・ファイル境界・直近全候補比較のテスト。"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from core.detector_adapter import (
    _DuplicateMerger,
    _absorb_duplicate,
    _is_boundary_duplicate,
    _merge_duplicate_records,
)
from core.models import DetectionRecord

T0 = datetime(2024, 8, 12, 3, 5, 10)  # ダミー日時


def _rec(start, end, t, *, known=True, src="a.mp4", app=None, dis=None):
    r = DetectionRecord(
        detected_at=t,
        source_mp4=Path(src),
        output_jpg=Path(f"{t:%H%M%S}.jpg"),
        output_mp4=Path(f"movie-{t:%H%M%S}.mp4"),
        start_px=start,
        end_px=end,
        direction_known=known,
        fps=15.0,
    )
    r.appeared_at = app if app is not None else t - timedelta(seconds=0.5)
    r.disappeared_at = dis if dis is not None else t
    return r


def _noop(_m):
    pass


def _absorb(a, b):
    _absorb_duplicate(a, b, calibration_model=None, max_perp_deg=12.0, log=_noop)


def test_direction_right_to_left_keeps_true_order():
    """右→左へ進む流星: 始点は右端、終点は左端（旧実装は 180° 反転し得た）。"""
    a = _rec((300.0, 100.0), (250.0, 110.0), T0)
    b = _rec((240.0, 112.0), (180.0, 124.0), T0 + timedelta(seconds=1))
    assert _is_boundary_duplicate(a, b, 1)
    _absorb(a, b)
    assert a.start_px == (300.0, 100.0)
    assert a.end_px == (180.0, 124.0)
    assert a.direction_known is True


def test_direction_corrects_wrong_axis_of_a():
    """a の端点順が逆（pt_a/pt_b の任意順）でも、時系列で正しい向きになる。"""
    # 実際の進行: 左→右 (x 増加)。a の記録は start/end が逆（右が start）
    a = _rec((150.0, 100.0), (100.0, 90.0), T0, known=False)
    b = _rec((200.0, 110.0), (260.0, 122.0), T0 + timedelta(seconds=1), known=False)
    _absorb(a, b)
    assert a.start_px[0] < a.end_px[0]
    assert a.start_px == (100.0, 90.0)
    assert a.end_px == (260.0, 122.0)
    assert a.direction_known is True


def test_direction_down_and_up():
    a = _rec((100.0, 20.0), (110.0, 70.0), T0)
    b = _rec((113.0, 80.0), (120.0, 140.0), T0 + timedelta(seconds=1))
    _absorb(a, b)
    assert a.start_px[1] < a.end_px[1]
    # 上向き（y 減少）
    a = _rec((120.0, 140.0), (113.0, 80.0), T0)
    b = _rec((110.0, 70.0), (100.0, 20.0), T0 + timedelta(seconds=1))
    _absorb(a, b)
    assert a.start_px == (120.0, 140.0) and a.end_px == (100.0, 20.0)


def test_direction_unknown_when_midpoints_coincide_and_none_known():
    a = _rec((100.0, 100.0), (160.0, 100.0), T0, known=False)
    b = _rec((100.0, 101.0), (160.0, 101.0), T0 + timedelta(seconds=1), known=False)
    _absorb(a, b)
    assert a.direction_known is False


def test_merge_time_range_and_count():
    a = _rec((300.0, 100.0), (250.0, 110.0), T0, app=T0 - timedelta(seconds=0.4), dis=T0)
    b = _rec((240.0, 112.0), (180.0, 124.0), T0 + timedelta(seconds=1),
             app=T0 + timedelta(seconds=0.6), dis=T0 + timedelta(seconds=1))
    _absorb(a, b)
    assert a.appeared_at == T0 - timedelta(seconds=0.4)
    assert a.disappeared_at == T0 + timedelta(seconds=1)
    assert abs(a.duration_sec - 1.4) < 1e-6
    assert a.merged_count == 2


def test_far_candidates_not_merged():
    a = _rec((300.0, 100.0), (250.0, 110.0), T0)
    late = _rec((240.0, 112.0), (180.0, 124.0), T0 + timedelta(seconds=10))
    assert not _is_boundary_duplicate(a, late, 1)
    other_dir = _rec((100.0, 300.0), (110.0, 200.0), T0 + timedelta(seconds=1))
    assert not _is_boundary_duplicate(a, other_dir, 1)


def test_compare_against_all_recent_candidates_not_just_last():
    """間に無関係な候補が挟まっても、直近の全候補と比較して統合する。"""
    a = _rec((300.0, 100.0), (250.0, 110.0), T0)
    unrelated = _rec((20.0, 200.0), (40.0, 150.0), T0 + timedelta(seconds=0.5))
    b = _rec((240.0, 112.0), (180.0, 124.0), T0 + timedelta(seconds=1))
    out = _merge_duplicate_records(
        [a, unrelated, b], exposure=1, calibration_model=None, max_perp_deg=12.0, log=_noop
    )
    assert len(out) == 2
    merged = [r for r in out if r.merged_count == 2]
    assert len(merged) == 1 and merged[0].end_px == (180.0, 124.0)


def test_three_chunk_meteor_chains_into_one():
    a = _rec((400.0, 100.0), (350.0, 110.0), T0)
    b = _rec((345.0, 111.0), (300.0, 120.0), T0 + timedelta(seconds=1))
    c = _rec((295.0, 121.0), (250.0, 130.0), T0 + timedelta(seconds=2))
    d = _rec((245.0, 131.0), (200.0, 140.0), T0 + timedelta(seconds=3))
    out = _merge_duplicate_records(
        [a, b, c, d], exposure=1, calibration_model=None, max_perp_deg=12.0, log=_noop
    )
    assert len(out) == 1 and out[0].merged_count == 4
    assert out[0].start_px == (400.0, 100.0) and out[0].end_px == (200.0, 140.0)


def _merger():
    return _DuplicateMerger(exposure=1, calibration_model=None, max_perp_deg=12.0, log=_noop)


def test_cross_file_boundary_merge():
    """1 分ファイルの末尾 (xx:59) と次ファイルの先頭 (xx+1:00:01) の統合。"""
    m = _merger()
    file1_base = datetime(2024, 8, 12, 3, 5, 0)
    file2_base = file1_base + timedelta(minutes=1)
    a = _rec((300.0, 100.0), (250.0, 110.0), file1_base + timedelta(seconds=60), src="05.mp4")
    out1 = m.feed([a], next_file_start=file1_base)
    assert out1 == []  # 次ファイルと統合され得るため保留される
    b = _rec((240.0, 112.0), (180.0, 124.0), file2_base + timedelta(seconds=1), src="06.mp4")
    out2 = m.feed([b], next_file_start=file2_base)
    assert out2 == []  # a は窓内なので統合済みで保留継続
    rest = m.finish()
    assert len(rest) == 1
    assert rest[0] is a and a.merged_count == 2
    assert a.start_px == (300.0, 100.0) and a.end_px == (180.0, 124.0)
    assert a.direction_known is True


def test_old_candidates_are_finalized_when_next_file_is_far():
    m = _merger()
    base1 = datetime(2024, 8, 12, 3, 5, 0)
    a = _rec((300.0, 100.0), (250.0, 110.0), base1 + timedelta(seconds=10), src="05.mp4")
    assert m.feed([a], next_file_start=base1) == []
    out = m.feed([], next_file_start=base1 + timedelta(minutes=1))
    assert out == [a]
    assert m.finish() == []


def test_unknown_datetime_not_merged_across_files():
    m = _merger()
    t = datetime(1970, 1, 1, 0, 0, 5)
    a = _rec((300.0, 100.0), (250.0, 110.0), t, src="x.mp4")
    b = _rec((240.0, 112.0), (180.0, 124.0), t + timedelta(seconds=1), src="y.mp4")
    m.feed([a])
    m.feed([b])
    assert len(m.finish()) == 2
