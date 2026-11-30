"""入力パス（ATOM Cam 階層フォルダ／単体 MP4／通常フォルダ）の走査モジュール。

公開 API と戻り値の契約:
    - scan_input_path(target_path: str | Path) -> tuple[ScanResult, str | None]
        1つのフォルダまたはファイルを受け取り、(ScanResult, 理由メッセージ) を返す。
        正常に1件以上の対象 MP4 が見つかった場合、第2要素は None となる。
        パスが存在しない・対象 MP4 が0件・非対応ファイルの場合は、例外を送出せず
        空の ScanResult と理由メッセージ（日本語）を返す。

    - scan_mp4_files(file_paths: list[str | Path]) -> tuple[ScanResult, str | None]
        複数の MP4 ファイルが同時に選択・ドロップされた場合に、
        単体 MP4 の集まり (SourceKind.SINGLE_MP4) として ScanResult を組み立てる。

    各 VideoTaskItem には必ず base_datetime を設定する:
        - ATOM Cam 階層 (YYYYMMDD/HH/[0-9][0-9].mp4): パスから解釈した開始日時
        - 単体 MP4: ファイルの更新時刻 (st_mtime) をローカル時刻へ変換した日時
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from .models import (
    AtomCamDateGroup,
    AtomCamHourGroup,
    ScanResult,
    SourceKind,
    VideoTaskItem,
)

# 元の atomcam.py の流儀に合わせた ATOM Cam 階層パターン
_RE_DATE_DIR = re.compile(r"^\d{8}$")
_RE_HOUR_DIR = re.compile(r"^\d{2}$")
_RE_MIN_MP4 = re.compile(r"^\d{2}$")


def _is_valid_date_dir(dir_path: Path) -> bool:
    """ディレクトリ名が有効な YYYYMMDD 日付形式かを判定する。"""
    if not dir_path.is_dir() or not _RE_DATE_DIR.match(dir_path.name):
        return False
    try:
        datetime.strptime(dir_path.name, "%Y%m%d")
        return True
    except ValueError:
        return False


def _is_valid_hour_dir(dir_path: Path) -> bool:
    """ディレクトリ名が有効な HH (00〜23) 時刻形式かを判定する。"""
    if not dir_path.is_dir() or not _RE_HOUR_DIR.match(dir_path.name):
        return False
    hour = int(dir_path.name)
    return 0 <= hour <= 23


def _is_valid_atomcam_mp4(file_path: Path) -> bool:
    """ファイル名が [0-9][0-9].mp4 (00〜59分) 形式かを判定する。"""
    if not file_path.is_file():
        return False
    if file_path.suffix.lower() != ".mp4":
        return False
    if not _RE_MIN_MP4.match(file_path.stem):
        return False
    minute = int(file_path.stem)
    return 0 <= minute <= 59


def _get_file_mtime_local(file_path: Path) -> datetime:
    """ファイルの更新時刻をローカル時刻の datetime（秒精度）として取得する。"""
    ts = file_path.stat().st_mtime
    return datetime.fromtimestamp(ts).replace(microsecond=0)


def _scan_single_date_dir(date_dir: Path) -> AtomCamDateGroup | None:
    """1日分の日付フォルダ (YYYYMMDD) 配下の時刻フォルダと MP4 を昇順で走査する。"""
    date_str = date_dir.name
    hour_groups: list[AtomCamHourGroup] = []

    try:
        hour_candidates = sorted(
            (p for p in date_dir.iterdir() if _is_valid_hour_dir(p)),
            key=lambda p: p.name,
        )
    except OSError:
        return None

    for hour_dir in hour_candidates:
        hour_str = hour_dir.name
        items: list[VideoTaskItem] = []

        try:
            mp4_candidates = sorted(
                (p for p in hour_dir.iterdir() if _is_valid_atomcam_mp4(p)),
                key=lambda p: p.name.lower(),
            )
        except OSError:
            continue

        for mp4_path in mp4_candidates:
            minute_str = mp4_path.stem
            base_dt = datetime.strptime(
                f"{date_str}{hour_str}{minute_str}",
                "%Y%m%d%H%M",
            )
            items.append(
                VideoTaskItem(
                    mp4_path=mp4_path,
                    source_kind=SourceKind.ATOMCAM,
                    date_str=date_str,
                    hour_str=hour_str,
                    minute_str=minute_str,
                    base_datetime=base_dt,
                    display_label=f"{date_str}/{hour_str}/{mp4_path.name}",
                )
            )

        if items:
            hour_groups.append(
                AtomCamHourGroup(
                    date_str=date_str,
                    hour_str=hour_str,
                    hour_dir=hour_dir,
                    items=items,
                )
            )

    if not hour_groups:
        return None

    return AtomCamDateGroup(
        date_str=date_str,
        date_dir=date_dir,
        hours=hour_groups,
    )


def _build_single_item(mp4_path: Path) -> VideoTaskItem:
    """単体 MP4 用の VideoTaskItem を生成する（更新時刻を基準日時として設定）。"""
    mtime_dt = _get_file_mtime_local(mp4_path)
    return VideoTaskItem(
        mp4_path=mp4_path,
        source_kind=SourceKind.SINGLE_MP4,
        base_datetime=mtime_dt,
        display_label=mp4_path.name,
    )


def scan_input_path(target_path: str | Path) -> tuple[ScanResult, str | None]:
    """フォルダまたは MP4 ファイルを走査し、(ScanResult, エラー/理由メッセージ) を返す。"""
    path = Path(target_path)

    if not path.exists():
        empty = ScanResult(root_path=path, source_kind=SourceKind.SINGLE_MP4)
        return empty, f"指定されたパスが存在しません: {path}"

    # 1. 単体ファイルが渡された場合
    if path.is_file():
        if path.suffix.lower() != ".mp4":
            empty = ScanResult(root_path=path, source_kind=SourceKind.SINGLE_MP4)
            return empty, f"MP4 以外のファイルは処理できません: {path.name}"
        try:
            item = _build_single_item(path)
        except OSError as exc:
            empty = ScanResult(root_path=path, source_kind=SourceKind.SINGLE_MP4)
            return empty, f"ファイル情報の読み取りに失敗しました ({path.name}): {exc}"
        return (
            ScanResult(
                root_path=path,
                source_kind=SourceKind.SINGLE_MP4,
                single_items=[item],
            ),
            None,
        )

    # 2. フォルダが渡された場合
    if path.is_dir():
        date_groups: list[AtomCamDateGroup] = []

        # 2a. 渡されたフォルダ自体が日付フォルダ (YYYYMMDD) の場合、その1日分として扱う
        if _is_valid_date_dir(path):
            group = _scan_single_date_dir(path)
            if group is not None:
                date_groups.append(group)
        else:
            # 2b. 配下に日付フォルダ (YYYYMMDD) がある ATOM Cam トップフォルダとして走査
            try:
                date_dirs = sorted(
                    (p for p in path.iterdir() if _is_valid_date_dir(p)),
                    key=lambda p: p.name,
                )
            except OSError as exc:
                empty = ScanResult(root_path=path, source_kind=SourceKind.ATOMCAM)
                return empty, f"フォルダの読み取りに失敗しました ({path}): {exc}"

            for date_dir in date_dirs:
                group = _scan_single_date_dir(date_dir)
                if group is not None:
                    date_groups.append(group)

        if date_groups:
            return (
                ScanResult(
                    root_path=path,
                    source_kind=SourceKind.ATOMCAM,
                    date_groups=date_groups,
                ),
                None,
            )

        # 2c. 日付階層でないフォルダ（または階層が空）で MP4 が直接入っている場合、
        #     単体 MP4 の集まりとして扱う
        try:
            direct_mp4s = sorted(
                (
                    p
                    for p in path.iterdir()
                    if p.is_file() and p.suffix.lower() == ".mp4"
                ),
                key=lambda p: p.name.lower(),
            )
        except OSError as exc:
            empty = ScanResult(root_path=path, source_kind=SourceKind.SINGLE_MP4)
            return empty, f"フォルダの読み取りに失敗しました ({path}): {exc}"

        single_items: list[VideoTaskItem] = []
        for mp4_path in direct_mp4s:
            try:
                single_items.append(_build_single_item(mp4_path))
            except OSError:
                continue

        if single_items:
            return (
                ScanResult(
                    root_path=path,
                    source_kind=SourceKind.SINGLE_MP4,
                    single_items=single_items,
                ),
                None,
            )

        empty = ScanResult(root_path=path, source_kind=SourceKind.ATOMCAM)
        return empty, f"フォルダ内に対象となる MP4 ファイルが見つかりませんでした: {path}"

    empty = ScanResult(root_path=path, source_kind=SourceKind.SINGLE_MP4)
    return empty, f"対応していないパス種別です: {path}"


def scan_mp4_files(file_paths: list[str | Path]) -> tuple[ScanResult, str | None]:
    """複数の単体 MP4 ファイルパスを走査して ScanResult (SINGLE_MP4) にまとめる。"""
    if not file_paths:
        empty = ScanResult(root_path=Path("."), source_kind=SourceKind.SINGLE_MP4)
        return empty, "ファイルが選択されていません。"

    resolved_paths = [Path(p) for p in file_paths]
    single_items: list[VideoTaskItem] = []
    skipped_messages: list[str] = []

    for mp4_path in sorted(resolved_paths, key=lambda p: str(p).lower()):
        if not mp4_path.exists() or not mp4_path.is_file():
            skipped_messages.append(f"存在しないため除外: {mp4_path}")
            continue
        if mp4_path.suffix.lower() != ".mp4":
            skipped_messages.append(f"MP4 以外のため除外: {mp4_path.name}")
            continue
        try:
            single_items.append(_build_single_item(mp4_path))
        except OSError as exc:
            skipped_messages.append(f"読取エラーのため除外 ({mp4_path.name}): {exc}")

    root = resolved_paths[0].parent if len(resolved_paths) > 1 else resolved_paths[0]
    if not single_items:
        empty = ScanResult(root_path=root, source_kind=SourceKind.SINGLE_MP4)
        reason = " / ".join(skipped_messages) if skipped_messages else "有効な MP4 ファイルがありません。"
        return empty, reason

    warning_msg = " / ".join(skipped_messages) if skipped_messages else None
    return (
        ScanResult(
            root_path=root,
            source_kind=SourceKind.SINGLE_MP4,
            single_items=single_items,
        ),
        warning_msg,
    )
