"""锻造像素资产加载与缓存模块（读取 assets/forge/manifest.json，兼容 PyInstaller 与缺失回退）。"""

import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import pygame as pg

_CACHE_LIMIT = 512
_SURFACE_CACHE: dict[tuple[Any, ...], pg.Surface | None] = {}
_MANIFEST_CACHE: dict[str, Any] | None = None
_MANIFEST_LOADED = False


def assets_forge_dir() -> Path:
    """返回 assets/forge 目录路径，兼容源码运行与 PyInstaller _MEIPASS 打包目录。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "assets" / "forge"
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent.parent / "assets" / "forge"


def forge_available() -> bool:
    """检查 Forge 像素资产清单是否存在。"""
    return (assets_forge_dir() / "manifest.json").is_file()


def load_manifest() -> dict:
    """读取并缓存 assets/forge/manifest.json；缺失或损坏时返回空字典。"""
    global _MANIFEST_CACHE, _MANIFEST_LOADED
    if _MANIFEST_LOADED and _MANIFEST_CACHE is not None:
        return _MANIFEST_CACHE
    manifest_path = assets_forge_dir() / "manifest.json"
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        _MANIFEST_CACHE = raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        _MANIFEST_CACHE = {}
    _MANIFEST_LOADED = True
    return _MANIFEST_CACHE


def _put_cache(key: tuple[Any, ...], value: pg.Surface | None) -> pg.Surface | None:
    if len(_SURFACE_CACHE) >= _CACHE_LIMIT:
        # 简单淘汰早期缓存键，防止长时间运行窗口缩放或频繁查询导致内存增长。
        for old_key in list(_SURFACE_CACHE.keys())[: _CACHE_LIMIT // 4]:
            _SURFACE_CACHE.pop(old_key, None)
    _SURFACE_CACHE[key] = value
    return value


def _load_png(rel_path: str | None) -> pg.Surface | None:
    if not rel_path:
        return None
    full_path = assets_forge_dir() / rel_path
    display_ready = pg.display.get_surface() is not None
    key = ("raw", str(full_path), display_ready)
    if key in _SURFACE_CACHE:
        return _SURFACE_CACHE[key]
    if not full_path.is_file():
        return _put_cache(key, None)
    try:
        surf = pg.image.load(str(full_path))
        if display_ready:
            surf = surf.convert_alpha()
    except (OSError, pg.error):
        surf = None
    return _put_cache(key, surf)


def _clamp_tier(tier: int) -> int:
    try:
        t = int(tier)
    except (TypeError, ValueError):
        t = 1
    return max(1, min(3, t))


def _resolve_tile_rel(name: str) -> str | None:
    """支持直接文件名（如 pass_floor_0）、相对路径或 manifest 点号路径解析瓦片。"""
    if not name:
        return None
    if name.endswith(".png"):
        return name if name.startswith("tiles/") else f"tiles/{name}"
    direct = f"tiles/{name}.png"
    if (assets_forge_dir() / direct).is_file():
        return direct
    tiles_meta = load_manifest().get("tiles", {})
    if not isinstance(tiles_meta, dict):
        return None
    # 支持点号访问，例如 "pass.wall_top" / "citadel.altar" / "pass.battlements.h"
    if "." in name:
        node: Any = tiles_meta
        for part in name.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                node = None
                break
        if isinstance(node, str):
            return node
        if isinstance(node, list) and node and isinstance(node[0], str):
            return node[0]
    for biome in ("pass", "citadel"):
        sub = tiles_meta.get(biome, {})
        if isinstance(sub, dict) and name in sub:
            val = sub[name]
            if isinstance(val, str):
                return val
            if isinstance(val, list) and val and isinstance(val[0], str):
                return val[0]
        battlements = sub.get("battlements", {}) if isinstance(sub, dict) else {}
        if isinstance(battlements, dict) and name in battlements:
            return battlements[name]
    return None


def tile(name: str) -> pg.Surface | None:
    """读取并缓存指定瓦片贴图，不存在时返回 None。"""
    rel = _resolve_tile_rel(name)
    return _load_png(rel)


def _tower_entry(kind: int) -> dict[str, Any]:
    towers = load_manifest().get("towers", {})
    if not isinstance(towers, dict):
        return {}
    entry = towers.get(f"tower_{int(kind)}")
    return entry if isinstance(entry, dict) else {}


def tower_level_meta(kind: int, tier: int = 1) -> dict:
    """返回指定防御塔与等级（1..3）的 manifest 元数据副本。"""
    entry = _tower_entry(kind)
    if not entry:
        return {}
    levels = entry.get("levels")
    if isinstance(levels, dict):
        lvl_key = f"lvl{_clamp_tier(tier)}"
        lvl = levels.get(lvl_key) or levels.get("lvl1") or {}
        if isinstance(lvl, dict):
            merged = dict(lvl)
            merged.setdefault("base_angle_deg", entry.get("base_angle_deg", -90))
            merged.setdefault("label", entry.get("label", f"Tower {kind}"))
            return merged
    return dict(entry)


def tower_meta(kind: int) -> dict:
    """返回防御塔的挂点、基准角度、帧数与弹体路径等元数据。"""
    entry = _tower_entry(kind)
    if not entry:
        return {}
    out = dict(entry)
    lvl1 = tower_level_meta(kind, 1)
    for k in (
        "base_size",
        "base_mount",
        "anchor_foot",
        "weapon_frame_size",
        "weapon_frames",
        "weapon_pivot",
        "weapon_fps",
        "projectile",
        "base_angle_deg",
    ):
        if k in lvl1 and k not in out:
            out[k] = lvl1[k]
    return out


def tower_base(kind: int, tier: int = 1) -> pg.Surface | None:
    """读取并缓存防御塔底座贴图，等级钳制在 1..3。"""
    entry = _tower_entry(kind)
    if not entry:
        return None
    if "path" in entry and "levels" not in entry:
        return _load_png(entry.get("path"))
    lvl = tower_level_meta(kind, tier)
    return _load_png(lvl.get("base"))


def _slice_horizontal_strip(
    rel_path: str, frame_w: int, frame_h: int, frame_count: int
) -> list[pg.Surface]:
    sheet = _load_png(rel_path)
    if sheet is None:
        return []
    key = ("strip", rel_path, frame_w, frame_h, frame_count, pg.display.get_surface() is not None)
    cached = _SURFACE_CACHE.get(key)  # type: ignore[assignment]
    if isinstance(cached, list):
        return cached
    sw, sh = sheet.get_size()
    if frame_w <= 0 or frame_h <= 0:
        return []
    total = max(1, min(frame_count, sw // frame_w)) if sw >= frame_w else 1
    frames: list[pg.Surface] = []
    for idx in range(total):
        rect = pg.Rect(idx * frame_w, 0, min(frame_w, sw - idx * frame_w), min(frame_h, sh))
        if rect.width <= 0 or rect.height <= 0:
            break
        sub = pg.Surface((rect.width, rect.height), pg.SRCALPHA)
        sub.blit(sheet, (0, 0), rect)
        if pg.display.get_surface() is not None:
            sub = sub.convert_alpha()
        frames.append(sub)
    if len(_SURFACE_CACHE) >= _CACHE_LIMIT:
        for old_key in list(_SURFACE_CACHE.keys())[: _CACHE_LIMIT // 4]:
            _SURFACE_CACHE.pop(old_key, None)
    _SURFACE_CACHE[key] = frames  # type: ignore[assignment]
    return frames


def tower_weapon(
    kind: int, tier: int = 1, frame: int = 0, angle_deg: float = 0.0
) -> pg.Surface | None:
    """按 5° 角度桶缓存旋转后的炮塔武器帧，围绕 manifest 枢轴居中对齐。"""
    t = _clamp_tier(tier)
    lvl = tower_level_meta(kind, t)
    rel = lvl.get("weapon")
    if not rel:
        return None
    fsize = lvl.get("weapon_frame_size") or [32, 32]
    fw, fh = int(fsize[0]), int(fsize[1])
    n_frames = max(1, int(lvl.get("weapon_frames", 1)))
    frames = _slice_horizontal_strip(rel, fw, fh, n_frames)
    if not frames:
        return None
    fidx = int(frame) % len(frames)
    base_angle = float(lvl.get("base_angle_deg", -90.0))
    # 5° 桶量化缓存，兼顾流畅瞄准与极小表面缓存开销。
    q_angle = (int(round(float(angle_deg) / 5.0)) * 5) % 360
    ccw_deg = (base_angle - q_angle) % 360

    pivot = lvl.get("weapon_pivot") or [fw / 2.0, fh / 2.0]
    px, py = float(pivot[0]), float(pivot[1])
    key = ("tweapon", int(kind), t, fidx, q_angle, pg.display.get_surface() is not None)
    if key in _SURFACE_CACHE:
        return _SURFACE_CACHE[key]

    src = frames[fidx]
    # 若枢轴偏离帧中心，先在对称透明画布中把枢轴置中，再旋转确保中心对齐 mount。
    if abs(px - fw * 0.5) > 0.5 or abs(py - fh * 0.5) > 0.5:
        half_w = int(math_ceil_half(max(px, fw - px)))
        half_h = int(math_ceil_half(max(py, fh - py)))
        padded = pg.Surface((half_w * 2, half_h * 2), pg.SRCALPHA)
        padded.blit(src, (round(half_w - px), round(half_h - py)))
        src = padded

    if ccw_deg == 0:
        out = src
    else:
        out = pg.transform.rotate(src, ccw_deg)
    if pg.display.get_surface() is not None:
        out = out.convert_alpha()
    return _put_cache(key, out)


def math_ceil_half(value: float) -> int:
    """向上取整到正整数半径像素。"""
    iv = int(value)
    return iv if value <= iv else iv + 1


def _normalize_enemy_key(kind: int | str) -> str:
    if isinstance(kind, str):
        low = kind.strip().lower()
        if low in ("boss", "enemy_boss", "demon"):
            return "enemy_boss"
        if low.startswith("enemy_"):
            return low
        return f"enemy_{low}"
    return f"enemy_{int(kind)}"


def enemy_meta(kind: int | str) -> dict:
    """返回指定敌军（0/1/2/'boss'）的 manifest 元数据副本。"""
    enemies = load_manifest().get("enemies", {})
    if not isinstance(enemies, dict):
        return {}
    entry = enemies.get(_normalize_enemy_key(kind))
    return dict(entry) if isinstance(entry, dict) else {}


def _silhouette_flash(surf: pg.Surface, color: tuple[int, int, int, int]) -> pg.Surface:
    mask = pg.mask.from_surface(surf)
    return mask.to_surface(setcolor=color, unsetcolor=(0, 0, 0, 0))


def enemy_frame(
    kind: int | str,
    state: str = "idle",
    frame: int = 0,
    flip_x: bool = False,
    flash: bool = False,
) -> pg.Surface | None:
    """读取敌军动画帧，支持水平翻转、缺失状态回退与精确剪影受击闪白（已缓存）。"""
    ekey = _normalize_enemy_key(kind)
    entry = enemy_meta(ekey)
    if not entry:
        return None
    fallback_order = (state, "idle", "run", "hit")
    rel: str | None = None
    for st in fallback_order:
        val = entry.get(st)
        if isinstance(val, list) and val:
            rel = str(val[int(frame) % len(val)])
            break
        if isinstance(val, str) and val:
            rel = val
            break
    if not rel:
        return None

    display_ready = pg.display.get_surface() is not None
    key = ("eframe", ekey, rel, bool(flip_x), bool(flash), display_ready)
    if key in _SURFACE_CACHE:
        return _SURFACE_CACHE[key]

    base = _load_png(rel)
    if base is None:
        return _put_cache(key, None)

    out = pg.transform.flip(base, True, False) if flip_x else base
    if flash:
        tint = (248, 232, 255, 255) if ekey == "enemy_2" else (255, 246, 224, 255)
        out = _silhouette_flash(out, tint)
        if display_ready:
            out = out.convert_alpha()
    return _put_cache(key, out)


def landmark_meta(name: str) -> dict:
    """返回地标资源（core_keep/gate_tower/title_bastion_*/core_flame）的元数据。"""
    landmarks = load_manifest().get("landmarks", {})
    if not isinstance(landmarks, dict):
        return {}
    entry = landmarks.get(name)
    return dict(entry) if isinstance(entry, dict) else {}


def landmark_frames(name: str) -> list[pg.Surface]:
    """返回多帧地标动画序列（如 core_flame）；静态地标返回单元素列表。"""
    entry = landmark_meta(name)
    if not entry:
        return []
    frames_meta = entry.get("frames")
    if isinstance(frames_meta, list):
        out: list[pg.Surface] = []
        for rel in frames_meta:
            surf = _load_png(str(rel))
            if surf is not None:
                out.append(surf)
        return out
    single = _load_png(entry.get("path"))
    return [single] if single is not None else []


def landmark(name: str) -> pg.Surface | None:
    """读取并缓存地标贴图；对于 core_flame 等多帧项返回第 0 帧。"""
    entry = landmark_meta(name)
    if entry:
        if "path" in entry:
            return _load_png(entry.get("path"))
        frames_meta = entry.get("frames")
        if isinstance(frames_meta, list) and frames_meta:
            return _load_png(str(frames_meta[0]))
    if name.endswith(".png"):
        return _load_png(name if name.startswith("landmarks/") else f"landmarks/{name}")
    return _load_png(f"landmarks/{name}.png")


def vfx_frames(name: str) -> tuple[list[pg.Surface], dict]:
    """返回 (帧列表, manifest 元数据) 元组，支持 explosion/hit_spark/portal_*/lightning_arc/demon_burst/smoke_puff。"""
    vfx_map = load_manifest().get("vfx", {})
    if not isinstance(vfx_map, dict):
        return [], {}
    meta = vfx_map.get(name)
    if not isinstance(meta, dict):
        return [], {}
    rel = meta.get("path")
    fsize = meta.get("frame_size") or [0, 0]
    n_frames = int(meta.get("frames", 0))
    if not rel or len(fsize) != 2 or n_frames <= 0:
        return [], dict(meta)
    frames = _slice_horizontal_strip(rel, int(fsize[0]), int(fsize[1]), n_frames)
    return list(frames), dict(meta)


def ui_border(name: str) -> pg.Surface | None:
    """读取并缓存 9-slice 边框贴图或分隔线贴图。"""
    ui_meta = load_manifest().get("ui", {})
    if not isinstance(ui_meta, dict):
        return None
    slices = ui_meta.get("slices", {})
    if isinstance(slices, dict) and name in slices:
        entry = slices[name]
        if isinstance(entry, dict):
            return _load_png(entry.get("path"))
    dividers = ui_meta.get("dividers", {})
    if isinstance(dividers, dict):
        if name in dividers:
            return _load_png(dividers[name])
        short = name.removeprefix("divider_")
        if short in dividers:
            return _load_png(dividers[short])
    return _load_png(f"ui/{name}.png")


def ui_border_inset(name: str) -> int:
    """返回指定 9-slice 边框的 border_inset 像素宽度（默认 12）。"""
    slices = load_manifest().get("ui", {}).get("slices", {})
    if isinstance(slices, dict):
        entry = slices.get(name)
        if isinstance(entry, dict) and "border_inset" in entry:
            return int(entry["border_inset"])
    return 12


def pixel_icon(
    name: str, color: pg.Color | tuple[int, ...] | str | None = None, size: int = 24
) -> pg.Surface | None:
    """读取 crisp 24×24 pixelarticons 图标，支持染色与整数/邻近缩放。"""
    icons = load_manifest().get("ui", {}).get("icons", {})
    rel = icons.get(name) if isinstance(icons, dict) else None
    if not rel:
        rel = f"ui/icons/{name}.png"
    target_size = max(1, int(size))
    rgba: tuple[int, int, int, int] | None = None
    if color is not None:
        c = pg.Color(color)
        rgba = (c.r, c.g, c.b, c.a)
    display_ready = pg.display.get_surface() is not None
    key = ("picon", rel, rgba, target_size, display_ready)
    if key in _SURFACE_CACHE:
        return _SURFACE_CACHE[key]
    base = _load_png(rel)
    if base is None:
        return _put_cache(key, None)
    work = base.copy()
    if rgba is not None:
        work.fill(rgba, special_flags=pg.BLEND_RGBA_MULT)
    if work.get_size() != (target_size, target_size):
        work = pg.transform.scale(work, (target_size, target_size))
    if display_ready:
        work = work.convert_alpha()
    return _put_cache(key, work)


@lru_cache(256)
def _ground_shadow_cached(sw: int, sh: int, q_alpha: int) -> pg.Surface:
    surf = pg.Surface((sw + 2, sh + 2), pg.SRCALPHA)
    if q_alpha > 0:
        pg.draw.ellipse(surf, (8, 10, 16, q_alpha), (1, 1, sw, sh))
    return surf


def ground_shadow(w: int, h: int, alpha: int = 95) -> pg.Surface:
    """生成并缓存接地椭圆阴影贴图，避免每帧分配 SRCALPHA Surface。"""
    sw = max(2, int(w))
    sh = max(2, int(h))
    # 将 alpha 量化为 4 的倍数再查表，确保相近透明度直接复用同一缓存表面。
    q_alpha = max(0, min(255, int(round(alpha / 4.0) * 4)))
    return _ground_shadow_cached(sw, sh, q_alpha)


def clear_cache() -> None:
    """清空所有纹理表面与 manifest 缓存。"""
    global _MANIFEST_CACHE, _MANIFEST_LOADED
    _SURFACE_CACHE.clear()
    _MANIFEST_CACHE = None
    _MANIFEST_LOADED = False
    _ground_shadow_cached.cache_clear()
