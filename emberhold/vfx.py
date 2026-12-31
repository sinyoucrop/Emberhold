"""战场视觉冲击特效与智能体战术可视化引擎（Bundle C palette-locked spritefx + 战痕 + 氛围）。

完全独立于 simulation.py，仅依据回放 Frame、公开编队与渲染帧间隔 dt 驱动瞬态特效；
不修改任何战斗数值、规则或模拟结果，在 SDL_VIDEODRIVER=dummy 无头环境下安全运行。
"""

from __future__ import annotations

import json
import math
import random
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import pygame as pg

from .art import CYAN, ENEMY, GOLD, ORANGE, RED, TEAL, VIOLET, H, W, center
from .config import MORTAR_SPLASH_RADIUS, normalize_order
from .layout import MAP_PANEL, MAP_SLOT_Y
from .ui_skin import clamp01, ease_out_cubic

if TYPE_CHECKING:
    from .art import GridMetrics
    from .config import Board, Cell, Team
    from .modifiers import WaveModifier
    from .simulation import Field, Frame
    from .terrain import MapLayout

MAX_SPARKS = 360
MAX_BEAMS = 64
MAX_RINGS = 48
MAX_SHELLS = 16
MAX_SCORCHES = 20
MAX_POPUPS = 18
MAX_SPRITE_BURSTS = 80
MAX_SHIELD_ARCS = 20
MAX_AFTERIMAGES = 36
MAX_EMOTES = 32
MAX_RALLY_LINKS = 22
MAX_CASINGS = 64
MAX_DUST = 80
MAX_TACTICAL_FEED = 6

# Bundle C 昼灰余烬 × 熔金炉火 调色常量（与 assets/forge/manifest.json 对齐）
OUTLINE_DARK = "#15121d"
BONE_WHITE = "#f2ede4"
FORGE_GOLD = "#ffb347"
FORGE_AMBER = "#ff923c"
FORGE_EMBER = "#ff6b4a"
ELECTRIC_BLUE = "#6ed6ff"
ARCANE_VIOLET = "#b49bff"
IRON_CRIMSON = "#e8545f"
SLATE_DARK = "#1c202a"
SLATE_MID = "#2b3140"
SLATE_EDGE = "#464f62"
BRASS_EDGE = "#8c724b"
ASH_LIGHT = "#c6bba8"
ASH_MID = "#8e96a6"
ASH_DARK = "#576178"

_OUTLINE_RGB = (21, 18, 29)
_SLATE_DARK_RGB = (28, 32, 42)
_SLATE_EDGE_RGB = (70, 79, 98)
_BRASS_RGB = (140, 114, 75)


def tactical_tier(difficulty: str = "standard", ai_mode: str = "tactical") -> int:
    """返回供 HUD 参考的难度/策略展示档位（0..3）；不用于削弱或屏蔽任何战场特效。"""
    base = {"novice": 0, "standard": 1, "hard": 2, "extreme": 3}.get(difficulty, 1)
    if ai_mode == "tactical" and base == 0:
        return 1
    return base


def _rgb(color: str | tuple[int, int, int]) -> tuple[int, int, int]:
    if isinstance(color, tuple):
        return (int(color[0]), int(color[1]), int(color[2]))
    c = pg.Color(color)
    return (c.r, c.g, c.b)


def _hex(color: str | tuple[int, int, int]) -> str:
    if isinstance(color, str):
        return color.lower()
    r, g, b = _rgb(color)
    return f"#{r:02x}{g:02x}{b:02x}"


def _lerp_rgb(
    c0: tuple[int, int, int],
    c1: tuple[int, int, int],
    t: float,
) -> tuple[int, int, int]:
    k = clamp01(t)
    return (
        int(c0[0] + (c1[0] - c0[0]) * k),
        int(c0[1] + (c1[1] - c0[1]) * k),
        int(c0[2] + (c1[2] - c0[2]) * k),
    )


def _convert_alpha(surf: pg.Surface) -> pg.Surface:
    if pg.display.get_surface() is not None:
        try:
            return surf.convert_alpha()
        except pg.error:
            return surf
    return surf


def _vfx_asset_root() -> Path:
    """定位 CC0 UI/VFX 素材根目录，兼容源代码运行与 PyInstaller 单文件打包。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "assets" / "ui"
    return Path(__file__).resolve().parent.parent / "assets" / "ui"


def _forge_asset_root() -> Path:
    """定位 Bundle C 锻炉像素素材根目录（自包含，无 sprites.py 导入依赖）。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "assets" / "forge"
    return Path(__file__).resolve().parent.parent / "assets" / "forge"


@lru_cache(maxsize=64)
def _load_raw_sprite(subdir: str, filename: str) -> pg.Surface | None:
    """按子目录与文件名加载并缓存原始 RGBA 精灵；缺失或失败时返回 None。"""
    path = _vfx_asset_root() / subdir / filename
    if not path.is_file():
        return None
    try:
        surf = pg.image.load(str(path))
        return _convert_alpha(surf)
    except (pg.error, OSError):
        return None


@lru_cache(maxsize=256)
def _tinted_sprite(
    subdir: str,
    filename: str,
    size: int,
    color_hex: str | None = None,
) -> pg.Surface | None:
    """缩放并按需染色精灵（保留原 alpha），结果缓存以保持 60 FPS 零抖动。"""
    raw = _load_raw_sprite(subdir, filename)
    if raw is None:
        return None
    w, h = raw.get_size()
    if w <= 0 or h <= 0:
        return None
    target_w = max(4, round(size))
    target_h = max(4, round(size * (h / w))) if subdir == "emotes" else target_w
    if w == target_w and h == target_h:
        scaled = raw
    elif subdir == "emotes" or filename == "crosshair_lock.png":
        scaled = pg.transform.scale(raw, (target_w, target_h))
    else:
        scaled = pg.transform.smoothscale(raw, (target_w, target_h))
    if not color_hex:
        return scaled
    tinted = scaled.copy()
    tinted.fill((*_rgb(color_hex), 255), special_flags=pg.BLEND_RGBA_MULT)
    return tinted


@lru_cache(maxsize=1)
def _load_forge_manifest() -> dict:
    """读取 assets/forge/manifest.json；缺失或解析失败时返回空字典。"""
    path = _forge_asset_root() / "manifest.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=16)
def forge_vfx_frames(name: str) -> tuple[tuple[pg.Surface, ...], dict]:
    """加载并切分 assets/forge/vfx/ 横向像素序列帧；缺失时返回 ((), {})。"""
    meta = _load_forge_manifest().get("vfx", {}).get(name)
    if not isinstance(meta, dict):
        return ((), {})
    rel_path = meta.get("path")
    frame_size = meta.get("frame_size")
    frame_count = meta.get("frames", 0)
    if not rel_path or not isinstance(frame_size, list) or len(frame_size) != 2:
        return ((), {})
    fw, fh = int(frame_size[0]), int(frame_size[1])
    if fw <= 0 or fh <= 0 or int(frame_count) <= 0:
        return ((), {})
    sheet_path = _forge_asset_root() / str(rel_path)
    if not sheet_path.is_file():
        return ((), {})
    try:
        sheet = _convert_alpha(pg.image.load(str(sheet_path)))
    except (pg.error, OSError):
        return ((), {})
    sw, sh = sheet.get_size()
    frames: list[pg.Surface] = []
    for idx in range(int(frame_count)):
        rx = idx * fw
        if rx + fw > sw or fh > sh:
            break
        tile = pg.Surface((fw, fh), pg.SRCALPHA)
        tile.blit(sheet, (0, 0), (rx, 0, fw, fh))
        frames.append(_convert_alpha(tile))
    return (tuple(frames), dict(meta))


@lru_cache(maxsize=512)
def _scaled_forge_frame(
    name: str,
    frame_idx: int,
    size_bucket: int,
    color_hex: str | None = None,
    flip_x: bool = False,
) -> pg.Surface | None:
    """严格最近邻缩放（NEAREST）并按需染色的 spritefx 帧缓存。"""
    frames, _ = forge_vfx_frames(name)
    if not frames:
        return None
    raw = frames[max(0, min(len(frames) - 1, frame_idx))]
    fw, fh = raw.get_size()
    if fw <= 0 or fh <= 0:
        return None
    max_dim = max(fw, fh)
    scale = max(8, size_bucket) / max_dim
    tw = max(4, round(fw * scale))
    th = max(4, round(fh * scale))
    surf = raw if (tw == fw and th == fh) else pg.transform.scale(raw, (tw, th))
    if flip_x:
        surf = pg.transform.flip(surf, True, False)
    if color_hex:
        tinted = surf.copy()
        tinted.fill((*_rgb(color_hex), 255), special_flags=pg.BLEND_RGBA_MULT)
        surf = tinted
    return _convert_alpha(surf)


@lru_cache(maxsize=1024)
def _modulated_forge_frame(
    name: str,
    frame_idx: int,
    size_bucket: int,
    color_hex: str | None,
    alpha_bucket: int,
    additive: bool,
    rotate_bucket: int,
    flip_x: bool = False,
) -> pg.Surface | None:
    """预烘焙量化透明度/旋转/加色混合的 spritefx 帧，杜绝热路径每帧 copy()。"""
    base = _scaled_forge_frame(name, frame_idx, size_bucket, color_hex, flip_x)
    if base is None:
        return None
    surf = base
    if abs(rotate_bucket) >= 10:
        surf = pg.transform.rotate(surf, float(rotate_bucket))
    alpha = max(0, min(255, alpha_bucket))
    if additive:
        out = surf.copy()
        out.fill((alpha, alpha, alpha, 255), special_flags=pg.BLEND_RGBA_MULT)
        return _convert_alpha(out)
    if alpha < 250 or surf is base:
        out = surf.copy()
        out.set_alpha(alpha)
        return _convert_alpha(out)
    return _convert_alpha(surf)


@lru_cache(maxsize=256)
def _pixel_legacy_frame(
    filename: str,
    size_bucket: int,
    color_hex: str | None,
    alpha_bucket: int,
    additive: bool,
    rotate_bucket: int,
) -> pg.Surface | None:
    """缓存旧版辅助贴图（如 crosshair_lock.png），避免每帧 copy/rotate。"""
    base = _tinted_sprite("vfx", filename, size_bucket, color_hex)
    if base is None:
        return None
    surf = base
    if abs(rotate_bucket) >= 10:
        surf = pg.transform.rotate(surf, float(rotate_bucket))
    alpha = max(0, min(255, alpha_bucket))
    out = surf.copy()
    if additive:
        out.fill((alpha, alpha, alpha, 255), special_flags=pg.BLEND_RGBA_MULT)
    else:
        out.set_alpha(alpha)
    return _convert_alpha(out)


@lru_cache(maxsize=256)
def _pixel_smoke_frame(
    size_bucket: int,
    color_hex: str,
    alpha_bucket: int,
    frame_idx: int,
) -> pg.Surface:
    """缓存像素烟尘帧：优先使用 Nearest spritefx smoke_puff，缺失时回退像素方块簇。"""
    alpha = max(0, min(255, alpha_bucket))
    base = _scaled_forge_frame("smoke_puff", frame_idx, max(8, size_bucket), color_hex)
    if base is not None:
        out = base.copy()
        out.set_alpha(alpha)
        return _convert_alpha(out)
    sz = max(6, size_bucket)
    surf = pg.Surface((sz, sz), pg.SRCALPHA)
    rgb = _rgb(color_hex)
    unit = max(2, sz // 4)
    surf.fill((*rgb, alpha), (unit, unit, unit * 2, unit * 2))
    surf.fill((*rgb, max(12, alpha * 2 // 3)), (0, unit * 2, unit * 2, unit))
    surf.fill((*rgb, max(12, alpha * 2 // 3)), (unit * 2, max(0, unit // 2), unit * 2, unit * 2))
    return _convert_alpha(surf)


@lru_cache(maxsize=128)
def _pixel_scorch_surface(
    radius_bucket: int,
    glow_stage: int,
    alpha_bucket: int,
) -> pg.Surface:
    """缓存低对比像素焦痕与余烬微光贴图（零每帧分配）。"""
    rad = max(8, radius_bucket)
    dim = rad * 2 + 4
    c = dim // 2
    surf = pg.Surface((dim, dim), pg.SRCALPHA)
    pix = 2 if rad < 20 else 3
    crater_a = min(145, int(alpha_bucket * 0.78))
    ash_a = min(120, int(alpha_bucket * 0.52))
    for gy in range(-rad, rad + 1, pix):
        for gx in range(-rad, rad + 1, pix):
            d2 = gx * gx + gy * gy
            # 确定性像素哈希，生成参差焦坑边缘
            hsh = ((gx * 73856093) ^ (gy * 19349663)) & 0xFF
            edge_mod = 0.72 + (hsh / 255.0) * 0.36
            if d2 <= (rad * 0.58 * edge_mod) ** 2:
                surf.fill((21, 18, 29, crater_a), (c + gx, c + gy, pix, pix))
            elif d2 <= (rad * edge_mod) ** 2 and hsh > 85:
                surf.fill((59, 52, 47, ash_a), (c + gx, c + gy, pix, pix))
    if glow_stage > 0:
        g_factor = glow_stage / 4.0
        g_rad = max(3, round(rad * 0.48))
        for gy in range(-g_rad, g_rad + 1, 2):
            for gx in range(-g_rad, g_rad + 1, 2):
                d = math.hypot(gx, gy)
                if d <= g_rad * 0.52:
                    surf.fill(
                        (255, 179, 71, int(115 * g_factor)),
                        (c + gx, c + gy, 2, 2),
                    )
                elif d <= g_rad:
                    hsh = ((gx * 83492791) ^ (gy * 2971215073)) & 0xFF
                    if hsh > 110:
                        surf.fill(
                            (255, 146, 60, int(85 * g_factor)),
                            (c + gx, c + gy, 2, 2),
                        )
    return _convert_alpha(surf)


@lru_cache(maxsize=256)
def _pixel_ring_surface(
    radius_bucket: int,
    color_hex: str,
    width: int,
    ring_alpha_bucket: int,
    fill_alpha_bucket: int,
) -> pg.Surface:
    """缓存量化尺寸的冲击波环表面。"""
    rad = max(4, radius_bucket)
    w = max(1, width)
    pad = w + 3
    dim = (rad + pad) * 2
    c = dim // 2
    surf = pg.Surface((dim, dim), pg.SRCALPHA)
    rgb = _rgb(color_hex)
    if fill_alpha_bucket > 3:
        pg.draw.circle(surf, (*rgb, fill_alpha_bucket), (c, c), rad)
    pg.draw.circle(surf, (*rgb, ring_alpha_bucket), (c, c), rad, w)
    return _convert_alpha(surf)


@lru_cache(maxsize=128)
def _pixel_shield_arc_surface(
    radius_bucket: int,
    angle_bucket_deg: int,
    color_hex: str,
    alpha_bucket: int,
) -> pg.Surface:
    """缓存重甲能量护盾弧光表面。"""
    rad = max(10, radius_bucket)
    pad = 5
    dim = (rad + pad) * 2
    c = dim // 2
    surf = pg.Surface((dim, dim), pg.SRCALPHA)
    rect = pg.Rect(c - rad, c - rad, rad * 2, rad * 2)
    center_math = -math.radians(angle_bucket_deg)
    span = 1.65
    rgb = _rgb(color_hex)
    pg.draw.arc(
        surf,
        (*rgb, alpha_bucket),
        rect,
        center_math - span * 0.5,
        center_math + span * 0.5,
        3,
    )
    pg.draw.arc(
        surf,
        (242, 237, 228, min(255, alpha_bucket)),
        rect.inflate(-3, -3),
        center_math - span * 0.38,
        center_math + span * 0.38,
        2,
    )
    return _convert_alpha(surf)


@lru_cache(maxsize=128)
def _pixel_afterimage_surface(
    radius_bucket: int,
    color_hex: str,
    alpha_bucket: int,
) -> pg.Surface:
    """缓存幽影相位菱形像素残影。"""
    rad = max(6, radius_bucket)
    dim = rad * 2 + 6
    c = dim // 2
    surf = pg.Surface((dim, dim), pg.SRCALPHA)
    rgb = _rgb(color_hex)
    pts = [(c, c - rad), (c + rad, c), (c, c + rad), (c - rad, c)]
    pg.draw.polygon(surf, (*rgb, alpha_bucket // 2), pts)
    pg.draw.polygon(surf, (*rgb, alpha_bucket), pts, 2)
    surf.fill((242, 237, 228, min(255, alpha_bucket)), (c - 1, c - 2, 2, 2))
    return _convert_alpha(surf)


@lru_cache(maxsize=96)
def _emote_plaque_surface(size_bucket: int, accent_hex: str) -> pg.Surface:
    """缓存锻铁黄铜边框战术气泡底牌（取代明亮光滑白底气泡）。"""
    inner = max(18, size_bucket)
    pw = inner + 8
    ph = inner + 6
    tail_h = 4
    surf = pg.Surface((pw, ph + tail_h), pg.SRCALPHA)
    accent = _rgb(accent_hex)
    # 1px 外部深紫黑描边 + 切角锻铁牌体 + 内圈暗铁/黄铜倒角
    surf.fill((*_OUTLINE_RGB, 240), (1, 0, pw - 2, ph))
    surf.fill((*_OUTLINE_RGB, 240), (0, 1, pw, ph - 2))
    surf.fill((*_SLATE_DARK_RGB, 236), (1, 1, pw - 2, ph - 2))
    # 顶部冷铁高光 + 底边暗槽
    surf.fill((70, 79, 98, 225), (2, 1, pw - 4, 1))
    surf.fill((16, 14, 24, 220), (2, ph - 2, pw - 4, 1))
    # 四角铆钉黄铜点
    for rx, ry in ((2, 2), (pw - 4, 2), (2, ph - 4), (pw - 4, ph - 4)):
        surf.fill((*accent, 230), (rx, ry, 2, 2))
    # 底部小尖角指针
    cx = pw // 2
    surf.fill((*_OUTLINE_RGB, 240), (cx - 3, ph - 1, 6, 2))
    surf.fill((*_OUTLINE_RGB, 240), (cx - 2, ph + 1, 4, 2))
    surf.fill((*_OUTLINE_RGB, 240), (cx - 1, ph + 3, 2, 1))
    surf.fill((*_SLATE_DARK_RGB, 236), (cx - 2, ph - 1, 4, 2))
    surf.fill((*accent, 215), (cx - 1, ph + 1, 2, 2))
    return _convert_alpha(surf)


@lru_cache(maxsize=128)
def _bark_plaque_surface(w: int, h: int, accent_hex: str, alpha_bucket: int) -> pg.Surface:
    """缓存锻铁切角战术微喊话铭牌底板（无 SaaS 大圆角胶囊）。"""
    surf = pg.Surface((w, h), pg.SRCALPHA)
    a_fill = min(230, int(alpha_bucket * 0.90))
    a_edge = min(235, alpha_bucket)
    accent = _rgb(accent_hex)
    surf.fill((*_OUTLINE_RGB, a_fill), (1, 0, w - 2, h))
    surf.fill((*_OUTLINE_RGB, a_fill), (0, 1, w, h - 2))
    surf.fill((*_SLATE_DARK_RGB, a_fill), (1, 1, w - 2, h - 2))
    # 语义色细边 + 顶边微光
    surf.fill((*accent, a_edge), (2, 1, w - 4, 1))
    surf.fill((*accent, int(a_edge * 0.72)), (2, h - 2, w - 4, 1))
    surf.fill((*accent, int(a_edge * 0.72)), (1, 2, 1, h - 4))
    surf.fill((*accent, int(a_edge * 0.72)), (w - 2, 2, 1, h - 4))
    # 左右黄铜角钉
    surf.fill((*_BRASS_RGB, a_edge), (2, 2, 1, 1))
    surf.fill((*_BRASS_RGB, a_edge), (w - 3, 2, 1, 1))
    return _convert_alpha(surf)


@lru_cache(maxsize=256)
def _outlined_label(text: str, size: int, color_hex: str) -> pg.Surface:
    """渲染带 1px #15121d 四向描边的高对比投影仪浮字并缓存。"""
    from .art import label

    fg = label(text, size, color_hex, True)
    bg = label(text, size, OUTLINE_DARK, True)
    w, h = fg.get_width() + 2, fg.get_height() + 2
    surf = pg.Surface((w, h), pg.SRCALPHA)
    for ox, oy in ((0, 1), (2, 1), (1, 0), (1, 2), (2, 2)):
        surf.blit(bg, (ox, oy))
    surf.blit(fg, (1, 1))
    return _convert_alpha(surf)


@lru_cache(maxsize=16)
def _vignette_surface(w: int, h: int, color_hex: str) -> pg.Surface:
    """按 1/4 分辨率预烘焙柔和四周暗角遮罩并缓存（零厚重矩形框线）。"""
    sw = max(32, w // 4)
    sh = max(24, h // 4)
    tiny = pg.Surface((sw, sh), pg.SRCALPHA)
    rgb = _rgb(color_hex)
    for y in range(sh):
        ny = (y + 0.5) / sh * 2.0 - 1.0
        for x in range(sw):
            nx = (x + 0.5) / sw * 2.0 - 1.0
            edge_d = max(abs(nx), abs(ny))
            radial = math.hypot(nx * 0.88, ny * 0.88)
            val = max(edge_d - 0.54, radial - 0.72)
            if val <= 0.0:
                continue
            k = clamp01(val / 0.56)
            alpha = int(235 * (k * k * (0.65 + 0.35 * k)))
            if alpha > 0:
                tiny.set_at((x, y), (*rgb, alpha))
    return _convert_alpha(pg.transform.smoothscale(tiny, (w, h)))


@lru_cache(maxsize=32)
def _wave_tint_surface(w: int, h: int, color_hex: str, max_alpha: int) -> pg.Surface:
    """预烘焙波次色温微染叠加层（严格 <= 10% alpha，中心更清透）。"""
    sw = max(16, w // 8)
    sh = max(16, h // 8)
    tiny = pg.Surface((sw, sh), pg.SRCALPHA)
    rgb = _rgb(color_hex)
    cap = min(25, max(0, max_alpha))  # <= 9.8% alpha 铁律
    for y in range(sh):
        vy = y / max(1, sh - 1)
        # 顶/底边稍浓，战斗正中央减半
        band = 0.55 + 0.45 * abs(vy * 2.0 - 1.0)
        a = int(cap * band)
        if a > 0:
            tiny.fill((*rgb, a), (0, y, sw, 1))
    return _convert_alpha(pg.transform.smoothscale(tiny, (w, h)))


@lru_cache(maxsize=32)
def _modifier_edge_surface(w: int, h: int, mod_key: str) -> pg.Surface | None:
    """预烘焙词条边缘氛围贴图（仅贴边/四角，中央战斗格 100% 清晰无遮挡）。"""
    sw = max(24, w // 4)
    sh = max(24, h // 4)
    tiny = pg.Surface((sw, sh), pg.SRCALPHA)
    if mod_key == "fog":
        rgb = (158, 176, 196)
        for y in range(sh):
            ny = abs((y + 0.5) / sh * 2.0 - 1.0)
            if ny < 0.70:
                continue
            k = clamp01((ny - 0.70) / 0.30)
            for x in range(sw):
                wave = 0.72 + 0.28 * math.sin(x * 0.42 + y * 0.15)
                a = int(42 * k * k * wave)
                if a > 0:
                    tiny.set_at((x, y), (*rgb, a))
        return _convert_alpha(pg.transform.smoothscale(tiny, (w, h)))
    if mod_key == "surge":
        rgb = (255, 133, 92)
        for y in range(sh):
            ny = abs((y + 0.5) / sh * 2.0 - 1.0)
            for x in range(sw):
                nx = abs((x + 0.5) / sw * 2.0 - 1.0)
                edge = max(nx, ny)
                if edge < 0.76:
                    continue
                k = clamp01((edge - 0.76) / 0.24)
                a = int(42 * (k * k))
                if a > 0:
                    tiny.set_at((x, y), (*rgb, a))
        return _convert_alpha(pg.transform.smoothscale(tiny, (w, h)))
    if mod_key == "shadow_raid":
        rgb = (124, 82, 217)
        for y in range(sh):
            ny = abs((y + 0.5) / sh * 2.0 - 1.0)
            for x in range(sw):
                nx = abs((x + 0.5) / sw * 2.0 - 1.0)
                corner = math.hypot(max(0.0, nx - 0.46), max(0.0, ny - 0.46))
                if corner <= 0.0:
                    continue
                k = clamp01(corner / 0.62)
                a = int(54 * (k * k))
                if a > 0:
                    tiny.set_at((x, y), (*rgb, a))
        return _convert_alpha(pg.transform.smoothscale(tiny, (w, h)))
    if mod_key == "emp":
        rgb = (110, 214, 255)
        for y in range(sh):
            ny = abs((y + 0.5) / sh * 2.0 - 1.0)
            for x in range(sw):
                nx = abs((x + 0.5) / sw * 2.0 - 1.0)
                corner = math.hypot(max(0.0, nx - 0.58), max(0.0, ny - 0.58))
                if corner <= 0.0:
                    continue
                k = clamp01(corner / 0.48)
                a = int(38 * (k * k))
                if a > 0:
                    tiny.set_at((x, y), (*rgb, a))
        return _convert_alpha(pg.transform.smoothscale(tiny, (w, h)))
    return None


@lru_cache(maxsize=64)
def _mortar_reticle_surface(radius_bucket: int, alpha_bucket: int) -> pg.Surface:
    """缓存迫击炮落点预瞄靶心圈。"""
    rad = max(10, radius_bucket)
    pad = 8
    dim = (rad + pad) * 2
    c = dim // 2
    surf = pg.Surface((dim, dim), pg.SRCALPHA)
    fill_a = min(78, int(alpha_bucket * 0.30))
    ring_a = min(240, alpha_bucket)
    pg.draw.circle(surf, (232, 84, 95, fill_a), (c, c), rad)
    pg.draw.circle(surf, (255, 107, 74, ring_a), (c, c), rad, 2)
    tick_len = max(4, rad // 5)
    surf.fill((255, 212, 121, ring_a), (c - rad - 2, c - 1, tick_len + 2, 2))
    surf.fill((255, 212, 121, ring_a), (c + rad - tick_len, c - 1, tick_len + 2, 2))
    surf.fill((255, 212, 121, ring_a), (c - 1, c - rad - 2, 2, tick_len + 2))
    surf.fill((255, 212, 121, ring_a), (c - 1, c + rad - tick_len, 2, tick_len + 2))
    surf.fill((242, 237, 228, ring_a), (c - 2, c - 2, 4, 4))
    return _convert_alpha(surf)


@lru_cache(maxsize=16)
def _soft_shadow_surface(radius_bucket: int) -> pg.Surface:
    """缓存高抛炮弹地面阴影椭圆。"""
    rad = max(3, radius_bucket)
    surf = pg.Surface((rad * 2 + 2, rad * 2 + 2), pg.SRCALPHA)
    pg.draw.circle(surf, (21, 18, 29, 108), (rad + 1, rad + 1), rad)
    return _convert_alpha(surf)


def _infer_forge_sheet(burst: SpriteBurst) -> str | None:
    """根据显式 sheet 或旧版帧名映射到 palette-locked spritefx 序列。"""
    if burst.sheet:
        return burst.sheet
    if not burst.frames:
        return None
    head = burst.frames[0]
    if head.startswith("explosion_"):
        return "explosion"
    if head.startswith("smoke_"):
        return "smoke_puff"
    if head.startswith(("flash_", "spark_04")):
        return "hit_spark"
    if head == "spark_06.png":
        return "lightning_arc"
    if head in ("twirl_02.png", "magic_05.png"):
        return "portal_shadow"
    return None


@lru_cache(maxsize=128)
def _forged_emote_sprite(filename: str, size: int, accent_hex: str) -> pg.Surface | None:
    """将 Kenney 白底气泡重铸为暗铁底色 + 高对比语义色符号（不改变 _tinted_sprite 原契约）。"""
    raw = _load_raw_sprite("emotes", filename)
    if raw is None:
        return None
    w, h = raw.get_size()
    if w <= 0 or h <= 0:
        return None
    # 按原始小尺寸逐像素重着色（仅缓存构建时执行一次，零运行时开销）
    recolored = pg.Surface((w, h), pg.SRCALPHA)
    accent = _rgb(accent_hex)
    bone = (242, 237, 228)
    slate_bg = (30, 36, 48)
    rim_dark = (21, 18, 29)
    # 识别是否包含彩色语义图标（如蓝 ?、金星、红 !、黄灯泡）
    has_colored_glyph = False
    for py in range(h):
        for px in range(w):
            c = raw.get_at((px, py))
            if c.a > 128 and max(c.r, c.g, c.b) - min(c.r, c.g, c.b) > 28:
                has_colored_glyph = True
                break
        if has_colored_glyph:
            break
    for py in range(h):
        for px in range(w):
            c = raw.get_at((px, py))
            if c.a <= 24:
                continue
            hi = max(c.r, c.g, c.b)
            lo = min(c.r, c.g, c.b)
            sat = hi - lo
            # 1) 保留彩色语义图标像素
            if sat > 24:
                recolored.set_at((px, py), (c.r, c.g, c.b, c.a))
            # 2) 中性白/浅灰底气泡 -> 暗铁板面
            elif hi >= 216:
                recolored.set_at((px, py), (*slate_bg, c.a))
            elif hi >= 186:
                recolored.set_at((px, py), (*rim_dark, c.a))
            # 3) 中性深色符号 -> 亮骨白/语义色（或彩色图标旁的描边）
            elif hi <= 120:
                if has_colored_glyph:
                    recolored.set_at((px, py), (*bone, c.a))
                else:
                    recolored.set_at((px, py), (*accent, c.a))
            else:
                # 抗锯齿过渡灰 -> 温和混向暗铁或亮骨白
                k = (216 - hi) / 96.0
                if has_colored_glyph:
                    recolored.set_at((px, py), (*_lerp_rgb(slate_bg, bone, k * 0.7), c.a))
                else:
                    recolored.set_at((px, py), (*_lerp_rgb(slate_bg, accent, k), c.a))
    target_w = max(4, round(size))
    target_h = max(4, round(size * (h / w)))
    out = (
        recolored
        if (w == target_w and h == target_h)
        else pg.transform.scale(recolored, (target_w, target_h))
    )
    return _convert_alpha(out)


def clear_vfx_cache() -> None:
    """清空全部精灵、帧、贴纸与遮罩缓存（供单元测试在 display/font 重建后调用）。"""
    _load_raw_sprite.cache_clear()
    _tinted_sprite.cache_clear()
    _load_forge_manifest.cache_clear()
    forge_vfx_frames.cache_clear()
    _scaled_forge_frame.cache_clear()
    _modulated_forge_frame.cache_clear()
    _pixel_legacy_frame.cache_clear()
    _pixel_smoke_frame.cache_clear()
    _pixel_scorch_surface.cache_clear()
    _pixel_ring_surface.cache_clear()
    _pixel_shield_arc_surface.cache_clear()
    _pixel_afterimage_surface.cache_clear()
    _emote_plaque_surface.cache_clear()
    _bark_plaque_surface.cache_clear()
    _outlined_label.cache_clear()
    _vignette_surface.cache_clear()
    _wave_tint_surface.cache_clear()
    _modifier_edge_surface.cache_clear()
    _mortar_reticle_surface.cache_clear()
    _soft_shadow_surface.cache_clear()
    _forged_emote_sprite.cache_clear()


def compute_detour_steps(
    team: Team,
    board: Board,
    terrain: MapLayout,
    modifier: WaveModifier,
) -> dict[int, int]:
    """计算每位士兵首次偏离该门最短路的步数索引，用于触发“识破埋伏绕路”提示。

    仅读取当前公开地图、塔位与本波编队，不修改任何模拟状态。
    """
    if not team:
        return {}
    from .simulation import Field

    field = Field(board, terrain=terrain, modifier=modifier)
    shortest_ground: dict[Cell, tuple[Cell, ...]] = {}
    shortest_shadow: dict[Cell, tuple[Cell, ...]] = {}
    detours: dict[int, int] = {}

    for uid, raw in enumerate(team):
        order = normalize_order(raw)
        path = order.path
        if len(path) < 3:
            continue
        gate = path[0]
        if order.kind == 2:
            if gate not in shortest_shadow:
                route = field.find_route(gate, 0, pass_barricades=True)
                shortest_shadow[gate] = route if route is not None else ()
            base = shortest_shadow[gate]
        else:
            if gate not in shortest_ground:
                route = field.find_route(gate, 0, pass_barricades=False)
                shortest_ground[gate] = route if route is not None else ()
            base = shortest_ground[gate]
        if not base:
            continue
        limit = min(len(path), len(base))
        for idx in range(1, limit):
            if path[idx] != base[idx]:
                # 标记在拐点前一步（或拐点本身），让玩家恰好看到它准备绕开的瞬间。
                detours[uid] = max(0, idx - 1)
                break
    return detours


def _coerce_rect(rect: tuple[int, int, int, int] | pg.Rect | None, surface: pg.Surface) -> pg.Rect:
    if rect is None:
        return surface.get_rect()
    if isinstance(rect, pg.Rect):
        return rect
    return pg.Rect(rect)


def _mod_key(modifier: WaveModifier | str | None) -> str:
    if modifier is None:
        return "none"
    if isinstance(modifier, str):
        return modifier
    return str(getattr(modifier, "key", "none"))


@dataclass(slots=True)
class TracerBeam:
    x0: float
    y0: float
    x1: float
    y1: float
    color: str
    core_color: str
    width: float
    age: float
    duration: float
    style: str  # "mg" | "sniper" | "laser"


@dataclass(slots=True)
class MortarShell:
    x0: float
    y0: float
    x1: float
    y1: float
    arc_h: float
    age: float
    duration: float
    scale: float
    splash_count: int
    any_kill: bool
    splash_points: tuple[tuple[float, float, bool], ...] = ()
    exploded: bool = False


@dataclass(slots=True)
class ShockRing:
    x: float
    y: float
    r0: float
    r1: float
    color: str
    width: int
    age: float
    duration: float
    fill_alpha: int = 0


@dataclass(slots=True)
class Spark:
    x: float
    y: float
    vx: float
    vy: float
    color: str
    size: float
    age: float
    duration: float
    shape: str = "line"  # "line" | "shard" | "dot" | "taper" | "chunk"
    drag: float = 3.2
    gravity: float = 0.0
    bounce_y: float | None = None


@dataclass(slots=True)
class ScorchMark:
    x: float
    y: float
    radius: float
    age: float
    duration: float
    glow: bool = True


@dataclass(slots=True)
class ShellCasing:
    x: float
    y: float
    vx: float
    vy: float
    floor_y: float
    angle: float
    spin: float
    age: float
    duration: float
    scale: float
    bounced: bool = False


@dataclass(slots=True)
class DustPuff:
    x: float
    y: float
    vx: float
    vy: float
    r0: float
    r1: float
    color: str
    alpha_peak: int
    age: float
    duration: float
    layer: str = "under"  # "under" | "over"


@dataclass(slots=True)
class ImpactPopup:
    x: float
    y: float
    text: str
    color: str
    size: int
    age: float
    duration: float
    rise: float = 28.0
    is_bark: bool = False
    slot_kind: str = "auto"  # "auto" | "num" | "tag" | "banner"


@dataclass(slots=True)
class SpriteBurst:
    x: float
    y: float
    frames: tuple[str, ...]
    color: str | None
    size0: float
    size1: float
    age: float
    duration: float
    additive: bool = False
    rotate_deg: float = 0.0
    spin_deg: float = 0.0
    vy: float = 0.0
    alpha_peak: int = 255
    triggered: bool = True
    on_trigger_sparks: str | None = None
    on_trigger_scale: float = 1.0
    sheet: str | None = None
    anchor_bottom: bool = False
    flip_x: bool = False


@dataclass(slots=True)
class ShieldArc:
    x: float
    y: float
    angle: float
    radius: float
    color: str
    age: float
    duration: float


@dataclass(slots=True)
class Afterimage:
    x: float
    y: float
    kind: int
    radius: float
    color: str
    age: float
    duration: float


@dataclass(slots=True)
class EmoteBubble:
    x: float
    y: float
    emote_names: tuple[str, ...]
    age: float
    duration: float
    scale: float
    bob_amp: float = 3.5
    fps: float = 4.0
    unit_id: int | None = None


@dataclass(slots=True)
class RallyLink:
    x0: float
    y0: float
    x1: float
    y1: float
    color: str
    age: float
    duration: float


class BattleScarLayer:
    """轻量级持久战痕图层（≤35% 低 alpha 像素焦坑、灰痕、碎甲与微弱紫斑，零每帧分配）。"""

    def __init__(self, width: int = 672, height: int = 672, *, seed: int = 2026) -> None:
        self.width = max(16, int(width))
        self.height = max(16, int(height))
        self._rng = random.Random(seed)
        self._surface: pg.Surface | None = None
        self._dirty: bool = False

    def _ensure_surface(self) -> pg.Surface:
        if self._surface is None:
            self._surface = pg.Surface((self.width, self.height), pg.SRCALPHA)
        return self._surface

    def reset(self) -> None:
        """清空整层战痕。"""
        if self._surface is not None:
            self._surface.fill((0, 0, 0, 0))
        self._dirty = False

    def stamp_scorch(
        self,
        x: float,
        y: float,
        radius: float = 16.0,
        kind: str = "mortar",
    ) -> None:
        """在棋盘局部坐标 (x, y) 盖印低透明度像素焦坑/残留印记（alpha <= 89 ≈ 35%）。"""
        surf = self._ensure_surface()
        cx, cy = round(x), round(y)
        rad = max(5, min(42, round(radius)))
        if cx + rad < 0 or cy + rad < 0 or cx - rad >= self.width or cy - rad >= self.height:
            return
        self._dirty = True
        if kind == "shadow":
            # 淡紫幽影裂痕残渍
            for _ in range(12):
                ox = self._rng.randint(-rad, rad)
                oy = self._rng.randint(-rad, rad)
                if ox * ox + oy * oy > rad * rad:
                    continue
                sz = 2 if self._rng.random() < 0.72 else 3
                col = (
                    (124, 82, 217, self._rng.randint(36, 68))
                    if self._rng.random() < 0.65
                    else (
                        180,
                        155,
                        255,
                        self._rng.randint(28, 52),
                    )
                )
                surf.fill(col, (cx + ox, cy + oy, sz, sz))
            surf.fill((21, 18, 29, 60), (cx - 2, cy - 2, 4, 4))
            return
        if kind in ("sniper", "emp"):
            # 极小焦孔 + 淡电青臭氧屑
            surf.fill((21, 18, 29, 76), (cx - 2, cy - 2, 4, 4))
            surf.fill((59, 52, 47, 56), (cx - 4, cy - 1, 8, 2))
            for _ in range(5):
                ox = self._rng.randint(-max(4, rad // 2), max(4, rad // 2))
                oy = self._rng.randint(-max(4, rad // 2), max(4, rad // 2))
                surf.fill((110, 214, 255, self._rng.randint(26, 48)), (cx + ox, cy + oy, 2, 2))
            return
        if kind == "breach":
            # 炉心突破石板裂纹
            surf.fill((21, 18, 29, 86), (cx - 4, cy - 4, 8, 8))
            for ang_deg in (20, 118, 214, 302):
                ang = math.radians(ang_deg + self._rng.randint(-12, 12))
                steps = max(4, rad // 3)
                for st in range(1, steps):
                    px = cx + round(math.cos(ang) * st * 3)
                    py = cy + round(math.sin(ang) * st * 3)
                    surf.fill((21, 18, 29, 76), (px, py, 2, 2))
                    if st % 2 == 0:
                        surf.fill((120, 42, 48, 48), (px + 1, py + 1, 2, 2))
            return
        # 默认 mortar 焦坑 + 灰痕 + 微弱暗余烬屑
        pix = 2 if rad < 18 else 3
        for gy in range(-rad, rad + 1, pix):
            for gx in range(-rad, rad + 1, pix):
                d2 = gx * gx + gy * gy
                edge = 0.68 + self._rng.random() * 0.40
                if d2 <= (rad * 0.56 * edge) ** 2:
                    surf.fill((21, 18, 29, self._rng.randint(52, 82)), (cx + gx, cy + gy, pix, pix))
                elif d2 <= (rad * edge) ** 2 and self._rng.random() < 0.62:
                    surf.fill((59, 52, 47, self._rng.randint(32, 60)), (cx + gx, cy + gy, pix, pix))
        for _ in range(4):
            ox = self._rng.randint(-rad // 2, rad // 2)
            oy = self._rng.randint(-rad // 2, rad // 2)
            surf.fill((140, 74, 40, self._rng.randint(30, 56)), (cx + ox, cy + oy, 2, 2))

    def stamp_shatter(
        self,
        x: float,
        y: float,
        color: str | tuple[int, int, int] = "#e04856",
    ) -> None:
        """在 (x, y) 撒落几枚低透明度碎甲片/弹屑（alpha <= 82 ≈ 32%）。"""
        surf = self._ensure_surface()
        cx, cy = round(x), round(y)
        rgb = _rgb(color)
        self._dirty = True
        for _ in range(6):
            ox = self._rng.randint(-12, 12)
            oy = self._rng.randint(-10, 10)
            px, py = cx + ox, cy + oy
            if px < 0 or py < 0 or px >= self.width or py >= self.height:
                continue
            w = 2 if self._rng.random() < 0.65 else 3
            h = 2
            surf.fill((*rgb, self._rng.randint(44, 78)), (px, py, w, h))
        # 一两枚深色石屑增加层次
        for _ in range(2):
            ox = self._rng.randint(-8, 8)
            oy = self._rng.randint(-8, 8)
            surf.fill((21, 18, 29, 68), (cx + ox, cy + oy, 2, 2))

    def fade_between_waves(self, factor: float = 0.65) -> None:
        """波次切换时原地衰减旧战痕透明度，避免战局后期画面变脏。"""
        if not self._dirty or self._surface is None:
            return
        k = max(0, min(255, round(255 * clamp01(factor))))
        if k <= 4:
            self.reset()
            return
        self._surface.fill((255, 255, 255, k), special_flags=pg.BLEND_RGBA_MULT)

    def draw(self, surface: pg.Surface, origin: tuple[int, int] = (0, 0)) -> None:
        """将持久战痕层单次 blit 至目标表面（无痕迹时零开销返回）。"""
        if not self._dirty or self._surface is None:
            return
        ox, oy = int(origin[0]), int(origin[1])
        surface.blit(self._surface, (ox, oy))


class AmbientEmbers:
    """轻量级整数像素余烬与浮灰（30..48 颗 fill_rect，< 0.05 ms/frame）。"""

    def __init__(
        self,
        rect: tuple[int, int, int, int] | pg.Rect | None = None,
        *,
        count: int = 40,
        seed: int = 2026,
    ) -> None:
        self._rng = random.Random(seed)
        self._rect = pg.Rect(0, 0, W, H) if rect is None else pg.Rect(rect)
        self._count = max(16, min(64, int(count)))
        self._intensity: float = 1.0
        # [x, y, vx, vy, w, h, rgb, phase, speed_flicker]
        self._motes: list[list] = []
        self._populate()

    def _populate(self) -> None:
        self._motes.clear()
        rx, ry, rw, rh = self._rect.x, self._rect.y, max(16, self._rect.w), max(16, self._rect.h)
        ember_colors = (
            (255, 179, 71),
            (255, 146, 60),
            (255, 107, 74),
            (255, 212, 121),
        )
        ash_colors = ((142, 150, 166), (109, 119, 142), (167, 177, 194))
        for _ in range(self._count):
            is_ember = self._rng.random() < 0.62
            if is_ember:
                col = self._rng.choice(ember_colors)
                vy = self._rng.uniform(-24.0, -9.0)
                vx = self._rng.uniform(-8.0, 14.0)
                w, h = (2, 2) if self._rng.random() < 0.6 else (1, 2)
            else:
                col = self._rng.choice(ash_colors)
                vy = self._rng.uniform(-10.0, 8.0)
                vx = self._rng.uniform(-14.0, -4.0)
                w, h = (2, 2) if self._rng.random() < 0.4 else (1, 2)
            self._motes.append(
                [
                    self._rng.uniform(rx, rx + rw),
                    self._rng.uniform(ry, ry + rh),
                    vx,
                    vy,
                    w,
                    h,
                    col,
                    self._rng.uniform(0.0, math.tau),
                    self._rng.uniform(2.0, 5.2),
                ]
            )

    def set_bounds(self, rect: tuple[int, int, int, int] | pg.Rect) -> None:
        new_rect = pg.Rect(rect)
        if new_rect != self._rect:
            self._rect = new_rect
            self._populate()

    def set_intensity(self, level: float = 1.0) -> None:
        self._intensity = max(0.0, min(1.5, float(level)))

    def update(self, dt: float) -> None:
        step = max(0.0, float(dt))
        if step <= 0.0:
            return
        rx, ry = self._rect.x, self._rect.y
        rw, rh = max(16, self._rect.w), max(16, self._rect.h)
        for m in self._motes:
            m[7] += m[8] * step
            sway = math.sin(m[7]) * 7.0
            m[0] += (m[2] + sway) * step
            m[1] += m[3] * step
            if m[1] < ry - 2:
                m[1] = ry + rh - 1
                m[0] = rx + (m[0] - rx + 37.0) % rw
            elif m[1] > ry + rh + 2:
                m[1] = ry + 1
            if m[0] < rx - 2:
                m[0] += rw
            elif m[0] > rx + rw + 2:
                m[0] -= rw

    def draw(self, surface: pg.Surface) -> None:
        if self._intensity <= 0.01:
            return
        active_n = min(
            len(self._motes), max(1, round(len(self._motes) * min(1.0, self._intensity)))
        )
        fill = surface.fill
        for idx in range(active_n):
            m = self._motes[idx]
            # 轻柔呼吸闪烁：低谷跳过部分余烬呈现真实星火感
            if math.sin(m[7] * 0.9) < -0.78:
                continue
            fill(m[6], (int(m[0]), int(m[1]), m[4], m[5]))


def draw_wave_atmosphere(
    surface: pg.Surface,
    wave: int,
    total_waves: int = 6,
    rect: tuple[int, int, int, int] | pg.Rect | None = None,
) -> None:
    """绘制波次色温微染叠加层（早期冷灰晨光 -> 中期暖琥珀暮色 -> 末波克制余烬日落，<= 10% α）。"""
    r = _coerce_rect(rect, surface)
    if r.w < 16 or r.h < 16:
        return
    denom = max(1, int(total_waves) - 1)
    prog = clamp01(float(wave) / denom)
    if prog < 0.34:
        # 早期波次：冷灰蓝晨雾（最大 ~5.5%）
        col_hex = "#5a7496"
        alpha = 14
    elif prog < 0.78:
        # 中期波次：克制暖琥珀暮光（最大 ~7.0%）
        col_hex = "#c98b49"
        alpha = 18
    else:
        # 终局波次：柔和余烬日落（最大 ~9.4%，绝不泛红遮盖红甲敌军）
        col_hex = "#c76e45"
        alpha = 24
    overlay = _wave_tint_surface(r.w, r.h, col_hex, alpha)
    surface.blit(overlay, r.topleft)


def draw_modifier_atmosphere(
    surface: pg.Surface,
    modifier: WaveModifier | str | None,
    time_s: float = 0.0,
    rect: tuple[int, int, int, int] | pg.Rect | None = None,
) -> None:
    """绘制 6 种 WaveModifier 的低透明边缘氛围提示，严格保持中央战斗格晶莹清晰。"""
    key = _mod_key(modifier)
    if key == "none":
        return
    r = _coerce_rect(rect, surface)
    if r.w < 48 or r.h < 48:
        return
    edge = _modifier_edge_surface(r.w, r.h, key)
    if key == "fog" and edge is not None:
        drift = round(math.sin(time_s * 0.45) * 10.0)
        old_clip = surface.get_clip()
        surface.set_clip(r)
        edge.set_alpha(205)
        surface.blit(edge, (r.x + drift, r.y))
        edge.set_alpha(255)
        surface.set_clip(old_clip)
    elif key == "emp":
        if edge is not None:
            pulse = 140 + int(65 * (0.5 + 0.5 * math.sin(time_s * 3.1)))
            edge.set_alpha(pulse)
            surface.blit(edge, r.topleft)
            edge.set_alpha(255)
        # 边角偶发清脆电青像素电火花
        slot = int(time_s * 3.5)
        if slot % 3 == 0:
            side = slot % 4
            off = (slot * 53) % max(40, r.w - 40) + 20
            if side == 0:
                sx, sy = r.x + off, r.y + 4
            elif side == 1:
                sx, sy = r.x + off, r.bottom - 8
            elif side == 2:
                sx, sy = r.x + 4, r.y + (slot * 37) % max(40, r.h - 40) + 20
            else:
                sx, sy = r.right - 8, r.y + (slot * 37) % max(40, r.h - 40) + 20
            surface.fill((110, 214, 255), (sx, sy, 4, 2))
            surface.fill((242, 237, 228), (sx + 2, sy + 2, 2, 2))
            surface.fill((110, 214, 255), (sx - 2, sy + 3, 3, 2))
    elif key == "surge" and edge is not None:
        pulse = 135 + int(95 * (0.5 + 0.5 * math.sin(time_s * 2.4)))
        edge.set_alpha(pulse)
        surface.blit(edge, r.topleft)
        edge.set_alpha(255)
    elif key == "shadow_raid" and edge is not None:
        pulse = 165 + int(55 * (0.5 + 0.5 * math.sin(time_s * 1.6)))
        edge.set_alpha(pulse)
        surface.blit(edge, r.topleft)
        edge.set_alpha(255)
    elif key == "armored":
        # 仅在 28px 外框边带飘落淡铁灰尘屑
        fill = surface.fill
        for idx in range(14):
            phase = time_s * 0.55 + idx * 1.37
            edge_i = idx % 4
            if edge_i in (0, 1):
                px = r.x + 12 + int(((idx * 97 + time_s * 12) % max(20, r.w - 24)))
                py = (
                    (r.y + 8 + int(math.sin(phase) * 6))
                    if edge_i == 0
                    else (r.bottom - 10 + int(math.cos(phase) * 6))
                )
            else:
                py = r.y + 12 + int(((idx * 83 + time_s * 10) % max(20, r.h - 24)))
                px = (
                    (r.x + 8 + int(math.sin(phase) * 6))
                    if edge_i == 2
                    else (r.right - 10 + int(math.cos(phase) * 6))
                )
            col = (142, 150, 166) if idx % 2 == 0 else (167, 177, 194)
            fill(col, (px, py, 2, 2))
    elif key == "bounty":
        # 仅在外框边带漂浮金色悬赏微尘
        fill = surface.fill
        for idx in range(14):
            phase = time_s * 1.05 + idx * 1.13
            if math.sin(phase) < -0.55:
                continue
            edge_i = idx % 4
            if edge_i in (0, 1):
                px = r.x + 14 + int(((idx * 103 + time_s * 15) % max(20, r.w - 28)))
                py = (
                    (r.y + 10 + int(math.sin(phase) * 7))
                    if edge_i == 0
                    else (r.bottom - 12 + int(math.cos(phase) * 7))
                )
            else:
                py = r.y + 14 + int(((idx * 89 - time_s * 12) % max(20, r.h - 28)))
                px = (
                    (r.x + 10 + int(math.sin(phase) * 6))
                    if edge_i == 2
                    else (r.right - 12 + int(math.cos(phase) * 6))
                )
            col = (255, 179, 71) if idx % 3 else (255, 212, 121)
            fill(col, (px, py, 2, 2))


def _infer_popup_slot_kind(pop: ImpactPopup) -> str:
    if pop.slot_kind != "auto":
        return pop.slot_kind
    txt_s = pop.text.strip()
    if txt_s.startswith(("-", "+")) and any(ch.isdigit() for ch in txt_s) and "核心" not in txt_s:
        return "num"
    if any(tag in txt_s for tag in ("影破", "双杀", "三杀", "连破", "轰杀", "核心")):
        return "banner"
    return "tag"


class CombatVFX:
    """管理一轮战斗播放内的所有瞬态战场特效、智能体战术气泡与屏幕震动/暗角警报。"""

    def __init__(self, *, seed: int = 2026):
        self._rng = random.Random(seed)
        self.beams: list[TracerBeam] = []
        self.shells: list[MortarShell] = []
        self.rings: list[ShockRing] = []
        self.sparks: list[Spark] = []
        self.scorches: list[ScorchMark] = []
        self.popups: list[ImpactPopup] = []
        self.sprite_bursts: list[SpriteBurst] = []
        self.shield_arcs: list[ShieldArc] = []
        self.afterimages: list[Afterimage] = []
        self.emotes: list[EmoteBubble] = []
        self.rally_links: list[RallyLink] = []
        self.casings: list[ShellCasing] = []
        self.dust: list[DustPuff] = []
        # 实时 AI 战术实况流：(tick, 中文短播报, 主题色 hex)，供右侧 HUD 实时展示
        self.tactical_feed: list[tuple[int, str, str]] = []
        # 可选绑定的持久战痕层与棋盘原点
        self._scars: BattleScarLayer | None = None
        self._scar_origin: tuple[int, int] = (0, 0)
        self._board_bounds: tuple[float, float, float, float] = (52.0, 694.0, 34.0, 760.0)
        # 智能体状态追踪（仅用于视觉气泡、残影、连线与播报触发）
        self._tick_counter: int = 0
        self._seen_units: set[int] = set()
        self._wave_entry_announced: bool = False
        self._weak_gate_evaluated: bool = False
        self._weak_gate_info: tuple[Cell, str] | None = None
        self._weak_gate_announced: bool = False
        self._multi_gate_announced: bool = False
        self._pincer_converge_shown: bool = False
        self._delayed_batches_shown: set[tuple[Cell, int]] = set()
        self._prev_waiting: set[int] = set()
        self._wait_ticks: dict[int, int] = {}
        self._rally_bark_groups: set[int] = set()
        self._detour_shown: set[int] = set()
        self._detour_bark_cells: set[Cell] = set()
        self._phased_cells: set[tuple[int, Cell]] = set()
        self._escort_bark_shown: bool = False
        self._last_escort_tick: int = -10
        self._near_core_shown: set[int] = set()
        self._last_near_core_bark_tick: int = -10
        self._last_armor_bark_tick: int = -10
        self._heavy_angry_tick: dict[int, int] = {}
        self._last_pierce_bark_tick: int = -10
        self._shadow_dodge_bark_units: set[int] = set()
        self._last_dodge_bark_tick: int = -10
        self._feed_last_tick: dict[str, int] = {}
        self._tick_bark_count: int = 0
        # cell -> [dx, dy, age, duration]
        self._recoils: dict[Cell, list[float]] = {}
        # cell -> aim_angle (radians)
        self._aim_angles: dict[Cell, float] = {}
        # cell -> [age, duration] for muzzle flash
        self._muzzle_flashes: dict[Cell, list[float]] = {}
        # unit_id -> [color, age, duration]
        self._flashes: dict[int, list] = {}
        # unit_id -> [dx, dy, age, duration] for hit-flinch knockback
        self._hit_knockbacks: dict[int, list[float]] = {}
        self._shake_amp: float = 0.0
        self._shake_t: float = 0.0
        self._shake_dur: float = 0.001
        self._vignette_t: float = 0.0
        self._vignette_dur: float = 0.42
        self._vignette_peak: float = 0.0
        self._streak_count: int = 0
        self._streak_timer: float = 0.0

    def bind_scars(
        self,
        layer: BattleScarLayer | None,
        origin: tuple[int, int] = (0, 0),
    ) -> None:
        """可选绑定持久战痕层，自动在炮击/狙击/击杀/突破时盖印轻度像素战痕。"""
        self._scars = layer
        self._scar_origin = (int(origin[0]), int(origin[1]))

    def _stamp_scar(self, x: float, y: float, radius: float, kind: str = "mortar") -> None:
        if self._scars is None:
            return
        ox, oy = self._scar_origin
        self._scars.stamp_scorch(x - ox, y - oy, radius, kind)

    def _stamp_shatter(self, x: float, y: float, color: str | tuple[int, int, int]) -> None:
        if self._scars is None:
            return
        ox, oy = self._scar_origin
        self._scars.stamp_shatter(x - ox, y - oy, color)

    def reset(self) -> None:
        """清空全部瞬态粒子、气泡与震动，供开始播放、重置或拖动时间轴时调用。"""
        self.beams.clear()
        self.shells.clear()
        self.rings.clear()
        self.sparks.clear()
        self.scorches.clear()
        self.popups.clear()
        self.sprite_bursts.clear()
        self.shield_arcs.clear()
        self.afterimages.clear()
        self.emotes.clear()
        self.rally_links.clear()
        self.casings.clear()
        self.dust.clear()
        self.tactical_feed.clear()
        self._tick_counter = 0
        self._seen_units.clear()
        self._wave_entry_announced = False
        self._weak_gate_evaluated = False
        self._weak_gate_info = None
        self._weak_gate_announced = False
        self._multi_gate_announced = False
        self._pincer_converge_shown = False
        self._delayed_batches_shown.clear()
        self._prev_waiting.clear()
        self._wait_ticks.clear()
        self._rally_bark_groups.clear()
        self._detour_shown.clear()
        self._detour_bark_cells.clear()
        self._phased_cells.clear()
        self._escort_bark_shown = False
        self._last_escort_tick = -10
        self._near_core_shown.clear()
        self._last_near_core_bark_tick = -10
        self._last_armor_bark_tick = -10
        self._heavy_angry_tick.clear()
        self._last_pierce_bark_tick = -10
        self._shadow_dodge_bark_units.clear()
        self._last_dodge_bark_tick = -10
        self._feed_last_tick.clear()
        self._tick_bark_count = 0
        self._recoils.clear()
        self._aim_angles.clear()
        self._muzzle_flashes.clear()
        self._flashes.clear()
        self._hit_knockbacks.clear()
        self._shake_amp = 0.0
        self._shake_t = 0.0
        self._vignette_t = 0.0
        self._vignette_peak = 0.0
        self._streak_count = 0
        self._streak_timer = 0.0

    def push_tactical_call(self, tick: int, text: str, color: str) -> bool:
        """向实时战术实况流追加一条中文播报（3 拍内同文自动去重，保留最近 6 条）。"""
        if not text:
            return False
        last_t = self._feed_last_tick.get(text)
        if last_t is not None and 0 <= tick - last_t < 3:
            return False
        if any(t == tick and msg == text for t, msg, _ in self.tactical_feed):
            return False
        self._feed_last_tick[text] = tick
        self.tactical_feed.append((tick, text, color))
        if len(self.tactical_feed) > MAX_TACTICAL_FEED:
            del self.tactical_feed[: len(self.tactical_feed) - MAX_TACTICAL_FEED]
        return True

    def trigger_shake(self, amplitude: float, duration: float) -> None:
        """叠加阻尼屏幕震动（高强度警报震动优先保留）。"""
        if amplitude >= self._shake_amp or self._shake_t <= 0.0:
            self._shake_amp = amplitude
            self._shake_t = duration
            self._shake_dur = max(0.01, duration)

    def trigger_vignette(self, peak_alpha: float = 115.0, duration: float = 0.44) -> None:
        """触发屏幕边缘猩红警报柔和暗角闪烁。"""
        self._vignette_peak = max(self._vignette_peak, peak_alpha)
        self._vignette_t = duration
        self._vignette_dur = max(0.01, duration)

    def emit_popup(
        self,
        x: float,
        y: float,
        text: str,
        color: str = BONE_WHITE,
        *,
        size: int = 14,
        duration: float = 0.68,
        rise: float = 24.0,
        is_bark: bool = False,
        slot_kind: str = "auto",
    ) -> None:
        """对外开放的分槽防重叠浮字入口（如建塔扣费 -30G、售塔退款、赏金）。"""
        self._add_popup(
            ImpactPopup(
                x=float(x),
                y=float(y),
                text=text,
                color=color,
                size=int(size),
                age=0.0,
                duration=float(duration),
                rise=float(rise),
                is_bark=is_bark,
                slot_kind=slot_kind,
            )
        )

    def _add_beam(self, beam: TracerBeam) -> None:
        if len(self.beams) >= MAX_BEAMS:
            self.beams.pop(0)
        self.beams.append(beam)

    def _add_ring(self, ring: ShockRing) -> None:
        if len(self.rings) >= MAX_RINGS:
            self.rings.pop(0)
        self.rings.append(ring)

    def _add_spark(self, spark: Spark) -> None:
        if len(self.sparks) >= MAX_SPARKS:
            self.sparks.pop(0)
        self.sparks.append(spark)

    def _add_scorch(self, scorch: ScorchMark) -> None:
        if len(self.scorches) >= MAX_SCORCHES:
            self.scorches.pop(0)
        self.scorches.append(scorch)

    def _add_sprite_burst(self, burst: SpriteBurst) -> None:
        if len(self.sprite_bursts) >= MAX_SPRITE_BURSTS:
            self.sprite_bursts.pop(0)
        self.sprite_bursts.append(burst)

    def _add_shield_arc(self, arc: ShieldArc) -> None:
        if len(self.shield_arcs) >= MAX_SHIELD_ARCS:
            self.shield_arcs.pop(0)
        self.shield_arcs.append(arc)

    def _add_afterimage(self, ghost: Afterimage) -> None:
        if len(self.afterimages) >= MAX_AFTERIMAGES:
            self.afterimages.pop(0)
        self.afterimages.append(ghost)

    def _add_emote(self, emote: EmoteBubble) -> None:
        """添加头顶战术气泡；去重同格相同气泡，并对相邻不同气泡保持 >=26px 清晰间距。"""
        if emote.unit_id is not None:
            self.emotes = [
                e for e in self.emotes if not (e.unit_id == emote.unit_id and e.age > 0.0)
            ]
        dedup_dist = 30.0 * max(0.85, emote.scale)
        for existing in self.emotes:
            if (
                existing.emote_names == emote.emote_names
                and existing.age < 0.35
                and math.hypot(existing.x - emote.x, existing.y - emote.y) < dedup_dist
            ):
                return
        orig_x, orig_y = emote.x, emote.y
        offsets = (
            (0.0, 0.0),
            (30.0, 0.0),
            (-30.0, 0.0),
            (30.0, -30.0),
            (-30.0, -30.0),
            (0.0, -32.0),
        )
        for ox, oy in offsets:
            cx, cy = orig_x + ox, max(36.0, orig_y + oy)
            if not any(
                abs(existing.x - cx) < 28.0 and abs(existing.y - cy) < 28.0
                for existing in self.emotes
            ):
                emote.x, emote.y = cx, cy
                break
        if len(self.emotes) >= MAX_EMOTES:
            self.emotes.pop(0)
        self.emotes.append(emote)

    def _add_rally_link(self, link: RallyLink) -> None:
        if len(self.rally_links) >= MAX_RALLY_LINKS:
            self.rally_links.pop(0)
        self.rally_links.append(link)

    def _add_casing(self, casing: ShellCasing) -> None:
        if len(self.casings) >= MAX_CASINGS:
            self.casings.pop(0)
        self.casings.append(casing)

    def _add_dust(self, puff: DustPuff) -> None:
        if len(self.dust) >= MAX_DUST:
            self.dust.pop(0)
        self.dust.append(puff)

    def emit_march_dust(
        self,
        x: float,
        y: float,
        scale: float = 1.0,
        density: int = 1,
    ) -> None:
        """在冲锋士兵脚下扬起轻量像素尘烟粒子（纯视觉表现，绘制于敌军下方）。"""
        count = max(1, min(3, int(density)))
        sc = max(0.5, float(scale))
        for _ in range(count):
            ox = self._rng.uniform(-6.0, 6.0) * sc
            oy = self._rng.uniform(-2.0, 4.0) * sc
            self._add_dust(
                DustPuff(
                    x=x + ox,
                    y=y + oy,
                    vx=self._rng.uniform(-18.0, 18.0) * sc,
                    vy=self._rng.uniform(-22.0, -8.0) * sc,
                    r0=4.0 * sc,
                    r1=self._rng.uniform(9.0, 14.0) * sc,
                    color=ASH_LIGHT if self._rng.random() < 0.6 else ASH_MID,
                    alpha_peak=self._rng.randint(72, 108),
                    age=0.0,
                    duration=self._rng.uniform(0.26, 0.38),
                    layer="under",
                )
            )

    def _add_bark(
        self,
        x: float,
        y: float,
        text: str,
        color: str,
        sc: float,
        *,
        max_per_tick: int = 2,
    ) -> bool:
        """添加智能体战术微喊话（如 绕火!/等重甲/穿障!/压核!），每拍限流防杂乱。"""
        if self._tick_bark_count >= max_per_tick:
            return False
        self._tick_bark_count += 1
        self._add_popup(
            ImpactPopup(
                x=x,
                y=y,
                text=text,
                color=color,
                size=max(11, round(12 * sc)),
                age=0.0,
                duration=0.72,
                rise=20.0,
                is_bark=True,
                slot_kind="tag",
            )
        )
        return True

    def _add_popup(self, popup: ImpactPopup) -> None:
        """分槽防重叠添加战斗浮字：数值槽、战术标签槽与大字横幅分离，杜绝文字糊成一团。"""
        if len(self.popups) >= MAX_POPUPS:
            self.popups.pop(0)
        kind = _infer_popup_slot_kind(popup)
        popup.slot_kind = kind
        # 先避开同列活跃 EmoteBubble（气泡绘制范围约 [em.y - 38*scale .. em.y]）
        for em in self.emotes:
            if abs(em.x - popup.x) < 42.0:
                em_top = em.y - 38.0 * em.scale - 10.0
                if em_top < popup.y < em.y + 12.0:
                    popup.y = em_top

        # 槽位偏好：数字微向右偏移、横幅上移、战术标签错峰左右分列（含向右下备选避免边界钳制撞车）
        if kind == "num":
            slot_offsets = (
                (18.0, -8.0),
                (38.0, -22.0),
                (-24.0, -14.0),
                (28.0, -36.0),
                (-28.0, -34.0),
                (0.0, -44.0),
                (56.0, 4.0),
                (0.0, 22.0),
            )
        elif kind == "banner":
            slot_offsets = (
                (0.0, 0.0),
                (0.0, -24.0),
                (48.0, -18.0),
                (-48.0, -18.0),
                (0.0, -48.0),
                (52.0, -40.0),
                (-52.0, -40.0),
                (56.0, 6.0),
            )
        else:
            slot_offsets = (
                (0.0, 0.0),
                (46.0, -16.0),
                (-46.0, -16.0),
                (0.0, -24.0),
                (58.0, 4.0),
                (0.0, -46.0),
                (58.0, -36.0),
                (-58.0, -36.0),
                (58.0, 26.0),
                (0.0, 28.0),
                (112.0, 0.0),
                (112.0, -24.0),
            )

        min_x, max_x, min_y, max_y = self._board_bounds
        base_x, base_y = popup.x, popup.y
        half_w = max(24.0, len(popup.text) * popup.size * 0.45 + 10.0)
        line_h = max(20.0, popup.size * 1.55)
        placed = False

        def _collides(cx: float, cy: float) -> bool:
            for existing in self.popups:
                ex_w = max(24.0, len(existing.text) * existing.size * 0.45 + 10.0)
                cur_y = existing.y - existing.rise * ease_out_cubic(
                    clamp01(existing.age / max(1e-6, existing.duration))
                )
                if (
                    abs(existing.x - cx) < max(46.0, half_w + ex_w * 0.55)
                    and abs(cur_y - cy) < line_h
                ):
                    return True
            for em in self.emotes:
                em_top = em.y - 38.0 * em.scale - 8.0
                if abs(em.x - cx) < 40.0 and em_top < cy < em.y + 10.0:
                    return True
            return False

        for ox, oy in slot_offsets:
            cx = max(min_x, min(max_x, base_x + ox))
            cy = max(min_y, min(max_y, base_y + oy))
            if not _collides(cx, cy):
                popup.x, popup.y = cx, cy
                placed = True
                break
        if not placed:
            # 极端密集角落兜底：沿棋盘内垂直+水平步进寻空位，杜绝任意两点重合
            for row in range(1, 8):
                for col_off in (0.0, 62.0, 124.0, -62.0):
                    cx = max(min_x, min(max_x, base_x + col_off))
                    cy_up = max(min_y, min(max_y, base_y - line_h * row))
                    if not _collides(cx, cy_up):
                        popup.x, popup.y = cx, cy_up
                        placed = True
                        break
                    cy_dn = max(min_y, min(max_y, base_y + line_h * row))
                    if not _collides(cx, cy_dn):
                        popup.x, popup.y = cx, cy_dn
                        placed = True
                        break
                if placed:
                    break
        if not placed:
            popup.x = max(min_x, min(max_x, base_x + 28.0 * (1 + (len(self.popups) % 4))))
            popup.y = max(min_y, min(max_y, base_y - line_h * (1 + (len(self.popups) % 5))))
        self.popups.append(popup)

    def _spawn_burst(
        self,
        x: float,
        y: float,
        count: int,
        color: str,
        *,
        speed_min: float = 55.0,
        speed_max: float = 170.0,
        size_min: float = 2.0,
        size_max: float = 4.5,
        duration: float = 0.28,
        shape: str = "line",
        angle_center: float | None = None,
        spread: float = math.tau,
        drag: float = 3.5,
        gravity: float = 0.0,
        bounce_y: float | None = None,
        delay: float = 0.0,
    ) -> None:
        for _ in range(count):
            if angle_center is None:
                ang = self._rng.uniform(0.0, math.tau)
            else:
                ang = angle_center + self._rng.uniform(-spread * 0.5, spread * 0.5)
            spd = self._rng.uniform(speed_min, speed_max)
            sz = self._rng.uniform(size_min, size_max)
            dur = duration * self._rng.uniform(0.75, 1.25)
            self._add_spark(
                Spark(
                    x=x,
                    y=y,
                    vx=math.cos(ang) * spd,
                    vy=math.sin(ang) * spd,
                    color=color,
                    size=sz,
                    age=-abs(delay),
                    duration=dur,
                    shape=shape,
                    drag=drag,
                    gravity=gravity,
                    bounce_y=bounce_y,
                )
            )

    def _explode_mortar(self, shell: MortarShell) -> None:
        """迫击炮落地爆发：spritefx 像素火球、高能余烬震波、像素浓烟、持久焦坑与连锁二段溅射。"""
        tx, ty, sc = shell.x1, shell.y1, shell.scale
        blast_r = max(48.0, (22.0 + 27.0 * MORTAR_SPLASH_RADIUS) * sc)
        scorch_r = max(24.0, (17.0 + 13.0 * MORTAR_SPLASH_RADIUS) * sc)
        self._add_scorch(ScorchMark(tx, ty, scorch_r, 0.0, 0.88, glow=True))
        self._stamp_scar(tx, ty, scorch_r * 0.82, kind="mortar")

        # Bundle C palette-locked spritefx 爆破层：闪击火花 -> 10 帧像素火焰爆球 -> 恶魔震波环 -> 3 股像素烟羽
        self._add_sprite_burst(
            SpriteBurst(
                tx,
                ty,
                ("light_02.png",),
                FORGE_GOLD,
                blast_r * 0.90,
                blast_r * 1.45,
                0.0,
                0.20,
                additive=True,
                alpha_peak=215,
                sheet="hit_spark",
            )
        )
        self._add_sprite_burst(
            SpriteBurst(
                tx,
                ty,
                (
                    "explosion_00.png",
                    "explosion_01.png",
                    "explosion_02.png",
                    "explosion_03.png",
                    "explosion_04.png",
                    "explosion_05.png",
                ),
                None,
                blast_r * 1.15,
                blast_r * 1.85,
                0.0,
                0.54,
                alpha_peak=252,
                sheet="explosion",
            )
        )
        if shell.splash_count >= 2 or shell.any_kill:
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("flash_00.png",),
                    None,
                    blast_r * 1.10,
                    blast_r * 1.72,
                    -0.02,
                    0.46,
                    alpha_peak=235,
                    sheet="demon_burst",
                )
            )
        for idx in range(3):
            off_x = self._rng.uniform(-14.0, 14.0) * sc
            off_y = self._rng.uniform(-10.0, 8.0) * sc
            self._add_sprite_burst(
                SpriteBurst(
                    tx + off_x,
                    ty + off_y,
                    ("smoke_04.png" if idx % 2 == 0 else "smoke_07.png",),
                    "#c6bba8" if idx < 2 else "#7f8696",
                    blast_r * 0.54,
                    blast_r * 1.10,
                    -0.05 * idx,
                    0.62,
                    vy=-28.0 * sc,
                    alpha_peak=180 if idx < 2 else 145,
                    triggered=True,
                    sheet="smoke_puff",
                )
            )

        # 内层炽热火环 + 外层冲击波环 + 锥形飞溅火星 + 重力弧线抛飞炽热碎石/弹片
        self._add_ring(
            ShockRing(tx, ty, 6.0 * sc, blast_r * 0.66, FORGE_GOLD, 3, 0.0, 0.25, fill_alpha=120)
        )
        self._add_ring(
            ShockRing(tx, ty, 10.0 * sc, blast_r * 1.14, FORGE_AMBER, 2, 0.0, 0.36, fill_alpha=46)
        )
        self._spawn_burst(
            tx,
            ty,
            18,
            FORGE_AMBER,
            speed_min=95.0 * sc,
            speed_max=265.0 * sc,
            size_min=2.8 * sc,
            size_max=5.6 * sc,
            duration=0.38,
            shape="taper",
            drag=2.8,
        )
        self._spawn_burst(
            tx,
            ty,
            10,
            FORGE_GOLD,
            speed_min=55.0 * sc,
            speed_max=180.0 * sc,
            size_min=2.2 * sc,
            size_max=4.2 * sc,
            duration=0.32,
            shape="dot",
            drag=2.2,
        )
        for _ in range(10):
            ang_c = self._rng.uniform(-math.pi * 0.92, -math.pi * 0.08)
            spd_c = self._rng.uniform(95.0, 220.0) * sc
            self._add_spark(
                Spark(
                    x=tx + self._rng.uniform(-6.0, 6.0) * sc,
                    y=ty + self._rng.uniform(-4.0, 4.0) * sc,
                    vx=math.cos(ang_c) * spd_c,
                    vy=math.sin(ang_c) * spd_c - 35.0 * sc,
                    color=self._rng.choice((FORGE_AMBER, FORGE_GOLD, FORGE_EMBER, ASH_LIGHT)),
                    size=self._rng.uniform(2.6, 4.8) * sc,
                    age=0.0,
                    duration=self._rng.uniform(0.46, 0.66),
                    shape="chunk",
                    drag=0.9,
                    gravity=440.0 * sc,
                    bounce_y=ty + self._rng.uniform(6.0, 22.0) * sc,
                )
            )

        # 连锁二段爆：溅射波及的次要目标各自延迟 0.04~0.13s 再炸出一朵像素爆球
        for idx, (sx, sy, is_dead) in enumerate(shell.splash_points[:4]):
            delay = 0.04 + 0.03 * idx
            mini_r = (36.0 if is_dead else 26.0) * sc
            self._add_sprite_burst(
                SpriteBurst(
                    sx,
                    sy,
                    (
                        "explosion_00.png",
                        "explosion_01.png",
                        "explosion_02.png",
                        "explosion_03.png",
                        "explosion_04.png",
                        "explosion_05.png",
                    ),
                    None,
                    mini_r * 0.95,
                    mini_r * 1.58,
                    -delay,
                    0.40,
                    alpha_peak=245,
                    triggered=False,
                    on_trigger_sparks=FORGE_GOLD if is_dead else FORGE_AMBER,
                    on_trigger_scale=sc * (1.15 if is_dead else 0.85),
                    sheet="explosion",
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    sx,
                    sy,
                    ("flash_01.png",),
                    FORGE_GOLD,
                    mini_r * 0.72,
                    mini_r * 1.15,
                    -delay,
                    0.16,
                    additive=True,
                    alpha_peak=225,
                    triggered=True,
                    sheet="hit_spark",
                )
            )
            self._add_ring(
                ShockRing(
                    sx,
                    sy,
                    4.0 * sc,
                    mini_r * 0.95,
                    FORGE_GOLD if is_dead else FORGE_AMBER,
                    2,
                    -delay,
                    0.26,
                    fill_alpha=50,
                )
            )

        if shell.splash_count >= 2 or shell.any_kill:
            self.trigger_shake(4.2 if shell.splash_count >= 3 else 3.1, 0.20)
        else:
            self.trigger_shake(2.1, 0.13)

    def _process_smart_cues(
        self,
        frame: Frame,
        board: Board,
        team: Team,
        metrics: GridMetrics,
        core_cell: Cell,
        positions: dict[int, tuple[float, float]],
        cells: dict[int, Cell],
        kinds: dict[int, int],
        sc: float,
        detour_steps: dict[int, int] | None,
        *,
        cur_tick: int,
        field: Field | None,
        gates: tuple[Cell, ...] | None,
        gate_names: tuple[str, ...] | None,
    ) -> None:
        """为真实 AI 行为绘制清晰直观的战术气泡、微喊话、协同虚线连线与相位残影。"""
        active_ids = set(positions.keys())
        if not active_ids:
            self._prev_waiting.clear()
            return
        waiting_now = set(frame.waiting) & active_ids
        released_ids = (self._prev_waiting - waiting_now) & active_ids
        before_steps = frame.before_steps or {}
        orders = [normalize_order(raw) for raw in team] if team else []
        newly_arrived = active_ids - self._seen_units

        # 0. 波次入场战略解读：弱口直插 / 多门夹击 / 错峰入场 / 先锋直冲（全难度满强度）
        entry_cue_fired = False
        if orders:
            used_gates = sorted({o.path[0] for o in orders if o.path})
            lead_by_gate: dict[Cell, int] = {}
            for uid in sorted(active_ids):
                if uid < len(orders) and orders[uid].path:
                    g = orders[uid].path[0]
                    if g not in lead_by_gate:
                        lead_by_gate[g] = uid

            if not self._weak_gate_evaluated and field is not None:
                self._weak_gate_evaluated = True
                all_gates = gates or field.terrain.spec.gates
                g_names = gate_names or field.terrain.spec.gate_names
                if len(all_gates) >= 2 and used_gates:
                    gate_exp: dict[Cell, float] = {}
                    for g in all_gates:
                        rt = field.find_route(g, 0.0)
                        if rt is not None:
                            gate_exp[g] = sum(field.risk.get(c, 0.0) for c in rt[:-1])
                    if len(gate_exp) >= 2:
                        max_exp = max(gate_exp.values())
                        chosen_exps = [(gate_exp[g], g) for g in used_gates if g in gate_exp]
                        if chosen_exps:
                            min_chosen_exp, weak_gate = min(chosen_exps, key=lambda item: item[0])
                            if max_exp - min_chosen_exp >= 0.8:
                                g_label = ""
                                if weak_gate in all_gates:
                                    gi = all_gates.index(weak_gate)
                                    if gi < len(g_names):
                                        g_label = g_names[gi]
                                self._weak_gate_info = (weak_gate, g_label)

            if not self._weak_gate_announced and self._weak_gate_info is not None:
                weak_gate, g_label = self._weak_gate_info
                if weak_gate in lead_by_gate:
                    self._weak_gate_announced = True
                    entry_cue_fired = True
                    w_uid = lead_by_gate[weak_gate]
                    wx, wy = positions[w_uid]
                    self._add_emote(
                        EmoteBubble(
                            wx,
                            wy - 24.0 * sc,
                            ("emote_alert.png",),
                            0.0,
                            0.64,
                            sc * 1.04,
                            bob_amp=3.4,
                            unit_id=w_uid,
                        )
                    )
                    self._add_ring(
                        ShockRing(wx, wy, 5.0 * sc, 28.0 * sc, GOLD, 2, 0.0, 0.32, fill_alpha=48)
                    )
                    self._add_ring(
                        ShockRing(wx, wy, 4.0 * sc, 20.0 * sc, CYAN, 1, 0.0, 0.24, fill_alpha=0)
                    )
                    self._add_bark(wx, wy - 28.0 * sc, "绕弱口!", GOLD, sc)
                    msg = f"避开重防，直插{g_label}弱口" if g_label else "避开重防，直插薄弱城门"
                    self.push_tactical_call(cur_tick, msg, GOLD)

            if not self._multi_gate_announced and len(used_gates) >= 2 and len(lead_by_gate) >= 2:
                self._multi_gate_announced = True
                entry_cue_fired = True
                active_leaders = [lead_by_gate[g] for g in used_gates if g in lead_by_gate]
                for idx_l, l_uid in enumerate(active_leaders[:3]):
                    lx, ly = positions[l_uid]
                    self._add_emote(
                        EmoteBubble(
                            lx,
                            ly - 24.0 * sc,
                            ("emote_bars.png",),
                            0.0,
                            0.62,
                            sc * 1.00,
                            bob_amp=3.0,
                            unit_id=l_uid,
                        )
                    )
                    self._add_ring(
                        ShockRing(lx, ly, 5.0 * sc, 24.0 * sc, CYAN, 2, 0.0, 0.28, fill_alpha=42)
                    )
                    if idx_l == 0:
                        self._add_bark(lx, ly - 28.0 * sc, "多门夹击!", CYAN, sc)
                for u0, u1 in zip(active_leaders, active_leaders[1:]):
                    p0, p1 = positions[u0], positions[u1]
                    if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > 14.0 * sc:
                        self._add_rally_link(RallyLink(p0[0], p0[1], p1[0], p1[1], GOLD, 0.0, 0.56))
                self.push_tactical_call(cur_tick, f"{len(used_gates)}路多门分兵夹击防线", CYAN)

            for uid in sorted(newly_arrived):
                if uid < len(orders) and orders[uid].delay > 0 and orders[uid].path:
                    batch_key = (orders[uid].path[0], orders[uid].delay)
                    if batch_key in self._delayed_batches_shown:
                        continue
                    self._delayed_batches_shown.add(batch_key)
                    entry_cue_fired = True
                    dx_s, dy_s = positions[uid]
                    self._add_emote(
                        EmoteBubble(
                            dx_s,
                            dy_s - 24.0 * sc,
                            ("emote_exclamation.png",),
                            0.0,
                            0.58,
                            sc * 1.02,
                            bob_amp=3.6,
                            unit_id=uid,
                        )
                    )
                    self._add_ring(
                        ShockRing(
                            dx_s, dy_s, 5.0 * sc, 26.0 * sc, ORANGE, 2, 0.0, 0.30, fill_alpha=54
                        )
                    )
                    self._add_bark(dx_s, dy_s - 28.0 * sc, "错峰!", ORANGE, sc)
                    self.push_tactical_call(cur_tick, "错峰延迟入场，规避炮火溅射", ORANGE)

        if not self._wave_entry_announced:
            self._wave_entry_announced = True
            if not entry_cue_fired:
                lead_uid = min(active_ids)
                if lead_uid not in waiting_now:
                    lx, ly = positions[lead_uid]
                    lk = kinds.get(lead_uid, 0)
                    bark = "强突!" if lk == 1 else ("奇袭!" if lk == 2 else "直冲!")
                    self._add_emote(
                        EmoteBubble(
                            lx,
                            ly - 23.0 * sc,
                            ("emote_exclamation.png",),
                            0.0,
                            0.54,
                            sc * 1.00,
                            bob_amp=3.4,
                            unit_id=lead_uid,
                        )
                    )
                    self._add_ring(
                        ShockRing(lx, ly, 4.0 * sc, 24.0 * sc, ORANGE, 2, 0.0, 0.28, fill_alpha=46)
                    )
                    self._add_bark(lx, ly - 26.0 * sc, bark, ORANGE, sc)
                    self.push_tactical_call(cur_tick, "先头部队集结完毕，发起突击", ORANGE)

        rally_by_uid: dict[int, int] = {}
        group_all: dict[int, list[tuple[int, int, bool]]] = {}
        if orders:
            for uid in active_ids:
                if uid < len(orders):
                    r_id = orders[uid].rally
                    if r_id > 0:
                        rally_by_uid[uid] = r_id
                        group_all.setdefault(r_id, []).append(
                            (uid, kinds.get(uid, 0), uid in waiting_now)
                        )

        shown_wait_cells: set[Cell] = set()
        link_count = 0
        linked_pairs: set[tuple[int, int]] = set()
        conditional = {uid for uid, _ in frame.signals}
        for uid in sorted(waiting_now - conditional):
            ticks = self._wait_ticks.get(uid, 0) + 1
            self._wait_ticks[uid] = ticks
            cell = cells[uid]
            wx, wy = positions[uid]
            if cell not in shown_wait_cells:
                shown_wait_cells.add(cell)
                if ticks == 1:
                    self._add_emote(
                        EmoteBubble(
                            wx,
                            wy - 22.0 * sc,
                            ("emote_question.png",),
                            0.0,
                            0.50,
                            sc,
                            bob_amp=2.8,
                            unit_id=uid,
                        )
                    )
                else:
                    self._add_emote(
                        EmoteBubble(
                            wx,
                            wy - 22.0 * sc,
                            ("emote_dots1.png", "emote_dots2.png", "emote_dots3.png"),
                            0.0,
                            0.48,
                            sc,
                            bob_amp=2.2,
                            fps=6.5,
                            unit_id=uid,
                        )
                    )
            r_group = rally_by_uid.get(uid, 0)
            if r_group > 0:
                mates = group_all.get(r_group, ())
                if r_group not in self._rally_bark_groups:
                    self._rally_bark_groups.add(r_group)
                    has_heavy = any(k == 1 for _, k, _ in mates)
                    self._add_bark(
                        wx,
                        wy - 28.0 * sc,
                        "等重甲" if has_heavy else "等集结",
                        CYAN,
                        sc,
                    )
                    self.push_tactical_call(
                        cur_tick,
                        "射程外集结，等待重甲同步冲锋" if has_heavy else "射程外集结，等待同步冲锋",
                        CYAN,
                    )
                if link_count < 8 and mates:
                    candidates = [
                        (m_uid, m_kind, m_wait)
                        for m_uid, m_kind, m_wait in mates
                        if m_uid != uid
                        and math.hypot(positions[m_uid][0] - wx, positions[m_uid][1] - wy)
                        > 10.0 * sc
                    ]
                    candidates.sort(
                        key=lambda item: (
                            1 if item[2] else 0,
                            0 if item[1] == 1 else 1,
                            item[0],
                        )
                    )
                    if candidates:
                        target_uid = candidates[0][0]
                        pair = (min(uid, target_uid), max(uid, target_uid))
                        if pair not in linked_pairs:
                            linked_pairs.add(pair)
                            mx, my = positions[target_uid]
                            self._add_rally_link(RallyLink(wx, wy, mx, my, CYAN, 0.0, 0.46))
                            link_count += 1
                    elif ticks % 2 == 1:
                        self._add_ring(
                            ShockRing(
                                wx, wy, 7.0 * sc, 23.0 * sc, CYAN, 2, 0.0, 0.34, fill_alpha=32
                            )
                        )

        for uid in list(self._wait_ticks):
            if uid not in waiting_now:
                del self._wait_ticks[uid]

        released_cells: set[Cell] = set()
        release_barked = False
        for uid in sorted(released_ids - conditional):
            cell = cells[uid]
            if cell in released_cells:
                continue
            released_cells.add(cell)
            rx, ry = positions[uid]
            self._add_emote(
                EmoteBubble(
                    rx,
                    ry - 24.0 * sc,
                    ("emote_exclamation.png", "emote_exclamations.png"),
                    0.0,
                    0.58,
                    sc * 1.06,
                    bob_amp=4.0,
                    fps=7.5,
                    unit_id=uid,
                )
            )
            self._add_ring(
                ShockRing(rx, ry, 5.0 * sc, 30.0 * sc, GOLD, 2, 0.0, 0.30, fill_alpha=56)
            )
            if not release_barked:
                release_barked = True
                self._add_bark(rx, ry - 28.0 * sc, "同步冲!", GOLD, sc)
                self.push_tactical_call(cur_tick, "集结完毕，全队同步强冲!", GOLD)

        self._prev_waiting = waiting_now

        if cur_tick - self._last_escort_tick >= 2:
            heavies = [u for u in sorted(active_ids) if kinds.get(u) == 1 and u not in waiting_now]
            fasts = [u for u in sorted(active_ids) if kinds.get(u) != 1 and u not in waiting_now]
            escort_links = 0
            for h_uid in heavies:
                if escort_links >= 3:
                    break
                hc = cells[h_uid]
                hx, hy = positions[h_uid]
                best_f: int | None = None
                best_d = 999
                for f_uid in fasts:
                    fc = cells[f_uid]
                    md = abs(hc[0] - fc[0]) + abs(hc[1] - fc[1])
                    if md <= 4 and md < best_d:
                        fx, fy = positions[f_uid]
                        if math.hypot(fx - hx, fy - hy) > 12.0 * sc:
                            best_d = md
                            best_f = f_uid
                if best_f is not None:
                    pair = (min(h_uid, best_f), max(h_uid, best_f))
                    if pair not in linked_pairs:
                        linked_pairs.add(pair)
                        fx, fy = positions[best_f]
                        self._add_rally_link(RallyLink(fx, fy, hx, hy, GOLD, 0.0, 0.42))
                        escort_links += 1
                        if not self._escort_bark_shown:
                            self._escort_bark_shown = True
                            self._add_emote(
                                EmoteBubble(
                                    fx,
                                    fy - 22.0 * sc,
                                    ("emote_bars.png",),
                                    0.0,
                                    0.54,
                                    sc * 0.96,
                                    bob_amp=2.6,
                                    unit_id=best_f,
                                )
                            )
                            self._add_bark(hx, hy - 26.0 * sc, "护航!", GOLD, sc)
                            self.push_tactical_call(cur_tick, "重甲前排掩护，快兵编队推进", GOLD)
            if escort_links > 0:
                self._last_escort_tick = cur_tick

        if detour_steps:
            detour_emitted = 0
            for uid in sorted(active_ids):
                if detour_emitted >= 3:
                    break
                if uid in self._detour_shown or uid in waiting_now or uid in released_ids:
                    continue
                target_step = detour_steps.get(uid)
                if target_step is None:
                    continue
                cur_step = before_steps.get(uid)
                order = orders[uid] if uid < len(orders) else None
                if cur_step is None and order is not None:
                    try:
                        cur_step = order.path.index(cells[uid])
                    except ValueError:
                        cur_step = None
                if cur_step is None:
                    continue
                after_step: int | None = None
                if order is not None and uid in frame.after:
                    after_step = len(order.path) - 1 - frame.after[uid][2]
                hit_window = (target_step <= cur_step <= target_step + 2) or (
                    after_step is not None and cur_step < target_step <= after_step
                )
                if not hit_window:
                    continue
                self._detour_shown.add(uid)
                dx_p, dy_p = positions[uid]
                self._add_emote(
                    EmoteBubble(
                        dx_p,
                        dy_p - 24.0 * sc,
                        ("emote_idea.png",),
                        0.0,
                        0.66,
                        sc * 1.04,
                        bob_amp=3.6,
                        unit_id=uid,
                    )
                )
                self._add_ring(
                    ShockRing(dx_p, dy_p, 4.0 * sc, 25.0 * sc, CYAN, 2, 0.0, 0.28, fill_alpha=44)
                )
                cell = cells[uid]
                if cell not in self._detour_bark_cells:
                    self._detour_bark_cells.add(cell)
                    self._add_bark(dx_p, dy_p - 28.0 * sc, "绕火!", CYAN, sc)
                self.push_tactical_call(cur_tick, "识破火力网，主动绕火规避", CYAN)
                detour_emitted += 1

        for uid in sorted(active_ids):
            if kinds.get(uid) != 2:
                continue
            order = orders[uid] if uid < len(orders) else None
            s0 = before_steps.get(uid)
            if s0 is None and order is not None:
                try:
                    s0 = order.path.index(cells[uid])
                except ValueError:
                    s0 = None
            s1: int | None = s0
            if order is not None and uid in frame.after:
                s1 = len(order.path) - 1 - frame.after[uid][2]

            if order is not None and s0 is not None and s1 is not None and s1 >= s0:
                traversed = order.path[s0 : min(len(order.path), s1 + 1)]
            else:
                traversed = (cells[uid],)
            for c_step in traversed:
                if board.get(c_step) != 3:
                    continue
                key = (uid, c_step)
                if key in self._phased_cells:
                    continue
                self._phased_cells.add(key)
                px_i, py_i = center(c_step, metrics)
                px, py = float(px_i), float(py_i)
                self._add_afterimage(Afterimage(px, py, 2, 16.0 * sc, VIOLET, 0.0, 0.40))
                self._add_sprite_burst(
                    SpriteBurst(
                        px,
                        py,
                        ("twirl_02.png",),
                        None,
                        34.0 * sc,
                        56.0 * sc,
                        0.0,
                        0.40,
                        alpha_peak=235,
                        sheet="portal_shadow",
                    )
                )
                self._add_sprite_burst(
                    SpriteBurst(
                        px,
                        py,
                        ("magic_05.png",),
                        ARCANE_VIOLET,
                        20.0 * sc,
                        42.0 * sc,
                        0.0,
                        0.28,
                        additive=True,
                        alpha_peak=205,
                        sheet="hit_spark",
                    )
                )
                ux_p, uy_p = positions[uid]
                if cells[uid] not in shown_wait_cells:
                    self._add_emote(
                        EmoteBubble(
                            ux_p,
                            uy_p - 23.0 * sc,
                            ("emote_swirl.png",),
                            0.0,
                            0.54,
                            sc * 0.96,
                            bob_amp=2.6,
                            unit_id=uid,
                        )
                    )
                self._add_bark(px, py - 24.0 * sc, "穿障!", ARCANE_VIOLET, sc)
                self.push_tactical_call(cur_tick, "幽影相位穿障奇袭防线", ARCANE_VIOLET)

            if (
                order is not None
                and s0 is not None
                and s1 is not None
                and s1 - s0 >= 2
                and uid not in waiting_now
                and s0 + 1 < len(order.path)
            ):
                mid_x, mid_y = center(order.path[s0 + 1], metrics)
                self._add_afterimage(
                    Afterimage(float(mid_x), float(mid_y), 2, 13.0 * sc, ARCANE_VIOLET, 0.0, 0.28)
                )

        converge_by_gate: dict[Cell, int] = {}
        for uid in sorted(active_ids):
            if uid in waiting_now:
                continue
            left: int | None = None
            if uid in frame.after:
                left = frame.after[uid][2]
            elif uid < len(orders) and orders[uid].path:
                cur_s = before_steps.get(uid)
                if cur_s is not None:
                    left = len(orders[uid].path) - 1 - cur_s
            if left is None:
                c = cells[uid]
                left = abs(c[0] - core_cell[0]) + abs(c[1] - core_cell[1])
            if 0 < left <= 7 and uid < len(orders) and orders[uid].path:
                g0 = orders[uid].path[0]
                if g0 not in converge_by_gate:
                    converge_by_gate[g0] = uid
            if uid in self._near_core_shown:
                continue
            if 0 < left <= 4:
                self._near_core_shown.add(uid)
                nx, ny = positions[uid]
                uk = kinds.get(uid, 0)
                em_icon = "emote_faceAngry.png" if uk == 1 else "emote_exclamations.png"
                self._add_emote(
                    EmoteBubble(
                        nx,
                        ny - 24.0 * sc,
                        (em_icon,),
                        0.0,
                        0.60,
                        sc * 1.04,
                        bob_amp=3.8,
                        unit_id=uid,
                    )
                )
                self._add_ring(
                    ShockRing(nx, ny, 5.0 * sc, 28.0 * sc, RED, 2, 0.0, 0.32, fill_alpha=54)
                )
                if cur_tick - self._last_near_core_bark_tick >= 3:
                    self._last_near_core_bark_tick = cur_tick
                    self._add_bark(nx, ny - 28.0 * sc, "压核!", RED, sc)
                    self.push_tactical_call(cur_tick, "敌军逼近炉心，全速压核!", RED)

        if not self._pincer_converge_shown and len(converge_by_gate) >= 2:
            self._pincer_converge_shown = True
            c_uids = list(converge_by_gate.values())
            for u0, u1 in zip(c_uids, c_uids[1:]):
                p0, p1 = positions[u0], positions[u1]
                if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > 14.0 * sc:
                    self._add_rally_link(RallyLink(p0[0], p0[1], p1[0], p1[1], GOLD, 0.0, 0.54))
            fx, fy = positions[c_uids[0]]
            self._add_bark(fx, fy - 28.0 * sc, "合围!", GOLD, sc)
            self.push_tactical_call(cur_tick, "多路部队合围逼近炉心!", GOLD)

        self._seen_units |= active_ids

    def _trigger_wave_clear_fx(self, core_cell: Cell, metrics: GridMetrics) -> None:
        """守波成功全歼敌军时，在炉心与周边释放青金胜利脉冲、星标气泡与熔金传送火环。"""
        sc = metrics.scale
        cx, cy = center(core_cell, metrics)
        self._add_ring(
            ShockRing(float(cx), float(cy), 8.0 * sc, 94.0 * sc, TEAL, 3, 0.0, 0.48, fill_alpha=68)
        )
        self._add_ring(
            ShockRing(
                float(cx), float(cy), 6.0 * sc, 66.0 * sc, FORGE_GOLD, 3, -0.06, 0.42, fill_alpha=40
            )
        )
        self._add_emote(
            EmoteBubble(
                float(cx),
                float(cy) - 26.0 * sc,
                ("emote_star.png",),
                0.0,
                0.68,
                sc * 1.10,
                bob_amp=3.8,
            )
        )
        min_x, max_x, min_y, max_y = self._board_bounds
        offsets = ((-58.0, -34.0, FORGE_GOLD), (42.0, -48.0, ELECTRIC_BLUE), (-18.0, 38.0, TEAL))
        for idx, (ox, oy, col) in enumerate(offsets):
            delay = 0.05 + 0.09 * idx
            fx_x = max(min_x + 12.0, min(max_x, float(cx) + ox * sc))
            fx_y = max(min_y + 12.0, min(max_y, float(cy) + oy * sc))
            self._add_sprite_burst(
                SpriteBurst(
                    fx_x,
                    fx_y,
                    ("star_08.png",),
                    col,
                    22.0 * sc,
                    58.0 * sc,
                    -delay,
                    0.42,
                    additive=True,
                    alpha_peak=245,
                    triggered=False,
                    on_trigger_sparks=col,
                    on_trigger_scale=sc * 0.95,
                    sheet="hit_spark" if idx != 0 else "portal_ember",
                )
            )

    def on_tick(
        self,
        frame: Frame,
        board: Board,
        team: Team,
        metrics: GridMetrics,
        core_cell: Cell,
        *,
        detour_steps: dict[int, int] | None = None,
        is_final_wave_tick: bool = False,
        wave_survived: bool = False,
        tick: int | None = None,
        field: Field | None = None,
        gates: tuple[Cell, ...] | None = None,
        gate_names: tuple[str, ...] | None = None,
        difficulty: str = "standard",
        ai_mode: str = "tactical",
    ) -> None:
        """在进入新逻辑拍时解析所有智能体战术状态、开火、受击、击杀与突破事件。"""
        _ = (difficulty, ai_mode)
        cur_tick = self._tick_counter if tick is None else tick
        self._tick_counter = cur_tick + 1
        self._tick_bark_count = 0

        sc = metrics.scale
        grid_span = (
            float(metrics.size * metrics.cell)
            if hasattr(metrics, "size") and hasattr(metrics, "cell")
            else float(getattr(metrics, "span", 512))
        )
        # 为 pass 16×16 北门上方的城垛留出舒适浮字空域，同时严禁溢出右侧 HUD 面板
        self._board_bounds = (
            max(58.0, float(metrics.x) - 24.0),
            min(700.0, float(metrics.x) + grid_span + 16.0),
            max(94.0, float(metrics.y) - 48.0),
            min(754.0, float(metrics.y) + grid_span + 12.0),
        )

        positions: dict[int, tuple[float, float]] = {}
        cells: dict[int, Cell] = {}
        kinds: dict[int, int] = {}
        for uid, ukind, cell, _ in frame.before:
            cx, cy = center(cell, metrics)
            positions[uid] = (float(cx), float(cy))
            cells[uid] = cell
            kinds[uid] = ukind

        self._process_smart_cues(
            frame,
            board,
            team,
            metrics,
            core_cell,
            positions,
            cells,
            kinds,
            sc,
            detour_steps,
            cur_tick=cur_tick,
            field=field,
            gates=gates,
            gate_names=gate_names,
        )

        mortar_groups: dict[Cell, list[tuple[int, int, bool]]] = {}
        shadow_kills: list[tuple[float, float]] = []
        firing_towers: set[Cell] = set()
        fire_points: list[tuple[float, float]] = []
        for pos, uid, hit, dead in frame.shots:
            if pos not in board or uid not in positions:
                continue
            firing_towers.add(pos)
            tkind = board[pos]
            if tkind == 2:
                mortar_groups.setdefault(pos, []).append((uid, hit, dead))
                continue

            sx, sy = center(pos, metrics)
            tx, ty = positions[uid]
            fire_points.append((tx, ty))
            ukind = kinds.get(uid, 0)
            dx, dy = tx - sx, ty - sy
            ang = math.atan2(dy, dx) if (dx or dy) else 0.0
            dist_px = max(1.0, math.hypot(dx, dy))
            ux, uy = dx / dist_px, dy / dist_px
            kick = (3.8 if tkind == 0 else 7.0) * sc * (0.55 if ukind == 1 else 1.0)
            self._hit_knockbacks[uid] = [ux * kick, uy * kick, 0.0, 0.13]

            if tkind == 0:
                muzzle_x = sx + ux * 12.0 * sc
                muzzle_y = sy + uy * 12.0 * sc
                perp_x, perp_y = -uy, ux
                self._aim_angles[pos] = ang
                self._muzzle_flashes[pos] = [0.0, 0.28]
                self._recoils[pos] = [-ux * 3.8 * sc, -uy * 3.8 * sc, 0.0, 0.12]
                salvo_delays = (0.0, 0.06, 0.125, 0.19, 0.26)
                for r_idx, delay in enumerate(salvo_delays):
                    lat_m = ((r_idx % 2) * 2 - 1) * 2.1 * sc
                    lat_t = self._rng.uniform(-6.5, 6.5) * sc
                    bx0 = muzzle_x + perp_x * lat_m
                    by0 = muzzle_y + perp_y * lat_m
                    bx1 = tx + perp_x * lat_t
                    by1 = ty + perp_y * lat_t
                    col_tr = FORGE_GOLD if r_idx % 2 == 0 else FORGE_AMBER
                    self._add_beam(
                        TracerBeam(
                            bx0,
                            by0,
                            bx1,
                            by1,
                            col_tr,
                            BONE_WHITE,
                            (3.2 if r_idx % 2 == 0 else 2.7) * sc,
                            -delay,
                            0.11,
                            "mg",
                        )
                    )
                    if r_idx in (0, 2, 4):
                        self._add_sprite_burst(
                            SpriteBurst(
                                muzzle_x + ux * 6.0 * sc,
                                muzzle_y + uy * 6.0 * sc,
                                ("muzzle_02.png",),
                                col_tr,
                                18.0 * sc,
                                28.0 * sc,
                                -delay,
                                0.11,
                                additive=True,
                                alpha_peak=240,
                                sheet="hit_spark",
                            )
                        )
                    if r_idx < 4:
                        eject_side = 1.0 if (pos[0] + pos[1]) % 2 == 0 else -1.0
                        ex_vx = (
                            perp_x * eject_side * self._rng.uniform(42.0, 78.0)
                            - ux * self._rng.uniform(14.0, 34.0)
                        ) * sc
                        ex_vy = (
                            perp_y * eject_side * self._rng.uniform(12.0, 28.0)
                            - self._rng.uniform(62.0, 98.0)
                        ) * sc
                        self._add_casing(
                            ShellCasing(
                                x=sx + ux * 4.0 * sc,
                                y=sy + uy * 4.0 * sc,
                                vx=ex_vx,
                                vy=ex_vy,
                                floor_y=sy + self._rng.uniform(10.0, 16.0) * sc,
                                angle=self._rng.uniform(0.0, math.tau),
                                spin=self._rng.uniform(-18.0, 18.0),
                                age=-delay,
                                duration=self._rng.uniform(0.46, 0.58),
                                scale=sc,
                            )
                        )
                    self._spawn_burst(
                        bx1,
                        by1,
                        2,
                        col_tr,
                        speed_min=75.0 * sc,
                        speed_max=175.0 * sc,
                        size_min=2.0 * sc,
                        size_max=3.8 * sc,
                        duration=0.17,
                        shape="taper",
                        angle_center=ang + math.pi,
                        spread=1.8,
                        delay=delay + 0.03,
                    )
                self._add_ring(
                    ShockRing(
                        muzzle_x,
                        muzzle_y,
                        2.0 * sc,
                        12.0 * sc,
                        FORGE_GOLD,
                        2,
                        0.0,
                        0.10,
                        fill_alpha=125,
                    )
                )
            elif tkind == 1:
                muzzle_x = sx + ux * 13.0 * sc
                muzzle_y = sy + uy * 13.0 * sc
                self._aim_angles[pos] = ang
                self._muzzle_flashes[pos] = [0.0, 0.18]
                self._recoils[pos] = [-ux * 6.0 * sc, -uy * 6.0 * sc, 0.0, 0.16]
                self._add_beam(
                    TracerBeam(
                        muzzle_x,
                        muzzle_y,
                        tx,
                        ty,
                        IRON_CRIMSON if ukind == 1 else ELECTRIC_BLUE,
                        BONE_WHITE,
                        1.6 * sc,
                        0.0,
                        0.06,
                        "laser",
                    )
                )
                self._add_beam(
                    TracerBeam(
                        muzzle_x,
                        muzzle_y,
                        tx + ux * 14.0 * sc,
                        ty + uy * 14.0 * sc,
                        ELECTRIC_BLUE,
                        BONE_WHITE,
                        6.4 * sc,
                        -0.04,
                        0.30,
                        "sniper",
                    )
                )
                plasma_steps = max(4, min(7, int(dist_px / max(18.0, 32.0 * sc))))
                for p_i in range(1, plasma_steps):
                    frac = p_i / plasma_steps
                    self._add_dust(
                        DustPuff(
                            x=muzzle_x + (tx - muzzle_x) * frac + self._rng.uniform(-2.5, 2.5) * sc,
                            y=muzzle_y + (ty - muzzle_y) * frac + self._rng.uniform(-2.5, 2.5) * sc,
                            vx=self._rng.uniform(-10.0, 10.0) * sc,
                            vy=self._rng.uniform(-20.0, -8.0) * sc,
                            r0=2.8 * sc,
                            r1=8.5 * sc,
                            color="#7de8ff",
                            alpha_peak=128,
                            age=-0.04,
                            duration=self._rng.uniform(0.36, 0.48),
                            layer="over",
                        )
                    )
                self._add_sprite_burst(
                    SpriteBurst(
                        tx,
                        ty,
                        ("crosshair_lock.png",),
                        ELECTRIC_BLUE if ukind != 1 else FORGE_GOLD,
                        44.0 * sc,
                        22.0 * sc,
                        0.0,
                        0.24,
                        additive=True,
                        rotate_deg=0.0,
                        spin_deg=90.0,
                        alpha_peak=225,
                    )
                )
                if ukind == 1 or dead:
                    self._add_sprite_burst(
                        SpriteBurst(
                            tx,
                            ty,
                            ("star_07.png",),
                            FORGE_GOLD if ukind == 1 else ELECTRIC_BLUE,
                            24.0 * sc,
                            46.0 * sc,
                            -0.03,
                            0.24,
                            additive=True,
                            alpha_peak=245,
                            sheet="hit_spark",
                        )
                    )
                    self._add_sprite_burst(
                        SpriteBurst(
                            tx,
                            ty,
                            ("spark_06.png",),
                            ELECTRIC_BLUE,
                            38.0 * sc,
                            62.0 * sc,
                            -0.03,
                            0.30,
                            alpha_peak=240,
                            sheet="lightning_arc",
                            anchor_bottom=True,
                            flip_x=bool(uid % 2),
                        )
                    )
                    self._stamp_scar(tx, ty, 12.0 * sc, kind="sniper")
                    self.trigger_shake(2.4, 0.12)
                self._add_sprite_burst(
                    SpriteBurst(
                        muzzle_x + ux * 8.0 * sc,
                        muzzle_y + uy * 8.0 * sc,
                        ("muzzle_02.png",),
                        ELECTRIC_BLUE,
                        24.0 * sc,
                        36.0 * sc,
                        -0.03,
                        0.15,
                        additive=True,
                        alpha_peak=245,
                        sheet="hit_spark",
                    )
                )
                self._add_ring(
                    ShockRing(
                        muzzle_x,
                        muzzle_y,
                        3.0 * sc,
                        18.0 * sc,
                        ELECTRIC_BLUE,
                        2,
                        -0.03,
                        0.15,
                        fill_alpha=85,
                    )
                )
                self._add_ring(
                    ShockRing(
                        tx, ty, 3.0 * sc, 24.0 * sc, BONE_WHITE, 2, -0.03, 0.20, fill_alpha=95
                    )
                )
                self._spawn_burst(
                    tx,
                    ty,
                    14,
                    ELECTRIC_BLUE,
                    speed_min=150.0 * sc,
                    speed_max=320.0 * sc,
                    size_min=2.6 * sc,
                    size_max=5.0 * sc,
                    duration=0.28,
                    shape="taper",
                    angle_center=ang,
                    spread=0.62,
                    delay=0.04,
                )
                if ukind == 1:
                    self._spawn_burst(
                        tx,
                        ty,
                        6,
                        "#d6eeff",
                        speed_min=95.0 * sc,
                        speed_max=205.0 * sc,
                        size_min=2.6 * sc,
                        size_max=4.4 * sc,
                        duration=0.45,
                        shape="chunk",
                        angle_center=ang + math.pi * 0.15,
                        spread=2.2,
                        drag=1.1,
                        gravity=380.0 * sc,
                        bounce_y=ty + 14.0 * sc,
                        delay=0.04,
                    )

            if self._apply_hit_and_death_vfx(
                uid, ukind, tkind, tx, ty, ang, dead, sc, cur_tick=cur_tick
            ):
                shadow_kills.append((tx, ty))

        for pos, hits in mortar_groups.items():
            sx, sy = center(pos, metrics)
            primary_uid = hits[0][0]
            tx, ty = positions[primary_uid]
            dx, dy = tx - sx, ty - sy
            ang = math.atan2(dy, dx) if (dx or dy) else 0.0
            dist_px = max(1.0, math.hypot(dx, dy))
            ux, uy = dx / dist_px, dy / dist_px
            self._aim_angles[pos] = ang
            self._muzzle_flashes[pos] = [0.0, 0.15]
            self._recoils[pos] = [-ux * 4.8 * sc, -uy * 4.8 * sc, 0.0, 0.16]
            self._add_sprite_burst(
                SpriteBurst(
                    sx + ux * 10.0 * sc,
                    sy + uy * 10.0 * sc,
                    ("muzzle_02.png",),
                    FORGE_AMBER,
                    22.0 * sc,
                    36.0 * sc,
                    0.0,
                    0.15,
                    additive=True,
                    alpha_peak=235,
                    sheet="hit_spark",
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    sx + ux * 4.0 * sc,
                    sy + uy * 4.0 * sc,
                    ("smoke_04.png",),
                    ASH_LIGHT,
                    16.0 * sc,
                    32.0 * sc,
                    0.0,
                    0.34,
                    vy=-20.0 * sc,
                    alpha_peak=145,
                    sheet="smoke_puff",
                )
            )
            self._add_ring(
                ShockRing(sx, sy, 3.0 * sc, 15.0 * sc, FORGE_AMBER, 2, 0.0, 0.13, fill_alpha=110)
            )
            kill_cnt = sum(1 for _, _, dead in hits if dead)
            any_kill = kill_cnt > 0
            splash_pts = tuple(
                (positions[uid][0], positions[uid][1], dead)
                for uid, _, dead in hits[1:]
                if uid in positions
            )
            shell = MortarShell(
                x0=float(sx),
                y0=float(sy),
                x1=tx,
                y1=ty,
                arc_h=max(24.0, min(62.0, dist_px * 0.28)),
                age=0.0,
                duration=0.14,
                scale=sc,
                splash_count=len(hits),
                any_kill=any_kill,
                splash_points=splash_pts,
            )
            if len(self.shells) >= MAX_SHELLS:
                self.shells.pop(0)
            self.shells.append(shell)
            if kill_cnt >= 2:
                tag = (
                    "双杀!"
                    if kill_cnt == 2
                    else ("三杀!" if kill_cnt == 3 else f"轰杀×{kill_cnt}!")
                )
                self._add_popup(
                    ImpactPopup(
                        tx,
                        ty - 50.0 * sc,
                        tag,
                        FORGE_GOLD,
                        max(14, round(16 * sc)),
                        0.0,
                        0.68,
                        rise=28.0,
                        slot_kind="banner",
                    )
                )
            for uid, _, dead in hits:
                if uid in positions:
                    ux_t, uy_t = positions[uid]
                    fire_points.append((ux_t, uy_t))
                    kick_m = 6.0 * sc * (0.55 if kinds.get(uid, 0) == 1 else 1.0)
                    self._hit_knockbacks[uid] = [ux * kick_m, uy * kick_m, 0.0, 0.14]
                    if self._apply_hit_and_death_vfx(
                        uid, kinds.get(uid, 0), 2, ux_t, uy_t, ang, dead, sc, cur_tick=cur_tick
                    ):
                        shadow_kills.append((ux_t, uy_t))

        if len(frame.shots) >= 2 and fire_points:
            for fx, fy in fire_points[:2]:
                self._add_dust(
                    DustPuff(
                        x=fx + self._rng.uniform(-14.0, 14.0) * sc,
                        y=fy + self._rng.uniform(-10.0, 10.0) * sc,
                        vx=self._rng.uniform(6.0, 22.0) * sc,
                        vy=self._rng.uniform(-24.0, -10.0) * sc,
                        r0=11.0 * sc,
                        r1=28.0 * sc,
                        color=ASH_MID if self._rng.random() < 0.5 else ASH_LIGHT,
                        alpha_peak=58,
                        age=0.0,
                        duration=self._rng.uniform(0.52, 0.68),
                        layer="over",
                    )
                )
            hx, hy = fire_points[0]
            for _ in range(3):
                self._add_spark(
                    Spark(
                        x=hx + self._rng.uniform(-20.0, 20.0) * sc,
                        y=hy + self._rng.uniform(-14.0, 14.0) * sc,
                        vx=self._rng.uniform(-18.0, 24.0) * sc,
                        vy=self._rng.uniform(-62.0, -30.0) * sc,
                        color=FORGE_GOLD if self._rng.random() < 0.5 else FORGE_AMBER,
                        size=self._rng.uniform(1.8, 3.0) * sc,
                        age=0.0,
                        duration=self._rng.uniform(0.42, 0.58),
                        shape="dot",
                        drag=1.2,
                    )
                )
        if len(firing_towers) >= 2:
            self.trigger_shake(min(2.5, 0.8 + 0.45 * len(firing_towers)), 0.11)

        if shadow_kills:
            avg_x = sum(p[0] for p in shadow_kills) / len(shadow_kills)
            avg_y = sum(p[1] for p in shadow_kills) / len(shadow_kills)
            tag = "影破!" if len(shadow_kills) == 1 else f"影破×{len(shadow_kills)}!"
            self._add_popup(
                ImpactPopup(
                    avg_x,
                    avg_y - 46.0 * sc,
                    tag,
                    ARCANE_VIOLET,
                    max(13, round(15 * sc)),
                    0.0,
                    0.62,
                    rise=24.0,
                    slot_kind="banner",
                )
            )

        total_kills_tick = sum(1 for _, _, _, dead in frame.shots if dead)
        mortar_multikill = any(
            sum(1 for _, _, dead in hits if dead) >= 2 for hits in mortar_groups.values()
        )
        shadow_multikill = len(shadow_kills) >= 2
        if total_kills_tick > 0:
            self._streak_count += total_kills_tick
            self._streak_timer = 0.65
            if (
                not mortar_multikill
                and not shadow_multikill
                and (total_kills_tick >= 2 or self._streak_count >= 4)
            ):
                last_dead_pos = next(
                    (
                        positions[uid]
                        for _, uid, _, dead in reversed(frame.shots)
                        if dead and uid in positions
                    ),
                    None,
                )
                if last_dead_pos is not None:
                    kx, ky = last_dead_pos
                    tag = (
                        "双杀!"
                        if total_kills_tick == 2 and self._streak_count < 4
                        else f"连破×{max(total_kills_tick, self._streak_count)}!"
                    )
                    self._add_ring(
                        ShockRing(
                            kx, ky, 6.0 * sc, 34.0 * sc, FORGE_GOLD, 2, 0.0, 0.28, fill_alpha=60
                        )
                    )
                    self._add_popup(
                        ImpactPopup(
                            kx,
                            ky - 48.0 * sc,
                            tag,
                            FORGE_GOLD,
                            max(14, round(15 * sc)),
                            0.0,
                            0.62,
                            rise=26.0,
                            slot_kind="banner",
                        )
                    )
                    self.trigger_shake(2.4, 0.13)

        if frame.events:
            cx, cy = center(core_cell, metrics)
            total_dmg = sum(val for _, val in frame.events)
            self._stamp_scar(float(cx), float(cy), 24.0 * sc, kind="breach")
            self._add_sprite_burst(
                SpriteBurst(
                    float(cx),
                    float(cy),
                    ("flash_00.png",),
                    None,
                    48.0 * sc,
                    84.0 * sc,
                    0.0,
                    0.48,
                    alpha_peak=240,
                    sheet="demon_burst",
                )
            )
            self._add_ring(
                ShockRing(
                    float(cx), float(cy), 8.0 * sc, 72.0 * sc, RED, 3, 0.0, 0.42, fill_alpha=95
                )
            )
            self._add_ring(
                ShockRing(
                    float(cx),
                    float(cy),
                    14.0 * sc,
                    108.0 * sc,
                    FORGE_EMBER,
                    2,
                    0.0,
                    0.50,
                    fill_alpha=0,
                )
            )
            self._spawn_burst(
                float(cx),
                float(cy),
                16,
                RED,
                speed_min=90.0 * sc,
                speed_max=245.0 * sc,
                size_min=2.8 * sc,
                size_max=5.2 * sc,
                duration=0.38,
                shape="taper",
                drag=2.8,
            )
            self._add_popup(
                ImpactPopup(
                    float(cx) - 8.0 * sc,
                    float(cy) - 44.0 * sc,
                    f"-{total_dmg} 核心",
                    RED,
                    max(16, round(19 * sc)),
                    0.0,
                    0.78,
                    rise=30.0,
                    slot_kind="banner",
                )
            )
            self.trigger_shake(6.2, 0.34)
            self.trigger_vignette(112.0, 0.44)

        if is_final_wave_tick and wave_survived and not frame.events:
            self._trigger_wave_clear_fx(core_cell, metrics)

    def _apply_hit_and_death_vfx(
        self,
        uid: int,
        ukind: int,
        tkind: int,
        tx: float,
        ty: float,
        ang: float,
        dead: bool,
        sc: float,
        *,
        cur_tick: int = 0,
    ) -> bool:
        """按受击单位特性与击杀状态生成清晰反馈；返回本击是否击杀幽影。"""
        # 狙击破甲：短促白热闪光后，细金属环沿冲击点扩散。
        if ukind == 1 and tkind == 1:
            self._add_ring(
                ShockRing(tx, ty, 2.0 * sc, 11.0 * sc, "#effaff", 2, 0.0, 0.09, fill_alpha=98)
            )
            self._add_ring(
                ShockRing(tx, ty, 8.0 * sc, 26.0 * sc, FORGE_GOLD, 1, 0.0, 0.22, fill_alpha=0)
            )
        if ukind == 2:
            self._flashes[uid] = ["#fff2c4" if tkind == 0 else "#f0d8ff", 0.0, 0.12]
            if tkind == 0:
                self._add_ring(
                    ShockRing(tx, ty, 4.0 * sc, 22.0 * sc, FORGE_GOLD, 2, 0.0, 0.18, fill_alpha=85)
                )
                self._spawn_burst(
                    tx,
                    ty,
                    7,
                    FORGE_GOLD,
                    speed_min=85.0 * sc,
                    speed_max=195.0 * sc,
                    size_min=2.4 * sc,
                    size_max=4.4 * sc,
                    duration=0.25,
                    shape="taper",
                )
            elif tkind == 2 and not dead:
                perp_ang = ang + (math.pi * 0.5 if uid % 2 == 0 else -math.pi * 0.5)
                sidestep = 13.0 * sc
                self._add_afterimage(
                    Afterimage(
                        tx + math.cos(perp_ang) * sidestep,
                        ty + math.sin(perp_ang) * sidestep,
                        2,
                        15.0 * sc,
                        VIOLET,
                        0.0,
                        0.32,
                    )
                )
                self._add_sprite_burst(
                    SpriteBurst(
                        tx,
                        ty,
                        ("twirl_02.png",),
                        None,
                        30.0 * sc,
                        50.0 * sc,
                        0.0,
                        0.34,
                        alpha_peak=225,
                        sheet="portal_shadow",
                    )
                )
                self._add_sprite_burst(
                    SpriteBurst(
                        tx,
                        ty,
                        ("magic_05.png",),
                        ARCANE_VIOLET,
                        18.0 * sc,
                        36.0 * sc,
                        0.0,
                        0.24,
                        additive=True,
                        alpha_peak=195,
                        sheet="hit_spark",
                    )
                )
                self._add_ring(
                    ShockRing(tx, ty, 6.0 * sc, 20.0 * sc, VIOLET, 1, 0.0, 0.20, fill_alpha=32)
                )
                if (
                    uid not in self._shadow_dodge_bark_units
                    and cur_tick - self._last_dodge_bark_tick >= 2
                ):
                    self._shadow_dodge_bark_units.add(uid)
                    self._last_dodge_bark_tick = cur_tick
                    self._add_bark(tx, ty - 24.0 * sc, "抗炮", ARCANE_VIOLET, sc)
                    self.push_tactical_call(cur_tick, "幽影相位减伤 · 抵抗炮火", ARCANE_VIOLET)
            self._spawn_burst(
                tx,
                ty,
                6,
                VIOLET,
                speed_min=60.0 * sc,
                speed_max=165.0 * sc,
                size_min=2.2 * sc,
                size_max=4.0 * sc,
                duration=0.24,
                shape="shard",
            )
        elif ukind == 1 and tkind != 1:
            self._flashes[uid] = ["#cfe8ff", 0.0, 0.09]
            self._add_shield_arc(
                ShieldArc(tx, ty, ang + math.pi, 18.0 * sc, ELECTRIC_BLUE, 0.0, 0.26)
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx - math.cos(ang) * 8.0 * sc,
                    ty - math.sin(ang) * 8.0 * sc,
                    ("light_02.png",),
                    ELECTRIC_BLUE,
                    18.0 * sc,
                    34.0 * sc,
                    0.0,
                    0.18,
                    additive=True,
                    alpha_peak=195,
                    sheet="hit_spark",
                )
            )
            self._spawn_burst(
                tx,
                ty,
                8,
                "#b8dcff",
                speed_min=85.0 * sc,
                speed_max=180.0 * sc,
                size_min=2.0 * sc,
                size_max=3.8 * sc,
                duration=0.20,
                shape="taper",
                angle_center=ang + math.pi,
                spread=1.9,
            )
            if not dead:
                last_angry = self._heavy_angry_tick.get(uid, -10)
                if cur_tick - last_angry >= 4:
                    self._heavy_angry_tick[uid] = cur_tick
                    self._add_emote(
                        EmoteBubble(
                            tx,
                            ty - 24.0 * sc,
                            ("emote_faceAngry.png",),
                            0.0,
                            0.52,
                            sc * 0.96,
                            bob_amp=2.4,
                            unit_id=uid,
                        )
                    )
                if cur_tick - self._last_armor_bark_tick >= 3:
                    self._last_armor_bark_tick = cur_tick
                    self._add_bark(tx, ty - 26.0 * sc, "硬扛!", ELECTRIC_BLUE, sc)
                    self.push_tactical_call(cur_tick, "重甲正面硬扛，吸收防线火力", ELECTRIC_BLUE)
        elif ukind == 1 and tkind == 1:
            self._flashes[uid] = [BONE_WHITE, 0.0, 0.13]
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("light_02.png",),
                    FORGE_GOLD,
                    24.0 * sc,
                    48.0 * sc,
                    0.0,
                    0.22,
                    additive=True,
                    alpha_peak=225,
                    sheet="hit_spark",
                )
            )
            self._add_ring(
                ShockRing(tx, ty, 4.0 * sc, 28.0 * sc, FORGE_GOLD, 3, 0.0, 0.22, fill_alpha=100)
            )
            self._add_ring(
                ShockRing(tx, ty, 3.0 * sc, 22.0 * sc, ELECTRIC_BLUE, 2, 0.0, 0.18, fill_alpha=0)
            )
            self._spawn_burst(
                tx,
                ty,
                12,
                FORGE_GOLD,
                speed_min=95.0 * sc,
                speed_max=235.0 * sc,
                size_min=2.6 * sc,
                size_max=4.8 * sc,
                duration=0.28,
                shape="taper",
            )
            if cur_tick - self._last_pierce_bark_tick >= 3:
                self._last_pierce_bark_tick = cur_tick
                self._add_bark(tx, ty - 26.0 * sc, "破甲!", FORGE_GOLD, sc)
        else:
            self._flashes[uid] = [BONE_WHITE, 0.0, 0.09]

        if not dead:
            return False

        col = ENEMY[ukind] if 0 <= ukind < len(ENEMY) else FORGE_AMBER
        self._stamp_shatter(tx, ty, col)
        if ukind == 2:
            self._stamp_scar(tx, ty, 15.0 * sc, kind="shadow")

        debris_cnt = 8 if ukind == 1 else (6 if ukind == 2 else 5)
        self._spawn_burst(
            tx,
            ty,
            debris_cnt,
            col,
            speed_min=115.0 * sc,
            speed_max=255.0 * sc,
            size_min=2.4 * sc,
            size_max=4.6 * sc,
            duration=0.46,
            shape="chunk",
            angle_center=ang,
            spread=1.15,
            drag=1.1,
            gravity=390.0 * sc,
            bounce_y=ty + 14.0 * sc,
        )
        self._add_dust(
            DustPuff(
                x=tx,
                y=ty,
                vx=math.cos(ang) * 24.0 * sc,
                vy=-16.0 * sc,
                r0=8.0 * sc,
                r1=22.0 * sc,
                color="#b8b0a8" if ukind != 2 else "#9d80c7",
                alpha_peak=116,
                age=0.0,
                duration=0.44,
                layer="under",
            )
        )
        if ukind == 2:
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("magic_05.png",),
                    None,
                    32.0 * sc,
                    62.0 * sc,
                    0.0,
                    0.42,
                    alpha_peak=240,
                    sheet="portal_shadow",
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("star_08.png",),
                    ARCANE_VIOLET,
                    36.0 * sc,
                    64.0 * sc,
                    0.0,
                    0.38,
                    additive=True,
                    alpha_peak=235,
                    sheet="demon_burst",
                )
            )
            self._add_ring(
                ShockRing(tx, ty, 4.0 * sc, 34.0 * sc, VIOLET, 3, 0.0, 0.32, fill_alpha=100)
            )
            self._spawn_burst(
                tx,
                ty,
                14,
                VIOLET,
                speed_min=85.0 * sc,
                speed_max=230.0 * sc,
                size_min=2.8 * sc,
                size_max=5.2 * sc,
                duration=0.36,
                shape="shard",
                drag=3.0,
            )
            return True

        if ukind == 1:
            self._stamp_scar(tx, ty, 18.0 * sc, kind="mortar")
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("light_02.png",),
                    FORGE_GOLD,
                    34.0 * sc,
                    64.0 * sc,
                    0.0,
                    0.22,
                    additive=True,
                    alpha_peak=215,
                    sheet="hit_spark",
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("flash_00.png",),
                    None,
                    48.0 * sc,
                    82.0 * sc,
                    0.0,
                    0.44,
                    alpha_peak=248,
                    sheet="demon_burst",
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    (
                        "explosion_00.png",
                        "explosion_01.png",
                        "explosion_02.png",
                        "explosion_03.png",
                        "explosion_04.png",
                        "explosion_05.png",
                    ),
                    None,
                    46.0 * sc,
                    86.0 * sc,
                    -0.05,
                    0.48,
                    alpha_peak=250,
                    triggered=False,
                    on_trigger_sparks=FORGE_AMBER,
                    on_trigger_scale=sc * 1.35,
                    sheet="explosion",
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("smoke_04.png",),
                    ASH_LIGHT,
                    28.0 * sc,
                    62.0 * sc,
                    -0.05,
                    0.56,
                    vy=-28.0 * sc,
                    alpha_peak=165,
                    sheet="smoke_puff",
                )
            )
            self._add_ring(
                ShockRing(tx, ty, 6.0 * sc, 52.0 * sc, FORGE_AMBER, 3, 0.0, 0.36, fill_alpha=88)
            )
            self._spawn_burst(
                tx,
                ty,
                14,
                FORGE_GOLD,
                speed_min=85.0 * sc,
                speed_max=230.0 * sc,
                size_min=2.8 * sc,
                size_max=5.2 * sc,
                duration=0.34,
                shape="taper",
                drag=3.0,
            )
            self.trigger_shake(4.0, 0.22)
            return False

        # 斥候击杀：清脆像素爆闪 + 烟尘 + 碎屑
        self._add_sprite_burst(
            SpriteBurst(
                tx,
                ty,
                ("flash_01.png",),
                FORGE_GOLD,
                22.0 * sc,
                40.0 * sc,
                0.0,
                0.20,
                additive=True,
                alpha_peak=235,
                sheet="hit_spark",
            )
        )
        self._add_sprite_burst(
            SpriteBurst(
                tx,
                ty,
                ("smoke_04.png",),
                ASH_LIGHT,
                16.0 * sc,
                32.0 * sc,
                -0.02,
                0.36,
                vy=-16.0 * sc,
                alpha_peak=140,
                sheet="smoke_puff",
            )
        )
        self._add_ring(
            ShockRing(tx, ty, 4.0 * sc, 28.0 * sc, FORGE_GOLD, 2, 0.0, 0.26, fill_alpha=78)
        )
        self._spawn_burst(
            tx,
            ty,
            10,
            col,
            speed_min=70.0 * sc,
            speed_max=200.0 * sc,
            size_min=2.4 * sc,
            size_max=4.8 * sc,
            duration=0.30,
            shape="taper",
            drag=3.2,
        )
        return False

    def update(self, dt: float) -> None:
        """按帧间隔推进所有粒子、精灵爆破、气泡、后坐力、受击闪白、暗角与相机震动。"""
        step = max(0.0, float(dt))
        if step <= 0.0:
            return

        if self._shake_t > 0.0:
            self._shake_t = max(0.0, self._shake_t - step)
            if self._shake_t <= 0.0:
                self._shake_amp = 0.0

        if self._vignette_t > 0.0:
            self._vignette_t = max(0.0, self._vignette_t - step)
            if self._vignette_t <= 0.0:
                self._vignette_peak = 0.0

        if self._streak_timer > 0.0:
            self._streak_timer = max(0.0, self._streak_timer - step)
            if self._streak_timer <= 0.0:
                self._streak_count = 0

        alive_shells: list[MortarShell] = []
        for sh in self.shells:
            sh.age += step
            prog = clamp01(sh.age / max(1e-6, sh.duration))
            if not sh.exploded and self._rng.random() < min(1.0, step * 62.0):
                px = sh.x0 + (sh.x1 - sh.x0) * prog
                py = sh.y0 + (sh.y1 - sh.y0) * prog - math.sin(prog * math.pi) * sh.arc_h
                self._add_dust(
                    DustPuff(
                        x=px + self._rng.uniform(-2.0, 2.0) * sh.scale,
                        y=py + self._rng.uniform(-2.0, 2.0) * sh.scale,
                        vx=self._rng.uniform(-12.0, 12.0) * sh.scale,
                        vy=self._rng.uniform(-20.0, -6.0) * sh.scale,
                        r0=6.0 * sh.scale,
                        r1=14.0 * sh.scale,
                        color=ASH_LIGHT,
                        alpha_peak=132,
                        age=0.0,
                        duration=0.34,
                        layer="over",
                    )
                )
                self._add_spark(
                    Spark(
                        px,
                        py,
                        self._rng.uniform(-18.0, 18.0),
                        self._rng.uniform(-22.0, 12.0),
                        FORGE_GOLD if self._rng.random() < 0.55 else FORGE_AMBER,
                        2.5 * sh.scale,
                        0.0,
                        0.22,
                        "dot",
                        drag=1.8,
                    )
                )
            if sh.age >= sh.duration:
                if not sh.exploded:
                    sh.exploded = True
                    self._explode_mortar(sh)
            else:
                alive_shells.append(sh)
        self.shells = alive_shells

        alive_bursts: list[SpriteBurst] = []
        for sb in self.sprite_bursts:
            sb.age += step
            if sb.age >= 0.0:
                sb.y += sb.vy * step
                sb.rotate_deg += sb.spin_deg * step
                if not sb.triggered:
                    sb.triggered = True
                    if sb.on_trigger_sparks:
                        self._spawn_burst(
                            sb.x,
                            sb.y,
                            9,
                            sb.on_trigger_sparks,
                            speed_min=75.0 * sb.on_trigger_scale,
                            speed_max=205.0 * sb.on_trigger_scale,
                            size_min=2.4 * sb.on_trigger_scale,
                            size_max=4.8 * sb.on_trigger_scale,
                            duration=0.30,
                            shape="taper",
                            drag=3.1,
                        )
            if sb.age < sb.duration:
                alive_bursts.append(sb)
        self.sprite_bursts = alive_bursts

        for b in self.beams:
            b.age += step
        self.beams = [b for b in self.beams if b.age < b.duration]

        for r in self.rings:
            r.age += step
        self.rings = [r for r in self.rings if r.age < r.duration]

        for sc_mark in self.scorches:
            sc_mark.age += step
        self.scorches = [sc_mark for sc_mark in self.scorches if sc_mark.age < sc_mark.duration]

        for sp in self.sparks:
            sp.age += step
            if sp.age < 0.0:
                continue
            damp = max(0.0, 1.0 - sp.drag * step)
            sp.vx *= damp
            sp.vy = sp.vy * damp + sp.gravity * step
            sp.x += sp.vx * step
            sp.y += sp.vy * step
            if sp.bounce_y is not None and sp.y > sp.bounce_y and sp.vy > 0.0:
                sp.y = sp.bounce_y
                sp.vy = -sp.vy * 0.45
                sp.vx *= 0.72
        self.sparks = [sp for sp in self.sparks if sp.age < sp.duration]

        for cas in self.casings:
            cas.age += step
            if cas.age < 0.0:
                continue
            cas.vy += 680.0 * cas.scale * step
            cas.x += cas.vx * step
            cas.y += cas.vy * step
            cas.angle += cas.spin * step
            if cas.y > cas.floor_y and cas.vy > 0.0:
                cas.y = cas.floor_y
                cas.vy = -cas.vy * 0.42
                cas.vx *= 0.64
                cas.spin *= 0.52
                cas.bounced = True
        self.casings = [cas for cas in self.casings if cas.age < cas.duration]

        for df in self.dust:
            df.age += step
            if df.age < 0.0:
                continue
            df.vx *= max(0.0, 1.0 - 1.8 * step)
            df.vy *= max(0.0, 1.0 - 1.4 * step)
            df.x += df.vx * step
            df.y += df.vy * step
        self.dust = [df for df in self.dust if df.age < df.duration]

        for pop in self.popups:
            pop.age += step
        self.popups = [pop for pop in self.popups if pop.age < pop.duration]

        for arc in self.shield_arcs:
            arc.age += step
        self.shield_arcs = [arc for arc in self.shield_arcs if arc.age < arc.duration]

        for ghost in self.afterimages:
            ghost.age += step
        self.afterimages = [ghost for ghost in self.afterimages if ghost.age < ghost.duration]

        for em in self.emotes:
            em.age += step
        self.emotes = [em for em in self.emotes if em.age < em.duration]

        for lk in self.rally_links:
            lk.age += step
        self.rally_links = [lk for lk in self.rally_links if lk.age < lk.duration]

        for mapping in (self._recoils, self._hit_knockbacks):
            expired = [
                k
                for k, data in mapping.items()
                if (data.__setitem__(2, data[2] + step) or data[2] >= data[3])
            ]
            for k in expired:
                del mapping[k]

        expired_muzzles = []
        for cell, data in self._muzzle_flashes.items():
            data[0] += step
            if data[0] >= data[1]:
                expired_muzzles.append(cell)
        for cell in expired_muzzles:
            del self._muzzle_flashes[cell]

        expired_flashes = []
        for uid, data in self._flashes.items():
            data[1] += step
            if data[1] >= data[2]:
                expired_flashes.append(uid)
        for uid in expired_flashes:
            del self._flashes[uid]

    def tower_aim(self, cell: Cell) -> float | None:
        """返回该塔最近一次开火的瞄准弧度（供 art.tower 旋转炮管）。"""
        return self._aim_angles.get(cell)

    def tower_recoil(self, cell: Cell) -> float:
        """返回该塔当前的归一化后坐力强度 [0.0..1.0]（供 art.tower 炮管缩回）。"""
        data = self._recoils.get(cell)
        if data is None:
            return 0.0
        _, _, age, dur = data
        t = clamp01(age / max(1e-6, dur))
        return (1.0 - ease_out_cubic(t)) if t > 0.18 else (t / 0.18)

    def tower_flash(self, cell: Cell) -> float:
        """返回该塔当前的枪口闪光强度 [0.0..1.0]（供 art.tower 炮口火光）。"""
        data = self._muzzle_flashes.get(cell)
        if data is None:
            return 0.0
        age, dur = data
        return max(0.0, 1.0 - age / max(1e-6, dur))

    def unit_flash_strength(self, unit_id: int) -> float:
        """返回该受击单位的归一化受击闪白强度 [0.0..1.0]（供 art.enemy 渲染白闪）。"""
        data = self._flashes.get(unit_id)
        if data is None:
            return 0.0
        _, age, dur = data
        return max(0.0, 1.0 - age / max(1e-6, dur))

    def unit_hit_offset(self, unit_id: int) -> tuple[int, int]:
        """返回受击单位的瞬时击退顿挫像素偏移 (dx, dy)，迅速回弹归零。"""
        data = self._hit_knockbacks.get(unit_id)
        if data is None:
            return (0, 0)
        dx, dy, age, dur = data
        t = clamp01(age / max(1e-6, dur))
        factor = (1.0 - ease_out_cubic(t)) if t > 0.22 else (t / 0.22)
        return (round(dx * factor), round(dy * factor))

    def tower_offset(self, cell: Cell) -> tuple[int, int]:
        """返回开火塔的后坐力偏移像素 (dx, dy)，迅速回弹归零。"""
        data = self._recoils.get(cell)
        if data is None:
            return (0, 0)
        dx, dy, age, dur = data
        t = clamp01(age / max(1e-6, dur))
        factor = (1.0 - ease_out_cubic(t)) if t > 0.18 else (t / 0.18)
        return (round(dx * factor), round(dy * factor))

    def unit_flash(self, unit_id: int) -> tuple[str, float] | None:
        """返回受击单位的瞬时闪白颜色与强度 (0..1)。"""
        data = self._flashes.get(unit_id)
        if data is None:
            return None
        col, age, dur = data
        strength = max(0.0, 1.0 - age / max(1e-6, dur))
        return (col, strength)

    def shake_offset(self) -> tuple[int, int]:
        """返回当前阻尼相机震动偏移 (dx, dy)。"""
        if self._shake_t <= 0.0 or self._shake_amp <= 0.0:
            return (0, 0)
        decay = clamp01(self._shake_t / max(1e-6, self._shake_dur))
        amp = self._shake_amp * decay * decay
        dx = round(math.sin(self._shake_t * 92.0) * amp)
        dy = round(math.cos(self._shake_t * 74.0) * amp * 0.72)
        return (dx, dy)

    def _draw_dust_layer(self, surface: pg.Surface, layer_name: str) -> None:
        for df in self.dust:
            if df.layer != layer_name or df.age < 0.0:
                continue
            t = clamp01(df.age / max(1e-6, df.duration))
            alpha = int(df.alpha_peak * (1.0 - t) * (1.0 - t * 0.35))
            if alpha <= 8:
                continue
            alpha_q = max(16, min(240, ((alpha + 15) // 32) * 32))
            sz = round((df.r0 + (df.r1 - df.r0) * ease_out_cubic(t)) * 1.45)
            sz_q = max(8, ((sz + 3) // 4) * 4)
            f_idx = min(7, int(t * 7))
            spr = _pixel_smoke_frame(sz_q, _hex(df.color), alpha_q, f_idx)
            surface.blit(spr, spr.get_rect(center=(round(df.x), round(df.y))))

    def draw_under_units(self, surface: pg.Surface) -> None:
        """在敌军图层之下绘制像素焦痕、像素行军扬尘、战术集结虚线与幽影残影（零每帧分配）。"""
        for sc_mark in self.scorches:
            t = clamp01(sc_mark.age / max(1e-6, sc_mark.duration))
            alpha = int(175 * (1.0 - t))
            if alpha <= 8:
                continue
            rad_q = max(8, ((round(sc_mark.radius) + 3) // 4) * 4)
            alpha_q = max(16, min(208, ((alpha + 15) // 32) * 32))
            glow_stage = int(4 * (1.0 - t / 0.72)) if (sc_mark.glow and t < 0.72) else 0
            spr = _pixel_scorch_surface(rad_q, max(0, min(4, glow_stage)), alpha_q)
            surface.blit(spr, spr.get_rect(center=(round(sc_mark.x), round(sc_mark.y))))

        self._draw_dust_layer(surface, "under")

        for lk in self.rally_links:
            t = clamp01(lk.age / max(1e-6, lk.duration))
            fade = 1.0 - t * 0.65
            if fade <= 0.08:
                continue
            dx, dy = lk.x1 - lk.x0, lk.y1 - lk.y0
            dist_px = math.hypot(dx, dy)
            if dist_px < 6.0:
                continue
            ux, uy = dx / dist_px, dy / dist_px
            dash = 8.0
            gap = 6.0
            pos = (lk.age * 36.0) % (dash + gap)
            base_rgb = _rgb(lk.color)
            col_rgb = _lerp_rgb((38, 43, 56), base_rgb, fade)
            while pos < dist_px:
                end_pos = min(dist_px, pos + dash)
                p0 = (round(lk.x0 + ux * pos), round(lk.y0 + uy * pos))
                p1 = (round(lk.x0 + ux * end_pos), round(lk.y0 + uy * end_pos))
                pg.draw.line(surface, _OUTLINE_RGB, (p0[0], p0[1] + 1), (p1[0], p1[1] + 1), 2)
                pg.draw.line(surface, col_rgb, p0, p1, 2)
                pos += dash + gap
            ex, ey = round(lk.x1), round(lk.y1)
            surface.fill(_OUTLINE_RGB, (ex - 3, ey - 3, 6, 6))
            surface.fill(_rgb(FORGE_GOLD), (ex - 2, ey - 2, 4, 4))

        for ghost in self.afterimages:
            t = clamp01(ghost.age / max(1e-6, ghost.duration))
            alpha = int(172 * (1.0 - t) * (1.0 - t))
            if alpha <= 10:
                continue
            rad_q = max(8, ((round(ghost.radius * (0.95 + 0.25 * t)) + 3) // 4) * 4)
            alpha_q = max(16, min(224, ((alpha + 15) // 32) * 32))
            spr = _pixel_afterimage_surface(rad_q, _hex(ghost.color), alpha_q)
            surface.blit(spr, spr.get_rect(center=(round(ghost.x), round(ghost.y))))

    @staticmethod
    def place_label(box: pg.Rect, bounds: pg.Rect, occupied: list[pg.Rect]) -> pg.Rect | None:
        """按实际文字尺寸避让单位和其他浮字，拥挤时优先保留伤害值。"""
        box = box.clamp(bounds)
        for dy in (0, -box.h - 4, box.h + 4, -2 * (box.h + 4)):
            for dx in (0, box.w // 2 + 18, -box.w // 2 - 18, box.w + 26, -box.w - 26):
                candidate = box.move(dx, dy).clamp(bounds)
                if candidate.collidelist(occupied) == -1:
                    occupied.append(candidate.inflate(4, 4))
                    return candidate
        return None

    @staticmethod
    def label_bounds(surface: pg.Surface) -> pg.Rect:
        """为浮字预留地图内部空间，避开坐标、顶栏和底部图例。"""
        bounds = pg.Rect(MAP_PANEL).inflate(-10, -10).clip(surface.get_rect())
        bounds.height = max(0, bounds.bottom - MAP_SLOT_Y)
        bounds.top = MAP_SLOT_Y
        return bounds

    def draw_over_units(self, surface: pg.Surface, *, occupied=()) -> None:
        """在敌军图层之上绘制弹道、炮弹、spritefx 像素爆破、护盾弧、冲击波、火花与锻铁战术气泡。"""
        self._draw_dust_layer(surface, "over")

        for b in self.beams:
            if b.age < 0.0:
                continue
            t = clamp01(b.age / max(1e-6, b.duration))
            fade = 1.0 - ease_out_cubic(t)
            if fade <= 0.04:
                continue
            if b.style == "mg":
                head_t = min(1.0, t * 2.15)
                tail_t = max(0.0, head_t - 0.56)
                hx = b.x0 + (b.x1 - b.x0) * head_t
                hy = b.y0 + (b.y1 - b.y0) * head_t
                tx = b.x0 + (b.x1 - b.x0) * tail_t
                ty = b.y0 + (b.y1 - b.y0) * tail_t
                w_out = max(2, round(b.width * (0.65 + 0.5 * fade)))
                pg.draw.line(
                    surface, _rgb(b.color), (round(tx), round(ty)), (round(hx), round(hy)), w_out
                )
                pg.draw.line(
                    surface, _rgb(b.core_color), (round(tx), round(ty)), (round(hx), round(hy)), 1
                )
                surface.fill(_rgb(b.core_color), (round(hx) - 1, round(hy) - 1, 3, 3))
            elif b.style == "laser":
                p0 = (round(b.x0), round(b.y0))
                p1 = (round(b.x1), round(b.y1))
                c_rgb = _lerp_rgb((36, 40, 52), _rgb(b.color), 0.45 + 0.55 * fade)
                # 冷色余辉随冲击衰减，亮点沿轨道飞向目标。
                if fade > 0.16:
                    pg.draw.line(surface, _lerp_rgb((36, 45, 61), c_rgb, fade * 0.48), p0, p1, 5)
                pg.draw.line(surface, c_rgb, p0, p1, 2)
                pulse = min(1.0, t * 2.8)
                px = round(b.x0 + (b.x1 - b.x0) * pulse)
                py = round(b.y0 + (b.y1 - b.y0) * pulse)
                reach = round(7 * fade)
                pg.draw.line(surface, c_rgb, (px, py - reach), (px, py + reach), 2)
                pg.draw.circle(surface, _rgb(BONE_WHITE), (px, py), 2)
                pg.draw.line(surface, _rgb(BONE_WHITE), p0, p1, 1)
                surface.fill(c_rgb, (p1[0] - 3, p1[1] - 3, 6, 6))
                surface.fill(_rgb(BONE_WHITE), (p1[0] - 1, p1[1] - 1, 2, 2))
            else:
                p0 = (round(b.x0), round(b.y0))
                p1 = (round(b.x1), round(b.y1))
                outer_w = max(2, round((b.width + 4.0) * fade))
                mid_w = max(1, round(b.width * fade))
                c_outer = _lerp_rgb((36, 46, 66), _rgb(b.color), 0.45 + 0.55 * fade)
                pg.draw.line(surface, c_outer, p0, p1, outer_w)
                pg.draw.line(surface, _rgb(b.color), p0, p1, mid_w)
                if fade > 0.22:
                    pg.draw.line(surface, _rgb(b.core_color), p0, p1, max(1, mid_w // 2))

        for sh in self.shells:
            prog = clamp01(sh.age / max(1e-6, sh.duration))
            ret_r0 = max(36.0, (18.0 + 22.0 * MORTAR_SPLASH_RADIUS) * sh.scale)
            ret_r = max(10, ((round(ret_r0 * (1.0 - 0.58 * prog)) + 1) // 2) * 2)
            ret_a = max(64, min(240, ((int(165 + 75 * prog) + 15) // 32) * 32))
            ret_surf = _mortar_reticle_surface(ret_r, ret_a)
            surface.blit(ret_surf, ret_surf.get_rect(center=(round(sh.x1), round(sh.y1))))

            gx = sh.x0 + (sh.x1 - sh.x0) * prog
            gy = sh.y0 + (sh.y1 - sh.y0) * prog
            arc_y = gy - math.sin(prog * math.pi) * sh.arc_h
            sh_r = max(3, round(5 * sh.scale))
            shadow = _soft_shadow_surface(sh_r)
            surface.blit(shadow, shadow.get_rect(center=(round(gx), round(gy))))
            rad = max(3, round((4.8 + 1.6 * math.sin(prog * math.pi)) * sh.scale))
            ix, iy = round(gx), round(arc_y)
            surface.fill(_OUTLINE_RGB, (ix - rad - 1, iy - rad - 1, rad * 2 + 2, rad * 2 + 2))
            surface.fill(_rgb(FORGE_AMBER), (ix - rad, iy - rad, rad * 2, rad * 2))
            inner = max(2, rad - 1)
            surface.fill(_rgb(FORGE_GOLD), (ix - inner, iy - inner, inner * 2, inner * 2))
            surface.fill(_rgb(BONE_WHITE), (ix - 1, iy - 1, 2, 2))

        for cas in self.casings:
            if cas.age < 0.0:
                continue
            t = clamp01(cas.age / max(1e-6, cas.duration))
            if t >= 0.96:
                continue
            half_l = max(2.0, 3.0 * cas.scale)
            ca, sa = math.cos(cas.angle), math.sin(cas.angle)
            p0 = (round(cas.x - ca * half_l), round(cas.y - sa * half_l))
            p1 = (round(cas.x + ca * half_l), round(cas.y + sa * half_l))
            w_cas = max(2, round(2.2 * cas.scale))
            pg.draw.line(surface, (230, 179, 90), p0, p1, w_cas)
            surface.fill((255, 240, 196), (p1[0] - 1, p1[1] - 1, 2, 2))

        for r in self.rings:
            if r.age < 0.0:
                continue
            t = clamp01(r.age / max(1e-6, r.duration))
            prog = ease_out_cubic(t)
            fade = 1.0 - t
            alpha = int(235 * fade)
            if alpha <= 8:
                continue
            rad_q = max(4, ((round(r.r0 + (r.r1 - r.r0) * prog) + 3) // 4) * 4)
            ring_a = max(16, min(240, ((alpha + 15) // 32) * 32))
            fill_a = int(r.fill_alpha * fade * fade)
            fill_q = ((fill_a + 15) // 32) * 32 if fill_a > 10 else 0
            w_q = max(1, round(r.width * (0.5 + 0.5 * fade)))
            spr = _pixel_ring_surface(rad_q, _hex(r.color), w_q, ring_a, fill_q)
            surface.blit(spr, spr.get_rect(center=(round(r.x), round(r.y))))

        for sb in self.sprite_bursts:
            if sb.age < 0.0:
                continue
            t = clamp01(sb.age / max(1e-6, sb.duration))
            prog = ease_out_cubic(t)
            fade = 1.0 - t
            alpha = int(sb.alpha_peak * (fade**0.82))
            if alpha <= 10:
                continue
            alpha_q = max(24, min(255, ((alpha + 15) // 32) * 32))
            size = max(12, round(sb.size0 + (sb.size1 - sb.size0) * prog))
            cache_sz = max(12, ((size + 3) // 4) * 4)
            sheet_name = _infer_forge_sheet(sb)
            spr: pg.Surface | None = None
            if sheet_name:
                frames, _ = forge_vfx_frames(sheet_name)
                if frames:
                    f_idx = min(len(frames) - 1, int(t * len(frames)))
                    rot_q = (
                        0
                        if (
                            sheet_name
                            in ("explosion", "demon_burst", "smoke_puff", "lightning_arc")
                        )
                        else int(round(sb.rotate_deg / 15.0) * 15)
                    )
                    spr = _modulated_forge_frame(
                        sheet_name,
                        f_idx,
                        cache_sz,
                        _hex(sb.color) if sb.color else None,
                        alpha_q,
                        sb.additive,
                        rot_q,
                        sb.flip_x,
                    )
            if spr is None and sb.frames:
                idx = min(len(sb.frames) - 1, int(t * len(sb.frames)))
                rot_q = int(round(sb.rotate_deg / 15.0) * 15)
                spr = _pixel_legacy_frame(
                    sb.frames[idx],
                    cache_sz,
                    _hex(sb.color) if sb.color else None,
                    alpha_q,
                    sb.additive,
                    rot_q,
                )
            if spr is None:
                continue
            pos_rect = (
                spr.get_rect(midbottom=(round(sb.x), round(sb.y) + 8))
                if sb.anchor_bottom
                else spr.get_rect(center=(round(sb.x), round(sb.y)))
            )
            if sb.additive:
                surface.blit(spr, pos_rect, special_flags=pg.BLEND_RGB_ADD)
            else:
                surface.blit(spr, pos_rect)

        for arc in self.shield_arcs:
            t = clamp01(arc.age / max(1e-6, arc.duration))
            alpha = int(235 * (1.0 - t))
            if alpha <= 10:
                continue
            rad_q = max(12, ((round(arc.radius + 5.0 * t) + 3) // 4) * 4)
            ang_q = int(round(math.degrees(arc.angle) / 15.0) * 15)
            alpha_q = max(16, min(240, ((alpha + 15) // 32) * 32))
            spr = _pixel_shield_arc_surface(rad_q, ang_q, _hex(arc.color), alpha_q)
            surface.blit(spr, spr.get_rect(center=(round(arc.x), round(arc.y))))

        for sp in self.sparks:
            if sp.age < 0.0:
                continue
            t = clamp01(sp.age / max(1e-6, sp.duration))
            fade = 1.0 - t
            if fade <= 0.05:
                continue
            rgb = _rgb(sp.color)
            ix, iy = round(sp.x), round(sp.y)
            sz = max(1.0, sp.size * (0.45 + 0.55 * fade))
            if sp.shape == "taper":
                spd = math.hypot(sp.vx, sp.vy)
                if spd < 1.0:
                    surface.fill(rgb, (ix - 1, iy - 1, 2, 2))
                    continue
                ux, uy = sp.vx / spd, sp.vy / spd
                px, py = -uy, ux
                head_len = max(3.5, sz * 2.2)
                tail_len = max(5.0, sz * 3.5)
                wing = max(1.2, sz * 0.65)
                pts = [
                    (round(sp.x + ux * head_len), round(sp.y + uy * head_len)),
                    (round(sp.x + px * wing), round(sp.y + py * wing)),
                    (round(sp.x - ux * tail_len), round(sp.y - uy * tail_len)),
                    (round(sp.x - px * wing), round(sp.y - py * wing)),
                ]
                pg.draw.polygon(surface, rgb, pts)
            elif sp.shape == "chunk":
                r_i = max(2, round(sz))
                surface.fill(_OUTLINE_RGB, (ix - r_i, iy - r_i, r_i * 2, r_i * 2))
                surface.fill(
                    rgb, (ix - r_i + 1, iy - r_i + 1, max(2, r_i * 2 - 2), max(2, r_i * 2 - 2))
                )
                surface.fill((255, 232, 180), (ix - r_i + 1, iy - r_i + 1, 1, 1))
            elif sp.shape == "line":
                tx = round(sp.x - sp.vx * 0.032)
                ty = round(sp.y - sp.vy * 0.032)
                pg.draw.line(surface, rgb, (tx, ty), (ix, iy), max(1, round(sz * 0.7)))
            elif sp.shape == "shard":
                r_i = max(2, round(sz))
                pts = [(ix, iy - r_i), (ix + r_i, iy), (ix, iy + r_i), (ix - r_i, iy)]
                pg.draw.polygon(surface, rgb, pts)
            else:
                r_i = max(2, round(sz))
                surface.fill(rgb, (ix - r_i // 2, iy - r_i // 2, r_i, r_i))

        bounds = self.label_bounds(surface)
        taken = list(occupied)

        # 7. 智能体头顶锻铁黄铜底牌战术气泡（无明亮白底 SaaS 气泡）
        for em in self.emotes:
            t = clamp01(em.age / max(1e-6, em.duration))
            pop_in = (
                1.0 + 0.22 * math.sin(min(1.0, em.age / 0.12) * math.pi) if em.age < 0.12 else 1.0
            )
            fade = 1.0 if t < 0.72 else max(0.0, 1.0 - (t - 0.72) / 0.28)
            if fade <= 0.05:
                continue
            name_idx = int(em.age * em.fps) % len(em.emote_names)
            em_name = em.emote_names[name_idx]
            base_sz = max(18, round(22 * em.scale * pop_in))
            cache_sz = max(16, ((base_sz + 3) // 4) * 4)
            accent = (
                ARCANE_VIOLET
                if "swirl" in em_name
                else (
                    IRON_CRIMSON
                    if ("Angry" in em_name or "exclamations" in em_name)
                    else (
                        ELECTRIC_BLUE
                        if ("question" in em_name or "dots" in em_name or "idea" in em_name)
                        else FORGE_GOLD
                    )
                )
            )
            spr = _forged_emote_sprite(em_name, cache_sz, accent)
            if spr is None:
                continue
            plaque = _emote_plaque_surface(cache_sz, accent)
            bob = math.sin(em.age * math.tau * 2.0) * em.bob_amp
            ex = round(em.x)
            ey = round(em.y - 6.0 * ease_out_cubic(min(1.0, em.age / 0.18)) + bob)
            pr = self.place_label(plaque.get_rect(midbottom=(ex, ey)), bounds, taken)
            if not pr:
                continue
            if fade < 0.96:
                a_i = int(255 * fade)
                plaque.set_alpha(a_i)
                spr.set_alpha(a_i)
            surface.blit(plaque, pr)
            surface.blit(spr, spr.get_rect(center=(pr.centerx, pr.top + (pr.height - 4) // 2)))
            if fade < 0.96:
                plaque.set_alpha(255)
                spr.set_alpha(255)

        # 8. 高对比 1px #15121d 描边战场浮字与锻铁微喊话铭牌
        for pop in self.popups:
            t = clamp01(pop.age / max(1e-6, pop.duration))
            ry = round(pop.y - pop.rise * ease_out_cubic(t))
            rx = round(pop.x)
            fade = 1.0 if t < 0.72 else max(0.0, 1.0 - (t - 0.72) / 0.28)
            if fade <= 0.05:
                continue
            col_hex = _hex(pop.color)
            if pop.is_bark:
                img = _outlined_label(pop.text, pop.size, col_hex)
                pw, ph = img.get_width() + 10, img.get_height() + 2
                alpha_q = max(32, min(240, ((int(228 * fade) + 15) // 32) * 32))
                plaque = _bark_plaque_surface(pw, ph, col_hex, alpha_q)
                pr = self.place_label(plaque.get_rect(center=(rx, ry)), bounds, taken)
                if not pr:
                    continue
                surface.blit(plaque, pr)
                if fade < 0.96:
                    img.set_alpha(int(255 * fade))
                surface.blit(img, img.get_rect(center=pr.center))
                if fade < 0.96:
                    img.set_alpha(255)
            else:
                img = _outlined_label(pop.text, pop.size, col_hex)
                if fade < 0.96:
                    img.set_alpha(int(255 * fade))
                target = self.place_label(img.get_rect(center=(rx, ry)), bounds, taken)
                if target:
                    surface.blit(img, target)
                if fade < 0.96:
                    img.set_alpha(255)

    def draw_screen_overlay(self, surface: pg.Surface) -> None:
        """炉心受损时在画布四边绘制缓存柔和暗角闪烁（无生硬多层厚框线、零每帧分配）。"""
        if self._vignette_t <= 0.0 or self._vignette_peak <= 1.0:
            return
        t = clamp01(self._vignette_t / max(1e-6, self._vignette_dur))
        alpha = int(min(180.0, self._vignette_peak * (t * t)))
        if alpha <= 4:
            return
        sw, sh = surface.get_size()
        vig = _vignette_surface(sw, sh, RED)
        vig.set_alpha(alpha)
        surface.blit(vig, (0, 0))
        vig.set_alpha(255)


__all__ = [
    "AmbientEmbers",
    "BattleScarLayer",
    "CombatVFX",
    "clear_vfx_cache",
    "compute_detour_steps",
    "draw_modifier_atmosphere",
    "draw_wave_atmosphere",
    "forge_vfx_frames",
    "tactical_tier",
]
