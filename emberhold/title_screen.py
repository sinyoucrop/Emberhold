"""昼灰余烬 × 熔金炉火：全屏视差活态要塞主菜单（自适应 W×H，默认 1280×800）。"""

from __future__ import annotations

import json
import math
import random
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import pygame as pg

from .art import (
    GOLD,
    MUTED,
    H,
    W,
    dot,
    emblem,
    ln,
    poly,
    rect,
    txt,
)
from .config import CLASSIC_SPEC, HP, get_map_spec
from .ui_skin import TYPO, draw_badge, draw_button

TITLE_VERSION = "v2.1"

# Bundle C 昼灰余烬 × 熔金炉火色板（避免 mint-green SaaS 感，保证教室投影可读性）
_SKY_TOP = (18, 22, 34)  # #121622
_SKY_MID = (92, 59, 76)  # #5c3b4c
_SKY_HORIZON = (178, 83, 52)  # #b25334
_SKY_ABYSS = (19, 20, 29)  # #13141d
_OUTLINE = "#15121d"
_BONE = "#f2ede4"
_SLATE_MUTED = "#a7b1c2"
_FORGE_GOLD = "#ffb347"
_BRASS = "#c79a58"
_BRASS_DIM = "#6f5838"
_EMBER = "#ff7c44"
_IRON_EDGE = "#464f62"
_IRON_DEEP = "#181c26"


@dataclass(frozen=True)
class _MenuSpec:
    """主菜单动作项元数据。"""

    action: str
    title: str
    icon: str
    tooltip: str
    style: str = "normal"


_MENU_ORDER: tuple[_MenuSpec, ...] = (
    _MenuSpec("continue", "继续游戏", "retry", "读取最近存档继续征战", style="gold"),
    _MenuSpec("new_game", "开始游戏", "play", "选择地图、难度与 AI 开启新局", style="main"),
    _MenuSpec("tutorial", "教程", "tutorial", "6 步实战引导 · 手把手过第 1 波"),
    _MenuSpec("almanac", "图鉴", "book", "防御塔与敌军动态特性图鉴 [G]"),
    _MenuSpec("sandbox", "沙盒", "sandbox", "攻防沙盒 · 三档 AI 横向对决"),
    _MenuSpec("archive", "战报", "archive", "本地战报回放与种子挑战 [F2]"),
    _MenuSpec("career", "生涯", "career", "生涯战绩统计与成就徽章"),
    _MenuSpec("settings", "设置", "settings", "系统设置 · 音量 / 倍速 / 画面"),
    _MenuSpec("quit", "退出游戏", "quit", "退出余烬要塞", style="danger"),
)

_SHORT_MAP_NAMES: dict[str, str] = {
    CLASSIC_SPEC.key: "灰壁",
    "citadel": "中庭",
}


# ---------------------------------------------------------------------------
# 轻量自包含 forge 素材读取（支持 PyInstaller _MEIPASS，缺失时优雅降级）
# ---------------------------------------------------------------------------


def _forge_root() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "assets" / "forge"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parents[1] / "assets" / "forge"


def _to_rgba(surf: pg.Surface) -> pg.Surface:
    if pg.display.get_surface() is not None:
        return surf.convert_alpha()
    out = pg.Surface(surf.get_size(), pg.SRCALPHA)
    out.blit(surf, (0, 0))
    return out


@lru_cache(maxsize=64)
def _load_forge_png(rel_path: str) -> pg.Surface | None:
    path = _forge_root() / rel_path
    if not path.is_file():
        return None
    try:
        return _to_rgba(pg.image.load(str(path)))
    except (pg.error, OSError):
        return None


@lru_cache(maxsize=1)
def _load_manifest() -> dict[str, Any]:
    path = _forge_root() / "manifest.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=32)
def _scaled_forge_png(rel_path: str, scale: float) -> pg.Surface | None:
    raw = _load_forge_png(rel_path)
    if raw is None:
        return None
    nw = max(1, round(raw.get_width() * scale))
    nh = max(1, round(raw.get_height() * scale))
    if (nw, nh) == raw.get_size():
        return raw
    return pg.transform.scale(raw, (nw, nh))


@lru_cache(maxsize=24)
def _quarter_glow(radius: int, color_hex: str, alpha: int) -> pg.Surface:
    """1/4 分辨率预焙暖光光晕，放大后柔化且几乎零显存/CPU 开销。"""
    r = max(8, radius // 4)
    small = pg.Surface((r * 2, r * 2), pg.SRCALPHA)
    rgb = pg.Color(color_hex)[:3]
    for i in range(r, 0, -1):
        falloff = (1.0 - i / r) ** 1.85
        a = max(0, min(255, int(alpha * falloff)))
        if a > 0:
            pg.draw.circle(small, (*rgb, a), (r, r), i)
    return pg.transform.smoothscale(small, (radius * 2, radius * 2))


@lru_cache(maxsize=16)
def _cached_ornate_divider(half_w: int, dh: int) -> tuple[pg.Surface, pg.Surface] | None:
    """缓存黄铜染色对称花纹分割线（零每帧 copy/scale 开销）。"""
    img = _load_forge_png("ui/divider_ornate.png")
    if img is None:
        return None
    left_seg = pg.transform.scale(img, (max(24, half_w), dh)).copy()
    left_seg.fill((224, 182, 112, 255), special_flags=pg.BLEND_RGBA_MULT)
    right_seg = pg.transform.flip(left_seg, True, False)
    return left_seg, right_seg


@lru_cache(maxsize=16)
def _build_sky_surface(w: int, h: int) -> pg.Surface:
    """预烘焙暮蓝灰 → 暖灰余烬地平线垂直渐变 + 稀疏像素星尘。"""
    surf = pg.Surface((w, h))
    mid_stop = 0.50
    hor_stop = 0.72
    for y in range(h):
        t = y / max(1, h - 1)
        if t < mid_stop:
            u = t / mid_stop
            c = tuple(round(_SKY_TOP[i] + (_SKY_MID[i] - _SKY_TOP[i]) * u) for i in range(3))
        elif t < hor_stop:
            u = (t - mid_stop) / (hor_stop - mid_stop)
            c = tuple(round(_SKY_MID[i] + (_SKY_HORIZON[i] - _SKY_MID[i]) * u) for i in range(3))
        else:
            u = (t - hor_stop) / (1.0 - hor_stop)
            c = tuple(
                round(_SKY_HORIZON[i] + (_SKY_ABYSS[i] - _SKY_HORIZON[i]) * u) for i in range(3)
            )
        surf.fill(c, (0, y, w, 1))

    # 微弱像素星尘（仅在上半天穹）
    rng = random.Random(20261231)
    for _ in range(98):
        sx = rng.randrange(0, w)
        sy = rng.randrange(0, int(h * 0.44))
        tone = rng.choice(((154, 166, 194), (118, 128, 156), (205, 190, 168)))
        sz = 2 if rng.random() < 0.25 else 1
        surf.fill(tone, (sx, sy, sz, sz))

    # 低悬的夕阳用阶梯像素和分色带绘制，云层与前景山脊独立移动。
    cx, cy, radius = round(w * 0.502), round(h * 0.402), round(h * 0.093)
    for r, a in ((320, 138), (154, 156)):
        halo = _quarter_glow(r, "#ff7841", a)
        surf.blit(halo, halo.get_rect(center=(cx, cy)))
    for y in range(-radius, radius, 3):
        half = 3 * round(math.sqrt(max(0, radius**2 - (y + 1) ** 2)) / 3)
        band = int(9 * (y + radius) / (2 * radius))
        surf.fill((255, 226 - 12 * band, 153 - 11 * band), (cx - half, cy + y, half * 2, 3))
    for _ in range(38):
        x = rng.randrange(cx - 300, cx + 245)
        y = rng.randrange(cy + 10, cy + 136, 3)
        surf.fill(rng.choice(("#b35f50", "#d47755", "#f99b60")), (x, y, rng.randrange(8, 92), 2))

    # 远处低透明度余烬地平线辉光（α≤26%）
    bloom = _quarter_glow(round(w * 0.28), "#e07a3a", 62)
    surf.blit(
        bloom, (round(w * 0.34) - bloom.get_width() // 2, round(h * 0.60) - bloom.get_height() // 2)
    )
    bloom_side = _quarter_glow(round(w * 0.19), "#c96233", 44)
    surf.blit(
        bloom_side,
        (
            round(w * 0.15) - bloom_side.get_width() // 2,
            round(h * 0.64) - bloom_side.get_height() // 2,
        ),
    )
    return surf


@lru_cache(maxsize=8)
def _build_far_ridge(w: int, h: int, pad: int = 44) -> pg.Surface:
    """远景火山群山剪影（左右额外延伸 pad 像素以支持鼠标视差无穿帮）。"""
    rw = w + pad * 2
    surf = pg.Surface((rw, h), pg.SRCALPHA)
    pts_norm = [
        (0.00, 0.72),
        (0.06, 0.63),
        (0.11, 0.67),
        (0.17, 0.56),
        (0.22, 0.53),
        (0.28, 0.60),
        (0.35, 0.48),
        (0.40, 0.46),
        (0.44, 0.50),
        (0.51, 0.58),
        (0.57, 0.52),
        (0.64, 0.62),
        (0.71, 0.55),
        (0.78, 0.60),
        (0.86, 0.49),
        (0.92, 0.54),
        (1.00, 0.62),
    ]
    poly_pts = [(round(nx * rw), round(ny * h)) for nx, ny in pts_norm]
    rim_pts = poly_pts[:]
    poly_pts.extend([(rw, h), (0, h)])
    # 暮色山脊上的碎岩、坡面和远处哨楼。
    rng = random.Random(722)
    for left, right in zip(rim_pts, rim_pts[1:]):
        x0, y0 = left
        x1, y1 = right
        for x in range(x0, x1, 4):
            y = round(y0 + (x - x0) * (y1 - y0) / (x1 - x0)) - rng.randrange(1, 10)
            surf.fill((67, 47, 61), (x, y, 4, 18))
            if x % 16 == 0:
                surf.fill((175, 88, 68), (x, y, 4, 2))
    for tx, ty in (rim_pts[3], rim_pts[9], rim_pts[12]):
        for offset, height in ((-17, 26), (0, 46), (17, 19)):
            xx, yy = tx + offset, ty - height
            surf.fill((57, 44, 59), (xx - 7, yy, 14, height + 22))
            pg.draw.polygon(surf, (57, 44, 59), [(xx - 10, yy), (xx, yy - 16), (xx + 10, yy)])
            surf.fill((245, 153, 76), (xx - 1, yy + 6, 3, 6))
    pg.draw.polygon(surf, (49, 41, 57, 255), poly_pts)
    for point in rim_pts[1:-1]:
        x, y = point
        pg.draw.polygon(surf, (61, 46, 61), [(x, y + 4), (x - 76, y + 96), (x - 19, y + 75)])

    # 火山背光暖灰脊线
    pg.draw.lines(surf, (86, 62, 62, 165), False, rim_pts, 2)
    return surf


@lru_cache(maxsize=8)
def _build_mid_ridge(w: int, h: int, pad: int = 44) -> pg.Surface:
    """中景玄武岩裂谷山脉与微弱熔岩脉络。"""
    rw = w + pad * 2
    surf = pg.Surface((rw, h), pg.SRCALPHA)
    pts_norm = [
        (0.00, 0.76),
        (0.08, 0.70),
        (0.16, 0.73),
        (0.24, 0.64),
        (0.31, 0.68),
        (0.41, 0.61),
        (0.49, 0.67),
        (0.59, 0.71),
        (0.67, 0.66),
        (0.74, 0.73),
        (0.82, 0.68),
        (0.91, 0.62),
        (1.00, 0.70),
    ]
    poly_pts = [(round(nx * rw), round(ny * h)) for nx, ny in pts_norm]
    rim_pts = poly_pts[:]
    poly_pts.extend([(rw, h), (0, h)])
    pg.draw.polygon(surf, (22, 25, 36, 255), poly_pts)
    pg.draw.lines(surf, (66, 54, 58, 175), False, rim_pts, 2)

    # 山脊上的松林与村舍随中景一起移动，避开近景炉火。
    for a, b in zip(rim_pts, rim_pts[1:]):
        for x in range(a[0] + 5, b[0], 13):
            y = round(a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]))
            if x % 11 < 3:
                surf.fill("#262334", (x - 6, y - 10, 14, 13))
                pg.draw.polygon(surf, "#1b1b29", [(x - 9, y - 10), (x, y - 17), (x + 9, y - 10)])
                surf.fill("#dd9156", (x - 3, y - 7, 3, 3))
                surf.fill("#875448", (x + 3, y - 7, 2, 3))
            elif x % 7 < 5:
                for j in range(4):
                    surf.fill(
                        "#1a1b2a", (x - 1 - j, y + 2 - (4 - j) * (3 + x % 4), 3 + j * 2, 4 + x % 4)
                    )

    # 远崖熔岩细裂缝（极克制，烘托余烬主题）
    fissures = (
        [(0.23, 0.70), (0.25, 0.74), (0.24, 0.79)],
        [(0.40, 0.66), (0.42, 0.70), (0.41, 0.75)],
        [(0.90, 0.67), (0.89, 0.72), (0.91, 0.77)],
    )
    for seg in fissures:
        fpts = [(round(nx * rw), round(ny * h)) for nx, ny in seg]
        pg.draw.lines(surf, (194, 96, 46, 130), False, fpts, 2)
    return surf


def _draw_fallback_keep(
    surf: pg.Surface, cx: int, bottom_y: int, w: int, h: int, style: str
) -> None:
    """forge 地标缺失时的优雅像素剪影降级。"""
    top_y = bottom_y - h
    body = pg.Rect(cx - w // 2, top_y + h // 3, w, h - h // 3)
    pg.draw.rect(surf, (38, 43, 57, 255), body)
    pg.draw.rect(surf, (21, 18, 29, 255), body, 2)
    if style == "spire":
        pg.draw.polygon(
            surf,
            (46, 53, 69, 255),
            [(cx, top_y), (cx - w // 3, top_y + h // 2), (cx + w // 3, top_y + h // 2)],
        )
        pg.draw.polygon(
            surf,
            (58, 65, 84, 255),
            [
                (cx - w // 3, top_y + h // 4),
                (cx - w // 2, top_y + h // 2),
                (cx - w // 6, top_y + h // 2),
            ],
        )
    elif style == "beacon":
        pg.draw.rect(surf, (52, 58, 74, 255), (cx - w // 4, top_y + h // 6, w // 2, h // 3))
        pg.draw.circle(surf, (255, 179, 71, 255), (cx, top_y + h // 8), max(8, w // 6))
    else:
        pg.draw.rect(surf, (50, 56, 72, 255), (cx - w // 4, top_y + 12, w // 2, h // 3))
        for wx in range(-1, 2):
            pg.draw.rect(
                surf, (255, 180, 76, 255), (cx + wx * (w // 4) - 5, top_y + h // 2, 10, 14)
            )


def _blit_ground_strip(
    surf: pg.Surface, tile_img: pg.Surface | None, x0: int, x1: int, y: int, h: int
) -> None:
    if tile_img is None:
        pg.draw.rect(surf, (38, 44, 58, 255), (x0, y, x1 - x0, h))
        return
    tw, th = tile_img.get_size()
    for tx in range(x0, x1, tw):
        for ty in range(y, y + h, th):
            surf.blit(tile_img, (tx, ty))


def _build_fortress_layer(
    w: int, h: int, pad: int = 44
) -> tuple[pg.Surface, dict[str, tuple[int, int]]]:
    """预烘焙阶梯石崖、4 座锻造地标建筑、前景城垛与火盆锚点。"""
    fw = w + pad * 2
    surf = pg.Surface((fw, h), pg.SRCALPHA)
    sx = w / 1280.0
    sy = h / 800.0

    # 1. 连续玄武岩悬崖台地（左侧主堡台地 + 断桥鞍部 + 右翼烽火台）
    ridge_pts = [
        (0, round(608 * sy)),
        (round(pad + 42 * sx), round(608 * sy)),
        (round(pad + 76 * sx), round(592 * sy)),
        (round(pad + 305 * sx), round(592 * sy)),
        (round(pad + 338 * sx), round(578 * sy)),
        (round(pad + 566 * sx), round(578 * sy)),
        (round(pad + 596 * sx), round(610 * sy)),
        (round(pad + 772 * sx), round(610 * sy)),
        (round(pad + 838 * sx), round(650 * sy)),
        (round(pad + 995 * sx), round(648 * sy)),
        (round(pad + 1046 * sx), round(612 * sy)),
        (fw, round(612 * sy)),
        (fw, h),
        (0, h),
    ]
    pg.draw.polygon(surf, (25, 29, 40, 255), ridge_pts)

    # 2. 放置 4 座 forged 地标建筑（底盘自然嵌入石垛后方，绝无悬浮圆盘）
    keep_scale = max(1.2, min(2.0, round(1.92 * min(sx, sy), 2)))
    bast_a_scale = max(1.2, min(2.0, round(1.88 * min(sx, sy), 2)))
    gate_scale = max(1.1, min(1.8, round(1.52 * min(sx, sy), 2)))
    bast_b_scale = max(1.0, min(1.6, round(1.42 * min(sx, sy), 2)))

    placements = [
        # (key, rel_path, scale, cx, base_y, fallback_w, fallback_h, fallback_style)
        (
            "bastion_a",
            "landmarks/title_bastion_a.png",
            bast_a_scale,
            pad + round(192 * sx),
            round(648 * sy),
            190,
            250,
            "spire",
        ),
        (
            "gate",
            "landmarks/gate_tower.png",
            gate_scale,
            pad + round(672 * sx),
            round(662 * sy),
            185,
            175,
            "gate",
        ),
        (
            "core_keep",
            "landmarks/core_keep.png",
            keep_scale,
            pad + round(446 * sx),
            round(650 * sy),
            220,
            230,
            "keep",
        ),
        (
            "bastion_b",
            "landmarks/title_bastion_b.png",
            bast_b_scale,
            pad + round(1196 * sx),
            round(658 * sy),
            130,
            170,
            "beacon",
        ),
    ]
    anchors: dict[str, tuple[int, int]] = {}
    core_top_y = round(370 * sy)
    for key, rel, sc, cx, base_y, fw_fb, fh_fb, fb_style in placements:
        img = _scaled_forge_png(rel, sc)
        if img is not None:
            rect_pos = img.get_rect(midbottom=(cx, base_y))
            surf.blit(img, rect_pos.topleft)
            anchors[key] = (cx, rect_pos.top)
            if key == "core_keep":
                core_top_y = rect_pos.top
                # core_keep.png 烟囱中心相对画幅中心右偏 +7.5px
                anchors["flame_main"] = (cx + round(7.5 * sc), rect_pos.top + round(3 * sc))
        else:
            _draw_fallback_keep(surf, cx, base_y, round(fw_fb * sx), round(fh_fb * sy), fb_style)
            anchors[key] = (cx, base_y - round(fh_fb * sy))
            if key == "core_keep":
                anchors["flame_main"] = (cx, base_y - round(fh_fb * sy))

    # 3. 连续前景城墙与玄武岩悬崖底座（统一齐平接缝，底部平滑过渡进灰雾深渊）
    wall_y = round(614 * sy)
    wall_face = _load_forge_png("tiles/pass_wall_face.png")
    wall_top = _load_forge_png("tiles/pass_wall_top.png")
    battlement = _load_forge_png("tiles/battlement_h.png")
    pg.draw.rect(surf, (19, 22, 31, 255), (0, wall_y + 18, fw, h - wall_y))
    x0, x1, top_y = 0, fw, wall_y
    pg.draw.rect(surf, (27, 31, 42, 255), (x0, top_y, x1 - x0, max(0, round(112 * sy))))
    _blit_ground_strip(surf, wall_face, x0, x1, top_y + 14, round(32 * sy))
    _blit_ground_strip(surf, wall_face, x0, x1, top_y + 46, round(44 * sy))
    if wall_top is not None:
        tw = wall_top.get_width()
        for tx in range(x0, x1, tw):
            surf.blit(wall_top, (tx, top_y - 6))
    if battlement is not None:
        bw = battlement.get_width()
        for tx in range(x0, x1, bw):
            surf.blit(battlement, (tx, top_y - 26))
    else:
        for tx in range(x0, x1, 32):
            pg.draw.rect(surf, (58, 66, 82, 255), (tx, top_y - 16, 20, 16))
    pg.draw.line(surf, (108, 118, 140, 140), (x0, top_y - 4), (x1, top_y - 4), 1)
    pg.draw.line(surf, (21, 18, 29, 255), (x0, top_y + 16), (x1, top_y + 16), 2)
    pg.draw.line(surf, (21, 18, 29, 220), (x0, top_y + 48), (x1, top_y + 48), 2)

    # 在连续墙面内嵌石拱券和暖色射孔。
    for x in range(30, fw, 104):
        y = wall_y + 63
        for radius, color in ((24, "#151623"), (21, "#444859"), (17, "#101422")):
            pg.draw.circle(surf, color, (x, y), radius)
            surf.fill(color, (x - radius, y, radius * 2, 50))
        surf.fill("#686579", (x - 4, y - 25, 8, 10))
        surf.fill("#824333", (x - 6, y - 5, 12, 26))
        surf.fill("#ffad53", (x - 3, y - 4, 6, 21))
        surf.fill("#ffe39e", (x - 2, y - 3, 4, 10))
        light = _quarter_glow(44, "#ff7d36", 112)
        surf.blit(light, light.get_rect(center=(x, y + 6)))
    chasm_glow = _quarter_glow(round(120 * sx), "#d96b34", 44)
    surf.blit(
        chasm_glow,
        (
            pad + round(908 * sx) - chasm_glow.get_width() // 2,
            round(692 * sy) - chasm_glow.get_height() // 2,
        ),
    )

    # 4. 沿城墙摆放静态火盆底座坐标与旗帜坐标
    anchors.setdefault("flame_main", (pad + round(460 * sx), core_top_y + 4))
    anchors["beacon_flame"] = (pad + round(1196 * sx), round(480 * sy))
    anchors["brazier_1"] = (pad + round(118 * sx), round(594 * sy))
    anchors["brazier_2"] = (pad + round(312 * sx), round(594 * sy))
    anchors["brazier_3"] = (pad + round(566 * sx), round(594 * sy))
    anchors["brazier_4"] = (pad + round(748 * sx), round(594 * sy))
    anchors["brazier_5"] = (pad + round(1062 * sx), round(602 * sy))
    anchors["banner_1"] = (pad + round(258 * sx), round(584 * sy))
    anchors["banner_2"] = (pad + round(610 * sx), round(584 * sy))
    anchors["banner_3"] = (pad + round(1118 * sx), round(592 * sy))

    # 底部低对比度灰雾平滑渐变遮罩，融掉底边接缝
    mist_h = max(60, round(158 * sy))
    mist = pg.Surface((fw, mist_h), pg.SRCALPHA)
    for my in range(mist_h):
        a = round(235 * (my / max(1, mist_h - 1)) ** 1.45)
        mist.fill((17, 20, 29, a), (0, my, fw, 1))
    surf.blit(mist, (0, h - mist_h))
    return surf, anchors


def _pick_continue_save(saves: Sequence[Any]) -> Any | None:
    """从存档摘要列表中选出最适合继续游戏的有效存档（忽略空位与损坏文件）。"""
    valid = [
        item
        for item in saves
        if getattr(item, "exists", False) and not getattr(item, "corrupted", False)
    ]
    if not valid:
        return None
    return max(
        valid,
        key=lambda item: (
            str(getattr(item, "saved_at", "") or ""),
            1 if getattr(item, "slot", "") == "autosave" else 0,
        ),
    )


def _format_save_subtitle(summary: Any) -> str:
    """将有效存档摘要压缩为紧凑芯片副标题，例如：灰壁 · W3 · 24HP。"""
    map_key = str(getattr(summary, "map_key", "pass") or "pass")
    short_name = _SHORT_MAP_NAMES.get(map_key)
    if short_name is None:
        try:
            short_name = get_map_spec(map_key).name
        except ValueError:
            short_name = map_key
    wave = max(1, int(getattr(summary, "wave", 1) or 1))
    hp = max(0, int(getattr(summary, "hp", HP)))
    return f"{short_name} · W{wave} · {hp}HP"


def _make_ember_particles(
    count: int = 46,
) -> list[tuple[float, float, float, float, int, int, str]]:
    """生成确定性余烬火花与斜飘灰烬雪粒：(nx, ny, vx, vy, size_x, size_y, color)。"""
    rng = random.Random(1337)
    items: list[tuple[float, float, float, float, int, int, str]] = []
    for idx in range(count):
        if idx < 28:
            # 上升的熔金余烬火花
            nx = rng.random()
            ny = rng.random()
            vx = rng.uniform(-0.012, 0.018)
            vy = rng.uniform(-0.075, -0.025)
            sz = 2
            col = rng.choice(("#ffd479", "#ffb347", "#ff8a4c", "#ff6842"))
            items.append((nx, ny, vx, vy, sz, sz, col))
        else:
            # 斜飘的灰白余烬雪屑
            nx = rng.random()
            ny = rng.random()
            vx = rng.uniform(-0.026, -0.008)
            vy = rng.uniform(0.016, 0.042)
            col = rng.choice(("#8892a6", "#646d82", "#b3a89d"))
            items.append((nx, ny, vx, vy, 2, 2, col))
    return items


class TitleScreen:
    """全画布视差活态余烬要塞主菜单：左侧宏大城塞剪影与徽标，右侧轻盈锻铁铭牌菜单。"""

    def __init__(
        self,
        *,
        settings: Any | None = None,
        saves: Sequence[Any] = (),
        on_action: Callable[[str], None] | None = None,
        version: str = TITLE_VERSION,
    ):
        self.s = pg.Surface((W, H))
        self.mouse: tuple[int, int] = (-1, -1)
        self._last_mouse: tuple[int, int] = (-1, -1)
        self.buttons: list[tuple[pg.Rect, str]] = []
        self.pending = False
        self.on_action = on_action
        self.version = version
        self.last_action: str | None = None
        self._elapsed = 0.0
        self._idle = 0.0
        self._idle_mouse = (-1, -1)
        self._demo = None
        self.reduced = False
        self.settings = settings
        self.saves: tuple[Any, ...] = tuple(saves)
        self.continue_save: Any | None = _pick_continue_save(self.saves)
        self.selected_index = 0 if self.continue_save is not None else 1
        self._particles = _make_ember_particles(46)
        self._parallax_x = 0.0
        self._parallax_y = 0.0
        self._cached_scrim: dict[tuple[int, int], pg.Surface] = {}
        self._cached_clouds: list[
            tuple[float, float, int, int, float, tuple[int, int, int, int]]
        ] = [
            (0.08, 0.14, 180, 22, 0.008, (40, 46, 66, 90)),
            (0.42, 0.21, 220, 26, 0.006, (45, 50, 70, 80)),
            (0.76, 0.12, 160, 18, 0.010, (37, 43, 62, 75)),
            (0.18, 0.34, 260, 24, 0.005, (52, 46, 60, 72)),
            (0.64, 0.38, 210, 20, 0.007, (58, 46, 54, 68)),
        ]

    def refresh(
        self,
        *,
        settings: Any | None = None,
        saves: Sequence[Any] | None = None,
    ) -> None:
        """更新设置与存档摘要并校正当前键盘聚焦项。"""
        if settings is not None:
            self.settings = settings
        if saves is not None:
            self.saves = tuple(saves)
            self.continue_save = _pick_continue_save(self.saves)
        if not self._is_enabled(self.selected_index):
            self.selected_index = self._first_enabled_index()

    @property
    def can_continue(self) -> bool:
        """是否存在至少一个未损坏的有效存档。"""
        return self.continue_save is not None

    @property
    def recommend_tutorial(self) -> bool:
        """首次体验未看过教程时柔和显示推荐角标，绝不强制弹窗。"""
        if self.settings is None:
            return True
        return not bool(getattr(self.settings, "tutorial_seen", False))

    @property
    def selected_action(self) -> str:
        """返回当前键盘选中的菜单动作标识。"""
        return _MENU_ORDER[self.selected_index].action

    def _is_enabled(self, index: int) -> bool:
        if not (0 <= index < len(_MENU_ORDER)):
            return False
        if _MENU_ORDER[index].action == "continue":
            return self.can_continue
        return True

    def _first_enabled_index(self) -> int:
        for idx in range(len(_MENU_ORDER)):
            if self._is_enabled(idx):
                return idx
        return 1

    def _move_selection(self, delta: int) -> None:
        total = len(_MENU_ORDER)
        idx = self.selected_index
        for _ in range(total):
            idx = (idx + delta) % total
            if self._is_enabled(idx):
                self.selected_index = idx
                return

    def _emit(self, action: str) -> None:
        if action == "continue" and not self.can_continue:
            return
        self.last_action = action
        if self.on_action is not None:
            self.on_action(action)

    def update(self, dt: float) -> None:
        """推进余烬动画、云层飘动与鼠标视差平滑阻尼。"""
        step = max(0.0, float(dt))
        self._elapsed += step
        if self.mouse != self._idle_mouse or self.reduced:
            self._idle = 0.0
            self._idle_mouse = self.mouse
        self._idle += step
        if self._idle >= 36:
            if self._demo is None:
                # Isolated first-wave exhibition. No DesktopGame, saves or user history.
                from .game import Game

                demo = Game(classic=True, map_key="citadel", muted=True)
                for kind, q in ((1, (8, 6)), (1, (12, 14)), (2, (12, 8)), (0, (8, 12))):
                    demo.tool = kind
                    demo.edit(q)
                demo.launch()
                self._demo = demo
            demo = self._demo
            if demo.mode == "report":
                if demo._anim_phase - demo.deck.finish_time > 1.5:
                    demo.start_play()
            else:
                demo.deck.focus = True
            demo.update(step)
            if self._idle >= 52:
                self._idle = 0.0
        if self.mouse[0] >= 0 and self.mouse[1] >= 0:
            tx = max(-1.0, min(1.0, (self.mouse[0] / max(1, W)) * 2.0 - 1.0)) * 12.0
            ty = max(-1.0, min(1.0, (self.mouse[1] / max(1, H)) * 2.0 - 1.0)) * 4.0
        else:
            tx, ty = 0.0, 0.0
        blend = min(1.0, step * 6.0) if step > 0 else 0.0
        self._parallax_x += (tx - self._parallax_x) * blend
        self._parallax_y += (ty - self._parallax_y) * blend

    def click(self, button: int) -> None:
        """仅响应左键点击命中有效菜单按钮；右键不执行破坏性操作。"""
        if self._idle >= 36:
            self._idle = 0.0
            return
        self._idle = 0.0
        if button != 1:
            return
        if not self.buttons:
            self.draw()
        for area, action in self.buttons:
            if area.collidepoint(self.mouse):
                for idx, spec in enumerate(_MENU_ORDER):
                    if spec.action == action:
                        self.selected_index = idx
                        break
                self._emit(action)
                return

    def key(self, k: int) -> None:
        """支持上下方向键与回车导航；Esc 不执行退出或破坏性操作。"""
        if self._idle >= 36:
            self._idle = 0.0
            return
        self._idle = 0.0
        if k in (pg.K_UP, pg.K_w, pg.K_LEFT):
            self._move_selection(-1)
        elif k in (pg.K_DOWN, pg.K_s, pg.K_RIGHT):
            self._move_selection(1)
        elif k in (pg.K_RETURN, pg.K_KP_ENTER, pg.K_SPACE):
            if self._is_enabled(self.selected_index):
                self._emit(self.selected_action)
        elif k == pg.K_F2:
            self._emit("archive")
        elif k == pg.K_g:
            self._emit("almanac")
        elif k == pg.K_ESCAPE:
            return

    def _right_scrim(self, w: int, h: int) -> pg.Surface:
        """极轻薄的右侧羽化暗纱（绝非厚重不透明圆角登录框！）。"""
        key = (w, h)
        cached = self._cached_scrim.get(key)
        if cached is not None:
            return cached
        scrim = pg.Surface((w, h), pg.SRCALPHA)
        for x in range(w):
            u = x / max(1, w - 1)
            a = round(148 * (u**1.35))
            scrim.fill((14, 17, 25, a), (x, 0, 1, h))
        self._cached_scrim[key] = scrim
        return scrim

    def _draw_ornate_divider(
        self, s: pg.Surface, x: int, y: int, width: int, ornate: bool = False
    ) -> None:
        """优先绘制黄铜染色分割线（剔除纯白高光与端头毛刺），缺失时几何降级。"""
        if ornate:
            segs = _cached_ornate_divider(width // 2, 12)
            if segs is not None:
                left_seg, right_seg = segs
                s.blit(left_seg, (x, y - 6))
                s.blit(right_seg, (x + width - right_seg.get_width(), y - 6))
                return
        ln(s, _BRASS_DIM, (x, y), (x + width, y), 1)
        if ornate:
            cx = x + width // 2
            poly(s, _BRASS, [(cx, y - 5), (cx + 6, y), (cx, y + 5), (cx - 6, y)])
        else:
            poly(s, _BRASS_DIM, [(x + 4, y - 3), (x + 7, y), (x + 4, y + 3), (x + 1, y)])
            poly(
                s,
                _BRASS_DIM,
                [
                    (x + width - 4, y - 3),
                    (x + width - 1, y),
                    (x + width - 4, y + 3),
                    (x + width - 7, y),
                ],
            )

    def _draw_layer0_sky_and_ridges(self, s: pg.Surface, px: float) -> None:
        """Layer 0：暮蓝灰余烬天空、慢速像素灰云与双层视差火山山脊。"""
        s.blit(_build_sky_surface(W, H), (0, 0))

        # 慢速像素灰云
        for base_nx, ny, cw, ch, speed, col in self._cached_clouds:
            drift = (base_nx + self._elapsed * speed) % 1.25 - 0.12
            cx = round(drift * W - px * 0.25)
            cy = round(ny * H)
            # 错落的云肩和碎金边。
            for left, right, level in (
                (0.31, 0.56, -2),
                (0.24, 0.67, -1),
                (0.12, 0.81, 0),
                (0.04, 0.9, 1),
                (0.16, 0.72, 2),
            ):
                s.fill(col[:3], (cx + int(cw * left), cy + level * 4, int(cw * (right - left)), 4))
            s.fill((165, 94, 74), (cx + cw // 4, cy + 12, cw // 2, 2))
            s.fill((131, 78, 72), (cx + cw * 3 // 4, cy + 8, cw // 4, 2))
        pad = 44
        # 归鸦在云层与山脊之间掠过夕照。
        t = self._elapsed
        lead = (W * 0.43 + t * 33) % (W + 200) - 30
        for i, dy in enumerate((0, -13, 16, -20, 8)):
            x = round(lead - i * 23 - px * 0.3)
            y = round(H * 0.36 + dy + 8 * math.sin(t * 0.9 + i))
            lift = round(2 * math.sin(t * 9 + i * 1.7))
            s.fill("#211b30", (x, y, 4, 3))
            for d in (-1, 1):
                s.fill("#211b30", (x + d * 4, y - 1, 4, 2))
                s.fill("#211b30", (x + d * 7, y - 1 + lift, 4, 2))
        if not self.reduced and t % 31 < 9:
            from .scenery import wyrm

            s.blit(
                wyrm(int(t * 6) % 8),
                (round((t % 31) * 166 - 138), round(303 - 6 * (t % 31) + 8 * math.sin(t * 2))),
            )
        far_ridge = _build_far_ridge(W, H, pad)
        s.blit(far_ridge, (-pad - round(px * 0.35), 0))

        # 呼吸式火山炉火地平线脉冲（1/4-res 预焙，α≤28%）
        pulse = 0.5 + 0.5 * math.sin(self._elapsed * 1.9)
        ember_haze = _quarter_glow(round(min(W, H) * 0.30), "#ff7b36", int(46 + 22 * pulse))
        s.blit(
            ember_haze,
            (
                round(W * 0.35 - px * 0.5) - ember_haze.get_width() // 2,
                round(H * 0.62) - ember_haze.get_height() // 2,
            ),
        )

        mid_ridge = _build_mid_ridge(W, H, pad)
        s.blit(mid_ridge, (-pad - round(px * 0.60), 0))

    def _draw_layer1_citadel(self, s: pg.Surface, px: float) -> None:
        """Layer 1：锻造地标城堡群、动态圣火柱、摇曳城墙火盆、战旗与窗光闪烁。"""
        pad = 44
        fort, anchors = _build_fortress_layer(W, H, pad)
        ox = -pad - round(px * 1.0)
        s.blit(fort, (ox, 0))

        pulse = 0.5 + 0.5 * math.sin(self._elapsed * 3.1)
        frame_idx = int(self._elapsed * 9.0) % 4
        banner_idx = int(self._elapsed * 4.5) % 3

        # 1. 核心高炉穹顶口上的动态圣火柱（精准对准 core_keep 烟囱中心）
        flame_x, flame_y = anchors["flame_main"]
        fx, fy = flame_x + ox, flame_y
        core_halo = _quarter_glow(96, "#ff9d3b", int(54 + 20 * pulse))
        s.blit(core_halo, (fx - core_halo.get_width() // 2, fy - core_halo.get_height() // 2 - 10))
        flame_img = _scaled_forge_png(f"landmarks/core_flame_{frame_idx}.png", 1.55)
        if flame_img is not None:
            s.blit(flame_img, flame_img.get_rect(midbottom=(fx, fy + 6)).topleft)
        else:
            poly(s, _FORGE_GOLD, [(fx, fy - 24), (fx + 14, fy + 16), (fx - 14, fy + 16)])

        # 炉口热流带走小颗火星，轨迹随高度向右偏移。
        for i in range(21):
            u = (self._elapsed * (0.32 + i % 5 * 0.043) + i * 0.618) % 1
            x = fx + round(52 * u * u + (6 + 9 * u) * math.sin(i * 13 + u * 7))
            y = fy - 13 - round(108 * u)
            size = 3 if u < 0.44 else 2
            s.fill(("#ffed99", "#ffac4d", "#e36a3c", "#974b41")[int(u * 4)], (x, y, size, size))
        # 2. 右翼烽火塔顶动态信标微光（克制亮度以免抢夺红色退出按钮）
        bx, by = anchors["beacon_flame"][0] + ox, anchors["beacon_flame"][1]
        b_halo = _quarter_glow(58, "#ffb347", int(30 + 16 * (1.0 - pulse)))
        s.blit(b_halo, (bx - b_halo.get_width() // 2, by - b_halo.get_height() // 2))

        # 3. 城墙火盆（动态 4 帧）与柔和暖光池
        brazier_img = _scaled_forge_png(f"tiles/brazier_{frame_idx}.png", 1.25)
        for idx, bkey in enumerate(
            ("brazier_1", "brazier_2", "brazier_3", "brazier_4", "brazier_5")
        ):
            gx, gy = anchors[bkey][0] + ox, anchors[bkey][1]
            local_pulse = 0.5 + 0.5 * math.sin(self._elapsed * 4.2 + idx * 1.4)
            halo = _quarter_glow(44, "#ff9840", int(42 + 18 * local_pulse))
            s.blit(halo, (gx - halo.get_width() // 2, gy - halo.get_height() // 2 - 4))
            if brazier_img is not None:
                s.blit(brazier_img, brazier_img.get_rect(midbottom=(gx, gy + 14)).topleft)
            else:
                dot(s, _FORGE_GOLD, (gx, gy), 5)

        # 4. 迎风飘动城墙战旗
        banner_img = _scaled_forge_png(f"tiles/banner_{banner_idx}.png", 1.25)
        if banner_img is not None:
            for bkey in ("banner_1", "banner_2", "banner_3"):
                tx, ty = anchors[bkey][0] + ox, anchors[bkey][1]
                s.blit(banner_img, banner_img.get_rect(midbottom=(tx, ty + 18)).topleft)

        # 5. 城堡窗口与城垛间闪烁的微弱炉火星芒
        spark_pts = (
            (192, 472),
            (168, 514),
            (218, 520),
            (416, 492),
            (470, 488),
            (445, 536),
            (646, 540),
            (696, 540),
            (671, 566),
        )
        sx_scale = W / 1280.0
        sy_scale = H / 800.0
        for idx, (wx, wy) in enumerate(spark_pts):
            tw = 0.5 + 0.5 * math.sin(self._elapsed * 3.8 + idx * 2.1)
            if tw > 0.35:
                col = "#ffd479" if tw > 0.72 else "#e6903c"
                s.fill(col, (round(wx * sx_scale) + ox + pad, round(wy * sy_scale), 3, 3))

    def _draw_layer2_ember_snow(self, s: pg.Surface) -> None:
        """Layer 2：约 46 枚整数像素上升余烬与斜飘灰烬雪粒（极低开销 fill_rect）。"""
        t = self._elapsed
        for nx, ny, vx, vy, sw, sh, col in self._particles:
            px = round(((nx + vx * t) % 1.0) * W)
            py = round(((ny + vy * t) % 1.0) * H)
            s.fill(col, (px, py, sw, sh))

    def _draw_hero_typography(self, s: pg.Surface) -> None:
        """左上/中左主视觉焦点：锻金盾徽、巨型「余烬要塞」与黄铜饰线。"""
        sx = W / 1280.0
        sy = H / 800.0
        base_x = round(58 * sx)
        title_cy = round(142 * sy)

        # 微弱暖光托底主徽标
        emb_cx = base_x + round(56 * sx)
        emb_halo = _quarter_glow(96, "#ff9f3c", 48)
        s.blit(
            emb_halo, (emb_cx - emb_halo.get_width() // 2, title_cy - emb_halo.get_height() // 2)
        )
        emblem(s, emb_cx, title_cy, max(44, round(54 * min(sx, sy))))

        tx = emb_cx + round(78 * sx)
        title_size = max(48, min(68, round(64 * min(sx, sy))))

        # 多层深紫黑像素投影，确保与天空/远山对比锐利
        for dx, dy in ((4, 5), (2, 3)):
            txt(s, "余烬要塞", tx + dx, title_cy + dy, title_size, _OUTLINE, True, "left")
        txt(s, "余烬要塞", tx, title_cy, title_size, _BONE, True, "left")

        # 版本徽标（锻铁+黄铜细框）
        badge = pg.Rect(tx + 4, title_cy - title_size // 2 - 28, 62, 22)
        rect(s, _IRON_DEEP, badge, 6)
        rect(s, _BRASS, badge, 6, 1)
        txt(s, self.version, *badge.center, 12, _FORGE_GOLD, True, "center")

        # 装饰性黄铜分割线 + 英文副标（留足字形下沿呼吸空间）
        div_y = title_cy + title_size // 2 + 24
        div_w = min(400, round(380 * sx))
        self._draw_ornate_divider(s, tx, div_y, div_w, ornate=True)
        txt(s, "EMBERHOLD · 战术像素塔防", tx + 3, div_y + 22, 16, _BRASS, True, "left")

        # 底部左侧极简快捷键耳语（与悬崖底雾融合）
        hint = "F2 战报   ·   G 图鉴   ·   ↑↓ / Enter 导航"
        hint_y = H - 24
        txt(s, hint, base_x + 1, hint_y + 1, 13, _OUTLINE, False, "left")
        txt(s, hint, base_x, hint_y, 13, _SLATE_MUTED, False, "left")

    def _draw_menu(self) -> None:
        """右侧轻盈锻铁铭牌菜单（无厚重不透明登录大框，让城堡全景完整呼吸）。"""
        s = self.s
        self.buttons = []

        # 仅在右缘铺一层柔羽化暗纱，保证文字 WCAG AA 对比度而不遮蔽城堡
        scrim_w = min(560, max(440, round(W * 0.44)))
        s.blit(self._right_scrim(scrim_w, H), (W - scrim_w, 0))

        menu_w = min(404, max(368, round(W * 0.315)))
        menu_x = W - menu_w - max(36, round(W * 0.044))
        gap = 12
        col2_w = (menu_w - gap) // 2
        col2_r_w = menu_w - gap - col2_w
        col3_w = (menu_w - gap * 2) // 3
        col3_last_w = menu_w - gap * 2 - col3_w * 2

        # 轻盈垂直引导细线（左侧一点点黄铜钉饰，绝非闭塞圆角盒）
        rail_x = menu_x - 20
        rail_top = max(72, round(H * 0.105))
        rail_bot = min(H - 54, rail_top + 566)
        ln(s, _IRON_EDGE, (rail_x, rail_top), (rail_x, rail_bot), 1)
        poly(
            s,
            _BRASS,
            [
                (rail_x, rail_top - 4),
                (rail_x + 4, rail_top),
                (rail_x, rail_top + 4),
                (rail_x - 4, rail_top),
            ],
        )
        poly(
            s,
            _BRASS,
            [
                (rail_x, rail_bot - 4),
                (rail_x + 4, rail_bot),
                (rail_x, rail_bot + 4),
                (rail_x - 4, rail_bot),
            ],
        )

        # 计算各行纵坐标（严格落在 0..H 内，无存档与有存档均平衡舒展）
        layout: list[tuple[int, pg.Rect]] = []
        y0 = max(92, round(H * 0.145))
        if self.can_continue:
            cont_rect = pg.Rect(menu_x, y0, menu_w, 72)
            new_rect = pg.Rect(menu_x, cont_rect.bottom + 14, menu_w, 66)
            layout.append((0, cont_rect))
            layout.append((1, new_rect))
            div1_y = new_rect.bottom + 24
        else:
            cont_rect = pg.Rect(0, 0, 0, 0)
            new_rect = pg.Rect(menu_x, y0 + 18, menu_w, 82)
            layout.append((1, new_rect))
            div1_y = new_rect.bottom + 54

        row1_y = div1_y + 22
        row1_specs = (
            (2, pg.Rect(menu_x, row1_y, col2_w, 62)),
            (3, pg.Rect(menu_x + col2_w + gap, row1_y, col2_r_w, 62)),
        )
        row2_y = row1_y + 62 + 14
        row2_specs = (
            (4, pg.Rect(menu_x, row2_y, col3_w, 58)),
            (5, pg.Rect(menu_x + col3_w + gap, row2_y, col3_w, 58)),
            (6, pg.Rect(menu_x + (col3_w + gap) * 2, row2_y, col3_last_w, 58)),
        )
        div2_y = row2_y + 58 + 24
        bottom_y = div2_y + 22
        bottom_specs = (
            (7, pg.Rect(menu_x, bottom_y, col2_w, 56), "normal"),
            (8, pg.Rect(menu_x + col2_w + gap, bottom_y, col2_r_w, 56), "danger"),
        )
        layout.extend(row1_specs)
        layout.extend(row2_specs)
        layout.extend((idx, box) for idx, box, _ in bottom_specs)

        # 鼠标移动命中按钮时同步唯一聚焦索引，避免双高亮冲突
        if self.mouse != self._last_mouse:
            self._last_mouse = self.mouse
            for idx, box in layout:
                if box.collidepoint(self.mouse) and self._is_enabled(idx):
                    self.selected_index = idx
                    break

        # 顶区：轻量小眉标
        txt(s, "出 征 令", menu_x + 2, y0 - 20, 12, "#dfb471", True, "left")
        ln(s, _BRASS_DIM, (menu_x + 62, y0 - 20), (menu_x + menu_w, y0 - 20), 1)

        # Hero CTA 区
        if self.can_continue:
            cont_active = self.selected_index == 0
            self.buttons.append((cont_rect, "continue"))
            draw_button(
                s,
                cont_rect,
                "继续游戏",
                style="gold",
                hover=cont_active,
                selected=cont_active,
                icon="retry",
                icon_size=24,
                font_size=20,
                subtitle=_format_save_subtitle(self.continue_save),
            )
            new_active = self.selected_index == 1
            self.buttons.append((new_rect, "new_game"))
            draw_button(
                s,
                new_rect,
                "开始游戏",
                style="main",
                hover=new_active,
                selected=new_active,
                icon="play",
                icon_size=24,
                font_size=20,
            )
        else:
            new_active = self.selected_index == 1
            self.buttons.append((new_rect, "new_game"))
            draw_button(
                s,
                new_rect,
                "开始游戏",
                style="main",
                hover=new_active,
                selected=new_active,
                icon="play",
                icon_size=25,
                font_size=22,
            )
            draw_badge(
                s,
                menu_x + menu_w // 2,
                new_rect.bottom + 26,
                "暂无进度",
                color=MUTED,
                bg="#181c26",
                font_size=TYPO["caption"] - 1,
                height=24,
                align="center",
            )

        self._draw_ornate_divider(s, menu_x, div1_y, menu_w, ornate=True)

        # 第 1 排（2 列等宽）：教程 + 图鉴
        for idx, box in row1_specs:
            spec = _MENU_ORDER[idx]
            active = self.selected_index == idx
            self.buttons.append((box, spec.action))
            badge: str | None = None
            badge_col = GOLD
            if spec.action == "tutorial" and self.recommend_tutorial:
                badge = "推荐"
                badge_col = _FORGE_GOLD
            elif spec.action == "almanac":
                badge = "G"
                badge_col = _BRASS
            draw_button(
                s,
                box,
                spec.title,
                style="normal",
                hover=active,
                selected=active,
                icon=spec.icon,
                icon_size=20,
                font_size=TYPO["h2"],
                badge=badge,
                badge_color=badge_col,
                align="left" if badge else "center",
            )

        # 第 2 排（3 列均分）：沙盒 / 战报 / 生涯
        for idx, box in row2_specs:
            spec = _MENU_ORDER[idx]
            active = self.selected_index == idx
            self.buttons.append((box, spec.action))
            draw_button(
                s,
                box,
                spec.title,
                style="normal",
                hover=active,
                selected=active,
                icon=spec.icon,
                icon_size=19,
                font_size=TYPO["body"],
            )

        self._draw_ornate_divider(s, menu_x, div2_y, menu_w, ornate=False)

        # 底栏（与第 1 排两列严格等宽）：设置 / 退出游戏
        for idx, box, style in bottom_specs:
            spec = _MENU_ORDER[idx]
            active = self.selected_index == idx
            self.buttons.append((box, spec.action))
            draw_button(
                s,
                box,
                spec.title,
                style=style,
                hover=active,
                selected=active,
                icon=spec.icon,
                icon_size=19,
                font_size=TYPO["body"] + 1,
            )

        # 底部轻量状态条（与当前聚焦项严格同步）
        focused = _MENU_ORDER[self.selected_index]
        footer_bar = pg.Rect(menu_x, bottom_y + 72, menu_w, 38)
        rect(s, _IRON_DEEP, footer_bar, 6)
        rect(s, _IRON_EDGE, footer_bar, 6, 1)
        rect(s, _FORGE_GOLD, (footer_bar.x + 1, footer_bar.y + 8, 3, footer_bar.height - 16), 2)
        txt(
            s,
            focused.tooltip,
            footer_bar.x + 16,
            footer_bar.centery,
            TYPO["caption"],
            _BONE,
            False,
            "left",
            footer_bar.width - 28,
            ellipsis=True,
        )

    def draw(self) -> pg.Surface:
        """合成整张全屏视差活态余烬要塞主菜单并返回 Surface。"""
        px = self._parallax_x
        self._draw_layer0_sky_and_ridges(self.s, px)
        self._draw_layer1_citadel(self.s, px)
        from .city_life import draw_city

        draw_city(self.s, self._elapsed if not self.reduced else 0, px)
        from .skyline import draw_skyline

        draw_skyline(self.s, self._elapsed if not self.reduced else 0, px)
        if not self.reduced:
            self._draw_layer2_ember_snow(self.s)
        if self._idle < 36 or self._demo is None:
            self._draw_hero_typography(self.s)
        self._draw_menu()
        if self._idle >= 36 and self._demo is not None:
            demo = self._demo
            demo.deck.focus = True
            view = demo.draw()
            panel = pg.transform.smoothscale(view.subsurface((240, 0, 800, 800)), (620, 620))
            rect(self.s, "#111621", (80, 64, 644, 684), 5)
            rect(self.s, GOLD, (80, 64, 644, 684), 5, 1)
            txt(self.s, "余烬中庭   /   自动演示", 102, 85, 15, GOLD, True)
            txt(self.s, "移动鼠标返回", 704, 85, 14, MUTED, False, "right")
            self.s.blit(panel, (92, 108))
        return self.s
