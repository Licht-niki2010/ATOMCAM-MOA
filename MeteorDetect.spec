# -*- mode: python ; coding: utf-8 -*-
"""MeteorDetect Desktop PyInstaller ビルド設定ファイル。

標準構成:
    --onedir（フォルダ配布）形式を標準としています。
    OpenCV / PySide6 を含むため、--onedir の方が起動が速く、
    ウイルス対策ソフトの誤検知も抑えやすくなります。

出力先:
    dist/MeteorDetectDesktop/MeteorDetectDesktop.exe

任意の --onefile（単一 EXE）構成へ切り替える場合:
    1. 下部の EXE(...) 呼び出しから `exclude_binaries=True,` を削除する。
    2. `a.binaries, a.datas,` を EXE(...) の引数（a.scripts の後ろ）へ直接渡す。
    3. 最下部の `coll = COLLECT(...)` ブロックを削除またはコメントアウトする。
    ※ --onefile は起動時に %TEMP% へ展開するため初回起動が数秒〜十数秒遅くなります。
"""

import os

block_cipher = None

# 同梱データファイルの組み立て（存在するアセットのみ安全に含める）
datas = []
if os.path.isdir("assets/masks"):
    datas.append(("assets/masks", "assets/masks"))
if os.path.isfile("assets/app_icon.ico"):
    datas.append(("assets/app_icon.ico", "assets"))
# v1.1: 輝星カタログ（astro パッケージの隣に配置し、__file__ 相対で解決される）
if os.path.isfile("src/astro/bright_stars.json"):
    datas.append(("src/astro/bright_stars.json", "astro"))

# アプリアイコンが用意されていれば EXE にも設定する（無ければ省略可）
icon_path = "assets/app_icon.ico" if os.path.isfile("assets/app_icon.ico") else None

# 使用しない大規模モジュールを除外して配布サイズを抑制する
excludes = [
    "tkinter",
    "matplotlib",
    "scipy",
    "pandas",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DExtras",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQml",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
]

a = Analysis(
    ["src/main.py"],
    pathex=["src"],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,  # --onedir 標準設定（--onefile にする場合はここを外す）
    name="MeteorDetectDesktop",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # GUI アプリのためコンソールウィンドウを表示しない
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MeteorDetectDesktop",
)
