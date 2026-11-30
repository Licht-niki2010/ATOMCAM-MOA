"""カメラ設置ごとの天球較正プロファイル（CalibrationModel）の JSON 永続化モジュール。

保存先:
    app_info.get_appdata_dir() / "calibrations" / "<プロファイル名>.json"
    （Windows 環境では %APPDATA%\\MeteorDetectDesktop\\calibrations\\<プロファイル名>.json）

設計メモ:
    - 保存・読み込みの JSON 形式は astro.astro_coords.CalibrationModel の
      to_dict() / from_dict() をそのまま使う（このモジュールは較正計算そのもの
      を持たず、永続化だけを担当する）。
    - 保存は settings_store と同じ方式（同一フォルダ内の一時ファイルへ書き出し
      てから os.replace() で原子的置換）を用い、書き込み途中のクラッシュで
      既存の較正ファイルを壊さない。
    - 読み込み失敗（ファイル不在・壊れた JSON・型不正・較正モデルとして不正）
      は例外を投げず、(None, 理由) を返す。
    - 一覧取得はファイル名（プロファイル名）ごとに要約（星数・次数・RMS・較正
      日時）を返す。壊れたファイルは一覧から除外せず、summary に error
      を入れて返す（GUI で「壊れています」と表示できるようにするため）。

公開 API:
    - get_calibrations_dir() -> Path
    - sanitize_profile_name(name: str) -> str
    - calibration_file_path(name: str) -> Path
    - save_calibration(model: CalibrationModel, name: str) -> tuple[bool, str]
    - load_calibration(name: str) -> tuple[CalibrationModel | None, str | None]
    - delete_calibration(name: str) -> tuple[bool, str]
    - list_calibrations() -> list[CalibrationSummary]
    - profile_exists(name: str) -> bool
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app_info import get_appdata_dir
from astro.astro_coords import CalibrationModel

__all__ = [
    "CalibrationSummary",
    "calibration_file_path",
    "delete_calibration",
    "get_calibrations_dir",
    "list_calibrations",
    "load_calibration",
    "profile_exists",
    "sanitize_profile_name",
    "save_calibration",
]


@dataclass(frozen=True)
class CalibrationSummary:
    """保存済み較正プロファイル1件の要約（list_calibrations() の戻り値）。"""

    name: str
    file_name: str
    path: Path
    star_count: int | None = None
    degree: int | None = None
    rms_deg: float | None = None
    max_error_deg: float | None = None
    calibrated_at: str | None = None
    error: str | None = None


def get_calibrations_dir() -> Path:
    """較正プロファイルの保存フォルダを返す（無ければ作成する）。

    settings_store と同じ APPDATA 解決方式（app_info.get_appdata_dir()）
    を使う。
    """
    calibrations_dir = get_appdata_dir() / "calibrations"
    calibrations_dir.mkdir(parents=True, exist_ok=True)
    return calibrations_dir


def sanitize_profile_name(name: str) -> str:
    """プロファイル名をファイル名として安全な形へ変換する。

    - 前後の空白を除去する。
    - 空文字なら "default" を返す。
    - Windows でファイル名に使えない文字（\\/:*?"<>| と制御文字）は
      "_" に置き換える。それ以外の文字（日本語を含む）はそのまま保持する。
      [Claude修正] 元出力は英数字以外を全て "_" 化しており、日本語の
      プロファイル名（例: 実家）が "default" に潰れてしまうため修正した。
    - 先頭・末尾の "." / "-" は除去する（"." / ".." になるのを防ぐ）。
    - Windows の予約デバイス名（COM1〜COM9 / LPT1〜LPT9 / CON / PRN / AUX / NUL）
      はファイル名として使えないため、先頭に "_" を付けて回避する。
      [Claude修正] 元出力の予約名集合は "COM 1" のように空白を含んでおり
      判定が一切働かなかったため、正しい表記に修正した。
    """
    if name is None:
        return "default"
    name = str(name).strip()
    if not name:
        return "default"
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip("._-")
    if not name:
        return "default"
    upper = name.upper()
    reserved = {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)} | {"CON", "PRN", "AUX", "NUL"}
    if upper in reserved:
        return f"_{name}"
    return name


def calibration_file_path(name: str) -> Path:
    """プロファイル名に対応する JSON ファイルのパスを返す。

    プロファイル名は sanitize_profile_name() で安全化してから使う。
    """
    sanitized = sanitize_profile_name(name)
    return get_calibrations_dir() / f"{sanitized}.json"


def _build_summary(path: Path) -> CalibrationSummary:
    """較正 JSON ファイル1件から要約を組み立てる。

    壊れたファイルの場合は、star_count 等を None とし、error に理由を
    入れた CalibrationSummary を返す（例外は投げない）。
    """
    name = path.stem
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, UnicodeDecodeError) as exc:
        return CalibrationSummary(
            name=name,
            file_name=path.name,
            path=path,
            error=f"読み込みに失敗しました: {exc}",
        )
    except json.JSONDecodeError as exc:
        return CalibrationSummary(
            name=name,
            file_name=path.name,
            path=path,
            error=f"JSON の解析に失敗しました: {exc}",
        )
    if not isinstance(data, dict):
        return CalibrationSummary(
            name=name,
            file_name=path.name,
            path=path,
            error="JSON の内容がオブジェクト（辞書）ではありません。",
        )
    try:
        model, reason = _model_from_dict(data)
    except Exception as exc:  # noqa: BLE001 - 要約表示のため、ここでは全例外を回収する
        return CalibrationSummary(
            name=name,
            file_name=path.name,
            path=path,
            error=f"較正モデルへの変換に失敗しました: {exc}",
        )
    if model is None:
        return CalibrationSummary(
            name=name,
            file_name=path.name,
            path=path,
            error=reason or "較正モデルへの変換に失敗しました。",
        )
    # [Claude修正] CalibrationModel に star_count / rms_deg 等の属性は無く、
    # 実値は summary（CalibrationFitSummary）と calibrated_at_utc にある。
    # 元出力の属性参照は AttributeError で一覧取得が落ちるため修正した。
    summary = model.summary
    return CalibrationSummary(
        name=name,
        file_name=path.name,
        path=path,
        star_count=summary.star_count if summary is not None else len(model.stars),
        degree=model.degree,
        rms_deg=summary.rms_error_deg if summary is not None else None,
        max_error_deg=summary.max_error_deg if summary is not None else None,
        calibrated_at=model.calibrated_at_utc.isoformat(),
    )


def _model_from_dict(data: dict) -> tuple[CalibrationModel | None, str | None]:
    """CalibrationModel.from_dict() を呼び、(model, reason) を返す。

    from_dict() が例外を投げた場合は、ここでは例外をそのまま伝播させる
    （呼び出し側で回収する）。
    """
    model = CalibrationModel.from_dict(data)
    return model, None


def save_calibration(model: CalibrationModel, name: str) -> tuple[bool, str]:
    """較正モデルを JSON として保存する。

    保存先は get_calibrations_dir() / "<サニタイズ済みプロファイル名>.json"。
    settings_store と同じ方式（同一フォルダ内の一時ファイルへ書き出して
    から os.replace() で原子的置換）で書き込む。

    Returns:
        (True, 成功メッセージ) または (False, 失敗理由)
    """
    if model is None:
        return False, "保存する較正モデルがありません。"
    path = calibration_file_path(name)
    payload = model.to_dict()
    payload["profile_name"] = sanitize_profile_name(name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.stem}-", suffix=".tmp", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.write("\n")
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except (OSError, TypeError, ValueError) as exc:
        return False, f"較正の保存に失敗しました: {exc}"
    return True, f"Calibration '{sanitize_profile_name(name)}' を保存しました。"


def load_calibration(name: str) -> tuple[CalibrationModel | None, str | None]:
    """較正 JSON ファイルを読み込み、CalibrationModel を復元する。

    失敗時は例外を投げず、(None, 理由) を返す。

    Returns:
        (CalibrationModel, None) または (None, 失敗理由)
    """
    path = calibration_file_path(name)
    if not path.exists():
        return None, f"較正ファイルが見つかりません: {path.name}"
    try:
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"較正ファイルの読み込みに失敗しました: {exc}"
    except json.JSONDecodeError as exc:
        return None, f"較正ファイルの JSON 解析に失敗しました: {exc}"
    if not isinstance(data, dict):
        return None, "較正ファイルの内容がオブジェクト（辞書）ではありません。"
    try:
        model, reason = _model_from_dict(data)
    except Exception as exc:  # noqa: BLE001 - 読み込み失敗は (None, 理由) で返す
        return None, f"較正モデルへの変換に失敗しました: {exc}"
    if model is None:
        return None, reason or "較正モデルへの変換に失敗しました。"
    return model, None


def delete_calibration(name: str) -> tuple[bool, str]:
    """較正 JSON ファイルを削除する。

    Returns:
        (True, 成功メッセージ) または (False, 失敗理由)
    """
    path = calibration_file_path(name)
    if not path.exists():
        return False, f"較正ファイルが見つかりません: {path.name}"
    try:
        path.unlink()
    except OSError as exc:
        return False, f"較正の削除に失敗しました: {exc}"
    return True, f"Calibration '{sanitize_profile_name(name)}' を削除しました。"


def list_calibrations() -> list[CalibrationSummary]:
    """保存済み較正プロファイルの一覧を返す。

    壊れたファイルも一覧に含め、summary.error に理由を入れる。
    並び順はプロファイル名の昇順（大文字・小文字を区別しない）。
    """
    calibrations_dir = get_calibrations_dir()
    summaries: list[CalibrationSummary] = []
    for path in sorted(calibrations_dir.glob("*.json"), key=lambda p: p.name.lower()):
        summaries.append(_build_summary(path))
    return summaries


def profile_exists(name: str) -> bool:
    """指定したプロファイル名の較正ファイルが存在するかどうかを返す。"""
    return calibration_file_path(name).exists()
