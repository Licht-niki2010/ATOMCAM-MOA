"""大円逆延長による流星群所属推定モジュール（IMO 主要群ベース）。

判定方針（単一カメラ観測の範囲）:
    1. 流星の始点 (RA1, Dec1) → 終点 (RA2, Dec2) を結ぶ大円の法線ベクトルを求める。
    2. 観測日が活動期間内にある主要流星群の輻射点 (R_RA, R_Dec) について、
       - 大円への垂直角距離 d_perp
       - 始点を基準に進行方向を正とした大円上の角度位置 theta
       を算出する。
    3. 輻射点から遠ざかる向きに飛んだもの（theta < 0°、すなわち輻射点→始点→終点の順）
       かつ d_perp <= max_perp_deg（目安 10〜15°）の群を候補とする。
    4. どの群にも適合しない場合、または経路長が短すぎて方向が不安定な場合は
       「散在（スポラディック）」として返す。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime

from .astro_coords import angular_distance_deg, radec_to_vec, to_utc


@dataclass(frozen=True, slots=True)
class ShowerDefinition:
    """主要流星群の定義（IMO 基準の平均輻射点・活動期間）。"""

    code: str
    name_ja: str
    name_en: str
    radiant_ra_deg: float
    radiant_dec_deg: float
    active_start: tuple[int, int]  # (month, day)
    active_end: tuple[int, int]    # (month, day) 年跨ぎ許容
    peak_mmdd: tuple[int, int]
    velocity_km_s: float


# IMO Working List of Visual Meteor Showers に基づく主要流星群
MAJOR_METEOR_SHOWERS: tuple[ShowerDefinition, ...] = (
    ShowerDefinition("QUA", "しぶんぎ座流星群", "Quadrantids", 230.0, 49.0, (12, 28), (1, 12), (1, 4), 41.0),
    ShowerDefinition("LYR", "こと座流星群", "Lyrids", 271.0, 34.0, (4, 14), (4, 30), (4, 22), 49.0),
    ShowerDefinition("ETA", "みずがめ座η流星群", "Eta Aquariids", 338.0, -1.0, (4, 19), (5, 28), (5, 6), 66.0),
    ShowerDefinition("SDA", "みずがめ座δ南流星群", "Southern Delta Aquariids", 340.0, -16.0, (7, 12), (8, 23), (7, 30), 41.0),
    ShowerDefinition("PER", "ペルセウス座流星群", "Perseids", 48.0, 58.0, (7, 17), (8, 24), (8, 12), 59.0),
    ShowerDefinition("DRA", "りゅう座流星群", "Draconids", 262.0, 54.0, (10, 6), (10, 10), (10, 8), 21.0),
    ShowerDefinition("ORI", "オリオン座流星群", "Orionids", 95.0, 16.0, (10, 2), (11, 7), (10, 21), 66.0),
    ShowerDefinition("STA", "おうし座南流星群", "Southern Taurids", 52.0, 14.0, (9, 10), (11, 20), (10, 10), 27.0),
    ShowerDefinition("NTA", "おうし座北流星群", "Northern Taurids", 58.0, 22.0, (10, 20), (12, 10), (11, 12), 29.0),
    ShowerDefinition("LEO", "しし座流星群", "Leonids", 152.0, 22.0, (11, 6), (11, 30), (11, 17), 71.0),
    ShowerDefinition("GEM", "ふたご座流星群", "Geminids", 112.0, 33.0, (12, 4), (12, 20), (12, 14), 35.0),
    ShowerDefinition("URS", "こぐま座流星群", "Ursids", 217.0, 76.0, (12, 17), (12, 26), (12, 22), 33.0),
)


@dataclass(slots=True)
class RadiantEvaluation:
    """特定の輻射点に対する1本の流星経路の幾何評価。"""

    shower: ShowerDefinition
    perp_distance_deg: float
    radiant_offset_deg: float
    start_to_radiant_deg: float
    is_forward_away: bool


@dataclass(slots=True)
class ShowerMatchResult:
    """流星群所属の推定結果。"""

    is_sporadic: bool
    shower_code: str
    shower_name_ja: str
    radiant_ra_deg: float | None
    radiant_dec_deg: float | None
    perp_distance_deg: float | None
    start_to_radiant_deg: float | None
    track_length_deg: float
    reason: str
    candidates: list[RadiantEvaluation] = field(default_factory=list)

    @property
    def summary_text(self) -> str:
        if self.is_sporadic or self.perp_distance_deg is None:
            return self.shower_name_ja
        return f"{self.shower_name_ja}の可能性（輻射点距離 {self.perp_distance_deg:.1f}°）"


def is_date_in_active_window(
    obs_date: date,
    active_start: tuple[int, int],
    active_end: tuple[int, int],
) -> bool:
    """観測日が活動期間内かを判定する（年跨ぎ期間に対応）。"""
    mmdd = (obs_date.month, obs_date.day)
    if active_start <= active_end:
        return active_start <= mmdd <= active_end
    return mmdd >= active_start or mmdd <= active_end


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _normalize(v: tuple[float, float, float]) -> tuple[float, float, float] | None:
    mag = math.sqrt(_dot(v, v))
    if mag < 1e-12:
        return None
    return (v[0] / mag, v[1] / mag, v[2] / mag)


def evaluate_radiant_geometry(
    start_ra_deg: float,
    start_dec_deg: float,
    end_ra_deg: float,
    end_dec_deg: float,
    radiant_ra_deg: float,
    radiant_dec_deg: float,
) -> tuple[float, float, bool, float, float]:
    """始点→終点の大円に対する輻射点の幾何関係を計算する。

    Returns:
        (perp_distance_deg, signed_theta_deg, is_forward_away, start_to_radiant_deg, track_length_deg)
        - perp_distance_deg: 輻射点と大円との垂直角距離（度）
        - signed_theta_deg: 始点=0°, 進行方向を正とした大円上の輻射点位置（-180..+180°）
        - is_forward_away: 輻射点が進行方向の逆側 (-175° <= theta < 0°) に位置するか
        - start_to_radiant_deg: 始点から輻射点までの角距離（度）
        - track_length_deg: 始点〜終点間の角長（度）
    """
    ps = radec_to_vec(start_ra_deg, start_dec_deg)
    pe = radec_to_vec(end_ra_deg, end_dec_deg)
    pr = radec_to_vec(radiant_ra_deg, radiant_dec_deg)

    track_length_deg = angular_distance_deg(
        start_ra_deg, start_dec_deg, end_ra_deg, end_dec_deg
    )
    normal = _normalize(_cross(ps, pe))
    if normal is None:
        dist_rs = angular_distance_deg(
            start_ra_deg, start_dec_deg, radiant_ra_deg, radiant_dec_deg
        )
        return 180.0, 0.0, False, dist_rs, track_length_deg

    perp_deg = math.degrees(math.asin(min(1.0, abs(_dot(normal, pr)))))

    dot_se = _dot(ps, pe)
    u_fwd = _normalize((pe[0] - dot_se * ps[0], pe[1] - dot_se * ps[1], pe[2] - dot_se * ps[2]))
    if u_fwd is None:
        dist_rs = angular_distance_deg(
            start_ra_deg, start_dec_deg, radiant_ra_deg, radiant_dec_deg
        )
        return perp_deg, 0.0, False, dist_rs, track_length_deg

    # 始点を 0°、進行方向を正として輻射点の投影角を求める（後方延長線上なら負値）
    theta_deg = math.degrees(math.atan2(_dot(pr, u_fwd), _dot(pr, ps)))
    is_forward_away = -175.0 <= theta_deg < -0.5
    dist_rs = angular_distance_deg(
        start_ra_deg, start_dec_deg, radiant_ra_deg, radiant_dec_deg
    )
    return perp_deg, theta_deg, is_forward_away, dist_rs, track_length_deg


def match_meteor_shower(
    start_ra_deg: float,
    start_dec_deg: float,
    end_ra_deg: float,
    end_dec_deg: float,
    obs_dt_utc: datetime,
    max_perp_deg: float = 12.0,
    min_track_deg: float = 0.5,
    showers: tuple[ShowerDefinition, ...] = MAJOR_METEOR_SHOWERS,
) -> ShowerMatchResult:
    """始点・終点の赤道座標と観測時刻から所属可能性のある流星群を推定する。"""
    utc = to_utc(obs_dt_utc, 0.0)
    obs_date = utc.date()

    track_len = angular_distance_deg(
        start_ra_deg, start_dec_deg, end_ra_deg, end_dec_deg
    )
    if track_len < min_track_deg:
        return ShowerMatchResult(
            is_sporadic=True,
            shower_code="SPO",
            shower_name_ja="散在（経路長不足）",
            radiant_ra_deg=None,
            radiant_dec_deg=None,
            perp_distance_deg=None,
            start_to_radiant_deg=None,
            track_length_deg=track_len,
            reason=f"経路長 ({track_len:.2f}°) が最小しきい値 ({min_track_deg:.2f}°) 未満のため方向不安定",
        )

    matched_candidates: list[RadiantEvaluation] = []
    for shower in showers:
        if not is_date_in_active_window(obs_date, shower.active_start, shower.active_end):
            continue

        perp_deg, theta_deg, is_forward, dist_rs, _ = evaluate_radiant_geometry(
            start_ra_deg,
            start_dec_deg,
            end_ra_deg,
            end_dec_deg,
            shower.radiant_ra_deg,
            shower.radiant_dec_deg,
        )

        if is_forward and perp_deg <= max_perp_deg:
            matched_candidates.append(
                RadiantEvaluation(
                    shower=shower,
                    perp_distance_deg=perp_deg,
                    radiant_offset_deg=theta_deg,
                    start_to_radiant_deg=dist_rs,
                    is_forward_away=True,
                )
            )

    matched_candidates.sort(key=lambda c: (c.perp_distance_deg, c.start_to_radiant_deg))

    if not matched_candidates:
        return ShowerMatchResult(
            is_sporadic=True,
            shower_code="SPO",
            shower_name_ja="散在（スポラディック）",
            radiant_ra_deg=None,
            radiant_dec_deg=None,
            perp_distance_deg=None,
            start_to_radiant_deg=None,
            track_length_deg=track_len,
            reason=f"活動中の主要群のうち、大円逆延長 {max_perp_deg:.1f}° 以内に該当なし",
        )

    best = matched_candidates[0]
    return ShowerMatchResult(
        is_sporadic=False,
        shower_code=best.shower.code,
        shower_name_ja=best.shower.name_ja,
        radiant_ra_deg=best.shower.radiant_ra_deg,
        radiant_dec_deg=best.shower.radiant_dec_deg,
        perp_distance_deg=best.perp_distance_deg,
        start_to_radiant_deg=best.start_to_radiant_deg,
        track_length_deg=track_len,
        reason=(
            f"活動期間内・進行方向整合（θ={best.radiant_offset_deg:.1f}°）・"
            f"大円距離 {best.perp_distance_deg:.1f}°"
        ),
        candidates=matched_candidates,
    )
