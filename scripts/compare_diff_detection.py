"""旧 diff（消滅基準・末尾欠落）と新 diff（出現基準・全遷移）の検出件数を比較する。

使い方:
    python scripts/compare_diff_detection.py path/to/a.mp4 [b.mp4 ...] [--exposure 1] [--min-length 30]

出力は一時フォルダに書き、終了時に削除する（元データ・出力先は変更しない）。
完全オフラインで動作し、ネットワーク送信は行わない。
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.vendor_meteor import atomcam_engine as eng  # noqa: E402


def _count(path: Path, exposure: int, min_length: int, legacy: bool) -> int:
    original = eng.diff
    if legacy:
        eng.diff = lambda imgs, mask, prev_frame=None: eng.diff_legacy(imgs, mask)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            det = eng.DetectMeteor(path, minLineLength=min_length, log_callback=lambda m: None)
            return len(det.meteor(exposure=exposure, output=tmp))
    finally:
        eng.diff = original


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("videos", nargs="+", type=Path)
    ap.add_argument("--exposure", type=int, default=1)
    ap.add_argument("--min-length", type=int, default=30)
    args = ap.parse_args()
    total_old = total_new = 0
    print("file\told\tnew")
    for v in args.videos:
        old = _count(v, args.exposure, args.min_length, legacy=True)
        new = _count(v, args.exposure, args.min_length, legacy=False)
        total_old += old
        total_new += new
        print(f"{v.name}\t{old}\t{new}")
    print(f"TOTAL\t{total_old}\t{total_new}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
