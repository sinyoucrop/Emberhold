"""余烬要塞战场环境动态层（emberhold.patrol）的无头回归测试。

测试仅使用简易假对象（FakeGame / FakeMetrics / 假地形），不导入 game.py，
覆盖 pass 与 citadel 两套地图的全部动态细节及不遮挡、不改地形等硬约束。
"""

import os
import unittest
from types import SimpleNamespace
from typing import NamedTuple

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame as pg

from emberhold.layout import MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN
from emberhold.patrol import draw_patrol

BASE = (10, 12, 18)
CANVAS_W = 800
CANVAS_H = 800
SLOT = (MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN, MAP_SPAN)

# 与像素卫兵/建筑/符文绘制一致的识别色（不透明覆盖层会原样落到底图）。
SKIN = (230, 180, 142)
WINDOW = (255, 210, 122)
BANNER_RED = ((172, 50, 48), (220, 82, 64))
BANNER_GOLD = (255, 179, 71)


class FakeMetrics(NamedTuple):
    size: int
    x: int
    y: int
    cell: int


def _rotate_quadrants(size: int, seeds: tuple[tuple[int, int], ...]) -> frozenset[tuple[int, int]]:
    cells: set[tuple[int, int]] = set()
    last = size - 1
    for x, y in seeds:
        cx, cy = x, y
        for _ in range(4):
            cells.add((cx, cy))
            cx, cy = last - cy, cx
    return frozenset(cells)


CITADEL_ROCKS = _rotate_quadrants(
    21,
    (
        (9, 4),
        (10, 4),
        (11, 4),
        (6, 6),
        (7, 6),
        (6, 7),
        (2, 3),
        (3, 3),
        (3, 4),
        (5, 2),
        (6, 2),
        (2, 6),
    ),
)
PASS_GATES = ((0, 2), (0, 8), (0, 13))
CITADEL_GATES = ((10, 0), (20, 10), (10, 20), (0, 10))


class FakeGame:
    """只提供 draw_patrol 约定读取字段的轻量假对象。"""

    def __init__(self, key: str, phase: float = 0.0, rocks=None, with_terrain: bool = True):
        self.s = pg.Surface((CANVAS_W, CANVAS_H))
        self.s.fill(BASE)
        self._anim_phase = phase
        if key == "pass":
            self.spec = SimpleNamespace(
                key="pass",
                size=16,
                core=(15, 8),
                gates=PASS_GATES,
                classic_rocks=frozenset(),
            )
            self.metrics = FakeMetrics(16, MAP_SLOT_X + 80, MAP_SLOT_Y + 80, 32)
        elif key == "citadel":
            rock_set = CITADEL_ROCKS if rocks is None else frozenset(rocks)
            self.spec = SimpleNamespace(
                key="citadel",
                size=21,
                core=(10, 10),
                gates=CITADEL_GATES,
                classic_rocks=rock_set,
            )
            self.metrics = FakeMetrics(21, MAP_SLOT_X, MAP_SLOT_Y, 32)
            if with_terrain:
                self.terrain = SimpleNamespace(rocks=rock_set)
        else:
            self.spec = SimpleNamespace(
                key=key,
                size=16,
                core=(15, 8),
                gates=PASS_GATES,
                classic_rocks=frozenset(),
            )
            self.metrics = FakeMetrics(16, MAP_SLOT_X + 80, MAP_SLOT_Y + 80, 32)


def _bytes(surface: pg.Surface) -> bytes:
    return pg.image.tobytes(surface, "RGB")


def _render(key: str, phase: float = 0.0, **kwargs) -> tuple[FakeGame, bytes, bytes]:
    game = FakeGame(key, phase, **kwargs)
    before = _bytes(game.s)
    draw_patrol(game)
    return game, before, _bytes(game.s)


def _diff_points(
    a: bytes, b: bytes, w: int, rect: tuple[int, int, int, int]
) -> list[tuple[int, int]]:
    x0, y0, rw, rh = rect
    out: list[tuple[int, int]] = []
    for y in range(y0, y0 + rh):
        start = (y * w + x0) * 3
        end = (y * w + x0 + rw) * 3
        if a[start:end] == b[start:end]:
            continue
        for x in range(x0, x0 + rw):
            i = (y * w + x) * 3
            if a[i : i + 3] != b[i : i + 3]:
                out.append((x, y))
    return out


def _rect_unchanged(a: bytes, b: bytes, w: int, rect: tuple[int, int, int, int]) -> bool:
    x0, y0, rw, rh = rect
    for y in range(y0, y0 + rh):
        start = (y * w + x0) * 3
        end = (y * w + x0 + rw) * 3
        if a[start:end] != b[start:end]:
            return False
    return True


def _count_where(buf: bytes, w: int, rect: tuple[int, int, int, int], pred) -> int:
    x0, y0, rw, rh = rect
    count = 0
    for y in range(y0, y0 + rh):
        for x in range(x0, x0 + rw):
            i = (y * w + x) * 3
            if pred(buf[i], buf[i + 1], buf[i + 2]):
                count += 1
    return count


def _count_where_in_rects(buf: bytes, w: int, rects, pred) -> int:
    return sum(_count_where(buf, w, rect, pred) for rect in rects)


def _exact_count(buf: bytes, w: int, rect: tuple[int, int, int, int], rgb) -> int:
    return _count_where(buf, w, rect, lambda r, g, b: (r, g, b) == rgb)


def _exact_centroid(buf: bytes, w: int, rect: tuple[int, int, int, int], rgb):
    x0, y0, rw, rh = rect
    total_x = total_y = count = 0
    for y in range(y0, y0 + rh):
        for x in range(x0, x0 + rw):
            i = (y * w + x) * 3
            if (buf[i], buf[i + 1], buf[i + 2]) == rgb:
                total_x += x
                total_y += y
                count += 1
    return (total_x / count, total_y / count) if count else None


def _is_warm(r: int, g: int, b: int) -> bool:
    return r > g + 18 and g > b + 12 and r > 70


def _is_blue_water(r: int, g: int, b: int) -> bool:
    return b > r + 12 and b > 45 and g > r + 6


def _is_lava(r: int, g: int, b: int) -> bool:
    return r > g + 20 and r > b + 16


def _is_steam(r: int, g: int, b: int) -> bool:
    return b > r + 6 and g > r + 2 and r > 55


def _gate_rune_rects(spec, metrics) -> list[tuple[int, int, int, int]]:
    rects: list[tuple[int, int, int, int]] = []
    cell = metrics.cell
    size = spec.size
    for gx, gy in spec.gates:
        x0 = metrics.x + gx * cell
        y0 = metrics.y + gy * cell
        if gy == 0:
            anchors = ((x0 + 3, y0 + 13), (x0 + cell - 9, y0 + 13))
        elif gy == size - 1:
            anchors = ((x0 + 3, y0 + cell - 19), (x0 + cell - 9, y0 + cell - 19))
        elif gx == 0:
            anchors = ((x0 + 13, y0 + 3), (x0 + 13, y0 + cell - 9))
        else:
            anchors = ((x0 + cell - 19, y0 + 3), (x0 + cell - 19, y0 + cell - 9))
        for ax, ay in anchors:
            rects.append((ax, ay, 6, 6))
    return rects


def _citadel_allowed_rects(spec, metrics, rocks) -> tuple[list[tuple[int, int, int, int]], list]:
    rock_rects = [
        (metrics.x + gx * metrics.cell, metrics.y + gy * metrics.cell, metrics.cell, metrics.cell)
        for gx, gy in rocks
    ]
    rune_rects = _gate_rune_rects(spec, metrics)
    return rock_rects, rune_rects


def _assert_only_in_rects(test, points, rects, label: str) -> None:
    mask = bytearray(MAP_SPAN * MAP_SPAN)
    for rx, ry, rw, rh in rects:
        lx = rx - MAP_SLOT_X
        ly = ry - MAP_SLOT_Y
        row = b"\x01" * rw
        for yy in range(ly, ly + rh):
            start = yy * MAP_SPAN + lx
            mask[start : start + rw] = row
    bad = [p for p in points if not mask[(p[1] - MAP_SLOT_Y) * MAP_SPAN + (p[0] - MAP_SLOT_X)]]
    test.assertFalse(bad, f"{label} 出现越界像素: {bad[:8]}")


def _assert_outside_slot_unchanged(test, before: bytes, after: bytes) -> None:
    strips = (
        (0, 0, MAP_SLOT_X, CANVAS_H),
        (MAP_SLOT_X + MAP_SPAN, 0, CANVAS_W - MAP_SLOT_X - MAP_SPAN, CANVAS_H),
        (MAP_SLOT_X, 0, MAP_SPAN, MAP_SLOT_Y),
        (MAP_SLOT_X, MAP_SLOT_Y + MAP_SPAN, MAP_SPAN, CANVAS_H - MAP_SLOT_Y - MAP_SPAN),
    )
    for rect in strips:
        test.assertTrue(
            _rect_unchanged(before, after, CANVAS_W, rect),
            f"MAP_SLOT 之外被改动: {rect}",
        )


class PassPatrolTests(unittest.TestCase):
    """灰壁关隘：80px 城墙与护城河动态层。"""

    def test_confined_to_slot_and_preserves_board_and_axis_label_zones(self):
        """所有动态均限 MAP_SLOT；棋盘、可走格与坐标标签区域像素零改动。"""
        game, before, after = _render("pass", 1.3)
        _assert_outside_slot_unchanged(self, before, after)
        m = game.metrics
        span = m.cell * m.size
        board = (m.x, m.y, span, span)
        self.assertTrue(_rect_unchanged(before, after, CANVAS_W, board))
        for phase in (0.0, 2.8, 7.1):
            _g, b0, a0 = _render("pass", phase)
            _assert_outside_slot_unchanged(self, b0, a0)
            self.assertTrue(_rect_unchanged(b0, a0, CANVAS_W, board))
            for idx in range(m.size):
                col_cx = m.x + m.cell // 2 + m.cell * idx
                row_cy = m.y + m.cell // 2 + m.cell * idx
                top_label = (col_cx - 12, m.y - 23, 24, 21)
                left_label = (m.x - 34, row_cy - 11, 34, 22)
                self.assertTrue(
                    _rect_unchanged(b0, a0, CANVAS_W, top_label),
                    f"顶部坐标标签被遮挡: idx={idx}",
                )
                self.assertTrue(
                    _rect_unchanged(b0, a0, CANVAS_W, left_label),
                    f"左侧坐标标签被遮挡: idx={idx}",
                )

    def test_flowing_water_is_animated_on_all_four_moat_sides(self):
        """护城河上/右/下/左四侧均有流动水面波纹与滑动碎光，并随相位变化。"""
        regions = {
            "top": (248, 116, 240, 16),
            "right": (690, 510, 24, 100),
            "bottom": (248, 734, 130, 18),
            "left": (56, 320, 30, 60),
        }
        _g, before, after = _render("pass", 1.3)
        _g2, _b_same, same = _render("pass", 1.3)
        _g3, _b2, later = _render("pass", 2.1)
        self.assertGreater(len(_diff_points(before, after, CANVAS_W, SLOT)), 0)
        for name, rect in regions.items():
            with self.subTest(side=name):
                blue = _count_where(after, CANVAS_W, rect, _is_blue_water)
                self.assertGreater(blue, 8, f"{name} 侧缺少水面波纹/碎光")
                self.assertGreater(len(_diff_points(before, after, CANVAS_W, rect)), 0)
                self.assertGreater(
                    len(_diff_points(after, later, CANVAS_W, rect)),
                    0,
                    f"{name} 侧水面未随相位流动",
                )
        self.assertEqual(after, same)

    def test_reflections_of_fire_and_war_banners_ripple_in_water(self):
        """护城河水面出现摇曳的暖色火光倒影与战旗红金倒影，并随相位变化。"""
        fire_reflection = (104, 98, 17, 34)
        banner_reflection = (200, 116, 21, 16)
        _g, before, after = _render("pass", 1.3)
        _g2, _b2, later = _render("pass", 2.0)
        self.assertEqual(_count_where(before, CANVAS_W, fire_reflection, _is_warm), 0)
        warm = _count_where(after, CANVAS_W, fire_reflection, _is_warm)
        self.assertGreater(warm, 4, "缺少火光倒影")
        self.assertGreater(len(_diff_points(after, later, CANVAS_W, fire_reflection)), 0)
        warm_banner = _count_where(after, CANVAS_W, banner_reflection, _is_warm)
        self.assertGreater(warm_banner, 2, "缺少战旗倒影")
        self.assertGreater(len(_diff_points(after, later, CANVAS_W, banner_reflection)), 0)

    def test_pixel_patrol_soldiers_march_on_top_right_and_bottom_banks(self):
        """上/右/下外沿均有像素巡逻兵（肤色/盔甲像素可辨），并随相位移动。"""
        lanes = {
            "top": (90, 90, 560, 24),
            "right": (668, 120, 30, 620),
            "bottom": (100, 730, 560, 30),
        }
        _g, before, after = _render("pass", 1.3)
        _g2, _b2, later = _render("pass", 2.0)
        for name, rect in lanes.items():
            with self.subTest(lane=name):
                skin = _exact_count(after, CANVAS_W, rect, SKIN)
                self.assertGreater(skin, 0, f"{name} 侧缺少巡逻兵")
                self.assertGreater(
                    len(_diff_points(after, later, CANVAS_W, rect)),
                    0,
                    f"{name} 侧巡逻兵未移动",
                )
        top_before = _exact_centroid(after, CANVAS_W, lanes["top"], SKIN)
        top_later = _exact_centroid(later, CANVAS_W, lanes["top"], SKIN)
        self.assertIsNotNone(top_before)
        self.assertIsNotNone(top_later)
        self.assertGreater(abs(top_before[0] - top_later[0]), 3.0, "巡逻兵应沿外沿行进")
        self.assertGreater(_exact_count(_render("pass", 0.4)[2], CANVAS_W, SLOT, SKIN), 0)

    def test_braziers_burn_with_animated_flames_and_glow(self):
        """四角与左门火盆叠加动态火焰/火星/暖光，且火盆旁柔光随呼吸变化。"""
        corner_fire = (98, 134, 28, 26)
        gate_fire = (66, 196, 28, 26)
        glow_spot = (84, 136, 12, 20)
        _g, before, after = _render("pass", 1.3)
        _g2, _b2, later = _render("pass", 2.4)
        self.assertGreater(_count_where(after, CANVAS_W, corner_fire, _is_warm), 10)
        self.assertGreater(_count_where(after, CANVAS_W, gate_fire, _is_warm), 10)
        self.assertGreater(len(_diff_points(after, later, CANVAS_W, corner_fire)), 0)
        self.assertGreater(len(_diff_points(after, later, CANVAS_W, gate_fire)), 0)
        # 柔光区域不含火焰本体，任何改动来自脉动灯火与光晕。
        self.assertGreater(len(_diff_points(before, after, CANVAS_W, glow_spot)), 0)
        self.assertGreater(len(_diff_points(after, later, CANVAS_W, glow_spot)), 0)

    def test_war_banners_present_wave_and_are_animated(self):
        """上/右/下外沿新增战旗，红布金边清晰，旗面随相位摆动。"""
        banner_rects = {
            "top_left": (196, 96, 32, 28),
            "top_right": (546, 96, 32, 28),
            "right": (680, 344, 30, 44),
            "bottom_left": (196, 722, 32, 36),
            "bottom_right": (546, 722, 32, 36),
        }
        _g, before, after = _render("pass", 0.0)
        _g2, _b2, later = _render("pass", 0.7)
        for name, rect in banner_rects.items():
            with self.subTest(banner=name):
                red = sum(_exact_count(after, CANVAS_W, rect, c) for c in BANNER_RED)
                gold = _exact_count(after, CANVAS_W, rect, BANNER_GOLD)
                self.assertGreater(red, 10, f"{name} 缺少战旗红布")
                self.assertGreater(gold, 0, f"{name} 缺少战旗金边")
                self.assertGreater(len(_diff_points(after, later, CANVAS_W, rect)), 0)

    def test_watchtowers_have_lit_windows_roofs_and_waving_pennants(self):
        """四角瞭望塔具备石砌塔身、灯窗与摆动小旗，并随相位闪烁/飘动。"""
        towers = {
            "tl": (56, 92, 32, 48),
            "tr": (682, 92, 32, 48),
            "bl": (56, 714, 32, 48),
            "br": (682, 714, 32, 48),
        }
        _g, before, after = _render("pass", 1.3)
        _g2, _b2, later = _render("pass", 1.9)
        for name, rect in towers.items():
            with self.subTest(tower=name):
                self.assertGreater(
                    _exact_count(after, CANVAS_W, rect, WINDOW),
                    0,
                    f"{name} 瞭望塔缺少亮灯窗",
                )
                self.assertGreater(len(_diff_points(before, after, CANVAS_W, rect)), 30)
                self.assertGreater(len(_diff_points(after, later, CANVAS_W, rect)), 0)

    def test_pass_deterministic_and_does_not_mutate_game(self):
        """同相位可复现、不同相位有动画，且不修改假对象的几何/规格/相位/裁剪区。"""
        game = FakeGame("pass", 1.3)
        game.s.set_clip(pg.Rect(0, 0, CANVAS_W, CANVAS_H))
        metrics = game.metrics
        spec = game.spec
        draw_patrol(game)
        first = _bytes(game.s)
        self.assertEqual(game.s.get_clip(), pg.Rect(0, 0, CANVAS_W, CANVAS_H))
        self.assertIs(game.metrics, metrics)
        self.assertIs(game.spec, spec)
        self.assertEqual(game._anim_phase, 1.3)
        _g_repeat, _b_repeat, repeated = _render("pass", 1.3)
        self.assertEqual(repeated, first)
        _g2, b1, a1 = _render("pass", 0.0)
        _g3, b2, a2 = _render("pass", 1.1)
        self.assertNotEqual(a1, a2)
        self.assertGreater(len(_diff_points(a1, a2, CANVAS_W, SLOT)), 100)

    def test_unknown_map_is_noop_and_phase_fallbacks_are_safe(self):
        """未知地图键不绘制；缺少/NaN 相位退回 0 且不抛错。"""
        game = FakeGame("unknown", 1.3)
        before = _bytes(game.s)
        draw_patrol(game)
        self.assertEqual(_bytes(game.s), before)
        _g0, _b0, at_zero = _render("pass", 0.0)
        missing = FakeGame("pass", 0.0)
        del missing._anim_phase
        draw_patrol(missing)
        self.assertEqual(_bytes(missing.s), at_zero)
        nan_game = FakeGame("pass", float("nan"))
        draw_patrol(nan_game)
        self.assertEqual(_bytes(nan_game.s), at_zero)


class CitadelPatrolTests(unittest.TestCase):
    """余烬中庭：仅岩面蒸汽/暗红熔岩 + 四入口微小符文。"""

    def _metrics_and_rects(self, game: FakeGame):
        rocks = sorted(game.terrain.rocks if hasattr(game, "terrain") else game.spec.classic_rocks)
        return _citadel_allowed_rects(game.spec, game.metrics, rocks)

    def test_only_existing_rocks_and_four_gate_rune_zones_are_touched(self):
        """除岩格内部与四入口 6×6 符文框外，全槽位（含可走格、坐标、炉心）像素零改动。"""
        game, before, after = _render("citadel", 1.3)
        _assert_outside_slot_unchanged(self, before, after)
        rock_rects, rune_rects = self._metrics_and_rects(game)
        pts = _diff_points(before, after, CANVAS_W, SLOT)
        self.assertGreater(len(pts), 100)
        _assert_only_in_rects(self, pts, rock_rects + rune_rects, "citadel")
        # 炉心及其 3 格护域、所有非岩石格都不允许被覆盖。
        m = game.metrics
        allowed_cells = set(game.terrain.rocks)
        for px, py in pts:
            gx = (px - m.x) // m.cell
            gy = (py - m.y) // m.cell
            cell = (gx, gy)
            self.assertNotEqual(cell, game.spec.core, "不得绘制炉心")
            dist = abs(gx - game.spec.core[0]) + abs(gy - game.spec.core[1])
            self.assertGreater(dist, 3, "炉心护域不应被改动")
            if cell not in allowed_cells:
                self.assertTrue(
                    any(rx <= px < rx + rw and ry <= py < ry + rh for rx, ry, rw, rh in rune_rects),
                    f"非岩石格被改动: {(px, py)}",
                )
        # 核心格与小范围护域显式零改动。
        core = (m.x + 10 * m.cell, m.y + 10 * m.cell, m.cell, m.cell)
        self.assertTrue(_rect_unchanged(before, after, CANVAS_W, core))
        core_zone = (m.x + 7 * m.cell, m.y + 7 * m.cell, 7 * m.cell, 7 * m.cell)
        self.assertTrue(_rect_unchanged(before, after, CANVAS_W, core_zone))

    def test_limited_steam_and_dark_red_lava_only_on_rocks(self):
        """已有岩石上出现少量灰蓝蒸汽与暗红熔岩，数量受控且随相位脉动/飘散。"""
        game, before, after = _render("citadel", 1.3)
        _g2, _b2, later = _render("citadel", 2.1)
        rock_rects, _rune_rects = self._metrics_and_rects(game)
        lava = _count_where_in_rects(after, CANVAS_W, rock_rects, _is_lava)
        steam = _count_where_in_rects(after, CANVAS_W, rock_rects, _is_steam)
        self.assertGreater(lava, 30, "缺少暗红熔岩")
        self.assertGreater(steam, 15, "缺少蒸汽")
        pts = _diff_points(before, after, CANVAS_W, SLOT)
        m = game.metrics
        touched = {
            ((px - m.x) // m.cell, (py - m.y) // m.cell)
            for px, py in pts
            if (px - m.x) // m.cell in range(m.size)
            and (py - m.y) // m.cell in range(m.size)
            and (((px - m.x) // m.cell), ((py - m.y) // m.cell)) in game.terrain.rocks
        }
        self.assertGreaterEqual(len(touched), 3)
        self.assertLess(len(touched), len(game.terrain.rocks), "不应每块岩石都加特效")
        self.assertLessEqual(len(touched), len(game.terrain.rocks) // 2)
        total_rock_pixels = len(game.terrain.rocks) * m.cell * m.cell
        self.assertLess(len(pts), total_rock_pixels * 0.3, "岩面特效应保持少量")
        # 动画：同一岩格在另一相位应发生变化，且仍只落在允许区域。
        moved = _diff_points(after, later, CANVAS_W, SLOT)
        self.assertGreater(len(moved), 20, "蒸汽/熔岩应随时间变化")
        _assert_only_in_rects(
            self,
            _diff_points(before, later, CANVAS_W, SLOT),
            rock_rects + _gate_rune_rects(game.spec, game.metrics),
            "citadel animated",
        )

    def test_four_entrance_runes_are_tiny_and_animated(self):
        """四个入口外沿各有两枚 6×6 微符文，像素数受控且随相位明灭。"""
        game, before, after = _render("citadel", 1.3)
        _g2, _b2, later = _render("citadel", 2.0)
        rune_rects = _gate_rune_rects(game.spec, game.metrics)
        self.assertEqual(len(rune_rects), 8)
        m = game.metrics
        for gi, (gx, gy) in enumerate(game.spec.gates):
            with self.subTest(gate=gi):
                gate_rect = (m.x + gx * m.cell, m.y + gy * m.cell, m.cell, m.cell)
                gate_diff = _diff_points(before, after, CANVAS_W, gate_rect)
                self.assertGreater(len(gate_diff), 0, "入口缺少符文")
                self.assertLessEqual(len(gate_diff), 72, "符文必须保持微小")
                for rune_rect in rune_rects[gi * 2 : gi * 2 + 2]:
                    rune_diff = _diff_points(before, after, CANVAS_W, rune_rect)
                    self.assertGreater(len(rune_diff), 0)
                    self.assertLessEqual(len(rune_diff), 36)
                    later_diff = _diff_points(after, later, CANVAS_W, rune_rect)
                    self.assertGreater(len(later_diff), 0, "符文应随相位明灭")

    def test_citadel_deterministic_and_no_mutation(self):
        """同相位 citadel 可复现；不同相位有动画；不修改假对象字段与裁剪区。"""
        game = FakeGame("citadel", 1.3)
        game.s.set_clip(pg.Rect(0, 0, CANVAS_W, CANVAS_H))
        metrics = game.metrics
        spec = game.spec
        terrain = game.terrain
        draw_patrol(game)
        first = _bytes(game.s)
        _g_repeat, _b_repeat, repeated = _render("citadel", 1.3)
        self.assertEqual(repeated, first)
        self.assertIs(game.metrics, metrics)
        self.assertIs(game.spec, spec)
        self.assertIs(game.terrain, terrain)
        self.assertEqual(game._anim_phase, 1.3)
        self.assertEqual(game.s.get_clip(), pg.Rect(0, 0, CANVAS_W, CANVAS_H))
        _g2, _b2, later = _render("citadel", 2.2)
        self.assertGreater(len(_diff_points(first, later, CANVAS_W, SLOT)), 20)

    def test_falls_back_to_spec_classic_rocks_without_terrain(self):
        """缺少 terrain 属性时回退到 spec.classic_rocks，仍仅在岩格与符文区绘制。"""
        rocks = ((3, 3), (3, 4), (9, 4), (10, 4), (11, 4), (14, 14))
        game = FakeGame("citadel", 1.3, rocks=rocks, with_terrain=False)
        self.assertFalse(hasattr(game, "terrain"))
        before = _bytes(game.s)
        draw_patrol(game)
        after = _bytes(game.s)
        rock_rects, rune_rects = _citadel_allowed_rects(game.spec, game.metrics, sorted(rocks))
        pts = _diff_points(before, after, CANVAS_W, SLOT)
        self.assertGreater(len(pts), 20)
        _assert_only_in_rects(self, pts, rock_rects + rune_rects, "citadel fallback")
        # 空岩石集合时只允许四门符文，不凭空造岩石。
        empty = FakeGame("citadel", 1.3, rocks=(), with_terrain=False)
        b0 = _bytes(empty.s)
        draw_patrol(empty)
        a0 = _bytes(empty.s)
        empty_pts = _diff_points(b0, a0, CANVAS_W, SLOT)
        self.assertGreater(len(empty_pts), 0)
        _assert_only_in_rects(
            self, empty_pts, _gate_rune_rects(empty.spec, empty.metrics), "empty rocks"
        )

    def test_unknown_key_citadel_absent_is_noop(self):
        """未知地图键在 citadel 分支同样为无操作。"""
        game = FakeGame("other", 1.3)
        before = _bytes(game.s)
        draw_patrol(game)
        self.assertEqual(_bytes(game.s), before)


if __name__ == "__main__":
    unittest.main()
