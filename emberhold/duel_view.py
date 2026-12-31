"""只读战报复盘：左右同步对比实战与备选方案。

组件只读取 ``Battle``、地形与战报帧，不修改任何战报/存档数据。实战栏直接使用
``battle.result``；备选栏只在首次遇到某个 ``Battle`` 对象时调用一次
``Field(board, terrain=terrain, modifier=get_modifier(battle.modifier)).simulate(
battle.decision.rival, True, battle.hp)`` 并按对象身份缓存。

所有绘制先落在 716×700 的局部图层，再一次性贴到画布 (16, 70) 处，保证不越界。
两栏共用同一个循环拍号，因此同一时刻的实战与备选始终对齐在同一拍。
"""

from __future__ import annotations

import math
import weakref

import pygame as pg

from .agent import describe, gates, tactics_tags
from .art import (
    COLORS,
    CYAN,
    GOLD,
    INK,
    MUTED,
    ORANGE,
    RED,
    TEAL,
    VIOLET,
    core,
    emblem,
    font,
    gate_direction,
    portal,
    rect,
    tower,
    txt,
)
from .config import normalize_order
from .modifiers import get_modifier
from .simulation import Field

# 与主画布左侧地图面板完全一致的矩形 (x, y, w, h)。
DUEL_RECT = (16, 70, 716, 700)
PANEL_W, PANEL_H = DUEL_RECT[2], DUEL_RECT[3]

# 与主循环一倍速回放保持一致：每 0.385 秒推进一拍。
TICK_SECONDS = 0.385

_MARGIN = 16
_GAP = 12
_COL_W = (PANEL_W - 2 * _MARGIN - _GAP) // 2
_CARD_TOP = 66
_CARD_H = 556
_CARD_BOTTOM = _CARD_TOP + _CARD_H
_MAP_AREA_W = 322
_MAP_AREA_H = 322
_MAP_TOP = 116
_LEGEND_Y = 645
_HINT_Y = 678

_BACKDROP = "#090f22"
_CARD_LEFT = "#141a33"
_CARD_RIGHT = "#0e1b35"
_CARD_EDGE = "#2b3a64"
_TILE_A = "#1a2644"
_TILE_B = "#1d2b4c"
_TILE_EDGE = "#25365a"
_ROCK_DARK = "#303c5b"
_ROCK_MID = "#465676"
_ROCK_LIGHT = "#7183a6"
_BAR_TRACK = "#1b2747"
_ROUTE_BACK = "#080d1e"
_KEY_FILL = "#111a34"
_KEY_EDGE = "#3b4b77"
_UNIT_COLORS = ("#ff9b6a", "#ff6b7b", VIOLET)
_HINT_TEXT = "再次按 V 返回战场"

# 以 Battle 的 id 为键，同时校验对象身份，避免 id 复用导致错配；弱引用自动清理。
_RIVAL_CACHE: dict[int, tuple[weakref.ReferenceType[object], object]] = {}
_UNWEAKABLE_CACHE: dict[int, tuple[object, object]] = {}
_UNWEAKABLE_LIMIT = 4


def _loop_ticks(actual_frames, rival_frames) -> int:
    """两栏共享的循环长度：取较长一侧的帧数，至少 1 拍。"""
    return max(1, len(actual_frames), len(rival_frames))


def _sync_tick(seconds, total_ticks: int) -> int:
    """将秒数换算为两栏共用的循环拍号；非法或负数时间从第 0 拍开始。"""
    try:
        elapsed = float(seconds)
    except (TypeError, ValueError):
        elapsed = 0.0
    if not math.isfinite(elapsed) or elapsed < 0.0:
        elapsed = 0.0
    # 加极小容差，避免刚好到达循环末尾时因浮点误差少算一拍。
    step = int(elapsed / TICK_SECONDS + 1e-9)
    return step % max(1, int(total_ticks))


def _rival_result(battle, terrain, modifier=None):
    """按 Battle 对象缓存备选推演；使用该波词条与同一地形、防线和血量。"""
    key = id(battle)
    cached = _RIVAL_CACHE.get(key)
    if cached is not None and cached[0]() is battle:
        return cached[1]
    fallback = _UNWEAKABLE_CACHE.get(key)
    if fallback is not None and fallback[0] is battle:
        return fallback[1]

    if modifier is None:
        modifier = get_modifier(getattr(battle, "modifier", "none"))
    field = Field(battle.board, terrain=terrain, modifier=modifier)
    result = field.simulate(battle.decision.rival, True, battle.hp)

    def _discard(ref, _key=key):
        current = _RIVAL_CACHE.get(_key)
        if current is not None and current[0] is ref:
            _RIVAL_CACHE.pop(_key, None)

    try:
        ref = weakref.ref(battle, _discard)
    except TypeError:
        if len(_UNWEAKABLE_CACHE) >= _UNWEAKABLE_LIMIT:
            _UNWEAKABLE_CACHE.pop(next(iter(_UNWEAKABLE_CACHE)))
        _UNWEAKABLE_CACHE[key] = (battle, result)
    else:
        _RIVAL_CACHE[key] = (ref, result)
    return result


def _unique_routes(team) -> tuple[tuple[tuple[int, int], ...], ...]:
    """按原始编队顺序提取去重后的真实进攻路径，不排序、不改写共享列表。"""
    seen: set[tuple[tuple[int, int], ...]] = set()
    routes: list[tuple[tuple[int, int], ...]] = []
    for raw in team:
        order = normalize_order(raw)
        if order.path and order.path not in seen:
            seen.add(order.path)
            routes.append(order.path)
    return tuple(routes)


def _kills_before(frames, tick: int) -> int:
    """统计第 tick 拍开始前已经击杀的敌军数。"""
    return sum(1 for frame in frames[:tick] for shot in frame.shots if shot[3])


def _leaks_before(frames, tick: int) -> int:
    """统计第 tick 拍开始前已经突破的敌军数。"""
    return sum(len(frame.events) for frame in frames[:tick])


def _snapshot(
    frames, result, tick: int, hp: int
) -> tuple[list[tuple[int, int, tuple[int, int], int]], int, int, int]:
    """返回某栏在第 tick 拍的状态：在场单位、累计损血、击杀数与突破数。"""
    if tick < len(frames):
        frame = frames[tick]
        units = [
            (idx, kind, cell, health)
            for idx, kind, cell, health in sorted(frame.before, key=lambda item: item[0])
        ]
        damage = frames[tick - 1].damage if tick > 0 else 0
        return units, min(damage, hp), _kills_before(frames, tick), _leaks_before(frames, tick)
    total_kills = sum(1 for frame in frames for shot in frame.shots if shot[3])
    return [], min(result.damage, hp), total_kills, result.leaks


class _Geometry:
    """单个缩略地图的像素几何，保持整数格长与居中留白。"""

    __slots__ = ("x", "y", "cell", "size")

    def __init__(self, area_x: int, area_y: int, size: int):
        self.cell = max(4, min(20, min(_MAP_AREA_W, _MAP_AREA_H) // max(1, size)))
        span = self.cell * size
        self.x = area_x + (_MAP_AREA_W - span) // 2
        self.y = area_y + (_MAP_AREA_H - span) // 2
        self.size = size

    @property
    def span(self) -> int:
        return self.cell * self.size

    def pixel(self, cell: tuple[int, int]) -> tuple[int, int]:
        return (
            self.x + cell[0] * self.cell + self.cell // 2,
            self.y + cell[1] * self.cell + self.cell // 2,
        )


def _lerp_rgb(a: str, b: str, t: float) -> tuple[int, int, int]:
    ac = pg.Color(a)
    bc = pg.Color(b)
    t = max(0.0, min(1.0, t))
    return (
        round(ac.r + (bc.r - ac.r) * t),
        round(ac.g + (bc.g - ac.g) * t),
        round(ac.b + (bc.b - ac.b) * t),
    )


def _draw_header(layer: pg.Surface, tick: int, total_ticks: int) -> None:
    emblem(layer, 28, 30, 10)
    txt(layer, "双案同步对比", 46, 30, 22, INK, True, "left", maxw=220)
    txt(
        layer,
        f"同步第 {tick + 1} / {total_ticks} 拍",
        PANEL_W - 24,
        30,
        14,
        "#dfe6fb",
        True,
        "right",
        maxw=240,
    )
    track = pg.Rect(24, 51, PANEL_W - 48, 4)
    rect(layer, _BAR_TRACK, track, 2)
    ratio = (tick + 1) / max(1, total_ticks)
    fill_w = max(2, round(track.width * ratio))
    for offset in range(0, fill_w, 12):
        seg_w = min(12, fill_w - offset)
        color = _lerp_rgb(GOLD, CYAN, offset / max(1, track.width - 1))
        rect(layer, color, (track.x + offset, track.y, seg_w, track.h), 2 if offset == 0 else 0)


def _draw_card(layer: pg.Surface, x: int, fill: str, accent: str) -> None:
    rect(layer, "#060a18", (x, _CARD_TOP + 4, _COL_W, _CARD_H), 12)
    rect(layer, fill, (x, _CARD_TOP, _COL_W, _CARD_H), 12)
    rect(layer, _CARD_EDGE, (x, _CARD_TOP, _COL_W, _CARD_H), 12, 1)
    rect(layer, accent, (x + 14, _CARD_TOP, _COL_W - 28, 3), 2)
    pg.draw.line(layer, _CARD_EDGE, (x + 14, 107), (x + _COL_W - 14, 107), 1)


def _draw_rock(layer: pg.Surface, cell: tuple[int, int], geom: _Geometry) -> None:
    cx, cy = geom.pixel(cell)
    half = max(3, geom.cell // 2 - 1)
    top = (cx, cy - half)
    right = (cx + half, cy - 1)
    low_right = (cx + half - 2, cy + half - 2)
    low_left = (cx - half + 2, cy + half - 2)
    left = (cx - half, cy - 1)
    pg.draw.polygon(layer, _ROCK_DARK, (top, right, low_right, low_left, left))
    pg.draw.polygon(layer, _ROCK_MID, (top, right, low_right, (cx, cy + 2)))
    pg.draw.lines(layer, _ROCK_LIGHT, False, (top, (cx + half - 2, cy - 2), low_right), 1)


def _draw_map_ground(
    layer: pg.Surface, terrain, geom: _Geometry, accent_rgb: tuple[int, int, int]
) -> None:
    span = geom.span
    frame = pg.Rect(geom.x - 5, geom.y - 5, span + 10, span + 10)
    rect(layer, "#060a18", frame, 8)
    rect(layer, "#30416c", frame, 8, 1)
    size = terrain.spec.size
    for gy in range(size):
        for gx in range(size):
            cell = (gx, gy)
            left = geom.x + gx * geom.cell
            top = geom.y + gy * geom.cell
            tile = pg.Rect(left, top, geom.cell - 1, geom.cell - 1)
            base = _TILE_A if (gx + gy) % 2 == 0 else _TILE_B
            if cell in terrain.core_zone:
                base = _lerp_rgb(base, accent_rgb, 0.10)
            rect(layer, base, tile, 3)
            rect(layer, _TILE_EDGE, tile, 3, 1)


def _draw_routes(layer: pg.Surface, routes, geom: _Geometry, accent: str) -> None:
    back_w = max(5, geom.cell // 4)
    line_w = max(2, geom.cell // 9)
    for path in routes:
        points = [geom.pixel(cell) for cell in path]
        if len(points) >= 2:
            pg.draw.lines(layer, _ROUTE_BACK, False, points, back_w)
            pg.draw.lines(layer, accent, False, points, line_w)
        for idx in range(1, len(path), 3):
            ax, ay = geom.pixel(path[idx - 1])
            bx, by = geom.pixel(path[idx])
            dx, dy = bx - ax, by - ay
            length = math.hypot(dx, dy)
            if length <= 0:
                continue
            ux, uy = dx / length, dy / length
            mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
            tip = round(geom.cell * 0.30)
            wing = round(geom.cell * 0.20)
            back = round(geom.cell * 0.12)
            pg.draw.polygon(
                layer,
                accent,
                (
                    (round(mx + ux * tip), round(my + uy * tip)),
                    (round(mx - ux * back - uy * wing), round(my - uy * back + ux * wing)),
                    (round(mx - ux * back + uy * wing), round(my - uy * back - ux * wing)),
                ),
            )


def _draw_gates_and_core(
    layer: pg.Surface, terrain, geom: _Geometry, hp_ratio: float, tick: int
) -> None:
    spec = terrain.spec
    gate_r = max(6, round(geom.cell * 0.40))
    for idx, gate in enumerate(spec.gates):
        gx, gy = geom.pixel(gate)
        portal(layer, gx, gy, idx, direction=gate_direction(gate, spec), r=gate_r)
    cx, cy = geom.pixel(spec.core)
    core(
        layer,
        cx,
        cy,
        r=max(7, round(geom.cell * 0.46)),
        hp_ratio=max(0.0, min(1.0, hp_ratio)),
        pulse=tick * 0.31,
    )


def _slot_offsets(count: int, spread: int) -> list[tuple[int, int]]:
    """同格多名单位用确定性环状微偏移展开，避免缩略图上完全重叠。"""
    if count <= 1:
        return [(0, 0)]
    if count == 2:
        return [(-spread, 0), (spread, 0)]
    offsets: list[tuple[int, int]] = []
    for idx in range(count):
        radius = spread if idx < 6 else max(1, spread - 1)
        angle = idx * 2.399963229728653
        offsets.append((round(math.cos(angle) * radius), round(math.sin(angle) * radius)))
    return offsets


def _draw_unit_marker(layer: pg.Surface, x: int, y: int, kind: int, radius: int) -> None:
    color = _UNIT_COLORS[kind] if 0 <= kind < len(_UNIT_COLORS) else INK
    if kind == 0:
        pg.draw.circle(layer, "#090d1c", (x, y), radius + 1)
        pg.draw.circle(layer, color, (x, y), radius)
        pg.draw.circle(layer, "#fff0d8", (x, y), max(1, radius - 2))
    elif kind == 1:
        box = pg.Rect(x - radius, y - radius, radius * 2, radius * 2)
        pg.draw.rect(layer, "#090d1c", box.inflate(2, 2), border_radius=2)
        pg.draw.rect(layer, color, box, border_radius=2)
        inner = max(2, radius + 1)
        pg.draw.rect(layer, "#3b1420", pg.Rect(x - inner // 2, y - inner // 2, inner, inner))
    else:
        pts = ((x, y - radius - 1), (x + radius + 1, y), (x, y + radius + 1), (x - radius - 1, y))
        pg.draw.polygon(layer, "#090d1c", pts)
        r2 = max(1, radius - 1)
        pg.draw.polygon(layer, color, ((x, y - r2), (x + r2, y), (x, y + r2), (x - r2, y)))
        pg.draw.circle(layer, "#f4efff", (x, y), max(1, radius - 3))


def _draw_units(layer: pg.Surface, units, geom: _Geometry) -> None:
    if not units:
        return
    grouped: dict[tuple[int, int], list[int]] = {}
    for _idx, kind, cell, _health in units:
        grouped.setdefault(cell, []).append(kind)
    radius = max(2, round(geom.cell * 0.19))
    spread = max(2, round(geom.cell * 0.18))
    for cell in sorted(grouped, key=lambda p: (p[1], p[0])):
        kinds = grouped[cell]
        cx, cy = geom.pixel(cell)
        for (ox, oy), kind in zip(_slot_offsets(len(kinds), spread), kinds):
            _draw_unit_marker(layer, cx + ox, cy + oy, kind, radius)


def _draw_map(
    layer: pg.Surface,
    terrain,
    board,
    routes,
    units,
    hp_ratio: float,
    tick: int,
    col_x: int,
    accent: str,
) -> None:
    accent_rgb = tuple(pg.Color(accent)[:3])
    geom = _Geometry(col_x + (_COL_W - _MAP_AREA_W) // 2, _MAP_TOP, terrain.spec.size)
    _draw_map_ground(layer, terrain, geom, accent_rgb)
    for rock in sorted(terrain.rocks):
        _draw_rock(layer, rock, geom)
    _draw_routes(layer, routes, geom, accent)
    _draw_gates_and_core(layer, terrain, geom, hp_ratio, tick)
    icon_r = max(6, round(geom.cell * 0.44))
    for cell in sorted(board, key=lambda p: (p[1], p[0])):
        cx, cy = geom.pixel(cell)
        kind = board[cell]
        tower(layer, cx, cy, kind, icon_r, phase=tick * 0.17)
    _draw_units(layer, units, geom)


def _loss_text(value: int) -> str:
    return f"-{value}" if value > 0 else "0"


def _draw_column_text(
    layer: pg.Surface,
    x: int,
    accent: str,
    title: str,
    subtitle: str,
    team,
    result,
    frames,
    tick: int,
    hp: int,
    hp_now: int,
    damage: int,
    kills: int,
    spec,
    modifier,
) -> None:
    txt(layer, title, x + 16, 87, 22, accent, True, "left", maxw=120)
    txt(layer, subtitle, x + _COL_W - 16, 89, 12, MUTED, False, "right", maxw=170)

    loss_label = f"损血 {_loss_text(damage)}"
    txt(layer, loss_label, x + 16, 455, 17, accent, True, "left", maxw=106)
    txt(layer, f"击杀 {kills}", x + 132, 455, 14, INK, True, "left", maxw=90)
    hp_color = RED if hp_now <= 0 else INK
    txt(
        layer,
        f"炉心 {hp_now}/{hp}",
        x + _COL_W - 16,
        456,
        13,
        hp_color,
        False,
        "right",
        maxw=110,
    )

    bar = pg.Rect(x + 16, 476, _COL_W - 32, 8)
    rect(layer, _BAR_TRACK, bar, 4)
    damage_ratio = min(1.0, max(0.0, damage / max(1, hp)))
    fill_w = round(bar.width * damage_ratio)
    if fill_w > 0:
        rect(layer, accent, (bar.x, bar.y, fill_w, bar.h), 4)
    rect(layer, _CARD_EDGE, bar, 4, 1)

    total_kills = sum(1 for frame in frames for shot in frame.shots if shot[3])
    final_line = (
        f"终局 损血 {_loss_text(result.damage)}  ·  击杀 {total_kills}  ·  突破 {result.leaks}"
    )
    txt(layer, final_line, x + 16, 501, 13, MUTED, False, "left", maxw=_COL_W - 32)

    txt(layer, f"编队  {describe(team)}", x + 16, 525, 14, INK, True, "left", maxw=_COL_W - 32)
    gate_text = gates(team, spec) or "未标入口"
    txt(
        layer,
        f"入口 {gate_text}  ·  词条 {modifier.name}",
        x + 16,
        548,
        12,
        "#b9c5e4",
        False,
        "left",
        maxw=_COL_W - 32,
    )
    tags = "、".join(tactics_tags(team, spec)) or "稳步推进"
    txt(layer, f"战术  {tags}", x + 16, 570, 12, "#9fafd2", False, "left", maxw=_COL_W - 32)


def _draw_legend(layer: pg.Surface) -> None:
    items = (
        ("scout", "斥候"),
        ("heavy", "重甲"),
        ("shadow", "幽影"),
        ("route", "真实路线"),
        ("tower", "塔位"),
        ("rock", "岩石"),
        ("gate", "入口"),
        ("core", "炉心"),
    )
    label_font = font(12, False)
    glyph_w = 16
    gap = 10
    widths = [(glyph_w, label_font.size(label)[0]) for _kind, label in items]
    total = sum(gw + 4 + lw for gw, lw in widths) + gap * (len(items) - 1)
    start = max(12, (PANEL_W - total) // 2)
    cursor = start
    for (kind, label), (gw, lw) in zip(items, widths):
        cx = cursor + gw // 2
        cy = _LEGEND_Y
        if kind == "scout":
            _draw_unit_marker(layer, cx, cy, 0, 4)
        elif kind == "heavy":
            _draw_unit_marker(layer, cx, cy, 1, 3)
        elif kind == "shadow":
            _draw_unit_marker(layer, cx, cy, 2, 4)
        elif kind == "route":
            pg.draw.line(layer, _ROUTE_BACK, (cx - 7, cy), (cx + 7, cy), 4)
            pg.draw.line(layer, GOLD, (cx - 6, cy), (cx + 5, cy), 2)
            pg.draw.polygon(layer, CYAN, ((cx + 8, cy), (cx + 3, cy - 3), (cx + 3, cy + 3)))
        elif kind == "tower":
            pg.draw.circle(layer, COLORS[0], (cx, cy), 4)
            pg.draw.circle(layer, "#111a32", (cx, cy), 2)
            pg.draw.line(layer, COLORS[0], (cx, cy), (cx + 5, cy - 4), 2)
        elif kind == "rock":
            pg.draw.polygon(
                layer, _ROCK_MID, ((cx, cy - 5), (cx + 5, cy), (cx, cy + 5), (cx - 5, cy))
            )
            pg.draw.line(layer, _ROCK_LIGHT, (cx, cy - 5), (cx + 3, cy - 1), 1)
        elif kind == "gate":
            pg.draw.polygon(layer, ORANGE, ((cx - 4, cy - 5), (cx + 6, cy), (cx - 4, cy + 5)))
            pg.draw.circle(layer, "#ffe3af", (cx - 2, cy), 1)
        else:
            pg.draw.circle(layer, "#10293b", (cx, cy), 5)
            pg.draw.circle(layer, TEAL, (cx, cy), 4, 1)
            pg.draw.circle(layer, "#fff3c4", (cx, cy), 1)
        cursor += gw + 4
        txt(layer, label, cursor, cy, 12, MUTED, False, "left", maxw=lw + 2)
        cursor += lw + gap


def _draw_hint(layer: pg.Surface) -> None:
    hint_font = font(15, True)
    pill_w = min(660, max(120, hint_font.size(_HINT_TEXT)[0] + 42))
    pill = pg.Rect((PANEL_W - pill_w) // 2, _HINT_Y - 15, pill_w, 30)
    rect(layer, _KEY_FILL, pill, 15)
    rect(layer, _KEY_EDGE, pill, 15, 1)
    pg.draw.circle(layer, GOLD, (pill.x + 14, pill.centery), 3)
    pg.draw.circle(layer, CYAN, (pill.right - 14, pill.centery), 3)
    txt(layer, _HINT_TEXT, PANEL_W // 2, _HINT_Y, 15, "#f7ead0", True, "center", maxw=pill_w - 40)


def draw_duel(surface: pg.Surface, battle, terrain, seconds) -> None:
    """在画布矩形 (16, 70, 716, 700) 内绘制只读的实战/备选同步对比视图。

    ``seconds`` 仅用于驱动两栏共用的循环拍号；本函数不读写存档、不修改传入对象。
    任何一栏先结束时就保持其终局状态，另一栏继续推进，循环在较长栏末拍后回到第 0 拍。
    """
    layer = pg.Surface((PANEL_W, PANEL_H), pg.SRCALPHA)
    layer.fill(_BACKDROP)
    rect(layer, _BACKDROP, (0, 0, PANEL_W, PANEL_H), 14)
    rect(layer, "#2b3760", (0, 0, PANEL_W, PANEL_H), 14, 1)

    actual_frames = battle.result.frames
    modifier = get_modifier(getattr(battle, "modifier", "none"))
    rival_result = _rival_result(battle, terrain, modifier)
    rival_frames = rival_result.frames
    total_ticks = _loop_ticks(actual_frames, rival_frames)
    tick = _sync_tick(seconds, total_ticks)
    _draw_header(layer, tick, total_ticks)

    spec = terrain.spec
    hp = max(1, int(battle.hp))
    columns = (
        (
            _MARGIN,
            GOLD,
            _CARD_LEFT,
            "实战",
            "真实战报回放",
            battle.decision.team,
            battle.result,
            actual_frames,
        ),
        (
            _MARGIN + _COL_W + _GAP,
            CYAN,
            _CARD_RIGHT,
            "备选",
            "同词条复演",
            battle.decision.rival,
            rival_result,
            rival_frames,
        ),
    )

    for col_x, accent, fill, title, subtitle, team, result, frames in columns:
        _draw_card(layer, col_x, fill, accent)
        units, damage, kills, _leaks = _snapshot(frames, result, tick, hp)
        hp_now = max(0, hp - damage)
        routes = _unique_routes(team)
        _draw_map(layer, terrain, battle.board, routes, units, hp_now / hp, tick, col_x, accent)
        _draw_column_text(
            layer,
            col_x,
            accent,
            title,
            subtitle,
            team,
            result,
            frames,
            tick,
            hp,
            hp_now,
            damage,
            kills,
            spec,
            modifier,
        )

    _draw_legend(layer)
    _draw_hint(layer)
    surface.blit(layer, (DUEL_RECT[0], DUEL_RECT[1]))
