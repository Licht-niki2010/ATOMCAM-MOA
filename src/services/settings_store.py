"""アプリケーション設定の JSON 自動保存・復元モジュール。

保存先:
    app_info.get_settings_file_path() が返すパス
    （Windows 環境では %APPDATA%\\MeteorDetectDesktop\\settings.json）を使用する。

DetectionConfig への変換方法:
    load_settings() で取得した AppSettings インスタンスに対し、
    `config = settings.to_detection_config()` を呼び出すことで
    `core.models.DetectionConfig` へ変換できる。
    また、既存の AppSettings に対して `settings.apply_detection_config(config)`
    または `AppSettings.from_detection_config(config, last_input_path=...)` で
    設定オブジェクトを更新できる。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from app_info import get_settings_file_path
from core.models import DetectionConfig, MaskMode


def default_output_dir() -> str:
    """初回起動時の既定出力先フォルダパスを返す。"""
    return str(Path.home() / "MeteorDetectOutput")


@dataclass(slots=True)
class AppSettings:
    """JSON へ永続化するアプリケーション設定データ。"""

    output_dir: str = field(default_factory=default_output_dir)
    exposure: int = 1
    min_length: int = 30
    mask_mode: str = MaskMode.AUTO.value
    custom_mask_path: str = ""
    use_opencl: bool = False
    last_input_path: str = ""
    calibration_profile: str = ""  # v1.1: 使用する較正プロファイル名（空=較正なし）
    max_perp_deg: float = 12.0  # v1.1: 流星群判定の輻射点許容角（度）
    dedup_enabled: bool = True  # v1.2: チャンク境界の重複候補統合

    def to_detection_config(self) -> DetectionConfig:
        """永続化設定を検出エンジン用の DetectionConfig へ変換する。"""
        out_dir_text = self.output_dir.strip() or default_output_dir()
        try:
            mode = MaskMode(self.mask_mode)
        except ValueError:
            mode = MaskMode.AUTO

        mask_text = self.custom_mask_path.strip()
        custom_mask = Path(mask_text) if mask_text else None

        return DetectionConfig(
            output_dir=Path(out_dir_text),
            exposure=max(1, int(self.exposure)),
            min_length=max(1, int(self.min_length)),
            mask_mode=mode,
            custom_mask_path=custom_mask,
            use_opencl=bool(self.use_opencl),
            dedup_enabled=bool(self.dedup_enabled),
        )

    @classmethod
    def from_detection_config(
        cls,
        config: DetectionConfig,
        last_input_path: str = "",
    ) -> AppSettings:
        """DetectionConfig から保存用の AppSettings を生成する。"""
        return cls(
            output_dir=str(config.output_dir),
            exposure=max(1, int(config.exposure)),
            min_length=max(1, int(config.min_length)),
            mask_mode=config.mask_mode.value,
            custom_mask_path=(
                str(config.custom_mask_path) if config.custom_mask_path is not None else ""
            ),
            use_opencl=bool(config.use_opencl),
            last_input_path=str(last_input_path or ""),
            dedup_enabled=bool(config.dedup_enabled),
        )

    def apply_detection_config(
        self,
        config: DetectionConfig,
        last_input_path: str | None = None,
    ) -> None:
        """既存インスタンスへ DetectionConfig の内容を反映する。

        Muse 点検での追加: docstring で案内されていたのに未実装だったため実装。
        last_input_path は None のとき既存値を保持する。
        """
        self.output_dir = str(config.output_dir)
        self.exposure = max(1, int(config.exposure))
        self.min_length = max(1, int(config.min_length))
        self.mask_mode = config.mask_mode.value
        self.custom_mask_path = (
            str(config.custom_mask_path) if config.custom_mask_path is not None else ""
        )
        self.use_opencl = bool(config.use_opencl)
        self.dedup_enabled = bool(config.dedup_enabled)
        if last_input_path is not None:
            self.last_input_path = str(last_input_path)


def _coerce_str(value: Any, default: str, allow_empty: bool = True) -> str:
    if isinstance(value, str):
        if not allow_empty and not value.strip():
            return default
        return value
    return default


def _coerce_int(value: Any, default: int, minimum: int = 1, maximum: int = 10000) -> int:
    # Python では bool が int のサブクラスのため、bool 値は不正型として弾く
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return max(minimum, min(maximum, value))
    if isinstance(value, float) and value.is_integer():
        return max(minimum, min(maximum, int(value)))
    return default


def _coerce_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _coerce_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    # v1.1: bool は数値として扱わない。NaN / 無限大も既定値へ落とす
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    numeric = float(value)
    if numeric != numeric or numeric in (float("inf"), float("-inf")):
        return default
    return max(minimum, min(maximum, numeric))


def _coerce_mask_mode(value: Any, default: str) -> str:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in (MaskMode.AUTO.value, MaskMode.CUSTOM.value):
            return normalized
    return default


def load_settings(settings_path: Path | None = None) -> AppSettings:
    """設定 JSON を読み込む。

    ファイル未存在、JSON 破損、または個別項目の型不整合があっても例外を送出せず、
    不正な項目のみ既定値へフォールバックした AppSettings を返す。
    """
    defaults = AppSettings()
    target = settings_path if settings_path is not None else get_settings_file_path()

    if not target.exists() or not target.is_file():
        return defaults

    try:
        raw_text = target.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return defaults

    if not isinstance(data, dict):
        return defaults

    return AppSettings(
        output_dir=_coerce_str(data.get("output_dir"), defaults.output_dir, allow_empty=False),
        exposure=_coerce_int(data.get("exposure"), defaults.exposure, minimum=1, maximum=60),
        min_length=_coerce_int(data.get("min_length"), defaults.min_length, minimum=1, maximum=2000),
        mask_mode=_coerce_mask_mode(data.get("mask_mode"), defaults.mask_mode),
        custom_mask_path=_coerce_str(data.get("custom_mask_path"), defaults.custom_mask_path),
        use_opencl=_coerce_bool(data.get("use_opencl"), defaults.use_opencl),
        last_input_path=_coerce_str(data.get("last_input_path"), defaults.last_input_path),
        calibration_profile=_coerce_str(
            data.get("calibration_profile"), defaults.calibration_profile
        ),
        max_perp_deg=_coerce_float(
            data.get("max_perp_deg"), defaults.max_perp_deg, minimum=1.0, maximum=45.0
        ),
        dedup_enabled=_coerce_bool(data.get("dedup_enabled"), defaults.dedup_enabled),
    )


def save_settings(
    settings: AppSettings,
    settings_path: Path | None = None,
) -> Path:
    """設定を JSON として安全に保存する（一時ファイル経由のアトミック置換）。"""
    target = settings_path if settings_path is not None else get_settings_file_path()
    target.parent.mkdir(parents=True, exist_ok=True)

    payload = asdict(settings)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target.parent),
            prefix="settings_",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(serialized)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())

        os.replace(str(tmp_path), str(target))
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    return target
