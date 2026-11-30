"""MeteorDetect Desktop の検出コアおよび入力スキャン層パッケージ。

- vendor_meteor: 元リポジトリ (kin-hasegawa/meteor-detect) 由来の検出ロジック移植領域
- models: GUI・ワーカー・アダプタ間で受け渡す構造化データモデル
- scanner: ATOM Cam 階層フォルダおよび単体 MP4 の走査
- detector_adapter: GUI 設定を検出エンジンへ橋渡しするアダプタ
"""

from __future__ import annotations

__all__ = [
    "models",
    "scanner",
    "detector_adapter",
]
