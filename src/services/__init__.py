"""MeteorDetect Desktop のサービス層パッケージ。

- settings_store: %APPDATA% 配下への設定 JSON 自動保存・復元
- exporter: DetectionRecord 一覧からの CSV 書き出し
- worker: QThread を用いた非同期検出ワーカー（ステップ6で追加）
"""

from __future__ import annotations

__all__ = [
    "settings_store",
    "exporter",
    "worker",
]
