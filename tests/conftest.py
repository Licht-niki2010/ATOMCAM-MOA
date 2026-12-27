"""テスト共通ヘルパー。"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def write_video(
    path: Path,
    frames: list[np.ndarray],
    fps: float = 15.0,
) -> Path:
    """BGR フレーム列から mp4v の合成動画を書き出す。"""
    h, w = frames[0].shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    assert writer.isOpened()
    for f in frames:
        writer.write(f)
    writer.release()
    return path


def blank(w: int = 320, h: int = 240) -> np.ndarray:
    return np.zeros((h, w, 3), dtype=np.uint8)


def with_streak(
    frame: np.ndarray,
    p1: tuple[int, int] = (40, 100),
    p2: tuple[int, int] = (200, 140),
    value: int = 255,
) -> np.ndarray:
    out = frame.copy()
    cv2.line(out, p1, p2, (value, value, value), 3)
    return out
