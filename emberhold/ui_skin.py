"""UI 皮肤、9-slice 按钮/面板与图标加载器（基于 Kenney CC0 素材，缺失时优雅降级）。"""

from __future__ import annotations

import math
import sys
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import TypeAlias

import pygame as pg

from .art import (
    CYAN,
    EDGE,
    GOLD,
    INK,
    MUTED,
    PANEL,
    RED,
    TEAL,
    H,
    W,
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
    # state -> (fill_tint, border_color, fg_color, sub_color)
    "normal": {
        "idle": ("#273b4f", "#455f75", INK, MUTED),
        "hover": ("#36516b", "#6589a4", INK, INK),
        "pressed": ("#1f3143", "#4c6c84", INK, MUTED),
    },
    "main": {
        "idle": (TEAL, "#9ff5e0", "#092323", "#113d3b"),
        "hover": ("#7cf2d8", "#d2fff4", "#071f1f", "#0e3533"),
        "pressed": ("#45c7aa", "#7fead1", "#082020", "#113d3b"),
    },
    "gold": {
        "idle": ("#f2b963", "#ffe1a6", "#2b1d12", "#47311e"),
        "hover": ("#ffd284", "#fff0c9", "#24170d", "#3d2917"),
        "pressed": ("#d99e49", "#f2c679", "#2b1d12", "#47311e"),
    },
    "danger": {
        "idle": ("#7f2b38", RED, INK, "#f2b8c0"),
        "hover": ("#a63849", "#ff9ea6", INK, INK),
        "pressed": ("#66212c", "#d95763", INK, "#f2b8c0"),
    },
    "selected": {
        "idle": ("#1f4352", TEAL, TEAL, "#b6efe4"),
        "hover": ("#285566", "#8cf2dc", "#a6fff0", "#d4fff6"),
        "pressed": ("#193845", TEAL, TEAL, "#b6efe4"),
    },
    "ghost": {
        "idle": ("#182534", EDGE, INK, MUTED),
        "hover": ("#24384c", "#4d6b82", INK, INK),
        "pressed": ("#13202d", "#395266", MUTED, MUTED),
    },
    "disabled": {
        "idle": ("#172230", "#243445", "#516679", "#44586a"),
        "hover": ("#172230", "#243445", "#516679", "#44586a"),
        "pressed": ("#172230", "#243445", "#516679", "#44586a"),
    },
}

_PANEL_PALETTES: dict[str, tuple[str, str, int]] = {
    # style -> (fill_color, border_color, radius)
    "panel": (PANEL, EDGE, 14),
    "card": ("#192738", EDGE, 11),
    "modal": ("#131f2e", "#3b5368", 16),
    "tooltip": ("#0f1b28", GOLD, 9),
    "callout": ("#102131", GOLD, 12),
}


def assets_ui_dir() -> Path:
    """返回 UI 素材目录路径，兼容源码运行与 PyInstaller 打包。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "assets" / "ui"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parents[1] / "assets" / "ui"


def assets_available() -> bool:
    """判断本机素材目录中的按钮皮肤与图标是否就绪。"""
    root = assets_ui_dir()
    return (root / "skins").is_dir() and (root / "icons").is_dir()


def _rgb(color: ColorLike) -> tuple[int, int, int]:
    c = pg.Color(color)
    return (c.r, c.g, c.b)


def _to_rgba(surface: pg.Surface) -> pg.Surface:
    """无显示器或 headless 模式下安全转换为 32 位带透明通道表面。"""
    if pg.display.get_surface() is not None:
        return surface.convert_alpha()
    out = pg.Surface(surface.get_size(), pg.SRCALPHA)
    out.blit(surface, (0, 0))
    return out


def _normalize_neutral_skin(surface: pg.Surface) -> pg.Surface:
    """将 Kenney Grey 皮肤的中性灰底（~218）抬升至接近纯白，以便精确染色。"""
    w, h = surface.get_size()
    out = pg.Surface((w, h), pg.SRCALPHA)
    # 增益系数 255 / 220 ≈ 1.16，既保留高光与底部立体阴影层次，又让染色色彩准确。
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
    """为缺失专属 PNG 的新增图标生成 64×64 纯白透明剪影，与 Kenney 图标统一染色缓存。"""
    w_col = (255, 255, 255, 255)
    cut = (0, 0, 0, 0)
    if name == "shovel":
        surf = pg.Surface((64, 64), pg.SRCALPHA)
        # 右上 T 形手柄 + 斜柄 + 左下铲斗（清晰 PvZ 铲除语义）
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
        # 合页精装图鉴书本 + 书脊 + 书签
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
        # 左侧单步刻度竖条 + 右侧单拍前进三角，与 skip（>|）视觉区分明显
        pg.draw.rect(surf, w_col, (11, 14, 7, 36), border_radius=3)
        pg.draw.polygon(surf, w_col, [(25, 14), (53, 32), (25, 50)])
        return surf
    return None


@lru_cache(maxsize=128)
def _load_icon_raw(name: str) -> pg.Surface | None:
    path = assets_ui_dir() / "icons" / f"{name}.png"
    if path.is_file():
        try:
            return _to_rgba(pg.image.load(str(path)))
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


def nine_slice(
    src: pg.Surface,
    width: int,
    height: int,
    border: BorderSpec = 12,
) -> pg.Surface:
    """对任意 UI 皮肤执行 9-slice 拉伸，保持四角圆角与底边立体倒角不变形。"""
    w = max(2, int(width))
    h = max(2, int(height))
    sw, sh = src.get_size()
    bl, bt, br, bb = _unpack_border(border)

    # 限制切边尺寸，避免小按钮宽高小于双侧边框之和。
    bl = min(bl, sw // 2 - 1, w // 2)
    br = min(br, sw - bl - 1, w - bl)
    bt = min(bt, sh // 2 - 1, h // 2)
    bb = min(bb, sh - bt - 1, h - bt)

    mid_sw = max(1, sw - bl - br)
    mid_sh = max(1, sh - bt - bb)
    mid_dw = max(0, w - bl - br)
    mid_dh = max(0, h - bt - bb)

    out = pg.Surface((w, h), pg.SRCALPHA)

    def _blit_patch(sx: int, sy: int, pw: int, ph: int, dx: int, dy: int, dw: int, dh: int) -> None:
        if pw <= 0 or ph <= 0 or dw <= 0 or dh <= 0:
            return
        sub = src.subsurface(pg.Rect(sx, sy, pw, ph))
        if (pw, ph) != (dw, dh):
            sub = pg.transform.smoothscale(sub, (dw, dh))
        out.blit(sub, (dx, dy))

    # 四角
    _blit_patch(0, 0, bl, bt, 0, 0, bl, bt)
    _blit_patch(sw - br, 0, br, bt, w - br, 0, br, bt)
    _blit_patch(0, sh - bb, bl, bb, 0, h - bb, bl, bb)
    _blit_patch(sw - br, sh - bb, br, bb, w - br, h - bb, br, bb)
    # 四边
    _blit_patch(bl, 0, mid_sw, bt, bl, 0, mid_dw, bt)
    _blit_patch(bl, sh - bb, mid_sw, bb, bl, h - bb, mid_dw, bb)
    _blit_patch(0, bt, bl, mid_sh, 0, bt, bl, mid_dh)
    _blit_patch(sw - br, bt, br, mid_sh, w - br, bt, br, mid_dh)
    # 中心
    _blit_patch(bl, bt, mid_sw, mid_sh, bl, bt, mid_dw, mid_dh)
    return out


@lru_cache(maxsize=512)
def _cached_button_skin(
    skin_name: str,
    width: int,
    height: int,
    tint_rgb: tuple[int, int, int],
    border_rgb: tuple[int, int, int] | None,
    border_spec: tuple[int, int, int, int],
) -> pg.Surface | None:
    src = _load_skin_raw(skin_name, normalize=True)
    if src is None:
        return None
    sliced = nine_slice(src, width, height, border_spec)
    result = tint_surface(sliced, tint_rgb)
    if border_rgb is not None:
        rect(result, border_rgb, (0, 0, width, height), min(8, height // 4), 1)
    return result


@lru_cache(maxsize=256)
def _cached_panel_skin(
    width: int,
    height: int,
    fill_rgb: tuple[int, int, int],
    border_rgb: tuple[int, int, int],
    alpha: int,
    radius: int,
) -> pg.Surface:
    out = pg.Surface((width, height), pg.SRCALPHA)
    flat = _load_skin_raw("panel_flat.png", normalize=True)
    if flat is not None:
        body = tint_surface(nine_slice(flat, width, height, (12, 12, 12, 12)), fill_rgb)
        out.blit(body, (0, 0))
    else:
        rect(out, fill_rgb, (0, 0, width, height), radius)
    # 顶部细微玻璃高光条，增强层次感但保持简洁。
    hi_w = max(0, width - 24)
    if hi_w > 8 and height >= 36:
        ln(out, (255, 255, 255, 24), (12, 2), (width - 12, 2), 1)
    rect(out, border_rgb, (0, 0, width, height), radius, 1)
    if alpha < 255:
        out.set_alpha(alpha)
    return out


@lru_cache(maxsize=512)
def _cached_icon(
    name: str,
    size: int,
    rgb: tuple[int, int, int],
) -> pg.Surface | None:
    raw = _load_icon_raw(name)
    if raw is None:
        return None
    scaled = pg.transform.smoothscale(raw, (size, size))
    return tint_surface(scaled, rgb)


def icon_surface(
    name: str,
    size: int = 20,
    color: ColorLike = INK,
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
    color: ColorLike = INK,
) -> bool:
    """以 (cx, cy) 为中心绘制图标；素材缺失时降级为紧凑几何占位符且不抛异常。"""
    surf = icon_surface(name, size=size, color=color)
    if surf is not None:
        surface.blit(surf, surf.get_rect(center=(round(cx), round(cy))))
        return True
    # 优雅降级：极简几何图形占位，确保无资产时界面依然可用。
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
    """绘制 9-slice 风格深色战术面板或弹窗卡片，可选顶部主题光条。"""
    box = pg.Rect(rect_like)
    fill_c, default_border, default_rad = _PANEL_PALETTES.get(style, _PANEL_PALETTES["panel"])
    eff_border = border_color or (
        accent if style in ("tooltip", "callout") and accent else default_border
    )
    eff_rad = default_rad if radius is None else radius
    clamped_alpha = max(0, min(255, int(alpha)))

    if style == "modal":
        shadow = pg.Surface((box.width + 12, box.height + 12), pg.SRCALPHA)
        rect(shadow, (0, 0, 0, 96), (0, 0, box.width + 12, box.height + 12), eff_rad + 4)
        surface.blit(shadow, (box.x - 6, box.y - 4))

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
        rect(surface, accent, (box.x + 22, box.y, bar_w, 3), 2)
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
    rad = min(10, max(6, box.height // 4))
    rgb = _rgb(fill)
    if not pressed:
        # 底部立体阴影层，复刻 PvZ/Kenney 立体按键触感。
        shadow_col = (max(0, rgb[0] - 42), max(0, rgb[1] - 42), max(0, rgb[2] - 42))
        rect(surface, shadow_col, box, rad)
        face = pg.Rect(box.x, box.y, box.width, max(4, box.height - 3))
        rect(surface, fill, face, rad)
        gloss = pg.Surface((max(2, box.width - 8), max(2, face.height // 3)), pg.SRCALPHA)
        rect(gloss, (255, 255, 255, 34), gloss.get_rect(), max(2, rad - 3))
        surface.blit(gloss, (box.x + 4, box.y + 2))
    else:
        rect(surface, fill, (box.x, box.y + 2, box.width, max(4, box.height - 2)), rad)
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
    """绘制 PvZ 触感 9-slice 按钮：支持纯图标、图标+短文案、角标与悬停/按下反馈。"""
    box = pg.Rect(rect_like)
    eff_style = (
        "disabled" if not enabled else ("selected" if selected and style == "normal" else style)
    )
    palette = _BUTTON_PALETTES.get(eff_style, _BUTTON_PALETTES["normal"])
    state = "idle" if not enabled else ("pressed" if pressed else ("hover" if hover else "idle"))
    fill_c, border_c, fg_c, sub_c = palette[state]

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
            rect(surface, border_c, box, min(8, box.height // 4), 2)
    else:
        _draw_fallback_button(surface, box, fill_c, border_c, pressed=pressed, selected=selected)

    # 立体按钮内容视觉中心略偏上 1px；按下态下沉 1px。
    y_shift = 1 if pressed else (-1 if eff_style not in ("ghost", "disabled") else 0)
    cy = box.centery + y_shift
    compact = bool(title) and box.width <= 108
    eff_icon_sz = (
        icon_size
        if icon_size is not None
        else max(
            13,
            min(
                16 if compact else 26,
                round(box.height * (0.48 if not title else (0.38 if compact else 0.42))),
            ),
        )
    )

    # 情况 1：纯图标按钮（若同时带角标，将角标贴于右上角避免遮挡中心图标）
    if icon and not title:
        if badge:
            b_surf = label(badge, TYPO["micro"], INK, True)
            micro_w = max(16, b_surf.get_width() + 8)
            micro_h = 15
            b_rect = pg.Rect(box.right - micro_w - 3, box.y + 3 + y_shift, micro_w, micro_h)
            b_accent = badge_color or (GOLD if eff_style != "gold" else "#2b1d12")
            b_fill = "#132331" if eff_style not in ("main", "gold") else "#0e2b2b"
            draw_icon(
                surface,
                icon,
                box.centerx - 3,
                cy + 2,
                size=min(eff_icon_sz, max(14, box.height - 18)),
                color=fg_c,
            )
            rect(surface, b_fill, b_rect, 7)
            rect(surface, b_accent, b_rect, 7, 1)
            txt(surface, badge, *b_rect.center, TYPO["micro"], b_accent, True, "center")
        else:
            draw_icon(surface, icon, box.centerx, cy, size=eff_icon_sz, color=fg_c)
        return box

    # 角标（紧凑胶囊，如「推荐」「F2」「H」）；紧凑宽度按钮自动收紧留白防止短文案缩成省略号。
    pad_x = 7 if compact else 12
    badge_pad = 10 if compact else 14
    badge_margin = 5 if compact else 8
    badge_w = 0
    if badge:
        b_surf = label(badge, TYPO["micro"], INK, True)
        badge_w = b_surf.get_width() + badge_pad
        badge_h = 18 if compact else 20
        b_rect = pg.Rect(
            box.right - badge_w - badge_margin,
            box.y + (box.height - badge_h) // 2 + y_shift,
            badge_w,
            badge_h,
        )
        b_accent = badge_color or (GOLD if eff_style != "gold" else "#2b1d12")
        b_fill = "#132331" if eff_style not in ("main", "gold") else "#0e2b2b"
        rect(surface, b_fill, b_rect, badge_h // 2)
        rect(surface, b_accent, b_rect, badge_h // 2, 1)
        txt(surface, badge, *b_rect.center, TYPO["micro"], b_accent, True, "center")

    content_right = box.right - (badge_w + badge_margin + (4 if compact else 6) if badge else pad_x)
    content_left = box.x + pad_x

    # 情况 2：带短副标题的双行按钮（仅用于「继续游戏」等关键卡片）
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
    bounds: tuple[int, int] = (W, H),
    accent: ColorLike = GOLD,
    font_size: int = 13,
    max_width: int = 380,
) -> pg.Rect:
    """绘制 PvZ 风格轻量悬停提示条，支持 \\n 多行与自动换行，避开画布边缘裁切。"""
    pad_x, pad_y = 12, 7
    inner_max = min(max_width, bounds[0] - 16 - pad_x * 2)
    lines = wrap_text(str(text), font_size, False, inner_max, max_lines=4)
    line_surfs = [label(line, font_size, INK, False) for line in lines]
    max_line_w = max((surf.get_width() for surf in line_surfs), default=0)
    line_h = max((surf.get_height() for surf in line_surfs), default=font_size + 2)
    gap = 4 if len(lines) > 1 else 0
    bw = min(bounds[0] - 16, max_line_w + pad_x * 2)
    bh = len(lines) * line_h + max(0, len(lines) - 1) * gap + pad_y * 2
    ax, ay = anchor
    x = max(8, min(bounds[0] - bw - 8, ax - bw // 2))
    y = ay - bh - 12
    if y < 8:
        y = min(bounds[1] - bh - 8, ay + 18)
    box = pg.Rect(x, y, bw, bh)
    draw_panel(
        surface, box, style="tooltip", accent=accent, alpha=244, border_color=accent, radius=8
    )
    if len(lines) == 1:
        txt(surface, lines[0], *box.center, font_size, INK, False, "center", bw - pad_x * 2)
    else:
        cur_y = box.y + pad_y + line_h // 2
        for line in lines:
            txt(surface, line, box.x + pad_x, cur_y, font_size, INK, False, "left", bw - pad_x * 2)
            cur_y += line_h + gap
    return box


def draw_rich_tooltip(
    surface: pg.Surface,
    title: str,
    lines: Sequence[str],
    anchor: tuple[int, int],
    *,
    accent: ColorLike = GOLD,
    bounds: tuple[int, int] = (W, H),
    max_width: int = 280,
) -> pg.Rect:
    """绘制带标题与多行正文的富文本悬停卡片，自动避开画布边缘裁切。"""
    pad_x, pad_y = 12, 9
    inner_max = min(max_width - pad_x * 2, bounds[0] - 16 - pad_x * 2)
    title_text = truncate_text(title, TYPO["body"] - 1, True, inner_max)
    title_surf = label(title_text, TYPO["body"] - 1, accent, True)
    body_lines: list[str] = []
    for raw_line in lines:
        body_lines.extend(wrap_text(str(raw_line), TYPO["caption"], False, inner_max, max_lines=3))
    body_surfs = [label(line, TYPO["caption"], INK, False) for line in body_lines]
    content_w = max([title_surf.get_width(), *(sf.get_width() for sf in body_surfs)], default=60)
    bw = min(bounds[0] - 16, content_w + pad_x * 2)
    title_h = title_surf.get_height()
    line_h = max((sf.get_height() for sf in body_surfs), default=16)
    div_h = 8 if body_lines else 0
    bh = pad_y * 2 + title_h + div_h + len(body_lines) * (line_h + 3)
    ax, ay = anchor
    x = max(8, min(bounds[0] - bw - 8, ax - bw // 2))
    y = ay - bh - 12
    if y < 8:
        y = min(bounds[1] - bh - 8, ay + 18)
    box = pg.Rect(x, y, bw, bh)
    draw_panel(
        surface, box, style="tooltip", accent=accent, alpha=248, border_color=accent, radius=10
    )
    txt(
        surface,
        title_text,
        box.x + pad_x,
        box.y + pad_y + title_h // 2,
        TYPO["body"] - 1,
        accent,
        True,
    )
    if body_lines:
        div_y = box.y + pad_y + title_h + 4
        ln(surface, EDGE, (box.x + pad_x, div_y), (box.right - pad_x, div_y), 1)
        cur_y = div_y + 5 + line_h // 2
        for line in body_lines:
            txt(surface, line, box.x + pad_x, cur_y, TYPO["caption"], INK, False, "left")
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
    """绘制 PvZ 风格动态跳动指向箭头，指向目标棋格或高亮按钮。"""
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

    # 优先使用金色装饰箭头皮肤；若指定自定义颜色则用白色图标染色。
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
        # 几何降级箭头
        col = _rgb(color or GOLD)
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
    accent: ColorLike = GOLD,
    icon: str | None = None,
) -> pg.Rect:
    """绘制 PvZ 风格单行紧凑教学气泡条（无长段落说明文字）。"""
    box = pg.Rect(rect_like)
    draw_panel(
        surface, box, style="callout", accent=accent, alpha=242, border_color=accent, radius=12
    )
    cur_x = box.x + 12
    if step_badge:
        b_surf = label(step_badge, 12, accent, True)
        bw = b_surf.get_width() + 14
        b_rect = pg.Rect(cur_x, box.centery - 11, bw, 22)
        rect(surface, "#193040", b_rect, 11)
        rect(surface, accent, b_rect, 11, 1)
        txt(surface, step_badge, *b_rect.center, 12, accent, True, "center")
        cur_x = b_rect.right + 10
    if icon:
        draw_icon(surface, icon, cur_x + 10, box.centery, size=18, color=accent)
        cur_x += 26
    avail_w = max(24, box.right - cur_x - 12)
    txt(surface, text, cur_x, box.centery, 14, INK, True, "left", avail_w)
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
    accent: ColorLike = TEAL,
) -> pg.Rect:
    """绘制缓存版 Kenney 皮肤音量滑条（轨道 + 填充 + 立体滑块），支持静音降饱和态。"""
    box = pg.Rect(rect_like)
    frac = clamp01(float(value))
    track_h = max(10, min(16, box.height))
    track_rect = pg.Rect(box.x, box.centery - track_h // 2, box.width, track_h)

    fill_col = MUTED if muted else accent
    track_surf = _cached_slider_part(
        "slider_track.png", track_rect.width, track_h, _rgb("#1e2f40"), False
    )
    if track_surf is not None:
        surface.blit(track_surf, track_rect.topleft)
    else:
        rect(surface, "#1d2d3d", track_rect, track_h // 2)

    fill_w = round(track_rect.width * frac)
    if fill_w > 0:
        eff_w = max(track_h, fill_w)
        fill_surf = _cached_slider_part("slider_fill.png", eff_w, track_h, _rgb(fill_col), False)
        if fill_surf is not None:
            surface.blit(fill_surf, track_rect.topleft)
        else:
            rect(surface, fill_col, (track_rect.x, track_rect.y, eff_w, track_h), track_h // 2)

    knob_x = track_rect.x + fill_w
    knob_h = max(20, min(28, box.height + 6))
    knob_w = max(16, round(knob_h * 0.78))
    knob_surf = _cached_slider_part(
        "slider_knob.png", knob_w, knob_h, _rgb(MUTED if muted else GOLD), True
    )
    if knob_surf is not None:
        surface.blit(knob_surf, knob_surf.get_rect(center=(knob_x, box.centery)))
    else:
        pg.draw.circle(surface, _rgb("#0c141e"), (knob_x, box.centery), 9)
        pg.draw.circle(surface, _rgb(MUTED if muted else GOLD), (knob_x, box.centery), 6)
    return box


def draw_badge(
    surface: pg.Surface,
    x: int,
    y: int,
    text: str,
    *,
    color: ColorLike = TEAL,
    bg: ColorLike = "#132230",
    icon: str | None = None,
    font_size: int = 12,
    height: int = 22,
    align: str = "left",
) -> pg.Rect:
    """绘制按字形实际宽度自适应的紧凑胶囊徽章，支持可选前置图标与左/中/右锚点。"""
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
    rad = height // 2
    rect(surface, bg, box, rad)
    rect(surface, color, box, rad, 1)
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
    color: ColorLike = TEAL,
    bg: ColorLike = "#0e1722",
    label_text: str = "",
    value_text: str = "",
    compare_value: float | None = None,
    radius: int = 4,
) -> pg.Rect:
    """绘制统一属性/对比进度条，可选左侧标签、右侧数值与基准对照细条。"""
    box = pg.Rect(rect_like)
    denom = max(1e-6, float(max_value))
    ratio = clamp01(float(value) / denom)
    bar_rect = box
    if label_text or value_text:
        top_y = box.y + 8
        if label_text:
            txt(surface, label_text, box.x, top_y, TYPO["caption"], MUTED, True)
        if value_text:
            txt(surface, value_text, box.right, top_y, TYPO["caption"], INK, True, "right")
        bar_h = max(6, min(10, box.height - 18))
        bar_rect = pg.Rect(box.x, box.bottom - bar_h, box.width, bar_h)

    rect(surface, bg, bar_rect, radius)
    if compare_value is not None:
        comp_w = round(bar_rect.width * clamp01(float(compare_value) / denom))
        top_h = max(3, bar_rect.height // 2 - 1)
        bot_h = max(3, bar_rect.height - top_h - 1)
        if comp_w > 0:
            rect(surface, MUTED, (bar_rect.x, bar_rect.y, max(3, comp_w), top_h), min(2, radius))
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
    fill_color: ColorLike = TEAL,
    bg_color: ColorLike = "#0e1722",
    border_color: ColorLike = EDGE,
    milestones: Sequence[float | tuple[float, ColorLike] | tuple[float, ColorLike, str]] = (),
    current_idx: int | None = None,
    markers: Sequence[tuple[float, ColorLike]] = (),
) -> pg.Rect:
    """绘制 PvZ 风格进度条，支持波次里程碑旗标节点与时间轴事件标记。"""
    box = pg.Rect(rect_like)
    frac = clamp01(float(ratio))
    rad = max(3, min(6, box.height // 2))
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
            m_col = GOLD
            m_tag = ""
        mx = box.x + round(box.width * m_ratio)
        is_cur = current_idx is not None and idx == current_idx
        node_r = max(4, box.height // 2 + (2 if is_cur else 0))
        pg.draw.circle(surface, _rgb("#0c141e"), (mx, box.centery), node_r + 1)
        pg.draw.circle(
            surface,
            _rgb(m_col if (is_cur or m_ratio <= frac + 1e-6) else EDGE),
            (mx, box.centery),
            node_r,
        )
        if is_cur:
            pg.draw.circle(surface, _rgb(INK), (mx, box.centery), node_r + 1, 1)
        if m_tag:
            txt(surface, m_tag, mx, box.y - 9, TYPO["micro"], m_col, True, "center")
    return box


_TOAST_PALETTES: dict[str, tuple[str, str]] = {
    "info": (CYAN, "help"),
    "success": (TEAL, "check"),
    "warning": (GOLD, "warning"),
    "error": (RED, "warning"),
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
    """绘制语义化轻量浮层提示胶囊（info/success/warning/error），自动避开画布边缘。"""
    accent, default_icon = _TOAST_PALETTES.get(kind, _TOAST_PALETTES["info"])
    eff_icon = default_icon if icon is None else icon
    pad_x = 14
    icon_space = 24 if eff_icon else 0
    inner_max = max(40, max_width - pad_x * 2 - icon_space)
    clipped = truncate_text(str(text), TYPO["body"] - 1, True, inner_max)
    t_surf = label(clipped, TYPO["body"] - 1, INK, True)
    bw = min(max_width, t_surf.get_width() + pad_x * 2 + icon_space)
    bh = max(32, t_surf.get_height() + 14)
    cx = max(bw // 2 + 8, min(W - bw // 2 - 8, round(center_pos[0])))
    cy = max(bh // 2 + 8, min(H - bh // 2 - 8, round(center_pos[1])))
    box = pg.Rect(0, 0, bw, bh)
    box.center = (cx, cy)
    draw_panel(
        surface,
        box,
        style="tooltip",
        accent=accent,
        alpha=max(0, min(255, int(alpha))),
        border_color=accent,
        radius=bh // 2,
    )
    tx = box.x + pad_x
    if eff_icon:
        draw_icon(surface, eff_icon, tx + 8, box.centery, size=16, color=accent)
        tx += icon_space
    txt(surface, clipped, tx, box.centery, TYPO["body"] - 1, INK, True, "left")
    return box


def draw_card(
    surface: pg.Surface,
    rect_like: RectLike,
    *,
    selected: bool = False,
    hover: bool = False,
    enabled: bool = True,
    accent: ColorLike = TEAL,
    stripe: bool = False,
    radius: int = 12,
) -> pg.Rect:
    """绘制统一立体可选卡片（适用于图鉴、存档位、参谋方案、成就卡与塔防种子卡）。"""
    box = pg.Rect(rect_like)
    if not enabled:
        fill_c, border_c, top_hi, bw = "#121c27", "#233344", None, 1
    elif selected:
        fill_c, border_c, top_hi, bw = "#1c3442", accent, "#2b4d60", 2
    elif hover:
        fill_c, border_c, top_hi, bw = "#223648", "#587893", "#30495f", 1
    else:
        fill_c, border_c, top_hi, bw = "#172534", EDGE, "#223447", 1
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
        stripe_col = accent if enabled else "#334658"
        rect(surface, stripe_col, (box.x + 1, box.y + 10, 4, max(8, box.height - 20)), 2)
    return box


def draw_tabs(
    surface: pg.Surface,
    rect_like: RectLike,
    tabs: Sequence[tuple[str, str] | tuple[str, str, str] | tuple[str, str, str, str]],
    active_key: str,
    *,
    mouse: tuple[int, int] = (-1, -1),
    accent: ColorLike = TEAL,
    font_size: int = 14,
) -> list[tuple[pg.Rect, str]]:
    """绘制一体化连接式标签栏，返回 [(rect, key), ...] 热区列表。"""
    box = pg.Rect(rect_like)
    if not tabs:
        return []
    rect(surface, "#101b27", box, 10)
    rect(surface, EDGE, box, 10, 1)
    pad = 4
    gap = 4
    count = len(tabs)
    tab_w = (box.width - pad * 2 - gap * (count - 1)) // count
    tab_h = box.height - pad * 2
    buttons: list[tuple[pg.Rect, str]] = []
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
            rect(surface, "#1f3d4d", trect, 8)
            rect(surface, accent, trect, 8, 1)
            rect(surface, accent, (trect.x + 12, trect.bottom - 3, max(12, trect.width - 24), 3), 2)
        elif hov:
            rect(surface, "#1a2d3e", trect, 8)
        fg = accent if active else (INK if hov else MUTED)
        cur_cx = trect.centerx
        if badge:
            b_surf = label(badge, TYPO["micro"], fg, True)
            bw = b_surf.get_width() + 10
            b_rect = pg.Rect(trect.right - bw - 6, trect.centery - 9, bw, 18)
            rect(surface, "#11222f", b_rect, 9)
            rect(surface, accent if active else EDGE, b_rect, 9, 1)
            txt(surface, badge, *b_rect.center, TYPO["micro"], fg, True, "center")
            cur_cx = (trect.x + b_rect.x) // 2
        if icon:
            t_surf = label(title, font_size, fg, True)
            ic_sz = max(14, min(18, tab_h - 12))
            total_w = ic_sz + 6 + t_surf.get_width()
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
                max(20, trect.right - (sx + ic_sz + 10)),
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
                max(20, trect.width - 12),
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
    """绘制全屏子界面统一 72px 顶栏（徽标 + 标题 + 胶囊 + 右侧动作与返回键）。"""
    buttons: list[tuple[pg.Rect, str]] = []
    rect(surface, "#111c28", (0, 0, W, height))
    ln(surface, EDGE, (0, height - 1), (W, height - 1))
    cy = height // 2
    emblem(surface, 48, cy, 24)
    txt(surface, title, 86, cy, TYPO["h1"], INK, True)
    title_w = label(title, TYPO["h1"], INK, True).get_width()
    cur_x = 86 + title_w + 16
    if subtitle:
        txt(surface, subtitle, cur_x, cy + 1, TYPO["caption"], MUTED, False)
        cur_x += label(subtitle, TYPO["caption"], MUTED, False).get_width() + 14
    for chip in chips:
        c_text = chip[0]
        c_col = chip[1]
        c_icon = chip[2] if len(chip) >= 3 else None
        chip_rect = draw_badge(
            surface, cur_x, cy - 12, c_text, color=c_col, icon=c_icon, font_size=13, height=24
        )
        cur_x = chip_rect.right + 10

    right_x = W - 24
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
    return buttons


def draw_modal_shell(
    surface: pg.Surface,
    rect_like: RectLike,
    title: str,
    *,
    icon: str | None = None,
    accent: ColorLike = TEAL,
    subtitle: str = "",
    mouse: tuple[int, int] = (-1, -1),
    close_action: str = "close",
    show_close: bool = True,
    scrim_alpha: int = 206,
) -> tuple[pg.Rect, pg.Rect, list[tuple[pg.Rect, str]]]:
    """绘制统一居中弹窗外壳（遮罩 + 卡片 + 顶栏 + 分割线），返回 (card_rect, content_rect, buttons)。"""
    shade = pg.Surface((W, H), pg.SRCALPHA)
    shade.fill((4, 10, 17, max(0, min(255, int(scrim_alpha)))))
    surface.blit(shade, (0, 0))

    card = pg.Rect(rect_like)
    draw_panel(surface, card, style="modal", accent=accent, radius=18)

    buttons: list[tuple[pg.Rect, str]] = []
    header_cy = card.y + 36
    title_x = card.x + 28
    if icon:
        draw_icon(surface, icon, title_x + 12, header_cy, size=24, color=accent)
        title_x += 36
    txt(surface, title, title_x, header_cy, TYPO["h1"] - 2, INK, True)
    if subtitle:
        tw = label(title, TYPO["h1"] - 2, INK, True).get_width()
        txt(surface, subtitle, title_x + tw + 14, header_cy + 1, TYPO["caption"], MUTED, False)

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
    ln(surface, EDGE, (card.x + 26, div_y), (card.right - 26, div_y))
    content = pg.Rect(card.x + 26, div_y + 14, card.width - 52, card.bottom - div_y - 30)
    return card, content, buttons


def draw_toggle(
    surface: pg.Surface,
    rect_like: RectLike,
    checked: bool,
    *,
    hover: bool = False,
    enabled: bool = True,
    accent: ColorLike = TEAL,
) -> pg.Rect:
    """绘制胶囊滑动开关控件（带清晰开/关状态与悬停边框反馈）。"""
    box = pg.Rect(rect_like)
    rad = box.height // 2
    if not enabled:
        track_col, border_col, knob_col = "#172230", "#263647", "#4c6275"
    elif checked:
        track_col = "#1e4b52" if not hover else "#275f68"
        border_col = accent
        knob_col = accent
    else:
        track_col = "#152333" if not hover else "#1e3246"
        border_col = "#56748d" if hover else EDGE
        knob_col = MUTED if not hover else INK
    rect(surface, track_col, box, rad)
    rect(surface, border_col, box, rad, 1)
    knob_r = max(6, box.height // 2 - 4)
    knob_x = (box.right - rad) if checked else (box.x + rad)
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
        INK if total > 1 else MUTED,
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
    """清空皮肤与图标缓存（供测试或热重载调用）。"""
    _load_skin_raw.cache_clear()
    _load_icon_raw.cache_clear()
    _cached_button_skin.cache_clear()
    _cached_panel_skin.cache_clear()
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
