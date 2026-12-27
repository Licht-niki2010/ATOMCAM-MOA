"""diff: 前チャンク最終フレーム持ち越し・全遷移網羅・出現基準減算のテスト。"""

from __future__ import annotations

import numpy as np
import pytest

from conftest import blank, with_streak, write_video
from core.vendor_meteor import atomcam_engine as eng
from core.vendor_meteor.atomcam_engine import (
    DetectMeteor,
    _measure_track_and_timing,
    diff,
    diff_legacy,
)


def _block(frame, value=200, x0=10, x1=30):
    out = frame.copy()
    out[10:20, x0:x1] = value
    return out


def test_transition_counts():
    frames = [blank(64, 48) for _ in range(5)]
    assert len(diff(frames, None)) == 4  # 持ち越し無し: N-1
    assert len(diff(frames, None, prev_frame=blank(64, 48))) == 5  # 持ち越し有り: N
    assert len(diff_legacy(frames, None)) == 3  # 旧実装: N-2
    assert diff(frames[:1], None) == []
    assert len(diff(frames[:1], None, prev_frame=blank(64, 48))) == 1


def test_appearance_based_direction():
    """出現基準: 新たに現れたフレームでのみ光点が残り、消える側は 0。"""
    b = blank(64, 48)
    frames = [b, _block(b), b]  # frame1 にだけ光点
    d = diff(frames, None)
    assert d[0].max() == 200  # 0→1: 出現で残る
    assert d[1].max() == 0  # 1→2: 消滅では残らない
    old = diff_legacy(frames + [b], None)
    assert old[0].max() == 0 and old[1].max() == 200  # 旧実装は消滅側基準


def test_last_frame_of_chunk_is_covered():
    """チャンク最終フレームにだけ現れる光点も差分に含まれる（旧実装は欠落）。"""
    b = blank(64, 48)
    frames = [b, b, b, _block(b)]
    assert max(int(x.max()) for x in diff(frames, None)) == 200
    assert max(int(x.max()) for x in diff_legacy(frames, None)) == 0


def test_boundary_transition_needs_carry():
    """次チャンク先頭フレームで現れた光点は、持ち越しがあって初めて遷移に入る。"""
    b = blank(64, 48)
    prev_tail = b
    next_chunk = [_block(b), _block(b), _block(b)]
    assert max(int(x.max()) for x in diff(next_chunk, None, prev_frame=prev_tail)) == 200
    # 持ち越し無し: 3 フレームとも同一 → 遷移はあっても光点は拾えない
    assert max(int(x.max()) for x in diff(next_chunk, None)) == 0


def test_mask_region_excluded():
    b = blank(64, 48)
    mask = blank(64, 48)
    mask[10:20, 10:30] = 255
    d = diff([b, _block(b)], mask)
    assert d[0].max() == 0


def _moving_streak_diffs(n=10, h=200, w=400):
    """x 方向に 30px ずつ進む光点の出現基準差分列（k=2..6 が活性）。"""
    diffs = []
    for k in range(n):
        d = np.zeros((h, w, 3), dtype=np.uint8)
        if 2 <= k <= 6:
            x0 = 20 + (k - 2) * 30
            d[98:102, x0 : x0 + 30] = 200
        diffs.append(d)
    lines = np.array([[[20, 100, 170, 100]]], dtype=np.int32)
    return lines, diffs


@pytest.mark.parametrize("offset", [0, 1])
def test_frame_index_math_with_offset(offset):
    lines, diffs = _moving_streak_diffs()
    m = _measure_track_and_timing(
        lines, diffs, chunk_start_frame=150, fps=15.0,
        frame_width=400, frame_height=200, diff_frame_offset=offset,
    )
    assert m.appear_frame == 150 + offset + 2
    assert m.disappear_frame == 150 + offset + 6 + 1
    assert m.direction_known is True
    assert m.start_px[0] < m.end_px[0]  # +x 方向へ進行


def _chunk_video(tmp_path, streak_frames, n_frames=45):
    base = blank()
    frames = [with_streak(base) if i in streak_frames else base for i in range(n_frames)]
    return write_video(tmp_path / "t.mp4", frames, fps=15.0)


def _run(tmp_path, streak_frames, use_legacy=False, monkeypatch=None):
    video = _chunk_video(tmp_path, streak_frames)
    if use_legacy:
        monkeypatch.setattr(eng, "diff", lambda l, m, prev_frame=None: diff_legacy(l, m))
    det = DetectMeteor(video, minLineLength=30, log_callback=lambda m: None)
    return det.meteor(exposure=1, output=tmp_path / "out")


def test_e2e_last_frame_meteor_detected_only_with_new_diff(tmp_path, monkeypatch):
    """チャンク最終フレーム (index 14) にだけ流星 → 新: 検出 / 旧: 見逃し。"""
    (tmp_path / "new").mkdir()
    (tmp_path / "old").mkdir()
    new = _run(tmp_path / "new", {14})
    old = _run(tmp_path / "old", {14}, use_legacy=True, monkeypatch=monkeypatch)
    assert len(new) == 1
    assert len(old) == 0


def test_e2e_boundary_meteor_not_missed(tmp_path):
    """チャンク境界をまたぐ 2 フレーム (14,15) の流星も新実装で検出される。"""
    (tmp_path / "n").mkdir()
    new = _run(tmp_path / "n", {14, 15})
    assert len(new) >= 1


def test_e2e_no_meteor_no_detection(tmp_path):
    (tmp_path / "n").mkdir()
    assert _run(tmp_path / "n", set()) == []


def test_e2e_frame_numbers_are_global(tmp_path):
    """2 番目のチャンク内 (frame 20-22) の流星のフレーム番号がグローバル値になる。"""
    (tmp_path / "n").mkdir()
    recs = _run(tmp_path / "n", {20, 21, 22})
    assert len(recs) == 1
    r = recs[0]
    assert r.chunk_start_frame == 15
    if r.appear_frame is not None:
        assert 19 <= r.appear_frame <= 22
