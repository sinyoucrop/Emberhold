"""余烬要塞主菜单 · 天际线机械细节（自包含只读叠加层，低对比度、低开销）。

对外入口只有一个函数 :func:`draw_skyline`：

    draw_skyline(s, seconds, px)

调用时机：``title_screen.draw`` 中 ``draw_city`` 之后、标题文字与菜单之前。
仅使用目标的 ``get_width / get_height / blit / fill`` 四个接口，不依赖 game.py，
也不读写存档；所有像素精灵与柔光均为模块级缓存，每帧只做少量小矩形绘制。

叠加内容（坐标以 1280×800 为基准等比缩放，随要塞层同速率水平视差平移）：
- 瞭望塔扫光：左侧主堡最高塔尖（tip≈220,323）亮起低透明度像素光锥，缓慢左右扫视。
- 蒸汽排气：核心高炉右侧排气管口（≈540,514）间歇排出 4 团低透明度蒸汽。
- 城门外偶现敌人：城门塔右缘与菜单导轨之间（x≤788，足底 y=611）偶尔探出一名小哨兵。
- 远山偶尔闪电：太阳与城门之间的远山山脊（≈736,408）出现短暂、局部、低亮度折线。
- 铁匠敲击火花：核心高炉炉前铁砧（≈402,570）每 5 秒短促迸出 7 颗像素火星。

所有动效均以 240 秒为总循环且周期整除 240 秒，保证确定性与无缝衔接；
不铺全屏遮罩、不做全屏闪烁，绘制严格避让标题文案与右侧菜单安全区。
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import NamedTuple

import pygame as pg

_BASE_W = 1280.0
_BASE_H = 800.0
_LOOP_SECONDS = 240.0
_TAU = math.tau

# 与 title_screen.py / city_life.py 对齐的安全区（1280×800 基准坐标）。
_TEXT_RECT = (30, 40, 573, 230)
_MENU_RECT = (789, 40, 1225, 617)
_MENU_LEFT = 789.0
_WALL_GROUND_Y = 611.0

# 建筑锚点（1280×800、视差为 0 时的屏幕坐标）。
_TOWER_PIVOT = (220.0, 354.0)  # title_bastion_a 最高塔尖下方平台
_STEAM_ORIGIN = (540.0, 514.0)  # core_keep 右侧排气管口
_ANVIL = (402.0, 570.0)  # core_keep 炉前铁砧
_ENEMY_PEEK_X = 780.0  # gate_tower 右缘外（8px 精灵占 780..787）
_ENEMY_HIDE_X = 774.0
_LIGHTNING_ORIGIN = (736.0, 408.0)  # 太阳与城门之间的远山山脊

# 各自独立的周期（均为 240 的约数）。
_TOWER_PERIOD = 12.0
_TOWER_FRAMES = 24
_STEAM_PERIOD = 8.0
_STEAM_PUFF_LIFE = 1.5
_STEAM_DELAYS = (0.0, 0.36, 0.72, 1.08)
_ENEMY_PERIOD = 30.0
_ENEMY_START = 5.0
_ENEMY_ENTER = 1.0
_ENEMY_HOLD = 2.9
_ENEMY_EXIT = 1.3
_ENEMY_END = _ENEMY_START + _ENEMY_ENTER + _ENEMY_HOLD + _ENEMY_EXIT
_LIGHTNING_PERIOD = 16.0
_LIGHTNING_OFFSET = 6.1
_LIGHTNING_END = 0.24
_HAMMER_PERIOD = 5.0
_HAMMER_OFFSET = 2.9
_HAMMER_DURATION = 0.30
_HAMMER_GLINT = 0.06

_HAMMER_COLORS = ((250, 210, 148), (226, 160, 98), (180, 108, 72))
_HAMMER_VELS = (
    (-28.0, -54.0, 0.00, 0.28),
    (18.0, -66.0, 0.00, 0.26),
    (-12.0, -72.0, 0.02, 0.30),
    (26.0, -42.0, 0.03, 0.24),
    (-4.0, -80.0, 0.04, 0.28),
    (10.0, -58.0, 0.05, 0.22),
    (-20.0, -44.0, 0.06, 0.20),
)

_PUFF_BLOCKS = (
    ((5, 5, 5, 4), (3, 4, 3, 4), (9, 3, 4, 4), (7, 2, 3, 3), (2, 7, 4, 2)),
    ((4, 5, 5, 4), (6, 3, 5, 4), (3, 2, 4, 3), (10, 5, 4, 3), (7, 8, 4, 2)),
    ((5, 4, 4, 3), (3, 2, 4, 3), (8, 5, 3, 3), (2, 6, 4, 2), (10, 3, 3, 2)),
)
_PUFF_ALPHAS = ((66, 50), (44, 32), (26, 18))

_ENEMY_FRAMES = (
    (
        "..oooo..",
        ".ohhho..",
        ".ohfco..",
        "..orro..",
        ".ooccco.",
        "omoccco.",
        "..occco.",
        "..ccco..",
        "..c.cc..",
        ".oo.oo..",
        ".o...o..",
    ),
    (
        "..oooo..",
        ".ohhho..",
        ".ohfco..",
        "..orro..",
        ".ooccco.",
        "omoccco.",
        "..occco.",
        "..ccco..",
        "..c.cc..",
        "..oo.oo.",
        "..o...o.",
    ),
    (
        "..oooo..",
        ".ohhho..",
        ".ohfco..",
        "..orro..",
        "..occo..",
        ".moccco.",
        "..occco.",
        "..ccco..",
        "..c.cc..",
        "..o..o..",
        "..o..o..",
    ),
)
_ENEMY_PALETTE = {
    "o": (34, 29, 44, 235),
    "c": (61, 50, 67, 235),
    "h": (91, 57, 68, 235),
    "r": (124, 63, 64, 235),
    "f": (167, 123, 92, 235),
    "m": (103, 101, 116, 225),
}

_BOLT_MAIN = (
    (0, 0),
    (-3, -11),
    (2, -22),
    (-4, -35),
    (1, -48),
    (6, -60),
    (-2, -73),
    (4, -88),
    (-2, -100),
)
_BOLT_BRANCH_1 = ((-4, -35), (-9, -45), (-7, -54))
_BOLT_BRANCH_2 = ((6, -60), (10, -68))


class _Puff(NamedTuple):
    dx: float
    dy: float
    level: int
    variant: int


class _EnemyState(NamedTuple):
    x: float
    frame: int


class _Spark(NamedTuple):
    dx: float
    dy: float
    color: int


# ---------------------------------------------------------------------------
# 纯逻辑小工具
# ---------------------------------------------------------------------------


def _safe_number(value: object, default: float = 0.0) -> float:
    """把外部传入的时间 / 视差安全转为有限浮点数。"""
    try:
        out = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _loop_time(seconds: object) -> float:
    """把秒数折叠进 240 秒总循环，避免大数值累计误差。"""
    return round(_safe_number(seconds) % _LOOP_SECONDS, 4) % _LOOP_SECONDS


def _smooth(x: float) -> float:
    x = 0.0 if x < 0.0 else 1.0 if x > 1.0 else x
    return x * x * (3.0 - 2.0 * x)


def _lerp(a: float, b: float, u: float) -> float:
    return a + (b - a) * u


def _watchtower_angle_deg(frame: int) -> float:
    frame = max(0, min(_TOWER_FRAMES - 1, int(frame)))
    return 162.0 + 40.0 * frame / (_TOWER_FRAMES - 1)


def _watchtower_frame(t: float) -> int:
    """瞭望塔扫光在 24 档角度间缓慢往返（12 秒一次）。"""
    wave = math.sin(_TAU * (t % _TOWER_PERIOD) / _TOWER_PERIOD)
    return min(_TOWER_FRAMES - 1, int((wave + 1.0) * 0.5 * _TOWER_FRAMES))


def _lens_bright(t: float) -> bool:
    return math.sin(_TAU * (t % 6.0) / 6.0) >= 0.0


def _steam_puffs(t: float) -> tuple[_Puff, ...]:
    """核心高炉排气管的 4 团蒸汽：每 8 秒排气约 2.6 秒，其余时间安静。"""
    u = t % _STEAM_PERIOD
    out: list[_Puff] = []
    for i, delay in enumerate(_STEAM_DELAYS):
        age = u - delay
        if age < 0.0 or age >= _STEAM_PUFF_LIFE:
            continue
        k = age / _STEAM_PUFF_LIFE
        dx = 2.0 + 14.0 * k + 2.2 * math.sin(i * 1.9 + age * 2.4)
        dy = -3.0 - 34.0 * (k**0.85)
        level = 0 if k < 0.28 else 1 if k < 0.64 else 2
        out.append(_Puff(dx, dy, level, (i + int(k * 3)) % 2))
    return tuple(out)


def _enemy_state(t: float) -> _EnemyState | None:
    """城门外小哨兵：每 30 秒从城门右缘探身约 5 秒，其余时间不绘制。"""
    u = t % _ENEMY_PERIOD
    if u < _ENEMY_START or u >= _ENEMY_END:
        return None
    local = u - _ENEMY_START
    hold_start = _ENEMY_ENTER
    exit_start = _ENEMY_ENTER + _ENEMY_HOLD
    if local < hold_start:
        x = _lerp(_ENEMY_HIDE_X, _ENEMY_PEEK_X, _smooth(local / _ENEMY_ENTER))
        return _EnemyState(x, int(local / 0.18) % 2)
    if local < exit_start:
        return _EnemyState(_ENEMY_PEEK_X, 2)
    x = _lerp(_ENEMY_PEEK_X, _ENEMY_HIDE_X, _smooth((local - exit_start) / _ENEMY_EXIT))
    return _EnemyState(x, int((local - exit_start) / 0.16) % 2)


def _lightning_level(t: float) -> int:
    """远山闪电：0 无 / 1 暗闪 / 2 主闪；每 16 秒仅持续 0.24 秒。"""
    u = (t - _LIGHTNING_OFFSET) % _LIGHTNING_PERIOD
    if u >= _LIGHTNING_END:
        return 0
    if u < 0.045:
        return 2
    if u < 0.085:
        return 1
    if u < 0.125:
        return 2
    return 1


def _hammer_phase(t: float) -> float:
    return (t - _HAMMER_OFFSET) % _HAMMER_PERIOD


def _hammer_glint_visible(t: float) -> bool:
    return _hammer_phase(t) < _HAMMER_GLINT


def _hammer_particles(t: float) -> tuple[_Spark, ...]:
    """铁砧敲击火星：每 5 秒一次，持续 0.30 秒，共 7 颗 1px 小火星。"""
    u = _hammer_phase(t)
    if u >= _HAMMER_DURATION - 1e-9:
        return ()
    out: list[_Spark] = []
    for vx, vy, delay, life in _HAMMER_VELS:
        age = u - delay
        span = min(life, _HAMMER_DURATION - delay)
        if span <= 0.0 or age < 0.0 or age >= span:
            continue
        dx = vx * age
        dy = vy * age + 75.0 * age * age
        k = age / span
        color = 0 if k < 0.35 else 1 if k < 0.7 else 2
        out.append(_Spark(dx, dy, color))
    return tuple(out)


# ---------------------------------------------------------------------------
# 预焙精灵与柔光缓存
# ---------------------------------------------------------------------------


@lru_cache(maxsize=32)
def _glow(radius: int, rgb: tuple[int, int, int], alpha: int) -> pg.Surface:
    """1/4 分辨率预焙径向柔光，尺寸 (2r, 2r)，alpha 上限保持克制。"""
    radius = max(2, radius)
    small_r = max(2, radius // 4)
    small = pg.Surface((small_r * 2, small_r * 2), pg.SRCALPHA)
    r, g, b = rgb
    for i in range(small_r, 0, -1):
        falloff = (1.0 - i / small_r) ** 1.85
        a = max(0, min(220, round(alpha * falloff)))
        if a > 0:
            pg.draw.circle(small, (r, g, b, a), (small_r, small_r), i)
    return pg.transform.smoothscale(small, (radius * 2, radius * 2))


@lru_cache(maxsize=24)
def _tower_beam(ps: int, frame: int) -> tuple[pg.Surface, tuple[int, int]]:
    """瞭望塔扫光：88×62 基准像素的小型阶梯光锥与枢轴偏移。"""
    surf = pg.Surface((88 * ps, 62 * ps), pg.SRCALPHA)
    pivot = (78 * ps, 34 * ps)
    angle = math.radians(_watchtower_angle_deg(frame))
    for length, half, alpha in (
        (64.0, 0.075, 10),
        (54.0, 0.055, 14),
        (42.0, 0.035, 19),
        (30.0, 0.022, 26),
    ):
        a1 = angle - half
        a2 = angle + half
        p1 = (
            round(pivot[0] + math.cos(a1) * length * ps),
            round(pivot[1] + math.sin(a1) * length * ps),
        )
        p2 = (
            round(pivot[0] + math.cos(a2) * length * ps),
            round(pivot[1] + math.sin(a2) * length * ps),
        )
        pg.draw.polygon(surf, (255, 215, 154, alpha), [pivot, p1, p2])
    tip = (
        round(pivot[0] + math.cos(angle) * 32.0 * ps),
        round(pivot[1] + math.sin(angle) * 32.0 * ps),
    )
    pg.draw.line(surf, (255, 226, 178, 30), pivot, tip, max(1, ps))
    return surf, pivot


@lru_cache(maxsize=8)
def _tower_lens(ps: int, bright: bool) -> pg.Surface:
    surf = pg.Surface((3 * ps, 4 * ps), pg.SRCALPHA)
    edge = (220, 174, 112, 150 if bright else 124)
    center = (246, 212, 148, 182 if bright else 150)
    surf.fill(edge, (ps, 0, ps, 4 * ps))
    surf.fill((0, 0, 0, 0), (0, 0, ps, ps))
    surf.fill((0, 0, 0, 0), (2 * ps, 0, ps, ps))
    surf.fill(center, (ps, ps, ps, 2 * ps))
    return surf


@lru_cache(maxsize=16)
def _steam_puff(ps: int, level: int, variant: int) -> pg.Surface:
    """16×11 基准像素的低透明度蒸汽团，共 3 档密度 × 2 个镜像变体。"""
    surf = pg.Surface((16 * ps, 11 * ps), pg.SRCALPHA)
    body_alpha, hi_alpha = _PUFF_ALPHAS[level]
    blocks = _PUFF_BLOCKS[level]
    for idx, (x, y, bw, bh) in enumerate(blocks):
        color = (203, 203, 213, hi_alpha) if idx == 0 else (166, 171, 190, body_alpha)
        surf.fill(color, (x * ps, y * ps, bw * ps, bh * ps))
    if variant:
        return pg.transform.flip(surf, True, False)
    return surf


@lru_cache(maxsize=12)
def _enemy_sprite(ps: int, frame: int) -> pg.Surface:
    """8×11 基准像素的城门外小哨兵，帧 0/1 行走、2 驻足。"""
    rows = _ENEMY_FRAMES[frame % len(_ENEMY_FRAMES)]
    surf = pg.Surface((8 * ps, 11 * ps), pg.SRCALPHA)
    for y, row in enumerate(rows):
        for x, key in enumerate(row):
            if key != ".":
                surf.fill(_ENEMY_PALETTE[key], (x * ps, y * ps, ps, ps))
    return surf


@lru_cache(maxsize=8)
def _lightning_sprite(ps: int, level: int) -> pg.Surface:
    """24×106 基准像素的折线闪电；底部锚点为 (12*ps, 104*ps)。"""
    surf = pg.Surface((24 * ps, 106 * ps), pg.SRCALPHA)
    ox, oy = 12 * ps, 104 * ps
    width = max(1, ps)
    if level >= 2:
        core = (224, 214, 202, 130)
        branch = (172, 160, 178, 86)
    else:
        core = (194, 186, 194, 68)
        branch = (154, 148, 164, 42)
    main = [(ox + x * ps, oy + y * ps) for x, y in _BOLT_MAIN]
    pg.draw.lines(surf, core, False, main, width)
    for branch_pts in (_BOLT_BRANCH_1, _BOLT_BRANCH_2):
        pts = [(ox + x * ps, oy + y * ps) for x, y in branch_pts]
        pg.draw.lines(surf, branch, False, pts, width)
    return surf


@lru_cache(maxsize=4)
def _strike_glint(ps: int) -> pg.Surface:
    surf = pg.Surface((5 * ps, 5 * ps), pg.SRCALPHA)
    arm = (255, 220, 158, 132)
    soft = (255, 232, 188, 112)
    core = (255, 240, 204, 150)
    surf.fill(arm, (2 * ps, 0, ps, 5 * ps))
    surf.fill(arm, (0, 2 * ps, 5 * ps, ps))
    surf.fill(soft, (ps, 2 * ps, ps, ps))
    surf.fill(soft, (3 * ps, 2 * ps, ps, ps))
    surf.fill(soft, (2 * ps, ps, ps, ps))
    surf.fill(soft, (2 * ps, 3 * ps, ps, ps))
    surf.fill(core, (2 * ps, 2 * ps, ps, ps))
    return surf


# ---------------------------------------------------------------------------
# 受限绘制：所有调用都裁剪在画布内，并严格避让标题文案 / 右侧菜单安全区
# ---------------------------------------------------------------------------


def _crosses_menu(x: int, y: int, rw: int, rh: int, w: int, h: int) -> bool:
    sx = w / _BASE_W
    sy = h / _BASE_H
    mx = round(_MENU_LEFT * sx)
    my0 = round(_MENU_RECT[1] * sy)
    my1 = round(_MENU_RECT[3] * sy)
    return x + rw > mx and y < my1 and y + rh > my0


def _put_blit(s: object, w: int, h: int, surf: pg.Surface, x: int, y: int) -> None:
    sw, sh = surf.get_width(), surf.get_height()
    if sw <= 0 or sh <= 0 or sw > w or sh > h:
        return
    x = max(0, min(w - sw, x))
    y = max(0, min(h - sh, y))
    if _crosses_menu(x, y, sw, sh, w, h):
        return
    s.blit(surf, (x, y))  # type: ignore[attr-defined]


def _put_fill(
    s: object, w: int, h: int, color: tuple[int, int, int], x: int, y: int, rw: int, rh: int
) -> None:
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w, x + rw), min(h, y + rh)
    if x1 <= x0 or y1 <= y0:
        return
    cw, ch = x1 - x0, y1 - y0
    if _crosses_menu(x0, y0, cw, ch, w, h):
        return
    s.fill(color, (x0, y0, cw, ch))  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# 绘制各动效
# ---------------------------------------------------------------------------


def _draw_lightning(
    s: object, w: int, h: int, t: float, sx: float, sy: float, ps: int, dx_far: int
) -> None:
    level = _lightning_level(t)
    if level <= 0:
        return
    lx = round(_LIGHTNING_ORIGIN[0] * sx) + dx_far
    ly = round(_LIGHTNING_ORIGIN[1] * sy)
    radius = 20 * ps
    glow = _glow(radius, (154, 144, 170), 38 if level >= 2 else 22)
    gy = round((_LIGHTNING_ORIGIN[1] - 54.0) * sy)
    _put_blit(s, w, h, glow, lx - radius, gy - radius)
    bolt = _lightning_sprite(ps, level)
    _put_blit(s, w, h, bolt, lx - 12 * ps, ly - 104 * ps)


def _draw_watchtower(
    s: object, w: int, h: int, t: float, sx: float, sy: float, ps: int, dx: int
) -> None:
    tx = round(_TOWER_PIVOT[0] * sx) + dx
    ty = round(_TOWER_PIVOT[1] * sy)
    beam, pivot = _tower_beam(ps, _watchtower_frame(t))
    _put_blit(s, w, h, beam, tx - pivot[0], ty - pivot[1])
    radius = 9 * ps
    glow = _glow(radius, (255, 198, 124), 30)
    _put_blit(s, w, h, glow, tx - radius, ty - radius)
    lens = _tower_lens(ps, _lens_bright(t))
    _put_blit(s, w, h, lens, tx - ps, ty - 2 * ps)


def _draw_steam(
    s: object, w: int, h: int, t: float, sx: float, sy: float, ps: int, dx: int
) -> None:
    for puff in _steam_puffs(t):
        sprite = _steam_puff(ps, puff.level, puff.variant)
        cx = round((_STEAM_ORIGIN[0] + puff.dx) * sx) + dx
        cy = round((_STEAM_ORIGIN[1] + puff.dy) * sy)
        _put_blit(
            s,
            w,
            h,
            sprite,
            cx - sprite.get_width() // 2,
            cy - sprite.get_height() // 2,
        )


def _draw_enemy(
    s: object, w: int, h: int, t: float, sx: float, sy: float, ps: int, dx: int
) -> None:
    state = _enemy_state(t)
    if state is None:
        return
    sprite = _enemy_sprite(ps, state.frame)
    sw, sh = sprite.get_width(), sprite.get_height()
    if sw > w or sh > h:
        return
    x_max = min(w - sw, round(_MENU_LEFT * sx) - 1 - sw)
    if x_max < 0:
        return
    x = max(0, min(x_max, round(state.x * sx) + dx))
    ground_y = round(_WALL_GROUND_Y * sy)
    y = ground_y - (sh - 1)
    _put_blit(s, w, h, sprite, x, y)


def _draw_hammer(
    s: object, w: int, h: int, t: float, sx: float, sy: float, ps: int, dx: int
) -> None:
    if _hammer_glint_visible(t):
        glint = _strike_glint(ps)
        gx = round(_ANVIL[0] * sx) + dx
        gy = round(_ANVIL[1] * sy)
        _put_blit(
            s,
            w,
            h,
            glint,
            gx - glint.get_width() // 2,
            gy - glint.get_height() // 2,
        )
    for spark in _hammer_particles(t):
        x = round((_ANVIL[0] + spark.dx) * sx) + dx
        y = round((_ANVIL[1] + spark.dy) * sy)
        _put_fill(s, w, h, _HAMMER_COLORS[spark.color], x, y, ps, ps)


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


def draw_skyline(s: object, seconds: float, px: float) -> None:
    """在主菜单天际线上叠加低对比度机械细节。

    参数
    ----
    s:
        pygame.Surface（或实现 get_width/get_height/blit/fill 的假对象）。
    seconds:
        主菜单累计秒数（TitleScreen._elapsed）；所有动效以 240 秒精确循环。
    px:
        与要塞层相同的水平视差像素（TitleScreen._parallax_x）。
    """
    if s is None:
        return
    try:
        w = int(s.get_width())  # type: ignore[attr-defined]
        h = int(s.get_height())  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return
    if w <= 0 or h <= 0:
        return
    t = _loop_time(seconds)
    parallax = _safe_number(px)
    sx = w / _BASE_W
    sy = h / _BASE_H
    ps = max(1, round(min(sx, sy)))
    dx = -round(parallax)
    dx_far = -round(parallax * 0.35)

    _draw_lightning(s, w, h, t, sx, sy, ps, dx_far)
    _draw_watchtower(s, w, h, t, sx, sy, ps, dx)
    _draw_steam(s, w, h, t, sx, sy, ps, dx)
    _draw_enemy(s, w, h, t, sx, sy, ps, dx)
    _draw_hammer(s, w, h, t, sx, sy, ps, dx)
