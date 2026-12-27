"""カスタムマスクの二値化と、出力ファイル上書き回避（連番サフィックス）のテスト。"""

from __future__ import annotations

from datetime import datetime

import cv2
import numpy as np

from conftest import blank, with_streak, write_video
from core.vendor_meteor.atomcam_engine import DetectMeteor, binarize_mask, unique_output_stem



def test_binarize_mask_only_0_and_255():
    rng = np.random.default_rng(0)
    img = rng.integers(0, 256, size=(40, 60, 3), dtype=np.uint8)
    out = binarize_mask(img)
    assert out.shape == (40, 60, 3)
    assert set(np.unique(out).tolist()) <= {0, 255}


def test_binarize_mask_threshold_and_gray_input():
    g = np.array([[0, 1, 127, 128, 254, 255]], dtype=np.uint8)
    out = binarize_mask(g)
    assert out[0, :, 0].tolist() == [0, 0, 0, 255, 255, 255]
    assert out.ndim == 3


def test_custom_jpg_mask_is_binarized_in_engine(tmp_path):
    video = write_video(tmp_path / "t.mp4", [blank() for _ in range(5)])
    mask = np.zeros((240, 320, 3), dtype=np.uint8)
    mask[200:240, 250:320] = 255
    ok, enc = cv2.imencode(".jpg", mask, [cv2.IMWRITE_JPEG_QUALITY, 40])  # 中間調が混じる
    assert ok
    mask_path = tmp_path / "mask.jpg"
    enc.tofile(str(mask_path))
    assert set(np.unique(cv2.imread(str(mask_path))).tolist()) - {0, 255}  # 前提: 中間調あり
    det = DetectMeteor(video, mask=mask_path, log_callback=lambda m: None)
    assert set(np.unique(det.mask).tolist()) <= {0, 255}
    det.release()



def test_unique_output_stem(tmp_path):
    assert unique_output_stem(tmp_path, "2024081203050") == "2024081203050"
    (tmp_path / "2024081203050.jpg").write_bytes(b"x")
    assert unique_output_stem(tmp_path, "2024081203050") == "2024081203050_2"
    (tmp_path / "movie-2024081203050_2.mp4").write_bytes(b"x")
    assert unique_output_stem(tmp_path, "2024081203050") == "2024081203050_3"


def test_rerun_does_not_overwrite_outputs(tmp_path):
    frames = [with_streak(blank()) if i == 20 else blank() for i in range(45)]
    video = write_video(tmp_path / "t.mp4", frames)
    out = tmp_path / "out"
    base = datetime(2024, 8, 12, 3, 5, 0)

    def run():
        det = DetectMeteor(
            video, base_datetime=base, is_atomcam_hierarchy=True, log_callback=lambda m: None
        )
        return det.meteor(exposure=1, output=out)

    r1 = run()
    assert len(r1) == 1
    first_jpg = r1[0].output_jpg
    mtime = first_jpg.stat().st_mtime_ns
    r2 = run()
    assert len(r2) == 1
    assert r2[0].output_jpg != first_jpg
    assert r2[0].output_jpg.stem == first_jpg.stem + "_2"
    assert r2[0].output_mp4.name == f"movie-{first_jpg.stem}_2.mp4"
    assert first_jpg.stat().st_mtime_ns == mtime  # 1 回目の出力は無傷

