"""精密時刻（base + frame/FPS）・FPS クランプ・破損/途中 EOF 警告のテスト。"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from conftest import blank, write_video
from core.detector_adapter import _apply_precise_timing
from core.models import DetectionRecord
from core.vendor_meteor import atomcam_engine as eng
from core.vendor_meteor.atomcam_engine import (
    DetectMeteor,
    check_truncated_read,
    frame_to_datetime,
    frame_to_offset_sec,
    normalize_fps,
)

BASE = datetime(2024, 8, 12, 3, 5, 0)  # ダミー日時


@pytest.mark.parametrize(
    "raw, expected, warns",
    [
        (15.0, 15.0, False),
        (14.985, 14.985, False),
        (1.0, 1.0, False),
        (120.0, 120.0, False),
        (0.5, 1.0, True),
        (240.0, 120.0, True),
        (1e9, 120.0, True),
        (0.0, 15.0, True),
        (-3.0, 15.0, True),
        (float("nan"), 15.0, True),
        (float("inf"), 15.0, True),
    ],
)
def test_normalize_fps(raw, expected, warns):
    fps, msg = normalize_fps(raw)
    assert fps == expected
    assert (msg is not None) == warns
    assert 1.0 <= fps <= 120.0


def test_frame_to_datetime_is_direct():
    assert frame_to_offset_sec(30, 15.0) == 2.0
    assert frame_to_datetime(BASE, 0, 15.0) == BASE
    assert frame_to_datetime(BASE, 900, 15.0) == BASE + timedelta(seconds=60)
    got = frame_to_datetime(BASE, 1000, 14.985)
    assert abs((got - BASE).total_seconds() - 1000 / 14.985) < 1e-6


def _rec(**kw):
    base = dict(
        detected_at=datetime(2030, 1, 1),  # 精密時刻はこの値に依存しないこと
        source_mp4=Path("a.mp4"),
        output_jpg=Path("a.jpg"),
        output_mp4=Path("movie-a.mp4"),
        appear_frame=450,
        disappear_frame=465,
        chunk_start_frame=435,
        fps=15.0,
    )
    base.update(kw)
    return DetectionRecord(**base)


def test_precise_timing_uses_base_and_frames_only():
    r = _rec()
    _apply_precise_timing(r, BASE)
    assert r.appeared_at == BASE + timedelta(seconds=30)
    assert r.disappeared_at == BASE + timedelta(seconds=31)


def test_precise_timing_skipped_without_base_or_fps():
    r = _rec()
    _apply_precise_timing(r, None)
    assert r.appeared_at is None and r.disappeared_at is None
    r = _rec(fps=0.0)
    _apply_precise_timing(r, BASE)
    assert r.appeared_at is None
    r = _rec(appear_frame=None)
    _apply_precise_timing(r, BASE)
    assert r.appeared_at is None


def test_check_truncated_read():
    assert check_truncated_read(900, 900, 15.0) is None
    assert check_truncated_read(895, 900, 15.0) is None  # 誤差は許容
    assert check_truncated_read(300, 900, 15.0) is not None
    assert check_truncated_read(0, 900, 15.0) is not None
    assert check_truncated_read(0, None, 15.0) is not None
    assert check_truncated_read(10, None, 15.0) is None


def test_early_eof_logs_warning(tmp_path):
    video = write_video(tmp_path / "t.mp4", [blank() for _ in range(30)])
    logs: list[str] = []
    det = DetectMeteor(video, log_callback=logs.append)
    det.total_frames = 900  # コンテナ上は 900 フレームだが実際は 30 しか読めない状況を再現
    det.meteor(exposure=1, output=tmp_path / "out")
    assert any("途中で終了" in m for m in logs)


def test_complete_file_has_no_truncation_warning(tmp_path):
    video = write_video(tmp_path / "t.mp4", [blank() for _ in range(30)])
    logs: list[str] = []
    DetectMeteor(video, log_callback=logs.append).meteor(exposure=1, output=tmp_path / "o")
    assert not any("途中で終了" in m or "読み込めませんでした" in m for m in logs)


def test_fps_clamped_in_engine(tmp_path, monkeypatch):
    video = write_video(tmp_path / "t.mp4", [blank() for _ in range(5)])
    real_cap = eng.cv2.VideoCapture

    class Cap:
        def __init__(self, path):
            self._c = real_cap(path)

        def isOpened(self):
            return self._c.isOpened()

        def get(self, prop):
            if prop == eng.cv2.CAP_PROP_FPS:
                return 1000.0
            return self._c.get(prop)

        def read(self):
            return self._c.read()

        def release(self):
            self._c.release()

    monkeypatch.setattr(eng.cv2, "VideoCapture", Cap)
    logs: list[str] = []
    det = DetectMeteor(video, log_callback=logs.append)
    assert det.FPS == 120.0
    assert any("範囲外" in m for m in logs)
    det.release()


def test_zero_size_video_is_rejected(tmp_path, monkeypatch):
    class Cap:
        def __init__(self, path):
            pass

        def isOpened(self):
            return True

        def get(self, prop):
            return 0.0

        def read(self):
            return False, None

        def release(self):
            pass

    monkeypatch.setattr(eng.cv2, "VideoCapture", Cap)
    logs: list[str] = []
    det = DetectMeteor(tmp_path / "x.mp4", log_callback=logs.append)
    assert det.is_opened is False
    assert det.meteor(exposure=1, output=tmp_path / "o") == []
    assert any("解像度" in m for m in logs)
