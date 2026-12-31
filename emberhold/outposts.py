"""灰壁关隘与余烬中庭的极简像素前哨装饰层。

本模块只负责在底图之上补画静态/低频像素点缀，不参与规则、状态或存档：
- 灰壁关隘（pass）：装饰全部收在 672×672 槽位的 80px 城墙/护城河安全带内，
  并显式挖空棋盘、坐标标号区，因此不会遮住标号、单位、入口指示或炉心。
- 余烬中庭（citadel）：只使用既有岩石格，以及四门传送门箭头的尾角 6×6 小框；
  绘制结束前用允许区蒙版裁掉其余像素，护域、炉心与可建格保持原样。

所有时间动画都从 ``game._anim_phase`` 读取；缺失、非有限值或开启
``game.deck.reduced`` 时使用确定性的静态相位，不读取系统时钟、不写回状态。
"""

import math
from functools import lru_cache

import pygame as pg

from .layout import MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN

__all__ = ["draw_outposts"]

# 与铁灰/余烬底图协调的像素调色板。
_INK = "#0b0d15"
_IRON_DARK = "#1b1f2c"
_IRON = "#3c475b"
_IRON_HI = "#7d8a9f"
_STEEL = "#cbd5df"
_STEEL_HI = "#f0f4f7"
_WOOD_DARK = "#2a1c1a"
_WOOD = "#594030"
_WOOD_HI = "#8c6b49"
_GOLD = "#ffb347"
_GOLD_HI = "#ffe5a0"
_GOLD_DEEP = "#9b5526"
_BRONZE = "#b36a32"
_STONE_DARK = "#1b202d"
_STONE = "#364355"
_STONE_HI = "#66788f"
_TABARD = "#a93432"
_TABARD_HI = "#dc5642"
_SKIN = "#d7ac86"
_PINE_DARK = "#132624"
_PINE = "#21453b"
_PINE_HI = "#3c6a55"
_PINE_FROST = "#86a49b"
_CROW = "#090a12"
_CROW_HI = "#252a3d"
_CROW_EYE = "#ffcf6b"
_LEAF_COLORS = ("#b85d34", "#d98b43", "#8f4a32", "#e0aa55")

_PASS_GATES_FALLBACK = ((0, 2), (0, 8), (0, 13))
_CITADEL_STATUES = ((10, 4, "n"), (16, 10, "e"), (10, 16, "s"), (4, 10, "w"))
_CITADEL_CHAINS = (
    ((9, 4), False),
    ((11, 4), False),
    ((16, 9), True),
    ((16, 11), True),
    ((9, 16), False),
    ((11, 16), False),
    ((4, 9), True),
    ((4, 11), True),
)
_CITADEL_LEYLINE_ROCKS = frozenset(
    {
        (6, 6),
        (7, 6),
        (6, 7),
        (13, 6),
        (14, 6),
        (14, 7),
        (13, 14),
        (14, 13),
        (14, 14),
        (6, 13),
        (7, 14),
        (6, 14),
    }
)


def _get(obj, name: str, default=None):
    """安全读取属性；属性缺失或描述符抛错时退回默认值，不修改对象。"""
    if obj is None:
        return default
    try:
        return getattr(obj, name, default)
    except Exception:
        return default


def _phase(game) -> float:
    """读取动画相位（秒）；缺失、非数值或非有限值一律退回 0。"""
    raw = _get(game, "_anim_phase", 0.0)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def _reduced(game) -> bool:
    """读取减弱动态开关；缺失时按完整动态处理。"""
    deck = _get(game, "deck", None)
    flag = _get(deck, "reduced", None)
    if flag is None:
        flag = _get(game, "reduced", False)
    return bool(flag)


def _as_int(value, default=None):
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _metrics_geo(game, size_default: int | None = None):
    """返回 (槽位局部棋盘左上角x, y, 格长, 边长, 棋盘像素跨度)，缺失几何时返回 None。"""
    metrics = _get(game, "metrics", None)
    spec = _get(game, "spec", None)
    size = _as_int(_get(metrics, "size", None))
    if size is None:
        size = _as_int(_get(spec, "size", size_default))
    cell = _as_int(_get(metrics, "cell", None))
    mx = _as_int(_get(metrics, "x", None))
    my = _as_int(_get(metrics, "y", None))
    if size is None or size <= 0 or cell is None or cell < 8 or mx is None or my is None:
        return None
    bx = mx - MAP_SLOT_X
    by = my - MAP_SLOT_Y
    span = cell * size
    return bx, by, cell, size, span


def _collect_rocks(game, size: int) -> set[tuple[int, int]]:
    """读取既有岩石坐标；没有地形时回退到地图规格的固定岩石。"""
    terrain = _get(game, "terrain", None)
    spec = _get(game, "spec", None)
    raw = _get(terrain, "rocks", None)
    if raw is None:
        raw = _get(spec, "classic_rocks", ())
    try:
        entries = list(raw or ())
    except TypeError:
        return set()
    rocks: set[tuple[int, int]] = set()
    for entry in entries:
        if not isinstance(entry, (tuple, list)) or len(entry) != 2:
            continue
        gx = _as_int(entry[0])
        gy = _as_int(entry[1])
        if gx is not None and gy is not None and 0 <= gx < size and 0 <= gy < size:
            rocks.add((gx, gy))
    return rocks


def _gate_open(game) -> bool:
    """门闸状态：开波播放阶段升起，波末/战报/布防阶段关闭。"""
    if _get(game, "mode", None) != "play":
        return False
    battle = _get(game, "battle", None)
    result = _get(battle, "result", None)
    frames = _get(result, "frames", None)
    frame = _get(game, "frame", 0.0)
    try:
        if frames and float(frame) >= len(frames):
            return False
    except (TypeError, ValueError):
        pass
    return True


def _battle_survived(game) -> bool:
    battle = _get(game, "battle", None)
    result = _get(battle, "result", None)
    damage = _as_int(_get(result, "damage", None))
    hp = _as_int(_get(battle, "hp", None))
    if hp is None:
        hp = _as_int(_get(game, "hp", None))
    if hp is not None and damage is not None:
        return hp - damage > 0
    flag = _get(game, "held", None)
    if flag is not None:
        return bool(flag)
    if hp is not None:
        return hp > 0
    return damage == 0


def _wave_held(game) -> bool:
    """守住判定：战报阶段当前波次炉心仍存活即举武器；播放至最后一拍也同样生效。"""
    mode = _get(game, "mode", None)
    if mode == "report":
        return _battle_survived(game)
    if mode != "play" or not _battle_survived(game):
        return False
    battle = _get(game, "battle", None)
    result = _get(battle, "result", None)
    frames = _get(result, "frames", None)
    frame = _get(game, "frame", 0.0)
    try:
        return bool(frames) and float(frame) >= len(frames)
    except (TypeError, ValueError):
        return False


def _final_wave(game) -> bool:
    spec = _get(game, "spec", None)
    budget = _get(spec, "budget", None)
    try:
        total = len(budget)
    except TypeError:
        return False
    if total <= 0:
        return False
    index = _as_int(_get(game, "index", None))
    if index is None:
        index = _as_int(_get(game, "w", None))
    return index is not None and index >= total - 1


def _new_overlay() -> pg.Surface:
    return pg.Surface((MAP_SPAN, MAP_SPAN), pg.SRCALPHA)


def _fill(surface: pg.Surface, color, x: int, y: int, w: int, h: int) -> None:
    if w > 0 and h > 0:
        surface.fill(color, (int(x), int(y), int(w), int(h)))


# ---------------------------------------------------------------------------
# 灰壁关隘像素精灵
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _bell_sprite() -> pg.Surface:
    """城墙警戒钟：木梁、铜钟、钟舌与余烬纹。"""
    s = pg.Surface((28, 34), pg.SRCALPHA)
    _fill(s, _WOOD_DARK, 0, 3, 28, 4)
    _fill(s, _WOOD, 1, 4, 26, 2)
    _fill(s, _WOOD_HI, 2, 4, 24, 1)
    for x in (2, 23):
        _fill(s, _IRON_DARK, x, 0, 3, 6)
        _fill(s, _GOLD_DEEP, x + 1, 1, 1, 1)
    _fill(s, _INK, 13, 7, 2, 4)
    _fill(s, _GOLD, 13, 7, 1, 3)
    # 钟体轮廓。
    _fill(s, _INK, 10, 9, 8, 2)
    _fill(s, _INK, 8, 11, 12, 3)
    _fill(s, _INK, 7, 14, 14, 5)
    _fill(s, _INK, 5, 19, 18, 4)
    _fill(s, _INK, 3, 23, 22, 3)
    _fill(s, _BRONZE, 11, 10, 6, 2)
    _fill(s, _BRONZE, 9, 12, 10, 3)
    _fill(s, _BRONZE, 8, 15, 12, 5)
    _fill(s, _BRONZE, 6, 20, 16, 3)
    _fill(s, _GOLD_DEEP, 4, 23, 20, 2)
    _fill(s, _GOLD, 4, 23, 20, 1)
    _fill(s, _GOLD_HI, 9, 12, 2, 7)
    _fill(s, _GOLD, 8, 16, 1, 4)
    _fill(s, _GOLD_DEEP, 17, 14, 2, 8)
    _fill(s, _INK, 12, 17, 4, 4)
    _fill(s, _GOLD_HI, 13, 18, 2, 2)
    # 钟舌。
    _fill(s, _INK, 13, 26, 2, 3)
    _fill(s, _IRON, 13, 26, 1, 2)
    _fill(s, _INK, 12, 29, 4, 4)
    _fill(s, _GOLD, 13, 30, 2, 2)
    _fill(s, _GOLD_HI, 13, 30, 1, 1)
    return s


@lru_cache(maxsize=2)
def _crow_sprite(flip: bool = False) -> pg.Surface:
    """栖在钟梁/松梢的极简像素乌鸦。"""
    s = pg.Surface((8, 6), pg.SRCALPHA)
    _fill(s, _CROW, 0, 2, 2, 2)
    _fill(s, _CROW, 1, 1, 5, 4)
    _fill(s, _CROW, 5, 0, 3, 3)
    _fill(s, _CROW_HI, 2, 1, 3, 1)
    _fill(s, _GOLD_DEEP, 7, 2, 1, 1)
    _fill(s, _CROW_EYE, 6, 1, 1, 1)
    _fill(s, _CROW, 2, 4, 1, 2)
    return pg.transform.flip(s, True, False) if flip else s


@lru_cache(maxsize=2)
def _archer_sprite(raised: bool) -> pg.Surface:
    """面向棋盘内侧的城墙弓箭手；守住时把弓举过头顶。"""
    s = pg.Surface((16, 27), pg.SRCALPHA)
    # 腿与靴。
    _fill(s, _IRON_DARK, 5, 18, 2, 5)
    _fill(s, _IRON_DARK, 9, 18, 2, 5)
    _fill(s, _INK, 4, 23, 4, 3)
    _fill(s, _INK, 9, 23, 4, 3)
    # 躯干、罩袍与腰带。
    _fill(s, _INK, 4, 11, 8, 8)
    _fill(s, _IRON, 5, 11, 7, 7)
    _fill(s, _IRON_HI, 5, 11, 2, 6)
    _fill(s, _TABARD, 8, 12, 3, 6)
    _fill(s, _GOLD, 5, 16, 7, 1)
    # 头与盔。
    _fill(s, _INK, 5, 5, 7, 6)
    _fill(s, _SKIN, 7, 8, 4, 3)
    _fill(s, _IRON_HI, 6, 6, 6, 3)
    _fill(s, _STEEL, 7, 6, 3, 1)
    _fill(s, _TABARD_HI, 7, 3, 2, 3)
    _fill(s, _INK, 9, 9, 1, 1)
    # 箭袋。
    _fill(s, _INK, 11, 10, 4, 7)
    _fill(s, _WOOD, 12, 11, 2, 6)
    _fill(s, _STEEL, 12, 7, 1, 4)
    _fill(s, _STEEL_HI, 14, 8, 1, 3)
    if raised:
        # 双臂举弓：弓弧与弓弦越过头盔。
        _fill(s, _IRON, 3, 7, 2, 5)
        _fill(s, _IRON, 11, 7, 2, 5)
        _fill(s, _SKIN, 3, 6, 2, 2)
        _fill(s, _SKIN, 11, 6, 2, 2)
        _fill(s, _INK, 4, 0, 8, 1)
        _fill(s, _WOOD_HI, 4, 1, 8, 1)
        _fill(s, _WOOD, 2, 2, 1, 4)
        _fill(s, _WOOD, 13, 2, 1, 4)
        _fill(s, _STEEL, 2, 5, 1, 1)
        _fill(s, _STEEL_HI, 13, 5, 1, 1)
        _fill(s, _GOLD_HI, 8, 2, 1, 3)
        _fill(s, _GOLD, 7, 4, 3, 1)
    else:
        # 侧身持弓，弓弧贴近墙内侧。
        _fill(s, _IRON, 4, 13, 2, 2)
        _fill(s, _SKIN, 3, 14, 2, 2)
        _fill(s, _INK, 1, 8, 1, 3)
        _fill(s, _WOOD_HI, 1, 8, 1, 2)
        _fill(s, _WOOD, 0, 10, 1, 6)
        _fill(s, _WOOD_HI, 1, 16, 1, 2)
        _fill(s, _STEEL, 2, 17, 1, 1)
        _fill(s, _STEEL_HI, 2, 8, 1, 1)
        _fill(s, _STEEL, 2, 9, 1, 8)
    return s


@lru_cache(maxsize=1)
def _torch_bracket() -> pg.Surface:
    s = pg.Surface((8, 10), pg.SRCALPHA)
    _fill(s, _INK, 0, 2, 3, 8)
    _fill(s, _IRON, 1, 3, 1, 6)
    _fill(s, _GOLD_DEEP, 2, 0, 4, 2)
    _fill(s, _WOOD, 3, 2, 2, 5)
    _fill(s, _WOOD_HI, 3, 2, 1, 4)
    _fill(s, _INK, 2, 7, 4, 3)
    _fill(s, _BRONZE, 3, 7, 2, 2)
    _fill(s, _GOLD, 2, 8, 4, 1)
    return s


@lru_cache(maxsize=3)
def _torch_flame(frame: int) -> pg.Surface:
    s = pg.Surface((10, 10), pg.SRCALPHA)
    f = int(frame) % 3
    if f == 0:
        outer = ((4, 9), (1, 7), (2, 4), (4, 6), (5, 2), (6, 5), (8, 4), (8, 8), (6, 9))
        mid = ((4, 9), (3, 6), (5, 4), (6, 7), (7, 6), (6, 9))
        core = ((4, 9), (4, 6), (5, 5), (5, 9))
    elif f == 1:
        outer = ((4, 9), (2, 7), (1, 5), (4, 6), (4, 1), (6, 5), (8, 5), (8, 8), (5, 9))
        mid = ((4, 9), (3, 6), (4, 4), (6, 8), (7, 7), (6, 9))
        core = ((4, 9), (4, 5), (5, 5), (5, 9))
    else:
        outer = ((5, 9), (1, 6), (3, 5), (4, 3), (5, 6), (7, 2), (8, 6), (7, 9))
        mid = ((5, 9), (3, 7), (4, 5), (6, 5), (7, 7), (6, 9))
        core = ((4, 9), (4, 6), (5, 6), (5, 9))
    pg.draw.polygon(s, (238, 104, 44, 236), outer)
    pg.draw.polygon(s, (255, 173, 68, 244), mid)
    pg.draw.polygon(s, (255, 240, 184, 255), core)
    return s


@lru_cache(maxsize=32)
def _pine_sprite(height: int, variant: int) -> pg.Surface:
    """极简层叠松树，尺寸与像素数均受控。"""
    w = 16 if height >= 20 else 12
    s = pg.Surface((w, height), pg.SRCALPHA)
    cx = w // 2
    trunk_top = max(2, height - max(5, height // 4))
    _fill(s, _WOOD_DARK, cx - 1, trunk_top, 2, height - trunk_top)
    _fill(s, _WOOD, cx, trunk_top, 1, height - trunk_top)
    tiers = 4 if height >= 21 else 3
    for i in range(tiers):
        top = round(i * (height * 0.62) / tiers)
        bottom = min(trunk_top + 1, top + max(5, round(height * 0.26)))
        half = max(2, round((w * 0.42) * (i + 1) / tiers))
        if i == 0:
            half = max(2, w // 4)
        pg.draw.polygon(s, _PINE_DARK, ((cx, top), (cx - half, bottom), (cx + half, bottom)))
        if half >= 3:
            pg.draw.polygon(
                s,
                _PINE if (i + variant) % 2 == 0 else _PINE_DARK,
                ((cx, top + 1), (cx - half + 1, bottom - 1), (cx + half - 1, bottom - 1)),
            )
            _fill(
                s,
                _PINE if variant % 2 else _PINE_HI,
                cx - half + 1,
                bottom - 1,
                max(1, half - 1),
                1,
            )
            if (i + variant) % 3 == 0:
                _fill(s, _PINE_FROST, cx - 1, top + 1, 2, 1)
    return s


@lru_cache(maxsize=8)
def _crate_sprite(w: int, h: int, variant: int) -> pg.Surface:
    s = pg.Surface((w, h), pg.SRCALPHA)
    _fill(s, _INK, 0, 0, w, h)
    _fill(s, _WOOD_DARK, 1, 1, w - 2, h - 2)
    _fill(s, _WOOD, 2, 2, w - 4, h - 4)
    _fill(s, _WOOD_HI, 2, 2, w - 4, 1)
    _fill(s, _WOOD_DARK, 2, 2, 2, h - 4)
    _fill(s, _WOOD_DARK, w - 4, 2, 2, h - 4)
    if variant % 2:
        pg.draw.line(s, _WOOD_DARK, (3, 3), (w - 4, h - 4), 1)
        pg.draw.line(s, _WOOD_HI, (3, h - 4), (w - 4, 3), 1)
    else:
        _fill(s, _WOOD_DARK, 2, h // 2, w - 4, 1)
        pg.draw.line(s, _WOOD_HI, (4, 3), (w - 5, h - 4), 1)
    for x, y in ((2, 2), (w - 4, 2), (2, h - 4), (w - 4, h - 4)):
        _fill(s, _IRON, x, y, 2, 2)
        _fill(s, _GOLD, x, y, 1, 1)
    return s


@lru_cache(maxsize=1)
def _barrel_sprite() -> pg.Surface:
    s = pg.Surface((12, 15), pg.SRCALPHA)
    _fill(s, _INK, 1, 1, 10, 13)
    _fill(s, _INK, 2, 0, 8, 15)
    _fill(s, _WOOD, 2, 1, 8, 13)
    _fill(s, _WOOD_HI, 2, 2, 2, 10)
    _fill(s, _WOOD_DARK, 5, 1, 1, 13)
    _fill(s, _WOOD_DARK, 8, 1, 1, 13)
    _fill(s, _BRONZE, 2, 3, 8, 2)
    _fill(s, _GOLD_DEEP, 2, 3, 8, 1)
    _fill(s, _BRONZE, 2, 10, 8, 2)
    _fill(s, _GOLD_DEEP, 2, 10, 8, 1)
    _fill(s, _GOLD_HI, 3, 1, 2, 1)
    _fill(s, _WOOD, 3, 0, 6, 1)
    return s


@lru_cache(maxsize=1)
def _weapon_rack_sprite() -> pg.Surface:
    s = pg.Surface((44, 27), pg.SRCALPHA)
    # 木架。
    for x in (1, 40):
        _fill(s, _INK, x, 4, 3, 23)
        _fill(s, _WOOD, x + 1, 5, 1, 21)
    _fill(s, _INK, 0, 6, 44, 3)
    _fill(s, _WOOD, 2, 7, 40, 1)
    _fill(s, _INK, 2, 18, 40, 2)
    _fill(s, _WOOD, 3, 18, 38, 1)
    # 两杆长矛。
    for x0, x1 in ((8, 12), (17, 20)):
        pg.draw.line(s, _WOOD_HI, (x0, 25), (x1, 5), 1)
        _fill(s, _STEEL, x1 - 1, 2, 3, 3)
        _fill(s, _STEEL_HI, x1, 0, 1, 4)
        _fill(s, _TABARD_HI, x1 - 1, 5, 3, 2)
    # 长剑与鸢盾。
    _fill(s, _INK, 26, 4, 3, 15)
    _fill(s, _STEEL, 27, 4, 1, 13)
    _fill(s, _STEEL_HI, 27, 4, 1, 4)
    _fill(s, _GOLD, 24, 17, 7, 2)
    _fill(s, _WOOD, 26, 19, 3, 6)
    _fill(s, _GOLD_HI, 26, 24, 3, 1)
    pg.draw.ellipse(s, _INK, (32, 12, 10, 13))
    pg.draw.ellipse(s, _TABARD, (33, 13, 8, 11))
    _fill(s, _GOLD, 35, 16, 4, 1)
    _fill(s, _GOLD, 36, 15, 2, 5)
    _fill(s, _GOLD_HI, 35, 16, 2, 2)
    return s


@lru_cache(maxsize=2)
def _sentry_sprite(raised: bool) -> pg.Surface:
    """城墙下守军；守住时握剑高举。"""
    s = pg.Surface((14, 27), pg.SRCALPHA)
    _fill(s, _IRON_DARK, 4, 19, 2, 5)
    _fill(s, _IRON_DARK, 8, 19, 2, 5)
    _fill(s, _INK, 3, 23, 4, 3)
    _fill(s, _INK, 8, 23, 4, 3)
    _fill(s, _INK, 3, 10, 8, 9)
    _fill(s, _IRON, 4, 11, 7, 7)
    _fill(s, _IRON_HI, 4, 11, 2, 6)
    _fill(s, _TABARD, 7, 12, 3, 6)
    _fill(s, _GOLD, 4, 16, 7, 1)
    _fill(s, _INK, 5, 5, 7, 6)
    _fill(s, _SKIN, 7, 8, 4, 3)
    _fill(s, _IRON_HI, 6, 6, 6, 3)
    _fill(s, _TABARD_HI, 7, 2, 2, 4)
    _fill(s, _INK, 9, 9, 1, 1)
    # 盾。
    pg.draw.ellipse(s, _INK, (0, 12, 7, 9))
    pg.draw.ellipse(s, _TABARD, (1, 13, 5, 7))
    _fill(s, _GOLD, 1, 15, 5, 1)
    _fill(s, _GOLD_HI, 3, 14, 1, 3)
    if raised:
        # 右臂举起，剑身越过头盔。
        _fill(s, _IRON, 10, 9, 2, 5)
        _fill(s, _SKIN, 10, 7, 3, 3)
        _fill(s, _INK, 11, 0, 3, 9)
        _fill(s, _STEEL, 12, 1, 1, 7)
        _fill(s, _STEEL_HI, 12, 1, 1, 3)
        _fill(s, _GOLD, 10, 8, 5, 1)
        _fill(s, _WOOD, 12, 9, 2, 2)
    else:
        # 右手垂剑，剑尖向下。
        _fill(s, _IRON, 10, 13, 2, 3)
        _fill(s, _SKIN, 10, 15, 3, 2)
        _fill(s, _INK, 11, 17, 2, 9)
        _fill(s, _STEEL, 11, 18, 1, 7)
        _fill(s, _GOLD, 10, 17, 4, 1)
        _fill(s, _WOOD, 11, 22, 2, 3)
    return s


@lru_cache(maxsize=2)
def _portcullis_sprite(open_state: bool) -> pg.Surface:
    """24×32 门闸；升起时只在上缘露出下横梁与栅尖。"""
    closed = pg.Surface((24, 32), pg.SRCALPHA)
    _fill(closed, _IRON_DARK, 0, 1, 24, 3)
    _fill(closed, _IRON, 1, 2, 22, 1)
    for x in (1, 6, 11, 16, 21):
        _fill(closed, _INK, x, 3, 3, 28)
        _fill(closed, _IRON, x + 1, 4, 1, 26)
        _fill(closed, _IRON_HI, x + 1, 5, 1, 12)
        _fill(closed, _BRONZE, x, 29, 3, 2)
        _fill(closed, _STEEL_HI, x + 1, 31, 1, 1)
    for y in (9, 22):
        _fill(closed, _IRON_DARK, 0, y, 24, 3)
        _fill(closed, _IRON, 1, y + 1, 22, 1)
        for x in (2, 12, 21):
            _fill(closed, _GOLD_DEEP, x, y + 1, 2, 1)
            _fill(closed, _GOLD, x, y + 1, 1, 1)
    if not open_state:
        return closed
    raised = pg.Surface((24, 32), pg.SRCALPHA)
    raised.blit(closed, (0, -22))
    return raised


@lru_cache(maxsize=1)
def _wall_stove_sprite() -> pg.Surface:
    """右墙小炊炉/烟道，为炊烟提供落点。"""
    s = pg.Surface((20, 18), pg.SRCALPHA)
    _fill(s, _INK, 1, 5, 18, 13)
    _fill(s, _STONE_DARK, 2, 6, 16, 11)
    _fill(s, _STONE, 3, 7, 14, 8)
    _fill(s, _STONE_HI, 3, 7, 14, 1)
    _fill(s, _IRON_DARK, 8, 0, 5, 8)
    _fill(s, _IRON, 9, 1, 2, 6)
    _fill(s, _GOLD_DEEP, 7, 0, 7, 2)
    _fill(s, _GOLD, 8, 0, 5, 1)
    _fill(s, _INK, 5, 10, 10, 6)
    _fill(s, _GOLD_DEEP, 6, 11, 8, 3)
    _fill(s, _GOLD, 7, 12, 6, 1)
    _fill(s, (255, 238, 178, 255), 9, 12, 2, 2)
    for x in (3, 15):
        _fill(s, _GOLD_DEEP, x, 8, 2, 2)
    return s


def _draw_leaf_field(
    ov: pg.Surface, box: tuple[int, int, int, int], phase: float, seed: int, count: int
) -> None:
    x0, y0, w, h = box
    old = ov.get_clip()
    ov.set_clip(pg.Rect(x0, y0, w, h))
    try:
        for i in range(count):
            base_x = x0 + 3 + ((i * 37 + seed * 17) % max(1, w - 10))
            drift = math.sin(phase * 1.7 + i * 1.9 + seed * 0.7) * 3.0
            fall = (phase * 0.32 + i * 0.23 + seed * 0.13) % 1.0
            lx = round(base_x + drift)
            ly = y0 + 2 + round(fall * max(1, h - 7))
            color = _LEAF_COLORS[(i + seed) % len(_LEAF_COLORS)]
            _fill(ov, color, lx, ly, 2, 1)
            _fill(ov, color, lx + 2, ly - 1, 1, 1)
            _fill(ov, _WOOD_DARK, lx + 1, ly + 1, 1, 1)
    finally:
        ov.set_clip(old)


def _draw_smoke(ov: pg.Surface, cx: int, base_y: int, phase: float) -> None:
    """严格裁剪在右墙烟道区的四团像素炊烟。"""
    clip = pg.Rect(cx - 14, base_y - 42, 28, 40)
    old = ov.get_clip()
    ov.set_clip(clip)
    try:
        for i in range(4):
            t = (phase * 0.22 + i * 0.25) % 1.0
            wy = round(base_y - 4 - t * 30)
            wx = round(cx + math.sin(phase * 1.35 + i * 1.4) * 2.6 + math.sin(t * math.tau) * 2.0)
            alpha = int(156 * (1.0 - t * 0.72))
            radius = 2 if t < 0.55 else 1
            if alpha > 16 and clip.collidepoint(wx, wy):
                pg.draw.circle(ov, (196, 205, 217, alpha), (wx, wy), radius)
                pg.draw.circle(
                    ov,
                    (232, 237, 243, min(255, alpha + 18)),
                    (wx - 1, wy - 1),
                    max(1, radius - 1),
                )
    finally:
        ov.set_clip(old)


def _draw_pass(ov: pg.Surface, game, phase: float) -> None:
    geo = _metrics_geo(game, 16)
    if geo is None:
        return
    bx, by, cell, size, span = geo
    spec = _get(game, "spec", None)
    wall_x = bx + span + cell // 2
    wall_bottom = by + span + cell

    # 1) 右墙：警戒钟（钟梁上栖一只乌鸦）与两名持火把的弓箭手。
    bell_top = by + 70
    ov.blit(_bell_sprite(), (wall_x - 14, bell_top))
    ov.blit(_crow_sprite(False), (wall_x - 1, bell_top - 4))
    held = _wave_held(game)
    archer_x = wall_x - 11
    torch_x = wall_x + 5
    for i, base_y in enumerate((by + 170, by + 286)):
        ov.blit(_archer_sprite(held), (archer_x, base_y - 26))
        ov.blit(_torch_bracket(), (torch_x, base_y - 15))
        frame = int(phase * 7.0 + i * 2) % 3
        ov.blit(_torch_flame(frame), (torch_x - 1, base_y - 25))

    # 2) 右墙炊炉与上升炊烟。
    stove_y = by + 392
    ov.blit(_wall_stove_sprite(), (wall_x - 10, stove_y))
    _draw_smoke(ov, wall_x, stove_y, phase)

    # 3) 底墙：松树、箱桶武器架、守军与落叶。
    base_y = wall_bottom - 4
    pines = (
        (bx + 22, 23, 0),
        (bx + 44, 16, 1),
        (bx + span - 68, 21, 2),
        (bx + span - 44, 15, 3),
    )
    for cx, height, variant in pines:
        sprite = _pine_sprite(height, variant)
        ov.blit(sprite, (cx - sprite.get_width() // 2, base_y - height))
    # 右侧松梢上的第二只乌鸦。
    ov.blit(_crow_sprite(True), (bx + span - 70, base_y - 21 - 5))
    # 军需：叠箱、木桶与武器架。
    depot_x = bx + span // 2 - 84
    ov.blit(_crate_sprite(18, 16, 0), (depot_x, base_y - 16))
    ov.blit(_crate_sprite(13, 11, 1), (depot_x + 4, base_y - 27))
    ov.blit(_barrel_sprite(), (depot_x + 22, base_y - 15))
    ov.blit(_barrel_sprite(), (depot_x + 35, base_y - 14))
    ov.blit(_weapon_rack_sprite(), (depot_x + 51, base_y - 26))
    # 持剑守军（守住时举剑）。
    ov.blit(_sentry_sprite(held), (depot_x + 102, base_y - 26))
    # 落叶只在两丛松树周围的底墙带内飘落。
    _draw_leaf_field(ov, (bx + 8, by + span + 4, 54, 25), phase, 1, 4)
    _draw_leaf_field(ov, (bx + span - 90, by + span + 4, 66, 25), phase, 2, 5)

    # 4) 左门门闸：开波升起、波末/布防/战报关闭，严格落在入口引桥外端。
    open_state = _gate_open(game)
    gates = _get(spec, "gates", _PASS_GATES_FALLBACK) or _PASS_GATES_FALLBACK
    try:
        gate_iter = list(gates)
    except TypeError:
        gate_iter = []
    for gate in gate_iter:
        if not isinstance(gate, (tuple, list)) or len(gate) != 2:
            continue
        gx = _as_int(gate[0])
        gy = _as_int(gate[1])
        if gx != 0 or gy is None or not (0 < gy < size):
            continue
        opening_x = 4
        opening_w = min(24, cell, bx - 34 - opening_x)
        opening_y = by + gy * cell + cell // 2 - cell // 2
        if opening_w < 4 or opening_y < 0 or opening_y + cell > MAP_SPAN:
            continue
        sprite = _portcullis_sprite(open_state)
        ov.blit(sprite, (opening_x, opening_y), pg.Rect(0, 0, opening_w, min(32, cell)))

    # 5) 硬性挖空棋盘与坐标标号区域：单位、入口指示、炉心与标号零改动。
    if 0 <= bx and 0 <= by and bx + span <= MAP_SPAN and by + span <= MAP_SPAN:
        ov.fill((0, 0, 0, 0), (bx, by, span, span))
    half = cell // 2
    for idx in range(size):
        col_cx = bx + half + cell * idx
        row_cy = by + half + cell * idx
        ov.fill((0, 0, 0, 0), (col_cx - 12, by - 23, 24, 21))
        ov.fill((0, 0, 0, 0), (bx - 34, row_cy - 11, 34, 22))


# ---------------------------------------------------------------------------
# 余烬中庭像素精灵
# ---------------------------------------------------------------------------


@lru_cache(maxsize=4)
def _guardian_sprite(facing: str) -> pg.Surface:
    """四方守护石像：北/南为正面，东/西为侧身，均朝炉心方向。"""
    s = pg.Surface((24, 28), pg.SRCALPHA)
    side = facing in ("e", "w")
    mirror = facing in ("e", "s")
    # 石座。
    _fill(s, _INK, 2, 24, 20, 3)
    _fill(s, _STONE_DARK, 3, 23, 18, 3)
    _fill(s, _STONE_HI, 4, 23, 16, 1)
    _fill(s, _STONE, 5, 22, 14, 1)
    _fill(s, _GOLD_DEEP, 9, 24, 6, 2)
    _fill(s, _GOLD, 10, 24, 4, 1)
    # 躯干与石袍。
    _fill(s, _INK, 5, 10, 14, 13)
    _fill(s, _STONE, 6, 11, 12, 11)
    _fill(s, _STONE_HI, 6, 11, 3, 9)
    _fill(s, _STONE_DARK, 14, 13, 4, 9)
    _fill(s, _STONE_HI, 7, 15, 1, 6)
    _fill(s, _GOLD_DEEP, 9, 18, 6, 2)
    _fill(s, _GOLD, 10, 18, 4, 1)
    # 头盔。
    _fill(s, _INK, 7, 3, 10, 8)
    _fill(s, _STONE_HI, 8, 4, 8, 6)
    _fill(s, _STONE, 8, 8, 8, 2)
    _fill(s, _STONE_DARK, 10, 7, 4, 3)
    _fill(s, _GOLD, 11, 7, 2, 1)
    _fill(s, _GOLD_HI, 11, 7, 1, 1)
    _fill(s, _STONE_HI, 11, 1, 2, 3)
    if side:
        # 侧身：前伸持矛，背盾。
        _fill(s, _INK, 17, 1, 3, 23)
        _fill(s, _WOOD, 18, 3, 1, 20)
        _fill(s, _STEEL, 17, 0, 3, 3)
        _fill(s, _STEEL_HI, 18, 0, 1, 3)
        _fill(s, _STONE_HI, 15, 11, 3, 3)
        _fill(s, _INK, 2, 12, 5, 9)
        _fill(s, _STONE, 3, 13, 3, 7)
        _fill(s, _GOLD_DEEP, 4, 15, 2, 2)
    else:
        # 正面：左手盾、右手长矛。
        _fill(s, _INK, 19, 2, 3, 22)
        _fill(s, _WOOD, 20, 4, 1, 19)
        _fill(s, _STEEL, 19, 1, 3, 3)
        _fill(s, _STEEL_HI, 20, 1, 1, 3)
        _fill(s, _STONE_HI, 14, 11, 4, 3)
        pg.draw.ellipse(s, _INK, (1, 11, 8, 11))
        pg.draw.ellipse(s, _STONE, (2, 12, 6, 9))
        _fill(s, _STONE_HI, 3, 12, 2, 5)
        _fill(s, _GOLD_DEEP, 4, 15, 3, 2)
        _fill(s, _GOLD, 5, 16, 1, 1)
    return pg.transform.flip(s, True, False) if mirror else s


def _draw_chain(ov: pg.Surface, rect: tuple[int, int, int, int], vertical: bool) -> None:
    """在单块岩石格内绘制铁链环节，严格裁剪到该格。"""
    x0, y0, cell, _ = rect
    old = ov.get_clip()
    ov.set_clip(pg.Rect(x0, y0, cell, cell))
    try:
        if not vertical:
            cy = y0 + cell // 2 + 2
            for k in range(5):
                lx = x0 + 1 + k * 6
                if k % 2 == 0:
                    _fill(ov, _INK, lx, cy - 2, 5, 4)
                    _fill(ov, _IRON, lx + 1, cy - 1, 3, 2)
                    _fill(ov, _IRON_HI, lx + 1, cy - 1, 3, 1)
                    _fill(ov, _GOLD_DEEP, lx + 2, cy, 1, 1)
                else:
                    _fill(ov, _INK, lx + 1, cy - 3, 3, 6)
                    _fill(ov, _IRON, lx + 2, cy - 2, 1, 4)
                    _fill(ov, _IRON_HI, lx + 2, cy - 2, 1, 2)
        else:
            cx = x0 + cell // 2 + 2
            for k in range(5):
                ly = y0 + 1 + k * 6
                if k % 2 == 0:
                    _fill(ov, _INK, cx - 3, ly + 1, 6, 3)
                    _fill(ov, _IRON, cx - 2, ly + 2, 4, 1)
                    _fill(ov, _IRON_HI, cx - 2, ly + 2, 2, 1)
                else:
                    _fill(ov, _INK, cx - 2, ly, 4, 5)
                    _fill(ov, _IRON, cx - 1, ly + 1, 2, 3)
                    _fill(ov, _IRON_HI, cx - 1, ly + 1, 2, 1)
    finally:
        ov.set_clip(old)


def _rot_pt(q: int, x: int, y: int) -> tuple[int, int]:
    if q == 1:
        return 31 - y, x
    if q == 2:
        return 31 - x, 31 - y
    if q == 3:
        return y, 31 - x
    return x, y


def _draw_leyline(
    ov: pg.Surface,
    rect: tuple[int, int, int, int],
    quadrant: int,
    lit: bool,
    phase: float,
    seed: int,
) -> None:
    """岩石格内的地脉纹路；终波时由暗槽转为暖金高亮，始终裁剪在岩格内。"""
    x0, y0, cell, _ = rect
    old = ov.get_clip()
    ov.set_clip(pg.Rect(x0, y0, cell, cell))
    try:
        shift_y = (seed % 3) - 1
        base_chains = (
            ((3, 8), (9, 13), (15, 10), (21, 18), (28, 16)),
            ((9, 13), (7, 21), (12, 25)),
            ((21, 18), (24, 24)),
            ((15, 10), (15, 4), (18, 2)),
        )
        main_pts: list[tuple[int, int]] = []
        chains: list[list[tuple[int, int]]] = []
        for ci, chain in enumerate(base_chains):
            pts = []
            for px, py in chain:
                px = max(2, min(29, px + (seed % 2) * 1))
                py = max(2, min(29, py + (shift_y if ci else 0)))
                rx, ry = _rot_pt(quadrant, px, py)
                pts.append((x0 + max(1, min(cell - 2, rx)), y0 + max(1, min(cell - 2, ry))))
            chains.append(pts)
            if ci == 0:
                main_pts = pts
        if lit:
            pulse = 0.5 + 0.5 * math.sin(phase * 2.5 + seed * 0.83)
            glow = int(42 + 30 * pulse)
            _fill(ov, (255, 116, 52, 18 + glow // 4), x0 + 1, y0 + 1, cell - 2, cell - 2)
            for pts in chains:
                pg.draw.lines(ov, (255, 118, 50, glow), False, pts, 5)
                pg.draw.lines(ov, (255, 181, 78, 190), False, pts, 2)
                pg.draw.lines(ov, (255, 242, 190, 245), False, pts, 1)
            for px, py in main_pts[1:4]:
                _fill(ov, _GOLD_HI, px - 1, py - 1, 2, 2)
        else:
            for pts in chains:
                pg.draw.lines(ov, (22, 16, 24, 205), False, pts, 2)
                pg.draw.lines(ov, (78, 44, 42, 150), False, pts, 1)
    finally:
        ov.set_clip(old)


def _gate_inward(gate: tuple[int, int], size: int, core_cell) -> str:
    gx, gy = gate
    if gy == 0:
        return "down"
    if gy == size - 1:
        return "up"
    if gx == 0:
        return "right"
    if gx == size - 1:
        return "left"
    if isinstance(core_cell, (tuple, list)) and len(core_cell) == 2:
        dx = _as_int(core_cell[0], 0) - gx
        dy = _as_int(core_cell[1], 0) - gy
        if abs(dx) >= abs(dy):
            return "right" if dx >= 0 else "left"
        return "down" if dy >= 0 else "up"
    return "down"


def _portal_anchor_boxes(cell_rect: tuple[int, int, int, int], direction: str):
    """传送门箭头尾部两侧的 6×6 空白角框，避开箭头本体。"""
    x0, y0, cell, _ = cell_rect
    if direction == "down":
        return ((x0 + 1, y0 + cell - 8), (x0 + cell - 7, y0 + cell - 8))
    if direction == "up":
        return ((x0 + 1, y0 + 1), (x0 + cell - 7, y0 + 1))
    if direction == "right":
        return ((x0 + 1, y0 + 1), (x0 + 1, y0 + cell - 7))
    return ((x0 + cell - 7, y0 + 1), (x0 + cell - 7, y0 + cell - 7))


@lru_cache(maxsize=4)
def _portal_rune_sprite(level: int) -> pg.Surface:
    s = pg.Surface((6, 6), pg.SRCALPHA)
    level = max(0, min(2, int(level)))
    if level >= 2:
        hi, arm = _GOLD_HI, (255, 226, 164, 255)
    elif level == 1:
        hi, arm = _GOLD, (255, 196, 112, 255)
    else:
        hi, arm = (176, 104, 54, 255), _GOLD_DEEP
    _fill(s, hi, 2, 2, 2, 2)
    _fill(s, arm, 1, 3, 1, 1)
    _fill(s, arm, 4, 3, 1, 1)
    _fill(s, arm, 3, 1, 1, 1)
    _fill(s, arm, 3, 4, 1, 1)
    if level >= 2:
        _fill(s, _STEEL_HI, 2, 2, 1, 1)
    elif level == 1:
        _fill(s, _GOLD_HI, 2, 2, 1, 1)
    _fill(s, (20, 15, 25, 180), 0, 5, 2, 1)
    _fill(s, (20, 15, 25, 180), 4, 5, 2, 1)
    return s


@lru_cache(maxsize=8)
def _citadel_mask(
    bx: int,
    by: int,
    cell: int,
    rocks: tuple[tuple[int, int], ...],
    boxes: tuple[tuple[int, int, int, int], ...],
) -> pg.Surface:
    mask = pg.Surface((MAP_SPAN, MAP_SPAN), pg.SRCALPHA)
    mask.fill((0, 0, 0, 0))
    for gx, gy in rocks:
        rect = pg.Rect(bx + gx * cell, by + gy * cell, cell, cell).clip(
            pg.Rect(0, 0, MAP_SPAN, MAP_SPAN)
        )
        if rect.w > 0 and rect.h > 0:
            mask.fill((255, 255, 255, 255), rect)
    for rx, ry, rw, rh in boxes:
        rect = pg.Rect(rx, ry, rw, rh).clip(pg.Rect(0, 0, MAP_SPAN, MAP_SPAN))
        if rect.w > 0 and rect.h > 0:
            mask.fill((255, 255, 255, 255), rect)
    return mask


def _draw_citadel(ov: pg.Surface, game, phase: float) -> None:
    geo = _metrics_geo(game, 21)
    if geo is None:
        return
    bx, by, cell, size, span = geo
    spec = _get(game, "spec", None)
    rocks = _collect_rocks(game, size)
    final = _final_wave(game)

    # 1) 四根方位岩梁上的铁链与四方守护雕像。
    for (gx, gy), vertical in _CITADEL_CHAINS:
        if (gx, gy) not in rocks:
            continue
        x0 = bx + gx * cell
        y0 = by + gy * cell
        if 0 <= x0 and 0 <= y0 and x0 + cell <= MAP_SPAN and y0 + cell <= MAP_SPAN:
            _draw_chain(ov, (x0, y0, cell, cell), vertical)
    for gx, gy, facing in _CITADEL_STATUES:
        if (gx, gy) not in rocks:
            continue
        x0 = bx + gx * cell
        y0 = by + gy * cell
        sprite = _guardian_sprite(facing)
        dest = (x0 + (cell - sprite.get_width()) // 2, y0 + (cell - sprite.get_height()) // 2)
        ov.blit(sprite, dest)

    # 2) 内环岩石地脉：终波前只留暗槽，终波时亮起并随相位呼吸。
    core_cell = _get(spec, "core", (10, 10))
    cx_cell = _as_int(core_cell[0], 10) if isinstance(core_cell, (tuple, list)) else 10
    cy_cell = _as_int(core_cell[1], 10) if isinstance(core_cell, (tuple, list)) else 10
    for gx, gy in sorted(_CITADEL_LEYLINE_ROCKS):
        if (gx, gy) not in rocks:
            continue
        x0 = bx + gx * cell
        y0 = by + gy * cell
        if not (0 <= x0 and 0 <= y0 and x0 + cell <= MAP_SPAN and y0 + cell <= MAP_SPAN):
            continue
        quadrant = (
            0
            if gx < cx_cell and gy < cy_cell
            else 1
            if gx > cx_cell and gy < cy_cell
            else 2
            if gx > cx_cell and gy > cy_cell
            else 3
        )
        _draw_leyline(
            ov,
            (x0, y0, cell, cell),
            quadrant,
            final,
            phase,
            gx * 7 + gy * 11,
        )

    # 3) 传送门增强：只在箭头尾角的 6×6 空白框内加金橙符钉，绝不覆盖箭头中心。
    gates = _get(spec, "gates", ()) or ()
    try:
        gate_iter = list(gates)
    except TypeError:
        gate_iter = []
    all_boxes: list[tuple[int, int, int, int]] = []
    for gi, gate in enumerate(gate_iter):
        if not isinstance(gate, (tuple, list)) or len(gate) != 2:
            continue
        gx = _as_int(gate[0])
        gy = _as_int(gate[1])
        if gx is None or gy is None or not (0 <= gx < size and 0 <= gy < size):
            continue
        x0 = bx + gx * cell
        y0 = by + gy * cell
        if not (0 <= x0 and 0 <= y0 and x0 + cell <= MAP_SPAN and y0 + cell <= MAP_SPAN):
            continue
        direction = _gate_inward((gx, gy), size, core_cell)
        boxes = _portal_anchor_boxes((x0, y0, cell, cell), direction)
        for box_x, box_y in boxes:
            box = pg.Rect(box_x, box_y, 6, 6).clip(pg.Rect(0, 0, MAP_SPAN, MAP_SPAN))
            all_boxes.append((box.x, box.y, box.w, box.h))
            pulse = 0.5 + 0.5 * math.sin(phase * 2.8 + gi * 1.3)
            level = 0 if pulse < 0.34 else 1 if pulse < 0.68 else 2
            ov.blit(_portal_rune_sprite(level), (box.x, box.y))

    # 4) 允许区蒙版：仅保留既有岩格与四门尾角符钉框。
    rock_key = tuple(sorted(rocks))
    box_key = tuple(sorted(set(all_boxes)))
    mask = _citadel_mask(bx, by, cell, rock_key, box_key)
    ov.blit(mask, (0, 0), special_flags=pg.BLEND_RGBA_MULT)


def draw_outposts(game) -> None:
    """在 ``scenery.draw_scene`` 末尾叠加灰壁边城/余烬中庭的极简前哨装饰。

    输入为带 ``s``、``metrics``、``spec`` 的对局对象；只读取公开状态与显示时钟，
    不修改任何字段、裁剪区或规则数据。未知地图、缺失画布或几何异常时安全跳过。
    """
    spec = _get(game, "spec", None)
    key = _get(spec, "key", None)
    if key not in ("pass", "citadel"):
        return
    surface = _get(game, "s", None)
    metrics = _get(game, "metrics", None)
    if surface is None or metrics is None or not hasattr(surface, "blit"):
        return
    phase = 0.0 if _reduced(game) else _phase(game)
    overlay = _new_overlay()
    if key == "pass":
        _draw_pass(overlay, game, phase)
    else:
        _draw_citadel(overlay, game, phase)
    surface.blit(overlay, (MAP_SLOT_X, MAP_SLOT_Y))
