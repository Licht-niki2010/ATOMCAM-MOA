"""元リポジトリ (kin-hasegawa/meteor-detect) 由来の検出コア移植パッケージ。

出典:
    リポジトリ名: meteor-detect
    作者: kin-hasegawa
    URL: https://github.com/kin-hasegawa/meteor-detect

方針:
    - 本パッケージにはファイル方式の流星検出コア (DetectMeteor 相当) のみを配置し、
      RTSP / YouTube ライブ用コード (AtomCam, telnetlib, pafy/apafy) および
      別立て CLI である atomutil.py は v1 対象外として除外しています。
    - 元の検出アルゴリズム（フレーム差分 → 比較明合成 → GaussianBlur → Canny → HoughLinesP）
      および ATOM Cam 階層における互換出力仕様は維持しつつ、GUI 統合に必要な
      安全停止・進捗コールバック・単体 MP4 用基準時刻引数を追加し、
      1時間一括ループで min_length / exposure / opencl が渡らない元の不具合を修正しています。
"""

from __future__ import annotations

__all__ = [
    "atomcam_engine",
]
