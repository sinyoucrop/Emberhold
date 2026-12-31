"""战场环境动态层：在静态底图之上、棋盘网格之前补充动态细节。"""

import math
from functools import lru_cache

import pygame as pg

from .layout import MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN

__all__ = ["draw_patrol"]

_SLOT_W = MAP_SPAN
_SLOT_H = MAP_SPAN

# 通用水面色与辉光色。
_WATER_TINT = (16, 46, 76, 34)
_WAVE_DARK = (40, 88, 126, 120)
_WAVE_LIGHT = (96, 166, 208, 104)
_GLINT = (172, 226, 246, 158)
_REFLECT_FIRE = (255, 152, 68)
_REFLECT_GOLD = (255, 204, 120)
_REFLECT_BANNER = (204, 76, 58)

# 像素巡逻兵与建筑配色。
_SKIN = (230, 180, 142)
_HELM = (150, 170, 194)
_HELM_DARK = (66, 80, 102)
_ARMOR = (86, 104, 130)
_ARMOR_HI = (154, 174, 198)
_TABARD = (172, 50, 48)
_TABARD_HI = (220, 82, 64)
_GOLD = (255, 179, 71)
_GOLD_HI = (255, 224, 148)
_BOOT = (34, 40, 54)
_WOOD = (96, 68, 48)
_WOOD_DARK = (58, 42, 34)
_SPEAR = (180, 152, 112)
_STEEL = (222, 234, 246)
_FLAME_OUT = (226, 84, 38, 228)
_FLAME_MID = (255, 152, 54, 238)
_FLAME_CORE = (255, 228, 150, 248)

_STONE = (60, 70, 89)
_STONE_DARK = (37, 44, 59)
_STONE_LIGHT = (92, 109, 132)
_ROOF = (42, 49, 66)
_ROOF_LIGHT = (70, 80, 103)
_ROOF_TRIM = (139, 58, 46)
_WINDOW = (255, 210, 122)

# 余烬中庭岩石上的熔岩暗红与蒸汽冷灰。
_LAVA_GLOW = (72, 18, 20)
_LAVA_BODY = (150, 40, 32)
_LAVA_HOT = (224, 88, 50)
_STEAM = (190, 204, 218)
_RUNE = (255, 210, 132)

_RUNE_GLYPHS = (
    (
        "011110",
        "100001",
        "101101",
        "101101",
        "100001",
        "011110",
    ),
    (
        "001100",
        "011110",
        "110011",
        "110011",
        "011110",
        "001100",
    ),
    (
        "010010",
        "001100",
        "110011",
        "110011",
        "001100",
        "010010",
    ),
)


def _phase(game) -> float:
    """读取动画相位（秒）；缺失或非有限值时退回 0，不修改 game。"""
    try:
        value = float(getattr(game, "_anim_phase", 0.0))
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def _new_overlay() -> pg.Surface:
    return pg.Surface((_SLOT_W, _SLOT_H), pg.SRCALPHA)


@lru_cache(maxsize=256)
def _glow(radius: int, rgb: tuple[int, int, int], alpha: int) -> pg.Surface:
    """缓存低透明度径向柔光，避免每帧重复构造。"""
    radius = max(1, int(radius))
    alpha = max(0, min(255, int(alpha)))
    surf = pg.Surface((radius * 2, radius * 2), pg.SRCALPHA)
    for r in range(radius - 1, 0, -1):
        a = int(alpha * (1.0 - r / radius) ** 1.6)
        if a > 0:
            pg.draw.circle(surf, (*rgb, a), (radius, radius), r)
    return surf


def _blit_glow(ov: pg.Surface, x: int, y: int, radius: int, rgb, alpha: int) -> None:
    """在槽位覆盖层上叠加柔光；调用方保证坐标位于槽位内。"""
    a = max(0, min(255, int(alpha)))
    if a <= 0:
        return
    surf = _glow(radius, (int(rgb[0]), int(rgb[1]), int(rgb[2])), a)
    ov.blit(surf, (round(x) - radius, round(y) - radius))


def _water_band(
    ov: pg.Surface, rect: tuple[int, int, int, int], phase: float, vertical: bool, seed: int
) -> None:
    """绘制一段流动水面：低频底色、双层正弦波纹与沿流向滑动的碎光。"""
    x, y, w, h = (int(v) for v in rect)
    if w < 6 or h < 6:
        return
    pg.draw.rect(ov, _WATER_TINT, (x, y, w, h))
    if not vertical:
        for k in range(2):
            base = y + h * (0.34 + 0.34 * k)
            amp = 2.3 if k == 0 else 1.6
            wavelength = 36.0 + k * 12.0
            speed = 1.5 if k == 0 else -1.15
            color = _WAVE_DARK if k == 0 else _WAVE_LIGHT
            points = []
            for xx in range(x + 2, x + w - 1, 3):
                yy = (
                    base
                    + math.sin((xx - x) / wavelength * math.tau + phase * speed + k * 1.7 + seed)
                    * amp
                )
                points.append((xx, round(yy)))
            if len(points) > 1:
                pg.draw.lines(ov, color, False, points, 1)
        count = max(1, w // 68)
        span = max(1, w - 20)
        for i in range(count):
            sx = x + 2 + int((phase * (16 + seed * 2) + i * 67 + seed * 29) % span)
            sy = y + 5 + (i * 11 + seed * 7) % max(1, h - 11)
            pg.draw.line(ov, _GLINT, (sx, sy), (sx + 8, sy), 1)
            pg.draw.line(ov, _GLINT, (sx + 10, sy + 1), (sx + 13, sy + 1), 1)
    else:
        for k in range(2):
            base = x + w * (0.34 + 0.34 * k)
            amp = 2.0 if k == 0 else 1.5
            wavelength = 34.0 + k * 10.0
            speed = 1.25 if k == 0 else -1.05
            color = _WAVE_DARK if k == 0 else _WAVE_LIGHT
            points = []
            for yy in range(y + 2, y + h - 1, 3):
                xx = (
                    base
                    + math.sin((yy - y) / wavelength * math.tau + phase * speed + k * 1.9 + seed)
                    * amp
                )
                points.append((round(xx), yy))
            if len(points) > 1:
                pg.draw.lines(ov, color, False, points, 1)
        count = max(1, h // 68)
        span = max(1, h - 20)
        for i in range(count):
            sy = y + 2 + int((phase * (14 + seed * 2) + i * 61 + seed * 23) % span)
            sx = x + 6 + (i * 13 + seed * 5) % max(1, w - 15)
            pg.draw.line(ov, _GLINT, (sx, sy), (sx, sy + 7), 1)
            pg.draw.line(ov, _GLINT, (sx + 1, sy + 9), (sx + 1, sy + 12), 1)


def _reflection(
    ov: pg.Surface,
    cx: int,
    y0: int,
    y1: int,
    phase: float,
    seed: float,
    rgb: tuple[int, int, int],
    base_alpha: int = 168,
    width: float = 9.0,
) -> None:
    """在纵向水段绘制摇摆并渐隐的灯火/战旗倒影。"""
    if y1 <= y0:
        return
    total = float(y1 - y0)
    for yy in range(int(y0), int(y1), 3):
        prog = (yy - y0) / total
        wave = math.sin(yy * 0.8 + phase * 1.7 + seed * 2.3)
        if wave < -0.58:
            continue
        wob = math.sin(phase * 2.6 + yy * 0.24 + seed) * 2.8
        wav = width * (0.40 + 0.42 * math.sin(prog * math.pi))
        wav *= 0.62 + 0.38 * math.sin(phase * 3.1 + yy * 0.5 + seed * 1.7)
        alpha = int(base_alpha * (1.0 - prog * 0.5) * (0.78 + 0.22 * wave))
        if alpha <= 2:
            continue
        x1 = round(cx + wob - wav * 0.5)
        x2 = round(cx + wob + wav * 0.5)
        pg.draw.line(ov, (*rgb, max(0, min(255, alpha))), (x1, yy), (x2, yy), 1)
    # 两粒高光碎点，让倒影随波闪动。
    for i in range(2):
        t = (phase * 0.85 + seed * 0.3 + i * 0.47) % 1.0
        yy = round(y0 + t * (y1 - y0))
        xx = round(cx + math.sin(phase * 2.2 + yy * 0.4 + i * 1.7) * 2.5)
        pg.draw.line(ov, (*rgb, 210), (xx - 2, yy), (xx + 2, yy), 1)


def _draw_banner(
    ov: pg.Surface,
    pole_x: int,
    top_y: int,
    base_y: int,
    phase: float,
    seed: float,
    side: int = 1,
) -> None:
    """在城墙/护城河外沿绘制一杆迎风招展的余烬战旗。"""
    # 旗杆与铜质杆帽。
    pg.draw.line(ov, _WOOD_DARK, (pole_x, top_y), (pole_x, base_y), 3)
    pg.draw.line(ov, _WOOD, (pole_x - 1, top_y + 1), (pole_x - 1, base_y - 1), 1)
    pg.draw.rect(ov, _GOLD, (pole_x - 2, base_y - 3, 5, 3))
    pg.draw.circle(ov, _GOLD_HI, (pole_x, top_y - 1), 2)
    # 旗面按 3px 竖条分片，尾端摆幅更大。
    flag_top = top_y + 2
    slices = 6
    for i in range(slices):
        sway = math.sin(phase * 4.1 + seed + i * 0.72) * (0.4 + i * 0.52)
        off_y = round(sway)
        if side > 0:
            sx = pole_x + 2 + i * 3
        else:
            sx = pole_x - 3 - i * 3
        height = 11 if i < slices - 1 else 7
        hy = flag_top + off_y + (1 if i == slices - 1 else 0)
        color = _TABARD if i % 2 == 0 else _TABARD_HI
        pg.draw.rect(ov, color, (sx, hy, 3, height))
        pg.draw.rect(ov, _GOLD, (sx, hy, 3, 1))
        pg.draw.rect(ov, (122, 34, 38), (sx, hy + height - 1, 3, 1))
        if i == 2:
            pg.draw.rect(ov, _GOLD_HI, (sx + 1, hy + 4, 2, 2))
    # 旗面根部垂穗。
    pg.draw.rect(ov, _GOLD, (pole_x + (1 if side > 0 else -2), flag_top, 2, 12))


def _draw_watchtower(ov: pg.Surface, cx: int, base_y: int, phase: float, seed: float) -> None:
    """绘制护城河外角的像素瞭望塔：石砌塔身、垛口、尖顶、灯窗与小三角旗。"""
    # 水面阴影。
    pg.draw.ellipse(ov, (8, 13, 22, 120), (cx - 11, base_y - 2, 22, 6))
    # 塔身。
    pg.draw.rect(ov, _STONE_DARK, (cx - 7, base_y - 16, 14, 16))
    pg.draw.rect(ov, _STONE, (cx - 6, base_y - 16, 11, 16))
    pg.draw.rect(ov, _STONE_LIGHT, (cx - 6, base_y - 16, 2, 16))
    for row in range(3):
        yy = base_y - 13 + row * 5
        pg.draw.line(ov, _STONE_DARK, (cx - 5, yy), (cx + 4, yy), 1)
        brick_x = cx - 3 + (row % 2) * 4
        pg.draw.line(ov, _STONE_DARK, (brick_x, yy), (brick_x, yy + 2), 1)
    # 灯窗与柔光。
    flicker = 0.5 + 0.5 * math.sin(phase * 3.3 + seed * 2.1)
    win_y = base_y - 12
    _blit_glow(ov, cx, win_y + 1, 9, (255, 170, 82), int(46 + 22 * flicker))
    pg.draw.rect(ov, (92, 54, 38), (cx - 2, win_y - 1, 5, 7))
    pg.draw.rect(ov, _WINDOW, (cx - 1, win_y, 3, 5))
    pg.draw.rect(ov, (255, 240, 190), (cx, win_y + 1, 1, 2))
    # 挑檐与垛口。
    pg.draw.rect(ov, _STONE_DARK, (cx - 10, base_y - 20, 20, 4))
    pg.draw.rect(ov, _STONE_LIGHT, (cx - 9, base_y - 20, 18, 1))
    for mx in (-9, -3, 3, 9):
        pg.draw.rect(ov, _STONE, (cx + mx - 1, base_y - 24, 3, 4))
        pg.draw.rect(ov, _STONE_LIGHT, (cx + mx - 1, base_y - 24, 1, 1))
    # 尖顶与瓦脊。
    pg.draw.polygon(
        ov,
        _ROOF,
        ((cx - 10, base_y - 23), (cx, base_y - 33), (cx + 10, base_y - 23)),
    )
    pg.draw.polygon(
        ov,
        _ROOF_LIGHT,
        ((cx - 8, base_y - 24), (cx - 1, base_y - 32), (cx - 1, base_y - 29)),
    )
    pg.draw.line(ov, _ROOF_TRIM, (cx - 10, base_y - 23), (cx + 10, base_y - 23), 2)
    pg.draw.line(ov, _ROOF_TRIM, (cx, base_y - 33), (cx, base_y - 25), 1)
    # 塔顶小三角旗。
    pole_top = base_y - 39
    pg.draw.line(ov, _WOOD_DARK, (cx, base_y - 33), (cx, pole_top), 1)
    wave = round(math.sin(phase * 4.6 + seed) * 1.4)
    pg.draw.polygon(
        ov,
        _TABARD_HI,
        ((cx + 1, pole_top + 1), (cx + 8, pole_top + 2 + wave), (cx + 1, pole_top + 5)),
    )
    pg.draw.line(ov, _GOLD, (cx + 1, pole_top + 1), (cx + 7, pole_top + 2 + wave), 1)
    # 塔身铭牌微光，强化像素层次。
    pg.draw.rect(ov, _STONE_LIGHT, (cx - 5, base_y - 4, 9, 1))


def _draw_brazier(
    ov: pg.Surface, cx: int, cy: int, phase: float, seed: float, big: bool = True
) -> None:
    """在既有火盆位置叠加闪烁火焰、暖光与上升火星。"""
    radius = 24 if big else 20
    pulse = 0.5 + 0.5 * math.sin(phase * 5.4 + seed * 1.9)
    _blit_glow(ov, cx, cy - 4, radius, (255, 138, 58), int(40 + 20 * pulse))
    base_y = cy - 2
    h = 12.0 + 2.2 * math.sin(phase * 6.3 + seed) + 1.5 * math.sin(phase * 10.7 + seed * 2)
    sway = math.sin(phase * 5.2 + seed * 1.3) * 1.8
    outer = (
        (cx - 4, base_y),
        (cx - 3, base_y - 5),
        (cx - 2 + sway * 0.4, base_y - 9),
        (cx - 1 - sway, base_y - round(h)),
        (cx + 2, base_y - 8),
        (cx + 3, base_y - 4),
        (cx + 4, base_y),
    )
    pg.draw.polygon(ov, _FLAME_OUT, outer)
    mid = (
        (cx - 3, base_y),
        (cx - 2 + sway * 0.3, base_y - round(h * 0.55)),
        (cx + sway * 0.2, base_y - round(h * 0.78)),
        (cx + 2, base_y - round(h * 0.45)),
        (cx + 3, base_y),
    )
    pg.draw.polygon(ov, _FLAME_MID, mid)
    core = (
        (cx - 1, base_y),
        (cx + sway * 0.15, base_y - round(h * 0.42)),
        (cx + 1, base_y),
    )
    pg.draw.polygon(ov, _FLAME_CORE, core)
    pg.draw.ellipse(ov, (255, 120, 46, 235), (cx - 5, base_y - 2, 10, 4))
    # 火星：循环上升并在顶部淡出。
    for i in range(3 if big else 2):
        t = (phase * (0.55 + i * 0.11) + seed * 0.17 + i * 0.37) % 1.0
        sx = round(cx + math.sin(phase * 2.4 + i * 2.1 + seed) * (2.5 + t * 3.5))
        sy = round(base_y - 8 - t * 15)
        spark_a = int(220 * (1.0 - t))
        if spark_a > 12:
            pg.draw.circle(ov, (*_GOLD_HI, spark_a), (sx, sy), 1)


def _draw_guard(ov: pg.Surface, x: int, y: int, facing: str, phase: float, idx: int) -> None:
    """绘制在城墙外沿巡逻的像素卫兵（侧视持矛或正视）。"""
    step = math.sin(phase * 7.4 + idx * 1.9)
    bob = 1 if step > 0.45 else 0
    # 脚下阴影。
    pg.draw.ellipse(ov, (8, 12, 20, 118), (x - 6, y - 2, 12, 4))
    if facing == "down":
        # 正视：双腿交替抬起，盾牌与长矛分列两侧。
        lift_l = 1 if step > 0 else 0
        lift_r = 1 if step < 0 else 0
        pg.draw.rect(ov, _BOOT, (x - 3, y - 5 - lift_l, 2, 5))
        pg.draw.rect(ov, _BOOT, (x + 1, y - 5 - lift_r, 2, 5))
        pg.draw.rect(ov, _ARMOR, (x - 4, y - 13 - bob, 8, 8))
        pg.draw.rect(ov, _ARMOR_HI, (x - 4, y - 13 - bob, 2, 7))
        pg.draw.rect(ov, _TABARD, (x - 1, y - 12 - bob, 3, 7))
        pg.draw.rect(ov, _GOLD, (x - 1, y - 8 - bob, 3, 1))
        pg.draw.rect(ov, _SKIN, (x - 2, y - 17 - bob, 5, 4))
        pg.draw.rect(ov, _HELM_DARK, (x - 4, y - 19 - bob, 8, 3))
        pg.draw.rect(ov, _HELM, (x - 3, y - 20 - bob, 7, 3))
        pg.draw.rect(ov, _HELM_DARK, (x - 1, y - 17 - bob, 2, 2))
        pg.draw.rect(ov, _TABARD_HI, (x - 1, y - 22 - bob, 2, 3))
        # 鸢盾。
        pg.draw.ellipse(ov, _TABARD, (x - 10, y - 13 - bob, 6, 9))
        pg.draw.ellipse(ov, _GOLD, (x - 10, y - 13 - bob, 6, 9), 1)
        pg.draw.rect(ov, _GOLD_HI, (x - 8, y - 10 - bob, 2, 2))
        # 长矛。
        pg.draw.line(ov, _SPEAR, (x + 6, y - 1), (x + 6, y - 20), 1)
        pg.draw.polygon(ov, _STEEL, ((x + 6, y - 23), (x + 4, y - 19), (x + 8, y - 19)))
        pg.draw.rect(ov, _TABARD_HI, (x + 7, y - 19, 3, 2))
        return
    direction = 1 if facing == "right" else -1
    stride = round(step * 1.6)
    # 双腿与靴子。
    pg.draw.rect(ov, _HELM_DARK, (x - 3 + stride, y - 5, 2, 5))
    pg.draw.rect(ov, _HELM_DARK, (x + 1 - stride, y - 5, 2, 5))
    pg.draw.rect(ov, _BOOT, (x - 3 + stride, y - 2, 3, 2))
    pg.draw.rect(ov, _BOOT, (x + 1 - stride, y - 2, 3, 2))
    # 躯干与战袍。
    pg.draw.rect(ov, _ARMOR, (x - 4, y - 13 - bob, 8, 8))
    pg.draw.rect(ov, _ARMOR_HI, (x - 4, y - 13 - bob, 2, 7))
    pg.draw.rect(ov, _TABARD, (x - 1, y - 12 - bob, 3, 8))
    pg.draw.rect(ov, _GOLD, (x - 1, y - 8 - bob, 3, 1))
    # 头部、头盔与盔缨。
    pg.draw.rect(ov, _SKIN, (x - 2 + direction, y - 17 - bob, 5, 4))
    pg.draw.rect(ov, _HELM_DARK, (x - 4, y - 19 - bob, 8, 3))
    pg.draw.rect(ov, _HELM, (x - 3, y - 20 - bob, 6, 3))
    pg.draw.rect(ov, _HELM_DARK, (x + direction * 2, y - 17 - bob, 2, 3))
    pg.draw.rect(ov, _TABARD_HI, (x - 3 - direction, y - 22 - bob, 2, 3))
    pg.draw.rect(ov, _GOLD, (x - 2 - direction, y - 21 - bob, 1, 2))
    # 圆盾。
    shield_x = x - direction * 4
    pg.draw.circle(ov, _TABARD, (shield_x, y - 9 - bob), 4)
    pg.draw.circle(ov, _GOLD, (shield_x, y - 9 - bob), 4, 1)
    pg.draw.circle(ov, _GOLD_HI, (shield_x + direction, y - 9 - bob), 1)
    # 长矛与矛尖小旗。
    spear_x = x + direction * 5
    pg.draw.line(ov, _SPEAR, (spear_x, y - 1 - bob), (spear_x, y - 20 - bob), 1)
    pg.draw.polygon(
        ov,
        _STEEL,
        (
            (spear_x, y - 23 - bob),
            (spear_x - 2, y - 19 - bob),
            (spear_x + 2, y - 19 - bob),
        ),
    )
    wave = round(math.sin(phase * 5.8 + idx) * 1.2)
    pg.draw.polygon(
        ov,
        _TABARD_HI,
        (
            (spear_x - direction * 1, y - 19 - bob),
            (spear_x - direction * 6, y - 18 - bob + wave),
            (spear_x - direction * 1, y - 16 - bob),
        ),
    )


def _pass_guard_positions(phase: float, count: int = 5) -> list[tuple[int, int, str]]:
    """沿 U 形外沿巡逻道计算卫兵位置与朝向（两段横向 + 右段纵向）。"""
    top_y, bottom_y = 22, 662
    left_x, right_x = 48, 632
    run_top = right_x - left_x
    run_right = bottom_y - top_y
    run_bottom = right_x - left_x
    total = run_top + run_right + run_bottom
    out: list[tuple[int, int, str]] = []
    for i in range(count):
        dist = (phase * 24.0 + i * (total / count)) % total
        if dist < run_top:
            out.append((round(left_x + dist), top_y, "right"))
        elif dist < run_top + run_right:
            out.append((right_x, round(top_y + (dist - run_top)), "down"))
        else:
            out.append((round(right_x - (dist - run_top - run_right)), bottom_y, "left"))
    return out


@lru_cache(1)
def _walkway():
    layer = _new_overlay()
    for y in (22, 662):
        layer.fill("#10131f", (21, y - 3, 632, 10))
        for x in range(22, 652, 8):
            layer.fill(("#5c504d", "#534949", "#68554a")[(x // 8) % 3], (x, y - 3, 7, 6))
            layer.fill("#96765c", (x, y - 3, 7, 1))
            layer.fill("#322938", (x, y + 3, 7, 2))
        for x in range(30, 652, 40):
            layer.fill("#252230", (x, y - 5, 5, 12))
            layer.fill("#a07e54", (x, y - 5, 5, 2))
    layer.fill("#121623", (626, 24, 12, 635))
    for y in range(24, 657, 8):
        layer.fill("#554a47", (627, y, 9, 7))
        layer.fill("#887056", (627, y, 1, 7))
    for x in (150, 500):
        layer.fill("#39313a", (x - 5, 23, 11, 24))
        for y in range(23, 46, 4):
            layer.fill("#766254", (x - 4, y, 9, 3))
    layer.fill("#453a39", (636, 295, 24, 8))
    for x in range(636, 660, 4):
        layer.fill("#8b735f", (x, 295, 3, 4))
    return layer


def _draw_pass(ov: pg.Surface, game) -> None:
    """灰壁关隘动态层：水面、倒影、战旗、瞭望塔、火盆灯火与巡逻兵，全部避开棋盘与坐标轴。"""
    m = game.metrics
    spec = game.spec
    phase = _phase(game)
    bx = int(m.x - MAP_SLOT_X)
    by = int(m.y - MAP_SLOT_Y)
    cell = int(m.cell)
    size = int(getattr(m, "size", spec.size))
    span = cell * size
    wall_left = bx - cell
    wall_right = bx + span + cell
    wall_top = by - cell
    wall_bottom = by + span + cell
    outer = 4
    bottom_end = _SLOT_H - outer
    # 1. 流动水面：上/右/下与左段护城河（门楼引桥与火盆所在区段留空）。
    top_rect = (outer, outer, _SLOT_W - outer * 2, wall_top - outer * 2)
    _water_band(ov, top_rect, phase, False, 1)
    left_x = outer
    left_w = max(8, wall_left - outer * 2)
    left_cuts: list[tuple[int, int]] = []
    for gx, gy in getattr(spec, "gates", ()):
        if gx == 0 and 0 < gy < size - 1:
            cy = by + cell * gy + cell // 2
            left_cuts.append((cy - 2 * cell + 6, cy + 2 * cell - 10))
    seg_start = wall_top - outer
    for cut_start, cut_end in sorted(left_cuts):
        if cut_start > seg_start:
            _water_band(
                ov,
                (left_x, seg_start, left_w, cut_start - seg_start),
                phase,
                True,
                3 + seg_start // 90,
            )
        seg_start = max(seg_start, cut_end)
    if seg_start < bottom_end:
        _water_band(
            ov,
            (left_x, seg_start, left_w, bottom_end - seg_start),
            phase,
            True,
            7,
        )
    right_x = wall_right + outer
    right_w = max(8, _SLOT_W - outer - right_x)
    _water_band(
        ov, (right_x, wall_top - outer, right_w, bottom_end - (wall_top - outer)), phase, True, 2
    )
    # 底部中央水面（避开南向崖壁裙边 16px）。
    bottom_y = min(bottom_end - 8, wall_bottom + cell // 2)
    bottom_x = left_x + left_w
    bottom_w = max(8, right_x - bottom_x)
    _water_band(ov, (bottom_x, bottom_y, bottom_w, bottom_end - bottom_y), phase, False, 4)

    # 2. 火光与战旗在水面的倒影。
    corners = (
        (wall_left + cell // 2, wall_top + cell // 2 - 4),
        (wall_right - cell // 2, wall_top + cell // 2 - 4),
        (wall_left + cell // 2, wall_bottom - cell // 2 - 4),
        (wall_right - cell // 2, wall_bottom - cell // 2 - 4),
    )
    for ci, (fx, _fy) in enumerate(corners):
        if ci < 2:
            _reflection(ov, fx, outer + 4, wall_top - outer - 2, phase, ci * 1.7, _REFLECT_FIRE)
            _reflection(
                ov,
                fx + 3,
                outer + 10,
                wall_top - outer - 5,
                phase,
                ci * 2.3 + 1,
                _REFLECT_GOLD,
                130,
                6,
            )
        else:
            top = max(wall_bottom + cell // 2, bottom_y) + 2
            _reflection(ov, fx, top, bottom_end - 3, phase, ci * 1.3, _REFLECT_FIRE, 160, 10)
            _reflection(
                ov, fx - 3, top + 4, bottom_end - 5, phase, ci * 1.9 + 1, _REFLECT_GOLD, 125, 6
            )
    banner_specs = (
        (150, 10, 43, 1, 0.3, "top"),
        (500, 10, 43, 1, 1.4, "top"),
        (654, 258, 300, -1, 2.2, "right"),
        (150, 641, 667, 1, 0.9, "bottom"),
        (500, 641, 667, 1, 1.9, "bottom"),
    )
    for pole_x, top_y, base_y, side, seed, where in banner_specs:
        if where == "top":
            _reflection(
                ov, pole_x + 11, top_y + 16, base_y - 2, phase, seed, _REFLECT_BANNER, 145, 8
            )
            _reflection(
                ov, pole_x + 10, top_y + 22, base_y - 5, phase, seed + 1.3, _REFLECT_GOLD, 110, 5
            )
        elif where == "right":
            _reflection(
                ov, pole_x - 11, top_y + 16, base_y - 3, phase, seed, _REFLECT_BANNER, 140, 8
            )
            _reflection(
                ov, pole_x - 10, top_y + 22, base_y - 6, phase, seed + 1.1, _REFLECT_GOLD, 105, 5
            )
        else:
            _reflection(
                ov, pole_x + 11, top_y + 14, base_y - 2, phase, seed, _REFLECT_BANNER, 140, 8
            )
            _reflection(
                ov, pole_x + 10, top_y + 18, base_y - 4, phase, seed + 1.2, _REFLECT_GOLD, 102, 5
            )

    # 以木栈道接通角楼与巡逻线，旗杆落点各有基座。
    ov.blit(_walkway(), (0, 0))
    # 3. 战旗与四角瞭望塔。
    for pole_x, top_y, base_y, side, seed, _where in banner_specs:
        _draw_banner(ov, pole_x, top_y, base_y, phase, seed, side)
    tower_positions = (
        (22, 42, 0.2),
        (_SLOT_W - 22, 42, 1.1),
        (22, _SLOT_H - 6, 2.0),
        (_SLOT_W - 22, _SLOT_H - 6, 2.9),
    )
    for tx, base_y, seed in tower_positions:
        _draw_watchtower(ov, tx, base_y, phase, seed)

    # 4. 既有火盆的动画火焰、暖光与火星（四角 + 左门两侧）。
    fire_points: list[tuple[int, int, float, bool]] = []
    for ci, (fx, fy) in enumerate(corners):
        fire_points.append((fx, fy, ci * 0.83, True))
    for gx, gy in getattr(spec, "gates", ()):
        if gx == 0 and 0 < gy < size - 1:
            cy = by + cell * gy + cell // 2
            fx = bx - 2 * cell + cell // 2
            for oi, off_y in enumerate((-cell, cell)):
                fy = cy + off_y - 4
                fire_points.append((fx, fy, gy * 0.71 + oi * 1.37, False))
    for fx, fy, seed, big in fire_points:
        _draw_brazier(ov, fx, fy, phase, seed, big)

    # 5. 外沿像素巡逻兵。
    for gi, (gx, gy, facing) in enumerate(_pass_guard_positions(phase)):
        _draw_guard(ov, gx, gy, facing, phase, gi)

    # 6. 保护棋盘与坐标轴标签：挖空覆盖层对应区域，确保底图与坐标零改动。
    pg.draw.rect(ov, (0, 0, 0, 0), (bx, by, span, span))
    half = cell // 2
    for idx in range(size):
        col_cx = bx + half + cell * idx
        ov.fill((0, 0, 0, 0), (col_cx - 12, by - 23, 24, 21))
        row_cy = by + half + cell * idx
        ov.fill((0, 0, 0, 0), (bx - 34, row_cy - 11, 34, 22))


def _collect_rocks(game, size: int) -> list[tuple[int, int]]:
    """读取当前地形的已有岩石格；缺失时回退到地图规格的固定岩石。"""
    terrain = getattr(game, "terrain", None)
    rocks = getattr(terrain, "rocks", None) if terrain is not None else None
    if rocks is None:
        rocks = getattr(getattr(game, "spec", None), "classic_rocks", ())
    out: list[tuple[int, int]] = []
    for entry in rocks or ():
        if isinstance(entry, (tuple, list)) and len(entry) == 2:
            try:
                gx, gy = int(entry[0]), int(entry[1])
            except (TypeError, ValueError):
                continue
            if 0 <= gx < size and 0 <= gy < size:
                out.append((gx, gy))
    return sorted(set(out))


def _draw_steam(ov: pg.Surface, x0: int, y0: int, cell: int, phase: float, idx: int) -> None:
    """在单块岩石顶面绘制两缕缓缓上升的淡灰蒸汽（严格裁剪在岩格内）。"""
    inset_x = max(2, cell // 8)
    inset_y = max(2, cell // 10)
    clip = pg.Rect(x0 + inset_x, y0 + inset_y, cell - inset_x * 2, cell - inset_y * 3)
    old = ov.get_clip()
    ov.set_clip(clip)
    try:
        for wisp in range(2):
            prog = (phase * 0.24 + idx * 0.173 + wisp * 0.43) % 1.0
            for tail in range(3):
                p = prog - tail * 0.16
                if p <= 0.0 or p >= 1.0:
                    continue
                fade = math.sin(p * math.pi)
                alpha = int(156 * fade)
                if alpha <= 5:
                    continue
                wx = (
                    x0
                    + cell * (0.30 + wisp * 0.25)
                    + math.sin(phase * 1.4 + p * 3.0 + wisp * 2.1 + idx * 0.7) * 2.2
                    + p * 2.0
                )
                wy = y0 + cell - inset_y * 2 - p * (cell * 0.48)
                r = 2 if tail == 0 else 1
                pg.draw.circle(ov, (215, 226, 238, alpha), (round(wx), round(wy)), r)
                pg.draw.circle(
                    ov,
                    (244, 249, 253, max(0, alpha - 20)),
                    (round(wx) - 1, round(wy) - 1),
                    max(1, r - 1),
                )
    finally:
        ov.set_clip(old)


def _draw_lava(ov: pg.Surface, x0: int, y0: int, cell: int, phase: float, idx: int) -> None:
    """在单块岩石顶面绘制暗红熔岩裂纹与脉动热点（严格裁剪在岩格内）。"""
    inset = max(3, cell // 8)
    clip = pg.Rect(x0 + inset, y0 + inset, cell - inset * 2, cell - inset - max(3, cell // 6))
    old = ov.get_clip()
    ov.set_clip(clip)
    try:
        cx = x0 + cell // 2
        cy = y0 + round(cell * 0.36)
        points = (
            (cx - cell // 5, cy + 3),
            (cx - cell // 14, cy - 2),
            (cx + cell // 16, cy + 1),
            (cx + cell // 4, cy - 3),
        )
        pulse = math.sin(phase * 2.1 + idx * 1.7)
        glow_a = int(126 + 34 * pulse)
        hot_a = int(160 + 62 * math.sin(phase * 2.7 + idx * 0.9 + 0.6))
        pg.draw.lines(ov, (*_LAVA_GLOW, 190), False, points, max(3, cell // 8))
        pg.draw.lines(ov, (*_LAVA_BODY, glow_a), False, points, max(2, cell // 14))
        pg.draw.line(ov, (*_LAVA_HOT, hot_a), points[0], points[1], 1)
        pg.draw.line(ov, (*_LAVA_HOT, max(0, hot_a - 35)), points[2], points[3], 1)
        # 两粒明灭熔珠。
        bx = round(cx + math.sin(phase * 1.6 + idx) * 2)
        by = round(cy + math.cos(phase * 1.9 + idx * 0.5) * 2)
        if clip.collidepoint(bx, by):
            pg.draw.circle(ov, (*_LAVA_HOT, max(40, hot_a)), (bx, by), 1)
    finally:
        ov.set_clip(old)


def _draw_gate_rune(ov: pg.Surface, rx: int, ry: int, glyph, phase: float, seed: float) -> None:
    """在入口外沿绘制一枚 6×6 像素的脉动微符文，裁剪框与符文等大。"""
    clip = pg.Rect(rx, ry, 6, 6)
    old = ov.get_clip()
    ov.set_clip(clip)
    try:
        alpha = int(178 + 54 * math.sin(phase * 2.3 + seed))
        alpha = max(118, min(238, alpha))
        for yy, row in enumerate(glyph):
            for xx, ch in enumerate(row):
                if ch != "1":
                    continue
                bright = (xx + yy) % 3 == 0
                pg.draw.rect(
                    ov,
                    (*_RUNE, alpha if not bright else min(255, alpha + 32)),
                    (rx + xx, ry + yy, 1, 1),
                )
    finally:
        ov.set_clip(old)


def _draw_citadel(ov: pg.Surface, game) -> None:
    """余烬中庭动态层：只在既有岩石格加少量蒸汽/暗红熔岩，四入口外沿加微小符文。"""
    m = game.metrics
    spec = game.spec
    phase = _phase(game)
    bx = int(m.x - MAP_SLOT_X)
    by = int(m.y - MAP_SLOT_Y)
    cell = int(m.cell)
    size = int(getattr(m, "size", spec.size))
    rocks = _collect_rocks(game, size)
    for idx, (gx, gy) in enumerate(rocks):
        x0 = bx + gx * cell
        y0 = by + gy * cell
        if idx % 8 == 2:
            _draw_steam(ov, x0, y0, cell, phase, idx)
        if idx % 3 == 1:
            _draw_lava(ov, x0, y0, cell, phase, idx)
    # 四入口微小符文：靠近入口外沿、左右各一枚，严格限制在 6×6 小框内。
    for gi, gate in enumerate(getattr(spec, "gates", ()) or ()):
        if not (isinstance(gate, (tuple, list)) and len(gate) == 2):
            continue
        gx, gy = int(gate[0]), int(gate[1])
        if not (0 <= gx < size and 0 <= gy < size):
            continue
        x0 = bx + gx * cell
        y0 = by + gy * cell
        if gy == 0:
            anchors = ((x0 + 3, y0 + 13), (x0 + cell - 9, y0 + 13))
        elif gy == size - 1:
            anchors = ((x0 + 3, y0 + cell - 19), (x0 + cell - 9, y0 + cell - 19))
        elif gx == 0:
            anchors = ((x0 + 13, y0 + 3), (x0 + 13, y0 + cell - 9))
        elif gx == size - 1:
            anchors = ((x0 + cell - 19, y0 + 3), (x0 + cell - 19, y0 + cell - 9))
        else:
            continue
        for ri, (rx, ry) in enumerate(anchors):
            glyph = _RUNE_GLYPHS[(gi + ri) % len(_RUNE_GLYPHS)]
            _draw_gate_rune(ov, rx, ry, glyph, phase, gi * 1.7 + ri * 2.3)


def draw_patrol(game) -> None:
    """在底图之后、game.grid() 之前绘制战场环境动态（仅 MAP_SLOT 槽位内）。

    pass：在棋盘外 80px 城墙/护城河绘制流动水面、倒影、灯火、火盆、战旗、
    瞭望塔细节与像素巡逻兵，并挖空棋盘与坐标标签区域。
    citadel：仅在既有岩石格上叠加少量蒸汽与暗红熔岩，并在四入口外沿绘制微小符文。
    """
    spec = getattr(game, "spec", None)
    key = getattr(spec, "key", None)
    if key not in ("pass", "citadel"):
        return
    surface = getattr(game, "s", None)
    metrics = getattr(game, "metrics", None)
    if surface is None or metrics is None:
        return
    overlay = _new_overlay()
    if key == "citadel":
        _draw_citadel(overlay, game)
    else:
        _draw_pass(overlay, game)
    surface.blit(overlay, (MAP_SLOT_X, MAP_SLOT_Y))
