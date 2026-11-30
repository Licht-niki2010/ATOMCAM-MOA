"""MeteorDetect Desktop のアプリ情報・出典表記・設定パス定義モジュール。

このファイルは新規作成された GUI / ラッパー側の一部です。
検出アルゴリズムおよび出力仕様は、下記の公開リポジトリに基づいています。
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "MeteorDetect Desktop"
APP_INTERNAL_NAME = "MeteorDetectDesktop"
APP_VERSION = "1.2.0"
APP_WINDOW_TITLE = f"{APP_NAME} v{APP_VERSION}"

# 設定保存ディレクトリ名（%APPDATA%\MeteorDetectDesktop\settings.json）
SETTINGS_DIR_NAME = APP_INTERNAL_NAME
SETTINGS_FILE_NAME = "settings.json"

# 出典情報（元リポジトリの明示）
UPSTREAM_REPO_NAME = "meteor-detect"
UPSTREAM_AUTHOR = "kin-hasegawa"
UPSTREAM_REPO_URL = "https://github.com/kin-hasegawa/meteor-detect"
UPSTREAM_LICENSE_NOTE = (
    "元リポジトリ（https://github.com/kin-hasegawa/meteor-detect）には明示的な LICENSE ファイルが"
    "含まれていません。検出コア（DetectMeteor 相当部分）は元リポジトリ由来の移植コードであり、"
    "本アプリの GUI・ラッパー・スケジューリング制御部分は新規に実装されたものです。"
)

# 元の実装からの変更点・修正点の概要（「このアプリについて」画面等でも参照）
CORE_MODIFICATIONS_SUMMARY = (
    "・ファイル方式の検出コア（DetectMeteor）のみを抽出し、RTSP / YouTube ライブ用コード"
    "（AtomCam クラス、telnetlib、pafy/apafy）および別 CLI の atomutil.py は v1 対象外として分離しています。\n"
    "・元の不具合の修正：1時間一括処理のループで min_length / exposure / opencl が渡されていなかった"
    "問題について、GUI からの指定値が全経路で正しく反映されるよう修正しています。\n"
    "・フレーム読込を imutils.video.FileVideoStream から cv2.VideoCapture へ置き換え、"
    "別スレッド実行時の安全な中止と概算進捗の取得に対応しています。\n"
    "・単体 MP4 入力時はファイルの更新時刻を基準とし、経過秒数の加算で日時（分・時・日）を正しく繰り上げます"
    "（ATOM Cam 階層フォルダは元の互換命名を維持）。\n"
    "・警告抑制（-s / stderr の dup2）は GUI ログ出力維持のため未実装としています。"
)

MANUAL_REVIEW_NOTICE = (
    "本アプリは直線状の光跡を機械的に抽出します。飛行機・人工衛星・虫・ノイズなども検出されるため、"
    "最終的な流星の判定は出力された比較明合成画像（JPG）および切り出し動画（MP4）の目視確認で行ってください。"
)

OFFLINE_NOTICE = (
    "本アプリは完全オフラインで動作します。ネットワーク送信、テレメトリ収集、自動アップデート機能は一切ありません。"
)


def get_appdata_dir() -> Path:
    """Windows の %APPDATA% 配下のアプリ専用設定フォルダパスを返す。"""
    appdata = os.environ.get("APPDATA")
    if appdata:
        base_dir = Path(appdata)
    else:
        base_dir = Path.home() / "AppData" / "Roaming"
    return base_dir / SETTINGS_DIR_NAME


def get_settings_file_path() -> Path:
    """設定ファイル（settings.json）のフルパスを返す。"""
    return get_appdata_dir() / SETTINGS_FILE_NAME
