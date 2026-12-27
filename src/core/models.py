"""MeteorDetect Desktop 全体で共有する構造化データモデル定義（v1.1 拡張版）。

GUI、スキャナ、検出アダプタ、ワーカー、CSV エクスポータ、天球計算間で
型安全にデータを受け渡すために使用する。

v1.1 拡張方針:
    - DetectionRecord へ光跡ピクセル端点・フレーム番号・赤道座標・流星群推定結果の
      各フィールドを追加（すべて後方互換のためデフォルト None / False）。
    - ObserverSite は astro.astro_coords の定義を re-export し、二重定義を避ける。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path

from astro.astro_coords import ObserverSite

__all__ = [
    "MaskMode",
    "SourceKind",
    "ObserverSite",
    "DetectionConfig",
    "DetectionRecord",
    "VideoTaskItem",
    "AtomCamHourGroup",
    "AtomCamDateGroup",
    "ScanResult",
    "RunSummary",
]


class MaskMode(str, Enum):
    """検出用マスクの適用方式。

    元の実装では、黒地に白 (255) で塗られた領域が検出処理から除外される。
    """

    AUTO = "auto"      # 自動生成（1920x1080 右下タイムスタンプ領域を白く塗って除外する既定動作）
    CUSTOM = "custom"  # ユーザーが指定したマスク画像（PNG 等）を使用


class SourceKind(str, Enum):
    """入力ソースの種類。"""

    ATOMCAM = "atomcam"        # ATOM Cam 形式フォルダ階層 (YYYYMMDD/HH/MM.mp4)
    SINGLE_MP4 = "single_mp4"  # 任意の場所に置かれた単体 MP4 ファイル


@dataclass(slots=True)
class DetectionConfig:
    """流星検出の実行設定。"""

    output_dir: Path
    exposure: int = 1
    min_length: int = 30
    mask_mode: MaskMode = MaskMode.AUTO
    custom_mask_path: Path | None = None
    use_opencl: bool = False
    dedup_enabled: bool = True  # v1.2: チャンク境界の重複候補統合

    def __post_init__(self) -> None:
        if not isinstance(self.output_dir, Path):
            self.output_dir = Path(self.output_dir)

        if not isinstance(self.mask_mode, MaskMode):
            self.mask_mode = MaskMode(str(self.mask_mode))

        if self.custom_mask_path is not None and not isinstance(self.custom_mask_path, Path):
            path_text = str(self.custom_mask_path).strip()
            self.custom_mask_path = Path(path_text) if path_text else None

        self.exposure = max(1, int(self.exposure))
        self.min_length = max(1, int(self.min_length))
        self.use_opencl = bool(self.use_opencl)
        self.dedup_enabled = bool(self.dedup_enabled)


@dataclass(slots=True)
class DetectionRecord:
    """1件の流星（光跡）検出結果を表す構造化レコード。

    結果ビューアのギャラリー表示と CSV 書き出しは、すべてこのレコードのみから構築する。
    v1.1 で追加した計測・天球座標・流星群フィールドはすべて任意（v1 後方互換）。
    """

    detected_at: datetime
    source_mp4: Path
    output_jpg: Path
    output_mp4: Path

    # v1.1 エンジン計測フィールド
    start_px: tuple[float, float] | None = None
    end_px: tuple[float, float] | None = None
    appear_frame: int | None = None
    disappear_frame: int | None = None
    chunk_start_frame: int | None = None
    fps: float | None = None
    direction_known: bool = False

    # v1.1 天球座標・流星群推定フィールド
    start_radec: tuple[float, float] | None = None
    end_radec: tuple[float, float] | None = None
    duration_sec: float | None = None
    angular_speed_deg_s: float | None = None
    shower_code: str | None = None
    shower_name: str | None = None
    shower_perp_deg: float | None = None

    # v1.2 精密時刻・軌跡長・重複統合フィールド
    appeared_at: datetime | None = None
    disappeared_at: datetime | None = None
    track_length_deg: float | None = None
    merged_count: int = 1

    # バッチA: 検出に使った動画のフレームサイズ（較正画像との解像度比換算用）
    frame_width: int | None = None
    frame_height: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_mp4, Path):
            self.source_mp4 = Path(self.source_mp4)
        if not isinstance(self.output_jpg, Path):
            self.output_jpg = Path(self.output_jpg)
        if not isinstance(self.output_mp4, Path):
            self.output_mp4 = Path(self.output_mp4)

    @property
    def detected_at_str(self) -> str:
        """表示・CSV 出力用の標準日時文字列 (YYYY-MM-DD HH:MM:SS)。"""
        return self.detected_at.strftime("%Y-%m-%d %H:%M:%S")

    @property
    def detected_time_short(self) -> str:
        """ギャラリーカード用の時刻表示文字列 (HH:MM:SS)。"""
        return self.detected_at.strftime("%H:%M:%S")


@dataclass(slots=True)
class VideoTaskItem:
    """検出処理の対象となる1本の MP4 ファイル単位のタスク情報。"""

    mp4_path: Path
    source_kind: SourceKind
    date_str: str = ""
    hour_str: str = ""
    minute_str: str = ""
    base_datetime: datetime | None = None
    display_label: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.mp4_path, Path):
            self.mp4_path = Path(self.mp4_path)
        if not isinstance(self.source_kind, SourceKind):
            self.source_kind = SourceKind(str(self.source_kind))
        if not self.display_label:
            if (
                self.source_kind == SourceKind.ATOMCAM
                and self.date_str
                and self.hour_str
                and self.minute_str
            ):
                self.display_label = f"{self.date_str}/{self.hour_str}/{self.minute_str}.mp4"
            else:
                self.display_label = self.mp4_path.name


@dataclass(slots=True)
class AtomCamHourGroup:
    """ATOM Cam 形式フォルダ内の「時刻 (HH)」単位グループ。"""

    date_str: str
    hour_str: str
    hour_dir: Path
    items: list[VideoTaskItem] = field(default_factory=list)

    @property
    def file_count(self) -> int:
        return len(self.items)


@dataclass(slots=True)
class AtomCamDateGroup:
    """ATOM Cam 形式フォルダ内の「日付 (YYYYMMDD)」単位グループ。"""

    date_str: str
    date_dir: Path
    hours: list[AtomCamHourGroup] = field(default_factory=list)

    @property
    def total_files(self) -> int:
        return sum(hour.file_count for hour in self.hours)


@dataclass(slots=True)
class ScanResult:
    """入力フォルダ／ファイルのスキャン結果。"""

    root_path: Path
    source_kind: SourceKind
    date_groups: list[AtomCamDateGroup] = field(default_factory=list)
    single_items: list[VideoTaskItem] = field(default_factory=list)

    @property
    def total_files(self) -> int:
        if self.source_kind == SourceKind.ATOMCAM:
            return sum(group.total_files for group in self.date_groups)
        return len(self.single_items)


@dataclass(slots=True)
class RunSummary:
    """一括検出処理の完了サマリー。"""

    total_files: int
    processed_files: int
    detected_count: int
    cancelled: bool
    elapsed_seconds: float
