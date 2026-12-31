"""兵装机械细节：在现有战斗特效之上补充无状态的炮塔/命中微动画。

调用方在 ``game.animate()`` 绘制敌军之前调用 :func:`draw_ordnance`。
所有细节只读取当前拍 ``frame.shots``（每座炮塔只取首个目标）与 ``frame.before``，
相位完全由 ``game.frame`` 的小数部分决定；不维护跨帧状态，不修改任何游戏数据，
也不绘制第二条炮塔到目标的弹道。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import pygame as pg

from . import art

_TAU = math.tau

# 与既有熔金/冷蓝配色协调的局部色板。
_OUTLINE = (31, 24, 30)
_BRASS = (222, 170, 72)
_BRASS_SHADOW = (124, 82, 38)
_BRASS_LIGHT = (255, 231, 162)
_STEEL = (214, 228, 240)
_CYAN = (110, 218, 255)
_CYAN_LIGHT = (220, 248, 255)
_GOLD = (255, 191, 92)
_GOLD_LIGHT = (255, 244, 196)
_AMBER = (255, 137, 84)
_CRIMSON = (226, 83, 96)
_VIOLET = (180, 153, 255)
_VIOLET_DARK = (92, 68, 146)
_VIOLET_LIGHT = (236, 228, 255)
_ROCK_DARK = (88, 77, 76)
_ROCK = (137, 120, 108)
_ROCK_LIGHT = (190, 166, 142)
_DUST_DARK = (107, 91, 84)
_DUST = (157, 136, 117)

# 粒子规模上限：每座炮塔的细节有硬上限，全帧还有统一预算。
MAX_TOWERS_PER_FRAME = 32
MAX_DETAIL_PARTICLES = 96
CASINGS_PER_MG = 4
SPARKS_PER_RICOCHET = 4
CHIPS_PER_MORTAR = 7
DUST_PER_MORTAR = 2
MOTES_PER_SHADOW = 6


@dataclass(frozen=True, slots=True)
class _TargetedShot:
    """从一拍真实 shots 中筛出的单塔首目标射击。"""

    tower_cell: tuple[int, int]
    tower_kind: int
    target_uid: int
    target_kind: int
    target_cell: tuple[int, int]


class _ParticleBudget:
    """全帧共享的粒子额度，耗尽后只停画粒子类细节。"""

    __slots__ = ("remaining",)

    def __init__(self, limit: int = MAX_DETAIL_PARTICLES) -> None:
        self.remaining = max(0, int(limit))

    def take(self) -> bool:
        if self.remaining <= 0:
            return False
        self.remaining -= 1
        return True


def _seed(*parts: int) -> int:
    """稳定的 32 位混合；不使用进程随机的 hash()，保证回放可复现。"""

    value = 0x85EBCA6B
    for part in parts:
        value ^= (int(part) + 0x9E3779B9 + ((value << 6) & 0xFFFFFFFF) + (value >> 2)) & 0xFFFFFFFF
        value = (value * 0x27D4EB2D + 0x165667B1) & 0xFFFFFFFF
    return value


def _rand(seed: int, salt: int) -> float:
    """由 seed 与编号得到 [0, 1) 的确定性随机数，不消耗全局随机状态。"""

    value = (seed ^ ((int(salt) * 0x9E3779B1 + 0x7F4A7C15) & 0xFFFFFFFF)) & 0xFFFFFFFF
    value ^= value >> 16
    value = (value * 0x7FEB352D) & 0xFFFFFFFF
    value ^= value >> 15
    value = (value * 0x846CA68B) & 0xFFFFFFFF
    value ^= value >> 16
    return (value & 0xFFFFFF) / float(0x1000000)


def _shot_seed(shot: _TargetedShot) -> int:
    return _seed(
        shot.tower_cell[0] * 73,
        shot.tower_cell[1] * 131,
        shot.target_uid * 17,
        shot.target_kind * 29,
        shot.tower_kind * 7,
    )


def _unit_vector(x0: float, y0: float, x1: float, y1: float) -> tuple[float, float]:
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    if length <= 1e-6:
        return 1.0, 0.0
    return dx / length, dy / length


def _normalize(dx: float, dy: float) -> tuple[float, float]:
    length = math.hypot(dx, dy)
    if length <= 1e-6:
        return 0.0, -1.0
    return dx / length, dy / length


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _ease_out(value: float) -> float:
    inv = 1.0 - _clamp01(value)
    return 1.0 - inv * inv


def _draw_arc(
    surface: pg.Surface, color: Any, rect: pg.Rect, center_angle: float, span: float, width: int
) -> None:
    """绘制可能跨越 2π 的圆弧，避免 pygame 对角区间处理的差异。"""

    start = (center_angle - span * 0.5) % _TAU
    end = start + span
    draw_width = max(1, int(width))
    if end <= _TAU:
        pg.draw.arc(surface, color, rect, start, end, draw_width)
        return
    pg.draw.arc(surface, color, rect, start, _TAU, draw_width)
    pg.draw.arc(surface, color, rect, 0.0, end - _TAU, draw_width)


def _select_shots(frame: Any, board: Any) -> list[_TargetedShot]:
    """仅保留真实 shots：每座炮塔首条记录，且目标须在本拍 before 中。"""

    target_info: dict[int, tuple[int, tuple[int, int]]] = {}
    before = getattr(frame, "before", ()) or ()
    for entry in before:
        if len(entry) < 3:
            continue
        uid, kind, cell = entry[0], entry[1], entry[2]
        if not isinstance(cell, (tuple, list)) or len(cell) < 2:
            continue
        if uid not in target_info:
            target_info[uid] = (int(kind), (int(cell[0]), int(cell[1])))

    selected: list[_TargetedShot] = []
    seen_towers: set[tuple[int, int]] = set()
    shots = getattr(frame, "shots", ()) or ()
    for entry in shots:
        if len(entry) < 2:
            continue
        pos, uid = entry[0], entry[1]
        if not isinstance(pos, (tuple, list)) or len(pos) < 2:
            continue
        tower_cell = (int(pos[0]), int(pos[1]))
        if tower_cell in seen_towers:
            continue
        # 同一炮塔的溅射记录紧随主目标之后，必须在筛选目标前整座跳过。
        seen_towers.add(tower_cell)
        if len(selected) >= MAX_TOWERS_PER_FRAME:
            break
        tower_kind = board.get(tower_cell)
        if tower_kind not in (0, 1, 2):
            continue
        info = target_info.get(uid)
        if info is None:
            continue
        target_kind, target_cell = info
        selected.append(
            _TargetedShot(tower_cell, int(tower_kind), int(uid), target_kind, target_cell)
        )
    return selected


def _draw_mg_casings(
    surface: pg.Surface,
    tower_xy: tuple[int, int],
    target_xy: tuple[int, int],
    phase: float,
    scale: float,
    seed: int,
    budget: _ParticleBudget,
) -> None:
    """机枪：从机匣抛壳口向斜上方甩出短弧黄铜弹壳，不画弹道。"""

    ox, oy = tower_xy
    tx, ty = target_xy
    ux, uy = _unit_vector(ox, oy, tx, ty)
    side = 1.0 if seed & 1 else -1.0
    # 抛壳口位于炮塔侧后缘，避开炮口轴线，避免被误读为第二条弹道。
    eject_x = ox + ux * 4.0 * scale - uy * side * 8.0 * scale
    eject_y = oy + uy * 4.0 * scale + ux * side * 8.0 * scale - 2.5 * scale
    delays = (0.0, 0.12, 0.24, 0.36)
    lifespan = 0.58
    for index in range(CASINGS_PER_MG):
        local = (phase - delays[index]) / lifespan
        if local < 0.0 or local >= 1.0:
            continue
        if not budget.take():
            break
        r1 = _rand(seed, index * 11 + 1)
        r2 = _rand(seed, index * 11 + 2)
        r3 = _rand(seed, index * 11 + 3)
        r4 = _rand(seed, index * 11 + 4)
        travel = local * (0.72 + 0.12 * r4)
        lateral_speed = (23.0 + 15.0 * r1) * scale
        vx = -uy * side * lateral_speed + ux * (5.0 - 17.0 * r2) * scale
        vy = ux * side * lateral_speed - (20.0 + 12.0 * r2) * scale
        x = eject_x + vx * travel
        y = eject_y + vy * travel + 0.5 * (84.0 * scale) * travel * travel
        # 弹壳只在机匣附近翻滚跌落，位移有硬上限。
        x = max(eject_x - 42.0 * scale, min(eject_x + 42.0 * scale, x))
        y = max(eject_y - 28.0 * scale, min(eject_y + 24.0 * scale, y))
        half = max(1.8, (2.5 + 0.7 * r3) * scale)
        width = max(2, round((2.2 + 0.6 * r4) * scale))
        spin = 1.0 if index % 2 == 0 else -1.0
        angle = r3 * _TAU + local * (7.0 + 5.0 * r1) * spin
        ca, sa = math.cos(angle), math.sin(angle)
        p0 = (round(x - ca * half), round(y - sa * half))
        p1 = (round(x + ca * half), round(y + sa * half))
        pg.draw.line(surface, _OUTLINE, p0, p1, width + 2)
        pg.draw.line(surface, _BRASS, p0, p1, width)
        # 底火端略暗，壳身偏移一条高光，形成黄铜圆柱的机械质感。
        mid = (round(x - ca * half * 0.10), round(y - sa * half * 0.10))
        pg.draw.line(surface, _BRASS_SHADOW, p0, mid, max(1, width - 1))
        nx, ny = -sa * max(0.6, 0.55 * scale), ca * max(0.6, 0.55 * scale)
        h0 = (
            round(x - ca * half * 0.72 - nx),
            round(y - sa * half * 0.72 - ny),
        )
        h1 = (
            round(x + ca * half * 0.52 - nx),
            round(y + sa * half * 0.52 - ny),
        )
        pg.draw.line(surface, _BRASS_LIGHT, h0, h1, 1)
        if local < 0.68:
            pg.draw.circle(surface, _BRASS_LIGHT, p0, max(1, round(0.9 * scale)))


def _reticle_radius(phase: float, scale: float) -> float:
    """狙击准星外环半径：随帧内相位单调由大收缩到小。"""

    eased = _ease_out(phase)
    return (25.0 - 12.0 * eased) * scale


def _draw_sniper_reticle(
    surface: pg.Surface,
    target_xy: tuple[int, int],
    phase: float,
    scale: float,
    heavy_target: bool,
) -> None:
    """狙击：命中目标处的断环准星由大收紧变小，重甲目标转为熔金锁定色。"""

    cx, cy = target_xy
    radius = max(2.0 * scale, _reticle_radius(phase, scale))
    color = _GOLD if heavy_target else _CYAN
    light = _GOLD_LIGHT if heavy_target else _CYAN_LIGHT
    size = max(4, round(radius * 2.0))
    rect = pg.Rect(round(cx - radius), round(cy - radius), size, size)
    outer_w = max(2, round(2.0 * scale))
    dark_w = outer_w + 2
    quarter = math.pi * 0.5
    span = quarter - 0.78
    for index in range(4):
        center_angle = index * quarter + quarter * 0.5
        _draw_arc(surface, _OUTLINE, rect, center_angle, span, dark_w)
    for index in range(4):
        center_angle = index * quarter + quarter * 0.5
        _draw_arc(surface, color, rect, center_angle, span, outer_w)

    tick_inner = max(1.5 * scale, radius - 4.2 * scale)
    tick_outer = radius + 4.5 * scale
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        p0 = (round(cx + dx * tick_inner), round(cy + dy * tick_inner))
        p1 = (round(cx + dx * tick_outer), round(cy + dy * tick_outer))
        pg.draw.line(surface, _OUTLINE, p0, p1, max(2, round(3.2 * scale)))
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        p0 = (round(cx + dx * tick_inner), round(cy + dy * tick_inner))
        p1 = (round(cx + dx * tick_outer), round(cy + dy * tick_outer))
        pg.draw.line(surface, light, p0, p1, max(1, round(1.4 * scale)))

    diag = radius * 0.70710678
    dot_r = max(1, round(1.5 * scale))
    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        px, py = round(cx + sx * diag), round(cy + sy * diag)
        pg.draw.circle(surface, _OUTLINE, (px, py), dot_r + 1)
        pg.draw.circle(surface, color, (px, py), dot_r)

    arm = max(2.0, 3.0 * scale)
    pg.draw.line(
        surface, _OUTLINE, (round(cx - arm), cy), (round(cx + arm), cy), max(2, round(2.4 * scale))
    )
    pg.draw.line(
        surface, _OUTLINE, (cx, round(cy - arm)), (cx, round(cy + arm)), max(2, round(2.4 * scale))
    )
    pg.draw.line(surface, light, (round(cx - arm + scale), cy), (round(cx + arm - scale), cy), 1)
    pg.draw.line(surface, light, (cx, round(cy - arm + scale)), (cx, round(cy + arm - scale)), 1)
    pg.draw.circle(surface, _OUTLINE, (round(cx), round(cy)), max(1, round(1.7 * scale)))
    pg.draw.circle(surface, light, (round(cx), round(cy)), max(1, round(0.8 * scale)))


def _draw_mortar_debris(
    surface: pg.Surface,
    target_xy: tuple[int, int],
    phase: float,
    scale: float,
    seed: int,
    budget: _ParticleBudget,
) -> None:
    """迫击炮：只在落点扬起少量尘点并抛出带暖色断面的碎石屑。"""

    cx, cy = target_xy
    for index in range(DUST_PER_MORTAR):
        if not budget.take():
            break
        r1 = _rand(seed, index * 17 + 31)
        r2 = _rand(seed, index * 17 + 32)
        angle = -math.pi * 0.5 + (r1 - 0.5) * 2.5
        spread = (14.0 + 12.0 * phase) * scale * (0.85 + 0.35 * r2)
        x = cx + math.cos(angle) * spread
        y = cy + math.sin(angle) * spread * 0.72 + 2.0 * scale
        radius = max(1, round((2.2 + 2.0 * phase) * scale * (0.8 + 0.4 * r1)))
        pg.draw.circle(surface, _DUST_DARK, (round(x), round(y)), radius + 1)
        pg.draw.circle(surface, _DUST, (round(x), round(y)), radius)

    travel = phase * 0.90
    gravity = 82.0 * scale
    floor_offset = (9.0 + 5.0 * phase) * scale
    for index in range(CHIPS_PER_MORTAR):
        r1 = _rand(seed, index * 23 + 1)
        r2 = _rand(seed, index * 23 + 2)
        r3 = _rand(seed, index * 23 + 3)
        r4 = _rand(seed, index * 23 + 4)
        r5 = _rand(seed, index * 23 + 5)
        angle = -math.pi * 0.95 + r1 * math.pi * 0.90
        speed = (20.0 + 18.0 * r2) * scale
        vx = math.cos(angle) * speed
        vy = math.sin(angle) * speed - 7.0 * scale
        local_travel = travel * (0.82 + 0.18 * r3)
        x = cx + vx * local_travel
        y = cy - 1.0 * scale + vy * local_travel + 0.5 * gravity * local_travel * local_travel
        y = min(y, cy + floor_offset)
        if not budget.take():
            break
        size = max(1.3, (2.6 + 1.8 * r5) * scale * (1.0 - 0.35 * phase * phase))
        spin = 1.0 if index % 2 == 0 else -1.0
        angle_rot = r4 * _TAU + phase * (5.0 + 4.0 * r1) * spin
        ca, sa = math.cos(angle_rot), math.sin(angle_rot)
        corners = ((-0.95, -0.55), (0.75, -0.9), (1.0, 0.55), (-0.55, 0.95))
        points = [
            (
                round(x + (px * ca - py * sa) * size),
                round(y + (px * sa + py * ca) * size),
            )
            for px, py in corners
        ]
        pg.draw.polygon(surface, _OUTLINE, points)
        fill = (_ROCK, _ROCK_LIGHT, _ROCK_DARK)[index % 3]
        inner = [(round(x + (px - x) * 0.66), round(y + (py - y) * 0.66)) for px, py in points]
        pg.draw.polygon(surface, fill, inner)
        if size >= 2.4 * scale:
            pg.draw.line(surface, _ROCK_LIGHT, inner[0], inner[1], 1)
        if phase < 0.45 and index % 2 == 0:
            pg.draw.circle(surface, _AMBER, points[1], 1)


def _draw_heavy_ricochet(
    surface: pg.Surface,
    tower_xy: tuple[int, int],
    target_xy: tuple[int, int],
    phase: float,
    scale: float,
    seed: int,
    budget: _ParticleBudget,
) -> None:
    """重甲：在受击面画短促跳弹弧光、偏转弹芯与向外飞散的火花。"""

    cx, cy = target_xy
    ux, uy = _unit_vector(tower_xy[0], tower_xy[1], cx, cy)
    side = 1.0 if seed & 4 else -1.0
    deflect_x, deflect_y = _normalize(
        -uy * side * 0.92 - ux * 0.34, ux * side * 0.92 - uy * 0.34 - 0.55
    )
    armor_angle = math.atan2(-uy, -ux)

    if phase < 0.76:
        arc_radius = (15.5 + 4.5 * phase) * scale
        arc_size = max(4, round(arc_radius * 2.0))
        arc_rect = pg.Rect(round(cx - arc_radius), round(cy - arc_radius), arc_size, arc_size)
        arc_span = math.radians(46.0 * (1.0 - 0.25 * phase))
        _draw_arc(surface, _OUTLINE, arc_rect, armor_angle, arc_span, max(3, round(4.2 * scale)))
        _draw_arc(
            surface,
            _CRIMSON if phase < 0.30 else _GOLD,
            arc_rect,
            armor_angle,
            arc_span,
            max(1, round(2.0 * scale)),
        )

    hit_x = cx - ux * 12.0 * scale
    hit_y = cy - uy * 12.0 * scale
    if phase < 0.34:
        flash = (1.0 - phase / 0.34) * 5.0 * scale
        if flash > 1.0:
            for dx, dy in ((1, 0), (0, 1)):
                p0 = (round(hit_x - dx * flash), round(hit_y - dy * flash))
                p1 = (round(hit_x + dx * flash), round(hit_y + dy * flash))
                pg.draw.line(surface, _OUTLINE, p0, p1, 3)
                pg.draw.line(surface, _GOLD_LIGHT, p0, p1, 1)

    for index in range(SPARKS_PER_RICOCHET):
        if not budget.take():
            break
        r1 = _rand(seed, index * 29 + 71)
        r2 = _rand(seed, index * 29 + 72)
        r3 = _rand(seed, index * 29 + 73)
        base_angle = math.atan2(deflect_y, deflect_x) + (r1 - 0.5) * 1.8
        speed = (12.0 + 14.0 * r2) * scale
        local_travel = phase * (0.72 + 0.28 * r3)
        sx0 = hit_x + math.cos(base_angle) * 2.5 * scale
        sy0 = hit_y + math.sin(base_angle) * 2.5 * scale
        sx1 = sx0 + math.cos(base_angle) * speed * local_travel
        sy1 = sy0 + math.sin(base_angle) * speed * local_travel + 24.0 * scale * local_travel**2
        tail = (0.55 + 0.25 * r2) * local_travel
        tx0 = sx1 - math.cos(base_angle) * speed * tail
        ty0 = sy1 - math.sin(base_angle) * speed * tail - 5.0 * scale * local_travel * tail
        p0 = (round(tx0), round(ty0))
        p1 = (round(sx1), round(sy1))
        pg.draw.line(surface, _OUTLINE, p0, p1, max(2, round(2.4 * scale)))
        spark_color = (_GOLD_LIGHT, _AMBER, _GOLD)[index % 3]
        pg.draw.line(surface, spark_color, p0, p1, max(1, round(1.2 * scale)))
        if local_travel < 0.82:
            pg.draw.circle(surface, _STEEL, p1, max(1, round(0.8 * scale)))

    if phase < 0.86 and budget.take():
        progress = _ease_out(phase / 0.86)
        travel = 22.0 * scale * progress
        sx = hit_x + deflect_x * travel
        sy = hit_y + deflect_y * travel + 8.0 * scale * phase * phase
        slug_angle = math.atan2(deflect_y, deflect_x) + (0.8 - phase) * 2.2 * side
        ca, sa = math.cos(slug_angle), math.sin(slug_angle)
        half = max(1.8, 2.8 * scale * (1.0 - 0.30 * phase))
        tail_start = (round(sx - ca * (half + 4.0 * scale)), round(sy - sa * (half + 4.0 * scale)))
        tail_end = (round(sx - ca * half), round(sy - sa * half))
        pg.draw.line(surface, _OUTLINE, tail_start, tail_end, max(2, round(2.4 * scale)))
        pg.draw.line(surface, _GOLD, tail_start, tail_end, 1)
        p0 = (round(sx - ca * half), round(sy - sa * half))
        p1 = (round(sx + ca * half), round(sy + sa * half))
        pg.draw.line(surface, _OUTLINE, p0, p1, max(3, round(3.8 * scale)))
        pg.draw.line(surface, _STEEL, p0, p1, max(1, round(2.0 * scale)))
        tip = (round(sx + ca * half), round(sy + sa * half))
        pg.draw.circle(surface, _GOLD_LIGHT, tip, max(1, round(0.8 * scale)))


def _draw_shadow_phase(
    surface: pg.Surface,
    target_xy: tuple[int, int],
    phase: float,
    scale: float,
    seed: int,
    budget: _ParticleBudget,
) -> None:
    """幽影：命中目标周围以帧内相位驱动三至六枚紫青菱形相位粒子。"""

    cx, cy = target_xy
    spin = 1.0 if seed & 8 else -1.0
    wave = phase * _TAU
    for index in range(MOTES_PER_SHADOW):
        if not budget.take():
            break
        r1 = _rand(seed, index * 37 + 11)
        r2 = _rand(seed, index * 37 + 12)
        r3 = _rand(seed, index * 37 + 13)
        r4 = _rand(seed, index * 37 + 14)
        base = index * _TAU / MOTES_PER_SHADOW + (r1 - 0.5) * 0.9
        angle = base + spin * (0.85 + 0.5 * r2) * wave
        breathe = 0.5 + 0.5 * math.sin(wave + r3 * _TAU)
        radial = (17.5 + 3.0 * r4 + 4.2 * breathe) * scale
        x = cx + math.cos(angle) * radial
        y = cy + math.sin(angle) * radial * 0.74 - 2.0 * scale
        pulse = 0.78 + 0.30 * math.sin(wave + r3 * _TAU)
        long_r = max(1.8, (2.6 + 1.5 * r2) * scale * pulse)
        short_r = max(1.1, long_r * 0.48)
        tangent = angle + spin * math.pi * 0.5
        ca, sa = math.cos(tangent), math.sin(tangent)
        tail_len = max(2.5, (3.5 + 2.0 * r1) * scale)
        tail_start = (round(x - ca * (long_r + tail_len)), round(y - sa * (long_r + tail_len)))
        tail_end = (round(x - ca * long_r), round(y - sa * long_r))
        color = _VIOLET if index % 2 == 0 else _CYAN
        light = _VIOLET_LIGHT if index % 2 == 0 else _CYAN_LIGHT
        pg.draw.line(surface, _OUTLINE, tail_start, tail_end, max(2, round(2.2 * scale)))
        pg.draw.line(surface, _VIOLET_DARK if index % 2 == 0 else _CYAN, tail_start, tail_end, 1)
        outer = [
            (round(x + ca * (long_r + 1.2)), round(y + sa * (long_r + 1.2))),
            (round(x - sa * (short_r + 1.2)), round(y + ca * (short_r + 1.2))),
            (round(x - ca * (long_r + 1.2)), round(y - sa * (long_r + 1.2))),
            (round(x + sa * (short_r + 1.2)), round(y - ca * (short_r + 1.2))),
        ]
        pg.draw.polygon(surface, _OUTLINE, outer)
        inner = [
            (round(x + ca * long_r), round(y + sa * long_r)),
            (round(x - sa * short_r), round(y + ca * short_r)),
            (round(x - ca * long_r), round(y - sa * long_r)),
            (round(x + sa * short_r), round(y - ca * short_r)),
        ]
        pg.draw.polygon(surface, color, inner)
        pg.draw.circle(surface, light, (round(x), round(y)), max(1, round(0.7 * scale)))


def draw_ordnance(game: Any) -> None:
    """在当前帧的炮塔/命中位置叠加机械微细节；不累积状态、不修改 game 数据。

    由 ``Game.animate()`` 在敌军绘制前调用。若当前没有有效战斗帧或没有真实射击，
    函数安静返回。相位取自 ``game.frame`` 的小数部分，回放/倒退到同一小数得到完全
    相同的结果；同一炮塔在同一拍的多条 shots（含溅射）只处理第一条。
    """

    surface = getattr(game, "s", None)
    metrics = getattr(game, "metrics", None)
    if surface is None or metrics is None:
        return

    raw_frame = getattr(game, "frame", None)
    if raw_frame is None:
        return
    try:
        frame_value = float(raw_frame)
        if not math.isfinite(frame_value) or frame_value < 0.0:
            return
        tick = int(frame_value)
    except (TypeError, ValueError, OverflowError):
        return
    phase = frame_value - tick
    if phase < 0.0 or phase >= 1.0:
        phase = min(max(phase, 0.0), 0.999999)

    battle = getattr(game, "battle", None)
    result = getattr(battle, "result", None) if battle is not None else None
    frames = getattr(result, "frames", None) if result is not None else None
    if not frames or tick >= len(frames):
        return
    board = getattr(battle, "board", None)
    if not board:
        return

    frame = frames[tick]
    selected = _select_shots(frame, board)
    if not selected:
        return

    scale_attr = getattr(metrics, "scale", None)
    if scale_attr is None:
        scale_attr = float(getattr(metrics, "cell", 32)) / 32.0
    scale = max(0.25, min(4.0, float(scale_attr)))
    budget = _ParticleBudget(MAX_DETAIL_PARTICLES)

    for shot in selected:
        tower_xy = art.center(shot.tower_cell, metrics)
        target_xy = art.center(shot.target_cell, metrics)
        seed = _shot_seed(shot)
        if shot.tower_kind == 0:
            _draw_mg_casings(surface, tower_xy, target_xy, phase, scale, seed, budget)
        elif shot.tower_kind == 1:
            _draw_sniper_reticle(surface, target_xy, phase, scale, shot.target_kind == 1)
        elif shot.tower_kind == 2:
            _draw_mortar_debris(surface, target_xy, phase, scale, seed, budget)
        if shot.target_kind == 1:
            _draw_heavy_ricochet(surface, tower_xy, target_xy, phase, scale, seed, budget)
        elif shot.target_kind == 2:
            _draw_shadow_phase(surface, target_xy, phase, scale, seed, budget)
