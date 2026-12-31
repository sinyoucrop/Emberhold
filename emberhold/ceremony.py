"""棋盘内的仪式粒子层：胜利金色烟花、失败炉心坍缩与普通波粒子。

渲染完全由 ``elapsed`` 解析计算，只读取 ``game`` 的公开状态，不修改对局数据，也不绘制任何文字。
所有像素都落在棋盘矩形内，整段仪式持续 2.6 秒，到点后不再落笔。
"""

from __future__ import annotations

import math
import random
from functools import lru_cache

import pygame as pg

from .layout import MAP_PANEL, MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN

DURATION = 2.6
VICTORY = "victory"
DEFEAT = "defeat"
WAVE = "wave"
COLLAPSE_AT = 0.85

# 暖金色烟花主色（R > G > B）与普通波粒子里的冷青点缀。
_GOLD_PALETTE = (
    (255, 214, 120),
    (255, 179, 71),
    (255, 236, 170),
    (255, 150, 70),
    (255, 204, 128),
)
_CYAN_PALETTE = (
    (110, 214, 255),
    (92, 214, 192),
    (150, 230, 240),
    (220, 244, 250),
)
_DEFEAT_SWIRL = (
    (255, 133, 92),
    (232, 84, 95),
    (255, 179, 71),
    (180, 155, 255),
    (255, 214, 120),
)
_DEFEAT_DEBRIS = (
    (255, 107, 74),
    (255, 133, 92),
    (232, 84, 95),
    (255, 179, 71),
    (180, 155, 255),
    (180, 155, 255),
    (110, 96, 150),
)


# ---------------------------------------------------------------------------
# 只读状态解析
# ---------------------------------------------------------------------------


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _core_hp(game) -> float | None:
    """读取波次结算后的炉心生命；缺字段时退回 battle.hp - result.damage。"""
    hp = getattr(game, "hp", None)
    if _is_number(hp):
        return float(hp)
    battle = getattr(game, "battle", None)
    if battle is None:
        return None
    base = getattr(battle, "hp", None)
    result = getattr(battle, "result", None)
    damage = getattr(result, "damage", None)
    if _is_number(base) and _is_number(damage):
        return float(base) - float(damage)
    return None


def _infer_end(game) -> bool:
    """没有 end 字段时用 history 与地图波次预算推断对局是否已结束。"""
    spec = getattr(game, "spec", None)
    if spec is None:
        spec = getattr(getattr(game, "terrain", None), "spec", None)
    budget = getattr(spec, "budget", None)
    history = getattr(game, "history", None)
    if budget is None or history is None:
        return False
    try:
        return len(history) >= len(budget)
    except TypeError:
        return False


def ceremony_kind(game) -> str:
    """只读判定仪式类型：炉心归零 -> 失败坍缩；终局且炉心存活 -> 胜利烟花；否则普通波粒子。"""
    if game is None:
        return WAVE
    # 回放旧波次时，全局 hp 和 end 属于整局最终状态。
    index = getattr(game, "index", None)
    if isinstance(index, int) and hasattr(game, "battle") and hasattr(game, "spec"):
        battle = game.battle
        if battle.hp - battle.result.damage <= 0:
            return DEFEAT
        return VICTORY if index + 1 == len(game.spec.budget) else WAVE
    defeat_flag = getattr(game, "defeat", None)
    if defeat_flag is True:
        return DEFEAT
    hp = _core_hp(game)
    if hp is not None and hp <= 0.0:
        return DEFEAT
    victory_flag = getattr(game, "victory", None)
    if victory_flag is True:
        return VICTORY
    end = getattr(game, "end", None)
    if callable(end):
        try:
            end = end()
        except Exception:
            end = None
    is_end = end if isinstance(end, bool) else _infer_end(game)
    if is_end and (hp is None or hp > 0.0):
        return VICTORY
    return WAVE


def _board_rect(game, surface) -> pg.Rect | None:
    """计算棋盘实际格的像素矩形，并夹在棋盘面板 (16,70,716,700) 与画布内。"""
    panel = pg.Rect(*MAP_PANEL)
    rect = None
    metrics = getattr(game, "metrics", None)
    if metrics is not None:
        size = 0
        try:
            if hasattr(metrics, "size") and hasattr(metrics, "x"):
                size = int(metrics.size)
                x, y, cell = int(metrics.x), int(metrics.y), int(metrics.cell)
            else:
                size, x, y, cell = (int(v) for v in metrics)
        except (TypeError, ValueError):
            size = 0
        if size > 0 and cell > 0:
            rect = pg.Rect(x, y, size * cell, size * cell)
    if rect is None:
        spec = getattr(game, "spec", None)
        if spec is None:
            spec = getattr(getattr(game, "terrain", None), "spec", None)
        size = 0
        try:
            size = int(getattr(spec, "size", 0) or 0)
        except (TypeError, ValueError):
            size = 0
        if size > 0:
            cell = max(1, MAP_SPAN // size)
            margin = (MAP_SPAN - cell * size) // 2
            rect = pg.Rect(MAP_SLOT_X + margin, MAP_SLOT_Y + margin, cell * size, cell * size)
        else:
            rect = pg.Rect(MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN, MAP_SPAN)
    clip = rect.clip(panel)
    if hasattr(surface, "get_rect"):
        clip = clip.clip(surface.get_rect())
    if clip.w <= 0 or clip.h <= 0:
        return None
    return clip


def _core_pixel(game, rect: pg.Rect) -> tuple[int, int]:
    """返回炉心格中心的画布像素坐标；找不到规格时退回棋盘中心。"""
    spec = getattr(game, "spec", None)
    terrain = getattr(game, "terrain", None)
    if spec is None:
        spec = getattr(terrain, "spec", None)
    core_cell = getattr(spec, "core", None) if spec is not None else None
    if core_cell is None and terrain is not None:
        core_cell = getattr(terrain, "core", None)
    px = rect.x + rect.w * 0.5
    py = rect.y + rect.h * 0.5
    metrics = getattr(game, "metrics", None)
    if core_cell is not None:
        try:
            cx_cell, cy_cell = float(core_cell[0]), float(core_cell[1])
            if metrics is not None and hasattr(metrics, "x") and hasattr(metrics, "cell"):
                px = float(metrics.x) + (cx_cell + 0.5) * float(metrics.cell)
                py = float(metrics.y) + (cy_cell + 0.5) * float(metrics.cell)
            elif metrics is not None:
                _, mx, my, mcell = (float(v) for v in metrics)
                px = mx + (cx_cell + 0.5) * mcell
                py = my + (cy_cell + 0.5) * mcell
            else:
                size = float(getattr(spec, "size", 0) or 0)
                if size > 0:
                    px = rect.x + (cx_cell + 0.5) * rect.w / size
                    py = rect.y + (cy_cell + 0.5) * rect.h / size
        except (TypeError, ValueError, IndexError):
            pass
    px = min(max(px, rect.x + 2.0), rect.right - 2.0)
    py = min(max(py, rect.y + 2.0), rect.bottom - 2.0)
    return int(round(px)), int(round(py))


# ---------------------------------------------------------------------------
# 基础绘制原语
# ---------------------------------------------------------------------------


def _clamp01(value: float) -> float:
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return value


def _dot(layer, color, alpha, x, y, radius, width=0):
    a = int(alpha)
    if a <= 0 or radius <= 0:
        return
    a = 255 if a > 255 else a
    pg.draw.circle(
        layer,
        (color[0], color[1], color[2], a),
        (int(round(x)), int(round(y))),
        max(1, int(round(radius))),
        width,
    )


def _line(layer, color, alpha, x1, y1, x2, y2, width=1):
    a = int(alpha)
    if a <= 0:
        return
    a = 255 if a > 255 else a
    pg.draw.line(
        layer,
        (color[0], color[1], color[2], a),
        (int(round(x1)), int(round(y1))),
        (int(round(x2)), int(round(y2))),
        max(1, int(width)),
    )


def _ring(layer, color, alpha, x, y, radius, width=2):
    a = int(alpha)
    if a <= 0 or radius < 1.5:
        return
    a = 255 if a > 255 else a
    pg.draw.circle(
        layer,
        (color[0], color[1], color[2], a),
        (int(round(x)), int(round(y))),
        int(round(radius)),
        max(1, int(width)),
    )


@lru_cache(maxsize=1)
def _radial_base():
    """48×48 的白色径向渐变，供光晕与烟团缩放着色。"""
    n = 48
    surf = pg.Surface((n, n), pg.SRCALPHA)
    c = (n - 1) / 2.0
    for y in range(n):
        for x in range(n):
            d = math.hypot(x - c, y - c) / (n / 2.0)
            if d < 1.0:
                a = int(255 * (1.0 - d) ** 2.1)
                surf.set_at((x, y), (255, 255, 255, a))
    return surf


@lru_cache(maxsize=768)
def _halo_sprite(color, radius, alpha):
    size = max(4, (int(radius) * 2 // 4) * 4)
    surf = pg.transform.smoothscale(_radial_base(), (size, size))
    surf.fill(
        (color[0], color[1], color[2], max(0, min(255, int(alpha)))),
        special_flags=pg.BLEND_RGBA_MULT,
    )
    return surf


def _soft(layer, color, x, y, radius, alpha):
    """柔边光晕/烟团：正常 alpha 叠到图层上。"""
    a = int(alpha)
    r = int(radius)
    if a < 3 or r < 2:
        return
    sprite = _halo_sprite(color, r, a // 8 * 8 or 8)
    layer.blit(
        sprite, (int(round(x - sprite.get_width() / 2)), int(round(y - sprite.get_height() / 2)))
    )


# ---------------------------------------------------------------------------
# 胜利：2.6 秒金色烟花
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _firework_shells():
    rng = random.Random(0xE6B3)
    shells = []
    count = 11
    for i in range(count):
        u = 0.12 + 0.76 * ((i * 0.61803398875 + 0.17) % 1.0)
        v = 0.14 + 0.30 * ((i * 0.38196601125 + 0.33) % 1.0)
        launch = 0.04 + 1.52 * (i / (count - 1)) + rng.uniform(-0.03, 0.03)
        rise = 0.36 + 0.10 * rng.random()
        radius = 0.15 + 0.075 * rng.random() + (0.02 if i % 3 == 0 else 0.0)
        primary = _GOLD_PALETTE[i % len(_GOLD_PALETTE)]
        secondary = _GOLD_PALETTE[(i * 2 + 1) % len(_GOLD_PALETTE)]
        sparks = []
        n = 30 + (i % 3) * 6
        for j in range(n):
            ang = math.tau * j / n + rng.uniform(-0.07, 0.07)
            life = 0.60 + 0.34 * rng.random()
            speed = radius * 2.2 / (1.0 - math.exp(-2.2 * life)) * (0.82 + 0.26 * rng.random())
            sparks.append((ang, speed, life, rng.random() < 0.5, rng.random()))
        glitter = []
        for _ in range(12):
            ang = math.tau * rng.random()
            life = 0.50 + 0.42 * rng.random()
            speed = radius * 1.3 / (1.0 - math.exp(-2.2 * life)) * (0.25 + 0.45 * rng.random())
            glitter.append((ang, speed, life, rng.uniform(0.0, math.tau)))
        shells.append(
            (u, v, launch, rise, radius, primary, secondary, tuple(sparks), tuple(glitter))
        )
    return tuple(shells)


def _draw_fireworks(layer, rect: pg.Rect, t: float, fade: float) -> None:
    w, h = rect.size
    size = float(min(w, h))
    for u, v, launch, rise, radius, primary, secondary, sparks, glitter in _firework_shells():
        if t < launch:
            continue
        burst = launch + rise
        bx, by = u * w, v * h
        if t < burst:
            s = (t - launch) / rise
            ease = 1.0 - (1.0 - s) ** 2.4
            x = (u + 0.010 * math.sin(s * 8.0 + u * 20.0)) * w
            y = (0.985 + (v - 0.985) * ease) * h
            _soft(
                layer,
                (255, 196, 96),
                x,
                y,
                size * (0.030 + 0.020 * (1.0 - s)),
                170 * (0.55 + 0.45 * s) * fade,
            )
            for k in range(1, 10):
                sk = s - k * 0.048
                if sk <= 0.0:
                    break
                ek = 1.0 - (1.0 - sk) ** 2.4
                px = (u + 0.010 * math.sin(sk * 8.0 + u * 20.0)) * w
                py = (0.985 + (v - 0.985) * ek) * h
                fall = k / 10.0
                col = (255, int(205 - 55 * fall), int(120 - 60 * fall))
                _dot(layer, col, 190 * (1.0 - fall) * fade, px, py, max(1.0, 2.6 * (1.0 - fall)))
            _dot(layer, (255, 248, 220), 255 * fade, x, y, 2.6)
            _dot(layer, (255, 255, 240), 255 * fade, x, y, 1.2)
            continue
        tau = t - burst
        if tau < 0.24:
            p = tau / 0.24
            _soft(
                layer,
                (255, 214, 130),
                bx,
                by,
                size * radius * (0.45 + 0.85 * p),
                230 * (1.0 - p) ** 1.7 * fade,
            )
            _ring(
                layer,
                (255, 240, 200),
                190 * (1.0 - p) ** 1.4 * fade,
                bx,
                by,
                size * radius * (0.25 + 0.75 * p),
                2,
            )
        if tau < 0.75:
            glow = (1.0 - tau / 0.75) ** 2
            _soft(layer, primary, bx, by, size * radius * 0.95, 95 * glow * fade)
        drag = 2.2
        for ang, speed, life, big, seed in sparks:
            if tau > life:
                continue
            p = tau / life
            alpha = 255.0 * (1.0 - p) ** 1.25 * fade
            if alpha < 2.0:
                continue
            travel = speed * (1.0 - math.exp(-drag * tau)) / drag
            sx = bx + math.cos(ang) * travel * size
            sy = by + (math.sin(ang) * travel + 0.16 * tau * tau * (0.6 + 0.4 * seed)) * size
            color = primary if (big ^ (p < 0.35)) else secondary
            if tau > 0.035:
                tau0 = max(0.0, tau - 0.045)
                travel0 = speed * (1.0 - math.exp(-drag * tau0)) / drag
                tx = bx + math.cos(ang) * travel0 * size
                ty = by + (math.sin(ang) * travel0 + 0.16 * tau0 * tau0 * (0.6 + 0.4 * seed)) * size
                _line(layer, color, alpha * 0.55, tx, ty, sx, sy, 2 if big else 1)
            if big and p < 0.3:
                _soft(layer, color, sx, sy, 10, alpha * 0.32)
            _dot(layer, color, alpha, sx, sy, 2.8 if big else 2.0)
            if p < 0.34:
                _dot(layer, (255, 250, 232), alpha, sx, sy, 1.1)
        for ang, speed, life, phase in glitter:
            if tau > life:
                continue
            p = tau / life
            tw = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(tau * 26.0 + phase)) ** 2
            alpha = 230 * (1.0 - p) ** 1.1 * tw * fade
            if alpha < 3:
                continue
            travel = speed * (1.0 - math.exp(-drag * tau)) / drag
            gx = bx + math.cos(ang) * travel * size
            gy = by + (math.sin(ang) * travel + 0.16 * tau * tau) * size
            _dot(layer, (255, 236, 168), alpha, gx, gy, 1.3)


# ---------------------------------------------------------------------------
# 失败：炉心坍缩
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _collapse_seeds():
    rng = random.Random(0xD3F3A7)
    swirl = []
    for _ in range(54):
        swirl.append(
            (
                rng.uniform(0.0, math.tau),
                rng.uniform(0.15, 0.44),
                rng.uniform(2.2, 4.4),
                rng.randrange(len(_DEFEAT_SWIRL)),
                rng.random(),
            )
        )
    debris = []
    for _ in range(86):
        debris.append(
            (
                rng.uniform(0.0, math.tau),
                rng.uniform(0.16, 0.72),
                rng.uniform(0.75, 2.15),
                rng.randrange(len(_DEFEAT_DEBRIS)),
                rng.uniform(0.6, 1.0),
                rng.random(),
            )
        )
    smoke = []
    for j in range(16):
        smoke.append(
            (
                rng.uniform(0.0, math.tau),
                rng.uniform(0.05, 0.22),
                rng.uniform(0.0, 0.22),
                rng.uniform(1.0, 1.9),
                rng.uniform(0.7, 1.15),
                j % 2,
            )
        )
    embers = []
    for _ in range(30):
        embers.append(
            (
                rng.uniform(-0.10, 0.10),
                rng.uniform(-0.10, 0.10),
                rng.uniform(-0.05, 0.05),
                rng.uniform(-0.09, -0.02),
                rng.uniform(0.7, 1.9),
                rng.uniform(0.0, math.tau),
                rng.choice((0, 0, 1, 2, 4)),
            )
        )
    cracks = []
    for j in range(10):
        cracks.append(
            (
                math.tau * j / 10 + rng.uniform(-0.16, 0.16),
                0.045 + 0.02 * rng.random(),
                0.13 + 0.05 * rng.random(),
                rng.uniform(-0.22, 0.22),
            )
        )
    return tuple(swirl), tuple(debris), tuple(smoke), tuple(embers), tuple(cracks)


def _draw_collapse(layer, rect: pg.Rect, t: float, fade: float, core) -> None:
    w, h = rect.size
    size = float(min(w, h))
    cx, cy = float(core[0] - rect.x), float(core[1] - rect.y)
    swirl, debris, smoke, embers, cracks = _collapse_seeds()

    if t < COLLAPSE_AT:
        q = t / COLLAPSE_AT
        _soft(layer, (255, 110, 70), cx, cy, size * (0.17 - 0.07 * q), (110 + 90 * q) * fade)
        _soft(layer, (255, 190, 100), cx, cy, size * (0.075 - 0.03 * q), (150 + 100 * q) * fade)
        _dot(
            layer,
            (255, 236, 190),
            (180 + 70 * q) * fade,
            cx,
            cy,
            max(2.0, size * (0.024 - 0.014 * q)),
        )
        for j in range(4):
            radius = size * (0.20 - 0.105 * q - j * 0.028 + 0.006 * math.sin(t * 18.0 + j * 1.7))
            col = _DEFEAT_SWIRL[j]
            _ring(layer, col, (150 - j * 22) * (0.55 + 0.45 * q) * fade, cx, cy, radius, 2)
        tt = max(0.0, t - 0.05)
        q0 = tt / COLLAPSE_AT
        for theta, r0, omega, ci, seed in swirl:
            radius = r0 * (1.0 - q) ** 1.55
            ang = theta + omega * t * (1.0 + 0.4 * q)
            px = cx + radius * size * math.cos(ang)
            py = cy + radius * size * math.sin(ang) * 0.86
            alpha = (0.30 + 0.70 * q) * (1.0 - 0.25 * q) * 235 * fade
            col = _DEFEAT_SWIRL[ci]
            r_prev = r0 * (1.0 - q0) ** 1.55
            ang_prev = theta + omega * tt * (1.0 + 0.4 * q0)
            _line(
                layer,
                col,
                alpha * 0.45,
                cx + r_prev * size * math.cos(ang_prev),
                cy + r_prev * size * math.sin(ang_prev) * 0.86,
                px,
                py,
                2,
            )
            _dot(layer, col, alpha, px, py, 1.6 + 1.4 * seed)
            if seed > 0.82:
                _dot(layer, (255, 246, 220), alpha, px, py, 1.0)
        flick = 0.65 + 0.35 * math.sin(t * 34.0)
        for ang, inner_r, outer_r, bend in cracks:
            inner = size * inner_r
            outer = size * (outer_r - 0.035 * q + 0.012 * math.sin(t * 25.0 + ang * 5.0))
            if outer <= inner + 2.0:
                continue
            mid_r = (inner + outer) * 0.5
            mid_ang = ang + bend * 0.5
            mx = cx + math.cos(mid_ang) * mid_r
            my = cy + math.sin(mid_ang) * mid_r
            _line(
                layer,
                (255, 214, 150),
                190 * flick * fade,
                cx + math.cos(ang) * inner,
                cy + math.sin(ang) * inner,
                mx,
                my,
                2,
            )
            _line(
                layer,
                (255, 150, 90),
                150 * flick * fade,
                mx,
                my,
                cx + math.cos(ang + bend) * outer,
                cy + math.sin(ang + bend) * outer,
                1,
            )
        return

    tau = t - COLLAPSE_AT
    if tau < 0.32:
        p = tau / 0.32
        _soft(
            layer,
            (255, 226, 170),
            cx,
            cy,
            size * (0.16 + 0.42 * p),
            250 * (1.0 - p) ** 1.7 * fade,
        )
        _ring(
            layer,
            (255, 236, 190),
            210 * (1.0 - p) ** 1.4 * fade,
            cx,
            cy,
            size * (0.08 + 0.46 * p),
            3,
        )
    for ang, speed, delay, life, scale, kind in smoke:
        st = tau - delay
        if st <= 0.0 or st >= life:
            continue
        p = st / life
        travel = speed * (1.0 - math.exp(-1.8 * st)) / 1.8
        px = cx + math.cos(ang) * travel * size
        py = cy + math.sin(ang) * travel * size * 0.82 - 0.035 * size * st
        pr = size * (0.045 + 0.085 * p) * scale
        alpha = 92 * (1.0 - p) ** 1.35 * fade
        col = (74, 58, 104) if kind == 0 else (48, 42, 78)
        _soft(layer, col, px, py, pr, alpha)
    if tau < 2.2:
        p = tau / 2.2
        alpha = 170 * (1.0 - p) ** 1.5 * fade
        _ring(
            layer,
            (255, 150, 96),
            alpha,
            cx,
            cy,
            size * (0.07 + 0.46 * (1.0 - math.exp(-2.6 * tau))),
            3,
        )
        _ring(
            layer,
            (180, 155, 255),
            alpha * 0.75,
            cx,
            cy,
            size * (0.05 + 0.37 * (1.0 - math.exp(-1.9 * tau))),
            2,
        )
        _ring(
            layer,
            (255, 226, 170),
            alpha * 0.55,
            cx,
            cy,
            size * (0.04 + 0.28 * (1.0 - math.exp(-1.3 * tau))),
            1,
        )
    for ang, speed, life, ci, weight, seed in debris:
        if tau >= life:
            continue
        p = tau / life
        alpha = 250 * (1.0 - p) ** 1.15 * fade
        if alpha < 3:
            continue
        travel = speed * (1.0 - math.exp(-2.0 * tau)) / 2.0
        px = cx + math.cos(ang) * travel * size
        py = cy + math.sin(ang) * travel * size * 0.9 + 0.16 * tau * tau * size
        col = _DEFEAT_DEBRIS[ci]
        if tau > 0.05:
            t0 = tau - 0.05
            travel0 = speed * (1.0 - math.exp(-2.0 * t0)) / 2.0
            tx = cx + math.cos(ang) * travel0 * size
            ty = cy + math.sin(ang) * travel0 * size * 0.9 + 0.16 * t0 * t0 * size
            _line(layer, col, alpha * 0.5, tx, ty, px, py, 2)
        _dot(layer, col, alpha, px, py, 2.6 * weight)
        if weight > 0.9 and p < 0.4:
            _dot(layer, (255, 244, 214), alpha, px, py, 1.0)
    for dx, dy, vx, vy, life, phase, ci in embers:
        if tau >= life:
            continue
        p = tau / life
        tw = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(tau * 20.0 + phase)) ** 2
        alpha = 235 * tw * (1.0 - p) ** 1.1 * fade
        if alpha < 3:
            continue
        px = cx + (dx + vx * tau) * size
        py = cy + (dy + vy * tau) * size
        _dot(layer, _DEFEAT_SWIRL[ci], alpha, px, py, 1.2 + 0.9 * ((ci % 3) / 2.0))


# ---------------------------------------------------------------------------
# 普通波：暖金与青色微粒
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _wave_seeds():
    rng = random.Random(0x57A7E)
    motes = []
    for _ in range(54):
        delay = rng.uniform(0.0, 0.45)
        u0 = rng.uniform(0.07, 0.93)
        v0 = rng.uniform(0.10, 0.95)
        vy = rng.uniform(-0.19, -0.075)
        sway = rng.uniform(0.008, 0.026)
        sw = rng.uniform(5.0, 9.0)
        phase = rng.uniform(0.0, math.tau)
        life = rng.uniform(1.6, 2.6)
        radius = rng.choice((1, 2, 2, 2, 3))
        warm = rng.random() < 0.60
        color = rng.choice(_GOLD_PALETTE if warm else _CYAN_PALETTE)
        twinkle = rng.uniform(7.0, 14.0)
        motes.append((delay, u0, v0, vy, sway, sw, phase, life, radius, color, twinkle))
    sparks = []
    for j in range(18):
        ang = rng.uniform(-math.pi * 0.85, -math.pi * 0.15)
        speed = rng.uniform(0.06, 0.22)
        delay = rng.uniform(0.0, 0.3)
        life = rng.uniform(0.9, 1.8)
        color = rng.choice(_GOLD_PALETTE if j % 2 else _CYAN_PALETTE)
        sparks.append((ang, speed, delay, life, color, rng.uniform(0.0, math.tau)))
    return tuple(motes), tuple(sparks)


def _draw_wave(layer, rect: pg.Rect, t: float, fade: float, core) -> None:
    w, h = rect.size
    size = float(min(w, h))
    cx, cy = float(core[0] - rect.x), float(core[1] - rect.y)
    motes, sparks = _wave_seeds()
    for j in range(2):
        tau = t - j * 0.18
        if 0.0 <= tau <= 1.5:
            p = tau / 1.5
            radius = size * (0.04 + 0.26 * p)
            color = (110, 214, 255) if j == 0 else (255, 207, 120)
            _ring(layer, color, 120 * (1.0 - p) ** 1.6 * fade, cx, cy, radius, 2)
    for delay, u0, v0, vy, sway, sw, phase, life, radius, color, twinkle in motes:
        tau = t - delay
        if tau < 0.0 or tau >= life:
            continue
        p = tau / life
        env = math.sin(math.pi * p) ** 0.6
        tw = 0.62 + 0.38 * math.sin(tau * twinkle + phase)
        alpha = 235 * env * tw * fade
        if alpha < 3:
            continue
        u = u0 + sway * math.sin(tau * sw + phase)
        v = v0 + vy * tau
        if v < 0.02:
            continue
        x = u * w
        y = v * h
        if tau > 0.05:
            t0 = tau - 0.05
            u_prev = u0 + sway * math.sin(t0 * sw + phase)
            v_prev = v0 + vy * t0
            _line(layer, color, alpha * 0.35, u_prev * w, v_prev * h, x, y, 1)
        if radius >= 2:
            _soft(layer, color, x, y, radius * 5, alpha * 0.34)
        _dot(layer, color, alpha, x, y, radius)
        if radius >= 2:
            _dot(layer, (255, 248, 230), alpha * 0.85, x, y, 1.0)
    for ang, speed, delay, life, color, phase in sparks:
        tau = t - delay
        if tau < 0.0 or tau >= life:
            continue
        p = tau / life
        alpha = 235 * (1.0 - p) ** 1.2 * fade
        if alpha < 3:
            continue
        travel = speed * (1.0 - math.exp(-2.5 * tau)) / 2.5
        x = cx + math.cos(ang) * travel * size
        y = cy + math.sin(ang) * travel * size * 0.9 + 0.05 * tau * tau * size
        _dot(layer, color, alpha, x, y, 1.6)
        _dot(layer, (255, 248, 230), alpha * 0.7, x, y, 1.0)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def draw_ceremony(game, elapsed) -> None:
    """在棋盘矩形内绘制整段 2.6 秒仪式粒子；只读 ``game``，不绘制文字。"""
    if game is None:
        return
    try:
        t = float(elapsed)
    except (TypeError, ValueError):
        return
    if not math.isfinite(t) or t < 0.0 or t >= DURATION:
        return
    surface = getattr(game, "s", None)
    if surface is None:
        surface = getattr(game, "surface", None)
    if surface is None or not hasattr(surface, "blit"):
        return
    rect = _board_rect(game, surface)
    if rect is None:
        return
    kind = ceremony_kind(game)
    layer = pg.Surface(rect.size, pg.SRCALPHA)
    fade = _clamp01((DURATION - t) / 0.5)
    fade = fade * fade * (3.0 - 2.0 * fade)
    if kind == DEFEAT:
        _draw_collapse(layer, rect, t, fade, _core_pixel(game, rect))
    elif kind == VICTORY:
        _draw_fireworks(layer, rect, t, fade)
    else:
        _draw_wave(layer, rect, t, fade, _core_pixel(game, rect))
    surface.blit(layer, rect.topleft)
