"""MeteorDetect Desktop v1.1 天球座標変換・カメラ較正・流星群推定パッケージ。

- astro_coords: UTC/LST 計算、地平座標⇔赤道座標変換、明るい星による多項式較正
- shower_matcher: IMO 主要流星群データに基づく大円逆延長・輻射点角距離判定
"""

from __future__ import annotations

__all__ = [
    "astro_coords",
    "shower_matcher",
]
