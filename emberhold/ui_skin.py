"""UI 皮肤、9-slice 锻造铁石面板/按钮与图标加载器（Bundle C 昼灰余烬 × 熔金炉火，支持旧版素材与几何降级）。"""

from __future__ import annotations

import math
import sys
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import TypeAlias

import pygame as pg

from .art import (
    emblem,
    font,
    label,
    ln,
    rect,
    truncate_text,
    txt,
)

ColorLike: TypeAlias = str | tuple[int, int, int] | tuple[int, int, int, int]
RectLike: TypeAlias = pg.Rect | tuple[int, int, int, int]
BorderSpec: TypeAlias = int | tuple[int, int, int, int]

# Bundle C 锻造暗铁 × 灰石 × 熔金炉火 UI 色板（WCAG AA/AAA 对比度，零薄荷绿 SaaS 残留）。
_OUTLINE = "#0e1118"
_INK = "#f2ede4"
_INK_BRIGHT = "#faf6ee"
_MUTED = "#b4bdcc"
_MUTED_DIM = "#6f7a8c"

_FORGE_GOLD = "#ffb347"
_FORGE_GOLD_HI = "#ffc970"
_FORGE_GOLD_PRESS = "#e69a32"
_FORGE_GOLD_EDGE = "#ffe29e"
_FORGE_GOLD_EDGE_HI = "#fff0c4"
_FORGE_GOLD_SHADE = "#b56e1b"
_FORGE_GOLD_RIVET = "#8f5414"

_GOLD_INK = "#1c140a"
_GOLD_SUB = "#3d280e"

_BRASS_BORDER = "#e8a84b"
_BRASS_EDGE = "#8c724b"
_BRASS_FILL = "#3a3126"
_BRASS_INK = "#ffe6b5"
_BRASS_SUB = "#d9c298"

_CRIMSON = "#e8545f"
_CRIMSON_FILL = "#6e2630"
_CRIMSON_HOVER = "#8c313e"
_CRIMSON_PRESS = "#541c24"
_CRIMSON_INK = "#f9ecef"
_CRIMSON_SUB = "#ecc2ca"

_INFO_STEEL = "#78b7e6"
_SUCCESS_JADE = "#7bd89e"

_SLATE_PANEL = "#1a1f29"
_SLATE_CARD = "#212734"
_SLATE_MODAL = "#161a24"
_SLATE_TOOLTIP = "#12161f"
_SLATE_CALLOUT = "#181c26"
_SLATE_TROUGH = "#10141c"
_SLATE_BTN = "#252b38"
_SLATE_BTN_HOVER = "#2f3849"
_SLATE_BTN_PRESS = "#1c212c"

_EDGE_PANEL = "#444e61"
_EDGE_CARD = "#3d475a"
_EDGE_BTN = "#4c576c"

_DIS_FILL = "#171b24"
_DIS_EDGE = "#2d3442"
_DIS_SUB = "#586274"

TYPO: dict[str, int] = {
    "display": 48,
    "h1": 24,
    "h2": 18,
    "body": 15,
    "caption": 13,
    "micro": 11,
}

ICON_NAMES: tuple[str, ...] = (
    "advisor",
    "archive",
    "arrow_down",
    "arrow_left",
    "arrow_right",
    "arrow_up",
    "audio_off",
    "audio_on",
    "blueprint",
    "book",
    "career",
    "check",
    "clear",
    "close",
    "coin",
    "flag",
    "heart",
    "heatmap",
    "help",
    "home",
    "load",
    "lock",
    "map",
    "pause",
    "play",
    "prev",
    "quit",
    "redo",
    "retry",
    "sandbox",
    "save",
    "settings",
    "shield",
    "shovel",
    "skip",
    "speed",
    "star",
    "stats",
    "step",
    "sword",
    "tutorial",
    "undo",
    "warning",
)

# 将语义图标名映射到 assets/forge/ui/icons/ 下的 24×24 纯白 pixelarticons 文件名。
# 未收录的图标（如方向箭头、undo/redo/load/prev）会自动回退至 assets/ui/icons/ 或程序剪影。
_FORGE_ICON_MAP: dict[str, str] = {
    "advisor": "sparkles",
    "archive": "archive",
    "audio_off": "volume-x",
    "audio_on": "volume-2",
    "blueprint": "grid-3x3",
    "book": "book-open",
    "career": "trophy",
    "check": "check",
    "clear": "close",
    "close": "close",
    "coin": "coins",
    "flag": "flag",
    "heart": "heart",
    "heatmap": "grid-2x2-2",
    "help": "circle-question",
    "home": "home",
    "lock": "lock",
    "map": "map",
    "pause": "pause",
    "play": "play",
    "quit": "logout",
    "retry": "reload",
    "sandbox": "tools",
    "save": "save",
    "settings": "settings-cog",
    "shield": "shield",
    "shovel": "trash",
    "skip": "forward",
    "speed": "zap",
    "star": "sparkle",
    "stats": "chart-bar-big",
    "sword": "sword",
    "tutorial": "compass",
    "warning": "warning-diamond",
}

BUTTON_STYLES: tuple[str, ...] = (
    "normal",
    "main",
    "gold",
    "danger",
    "selected",
    "ghost",
    "disabled",
)

PANEL_STYLES: tuple[str, ...] = (
    "panel",
    "card",
    "modal",
    "tooltip",
    "callout",
)

_BUTTON_PALETTES: dict[str, dict[str, tuple[str, str, str, str]]] = {
    # state -> (fill_color, border_color, fg_color, sub_color)
    "normal": {
        "idle": (_SLATE_BTN, _EDGE_BTN, _INK, _MUTED),
        "hover": (_SLATE_BTN_HOVER, "#c9a05c", _INK_BRIGHT, "#d2dae6"),
        "pressed": (_SLATE_BTN_PRESS, _BRASS_BORDER, _BRASS_INK, _MUTED),
    },
    "main": {
        "idle": (_FORGE_GOLD, _FORGE_GOLD_EDGE, _GOLD_INK, _GOLD_SUB),
        "hover": (_FORGE_GOLD_HI, _FORGE_GOLD_EDGE_HI, "#171007", "#34220c"),
        "pressed": (_FORGE_GOLD_PRESS, "#ffcf7d", _GOLD_INK, _GOLD_SUB),
    },
    "gold": {
        "idle": ("#df9f43", "#ffd891", _GOLD_INK, _GOLD_SUB),
        "hover": ("#f0b55b", "#ffe8b8", "#171007", "#34220c"),
        "pressed": ("#c4842c", "#ebb460", _GOLD_INK, "#2b1c09"),
    },
    "danger": {
        "idle": (_CRIMSON_FILL, _CRIMSON, _CRIMSON_INK, _CRIMSON_SUB),
        "hover": (_CRIMSON_HOVER, "#ff848d", "#ffffff", "#f7d7dc"),
        "pressed": (_CRIMSON_PRESS, "#c9424c", _CRIMSON_INK, _CRIMSON_SUB),
    },
    "selected": {
        "idle": (_BRASS_FILL, _BRASS_BORDER, _BRASS_INK, _BRASS_SUB),
        "hover": ("#483c2e", _FORGE_GOLD_HI, "#fff0cf", "#e8d2ab"),
        "pressed": ("#2e261d", _BRASS_BORDER, _BRASS_INK, _BRASS_SUB),
    },
    "ghost": {
        "idle": (_SLATE_BTN_PRESS, _EDGE_BTN, _INK, _MUTED),
        "hover": (_SLATE_BTN, _BRASS_EDGE, _INK_BRIGHT, "#d2dae6"),
        "pressed": ("#151922", _EDGE_CARD, _MUTED, "#8e99ab"),
    },
    "disabled": {
        "idle": (_DIS_FILL, _DIS_EDGE, _MUTED_DIM, _DIS_SUB),
        "hover": (_DIS_FILL, _DIS_EDGE, _MUTED_DIM, _DIS_SUB),
        "pressed": (_DIS_FILL, _DIS_EDGE, _MUTED_DIM, _DIS_SUB),
    },
}

_PANEL_PALETTES: dict[str, tuple[str, str, int]] = {
    # style -> (fill_color, border_color, radius)
    "panel": (_SLATE_PANEL, _EDGE_PANEL, 4),
    "card": (_SLATE_CARD, _EDGE_CARD, 4),
    "modal": (_SLATE_MODAL, _BRASS_EDGE, 4),
    "tooltip": (_SLATE_TOOLTIP, _FORGE_GOLD, 4),
    "callout": (_SLATE_CALLOUT, _FORGE_GOLD, 4),
}

# 锻造 9-slice 素材切片参数：(filename, src_border, dst_border, rim_inset)。
# dst_border 均保持 <= 10px，保证像素铆钉四角清晰不变形且中文内容区宽敞。
_FORGE_PANEL_SPECS: dict[str, tuple[str, int, int, int]] = {
    "panel": ("panel_slate.png", 8, 8, 1),
    "card": ("panel_card.png", 8, 8, 3),
    "modal": ("panel_brass.png", 10, 10, 1),
    "tooltip": ("tooltip.png", 8, 8, 3),
    "callout": ("panel_brass.png", 10, 10, 1),
}

# 锻造 9-slice 素材切片参数：(src_border, dst_border)。
# 全部保持 1:1 整数切边（不缩放四角像素），确保 1px 暗铁外轮廓与黄铜铆钉绝不丢像素。
_FORGE_BUTTON_SPECS: dict[str, tuple[int, int]] = {
    "button_idle.png": (6, 6),
    "button_hover.png": (12, 12),
    "button_active.png": (12, 12),
    "tab_idle.png": (6, 6),
    "tab_active.png": (8, 8),
    "panel_gold_cta.png": (10, 10),
}


def _assets_subdir(*parts: str) -> Path:
    """定位 assets 子目录，兼容源码运行与 PyInstaller 打包。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass).joinpath("assets", *parts)
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parents[1].joinpath("assets", *parts)


def assets_ui_dir() -> Path:
    """返回 UI 素材目录路径（保持旧版 assets/ui 接口兼容），兼容源码运行与 PyInstaller 打包。"""
    return _assets_subdir("ui")


def _assets_forge_ui_dir() -> Path:
    """返回 Bundle C 锻造 UI 素材目录路径（assets/forge/ui）。"""
    return _assets_subdir("forge", "ui")


def assets_available() -> bool:
    """判断本机素材目录中的按钮皮肤与图标是否就绪（优先检查锻造包，其次回退旧包）。"""
    forge = _assets_forge_ui_dir()
    if (forge / "icons").is_dir() and (forge / "panel_slate.png").is_file():
        return True
    root = assets_ui_dir()
    return (root / "skins").is_dir() and (root / "icons").is_dir()


def _rgb(color: ColorLike) -> tuple[int, int, int]:
    c = pg.Color(color)
    return (c.r, c.g, c.b)


def _lerp_rgb(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    u = clamp01(t)
    return (
        round(a[0] + (b[0] - a[0]) * u),
        round(a[1] + (b[1] - a[1]) * u),
        round(a[2] + (b[2] - a[2]) * u),
    )


def _to_rgba(surface: pg.Surface) -> pg.Surface:
    """无显示器或 headless 模式下安全转换为 32 位带透明通道表面。"""
    if pg.display.get_surface() is not None:
        return surface.convert_alpha()
    out = pg.Surface(surface.get_size(), pg.SRCALPHA)
    out.blit(surface, (0, 0))
    return out


def _normalize_neutral_skin(surface: pg.Surface) -> pg.Surface:
    """将旧版 Kenney Grey 皮肤的中性灰底（~218）抬升至接近纯白，以便精确染色。"""
    w, h = surface.get_size()
    out = pg.Surface((w, h), pg.SRCALPHA)
    scale = 1.16
    for y in range(h):
        for x in range(w):
            r, g, b, a = surface.get_at((x, y))
            if a == 0:
                continue
            lum = (r + g + b) / 3.0
            v = min(255, int(lum * scale))
            out.set_at((x, y), (v, v, v, a))
    return out


@lru_cache(maxsize=64)
def _load_forge_ui_raw(filename: str) -> pg.Surface | None:
    """加载 Bundle C 锻造 UI 原始 PNG（保留原生暗铁/黄铜配色，不做灰度抬升）。"""
    path = _assets_forge_ui_dir() / filename
    if not path.is_file():
        return None
    try:
        return _to_rgba(pg.image.load(str(path)))
    except (pg.error, OSError):
        return None


@lru_cache(maxsize=64)
def _load_skin_raw(filename: str, normalize: bool = True) -> pg.Surface | None:
    path = assets_ui_dir() / "skins" / filename
    if not path.is_file():
        return None
    try:
        loaded = _to_rgba(pg.image.load(str(path)))
    except (pg.error, OSError):
        return None
    return _normalize_neutral_skin(loaded) if normalize else loaded


def clamp01(t: float) -> float:
    """将进度值规范到 [0.0, 1.0]。"""
    return 0.0 if t <= 0.0 else (1.0 if t >= 1.0 else float(t))


def ease_out_quad(t: float) -> float:
    """二次缓出曲线（纯数学实现，零外部依赖）。"""
    u = 1.0 - clamp01(t)
    return 1.0 - u * u


def ease_out_cubic(t: float) -> float:
    """三次缓出曲线，适用于横幅滑入与浮字上升。"""
    u = 1.0 - clamp01(t)
    return 1.0 - u * u * u


def ease_out_back(t: float, overshoot: float = 1.70158) -> float:
    """带轻度回弹的缓出曲线，适用于弹窗/徽章弹入反馈。"""
    u = clamp01(t) - 1.0
    return 1.0 + (overshoot + 1.0) * (u**3) + overshoot * (u**2)


def wrap_text(
    text: str,
    size: int,
    bold: bool = False,
    maxw: int = 260,
    max_lines: int = 2,
) -> list[str]:
    """按像素宽度做中英文自动换行；超过 max_lines 时末行做省略号截断。"""
    if max_lines <= 0:
        return []
    raw_paragraphs = str(text).split("\n")
    face = font(size, bold)
    lines: list[str] = []

    for para in raw_paragraphs:
        if not para:
            lines.append("")
            continue
        cur = ""
        for ch in para:
            candidate = cur + ch
            if not cur or face.size(candidate)[0] <= maxw:
                cur = candidate
            else:
                lines.append(cur.rstrip())
                cur = ch.lstrip() if ch == " " else ch
        if cur:
            lines.append(cur.rstrip())

    if len(lines) <= max_lines:
        return lines or [""]
    kept = lines[: max_lines - 1]
    overflow = " ".join(part for part in lines[max_lines - 1 :] if part)
    kept.append(truncate_text(overflow, size, bold, maxw))
    return kept


def _procedural_icon_raw(name: str) -> pg.Surface | None:
    """为缺失专属 PNG 的新增图标生成 64×64 纯白透明剪影，统一染色缓存。"""
    w_col = (255, 255, 255, 255)
    cut = (0, 0, 0, 0)
    if name == "shovel":
        surf = pg.Surface((64, 64), pg.SRCALPHA)
        pg.draw.line(surf, w_col, (44, 10), (54, 20), 6)
        pg.draw.line(surf, w_col, (49, 15), (27, 37), 6)
        pg.draw.polygon(
            surf,
            w_col,
            [(30, 30), (35, 35), (24, 52), (10, 54), (12, 40)],
        )
        pg.draw.circle(surf, w_col, (44, 10), 3)
        pg.draw.circle(surf, w_col, (54, 20), 3)
        return surf
    if name == "book":
        surf = pg.Surface((64, 64), pg.SRCALPHA)
        pg.draw.rect(surf, w_col, (12, 8, 40, 48), border_radius=6)
        pg.draw.rect(surf, cut, (18, 12, 3, 40))
        pg.draw.rect(surf, cut, (26, 18, 18, 4), border_radius=2)
        pg.draw.rect(surf, cut, (26, 26, 14, 4), border_radius=2)
        pg.draw.polygon(surf, cut, [(38, 42), (46, 42), (46, 56), (42, 51), (38, 56)])
        return surf
    if name == "warning":
        surf = pg.Surface((64, 64), pg.SRCALPHA)
        pg.draw.polygon(surf, w_col, [(32, 8), (58, 54), (6, 54)])
        pg.draw.circle(surf, w_col, (32, 12), 4)
        pg.draw.circle(surf, w_col, (54, 52), 4)
        pg.draw.circle(surf, w_col, (10, 52), 4)
        pg.draw.rect(surf, cut, (29, 22, 6, 18), border_radius=3)
        pg.draw.circle(surf, cut, (32, 46), 4)
        return surf
    if name == "step":
        surf = pg.Surface((64, 64), pg.SRCALPHA)
        pg.draw.rect(surf, w_col, (11, 14, 7, 36), border_radius=3)
        pg.draw.polygon(surf, w_col, [(25, 14), (53, 32), (25, 50)])
        return surf
    return None


@lru_cache(maxsize=128)
def _load_icon_raw(name: str) -> pg.Surface | None:
    """优先从 assets/forge/ui/icons/ 读取 crisp 24×24 像素图标，缺失时回退旧图标或程序剪影。"""
    forge_name = _FORGE_ICON_MAP.get(name, name)
    forge_path = _assets_forge_ui_dir() / "icons" / f"{forge_name}.png"
    if forge_path.is_file():
        try:
            return _to_rgba(pg.image.load(str(forge_path)))
        except (pg.error, OSError):
            pass

    legacy_path = assets_ui_dir() / "icons" / f"{name}.png"
    if legacy_path.is_file():
        try:
            return _to_rgba(pg.image.load(str(legacy_path)))
        except (pg.error, OSError):
            return None
    return _procedural_icon_raw(name)


def tint_surface(surface: pg.Surface, color: ColorLike) -> pg.Surface:
    """保留原始 alpha 通道，对表面按目标 RGB 进行乘法染色。"""
    tinted = surface.copy()
    r, g, b = _rgb(color)
    tinted.fill((r, g, b, 255), special_flags=pg.BLEND_RGBA_MULT)
    return tinted


def _unpack_border(border: BorderSpec) -> tuple[int, int, int, int]:
    if isinstance(border, int):
        return (border, border, border, border)
    return border


def _nine_slice_impl(
    src: pg.Surface,
    width: int,
    height: int,
    src_border: BorderSpec,
    dst_border: BorderSpec | None = None,
    *,
    crisp: bool = False,
) -> pg.Surface:
    """支持独立源/目标切边宽度的 9-slice 缩放，pixel-art 模式下使用最近邻避免边线发糊。"""
    w = max(2, int(width))
    h = max(2, int(height))
    sw, sh = src.get_size()
    sbl, sbt, sbr, sbb = _unpack_border(src_border)
    dbl, dbt, dbr, dbb = _unpack_border(src_border if dst_border is None else dst_border)

    sbl = min(max(0, sbl), sw // 2 - 1)
    sbr = min(max(0, sbr), sw - sbl - 1)
    sbt = min(max(0, sbt), sh // 2 - 1)
    sbb = min(max(0, sbb), sh - sbt - 1)

    dbl = min(max(0, dbl), w // 2)
    dbr = min(max(0, dbr), w - dbl)
    dbt = min(max(0, dbt), h // 2)
    dbb = min(max(0, dbb), h - dbt)

    mid_sw = max(1, sw - sbl - sbr)
    mid_sh = max(1, sh - sbt - sbb)
    mid_dw = max(0, w - dbl - dbr)
    mid_dh = max(0, h - dbt - dbb)

    out = pg.Surface((w, h), pg.SRCALPHA)
    scaler = pg.transform.scale if crisp else pg.transform.smoothscale

    def _blit_patch(sx: int, sy: int, pw: int, ph: int, dx: int, dy: int, dw: int, dh: int) -> None:
        if pw <= 0 or ph <= 0 or dw <= 0 or dh <= 0:
            return
        sub = src.subsurface(pg.Rect(sx, sy, pw, ph))
        if (pw, ph) != (dw, dh):
            sub = scaler(sub, (dw, dh))
        out.blit(sub, (dx, dy))

    # 四角
    _blit_patch(0, 0, sbl, sbt, 0, 0, dbl, dbt)
    _blit_patch(sw - sbr, 0, sbr, sbt, w - dbr, 0, dbr, dbt)
    _blit_patch(0, sh - sbb, sbl, sbb, 0, h - dbb, dbl, dbb)
    _blit_patch(sw - sbr, sh - sbb, sbr, sbb, w - dbr, h - dbb, dbr, dbb)
    # 四边
    _blit_patch(sbl, 0, mid_sw, sbt, dbl, 0, mid_dw, dbt)
    _blit_patch(sbl, sh - sbb, mid_sw, sbb, dbl, h - dbb, mid_dw, dbb)
    _blit_patch(0, sbt, sbl, mid_sh, 0, dbt, dbl, mid_dh)
    _blit_patch(sw - sbr, sbt, sbr, mid_sh, w - dbr, dbt, dbr, mid_dh)
    # 中心
    _blit_patch(sbl, sbt, mid_sw, mid_sh, dbl, dbt, mid_dw, mid_dh)
    return out


def nine_slice(
    src: pg.Surface,
    width: int,
    height: int,
    border: BorderSpec = 12,
) -> pg.Surface:
    """对任意 UI 皮肤执行 9-slice 拉伸，保持四角圆角/铆钉与底边倒角不变形。"""
    return _nine_slice_impl(src, width, height, border, border, crisp=False)


def _draw_forged_bevel(
    surface: pg.Surface,
    width: int,
    height: int,
    fill_rgb: tuple[int, int, int],
    border_rgb: tuple[int, int, int],
    *,
    top_hi_rgb: tuple[int, int, int] | None = None,
    bot_shade_rgb: tuple[int, int, int] | None = None,
    rivet_rgb: tuple[int, int, int] | None = None,
    pressed: bool = False,
    chamfer: int = 2,
) -> None:
    """在透明表面绘制 crisp 锻造金属倒角按钮（用于熔金 CTA、危险与禁用态，统一像素风格）。"""
    rad = min(4, max(2, chamfer))
    outline = _rgb(_OUTLINE)
    top_fill = (
        fill_rgb
        if pressed
        else (min(255, fill_rgb[0] + 10), min(255, fill_rgb[1] + 9), min(255, fill_rgb[2] + 6))
    )
    bot_fill = (
        max(0, fill_rgb[0] - 12),
        max(0, fill_rgb[1] - 10),
        max(0, fill_rgb[2] - 8),
    )

    rect(surface, outline, (0, 0, width, height), rad)
    if width <= 4 or height <= 4:
        return

    inner = pg.Rect(1, 1, width - 2, height - 2)
    rect(surface, bot_fill, inner, max(1, rad - 1))

    # 上下微弱金属光泽渐变条
    body_h = max(1, inner.height - 2)
    half_h = max(1, body_h // 2)
    if not pressed:
        rect(surface, top_fill, (2, 2, width - 4, half_h), max(0, rad - 2))
    else:
        rect(surface, bot_fill, (2, 2, width - 4, half_h), max(0, rad - 2))

    # 1px 金属边框（顶边高光 / 底边压暗形成锻压立体感）
    rect(surface, border_rgb, inner, max(1, rad - 1), 1)
    if top_hi_rgb is not None and not pressed and width > 10:
        ln(surface, top_hi_rgb, (3, 2), (width - 4, 2), 1)
    if bot_shade_rgb is not None and width > 10:
        by = height - 3 if not pressed else 2
        ln(surface, bot_shade_rgb, (3, by), (width - 4, by), 1)

    # 四角 2×2 锻造铆钉，与 panel_brass / button_hover 视觉语言对齐
    if rivet_rgb is not None and width >= 30 and height >= 24:
        for rx, ry in (
            (4, 4),
            (width - 6, 4),
            (4, height - 6),
            (width - 6, height - 6),
        ):
            pg.draw.rect(surface, rivet_rgb, (rx, ry, 2, 2))


def _darken_surface(src: pg.Surface, factor: float) -> pg.Surface:
    c = max(0, min(255, round(255 * factor)))
    return tint_surface(src, (c, c, c))


@lru_cache(maxsize=512)
def _cached_forge_button_skin(
    style: str,
    state: str,
    width: int,
    height: int,
    fill_rgb: tuple[int, int, int],
    border_rgb: tuple[int, int, int],
    selected: bool,
) -> pg.Surface | None:
    """生成并缓存 Bundle C 锻造按钮表面；核心像素皮肤缺失时返回 None 以触发回退。"""
    if _load_forge_ui_raw("button_idle.png") is None:
        return None

    out = pg.Surface((width, height), pg.SRCALPHA)
    pressed = state == "pressed"
    hover = state == "hover"

    if style == "main":
        _draw_forged_bevel(
            out,
            width,
            height,
            fill_rgb,
            border_rgb,
            top_hi_rgb=_rgb(_FORGE_GOLD_EDGE_HI if hover else _FORGE_GOLD_EDGE),
            bot_shade_rgb=_rgb(_FORGE_GOLD_SHADE),
            rivet_rgb=_rgb(_FORGE_GOLD_RIVET),
            pressed=pressed,
            chamfer=3,
        )
        return out

    if style == "gold":
        _draw_forged_bevel(
            out,
            width,
            height,
            fill_rgb,
            border_rgb,
            top_hi_rgb=_rgb("#ffe8b8" if hover else "#ffd891"),
            bot_shade_rgb=_rgb("#94601b"),
            rivet_rgb=_rgb("#7c4d14"),
            pressed=pressed,
            chamfer=3,
        )
        return out

    if style == "danger":
        _draw_forged_bevel(
            out,
            width,
            height,
            fill_rgb,
            border_rgb,
            top_hi_rgb=_rgb("#ffa3aa" if hover else "#e8545f"),
            bot_shade_rgb=_rgb("#3d1218"),
            rivet_rgb=_rgb("#b03a44"),
            pressed=pressed,
            chamfer=3,
        )
        return out

    if style == "disabled":
        _draw_forged_bevel(
            out,
            width,
            height,
            fill_rgb,
            border_rgb,
            top_hi_rgb=None,
            bot_shade_rgb=None,
            rivet_rgb=None,
            pressed=False,
            chamfer=2,
        )
        return out

    # normal / selected / ghost 直接复用 crisp 锻造 9-slice 铁石与黄铜贴图
    if style == "selected":
        src = _load_forge_ui_raw("button_active.png") or _load_forge_ui_raw("button_idle.png")
        sb, db = _FORGE_BUTTON_SPECS["button_active.png"]
        if src is not None:
            sliced = _nine_slice_impl(src, width, height, sb, db, crisp=True)
            if hover:
                lift = pg.Surface((width, height), pg.SRCALPHA)
                lift.fill((255, 224, 176, 26))
                sliced.blit(lift, (0, 0))
            elif pressed:
                sliced = _darken_surface(sliced, 0.86)
            out.blit(sliced, (0, 0))
            return out

    if style == "ghost":
        key = "button_idle.png" if hover else "tab_idle.png"
        src = _load_forge_ui_raw(key) or _load_forge_ui_raw("button_idle.png")
        sb, db = _FORGE_BUTTON_SPECS[key]
        if src is not None:
            sliced = _nine_slice_impl(src, width, height, sb, db, crisp=True)
            if pressed:
                sliced = _darken_surface(sliced, 0.82)
            out.blit(sliced, (0, 0))
            if hover and width > 6 and height > 6:
                rect(out, _rgb(_BRASS_EDGE), (1, 1, width - 2, height - 2), 2, 1)
            return out

    # normal
    key = "button_hover.png" if hover else "button_idle.png"
    src = _load_forge_ui_raw(key) or _load_forge_ui_raw("button_idle.png")
    sb, db = _FORGE_BUTTON_SPECS[key]
    if src is not None:
        sliced = _nine_slice_impl(src, width, height, sb, db, crisp=True)
        if pressed:
            sliced = _darken_surface(sliced, 0.82)
            out.blit(sliced, (0, 0))
            rect(out, _rgb(_BRASS_BORDER), (1, 1, width - 2, height - 2), 2, 1)
        else:
            out.blit(sliced, (0, 0))
        if selected and width > 6 and height > 6:
            rect(out, _rgb(_BRASS_BORDER), (1, 1, width - 2, height - 2), 2, 1)
        return out
    return None


@lru_cache(maxsize=512)
def _cached_button_skin(
    skin_name: str,
    width: int,
    height: int,
    tint_rgb: tuple[int, int, int],
    border_rgb: tuple[int, int, int] | None,
    border_spec: tuple[int, int, int, int],
) -> pg.Surface | None:
    """旧版 Kenney 按钮 9-slice 染色缓存（仅当锻造素材缺失时回退调用）。"""
    src = _load_skin_raw(skin_name, normalize=True)
    if src is None:
        return None
    sliced = nine_slice(src, width, height, border_spec)
    result = tint_surface(sliced, tint_rgb)
    if border_rgb is not None:
        rect(result, border_rgb, (0, 0, width, height), min(8, height // 4), 1)
    return result


@lru_cache(maxsize=256)
def _cached_forge_panel_skin(
    style: str,
    width: int,
    height: int,
    border_rgb: tuple[int, int, int],
    custom_border: bool,
    alpha: int,
) -> pg.Surface | None:
    """加载并缓存 Bundle C 锻造 9-slice 面板；文件缺失时返回 None。"""
    spec = _FORGE_PANEL_SPECS.get(style, _FORGE_PANEL_SPECS["panel"])
    filename, sb, db, rim = spec
    src = _load_forge_ui_raw(filename)
    if src is None:
        return None
    out = _nine_slice_impl(src, width, height, sb, db, crisp=True)

    # 仅在调用方显式覆写边框颜色（或 tooltip/callout 需要高亮语义边框）时沿铁框内沿描边。
    if custom_border and width > rim * 2 + 4 and height > rim * 2 + 4:
        rect(out, border_rgb, (rim, rim, width - rim * 2, height - rim * 2), 2, 1)
    if alpha < 255:
        out.set_alpha(alpha)
    return out


@lru_cache(maxsize=256)
def _cached_panel_skin(
    width: int,
    height: int,
    fill_rgb: tuple[int, int, int],
    border_rgb: tuple[int, int, int],
    alpha: int,
    radius: int,
) -> pg.Surface:
    """旧版面板 9-slice / 纯色几何降级缓存。"""
    out = pg.Surface((width, height), pg.SRCALPHA)
    flat = _load_skin_raw("panel_flat.png", normalize=True)
    if flat is not None:
        body = tint_surface(nine_slice(flat, width, height, (12, 12, 12, 12)), fill_rgb)
        out.blit(body, (0, 0))
    else:
        rect(out, fill_rgb, (0, 0, width, height), radius)
    hi_w = max(0, width - 24)
    if hi_w > 8 and height >= 36:
        ln(out, (255, 232, 194, 24), (12, 2), (width - 12, 2), 1)
    rect(out, border_rgb, (0, 0, width, height), radius, 1)
    if alpha < 255:
        out.set_alpha(alpha)
    return out


@lru_cache(maxsize=32)
def _cached_modal_shadow(width: int, height: int, radius: int) -> pg.Surface:
    """缓存弹窗外投影，避免每帧分配大块 SRCALPHA 表面。"""
    shadow = pg.Surface((width + 14, height + 14), pg.SRCALPHA)
    rect(shadow, (0, 0, 0, 118), (0, 0, width + 14, height + 14), max(4, radius + 4))
    return shadow


@lru_cache(maxsize=8)
def _cached_scrim(width: int, height: int, alpha: int) -> pg.Surface:
    """缓存全屏模态暗幕遮罩，避免每帧分配 1280×800 SRCALPHA 表面。"""
    shade = pg.Surface((width, height), pg.SRCALPHA)
    shade.fill((6, 8, 13, max(0, min(255, int(alpha)))))
    return shade


@lru_cache(maxsize=128)
def _cached_divider_strip(
    width: int,
    ornate: bool,
    color_rgb: tuple[int, int, int] | None,
) -> pg.Surface:
    """生成并缓存对称锻造分割线（修正素材原图菱形偏右问题，任意宽度严格居中）。"""
    w = max(8, int(width))
    h = 12 if ornate else 6
    out = pg.Surface((w, h), pg.SRCALPHA)

    src_name = "divider_ornate.png" if ornate else "divider_h.png"
    src = _load_forge_ui_raw(src_name)
    brass_hi = color_rgb or _rgb("#d9ab5b" if ornate else "#8f754c")
    iron_lo = _rgb("#4e5668")
    dark_bg = _rgb(_OUTLINE)

    mid_y = h // 2
    if src is not None:
        # 从原图左侧干净直线段采样铁/黄铜横杆颜色并居中铺满。
        sh = src.get_height()
        rail_slice = src.subsurface(pg.Rect(0, 0, min(32, src.get_width()), sh))
        scaled_h = min(h, 8 if ornate else 6)
        rail = pg.transform.scale(rail_slice, (w, scaled_h))
        if color_rgb is not None:
            rail = tint_surface(rail, color_rgb)
        out.blit(rail, (0, (h - scaled_h) // 2))
    else:
        ln(out, iron_lo, (0, mid_y + 1), (w - 1, mid_y + 1), 1)
        ln(out, brass_hi, (0, mid_y), (w - 1, mid_y), 1)

    # 左右对称暗铁端帽
    pg.draw.rect(out, brass_hi, (0, mid_y - 1, 2, 2))
    pg.draw.rect(out, brass_hi, (w - 2, mid_y - 1, 2, 2))

    if ornate and w >= 28:
        cx = w // 2
        # 居中菱形徽章（带深色镂空底衬，防止与横杆叠成糊块）
        pg.draw.rect(out, dark_bg, (cx - 7, 0, 14, h))
        diamond_outer = [(cx, 0), (cx + 6, mid_y), (cx, h - 1), (cx - 6, mid_y)]
        pg.draw.polygon(out, brass_hi, diamond_outer)
        pg.draw.polygon(out, dark_bg, diamond_outer, 1)
        pg.draw.rect(out, _rgb(_FORGE_GOLD_EDGE), (cx - 1, mid_y - 1, 2, 2))
        # 两侧翼点
        for ox in (-10, 9):
            if 2 <= cx + ox <= w - 4:
                pg.draw.rect(out, brass_hi, (cx + ox, mid_y - 1, 2, 2))
    return out


def draw_divider(
    surface: pg.Surface,
    x: int,
    y: int,
    w: int,
    ornate: bool = False,
    *,
    color: ColorLike | None = None,
) -> pg.Rect:
    """绘制锻造铁石/黄铜水平分割线；ornate=True 时附带严格居中的菱形锻徽。"""
    width = max(8, int(w))
    c_rgb = _rgb(color) if color is not None else None
    strip = _cached_divider_strip(width, bool(ornate), c_rgb)
    dest = strip.get_rect(midleft=(round(x), round(y)))
    surface.blit(strip, dest.topleft)
    return dest


def _draw_outlined_text(
    surface: pg.Surface,
    text: str,
    cx: int,
    cy: int,
    size: int,
    color: ColorLike,
    *,
    bold: bool = True,
    align: str = "center",
    outline: ColorLike = _OUTLINE,
) -> None:
    """绘制带 1px 深色描边的清晰像素感文字，保证在亮金与暗铁底色上均清晰可读。"""
    for ox, oy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        txt(surface, text, cx + ox, cy + oy, size, outline, bold, align)
    txt(surface, text, cx, cy, size, color, bold, align)


def draw_hp_gauge(
    surface: pg.Surface,
    rect_like: RectLike,
    current: int | float,
    maximum: int | float,
    label_text: str | None = None,
) -> pg.Rect:
    """绘制炉心熔金生命条（金→琥珀→深红连续过渡、细微刻度齿、精确数值如 20/20）。"""
    box = pg.Rect(rect_like)
    max_val = max(1.0, float(maximum))
    cur_val = max(0.0, min(max_val, float(current)))
    ratio = clamp01(cur_val / max_val)

    def _fmt_num(v: float) -> str:
        return str(round(v)) if abs(v - round(v)) < 1e-6 else f"{v:.1f}"

    readout = f"{_fmt_num(cur_val)}/{_fmt_num(max_val)}"

    # 根据剩余生命比例在 熔金 → 炉火琥珀 → 余烬深红 之间平滑过渡。
    gold_main = _rgb(_FORGE_GOLD)
    gold_hi = _rgb(_FORGE_GOLD_EDGE)
    gold_lo = _rgb("#c9781f")
    amber_main = _rgb("#ff8c3a")
    amber_hi = _rgb("#ffc078")
    amber_lo = _rgb("#b54e1a")
    red_main = _rgb("#e04856")
    red_hi = _rgb("#ff8c95")
    red_lo = _rgb("#8c1e2a")

    if ratio >= 0.65:
        t = (ratio - 0.65) / 0.35
        fill_c = _lerp_rgb(amber_main, gold_main, t)
        hi_c = _lerp_rgb(amber_hi, gold_hi, t)
        lo_c = _lerp_rgb(amber_lo, gold_lo, t)
    elif ratio >= 0.33:
        t = (ratio - 0.33) / 0.32
        fill_c = _lerp_rgb(red_main, amber_main, t)
        hi_c = _lerp_rgb(red_hi, amber_hi, t)
        lo_c = _lerp_rgb(red_lo, amber_lo, t)
    else:
        fill_c, hi_c, lo_c = red_main, red_hi, red_lo

    # 锻铁凹槽外壳
    rect(surface, _OUTLINE, box, 4)
    if box.width > 4 and box.height > 4:
        rect(surface, _SLATE_TROUGH, (box.x + 1, box.y + 1, box.width - 2, box.height - 2), 3)
        rect(surface, _EDGE_BTN, (box.x + 1, box.y + 1, box.width - 2, box.height - 2), 3, 1)

    inner = pg.Rect(box.x + 3, box.y + 3, max(0, box.width - 6), max(0, box.height - 6))
    if inner.width > 0 and inner.height > 0:
        fill_w = round(inner.width * ratio)
        if fill_w > 0:
            pg.draw.rect(surface, lo_c, (inner.x, inner.y, fill_w, inner.height), border_radius=2)
            core_h = max(1, inner.height - 3)
            pg.draw.rect(surface, fill_c, (inner.x, inner.y, fill_w, core_h), border_radius=2)
            if inner.height >= 8 and fill_w >= 4:
                pg.draw.rect(surface, hi_c, (inner.x + 1, inner.y + 1, fill_w - 2, 2))
            # 前缘炽亮火星竖线（生命条未空且未满时凸显熔铸推进感）
            if 2 < fill_w < inner.width - 1:
                pg.draw.rect(
                    surface,
                    _rgb("#fff3c4"),
                    (inner.x + fill_w - 2, inner.y, 2, inner.height),
                )

        # 细微像素刻度齿（优先按 5 HP 等分；过高血量回退至 4 等分，避免杂乱）
        if max_val <= 30 and max_val >= 8:
            step_hp = 5.0
            tick_count = int(max_val // step_hp)
            tick_fracs = [
                (i * step_hp) / max_val
                for i in range(1, tick_count + 1)
                if (i * step_hp) < max_val - 1e-6
            ]
        else:
            tick_fracs = [0.25, 0.5, 0.75]
        for tf in tick_fracs:
            tx = inner.x + round(inner.width * tf)
            if inner.x + 6 < tx < inner.right - 6:
                ln(
                    surface,
                    _rgb("#0e1118"),
                    (tx, inner.y),
                    (tx, inner.y + max(3, inner.height // 3)),
                    1,
                )
                ln(
                    surface,
                    _rgb("#0e1118"),
                    (tx, inner.bottom - max(3, inner.height // 3)),
                    (tx, inner.bottom - 1),
                    1,
                )

    fsize = max(TYPO["micro"], min(TYPO["body"] - 1, box.height - 6))
    if label_text and box.width >= 110:
        _draw_outlined_text(
            surface,
            str(label_text),
            box.x + 8,
            box.centery,
            fsize,
            _BRASS_INK if ratio > 0.33 else "#ffd6da",
            bold=True,
            align="left",
        )
        _draw_outlined_text(
            surface,
            readout,
            box.right - 8,
            box.centery,
            fsize,
            _INK_BRIGHT,
            bold=True,
            align="right",
        )
    else:
        _draw_outlined_text(
            surface,
            readout,
            box.centerx,
            box.centery,
            fsize,
            _INK_BRIGHT,
            bold=True,
            align="center",
        )
    return box


@lru_cache(maxsize=512)
def _cached_icon(
    name: str,
    size: int,
    rgb: tuple[int, int, int],
) -> pg.Surface | None:
    raw = _load_icon_raw(name)
    if raw is None:
        return None
    rw, rh = raw.get_size()
    if (rw, rh) == (size, size):
        scaled = raw
    elif size >= rw and size % rw == 0 and rh == rw:
        scaled = pg.transform.scale(raw, (size, size))
    else:
        scaled = pg.transform.smoothscale(raw, (size, size))
    return tint_surface(scaled, rgb)


def icon_surface(
    name: str,
    size: int = 20,
    color: ColorLike = _INK,
) -> pg.Surface | None:
    """获取指定名称与尺寸的染色图标表面；素材缺失时返回 None。"""
    sz = max(8, int(size))
    return _cached_icon(name, sz, _rgb(color))


def draw_icon(
    surface: pg.Surface,
    name: str,
    cx: int,
    cy: int,
    size: int = 20,
    color: ColorLike = _INK,
) -> bool:
    """以 (cx, cy) 为中心绘制图标；素材缺失时降级为紧凑几何占位符且不抛异常。"""
    surf = icon_surface(name, size=size, color=color)
    if surf is not None:
        surface.blit(surf, surf.get_rect(center=(round(cx), round(cy))))
        return True
    r = max(4, size // 3)
    pg.draw.circle(surface, _rgb(color), (round(cx), round(cy)), r, 2)
    return False


def draw_panel(
    surface: pg.Surface,
    rect_like: RectLike,
    *,
    style: str = "panel",
    accent: ColorLike | None = None,
    alpha: int = 255,
    border_color: ColorLike | None = None,
    radius: int | None = None,
) -> pg.Rect:
    """绘制 Bundle C 锻造 9-slice 面板/卡片/弹窗/提示框，可选顶部主题光条。"""
    box = pg.Rect(rect_like)
    fill_c, default_border, default_rad = _PANEL_PALETTES.get(style, _PANEL_PALETTES["panel"])
    eff_border = border_color or (
        accent if style in ("tooltip", "callout") and accent else default_border
    )
    eff_rad = default_rad if radius is None else radius
    clamped_alpha = max(0, min(255, int(alpha)))
    custom_border = border_color is not None or (
        style in ("tooltip", "callout") and accent is not None
    )

    if style == "modal":
        shadow = _cached_modal_shadow(box.width, box.height, eff_rad)
        surface.blit(shadow, (box.x - 7, box.y - 4))

    forge_surf = _cached_forge_panel_skin(
        style,
        box.width,
        box.height,
        _rgb(eff_border),
        custom_border,
        clamped_alpha,
    )
    if forge_surf is not None:
        surface.blit(forge_surf, box.topleft)
    else:
        panel_surf = _cached_panel_skin(
            box.width,
            box.height,
            _rgb(fill_c),
            _rgb(eff_border),
            clamped_alpha,
            eff_rad,
        )
        surface.blit(panel_surf, box.topleft)

    if accent is not None and style not in ("tooltip", "callout") and box.width >= 80:
        bar_w = min(124, max(42, box.width // 4))
        rect(surface, accent, (box.x + 22, box.y + 1, bar_w, 2), 1)
    return box


def _draw_fallback_button(
    surface: pg.Surface,
    box: pg.Rect,
    fill: str,
    border: str,
    *,
    pressed: bool,
    selected: bool,
) -> None:
    rad = min(4, max(2, box.height // 8))
    rgb = _rgb(fill)
    if not pressed:
        shadow_col = (max(0, rgb[0] - 42), max(0, rgb[1] - 42), max(0, rgb[2] - 42))
        rect(surface, shadow_col, box, rad)
        face = pg.Rect(box.x, box.y, box.width, max(4, box.height - 2))
        rect(surface, fill, face, rad)
        if box.width > 12:
            ln(surface, (255, 240, 200), (box.x + 4, box.y + 2), (box.right - 4, box.y + 2), 1)
    else:
        rect(surface, fill, (box.x, box.y + 1, box.width, max(4, box.height - 1)), rad)
    rect(surface, border, box, rad, 2 if selected else 1)


def draw_button(
    surface: pg.Surface,
    rect_like: RectLike,
    title: str = "",
    *,
    style: str = "normal",
    hover: bool = False,
    pressed: bool = False,
    enabled: bool = True,
    selected: bool = False,
    icon: str | None = None,
    icon_size: int | None = None,
    font_size: int = 15,
    badge: str | None = None,
    badge_color: ColorLike | None = None,
    subtitle: str | None = None,
    align: str = "center",
) -> pg.Rect:
    """绘制锻造铁石与熔金 CTA 按钮：支持纯图标、图标+短文案、角标、副标题与悬停/按下反馈。"""
    box = pg.Rect(rect_like)
    eff_style = (
        "disabled" if not enabled else ("selected" if selected and style == "normal" else style)
    )
    palette = _BUTTON_PALETTES.get(eff_style, _BUTTON_PALETTES["normal"])
    state = "idle" if not enabled else ("pressed" if pressed else ("hover" if hover else "idle"))
    fill_c, border_c, fg_c, sub_c = palette[state]

    forge_skin = _cached_forge_button_skin(
        eff_style,
        state,
        box.width,
        box.height,
        _rgb(fill_c),
        _rgb(border_c),
        selected,
    )
    if forge_skin is not None:
        surface.blit(forge_skin, box.topleft)
    else:
        is_square = abs(box.width - box.height) <= 10 and box.width <= 76
        if eff_style in ("ghost", "disabled"):
            skin_file = "panel_flat.png" if is_square else "btn_rect_pressed.png"
            border_spec = (12, 12, 12, 12)
        elif pressed:
            skin_file = "btn_square_pressed.png" if is_square else "btn_rect_pressed.png"
            border_spec = (12, 12, 12, 12)
        else:
            skin_file = "btn_square_gloss.png" if is_square else "btn_rect_gloss.png"
            border_spec = (14, 14, 14, 18)
        border_rgb = (
            _rgb(border_c)
            if (eff_style in ("normal", "ghost", "selected", "disabled") or selected)
            else None
        )
        skin = _cached_button_skin(
            skin_file,
            box.width,
            box.height,
            _rgb(fill_c),
            border_rgb,
            border_spec,
        )
        if skin is not None:
            surface.blit(skin, box.topleft)
            if selected:
                rect(surface, border_c, box, min(4, box.height // 8), 2)
        else:
            _draw_fallback_button(
                surface, box, fill_c, border_c, pressed=pressed, selected=selected
            )

    y_shift = 1 if pressed else 0
    cy = box.centery + y_shift
    compact = bool(title) and box.width <= 108
    eff_icon_sz = (
        icon_size
        if icon_size is not None
        else max(
            13,
            min(
                16 if compact else 24,
                round(box.height * (0.48 if not title else (0.38 if compact else 0.42))),
            ),
        )
    )

    on_light_cta = eff_style in ("main", "gold")
    b_fill = _GOLD_INK if on_light_cta else "#141821"
    default_b_accent = _FORGE_GOLD_HI if on_light_cta else _FORGE_GOLD

    # 情况 1：纯图标按钮（右上角角标避免遮挡中心图标）
    if icon and not title:
        if badge:
            b_surf = label(badge, TYPO["micro"], _INK, True)
            micro_w = max(16, b_surf.get_width() + 8)
            micro_h = 15
            b_rect = pg.Rect(box.right - micro_w - 3, box.y + 3 + y_shift, micro_w, micro_h)
            b_accent = badge_color or default_b_accent
            draw_icon(
                surface,
                icon,
                box.centerx - 3,
                cy + 2,
                size=min(eff_icon_sz, max(14, box.height - 18)),
                color=fg_c,
            )
            rect(surface, b_fill, b_rect, 4)
            rect(surface, b_accent, b_rect, 4, 1)
            txt(surface, badge, *b_rect.center, TYPO["micro"], b_accent, True, "center")
        else:
            draw_icon(surface, icon, box.centerx, cy, size=eff_icon_sz, color=fg_c)
        return box

    # 角标（紧凑锻铁胶囊，如「推荐」「F2」「H」）；紧凑按钮自动收紧留白防截断。
    pad_x = 7 if compact else 12
    badge_pad = 10 if compact else 14
    badge_margin = 5 if compact else 8
    badge_w = 0
    if badge:
        b_surf = label(badge, TYPO["micro"], _INK, True)
        badge_w = b_surf.get_width() + badge_pad
        badge_h = 18 if compact else 20
        b_rect = pg.Rect(
            box.right - badge_w - badge_margin,
            box.y + (box.height - badge_h) // 2 + y_shift,
            badge_w,
            badge_h,
        )
        b_accent = badge_color or default_b_accent
        rect(surface, b_fill, b_rect, 4)
        rect(surface, b_accent, b_rect, 4, 1)
        txt(surface, badge, *b_rect.center, TYPO["micro"], b_accent, True, "center")

    content_right = box.right - (badge_w + badge_margin + (4 if compact else 6) if badge else pad_x)
    content_left = box.x + pad_x

    # 情况 2：带短副标题的双行按钮（用于「继续游戏」等关键入口）
    if subtitle:
        text_x = content_left
        if icon:
            draw_icon(
                surface, icon, content_left + eff_icon_sz // 2 + 4, cy, size=eff_icon_sz, color=fg_c
            )
            text_x = content_left + eff_icon_sz + 14
        avail_w = max(24, content_right - text_x)
        txt(
            surface,
            title,
            text_x,
            box.y + round(box.height * 0.35) + y_shift,
            font_size,
            fg_c,
            True,
            "left",
            avail_w,
            ellipsis=True,
        )
        txt(
            surface,
            subtitle,
            text_x,
            box.y + round(box.height * 0.70) + y_shift,
            max(TYPO["micro"], font_size - 4),
            sub_c,
            False,
            "left",
            avail_w,
            ellipsis=True,
        )
        return box

    # 情况 3：单行文本 或 图标 + 单行短文本
    if icon and title:
        gap = 4 if compact else 7
        t_surf = label(title, font_size, fg_c, True)
        max_tw = max(16, content_right - content_left - eff_icon_sz - gap)
        drawn_tw = min(t_surf.get_width(), max_tw)
        total_w = eff_icon_sz + gap + drawn_tw
        if align == "left":
            start_x = content_left + (2 if compact else 4)
        else:
            area_cx = (content_left + content_right) // 2
            start_x = max(content_left, area_cx - total_w // 2)
        draw_icon(surface, icon, start_x + eff_icon_sz // 2, cy, size=eff_icon_sz, color=fg_c)
        txt(
            surface,
            title,
            start_x + eff_icon_sz + gap,
            cy,
            font_size,
            fg_c,
            True,
            "left",
            max_tw,
            ellipsis=True,
        )
    elif title:
        avail_w = max(20, content_right - content_left)
        if align == "left":
            txt(
                surface,
                title,
                content_left + (2 if compact else 4),
                cy,
                font_size,
                fg_c,
                True,
                "left",
                avail_w,
                ellipsis=True,
            )
        else:
            txt(
                surface,
                title,
                (content_left + content_right) // 2,
                cy,
                font_size,
                fg_c,
                True,
                "center",
                avail_w,
                ellipsis=True,
            )
    return box


def draw_icon_button(
    surface: pg.Surface,
    rect_like: RectLike,
    icon: str,
    *,
    style: str = "normal",
    hover: bool = False,
    pressed: bool = False,
    enabled: bool = True,
    selected: bool = False,
    badge: str | None = None,
    icon_size: int | None = None,
) -> pg.Rect:
    """绘制紧凑型纯图标按钮（常用于顶栏、静音、设置、存档、撤销/重做等）。"""
    return draw_button(
        surface,
        rect_like,
        "",
        style=style,
        hover=hover,
        pressed=pressed,
        enabled=enabled,
        selected=selected,
        icon=icon,
        icon_size=icon_size,
        badge=badge,
    )


def draw_tooltip(
    surface: pg.Surface,
    text: str,
    anchor: tuple[int, int],
    *,
    bounds: tuple[int, int] | None = None,
    accent: ColorLike = _FORGE_GOLD,
    font_size: int = 13,
    max_width: int = 380,
) -> pg.Rect:
    """绘制锻造风格轻量悬停提示条，支持 \\n 多行与省略号换行，避开画布边缘裁切。"""
    lim_w, lim_h = surface.get_size() if bounds is None else bounds
    pad_x, pad_y = 12, 8
    inner_max = max(40, min(max_width, lim_w - 16 - pad_x * 2))
    lines = wrap_text(str(text), font_size, False, inner_max, max_lines=4)
    line_surfs = [label(line, font_size, _INK, False) for line in lines]
    max_line_w = max((surf.get_width() for surf in line_surfs), default=0)
    line_h = max((surf.get_height() for surf in line_surfs), default=font_size + 2)
    gap = 4 if len(lines) > 1 else 0
    bw = min(lim_w - 16, max_line_w + pad_x * 2)
    bh = len(lines) * line_h + max(0, len(lines) - 1) * gap + pad_y * 2
    ax, ay = anchor
    x = max(8, min(lim_w - bw - 8, ax - bw // 2))
    y = ay - bh - 12
    if y < 8:
        y = min(lim_h - bh - 8, ay + 18)
    box = pg.Rect(x, y, bw, bh)
    draw_panel(
        surface, box, style="tooltip", accent=accent, alpha=248, border_color=accent, radius=4
    )
    if len(lines) == 1:
        txt(
            surface,
            lines[0],
            *box.center,
            font_size,
            _INK,
            False,
            "center",
            bw - pad_x * 2,
        )
    else:
        cur_y = box.y + pad_y + line_h // 2
        for line in lines:
            txt(
                surface,
                line,
                box.x + pad_x,
                cur_y,
                font_size,
                _INK,
                False,
                "left",
                bw - pad_x * 2,
            )
            cur_y += line_h + gap
    return box


def draw_rich_tooltip(
    surface: pg.Surface,
    title: str,
    lines: Sequence[str],
    anchor: tuple[int, int],
    *,
    accent: ColorLike = _FORGE_GOLD,
    bounds: tuple[int, int] | None = None,
    max_width: int = 280,
) -> pg.Rect:
    """绘制带标题、锻造分割线与多行正文的富文本悬停卡片，防挤压且自动避开画布边缘。"""
    lim_w, lim_h = surface.get_size() if bounds is None else bounds
    pad_x, pad_y = 12, 9
    inner_max = max(48, min(max_width - pad_x * 2, lim_w - 16 - pad_x * 2))
    title_text = truncate_text(str(title), TYPO["body"] - 1, True, inner_max)
    title_surf = label(title_text, TYPO["body"] - 1, accent, True)
    body_lines: list[str] = []
    for raw_line in lines:
        body_lines.extend(wrap_text(str(raw_line), TYPO["caption"], False, inner_max, max_lines=3))
    body_surfs = [label(line, TYPO["caption"], _INK, False) for line in body_lines]
    content_w = max([title_surf.get_width(), *(sf.get_width() for sf in body_surfs)], default=60)
    bw = min(lim_w - 16, content_w + pad_x * 2)
    title_h = title_surf.get_height()
    line_h = max((sf.get_height() for sf in body_surfs), default=16)
    div_h = 10 if body_lines else 0
    bh = pad_y * 2 + title_h + div_h + len(body_lines) * (line_h + 3)
    ax, ay = anchor
    x = max(8, min(lim_w - bw - 8, ax - bw // 2))
    y = ay - bh - 12
    if y < 8:
        y = min(lim_h - bh - 8, ay + 18)
    box = pg.Rect(x, y, bw, bh)
    draw_panel(
        surface, box, style="tooltip", accent=accent, alpha=250, border_color=accent, radius=4
    )
    txt(
        surface,
        title_text,
        box.x + pad_x,
        box.y + pad_y + title_h // 2,
        TYPO["body"] - 1,
        accent,
        True,
        "left",
        max(24, bw - pad_x * 2),
    )
    if body_lines:
        div_y = box.y + pad_y + title_h + 5
        draw_divider(surface, box.x + pad_x, div_y, max(12, bw - pad_x * 2), ornate=False)
        cur_y = div_y + 6 + line_h // 2
        for line in body_lines:
            txt(
                surface,
                line,
                box.x + pad_x,
                cur_y,
                TYPO["caption"],
                _INK,
                False,
                "left",
                max(24, bw - pad_x * 2),
            )
            cur_y += line_h + 3
    return box


def draw_pointer_arrow(
    surface: pg.Surface,
    x: int,
    y: int,
    direction: str = "down",
    *,
    size: int = 36,
    color: ColorLike | None = None,
    bob_phase: float = 0.0,
) -> pg.Rect:
    """绘制动态跳动熔金指向箭头，指向目标棋格或高亮按钮。"""
    dir_map = {
        "up": ("arrow_pointer_n.png", (0, -1)),
        "down": ("arrow_pointer_s.png", (0, 1)),
        "left": ("arrow_pointer_w.png", (-1, 0)),
        "right": ("arrow_pointer_e.png", (1, 0)),
    }
    filename, (dx, dy) = dir_map.get(direction, dir_map["down"])
    bob = round(math.sin(bob_phase * 5.0) * 5.0)
    cx = round(x + dx * bob)
    cy = round(y + dy * bob)

    surf: pg.Surface | None
    if color is None:
        raw = _load_skin_raw(filename, normalize=False)
        surf = pg.transform.smoothscale(raw, (size, size)) if raw is not None else None
    else:
        icon_name = f"arrow_{direction}" if direction in dir_map else "arrow_down"
        surf = icon_surface(icon_name, size=size, color=color)

    area = pg.Rect(0, 0, size, size)
    area.center = (cx, cy)
    if surf is not None:
        surface.blit(surf, area.topleft)
    else:
        col = _rgb(color or _FORGE_GOLD)
        half = size // 2
        if direction == "down":
            pts = [(cx, cy + half), (cx - half, cy - half // 2), (cx + half, cy - half // 2)]
        elif direction == "up":
            pts = [(cx, cy - half), (cx - half, cy + half // 2), (cx + half, cy + half // 2)]
        elif direction == "right":
            pts = [(cx + half, cy), (cx - half // 2, cy - half), (cx - half // 2, cy + half)]
        else:
            pts = [(cx - half, cy), (cx + half // 2, cy - half), (cx + half // 2, cy + half)]
        pg.draw.polygon(surface, col, pts)
    return area


def draw_callout(
    surface: pg.Surface,
    text: str,
    rect_like: RectLike,
    *,
    step_badge: str | None = None,
    accent: ColorLike = _FORGE_GOLD,
    icon: str | None = None,
) -> pg.Rect:
    """绘制单行紧凑锻铁黄铜教学气泡条（无长段落说明文字）。"""
    box = pg.Rect(rect_like)
    draw_panel(
        surface, box, style="callout", accent=accent, alpha=246, border_color=accent, radius=4
    )
    cur_x = box.x + 12
    if step_badge:
        b_surf = label(step_badge, 12, accent, True)
        bw = b_surf.get_width() + 14
        b_rect = pg.Rect(cur_x, box.centery - 11, bw, 22)
        rect(surface, "#141821", b_rect, 4)
        rect(surface, accent, b_rect, 4, 1)
        txt(surface, step_badge, *b_rect.center, 12, accent, True, "center")
        cur_x = b_rect.right + 10
    if icon:
        draw_icon(surface, icon, cur_x + 10, box.centery, size=18, color=accent)
        cur_x += 26
    avail_w = max(24, box.right - cur_x - 12)
    txt(surface, text, cur_x, box.centery, 14, _INK, True, "left", avail_w, ellipsis=True)
    return box


@lru_cache(maxsize=128)
def _cached_slider_part(
    skin_name: str,
    width: int,
    height: int,
    rgb: tuple[int, int, int],
    is_knob: bool,
) -> pg.Surface | None:
    raw = _load_skin_raw(skin_name, normalize=True)
    if raw is None:
        return None
    if is_knob:
        return tint_surface(pg.transform.smoothscale(raw, (width, height)), rgb)
    return tint_surface(nine_slice(raw, width, height, (6, 4, 6, 4)), rgb)


def slider_value_from_x(rect_like: RectLike, x: float) -> float:
    """将画布横坐标映射为 [0.0, 1.0] 滑条值，供点击与拖拽共用。"""
    box = pg.Rect(rect_like)
    return clamp01((x - box.x) / max(1, box.width))


def draw_slider(
    surface: pg.Surface,
    rect_like: RectLike,
    value: float,
    *,
    muted: bool = False,
    accent: ColorLike = _FORGE_GOLD,
) -> pg.Rect:
    """绘制锻造铁槽与黄铜滑块音量滑条，支持静音降饱和态。"""
    box = pg.Rect(rect_like)
    frac = clamp01(float(value))
    track_h = max(10, min(14, box.height))
    track_rect = pg.Rect(box.x, box.centery - track_h // 2, box.width, track_h)

    fill_col = _MUTED_DIM if muted else accent
    rect(surface, _OUTLINE, track_rect, 4)
    if track_rect.width > 4 and track_rect.height > 4:
        rect(
            surface,
            _SLATE_TROUGH,
            (track_rect.x + 1, track_rect.y + 1, track_rect.width - 2, track_rect.height - 2),
            3,
        )
        rect(
            surface,
            _EDGE_CARD,
            (track_rect.x + 1, track_rect.y + 1, track_rect.width - 2, track_rect.height - 2),
            3,
            1,
        )

    inner_w = max(0, track_rect.width - 4)
    fill_w = round(inner_w * frac)
    if fill_w > 0:
        fill_r = pg.Rect(track_rect.x + 2, track_rect.y + 2, fill_w, max(2, track_h - 4))
        rect(surface, fill_col, fill_r, 2)
        if not muted and fill_w >= 4 and fill_r.height >= 5:
            ln(
                surface,
                _FORGE_GOLD_EDGE,
                (fill_r.x + 1, fill_r.y + 1),
                (fill_r.right - 2, fill_r.y + 1),
                1,
            )

    knob_x = track_rect.x + 2 + fill_w
    knob_h = max(20, min(26, box.height + 6))
    knob_w = max(14, round(knob_h * 0.66))
    knob_rect = pg.Rect(0, 0, knob_w, knob_h)
    knob_rect.center = (knob_x, box.centery)
    knob_fill = _MUTED_DIM if muted else _FORGE_GOLD
    knob_edge = _EDGE_BTN if muted else _FORGE_GOLD_EDGE
    rect(surface, _OUTLINE, knob_rect, 3)
    rect(surface, knob_fill, (knob_rect.x + 1, knob_rect.y + 1, knob_w - 2, knob_h - 2), 2)
    rect(surface, knob_edge, (knob_rect.x + 1, knob_rect.y + 1, knob_w - 2, knob_h - 2), 2, 1)
    # 滑块中心防滑刻度槽
    ln(
        surface,
        _OUTLINE if muted else _GOLD_SUB,
        (knob_rect.centerx, knob_rect.y + 5),
        (knob_rect.centerx, knob_rect.bottom - 5),
        1,
    )
    return box


def draw_badge(
    surface: pg.Surface,
    x: int,
    y: int,
    text: str,
    *,
    color: ColorLike = _FORGE_GOLD,
    bg: ColorLike = "#181d27",
    icon: str | None = None,
    font_size: int = 12,
    height: int = 22,
    align: str = "left",
) -> pg.Rect:
    """绘制按字形实际宽度自适应的紧凑锻铁徽章，支持可选前置图标与左/中/右锚点。"""
    t_surf = label(str(text), font_size, color, True)
    icon_sz = max(12, min(16, height - 6)) if icon else 0
    icon_gap = (icon_sz + 5) if icon else 0
    w = max(height + 10, t_surf.get_width() + icon_gap + 16)
    if align == "center":
        box = pg.Rect(round(x - w // 2), round(y - height // 2), w, height)
    elif align == "right":
        box = pg.Rect(round(x - w), round(y), w, height)
    else:
        box = pg.Rect(round(x), round(y), w, height)
    rad = 4
    rect(surface, _OUTLINE, box, rad)
    if box.width > 2 and box.height > 2:
        rect(surface, bg, (box.x + 1, box.y + 1, box.width - 2, box.height - 2), max(2, rad - 1))
        rect(
            surface,
            color,
            (box.x + 1, box.y + 1, box.width - 2, box.height - 2),
            max(2, rad - 1),
            1,
        )
    if icon:
        draw_icon(surface, icon, box.x + 8 + icon_sz // 2, box.centery, size=icon_sz, color=color)
        txt(surface, text, box.x + 8 + icon_gap, box.centery, font_size, color, True, "left")
    else:
        txt(surface, text, *box.center, font_size, color, True, "center")
    return box


def draw_stat_bar(
    surface: pg.Surface,
    rect_like: RectLike,
    value: float,
    max_value: float = 1.0,
    *,
    color: ColorLike = _FORGE_GOLD,
    bg: ColorLike = _SLATE_TROUGH,
    label_text: str = "",
    value_text: str = "",
    compare_value: float | None = None,
    radius: int = 3,
) -> pg.Rect:
    """绘制统一属性/对比进度条，可选左侧标签、右侧数值与基准对照细条。"""
    box = pg.Rect(rect_like)
    denom = max(1e-6, float(max_value))
    ratio = clamp01(float(value) / denom)
    bar_rect = box
    if label_text or value_text:
        top_y = box.y + 8
        if label_text:
            txt(surface, label_text, box.x, top_y, TYPO["caption"], _MUTED, True)
        if value_text:
            txt(surface, value_text, box.right, top_y, TYPO["caption"], _INK, True, "right")
        bar_h = max(6, min(10, box.height - 18))
        bar_rect = pg.Rect(box.x, box.bottom - bar_h, box.width, bar_h)

    rect(surface, bg, bar_rect, radius)
    rect(surface, _EDGE_CARD, bar_rect, radius, 1)
    if compare_value is not None:
        comp_w = round(bar_rect.width * clamp01(float(compare_value) / denom))
        top_h = max(3, bar_rect.height // 2 - 1)
        bot_h = max(3, bar_rect.height - top_h - 1)
        if comp_w > 0:
            rect(
                surface, _MUTED_DIM, (bar_rect.x, bar_rect.y, max(3, comp_w), top_h), min(2, radius)
            )
        fill_w = round(bar_rect.width * ratio)
        if fill_w > 0:
            rect(
                surface,
                color,
                (bar_rect.x, bar_rect.y + top_h + 1, max(3, fill_w), bot_h),
                min(2, radius),
            )
    else:
        fill_w = round(bar_rect.width * ratio)
        if fill_w > 0:
            rect(
                surface,
                color,
                (bar_rect.x, bar_rect.y, max(radius * 2, fill_w), bar_rect.height),
                radius,
            )
    return box


def draw_progress_bar(
    surface: pg.Surface,
    rect_like: RectLike,
    ratio: float,
    *,
    fill_color: ColorLike = _FORGE_GOLD,
    bg_color: ColorLike = _SLATE_TROUGH,
    border_color: ColorLike = _EDGE_PANEL,
    milestones: Sequence[float | tuple[float, ColorLike] | tuple[float, ColorLike, str]] = (),
    current_idx: int | None = None,
    markers: Sequence[tuple[float, ColorLike]] = (),
) -> pg.Rect:
    """绘制锻造风格进度条，支持波次里程碑节点与时间轴事件标记。"""
    box = pg.Rect(rect_like)
    frac = clamp01(float(ratio))
    rad = max(2, min(4, box.height // 2))
    rect(surface, bg_color, box, rad)
    fill_w = round(box.width * frac)
    if fill_w > 0:
        rect(surface, fill_color, (box.x, box.y, max(rad * 2, fill_w), box.height), rad)
    rect(surface, border_color, box, rad, 1)

    for m_ratio, m_col in markers:
        mx = box.x + round(box.width * clamp01(float(m_ratio)))
        ln(surface, m_col, (mx, box.y + 1), (mx, box.bottom - 1), 2)

    for idx, item in enumerate(milestones):
        if isinstance(item, tuple):
            m_ratio = clamp01(float(item[0]))
            m_col: ColorLike = item[1]
            m_tag = item[2] if len(item) >= 3 else ""
        else:
            m_ratio = clamp01(float(item))
            m_col = _FORGE_GOLD
            m_tag = ""
        mx = box.x + round(box.width * m_ratio)
        is_cur = current_idx is not None and idx == current_idx
        node_r = max(4, box.height // 2 + (2 if is_cur else 0))
        pg.draw.circle(surface, _rgb(_OUTLINE), (mx, box.centery), node_r + 1)
        pg.draw.circle(
            surface,
            _rgb(m_col if (is_cur or m_ratio <= frac + 1e-6) else _EDGE_PANEL),
            (mx, box.centery),
            node_r,
        )
        if is_cur:
            pg.draw.circle(surface, _rgb(_INK_BRIGHT), (mx, box.centery), node_r + 1, 1)
        if m_tag:
            txt(surface, m_tag, mx, box.y - 9, TYPO["micro"], m_col, True, "center")
    return box


_TOAST_PALETTES: dict[str, tuple[str, str]] = {
    "info": (_INFO_STEEL, "circle-info"),
    "success": (_SUCCESS_JADE, "check"),
    "warning": (_FORGE_GOLD, "warning"),
    "error": (_CRIMSON, "warning"),
}


def draw_toast(
    surface: pg.Surface,
    text: str,
    center_pos: tuple[int, int],
    *,
    kind: str = "info",
    alpha: int = 255,
    max_width: int = 620,
    icon: str | None = None,
) -> pg.Rect:
    """绘制语义化轻量浮层提示条（info/success/warning/error），动态贴合画布边界。"""
    sw, sh = surface.get_size()
    accent, default_icon = _TOAST_PALETTES.get(kind, _TOAST_PALETTES["info"])
    eff_icon = default_icon if icon is None else icon
    pad_x = 14
    icon_space = 24 if eff_icon else 0
    inner_max = max(40, min(max_width, sw - 16) - pad_x * 2 - icon_space)
    clipped = truncate_text(str(text), TYPO["body"] - 1, True, inner_max)
    t_surf = label(clipped, TYPO["body"] - 1, _INK, True)
    bw = min(max_width, sw - 16, t_surf.get_width() + pad_x * 2 + icon_space)
    bh = max(34, t_surf.get_height() + 14)
    cx = max(bw // 2 + 8, min(sw - bw // 2 - 8, round(center_pos[0])))
    cy = max(bh // 2 + 8, min(sh - bh // 2 - 8, round(center_pos[1])))
    box = pg.Rect(0, 0, bw, bh)
    box.center = (cx, cy)
    draw_panel(
        surface,
        box,
        style="tooltip",
        accent=accent,
        alpha=max(0, min(255, int(alpha))),
        border_color=accent,
        radius=4,
    )
    tx = box.x + pad_x
    if eff_icon:
        draw_icon(surface, eff_icon, tx + 8, box.centery, size=16, color=accent)
        tx += icon_space
    txt(
        surface,
        clipped,
        tx,
        box.centery,
        TYPO["body"] - 1,
        _INK,
        True,
        "left",
        max(24, box.right - tx - pad_x),
    )
    return box


def draw_card(
    surface: pg.Surface,
    rect_like: RectLike,
    *,
    selected: bool = False,
    hover: bool = False,
    enabled: bool = True,
    accent: ColorLike = _FORGE_GOLD,
    stripe: bool = False,
    radius: int = 4,
) -> pg.Rect:
    """绘制锻造铁石立体可选卡片（适用于图鉴、存档位、参谋方案、成就卡与种子卡）。"""
    box = pg.Rect(rect_like)
    if not enabled:
        fill_c, border_c, top_hi, bw = _DIS_FILL, _DIS_EDGE, None, 1
        base_dis = _cached_forge_panel_skin(
            "card", box.width, box.height, _rgb(_DIS_EDGE), True, 175
        )
        card_src = base_dis
    elif selected:
        fill_c, border_c, top_hi, bw = _BRASS_FILL, accent, _FORGE_GOLD_EDGE, 2
        card_src = _cached_forge_panel_skin("card", box.width, box.height, _rgb(accent), True, 255)
    elif hover:
        fill_c, border_c, top_hi, bw = "#2a3242", _BRASS_EDGE, "#6a758c", 1
        card_src = _cached_forge_panel_skin(
            "card", box.width, box.height, _rgb(_BRASS_EDGE), True, 255
        )
    else:
        fill_c, border_c, top_hi, bw = _SLATE_CARD, _EDGE_CARD, "#3b4558", 1
        card_src = _cached_forge_panel_skin(
            "card", box.width, box.height, _rgb(_EDGE_CARD), False, 255
        )

    if card_src is not None:
        surface.blit(card_src, box.topleft)
        if selected and box.width > 10 and box.height > 10:
            # 选中态叠一层低饱和黄铜暖光内底，明确区分默认卡片。
            tint = pg.Surface((box.width - 8, box.height - 8), pg.SRCALPHA)
            tint.fill((*_rgb(accent), 22))
            surface.blit(tint, (box.x + 4, box.y + 4))
            rect(surface, border_c, (box.x + 3, box.y + 3, box.width - 6, box.height - 6), 2, 1)
        elif hover and box.width > 10 and box.height > 10:
            lift = pg.Surface((box.width - 8, box.height - 8), pg.SRCALPHA)
            lift.fill((255, 224, 176, 12))
            surface.blit(lift, (box.x + 4, box.y + 4))
    else:
        rect(surface, fill_c, box, radius)
        if box.height >= 34 and top_hi is not None and box.width > radius * 2 + 4:
            ln(
                surface,
                top_hi,
                (box.x + radius, box.y + 1),
                (box.right - radius, box.y + 1),
                1,
            )
        rect(surface, border_c, box, radius, bw)

    if stripe:
        stripe_col = accent if enabled else _DIS_EDGE
        rect(surface, stripe_col, (box.x + 5, box.y + 10, 3, max(8, box.height - 20)), 1)
    return box


def draw_tabs(
    surface: pg.Surface,
    rect_like: RectLike,
    tabs: Sequence[tuple[str, str] | tuple[str, str, str] | tuple[str, str, str, str]],
    active_key: str,
    *,
    mouse: tuple[int, int] = (-1, -1),
    accent: ColorLike = _FORGE_GOLD,
    font_size: int = 14,
) -> list[tuple[pg.Rect, str]]:
    """绘制锻造铁石连接式标签栏，复用 tab_idle/tab_active 9-slice，返回 [(rect, key), ...]。"""
    box = pg.Rect(rect_like)
    if not tabs:
        return []
    rect(surface, _OUTLINE, box, 4)
    if box.width > 2 and box.height > 2:
        rect(surface, _SLATE_TROUGH, (box.x + 1, box.y + 1, box.width - 2, box.height - 2), 3)
        rect(surface, _EDGE_CARD, (box.x + 1, box.y + 1, box.width - 2, box.height - 2), 3, 1)

    pad = 3
    gap = 4
    count = len(tabs)
    tab_w = (box.width - pad * 2 - gap * (count - 1)) // count
    tab_h = box.height - pad * 2
    buttons: list[tuple[pg.Rect, str]] = []

    tab_active_src = _load_forge_ui_raw("tab_active.png")
    tab_idle_src = _load_forge_ui_raw("tab_idle.png")
    asb, adb = _FORGE_BUTTON_SPECS["tab_active.png"]
    isb, idb = _FORGE_BUTTON_SPECS["tab_idle.png"]

    for idx, spec in enumerate(tabs):
        tkey = spec[0]
        title = spec[1]
        icon = spec[2] if len(spec) >= 3 and spec[2] else None
        badge = spec[3] if len(spec) >= 4 and spec[3] else None
        tx = box.x + pad + idx * (tab_w + gap)
        tw = (box.right - pad - tx) if idx == count - 1 else tab_w
        trect = pg.Rect(tx, box.y + pad, tw, tab_h)
        buttons.append((trect, tkey))
        active = tkey == active_key
        hov = trect.collidepoint(mouse)

        if active:
            if tab_active_src is not None:
                surface.blit(
                    _nine_slice_impl(
                        tab_active_src, trect.width, trect.height, asb, adb, crisp=True
                    ),
                    trect.topleft,
                )
            else:
                rect(surface, _BRASS_FILL, trect, 3)
                rect(surface, accent, trect, 3, 1)
            rect(surface, accent, (trect.x + 10, trect.bottom - 3, max(12, trect.width - 20), 2), 1)
        else:
            if tab_idle_src is not None:
                tile = _nine_slice_impl(
                    tab_idle_src, trect.width, trect.height, isb, idb, crisp=True
                )
                if hov:
                    lift = pg.Surface((trect.width, trect.height), pg.SRCALPHA)
                    lift.fill((255, 224, 176, 22))
                    tile.blit(lift, (0, 0))
                surface.blit(tile, trect.topleft)
                if hov and trect.width > 4 and trect.height > 4:
                    rect(
                        surface,
                        _BRASS_EDGE,
                        (trect.x + 1, trect.y + 1, trect.width - 2, trect.height - 2),
                        2,
                        1,
                    )
            elif hov:
                rect(surface, _SLATE_BTN, trect, 3)

        fg = (
            (_BRASS_INK if _rgb(accent) == _rgb(_FORGE_GOLD) else accent)
            if active
            else (_INK if hov else _MUTED)
        )
        cur_cx = trect.centerx
        content_right = trect.right - 6
        if badge:
            b_surf = label(badge, TYPO["micro"], fg, True)
            bw = b_surf.get_width() + 10
            b_rect = pg.Rect(trect.right - bw - 6, trect.centery - 9, bw, 18)
            rect(surface, "#141821", b_rect, 4)
            rect(surface, accent if active else _EDGE_CARD, b_rect, 4, 1)
            txt(surface, badge, *b_rect.center, TYPO["micro"], fg, True, "center")
            cur_cx = (trect.x + b_rect.x) // 2
            content_right = b_rect.x - 4
        if icon:
            t_surf = label(title, font_size, fg, True)
            ic_sz = max(14, min(18, tab_h - 12))
            max_tw = max(20, content_right - (trect.x + 8) - ic_sz - 6)
            total_w = ic_sz + 6 + min(t_surf.get_width(), max_tw)
            sx = max(trect.x + 8, cur_cx - total_w // 2)
            draw_icon(surface, icon, sx + ic_sz // 2, trect.centery, size=ic_sz, color=fg)
            txt(
                surface,
                title,
                sx + ic_sz + 6,
                trect.centery,
                font_size,
                fg,
                True,
                "left",
                max(20, content_right - (sx + ic_sz + 6)),
                ellipsis=True,
            )
        else:
            txt(
                surface,
                title,
                cur_cx,
                trect.centery,
                font_size,
                fg,
                True,
                "center",
                max(20, content_right - (trect.x + 6)),
                ellipsis=True,
            )
    return buttons


def draw_screen_header(
    surface: pg.Surface,
    title: str,
    *,
    subtitle: str = "",
    chips: Sequence[tuple[str, ColorLike] | tuple[str, ColorLike, str]] = (),
    actions: Sequence[tuple[str, str, str]] = (),
    mouse: tuple[int, int] = (-1, -1),
    height: int = 72,
    back_action: str | None = "close",
    back_label: str = "返回",
    back_badge: str | None = "Esc",
) -> list[tuple[pg.Rect, str]]:
    """绘制全屏子界面统一锻铁顶栏（自适应画布宽度，徽标 + 标题 + 胶囊 + 动作与返回键）。"""
    sw = surface.get_width()
    buttons: list[tuple[pg.Rect, str]] = []
    rect(surface, "#141821", (0, 0, sw, height))
    ln(surface, _rgb("#2c3445"), (0, 0), (sw - 1, 0), 1)
    draw_divider(surface, 0, height - 2, sw, ornate=False)
    cy = height // 2

    # 先计算右侧按钮组占用的左界，确保标题/副标题/胶囊不会与之挤压重叠。
    right_x = sw - 24
    if back_action is not None:
        back_w = 140
        back_rect = pg.Rect(right_x - back_w, cy - 20, back_w, 40)
        buttons.append((back_rect, back_action))
        draw_button(
            surface,
            back_rect,
            back_label,
            style="main",
            hover=back_rect.collidepoint(mouse),
            icon="arrow_left",
            badge=back_badge,
            font_size=TYPO["body"],
        )
        right_x = back_rect.x - 12

    for act_key, act_icon, act_style in reversed(actions):
        act_rect = pg.Rect(right_x - 44, cy - 20, 44, 40)
        buttons.append((act_rect, act_key))
        draw_icon_button(
            surface,
            act_rect,
            act_icon,
            style=act_style or "normal",
            hover=act_rect.collidepoint(mouse),
            icon_size=19,
        )
        right_x = act_rect.x - 10

    emblem(surface, 48, cy, 24)
    title_max_w = max(80, right_x - 96)
    drawn_title = truncate_text(str(title), TYPO["h1"], True, title_max_w)
    txt(surface, drawn_title, 86, cy, TYPO["h1"], _INK, True, "left", title_max_w)
    cur_x = 86 + label(drawn_title, TYPO["h1"], _INK, True).get_width() + 16
    if subtitle and cur_x + 60 < right_x:
        sub_max_w = right_x - cur_x - 12
        drawn_sub = truncate_text(str(subtitle), TYPO["caption"], False, sub_max_w)
        txt(surface, drawn_sub, cur_x, cy + 1, TYPO["caption"], _MUTED, False, "left", sub_max_w)
        cur_x += label(drawn_sub, TYPO["caption"], _MUTED, False).get_width() + 14
    for chip in chips:
        c_text = chip[0]
        c_col = chip[1]
        c_icon = chip[2] if len(chip) >= 3 else None
        est_w = label(str(c_text), 13, c_col, True).get_width() + (21 if c_icon else 0) + 16
        if cur_x + est_w > right_x - 6:
            break
        chip_rect = draw_badge(
            surface, cur_x, cy - 12, c_text, color=c_col, icon=c_icon, font_size=13, height=24
        )
        cur_x = chip_rect.right + 10
    return buttons


def draw_modal_shell(
    surface: pg.Surface,
    rect_like: RectLike,
    title: str,
    *,
    icon: str | None = None,
    accent: ColorLike = _FORGE_GOLD,
    subtitle: str = "",
    mouse: tuple[int, int] = (-1, -1),
    close_action: str = "close",
    show_close: bool = True,
    scrim_alpha: int = 206,
) -> tuple[pg.Rect, pg.Rect, list[tuple[pg.Rect, str]]]:
    """绘制统一居中锻造黄铜弹窗外壳（缓存遮罩 + 阴影 + 顶栏 + 居中菱形分割线）。"""
    sw, sh = surface.get_size()
    surface.blit(_cached_scrim(sw, sh, scrim_alpha), (0, 0))

    card = pg.Rect(rect_like)
    draw_panel(surface, card, style="modal", accent=accent, radius=4)

    buttons: list[tuple[pg.Rect, str]] = []
    header_cy = card.y + 36
    title_x = card.x + 28
    right_limit = card.right - (78 if show_close else 28)
    if icon:
        draw_icon(surface, icon, title_x + 12, header_cy, size=24, color=accent)
        title_x += 36
    title_max_w = max(60, right_limit - title_x)
    drawn_title = truncate_text(str(title), TYPO["h1"] - 2, True, title_max_w)
    txt(surface, drawn_title, title_x, header_cy, TYPO["h1"] - 2, _INK, True, "left", title_max_w)
    if subtitle:
        tw = label(drawn_title, TYPO["h1"] - 2, _INK, True).get_width()
        sub_x = title_x + tw + 14
        if sub_x + 48 < right_limit:
            sub_max = right_limit - sub_x
            txt(
                surface,
                subtitle,
                sub_x,
                header_cy + 1,
                TYPO["caption"],
                _MUTED,
                False,
                "left",
                sub_max,
                ellipsis=True,
            )

    if show_close:
        close_rect = pg.Rect(card.right - 66, card.y + 16, 44, 40)
        buttons.append((close_rect, close_action))
        draw_icon_button(
            surface,
            close_rect,
            "close",
            style="ghost",
            hover=close_rect.collidepoint(mouse),
            icon_size=19,
        )

    div_y = card.y + 70
    draw_divider(surface, card.x + 26, div_y, max(28, card.width - 52), ornate=True)
    content = pg.Rect(card.x + 26, div_y + 14, card.width - 52, card.bottom - div_y - 30)
    return card, content, buttons


def draw_toggle(
    surface: pg.Surface,
    rect_like: RectLike,
    checked: bool,
    *,
    hover: bool = False,
    enabled: bool = True,
    accent: ColorLike = _FORGE_GOLD,
) -> pg.Rect:
    """绘制锻造黄铜滑动开关控件（带清晰开/关状态与悬停边框反馈）。"""
    box = pg.Rect(rect_like)
    rad = max(4, min(box.height // 2, 10))
    if not enabled:
        track_col, border_col, knob_col = _DIS_FILL, _DIS_EDGE, _MUTED_DIM
    elif checked:
        track_col = "#4a3e2e" if hover else _BRASS_FILL
        border_col = accent
        knob_col = accent
    else:
        track_col = "#202734" if hover else "#161b24"
        border_col = _BRASS_EDGE if hover else _EDGE_BTN
        knob_col = _INK if hover else _MUTED
    rect(surface, _OUTLINE, box, rad)
    if box.width > 2 and box.height > 2:
        rect(
            surface,
            track_col,
            (box.x + 1, box.y + 1, box.width - 2, box.height - 2),
            max(2, rad - 1),
        )
        rect(
            surface,
            border_col,
            (box.x + 1, box.y + 1, box.width - 2, box.height - 2),
            max(2, rad - 1),
            1,
        )
    knob_r = max(5, box.height // 2 - 4)
    knob_pad = box.height // 2
    knob_x = (box.right - knob_pad) if checked else (box.x + knob_pad)
    pg.draw.circle(surface, _rgb(_OUTLINE), (knob_x, box.centery), knob_r + 1)
    pg.draw.circle(surface, _rgb(knob_col), (knob_x, box.centery), knob_r)
    return box


def draw_pager(
    surface: pg.Surface,
    rect_like: RectLike,
    page: int,
    total_pages: int,
    *,
    mouse: tuple[int, int] = (-1, -1),
    prev_key: str = "prev",
    next_key: str = "next",
    prev_label: str = "上页",
    next_label: str = "下页",
) -> list[tuple[pg.Rect, str]]:
    """绘制统一分页条（上页 · 第 X / Y 页 · 下页），仅登记可用方向按钮。"""
    box = pg.Rect(rect_like)
    total = max(1, int(total_pages))
    cur = max(0, min(total - 1, int(page)))
    btn_w = min(116, max(84, (box.width - 110) // 2))
    prev_rect = pg.Rect(box.x, box.y, btn_w, box.height)
    next_rect = pg.Rect(box.right - btn_w, box.y, btn_w, box.height)
    buttons: list[tuple[pg.Rect, str]] = []
    has_prev = cur > 0
    has_next = cur + 1 < total
    if has_prev:
        buttons.append((prev_rect, prev_key))
    if has_next:
        buttons.append((next_rect, next_key))
    draw_button(
        surface,
        prev_rect,
        prev_label,
        hover=has_prev and prev_rect.collidepoint(mouse),
        enabled=has_prev,
        icon="arrow_left",
        font_size=TYPO["body"] - 1,
    )
    txt(
        surface,
        f"第 {cur + 1} / {total} 页",
        box.centerx,
        box.centery,
        TYPO["body"] - 1,
        _INK if total > 1 else _MUTED,
        True,
        "center",
    )
    draw_button(
        surface,
        next_rect,
        next_label,
        hover=has_next and next_rect.collidepoint(mouse),
        enabled=has_next,
        icon="arrow_right",
        font_size=TYPO["body"] - 1,
    )
    return buttons


def clear_cache() -> None:
    """清空皮肤、分割线、遮罩、阴影与图标缓存（供测试或热重载调用）。"""
    _load_forge_ui_raw.cache_clear()
    _load_skin_raw.cache_clear()
    _load_icon_raw.cache_clear()
    _cached_forge_button_skin.cache_clear()
    _cached_button_skin.cache_clear()
    _cached_forge_panel_skin.cache_clear()
    _cached_panel_skin.cache_clear()
    _cached_modal_shadow.cache_clear()
    _cached_scrim.cache_clear()
    _cached_divider_strip.cache_clear()
    _cached_icon.cache_clear()
    _cached_slider_part.cache_clear()


__all__ = [
    "BUTTON_STYLES",
    "ICON_NAMES",
    "PANEL_STYLES",
    "TYPO",
    "assets_available",
    "assets_ui_dir",
    "clamp01",
    "clear_cache",
    "draw_badge",
    "draw_button",
    "draw_callout",
    "draw_card",
    "draw_divider",
    "draw_hp_gauge",
    "draw_icon",
    "draw_icon_button",
    "draw_modal_shell",
    "draw_pager",
    "draw_panel",
    "draw_pointer_arrow",
    "draw_progress_bar",
    "draw_rich_tooltip",
    "draw_screen_header",
    "draw_slider",
    "draw_stat_bar",
    "draw_tabs",
    "draw_toast",
    "draw_toggle",
    "draw_tooltip",
    "ease_out_back",
    "ease_out_cubic",
    "ease_out_quad",
    "icon_surface",
    "nine_slice",
    "slider_value_from_x",
    "tint_surface",
    "truncate_text",
    "wrap_text",
]
