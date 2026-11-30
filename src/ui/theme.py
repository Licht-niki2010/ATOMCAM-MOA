"""天体写真・夜間観測向けの落ち着いたダークテーマ配色と QSS スタイル定義。

白背景・黒文字のウィジェットが混在しないよう、主要な Qt ウィジェット全般
（入力欄・ボタン・ツリー・リスト・プログレスバー・スクロールバー・ダイアログ）を網羅する。
"""

from __future__ import annotations

# --- 天体観測向けダークカラーパレット定数 ---
COLOR_BG_WINDOW = "#0C1018"       # メイン背景（深い夜空の濃紺）
COLOR_BG_PANEL = "#131926"        # パネル／グループ背景
COLOR_BG_INPUT = "#0A0E15"        # 入力欄／ツリー／ログ背景
COLOR_BG_ELEVATED = "#1B2333"     # ボタン・ヘッダ等の標準面
COLOR_BG_HOVER = "#242F44"        # ホバー時の面
COLOR_BG_SELECTED = "#16384C"     # 選択行の背景（控えめな深シアン）

COLOR_BORDER = "#293549"          # 標準境界線
COLOR_BORDER_FOCUS = "#38BDF8"    # フォーカス時のシアン境界線

COLOR_TEXT_PRIMARY = "#E4ECF7"    # 主テキスト（眩しすぎないオフホワイト）
COLOR_TEXT_MUTED = "#90A0B7"      # 補助テキスト・説明文
COLOR_TEXT_DISABLED = "#58667B"   # 無効状態テキスト

COLOR_ACCENT_CYAN = "#2CB1E1"     # プライマリ・シアンアクセント
COLOR_ACCENT_CYAN_HOVER = "#47C3EF"
COLOR_ACCENT_CYAN_PRESSED = "#1E8FB8"

COLOR_ACCENT_AMBER = "#D99B26"    # 注意・ハイライト用アンバー
COLOR_ACCENT_AMBER_BG = "#241D11" # 注意バナー背景

COLOR_DANGER = "#C94040"          # 安全中止ボタン等の赤系
COLOR_DANGER_HOVER = "#DC5252"
COLOR_DANGER_PRESSED = "#A83232"

COLOR_SUCCESS = "#34B88A"         # 完了・有効インジケータ

FONT_FAMILY_UI = '"Yu Gothic UI", "Meiryo UI", "Meiryo", "Segoe UI", sans-serif'
FONT_FAMILY_MONO = '"Consolas", "Cascadia Mono", "MS Gothic", monospace'


def get_stylesheet() -> str:
    """アプリケーション全体へ適用するダークテーマ QSS を返す。"""
    return f"""
/* 全体基本設定 */
QWidget {{
    background-color: {COLOR_BG_WINDOW};
    color: {COLOR_TEXT_PRIMARY};
    font-family: {FONT_FAMILY_UI};
    font-size: 9.5pt;
}}

QMainWindow, QDialog, QMessageBox {{
    background-color: {COLOR_BG_WINDOW};
    color: {COLOR_TEXT_PRIMARY};
}}

/* メニューバー・メニュー・ステータスバー */
QMenuBar {{
    background-color: {COLOR_BG_PANEL};
    color: {COLOR_TEXT_PRIMARY};
    border-bottom: 1px solid {COLOR_BORDER};
    padding: 2px 6px;
}}

QMenuBar::item {{
    background: transparent;
    padding: 4px 10px;
    border-radius: 4px;
}}

QMenuBar::item:selected {{
    background-color: {COLOR_BG_HOVER};
}}

QMenu {{
    background-color: {COLOR_BG_PANEL};
    color: {COLOR_TEXT_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    padding: 4px;
}}

QMenu::item {{
    padding: 6px 20px;
    border-radius: 3px;
}}

QMenu::item:selected {{
    background-color: {COLOR_BG_SELECTED};
}}

QStatusBar {{
    background-color: {COLOR_BG_PANEL};
    color: {COLOR_TEXT_MUTED};
    border-top: 1px solid {COLOR_BORDER};
}}

/* グループボックス・パネル枠 */
QGroupBox {{
    background-color: {COLOR_BG_PANEL};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: bold;
    color: {COLOR_TEXT_PRIMARY};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    background-color: {COLOR_BG_WINDOW};
    color: {COLOR_ACCENT_CYAN};
}}

QFrame {{
    background-color: transparent;
}}

QFrame[panelCard="true"] {{
    background-color: {COLOR_BG_PANEL};
    border: 1px solid {COLOR_BORDER};
    border-radius: 6px;
}}

/* ラベル（役割別の属性指定対応） */
QLabel {{
    background-color: transparent;
    color: {COLOR_TEXT_PRIMARY};
}}

QLabel[role="muted"] {{
    color: {COLOR_TEXT_MUTED};
    font-size: 8.5pt;
}}

QLabel[role="notice"] {{
    background-color: {COLOR_ACCENT_AMBER_BG};
    color: #F3D08A;
    border: 1px solid {COLOR_ACCENT_AMBER};
    border-radius: 5px;
    padding: 7px 10px;
}}

QLabel[role="dropzone"] {{
    background-color: {COLOR_BG_INPUT};
    color: {COLOR_TEXT_MUTED};
    border: 2px dashed {COLOR_BORDER};
    border-radius: 6px;
    padding: 14px;
}}

QLabel[role="dropzoneActive"] {{
    background-color: {COLOR_BG_SELECTED};
    color: {COLOR_TEXT_PRIMARY};
    border: 2px dashed {COLOR_ACCENT_CYAN};
    border-radius: 6px;
    padding: 14px;
}}

/* ボタン */
QPushButton {{
    background-color: {COLOR_BG_ELEVATED};
    color: {COLOR_TEXT_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    border-radius: 5px;
    padding: 6px 14px;
    min-height: 22px;
}}

QPushButton:hover {{
    background-color: {COLOR_BG_HOVER};
    border-color: {COLOR_ACCENT_CYAN};
}}

QPushButton:pressed {{
    background-color: {COLOR_BG_SELECTED};
}}

QPushButton:disabled {{
    background-color: {COLOR_BG_PANEL};
    color: {COLOR_TEXT_DISABLED};
    border-color: #1F2837;
}}

QPushButton[variant="primary"] {{
    background-color: {COLOR_ACCENT_CYAN};
    color: #06131E;
    border: 1px solid {COLOR_ACCENT_CYAN};
    font-weight: bold;
}}

QPushButton[variant="primary"]:hover {{
    background-color: {COLOR_ACCENT_CYAN_HOVER};
    border-color: {COLOR_ACCENT_CYAN_HOVER};
}}

QPushButton[variant="primary"]:pressed {{
    background-color: {COLOR_ACCENT_CYAN_PRESSED};
}}

QPushButton[variant="primary"]:disabled {{
    background-color: #1A3A4A;
    color: {COLOR_TEXT_DISABLED};
    border-color: #1F3E4E;
}}

QPushButton[variant="danger"] {{
    background-color: {COLOR_DANGER};
    color: #FFFFFF;
    border: 1px solid {COLOR_DANGER};
    font-weight: bold;
}}

QPushButton[variant="danger"]:hover {{
    background-color: {COLOR_DANGER_HOVER};
}}

QPushButton[variant="danger"]:pressed {{
    background-color: {COLOR_DANGER_PRESSED};
}}

QPushButton[variant="danger"]:disabled {{
    background-color: #361D22;
    color: {COLOR_TEXT_DISABLED};
    border-color: #42242A;
}}

/* 入力欄・テキストエリア・スピンボックス */
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {{
    background-color: {COLOR_BG_INPUT};
    color: {COLOR_TEXT_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    border-radius: 4px;
    padding: 4px 8px;
    selection-background-color: {COLOR_BG_SELECTED};
    selection-color: {COLOR_TEXT_PRIMARY};
}}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QComboBox:focus {{
    border-color: {COLOR_BORDER_FOCUS};
}}

QLineEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{
    background-color: {COLOR_BG_PANEL};
    color: {COLOR_TEXT_DISABLED};
}}

QPlainTextEdit[role="log"] {{
    font-family: {FONT_FAMILY_MONO};
    font-size: 8.5pt;
}}

QSpinBox::up-button, QSpinBox::down-button {{
    background-color: {COLOR_BG_ELEVATED};
    border-left: 1px solid {COLOR_BORDER};
    width: 18px;
}}

QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {COLOR_BG_HOVER};
}}

QComboBox QAbstractItemView {{
    background-color: {COLOR_BG_PANEL};
    color: {COLOR_TEXT_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    selection-background-color: {COLOR_BG_SELECTED};
}}

/* スライダー */
QSlider {{
    background: transparent;
}}

QSlider::groove:horizontal {{
    border: 1px solid {COLOR_BORDER};
    height: 6px;
    background: {COLOR_BG_INPUT};
    border-radius: 3px;
}}

QSlider::sub-page:horizontal {{
    background: {COLOR_ACCENT_CYAN};
    border: 1px solid {COLOR_ACCENT_CYAN};
    height: 6px;
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    background: {COLOR_TEXT_PRIMARY};
    border: 2px solid {COLOR_ACCENT_CYAN};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}}

QSlider::handle:horizontal:hover {{
    background: {COLOR_ACCENT_CYAN_HOVER};
}}

/* チェックボックス・ラジオボタン */
QCheckBox, QRadioButton {{
    background: transparent;
    color: {COLOR_TEXT_PRIMARY};
    spacing: 7px;
}}

QCheckBox:disabled, QRadioButton:disabled {{
    color: {COLOR_TEXT_DISABLED};
}}

QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 3px;
    border: 1px solid {COLOR_BORDER};
    background-color: {COLOR_BG_INPUT};
}}

QCheckBox::indicator:hover {{
    border-color: {COLOR_ACCENT_CYAN};
}}

QCheckBox::indicator:checked {{
    background-color: {COLOR_ACCENT_CYAN};
    border-color: {COLOR_ACCENT_CYAN};
}}

QRadioButton::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 8px;
    border: 1px solid {COLOR_BORDER};
    background-color: {COLOR_BG_INPUT};
}}

QRadioButton::indicator:hover {{
    border-color: {COLOR_ACCENT_CYAN};
}}

QRadioButton::indicator:checked {{
    background-color: {COLOR_ACCENT_CYAN};
    border: 3px solid {COLOR_BG_INPUT};
}}

/* ツリー・リスト・テーブル */
QTreeWidget, QTreeView, QListWidget, QListView {{
    background-color: {COLOR_BG_INPUT};
    color: {COLOR_TEXT_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    border-radius: 4px;
    alternate-background-color: #0E131D;
    outline: 0;
}}

QTreeWidget::item, QListWidget::item {{
    padding: 3px 4px;
}}

QTreeWidget::item:hover, QListWidget::item:hover {{
    background-color: {COLOR_BG_ELEVATED};
}}

QTreeWidget::item:selected, QListWidget::item:selected {{
    background-color: {COLOR_BG_SELECTED};
    color: {COLOR_TEXT_PRIMARY};
}}

QTreeView::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid {COLOR_BORDER};
    background-color: {COLOR_BG_PANEL};
}}

QTreeView::indicator:checked {{
    background-color: {COLOR_ACCENT_CYAN};
    border-color: {COLOR_ACCENT_CYAN};
}}

QTreeView::indicator:indeterminate {{
    background-color: {COLOR_ACCENT_AMBER};
    border-color: {COLOR_ACCENT_AMBER};
}}

QHeaderView::section {{
    background-color: {COLOR_BG_ELEVATED};
    color: {COLOR_TEXT_MUTED};
    border: none;
    border-bottom: 1px solid {COLOR_BORDER};
    border-right: 1px solid {COLOR_BORDER};
    padding: 4px 8px;
    font-weight: bold;
}}

/* プログレスバー */
QProgressBar {{
    background-color: {COLOR_BG_INPUT};
    color: {COLOR_TEXT_PRIMARY};
    border: 1px solid {COLOR_BORDER};
    border-radius: 4px;
    text-align: center;
    min-height: 18px;
    font-size: 8.5pt;
}}

QProgressBar::chunk {{
    background-color: {COLOR_ACCENT_CYAN};
    border-radius: 3px;
}}

/* スクロールエリア・スクロールバー */
QScrollArea {{
    background-color: {COLOR_BG_INPUT};
    border: 1px solid {COLOR_BORDER};
    border-radius: 4px;
}}

QScrollArea > QWidget > QWidget {{
    background-color: {COLOR_BG_INPUT};
}}

QScrollBar:vertical {{
    background-color: {COLOR_BG_INPUT};
    width: 11px;
    margin: 0;
}}

QScrollBar::handle:vertical {{
    background-color: {COLOR_BORDER};
    min-height: 24px;
    border-radius: 4px;
    margin: 2px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: #3E4F6B;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}

QScrollBar:horizontal {{
    background-color: {COLOR_BG_INPUT};
    height: 11px;
    margin: 0;
}}

QScrollBar::handle:horizontal {{
    background-color: {COLOR_BORDER};
    min-width: 24px;
    border-radius: 4px;
    margin: 2px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: #3E4F6B;
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}

/* スプリッタ・ツールチップ */
QSplitter::handle {{
    background-color: {COLOR_BORDER};
}}

QSplitter::handle:hover {{
    background-color: {COLOR_ACCENT_CYAN};
}}

QToolTip {{
    background-color: {COLOR_BG_ELEVATED};
    color: {COLOR_TEXT_PRIMARY};
    border: 1px solid {COLOR_ACCENT_CYAN};
    padding: 4px 6px;
}}
"""
