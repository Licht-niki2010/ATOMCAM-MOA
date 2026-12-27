"""較正: 撮影日時推定・地平線下警告・解像度比換算・ダイアログ挙動のテスト。

観測地・日時はすべてダミー値（実在の観測地の座標は使わない）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from astro.astro_coords import (
    CalibrationModel,
    ObserverSite,
    StarCorrespondence,
    stars_below_horizon,
)
from core.detector_adapter import _apply_celestial_postprocess
from core.models import DetectionRecord
from core.scanner import infer_capture_datetime

DUMMY_SITE = ObserverSite(latitude_deg=40.0, longitude_deg=0.0, timezone_offset_hours=0.0, name="dummy")
OBS_UTC = datetime(2024, 8, 12, 20, 0, 0, tzinfo=timezone.utc)

# ------------------------------------------------------------ datetime inference


@pytest.mark.parametrize(
    "name, expected, basis_part",
    [
        ("20240812030510.png", datetime(2024, 8, 12, 3, 5, 10), "ファイル名"),
        ("sky_20240812_030510.jpg", datetime(2024, 8, 12, 3, 5, 10), "ファイル名"),
        ("calib-20240812-030510-final.png", datetime(2024, 8, 12, 3, 5, 10), "ファイル名"),
        ("record/20240812/03/07.jpg", datetime(2024, 8, 12, 3, 7, 0), "ATOM"),
    ],
)
def test_infer_capture_datetime(name, expected, basis_part, tmp_path):
    result = infer_capture_datetime(tmp_path / name)
    assert result is not None
    dt, basis = result
    assert dt == expected
    assert basis_part in basis


@pytest.mark.parametrize(
    "name",
    ["sky.png", "IMG_1234.jpg", "20241399030510.png", "20240812250510.png", "123456789012345678.png"],
)
def test_infer_capture_datetime_fails_cleanly(name, tmp_path):
    assert infer_capture_datetime(tmp_path / name) is None


# ------------------------------------------------------------ below horizon


def test_stars_below_horizon():
    # 緯度 40°: dec=+60 は周極星（常に地平線上）、dec=-60 は最大高度 -10° で常に地平線下
    up = StarCorrespondence("up", 0, 0, 10.0, 60.0)
    down = StarCorrespondence("down", 0, 0, 10.0, -60.0)
    result = stars_below_horizon([up, down], DUMMY_SITE, OBS_UTC)
    assert [name for name, _alt in result] == ["down"]
    assert result[0][1] <= 0.0


def test_stars_below_horizon_none():
    up = StarCorrespondence("up", 0, 0, 10.0, 70.0)
    assert stars_below_horizon([up], DUMMY_SITE, OBS_UTC) == []


# ------------------------------------------------------------ resolution scaling


def _identity_model(w: int, h: int) -> CalibrationModel:
    """正規化座標 (xn, yn) から n=xn*0.5, e=yn*0.5, u=1 を返す単純モデル（次数2）。"""
    return CalibrationModel(
        image_width=w,
        image_height=h,
        degree=2,
        coeff_n=[0.0, 0.5, 0.0, 0.0, 0.0, 0.0],
        coeff_e=[0.0, 0.0, 0.5, 0.0, 0.0, 0.0],
        coeff_u=[1.0, 0.0, 0.0, 0.0, 0.0, 0.0],
        site=DUMMY_SITE,
        calibrated_at_utc=OBS_UTC,
    )


def test_scale_pixel_from_frame():
    m = _identity_model(1280, 720)
    assert m.scale_pixel_from_frame(960, 540, 1920, 1080) == (640.0, 360.0)
    assert m.scale_pixel_from_frame(100, 50, 1280, 720) == (100, 50)  # 同一解像度
    assert m.scale_pixel_from_frame(100, 50, None, None) == (100, 50)
    assert m.scale_pixel_from_frame(100, 50, 0, 0) == (100, 50)


def test_pixel_to_radec_with_frame_size_matches_scaled_pixels():
    m = _identity_model(1280, 720)
    direct = m.pixel_to_altaz(320.0, 180.0)
    via_frame = m.pixel_to_altaz(480.0, 270.0, frame_size=(1920, 1080))
    assert via_frame == pytest.approx(direct)
    assert m.pixel_to_radec(480.0, 270.0, OBS_UTC, (1920, 1080)) == pytest.approx(
        m.pixel_to_radec(320.0, 180.0, OBS_UTC)
    )
    # 換算しなければ別の方向になる（換算の効果が実際にあること）
    assert m.pixel_to_altaz(480.0, 270.0) != pytest.approx(direct)


def _rec(frame_size):
    r = DetectionRecord(
        detected_at=datetime(2024, 8, 12, 20, 0, 5),
        source_mp4=Path("a.mp4"),
        output_jpg=Path("a.jpg"),
        output_mp4=Path("movie-a.mp4"),
        start_px=(300.0, 200.0),
        end_px=(900.0, 500.0),
        direction_known=False,
        duration_sec=0.5,
    )
    if frame_size is not None:
        r.frame_width, r.frame_height = frame_size
    return r


def test_postprocess_scales_when_resolution_differs():
    m = _identity_model(1280, 720)
    scaled = _rec((1920, 1080))
    _apply_celestial_postprocess(scaled, m, 12.0, lambda _msg: None)
    # 比較用: 同じ点を較正画像座標へ手で換算したレコード（フレームサイズ無し）
    manual = _rec(None)
    manual.start_px = (300.0 * 1280 / 1920, 200.0 * 720 / 1080)
    manual.end_px = (900.0 * 1280 / 1920, 500.0 * 720 / 1080)
    _apply_celestial_postprocess(manual, m, 12.0, lambda _msg: None)
    assert scaled.start_radec == pytest.approx(manual.start_radec)
    assert scaled.end_radec == pytest.approx(manual.end_radec)
    # 同じ解像度扱いのレコードとは異なる（換算が効いている）
    unscaled = _rec(None)
    _apply_celestial_postprocess(unscaled, m, 12.0, lambda _msg: None)
    assert unscaled.start_radec != pytest.approx(scaled.start_radec)


def test_postprocess_same_resolution_unchanged():
    m = _identity_model(1920, 1080)
    a, b = _rec((1920, 1080)), _rec(None)
    _apply_celestial_postprocess(a, m, 12.0, lambda _msg: None)
    _apply_celestial_postprocess(b, m, 12.0, lambda _msg: None)
    assert a.start_radec == b.start_radec and a.end_radec == b.end_radec
