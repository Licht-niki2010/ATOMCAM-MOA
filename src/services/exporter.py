"""検出結果（DetectionRecord 一覧）の CSV 書き出しモジュール。

GUI に依存せず、構造化データ list[DetectionRecord] から直接 CSV を生成する。
Excel で日本語やパスが文字化けしないよう UTF-8 BOM 付き (utf-8-sig) で出力し、
改行・クォート処理は標準ライブラリの csv モジュールに委ねる。
"""

from __future__ import annotations

import csv
import math
from datetime import datetime
from pathlib import Path
from typing import Sequence

from core.models import DetectionRecord

CSV_HEADERS = [
    "検出時刻",
    "元MP4",
    "出力JPG",
    "出力MP4",
    "始点RA(度)",
    "始点Dec(度)",
    "終点RA(度)",
    "終点Dec(度)",
    "継続時間(秒)",
    "角速度(度/秒)",
    "軌跡長(度)",
    "流星群コード",
    "流星群",
    "輻射点距離(度)",
    "出現時刻(精密)",
    "統合数",
    # --- バッチA で末尾に追加した列（既存列の順序・意味は変更していない） ---
    "向き確定",
    "消失時刻(精密)",
    "始点X(px)",
    "始点Y(px)",
    "終点X(px)",
    "終点Y(px)",
]


def _format_float(value: float | None, decimals: int) -> str:
    if value is None:
        return ""
    numeric = float(value)
    if not math.isfinite(numeric):
        return ""
    return f"{numeric:.{decimals}f}"


def _format_time_ms(value: datetime | None) -> str:
    """精密時刻を YYYY-MM-DD HH:MM:SS.mmm で返す（None は空文字）。"""
    if value is None:
        return ""
    return value.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _format_px(point: tuple[float, float] | None) -> tuple[str, str]:
    if point is None:
        return "", ""
    return _format_float(point[0], 1), _format_float(point[1], 1)


def _format_radec(radec: tuple[float, float] | None) -> tuple[str, str]:
    if radec is None:
        return "", ""
    ra_deg, dec_deg = radec
    return _format_float(ra_deg, 4), _format_float(dec_deg, 4)


def export_detections_csv(
    records: Sequence[DetectionRecord],
    csv_path: str | Path,
) -> int:
    """検出結果一覧を UTF-8 BOM 付き CSV として書き出し、書き出したレコード件数を返す。

    records が空の場合もヘッダ行のみの CSV を出力し、戻り値 0 を返す。
    """
    target = Path(csv_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    with target.open(mode="w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_HEADERS)

        for rec in records:
            start_ra_str, start_dec_str = _format_radec(rec.start_radec)
            end_ra_str, end_dec_str = _format_radec(rec.end_radec)
            start_x_str, start_y_str = _format_px(rec.start_px)
            end_x_str, end_y_str = _format_px(rec.end_px)

            writer.writerow(
                [
                    rec.detected_at.strftime("%Y-%m-%d %H:%M:%S"),
                    str(rec.source_mp4),
                    str(rec.output_jpg),
                    str(rec.output_mp4),
                    start_ra_str,
                    start_dec_str,
                    end_ra_str,
                    end_dec_str,
                    _format_float(rec.duration_sec, 2),
                    _format_float(rec.angular_speed_deg_s, 2),
                    _format_float(rec.track_length_deg, 2),
                    rec.shower_code or "",
                    rec.shower_name or "",
                    _format_float(rec.shower_perp_deg, 1),
                    _format_time_ms(rec.appeared_at),
                    str(rec.merged_count),
                    "1" if rec.direction_known else "0",
                    _format_time_ms(rec.disappeared_at),
                    start_x_str,
                    start_y_str,
                    end_x_str,
                    end_y_str,
                ]
            )

    return len(records)
