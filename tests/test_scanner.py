"""scanner: ATOM Cam 日時復元（record/・HH フォルダ単体・複数 MP4・推定警告）のテスト。"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from core.models import SourceKind
from core.scanner import (
    TIME_ESTIMATED_WARNING,
    parse_atom_datetime_from_path,
    scan_input_path,
    scan_mp4_files,
)


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def _all_items(result):
    if result.source_kind == SourceKind.ATOMCAM:
        return [
            it
            for dg in result.date_groups
            for hg in dg.hours
            for it in hg.items
        ]
    return list(result.single_items)


def test_parse_path_ok_and_invalid(tmp_path):
    p = tmp_path / "record" / "20240812" / "03" / "05.mp4"
    date_str, hour_str, minute_str, dt = parse_atom_datetime_from_path(p)
    assert (date_str, hour_str, minute_str) == ("20240812", "03", "05")
    assert dt == datetime(2024, 8, 12, 3, 5)
    assert parse_atom_datetime_from_path(tmp_path / "clip.mp4") is None
    assert parse_atom_datetime_from_path(tmp_path / "20240812" / "25" / "05.mp4") is None
    assert parse_atom_datetime_from_path(tmp_path / "20240812" / "03" / "60.mp4") is None
    assert parse_atom_datetime_from_path(tmp_path / "20241312" / "03" / "05.mp4") is None


def test_record_folder_is_searched(tmp_path):
    """record/ を含む上位フォルダを選んでも日付階層を見つける。"""
    _touch(tmp_path / "sd" / "record" / "20240812" / "03" / "00.mp4")
    _touch(tmp_path / "sd" / "record" / "20240812" / "03" / "01.mp4")
    _touch(tmp_path / "sd" / "record" / "20240813" / "00" / "10.mp4")
    for target in (tmp_path / "sd", tmp_path / "sd" / "record"):
        result, msg = scan_input_path(target)
        assert msg is None
        assert result.source_kind == SourceKind.ATOMCAM
        assert result.total_files == 3
        assert [g.date_str for g in result.date_groups] == ["20240812", "20240813"]


def test_hh_folder_only(tmp_path):
    base = tmp_path / "record" / "20240812"
    _touch(base / "03" / "00.mp4")
    _touch(base / "03" / "30.mp4")
    _touch(base / "04" / "00.mp4")
    result, msg = scan_input_path(base / "03")
    assert msg is None
    assert result.source_kind == SourceKind.ATOMCAM
    assert result.total_files == 2
    items = _all_items(result)
    assert [i.base_datetime for i in items] == [
        datetime(2024, 8, 12, 3, 0),
        datetime(2024, 8, 12, 3, 30),
    ]
    assert all(i.date_str == "20240812" and i.hour_str == "03" for i in items)


def test_multiple_mp4_recover_datetime(tmp_path):
    a = _touch(tmp_path / "record" / "20240812" / "03" / "07.mp4")
    b = _touch(tmp_path / "record" / "20240812" / "03" / "08.mp4")
    # mtime は全く別の日時にしておく（推定ではなくパスが使われることの確認）
    os.utime(a, (0, 86400 * 365))
    result, msg = scan_mp4_files([b, a])
    assert msg is None
    items = _all_items(result)
    assert [i.base_datetime for i in items] == [
        datetime(2024, 8, 12, 3, 7),
        datetime(2024, 8, 12, 3, 8),
    ]
    assert all(i.source_kind == SourceKind.ATOMCAM for i in items)
    assert items[0].minute_str == "07"


def test_single_mp4_path_recovered(tmp_path):
    p = _touch(tmp_path / "20240812" / "03" / "07.mp4")
    result, msg = scan_input_path(p)
    assert msg is None
    item = result.single_items[0]
    assert item.base_datetime == datetime(2024, 8, 12, 3, 7)
    assert item.source_kind == SourceKind.ATOMCAM


def test_single_mp4_unrecoverable_warns_estimated(tmp_path):
    p = _touch(tmp_path / "misc" / "clip.mp4")
    result, msg = scan_input_path(p)
    assert msg is not None and TIME_ESTIMATED_WARNING in msg
    item = result.single_items[0]
    assert item.source_kind == SourceKind.SINGLE_MP4
    assert item.base_datetime is not None


def test_multiple_mp4_mixed_warns_only_for_unrecoverable(tmp_path):
    ok = _touch(tmp_path / "20240812" / "03" / "07.mp4")
    ng = _touch(tmp_path / "other" / "clip.mp4")
    result, msg = scan_mp4_files([ok, ng])
    assert TIME_ESTIMATED_WARNING in msg
    assert "clip.mp4" in msg and "07.mp4" not in msg
    assert result.total_files == 2


def test_folder_with_plain_mp4s_warns(tmp_path):
    _touch(tmp_path / "x" / "a.mp4")
    result, msg = scan_input_path(tmp_path / "x")
    assert result.source_kind == SourceKind.SINGLE_MP4
    assert TIME_ESTIMATED_WARNING in msg


def test_relative_hh_folder_and_mp4_recover_datetime(tmp_path, monkeypatch):
    date_dir = tmp_path / "record" / "20240812"
    _touch(date_dir / "03" / "07.mp4")

    monkeypatch.chdir(date_dir)
    result, msg = scan_input_path(Path("03"))
    assert msg is None
    assert result.source_kind == SourceKind.ATOMCAM
    assert _all_items(result)[0].base_datetime == datetime(2024, 8, 12, 3, 7)

    monkeypatch.chdir(date_dir / "03")
    result_dot, msg_dot = scan_input_path(Path("."))
    assert msg_dot is None
    assert result_dot.source_kind == SourceKind.ATOMCAM
    assert _all_items(result_dot)[0].base_datetime == datetime(2024, 8, 12, 3, 7)

    result_file, msg_file = scan_input_path(Path("07.mp4"))
    assert msg_file is None
    item = result_file.single_items[0]
    assert item.source_kind == SourceKind.ATOMCAM
    assert item.base_datetime == datetime(2024, 8, 12, 3, 7)

