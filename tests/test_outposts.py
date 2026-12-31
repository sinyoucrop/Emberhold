"""余烬要塞前哨装饰层（emberhold.outposts）的无头回归测试。

覆盖灰壁关隘与余烬中庭两张地图的像素允许区、不遮挡棋盘/标号/入口指示/炉心、
门闸开合、守军举武器、终波地脉亮起，以及确定性、不写状态、减弱动态和异常输入稳定性。
"""

import os
import unittest
from types import SimpleNamespace
from typing import NamedTuple

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame as pg

from emberhold.config import CITADEL_ROCKS, ROCKS
from emberhold.layout import MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN
from emberhold.outposts import draw_outposts

CANVAS_W = 1280
CANVAS_H = 800
SLOT = (MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN, MAP_SPAN)
BASE = (93, 21, 111)  # 测试底图专用色，避免与精灵调色板重合
PASS_GATES = ((0, 2), (0, 8), (0, 13))
CITADEL_GATES = ((10, 0), (20, 10), (10, 20), (0, 10))


class FakeMetrics(NamedTuple):
    size: int
    x: int
    y: int
    cell: int


def _make_spec(key: str, rocks=None):
    if key == "pass":
        return SimpleNamespace(
            key="pass",
            size=16,
            core=(15, 8),
            gates=PASS_GATES,
            classic_rocks=frozenset(ROCKS),
            budget=(22, 30, 40, 48, 58, 68),
        )
    if key == "citadel":
        rock_set = frozenset(CITADEL_ROCKS if rocks is None else rocks)
        return SimpleNamespace(
            key="citadel",
            size=21,
            core=(10, 10),
            gates=CITADEL_GATES,
            classic_rocks=rock_set,
            budget=(42, 56, 72, 90, 104, 120),
        )
    return SimpleNamespace(
        key=key,
        size=16,
        core=(15, 8),
        gates=PASS_GATES,
        classic_rocks=frozenset(),
        budget=(22, 30),
    )


class FakeGame:
    """只提供 draw_outposts 读取字段的轻量假对象。"""

    def __init__(
        self,
        key: str = "pass",
        phase: float = 0.0,
        mode: str = "prep",
        frame: float = 0.0,
        index: int = 0,
        reduced: bool = False,
        damage: int = 0,
        hp: int = 20,
        rocks=None,
        with_terrain: bool = True,
        frames: int = 10,
    ):
        self.s = pg.Surface((CANVAS_W, CANVAS_H))
        self.s.fill(BASE)
        self._anim_phase = phase
        self.spec = _make_spec(key, rocks)
        if key == "pass":
            self.metrics = FakeMetrics(16, MAP_SLOT_X + 80, MAP_SLOT_Y + 80, 32)
        elif key == "citadel":
            self.metrics = FakeMetrics(21, MAP_SLOT_X, MAP_SLOT_Y, 32)
        else:
            self.metrics = FakeMetrics(16, MAP_SLOT_X + 80, MAP_SLOT_Y + 80, 32)
        self.mode = mode
        self.frame = frame
        self.index = index
        self.hp = hp
        self.deck = SimpleNamespace(reduced=reduced)
        if with_terrain:
            self.terrain = SimpleNamespace(rocks=self.spec.classic_rocks)
        self.battle = SimpleNamespace(
            hp=hp,
            result=SimpleNamespace(damage=damage, frames=[object() for _ in range(frames)]),
        )


def _bytes(surface: pg.Surface) -> bytes:
    return pg.image.tobytes(surface, "RGB")


def _render(game: FakeGame) -> tuple[bytes, bytes]:
    before = _bytes(game.s)
    result = draw_outposts(game)
    assert result is None
    return before, _bytes(game.s)


def _diff_points(
    a: bytes, b: bytes, w: int, rect: tuple[int, int, int, int]
) -> list[tuple[int, int]]:
    x0, y0, rw, rh = rect
    out: list[tuple[int, int]] = []
    for y in range(y0, y0 + rh):
        start = (y * w + x0) * 3
        end = start + rw * 3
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
        end = start + rw * 3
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


def _is_warm(r: int, g: int, b: int) -> bool:
    return r > g + 18 and g > b + 12 and r > 90


def _is_pine(r: int, g: int, b: int) -> bool:
    return g > r + 8 and g >= b - 2 and g > 40


def _mask_from_rects(rects: list[tuple[int, int, int, int]]) -> bytearray:
    mask = bytearray(MAP_SPAN * MAP_SPAN)
    for rx, ry, rw, rh in rects:
        lx = rx - MAP_SLOT_X
        ly = ry - MAP_SLOT_Y
        for yy in range(ly, ly + rh):
            start = yy * MAP_SPAN + lx
            mask[start : start + rw] = b"\x01" * rw
    return mask


def _outside_rects(points, rects) -> list[tuple[int, int]]:
    mask = _mask_from_rects(rects)
    bad = []
    for px, py in points:
        lx = px - MAP_SLOT_X
        ly = py - MAP_SLOT_Y
        if not (0 <= lx < MAP_SPAN and 0 <= ly < MAP_SPAN):
            bad.append((px, py))
        elif not mask[ly * MAP_SPAN + lx]:
            bad.append((px, py))
    return bad


def _assert_outside_slot_unchanged(test, before: bytes, after: bytes) -> None:
    strips = (
        (0, 0, MAP_SLOT_X, CANVAS_H),
        (MAP_SLOT_X + MAP_SPAN, 0, CANVAS_W - MAP_SLOT_X - MAP_SPAN, CANVAS_H),
        (MAP_SLOT_X, 0, MAP_SPAN, MAP_SLOT_Y),
        (MAP_SLOT_X, MAP_SLOT_Y + MAP_SPAN, MAP_SPAN, CANVAS_H - MAP_SLOT_Y - MAP_SPAN),
    )
    for rect in strips:
        test.assertTrue(
            _rect_unchanged(before, after, CANVAS_W, rect), f"MAP_SLOT 之外被改动: {rect}"
        )


def _pass_coords(game: FakeGame):
    m = game.metrics
    span = m.cell * m.size
    wall_x = m.x + span + m.cell // 2
    bottom_base = m.y + span + m.cell - 4
    return m, span, wall_x, bottom_base


def _pass_gate_rects(game: FakeGame) -> list[tuple[int, int, int, int]]:
    m = game.metrics
    bx = m.x - MAP_SLOT_X
    width = min(24, m.cell, bx - 34 - 4)
    return [(MAP_SLOT_X + 4, m.y + gy * m.cell, width, m.cell) for _, gy in PASS_GATES]


def _pass_weapon_rects(game: FakeGame) -> list[tuple[int, int, int, int]]:
    m, span, wall_x, bottom_base = _pass_coords(game)
    archer_x = MAP_SLOT_X + (m.x - MAP_SLOT_X) + span + m.cell // 2 - 11
    archer1 = (archer_x, m.y + 170 - 26, 16, 27)
    archer2 = (archer_x, m.y + 286 - 26, 16, 27)
    depot_x = m.x + span // 2 - 84
    sentry = (depot_x + 102, bottom_base - 26, 14, 27)
    return [archer1, archer2, sentry]


def _citadel_portal_boxes(game: FakeGame) -> list[tuple[int, int, int, int]]:
    m = game.metrics
    out = []
    for gx, gy in CITADEL_GATES:
        x0 = m.x + gx * m.cell
        y0 = m.y + gy * m.cell
        cell = m.cell
        if gy == 0:
            anchors = ((x0 + 1, y0 + cell - 8), (x0 + cell - 7, y0 + cell - 8))
        elif gy == m.size - 1:
            anchors = ((x0 + 1, y0 + 1), (x0 + cell - 7, y0 + 1))
        elif gx == 0:
            anchors = ((x0 + 1, y0 + 1), (x0 + 1, y0 + cell - 7))
        else:
            anchors = ((x0 + cell - 7, y0 + 1), (x0 + cell - 7, y0 + cell - 7))
        out.extend((ax, ay, 6, 6) for ax, ay in anchors)
    return out


def _citadel_rock_rects(game: FakeGame, rocks) -> list[tuple[int, int, int, int]]:
    m = game.metrics
    return [(m.x + gx * m.cell, m.y + gy * m.cell, m.cell, m.cell) for gx, gy in sorted(rocks)]


class PassOutpostBoundaryTests(unittest.TestCase):
    """灰壁关隘：全部装饰限制在城墙/护城河安全带，且不遮标号、单位、入口、炉心。"""

    def test_only_wall_band_changes_and_board_labels_stay_identical(self):
        game = FakeGame("pass", phase=1.3)
        before, after = _render(game)
        _assert_outside_slot_unchanged(self, before, after)
        m = game.metrics
        span = m.cell * m.size
        board = (m.x, m.y, span, span)
        self.assertTrue(_rect_unchanged(before, after, CANVAS_W, board), "棋盘/入口/炉心区域被改动")
        for idx in range(m.size):
            col_cx = m.x + m.cell // 2 + m.cell * idx
            row_cy = m.y + m.cell // 2 + m.cell * idx
            top_label = (col_cx - 12, m.y - 23, 24, 21)
            left_label = (m.x - 34, row_cy - 11, 34, 22)
            self.assertTrue(_rect_unchanged(before, after, CANVAS_W, top_label))
            self.assertTrue(_rect_unchanged(before, after, CANVAS_W, left_label))
        pts = _diff_points(before, after, CANVAS_W, SLOT)
        self.assertGreater(len(pts), 500, "灰壁城墙缺少足够的像素装饰")
        self.assertFalse(any(m.x <= px < m.x + span and m.y <= py < m.y + span for px, py in pts))
        outside = _outside_rects(pts, [SLOT])
        self.assertFalse(outside)

    def test_bell_archers_torches_supplies_pines_smoke_leaves_and_crows_present(self):
        game = FakeGame("pass", phase=1.3)
        before, after = _render(game)
        m, span, wall_x, bottom_base = _pass_coords(game)
        bell = (wall_x - 14, m.y + 70, 28, 34)
        self.assertGreater(len(_diff_points(before, after, CANVAS_W, bell)), 80, "缺少警戒钟")
        self.assertGreater(_count_where(after, CANVAS_W, bell, _is_warm), 25, "警戒钟缺少铜金色")
        # 两名持火把弓箭手。
        for base_y in (m.y + 170, m.y + 286):
            archer = (wall_x - 12, base_y - 27, 24, 31)
            torch = (wall_x + 2, base_y - 26, 14, 14)
            self.assertGreater(len(_diff_points(before, after, CANVAS_W, archer)), 35, "缺少弓箭手")
            self.assertGreater(_count_where(after, CANVAS_W, torch, _is_warm), 12, "缺少火把火焰")
        # 炊炉与炊烟。
        stove = (wall_x - 11, m.y + 382, 22, 36)
        smoke = (wall_x - 14, m.y + 350, 28, 40)
        self.assertGreater(len(_diff_points(before, after, CANVAS_W, stove)), 20, "缺少炊炉")
        self.assertGreater(len(_diff_points(before, after, CANVAS_W, smoke)), 8, "缺少炊烟")
        # 底墙松树与落叶、乌鸦。
        left_pines = (m.x + 4, bottom_base - 26, 54, 29)
        right_pines = (m.x + span - 84, bottom_base - 24, 56, 27)
        self.assertGreater(_count_where(after, CANVAS_W, left_pines, _is_pine), 12, "缺少左侧松树")
        self.assertGreater(_count_where(after, CANVAS_W, right_pines, _is_pine), 12, "缺少右侧松树")
        self.assertGreater(len(_diff_points(before, after, CANVAS_W, left_pines)), 25)
        self.assertGreater(len(_diff_points(before, after, CANVAS_W, right_pines)), 25)
        # 箱桶武器架与守军。
        depot = (m.x + span // 2 - 86, bottom_base - 30, 122, 32)
        self.assertGreater(len(_diff_points(before, after, CANVAS_W, depot)), 250, "缺少箱桶武器架")
        # 乌鸦：钟梁与右松梢附近出现深色像素。
        for crow_rect in (
            (wall_x - 2, m.y + 66, 10, 8),
            (m.x + span - 72, bottom_base - 29, 12, 9),
        ):
            dark = _count_where(
                after,
                CANVAS_W,
                crow_rect,
                lambda r, g, b: r < 40 and g < 42 and b < 55,
            )
            self.assertGreater(dark, 4, "缺少乌鸦")

    def test_gate_rises_when_wave_opens_and_closes_at_wave_end(self):
        phase = 1.3
        prep = FakeGame("pass", phase=phase, mode="prep")
        b_prep, a_prep = _render(prep)
        gate_rects = _pass_gate_rects(prep)
        # 开波：三座门闸升起，差异只在门闸开口矩形内。
        play = FakeGame("pass", phase=phase, mode="play", frame=1.0)
        b_play, a_play = _render(play)
        self.assertTrue(_rect_unchanged(b_prep, b_play, CANVAS_W, SLOT))
        gate_diff = _diff_points(a_prep, a_play, CANVAS_W, SLOT)
        self.assertGreater(len(gate_diff), 100, "开波后门闸未升起")
        self.assertFalse(_outside_rects(gate_diff, gate_rects), "门闸像素越出引桥开口")
        for rect in gate_rects:
            self.assertGreater(len(_diff_points(a_prep, a_play, CANVAS_W, rect)), 20)
        # 波末/战报关闭：失败战报不触发举武器，画面应与布防阶段完全一致。
        end = FakeGame("pass", phase=phase, mode="report", damage=20, hp=20)
        b_end, a_end = _render(end)
        self.assertTrue(_rect_unchanged(b_prep, b_end, CANVAS_W, SLOT))
        self.assertEqual(a_prep, a_end, "波末门闸未关闭")
        self.assertGreater(
            len(_diff_points(a_play, a_end, CANVAS_W, SLOT)),
            100,
            "开波与波末门闸应有明显升降差异",
        )
        # 播放指针越过最后一拍时也按波末处理（即使 mode 尚未切回 report）。
        overshoot = FakeGame("pass", phase=phase, mode="play", frame=10.0, damage=20, hp=20)
        _b_over, a_over = _render(overshoot)
        self.assertEqual(a_over, a_end)

    def test_soldiers_raise_weapons_when_wave_is_held(self):
        phase = 1.3
        weapon_rects = _pass_weapon_rects(FakeGame("pass"))
        held = FakeGame("pass", phase=phase, mode="report", damage=0, hp=20)
        b_held, a_held = _render(held)
        lost = FakeGame("pass", phase=phase, mode="report", damage=20, hp=20)
        b_lost, a_lost = _render(lost)
        self.assertTrue(_rect_unchanged(b_held, b_lost, CANVAS_W, SLOT))
        diff = _diff_points(a_lost, a_held, CANVAS_W, SLOT)
        self.assertGreater(len(diff), 60, "守住后士兵未举武器")
        self.assertFalse(_outside_rects(diff, weapon_rects), "举武器变化越出士兵精灵范围")
        for rect in weapon_rects:
            self.assertGreater(len(_diff_points(a_lost, a_held, CANVAS_W, rect)), 8)
        # 险守（有损血但炉心存活）同样举武器；失守则与关闭态一致。
        hurt = FakeGame("pass", phase=phase, mode="report", damage=1, hp=20)
        _b_hurt, a_hurt = _render(hurt)
        self.assertGreater(len(_diff_points(a_lost, a_hurt, CANVAS_W, SLOT)), 60)
        self.assertNotEqual(a_lost, a_hurt)


class CitadelOutpostBoundaryTests(unittest.TestCase):
    """余烬中庭：只在既有石块与四门箭头尾角小框内作画，护域/炉心/可建格零改动。"""

    def test_only_rocks_and_portal_corner_boxes_change(self):
        game = FakeGame("citadel", phase=1.3, index=1)
        before, after = _render(game)
        _assert_outside_slot_unchanged(self, before, after)
        rock_rects = _citadel_rock_rects(game, game.spec.classic_rocks)
        portal_boxes = _citadel_portal_boxes(game)
        pts = _diff_points(before, after, CANVAS_W, SLOT)
        self.assertGreater(len(pts), 400)
        self.assertFalse(_outside_rects(pts, rock_rects + portal_boxes), "中庭装饰越出石块/尾角框")
        m = game.metrics
        # 7×7 炉心与护域包围盒内没有石块，应像素零改动。
        core_zone_bbox = (m.x + 7 * m.cell, m.y + 7 * m.cell, 7 * m.cell, 7 * m.cell)
        self.assertTrue(_rect_unchanged(before, after, CANVAS_W, core_zone_bbox), "炉心护域被改动")
        # 每个传送门格子内，除尾角 6×6 外均保持原样（入口箭头中心零改动）。
        for gi, (gx, gy) in enumerate(CITADEL_GATES):
            cell_rect = (m.x + gx * m.cell, m.y + gy * m.cell, m.cell, m.cell)
            boxes = portal_boxes[gi * 2 : gi * 2 + 2]
            self.assertFalse(
                _outside_rects(_diff_points(before, after, CANVAS_W, cell_rect), boxes),
                "传送门增强覆盖了箭头本体",
            )

    def test_four_guardians_chains_and_four_portal_corner_enhancements_visible(self):
        game = FakeGame("citadel", phase=1.3, index=1)
        before, after = _render(game)
        m = game.metrics
        # 四根方位岩梁中央的石像。
        for gx, gy in ((10, 4), (16, 10), (10, 16), (4, 10)):
            rect = (m.x + gx * m.cell, m.y + gy * m.cell, m.cell, m.cell)
            self.assertGreater(len(_diff_points(before, after, CANVAS_W, rect)), 60, "缺少守护雕像")
        # 八块相邻岩石上的铁链环节。
        for gx, gy in ((9, 4), (11, 4), (16, 9), (16, 11), (9, 16), (11, 16), (4, 9), (4, 11)):
            rect = (m.x + gx * m.cell, m.y + gy * m.cell, m.cell, m.cell)
            self.assertGreater(len(_diff_points(before, after, CANVAS_W, rect)), 12, "缺少铁链")
        # 四门各两个尾角符钉框均有可见增强。
        boxes = _citadel_portal_boxes(game)
        self.assertEqual(len(boxes), 8)
        for box in boxes:
            self.assertGreater(len(_diff_points(before, after, CANVAS_W, box)), 0, "缺少传送门增强")
        self.assertGreater(_count_where(after, CANVAS_W, SLOT, _is_warm), 100)

    def test_final_wave_lights_inner_leylines_and_earlier_waves_stay_dormant(self):
        phase = 1.3
        early = FakeGame("citadel", phase=phase, index=1)
        b_early, a_early = _render(early)
        not_last = FakeGame("citadel", phase=phase, index=4)
        b_not_last, a_not_last = _render(not_last)
        self.assertTrue(_rect_unchanged(b_early, b_not_last, CANVAS_W, SLOT))
        self.assertEqual(a_early, a_not_last, "非终波不应提前点亮地脉")
        final = FakeGame("citadel", phase=phase, index=5)
        b_final, a_final = _render(final)
        self.assertTrue(_rect_unchanged(b_early, b_final, CANVAS_W, SLOT))
        inner = (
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
        )
        m = final.metrics
        inner_rects = [(m.x + gx * m.cell, m.y + gy * m.cell, m.cell, m.cell) for gx, gy in inner]
        diff = _diff_points(a_early, a_final, CANVAS_W, SLOT)
        self.assertGreater(len(diff), 350, "终波地脉未亮起")
        self.assertFalse(_outside_rects(diff, inner_rects), "终波变化越出内环石块")
        for rect in inner_rects:
            self.assertGreater(
                _count_where(a_final, CANVAS_W, rect, _is_warm),
                _count_where(a_early, CANVAS_W, rect, _is_warm) + 15,
            )
        # 减弱动态下终波仍应点亮，只是不随时间呼吸。
        red_early = FakeGame("citadel", phase=0.0, index=1, reduced=True)
        _b, a_red_early = _render(red_early)
        red_final = FakeGame("citadel", phase=0.0, index=5, reduced=True)
        _b, a_red_final = _render(red_final)
        self.assertGreater(len(_diff_points(a_red_early, a_red_final, CANVAS_W, SLOT)), 350)

    def test_missing_or_random_rocks_never_paint_buildable_cells(self):
        custom = ((3, 3), (10, 4), (9, 4), (11, 4), (16, 10))
        game = FakeGame("citadel", phase=1.3, index=5, rocks=custom)
        before, after = _render(game)
        pts = _diff_points(before, after, CANVAS_W, SLOT)
        allowed = _citadel_rock_rects(game, custom) + _citadel_portal_boxes(game)
        self.assertGreater(len(pts), 100)
        self.assertFalse(_outside_rects(pts, allowed))
        m = game.metrics
        # 非既有石块的雕像锚点不得凭空出现像素。
        missing_statue = (m.x + 4 * m.cell, m.y + 10 * m.cell, m.cell, m.cell)
        self.assertTrue(_rect_unchanged(before, after, CANVAS_W, missing_statue))
        # 没有 terrain 时回退到 spec.classic_rocks；空岩石集合时只剩四门尾角符钉。
        fallback = FakeGame("citadel", phase=1.3, index=1)
        del fallback.terrain
        fb_before, fb_after = _render(fallback)
        fb_pts = _diff_points(fb_before, fb_after, CANVAS_W, SLOT)
        self.assertGreater(len(fb_pts), 400)
        self.assertFalse(
            _outside_rects(
                fb_pts,
                _citadel_rock_rects(fallback, fallback.spec.classic_rocks)
                + _citadel_portal_boxes(fallback),
            )
        )
        empty = FakeGame("citadel", phase=1.3, index=1, rocks=())
        e_before, e_after = _render(empty)
        e_pts = _diff_points(e_before, e_after, CANVAS_W, SLOT)
        self.assertGreater(len(e_pts), 0)
        self.assertFalse(_outside_rects(e_pts, _citadel_portal_boxes(empty)))


class OutpostStabilityTests(unittest.TestCase):
    """双图确定性、不写状态、减弱动态与异常输入稳定性。"""

    def test_dual_map_deterministic_and_no_game_state_mutation(self):
        for key, kwargs in (
            ("pass", {"mode": "report", "damage": 0, "frame": 3.0}),
            ("citadel", {"mode": "play", "index": 5, "frame": 2.0}),
        ):
            with self.subTest(map=key):
                first = FakeGame(key, phase=1.3, **kwargs)
                second = FakeGame(key, phase=1.3, **kwargs)
                first.s.set_clip(pg.Rect(0, 0, CANVAS_W, CANVAS_H))
                snapshot = {k: v for k, v in vars(first).items() if k != "s"}
                before, after = _render(first)
                self.assertEqual(before, _bytes(second.s))
                _b2, after2 = _render(second)
                self.assertEqual(after, after2, "同状态同相位应完全可复现")
                self.assertEqual(first.s.get_clip(), pg.Rect(0, 0, CANVAS_W, CANVAS_H))
                self.assertEqual(set(vars(first)), set(snapshot) | {"s"})
                for name, value in snapshot.items():
                    self.assertIs(vars(first)[name], value, f"字段被替换/改写: {name}")
                self.assertEqual(first._anim_phase, 1.3)
                _assert_outside_slot_unchanged(self, before, after)

    def test_reduced_motion_freezes_timed_animation_but_keeps_wave_state(self):
        # 灰壁：减弱动态时时间相位冻结，但开波门闸、守住举武器仍生效。
        r_pass_0 = FakeGame("pass", phase=0.0, reduced=True, mode="play", frame=1.0)
        r_pass_1 = FakeGame("pass", phase=4.7, reduced=True, mode="play", frame=1.0)
        _b, p0 = _render(r_pass_0)
        _b, p1 = _render(r_pass_1)
        self.assertEqual(p0, p1, "减弱动态下时间动画应保持静态")
        full_pass_0 = FakeGame("pass", phase=0.0, mode="play", frame=1.0)
        full_pass_1 = FakeGame("pass", phase=1.3, mode="play", frame=1.0)
        _b, f0 = _render(full_pass_0)
        _b, f1 = _render(full_pass_1)
        self.assertNotEqual(f0, f1, "完整动态下应存在低频动画")
        r_prep = FakeGame("pass", phase=0.0, reduced=True, mode="prep")
        _b, prepped = _render(r_prep)
        self.assertFalse(
            _outside_rects(_diff_points(prepped, p0, CANVAS_W, SLOT), _pass_gate_rects(r_pass_0))
        )
        r_lost = FakeGame("pass", phase=0.0, reduced=True, mode="report", damage=20, hp=20)
        r_held = FakeGame("pass", phase=0.0, reduced=True, mode="report", damage=0, hp=20)
        _b, lost_img = _render(r_lost)
        _b, held_img = _render(r_held)
        self.assertFalse(
            _outside_rects(
                _diff_points(lost_img, held_img, CANVAS_W, SLOT),
                _pass_weapon_rects(r_held),
            )
        )
        # 中庭：减弱动态时终波符钉/地脉静止；非终波与终波仍有状态差异。
        r_cit_early_0 = FakeGame("citadel", phase=0.0, reduced=True, index=1)
        r_cit_early_1 = FakeGame("citadel", phase=4.7, reduced=True, index=1)
        _b, ce0 = _render(r_cit_early_0)
        _b, ce1 = _render(r_cit_early_1)
        self.assertEqual(ce0, ce1)
        r_cit_final_0 = FakeGame("citadel", phase=0.0, reduced=True, index=5)
        r_cit_final_1 = FakeGame("citadel", phase=4.7, reduced=True, index=5)
        _b, cf0 = _render(r_cit_final_0)
        _b, cf1 = _render(r_cit_final_1)
        self.assertEqual(cf0, cf1)
        self.assertGreater(len(_diff_points(ce0, cf0, CANVAS_W, SLOT)), 350)
        full_cit_early_0 = FakeGame("citadel", phase=0.0, index=1)
        full_cit_early_1 = FakeGame("citadel", phase=1.3, index=1)
        _b, fc0 = _render(full_cit_early_0)
        _b, fc1 = _render(full_cit_early_1)
        self.assertNotEqual(fc0, fc1, "中庭完整动态下的传送门/地脉应有呼吸变化")

    def test_unknown_map_missing_surface_metrics_and_phase_fallbacks_are_safe(self):
        unknown = FakeGame("other", phase=1.3)
        before = _bytes(unknown.s)
        draw_outposts(unknown)
        self.assertEqual(_bytes(unknown.s), before)
        # 缺少画布/规格/度量：安全空操作。
        for mutation in ("s", "spec", "metrics"):
            game = FakeGame("pass", phase=1.3)
            setattr(game, mutation, None)
            snapshot = _bytes(game.s) if mutation != "s" else None
            draw_outposts(game)
            if snapshot is not None:
                self.assertEqual(_bytes(game.s), snapshot)
        # 相位缺失、非数值、NaN/Inf 均回退到 0，与显式 0 一致。
        for key in ("pass", "citadel"):
            zero = FakeGame(key, phase=0.0, mode="play", frame=1.0, index=1)
            _b, at_zero = _render(zero)
            for bad_phase in (None, "bad", float("nan"), float("inf"), float("-inf")):
                game = FakeGame(key, phase=0.0, mode="play", frame=1.0, index=1)
                game._anim_phase = bad_phase
                _b, got = _render(game)
                self.assertEqual(got, at_zero, f"非法相位未安全回退: {bad_phase!r}")
            missing = FakeGame(key, phase=0.0, mode="play", frame=1.0, index=1)
            del missing._anim_phase
            _b, got = _render(missing)
            self.assertEqual(got, at_zero)
        # 缺少 battle/terrain 与畸形岩石条目时不抛错。
        no_battle = FakeGame("pass", phase=1.0, mode="report", hp=6)
        del no_battle.battle
        draw_outposts(no_battle)
        bad_rocks = FakeGame(
            "citadel",
            phase=1.0,
            index=1,
            with_terrain=False,
            rocks=((3, 3), ("x", 2), (None,), (4, 4, 4), (99, 99)),
        )
        bad_rocks.spec.classic_rocks = ((3, 3), ("x", 2), (None,), (99, 99))
        before = _bytes(bad_rocks.s)
        draw_outposts(bad_rocks)
        after = _bytes(bad_rocks.s)
        pts = _diff_points(before, after, CANVAS_W, SLOT)
        allowed = _citadel_rock_rects(bad_rocks, ((3, 3),)) + _citadel_portal_boxes(bad_rocks)
        self.assertFalse(_outside_rects(pts, allowed))


if __name__ == "__main__":
    unittest.main()
