"""MeteorDetect Desktop アプリケーション起動エントリーポイント。

実行方法（開発時）:
    python src/main.py

モジュール解決方針:
    src ディレクトリを sys.path に通すことで、すべての内部モジュールを
    `src.` 接頭辞なしの形式（core.*, services.*, ui.*, app_info）で参照する。
    PyInstaller ビルド時は MeteorDetect.spec の pathex=['src'] と整合する。
"""

from __future__ import annotations

import sys
from pathlib import Path


def _ensure_src_on_path() -> None:
    """src ディレクトリが sys.path に含まれていない場合は先頭へ追加する。"""
    src_dir = Path(__file__).resolve().parent
    src_str = str(src_dir)
    if src_str not in sys.path:
        sys.path.insert(0, src_str)


_ensure_src_on_path()

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app_info import APP_NAME, APP_VERSION  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.theme import get_stylesheet  # noqa: E402


def main() -> int:
    """GUI アプリケーションを初期化してイベントループを開始する。"""
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    # テーマ QSS はアプリケーション全体へここ1箇所のみで適用する
    app.setStyleSheet(get_stylesheet())

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
