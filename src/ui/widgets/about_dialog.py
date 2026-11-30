"""「このアプリについて」ダイアログウィジェット。

アプリの概要、完全オフライン動作・目視確認前提の注意書き、および
元リポジトリ (kin-hasegawa/meteor-detect) への出典クレジットを表示する。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app_info import (
    APP_NAME,
    APP_VERSION,
    CORE_MODIFICATIONS_SUMMARY,
    MANUAL_REVIEW_NOTICE,
    OFFLINE_NOTICE,
    UPSTREAM_AUTHOR,
    UPSTREAM_LICENSE_NOTE,
    UPSTREAM_REPO_NAME,
    UPSTREAM_REPO_URL,
)


class AboutDialog(QDialog):
    """アプリ概要および出典情報を表示するモーダルダイアログ。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{APP_NAME} について")
        self.setModal(True)
        self.resize(640, 520)
        self.setMinimumSize(520, 420)

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(16, 16, 16, 16)

        # ヘッダ（アプリ名・バージョン）
        title_label = QLabel(f"{APP_NAME}  v{APP_VERSION}", self)
        title_label.setStyleSheet("font-size: 14pt; font-weight: bold; color: #2CB1E1;")
        layout.addWidget(title_label)

        subtitle_label = QLabel(
            "ATOM Cam 録画動画および MP4 ファイル向けの流星自動検出デスクトップアプリ（日本語 GUI）",
            self,
        )
        subtitle_label.setWordWrap(True)
        layout.addWidget(subtitle_label)

        # 目視確認・完全オフライン案内
        notice_label = QLabel(
            f"{MANUAL_REVIEW_NOTICE}\n{OFFLINE_NOTICE}",
            self,
        )
        notice_label.setProperty("role", "notice")
        notice_label.setWordWrap(True)
        layout.addWidget(notice_label)

        # 出典クレジットカード
        credit_frame = QFrame(self)
        credit_frame.setProperty("panelCard", True)
        credit_layout = QVBoxLayout(credit_frame)
        credit_layout.setContentsMargins(12, 10, 12, 10)
        credit_layout.setSpacing(6)

        credit_heading = QLabel("出典クレジット・ライセンスに関する重要事項", credit_frame)
        credit_heading.setStyleSheet("font-weight: bold; color: #2CB1E1;")
        credit_layout.addWidget(credit_heading)

        credit_body = QLabel(
            f"本アプリの流星検出コア（ファイル方式の DetectMeteor 相当）は、"
            f"公開リポジトリ「{UPSTREAM_REPO_NAME}」（作者: {UPSTREAM_AUTHOR} 氏）を移植・統合したものです。\n"
            f"出典 URL: {UPSTREAM_REPO_URL}\n\n"
            f"{UPSTREAM_LICENSE_NOTE}\n"
            "元リポジトリに明示的な LICENSE ファイルが存在しないため、本アプリの利用は個人利用の範囲に留めてください。",
            credit_frame,
        )
        credit_body.setWordWrap(True)
        credit_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        credit_layout.addWidget(credit_body)

        layout.addWidget(credit_frame)

        # 変更点・区分説明（読み取り専用テキスト）
        diff_label = QLabel("元実装からの主な変更点・新規 GUI との区分:", self)
        diff_label.setProperty("role", "muted")
        layout.addWidget(diff_label)

        details_edit = QPlainTextEdit(self)
        details_edit.setReadOnly(True)
        details_edit.setPlainText(CORE_MODIFICATIONS_SUMMARY)
        layout.addWidget(details_edit, 1)

        # 閉じるボタン
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_close = QPushButton("閉じる", self)
        btn_close.setProperty("variant", "primary")
        btn_close.clicked.connect(self.accept)
        btn_row.addWidget(btn_close)
        layout.addLayout(btn_row)
