"""MeteorDetect Desktop の個別 UI ウィジェット／ダイアログ群パッケージ。

- input_panel: 入力ソース選択（D&D、ATOM Cam 日時チェックツリー、単体 MP4 選択）
- settings_panel: 検出・出力設定およびマスクプレビュー（ステップ8）
- progress_panel: 実行制御・二重プログレスバー・ログ表示（ステップ9）
- image_preview_dialog: 検出画像拡大表示・既定プレイヤー起動（ステップ10）
- results_panel: サムネイルギャラリー・CSV 書き出し（ステップ10）
- about_dialog: 「このアプリについて」出典明記ダイアログ（ステップ11）
- calibration_dialog: 星同定・天球較正プロファイル作成ダイアログ（v1.1）
- calibration_panel: 較正プロファイル選択・輻射点許容角パネル（v1.1）
"""

from __future__ import annotations

__all__ = [
    "input_panel",
    "settings_panel",
    "progress_panel",
    "image_preview_dialog",
    "results_panel",
    "about_dialog",
    "calibration_dialog",
    "calibration_panel",
]
