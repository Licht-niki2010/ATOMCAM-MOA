"""天球座標変換および広視野カメラ多項式較正モジュール（完全オフライン）。

座標規約:
    - 方位角 Azimuth (az_deg): 北=0°, 東=90°, 南=180°, 西=270°
    - 高度 Altitude (alt_deg): 地平線=0°, 天頂=+90°
    - 赤経 Right Ascension (ra_deg): 0°〜360°
    - 赤緯 Declination (dec_deg): -90°〜+90°

広視野歪み較正の設計:
    - 方位角 Az は 0°/360° 境界で不連続になるため、正規化画像座標 (xn, yn) から
      地平直交単位ベクトル (N, E, U) = (cosAlt*cosAz, cosAlt*sinAz, sinAlt) へ
      2次元多項式フィットを行い、推定時に正規化して (Alt, Az) へ戻す。
    - 同定星が 12 個以上の場合は 3次多項式（10項）、6〜11 個の場合は 2次多項式（6項）を
      自動選択する（6 個未満は過小決定のためエラー）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

try:
    import numpy as np  # type: ignore
except ImportError:  # pragma: no cover
    np = None  # type: ignore


@dataclass(slots=True)
class ObserverSite:
    """観測地情報（緯度・経度・タイムゾーン）。"""

    latitude_deg: float
    longitude_deg: float
    timezone_offset_hours: float = 9.0  # 既定: JST (UTC+9)
    name: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "latitude_deg": float(self.latitude_deg),
            "longitude_deg": float(self.longitude_deg),
            "timezone_offset_hours": float(self.timezone_offset_hours),
            "name": self.name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ObserverSite:
        return cls(
            latitude_deg=float(data["latitude_deg"]),
            longitude_deg=float(data["longitude_deg"]),
            timezone_offset_hours=float(data.get("timezone_offset_hours", 9.0)),
            name=str(data.get("name", "")),
        )


@dataclass(slots=True)
class StarCorrespondence:
    """手動クリック同定された1つの基準星（画像ピクセル ⇔ 天球赤道座標）。"""

    star_name: str
    pixel_x: float
    pixel_y: float
    ra_deg: float
    dec_deg: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "star_name": self.star_name,
            "pixel_x": float(self.pixel_x),
            "pixel_y": float(self.pixel_y),
            "ra_deg": float(self.ra_deg),
            "dec_deg": float(self.dec_deg),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> StarCorrespondence:
        return cls(
            star_name=str(data.get("star_name", "")),
            pixel_x=float(data["pixel_x"]),
            pixel_y=float(data["pixel_y"]),
            ra_deg=float(data["ra_deg"]),
            dec_deg=float(data["dec_deg"]),
        )


@dataclass(slots=True)
class CalibrationFitSummary:
    """多項式較正の当てはめ精度（残差）サマリー。"""

    degree: int
    star_count: int
    rms_error_deg: float
    max_error_deg: float
    per_star_errors_deg: list[float] = field(default_factory=list)


def to_utc(dt: datetime, default_tz_offset_hours: float = 9.0) -> datetime:
    """日時をタイムゾーン付き UTC datetime へ正規化する。

    naive datetime の場合は default_tz_offset_hours（既定 JST=+9h）の現地時刻として扱う。
    """
    if dt.tzinfo is None:
        local_tz = timezone(timedelta(hours=default_tz_offset_hours))
        dt = dt.replace(tzinfo=local_tz)
    return dt.astimezone(timezone.utc)


def julian_date(dt_utc: datetime) -> float:
    """UTC datetime からユリウス日 (JD) を計算する。"""
    utc = to_utc(dt_utc, 0.0)
    year = utc.year
    month = utc.month
    day_frac = (
        utc.day
        + (
            utc.hour
            + (utc.minute + (utc.second + utc.microsecond / 1_000_000.0) / 60.0) / 60.0
        )
        / 24.0
    )
    if month <= 2:
        year -= 1
        month += 12
    a = year // 100
    b = 2 - a + (a // 4)
    return (
        int(365.25 * (year + 4716))
        + int(30.6001 * (month + 1))
        + day_frac
        + b
        - 1524.5
    )


def gmst_deg(dt_utc: datetime) -> float:
    """グリニッジ平均恒星時 (GMST) を度単位 [0, 360) で返す。"""
    jd = julian_date(dt_utc)
    d = jd - 2451545.0
    t = d / 36525.0
    gmst = (
        280.46061837
        + 360.98564736629 * d
        + 0.000387933 * (t * t)
        - (t * t * t) / 38710000.0
    )
    return gmst % 360.0


def local_sidereal_time_deg(dt_utc: datetime, longitude_deg: float) -> float:
    """地方恒星時 (LST) を度単位 [0, 360) で返す（東経正）。"""
    return (gmst_deg(dt_utc) + longitude_deg) % 360.0


def altaz_to_neu(alt_deg: float, az_deg: float) -> tuple[float, float, float]:
    """(高度, 方位角) を地平直交単位ベクトル (North, East, Up) へ変換する。"""
    alt = math.radians(alt_deg)
    az = math.radians(az_deg)
    cos_alt = math.cos(alt)
    return (
        cos_alt * math.cos(az),
        cos_alt * math.sin(az),
        math.sin(alt),
    )


def neu_to_altaz(n: float, e: float, u: float) -> tuple[float, float]:
    """地平直交ベクトル (North, East, Up) を正規化して (高度, 方位角[0..360)) を返す。"""
    norm = math.sqrt(n * n + e * e + u * u)
    if norm < 1e-12:
        raise ValueError("方向ベクトルの大きさがゼロに近いため角度へ変換できません。")
    nn, ee, uu = n / norm, e / norm, u / norm
    alt_deg = math.degrees(math.asin(max(-1.0, min(1.0, uu))))
    az_deg = math.degrees(math.atan2(ee, nn)) % 360.0
    return alt_deg, az_deg


def radec_to_altaz(
    ra_deg: float,
    dec_deg: float,
    dt_utc: datetime,
    site: ObserverSite,
) -> tuple[float, float]:
    """赤道座標 (RA, Dec) を観測日時・観測地の地平座標 (Alt, Az) へ変換する。"""
    lst = local_sidereal_time_deg(dt_utc, site.longitude_deg)
    ha = math.radians((lst - ra_deg) % 360.0)
    dec = math.radians(dec_deg)
    lat = math.radians(site.latitude_deg)

    sin_alt = math.sin(lat) * math.sin(dec) + math.cos(lat) * math.cos(dec) * math.cos(ha)
    alt_rad = math.asin(max(-1.0, min(1.0, sin_alt)))

    y = -math.cos(dec) * math.sin(ha)
    x = math.cos(lat) * math.sin(dec) - math.sin(lat) * math.cos(dec) * math.cos(ha)
    az_deg = math.degrees(math.atan2(y, x)) % 360.0
    return math.degrees(alt_rad), az_deg


def stars_below_horizon(
    stars: list[StarCorrespondence],
    site: ObserverSite,
    obs_dt_utc: datetime,
) -> list[tuple[str, float]]:
    """観測日時・観測地で地平線下 (高度 <= 0°) にある基準星の (名前, 高度) を返す。

    基準星が地平線下になるのは、撮影日時・UTC 時差・観測地の入力誤りを強く示唆する。
    """
    below: list[tuple[str, float]] = []
    for star in stars:
        alt_deg, _az = radec_to_altaz(star.ra_deg, star.dec_deg, obs_dt_utc, site)
        if alt_deg <= 0.0:
            below.append((star.star_name, alt_deg))
    return below


def altaz_to_radec(
    alt_deg: float,
    az_deg: float,
    dt_utc: datetime,
    site: ObserverSite,
) -> tuple[float, float]:
    """地平座標 (Alt, Az) を観測日時・観測地の赤道座標 (RA, Dec) へ変換する。"""
    lst = local_sidereal_time_deg(dt_utc, site.longitude_deg)
    alt = math.radians(alt_deg)
    az = math.radians(az_deg)
    lat = math.radians(site.latitude_deg)

    sin_dec = math.sin(lat) * math.sin(alt) + math.cos(lat) * math.cos(alt) * math.cos(az)
    dec_rad = math.asin(max(-1.0, min(1.0, sin_dec)))

    y = -math.cos(alt) * math.sin(az)
    x = math.cos(lat) * math.sin(alt) - math.sin(lat) * math.cos(alt) * math.cos(az)
    ha_deg = math.degrees(math.atan2(y, x))
    ra_deg = (lst - ha_deg) % 360.0
    return ra_deg, math.degrees(dec_rad)


def radec_to_vec(ra_deg: float, dec_deg: float) -> tuple[float, float, float]:
    """赤道座標 (RA, Dec) を赤道直交単位ベクトルへ変換する。"""
    ra = math.radians(ra_deg)
    dec = math.radians(dec_deg)
    cos_dec = math.cos(dec)
    return (
        cos_dec * math.cos(ra),
        cos_dec * math.sin(ra),
        math.sin(dec),
    )


def vec_to_radec(x: float, y: float, z: float) -> tuple[float, float]:
    """赤道直交ベクトルを (RA[0..360), Dec[-90..90]) へ変換する。"""
    norm = math.sqrt(x * x + y * y + z * z)
    if norm < 1e-12:
        raise ValueError("ゼロベクトルは赤道座標へ変換できません。")
    xx, yy, zz = x / norm, y / norm, z / norm
    dec_deg = math.degrees(math.asin(max(-1.0, min(1.0, zz))))
    ra_deg = math.degrees(math.atan2(yy, xx)) % 360.0
    return ra_deg, dec_deg


def angular_distance_deg(
    ra1_deg: float,
    dec1_deg: float,
    ra2_deg: float,
    dec2_deg: float,
) -> float:
    """天球上の2点間の大円角距離（度）を返す。"""
    v1 = radec_to_vec(ra1_deg, dec1_deg)
    v2 = radec_to_vec(ra2_deg, dec2_deg)
    dot = max(-1.0, min(1.0, v1[0] * v2[0] + v1[1] * v2[1] + v1[2] * v2[2]))
    return math.degrees(math.acos(dot))


def _poly_features(xn: float, yn: float, degree: int) -> list[float]:
    """2次元正規化座標 (xn, yn) から2次または3次の多項式特徴量ベクトルを作る。"""
    terms = [1.0, xn, yn, xn * xn, xn * yn, yn * yn]
    if degree == 3:
        terms.extend([xn * xn * xn, (xn * xn) * yn, xn * (yn * yn), yn * yn * yn])
    elif degree != 2:
        raise ValueError(f"対応していない多項式次数です: {degree}（2 または 3 のみ）")
    return terms


def _solve_least_squares(design_rows: list[list[float]], targets: list[float]) -> list[float]:
    """設計行列 X と目標ベクトル y の最小二乗解を求める（numpy 優先、標準ライブラリ代替あり）。"""
    if np is not None:
        x_mat = np.asarray(design_rows, dtype=np.float64)
        y_vec = np.asarray(targets, dtype=np.float64)
        coeffs, _, _, _ = np.linalg.lstsq(x_mat, y_vec, rcond=None)
        return [float(v) for v in coeffs.tolist()]

    # 標準ライブラリのみのフォールバック: 正則化付き正規方程式 + 部分ピボットガウス消去
    m = len(design_rows)
    k = len(design_rows[0])
    ridge = 1e-10
    xtx = [
        [
            sum(design_rows[i][r] * design_rows[i][c] for i in range(m))
            + (ridge if r == c else 0.0)
            for c in range(k)
        ]
        for r in range(k)
    ]
    xty = [sum(design_rows[i][r] * targets[i] for i in range(m)) for r in range(k)]

    aug = [xtx[r][:] + [xty[r]] for r in range(k)]
    for col in range(k):
        piv = max(range(col, k), key=lambda r: abs(aug[r][col]))
        aug[col], aug[piv] = aug[piv], aug[col]
        if abs(aug[col][col]) < 1e-14:
            raise ValueError("基準星の配置が偏っているため多項式を解けません。")
        div = aug[col][col]
        for j in range(col, k + 1):
            aug[col][j] /= div
        for r in range(k):
            if r != col and aug[r][col] != 0.0:
                factor = aug[r][col]
                for j in range(col, k + 1):
                    aug[r][j] -= factor * aug[col][j]
    return [aug[i][k] for i in range(k)]


@dataclass(slots=True)
class CalibrationModel:
    """カメラ設置ごとのピクセル ⇔ 天球地平ベクトル多項式較正モデル。"""

    image_width: int
    image_height: int
    degree: int
    coeff_n: list[float]
    coeff_e: list[float]
    coeff_u: list[float]
    site: ObserverSite
    calibrated_at_utc: datetime
    stars: list[StarCorrespondence] = field(default_factory=list)
    summary: CalibrationFitSummary | None = None
    profile_name: str = ""

    def _normalize_pixel(self, px: float, py: float) -> tuple[float, float]:
        half_w = max(1.0, self.image_width / 2.0)
        half_h = max(1.0, self.image_height / 2.0)
        return (px - half_w) / half_w, (py - half_h) / half_h

    def scale_pixel_from_frame(
        self,
        px: float,
        py: float,
        frame_width: int | None,
        frame_height: int | None,
    ) -> tuple[float, float]:
        """動画フレーム座標を較正画像の座標系へ比率換算する。

        較正画像と動画の解像度が異なる場合 (例: 較正 1280x720 / 動画 1920x1080) に、
        px * image_width / frame_width, py * image_height / frame_height を返す。
        frame_width / frame_height が未指定・0 以下、または同一解像度なら座標をそのまま返す。
        """
        if not frame_width or not frame_height or frame_width <= 0 or frame_height <= 0:
            return px, py
        if frame_width == self.image_width and frame_height == self.image_height:
            return px, py
        return (
            px * self.image_width / frame_width,
            py * self.image_height / frame_height,
        )

    def pixel_to_neu(self, px: float, py: float) -> tuple[float, float, float]:
        """ピクセル座標 (px, py) を予測地平単位ベクトル (N, E, U) へ変換する。"""
        xn, yn = self._normalize_pixel(px, py)
        feats = _poly_features(xn, yn, self.degree)
        n = sum(c * f for c, f in zip(self.coeff_n, feats))
        e = sum(c * f for c, f in zip(self.coeff_e, feats))
        u = sum(c * f for c, f in zip(self.coeff_u, feats))
        norm = math.sqrt(n * n + e * e + u * u)
        if norm < 1e-12:
            raise ValueError("較正モデルの予測ベクトルがゼロになりました。")
        return n / norm, e / norm, u / norm

    def pixel_to_altaz(
        self,
        px: float,
        py: float,
        frame_size: tuple[int, int] | None = None,
    ) -> tuple[float, float]:
        """ピクセル座標 (px, py) を地平座標 (Alt, Az) へ変換する。

        frame_size=(幅, 高さ) を渡すと、px/py をその解像度の動画座標とみなし、
        較正画像の解像度へ比率換算してから変換する。
        """
        if frame_size is not None:
            px, py = self.scale_pixel_from_frame(px, py, frame_size[0], frame_size[1])
        n, e, u = self.pixel_to_neu(px, py)
        return neu_to_altaz(n, e, u)

    def pixel_to_radec(
        self,
        px: float,
        py: float,
        obs_dt_utc: datetime,
        frame_size: tuple[int, int] | None = None,
    ) -> tuple[float, float]:
        """ピクセル座標 (px, py) と観測時刻から赤道座標 (RA, Dec) へ変換する。"""
        alt_deg, az_deg = self.pixel_to_altaz(px, py, frame_size)
        return altaz_to_radec(alt_deg, az_deg, obs_dt_utc, self.site)

    @classmethod
    def fit_from_stars(
        cls,
        stars: list[StarCorrespondence],
        image_width: int,
        image_height: int,
        site: ObserverSite,
        calibrated_at_utc: datetime,
        degree: int | None = None,
        profile_name: str = "",
    ) -> CalibrationModel:
        """同定済みの基準星リストから多項式較正モデルを学習し、残差を算出する。"""
        star_count = len(stars)
        if star_count < 6:
            raise ValueError(
                f"多項式較正には最低 6 個の基準星が必要です（現在 {star_count} 個）。"
            )

        if degree is None:
            chosen_degree = 3 if star_count >= 12 else 2
        else:
            chosen_degree = degree
            required = 10 if chosen_degree == 3 else 6
            if star_count < required:
                raise ValueError(
                    f"{chosen_degree}次多項式には最低 {required} 個の基準星が必要です"
                    f"（現在 {star_count} 個）。"
                )

        utc_cal = to_utc(calibrated_at_utc, site.timezone_offset_hours)
        half_w = max(1.0, image_width / 2.0)
        half_h = max(1.0, image_height / 2.0)

        design_rows: list[list[float]] = []
        target_n: list[float] = []
        target_e: list[float] = []
        target_u: list[float] = []
        true_neus: list[tuple[float, float, float]] = []

        for star in stars:
            xn = (star.pixel_x - half_w) / half_w
            yn = (star.pixel_y - half_h) / half_h
            design_rows.append(_poly_features(xn, yn, chosen_degree))

            alt_deg, az_deg = radec_to_altaz(star.ra_deg, star.dec_deg, utc_cal, site)
            n, e, u = altaz_to_neu(alt_deg, az_deg)
            target_n.append(n)
            target_e.append(e)
            target_u.append(u)
            true_neus.append((n, e, u))

        coeff_n = _solve_least_squares(design_rows, target_n)
        coeff_e = _solve_least_squares(design_rows, target_e)
        coeff_u = _solve_least_squares(design_rows, target_u)

        model = cls(
            image_width=int(image_width),
            image_height=int(image_height),
            degree=chosen_degree,
            coeff_n=coeff_n,
            coeff_e=coeff_e,
            coeff_u=coeff_u,
            site=site,
            calibrated_at_utc=utc_cal,
            stars=list(stars),
            profile_name=profile_name,
        )

        # 各基準星での角度残差を算出
        per_star_errors: list[float] = []
        for star, gt_neu in zip(stars, true_neus):
            pred_neu = model.pixel_to_neu(star.pixel_x, star.pixel_y)
            dot = max(
                -1.0,
                min(
                    1.0,
                    pred_neu[0] * gt_neu[0]
                    + pred_neu[1] * gt_neu[1]
                    + pred_neu[2] * gt_neu[2],
                ),
            )
            per_star_errors.append(math.degrees(math.acos(dot)))

        rms_err = math.sqrt(sum(e * e for e in per_star_errors) / len(per_star_errors))
        max_err = max(per_star_errors)
        model.summary = CalibrationFitSummary(
            degree=chosen_degree,
            star_count=star_count,
            rms_error_deg=rms_err,
            max_error_deg=max_err,
            per_star_errors_deg=per_star_errors,
        )
        return model

    def to_dict(self) -> dict[str, Any]:
        return {
            "profile_name": self.profile_name,
            "image_width": self.image_width,
            "image_height": self.image_height,
            "degree": self.degree,
            "coeff_n": list(self.coeff_n),
            "coeff_e": list(self.coeff_e),
            "coeff_u": list(self.coeff_u),
            "site": self.site.to_dict(),
            "calibrated_at_utc": self.calibrated_at_utc.isoformat(),
            "stars": [s.to_dict() for s in self.stars],
            "summary": (
                {
                    "degree": self.summary.degree,
                    "star_count": self.summary.star_count,
                    "rms_error_deg": self.summary.rms_error_deg,
                    "max_error_deg": self.summary.max_error_deg,
                    "per_star_errors_deg": list(self.summary.per_star_errors_deg),
                }
                if self.summary is not None
                else None
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CalibrationModel:
        summary_data = data.get("summary")
        summary = (
            CalibrationFitSummary(
                degree=int(summary_data["degree"]),
                star_count=int(summary_data["star_count"]),
                rms_error_deg=float(summary_data["rms_error_deg"]),
                max_error_deg=float(summary_data["max_error_deg"]),
                per_star_errors_deg=[
                    float(v) for v in summary_data.get("per_star_errors_deg", [])
                ],
            )
            if isinstance(summary_data, dict)
            else None
        )
        return cls(
            profile_name=str(data.get("profile_name", "")),
            image_width=int(data["image_width"]),
            image_height=int(data["image_height"]),
            degree=int(data["degree"]),
            coeff_n=[float(v) for v in data["coeff_n"]],
            coeff_e=[float(v) for v in data["coeff_e"]],
            coeff_u=[float(v) for v in data["coeff_u"]],
            site=ObserverSite.from_dict(data["site"]),
            calibrated_at_utc=datetime.fromisoformat(data["calibrated_at_utc"]),
            stars=[StarCorrespondence.from_dict(s) for s in data.get("stars", [])],
            summary=summary,
        )
