"""用户偏好设置持久化。纯标准库实现，损坏或缺失时安全回退默认配置。"""

import json
import math
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

VALID_SPEEDS: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0)
VALID_OVERLAY_MODES: tuple[int, ...] = (0, 1, 2)
SETTINGS_FILENAME = "settings.json"


def userdata_folder() -> Path:
    """返回源码根目录或打包程序旁的用户数据目录。只计算路径，不创建目录。"""
    root = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1]
    )
    return root / "userdata"


def _normalize_volume(value: object, default: float = 0.8) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    val = float(value)
    if not math.isfinite(val):
        return default
    return max(0.0, min(1.0, val))


def _normalize_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _normalize_speed(value: object, default: float = 1.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    val = float(value)
    return val if val in VALID_SPEEDS else default


def _normalize_overlay_mode(value: object, default: int = 0) -> int:
    if type(value) is int and value in VALID_OVERLAY_MODES:
        return value
    return default


@dataclass
class UserSettings:
    """本地持久化的玩家音效、倍速、态势叠加与辅助显示偏好。"""

    volume: float = 0.8
    muted: bool = False
    default_speed: float = 1.0
    default_overlay_mode: int = 0
    show_damage_numbers: bool = True
    show_coords: bool = False
    high_contrast: bool = False
    tutorial_seen: bool = False

    def __post_init__(self) -> None:
        self.volume = _normalize_volume(self.volume, 0.8)
        self.muted = _normalize_bool(self.muted, False)
        self.default_speed = _normalize_speed(self.default_speed, 1.0)
        self.default_overlay_mode = _normalize_overlay_mode(self.default_overlay_mode, 0)
        self.show_damage_numbers = _normalize_bool(self.show_damage_numbers, True)
        self.show_coords = _normalize_bool(self.show_coords, False)
        self.high_contrast = _normalize_bool(self.high_contrast, False)
        self.tutorial_seen = _normalize_bool(self.tutorial_seen, False)

    def to_dict(self) -> dict[str, object]:
        """返回经范围与类型规范化后的可序列化字典。"""
        return {
            "volume": _normalize_volume(self.volume, 0.8),
            "muted": _normalize_bool(self.muted, False),
            "default_speed": _normalize_speed(self.default_speed, 1.0),
            "default_overlay_mode": _normalize_overlay_mode(self.default_overlay_mode, 0),
            "show_damage_numbers": _normalize_bool(self.show_damage_numbers, True),
            "show_coords": _normalize_bool(self.show_coords, False),
            "high_contrast": _normalize_bool(self.high_contrast, False),
            "tutorial_seen": _normalize_bool(self.tutorial_seen, False),
        }


def load_settings(folder: Path | None = None) -> UserSettings:
    """读取 settings.json；缺失、编码损坏、非法 JSON 或类型错误时安全回退默认值。"""
    target_dir = userdata_folder() if folder is None else Path(folder)
    path = target_dir / SETTINGS_FILENAME
    try:
        raw_text = path.read_text(encoding="utf8")
        raw = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return UserSettings()
    if not isinstance(raw, dict):
        return UserSettings()
    return UserSettings(
        volume=_normalize_volume(raw.get("volume"), 0.8),
        muted=_normalize_bool(raw.get("muted"), False),
        default_speed=_normalize_speed(raw.get("default_speed"), 1.0),
        default_overlay_mode=_normalize_overlay_mode(raw.get("default_overlay_mode"), 0),
        show_damage_numbers=_normalize_bool(raw.get("show_damage_numbers"), True),
        show_coords=_normalize_bool(raw.get("show_coords"), False),
        high_contrast=_normalize_bool(raw.get("high_contrast"), False),
        tutorial_seen=_normalize_bool(raw.get("tutorial_seen"), False),
    )


def save_settings(settings: UserSettings, folder: Path | None = None) -> Path:
    """将用户设置以 UTF-8 JSON 原子写入 settings.json 并返回目标路径。"""
    target_dir = userdata_folder() if folder is None else Path(folder)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / SETTINGS_FILENAME
    payload = json.dumps(settings.to_dict(), ensure_ascii=False, indent=2) + "\n"
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf8",
            dir=target_dir,
            prefix=".settings-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise
    return target
