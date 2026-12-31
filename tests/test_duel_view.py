"""双案同步对比视图的无窗口测试：缓存、只读、同步拍号、绘制边界与中文宽度控制。"""

import copy
import math
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"

import pygame as pg

from emberhold import art
from emberhold import duel_view as dv
from emberhold.agent import Decision
from emberhold.config import HP, START, compact_order, get_map_spec
from emberhold.modifiers import get_modifier
from emberhold.reports import Battle
from emberhold.simulation import Field, Result
from emberhold.terrain import CLASSIC_MAP, default_map


def _make_classic_battle(modifier="none", rival_short=False):
    """构造包含四类建筑、三入口路线与真实战报帧的确定性测试战报。"""
    terrain = CLASSIC_MAP
    board = {
        (5, 6): 0,
        (6, 6): 1,
        (7, 6): 2,
        (4, 7): 3,
        (9, 7): 0,
        (10, 7): 1,
        (8, 6): 2,
    }
    mod = get_modifier(modifier)
    field = Field(board, terrain=terrain, modifier=mod)
    mid = tuple((x, 8) for x in range(16))
    north = field.find_route((0, 2), 0.2) or mid
    south = field.find_route((0, 13), 0.4) or mid
    team = (
        compact_order(0, mid),
        compact_order(0, mid, delay=2),
        compact_order(1, mid),
        compact_order(2, north),
        compact_order(0, south),
        compact_order(0, south, delay=4, rally=1),
        compact_order(1, south),
    )
    if rival_short:
        rival = (compact_order(0, mid),)
    else:
        rival = (
            compact_order(0, north),
            compact_order(0, south),
            compact_order(1, south),
            compact_order(2, mid),
            compact_order(0, mid, delay=3),
        )
    actual = field.simulate(team, True, HP)
    alternative = field.simulate(rival, True, HP)
    decision = Decision(team, actual.damage, rival, alternative.damage, 8, 3, 12)
    battle = Battle(
        board,
        HP,
        START,
        decision,
        actual,
        (dict(board), START),
        modifier=modifier,
    )
    return battle, terrain


def _make_citadel_battle():
    """构造 21×21 余烬中庭战报，用于验证大图缩放与四入口绘制。"""
    terrain = default_map(get_map_spec("citadel"))
    board = {}
    field = Field(board, terrain=terrain)
    paths = [
        path for gate in terrain.spec.gates if (path := field.find_route(gate, 0.0)) is not None
    ]
    team = tuple(compact_order(0, path) for path in paths)
    rival = tuple(compact_order(2, path) for path in paths)
    actual = field.simulate(team, True, HP)
    alternative = field.simulate(rival, True, HP)
    decision = Decision(team, actual.damage, rival, alternative.damage, 1, len(paths), 0)
    return Battle(board, HP, START, decision, actual, (dict(board), START)), terrain


def _recording_txt(real_txt, calls):
    """包装 art.txt，记录调用参数并原样绘制。"""

    def spy(surface, text, x, y, n=16, c=art.INK, b=False, anchor="left", maxw=None):
        calls.append({"text": str(text), "n": n, "c": c, "b": b, "anchor": anchor, "maxw": maxw})
        return real_txt(surface, text, x, y, n, c, b, anchor, maxw)

    return spy


class DuelViewTests(unittest.TestCase):
    """针对双案对比组件每项需求的定向测试。"""

    def setUp(self):
        art.font.cache_clear()
        art.label.cache_clear()
        pg.font.init()
        self.addCleanup(pg.font.quit)
        self.addCleanup(art.label.cache_clear)
        self.addCleanup(art.font.cache_clear)
        dv._RIVAL_CACHE.clear()
        dv._UNWEAKABLE_CACHE.clear()
        self.addCleanup(dv._RIVAL_CACHE.clear)
        self.addCleanup(dv._UNWEAKABLE_CACHE.clear)

    @staticmethod
    def _surface():
        return pg.Surface((1280, 800))

    def _assert_region_color(self, surface, rect, rgb):
        x, y, w, h = rect
        raw = pg.image.tobytes(surface.subsurface((x, y, w, h)), "RGB")
        self.assertEqual(raw, bytes(rgb) * (w * h))

    def test_draw_stays_strictly_inside_target_rect(self):
        """绘制只覆盖 (16,70,716,700)，矩形外所有像素保持原样。"""
        battle, terrain = _make_classic_battle()
        sentinel = (1, 2, 3)
        surface = self._surface()
        surface.fill(sentinel)

        dv.draw_duel(surface, battle, terrain, 0.0)

        x, y, w, h = dv.DUEL_RECT
        self.assertEqual(dv.DUEL_RECT, (16, 70, 716, 700))
        self._assert_region_color(surface, (0, 0, 1280, y), sentinel)
        self._assert_region_color(surface, (0, y + h, 1280, 800 - y - h), sentinel)
        self._assert_region_color(surface, (0, y, x, h), sentinel)
        self._assert_region_color(surface, (x + w, y, 1280 - x - w, h), sentinel)
        for point in ((x, y), (x + w - 1, y), (x, y + h - 1), (x + w - 1, y + h - 1)):
            self.assertNotEqual(tuple(surface.get_at(point)[:3]), sentinel)

    def test_rival_result_uses_field_once_per_battle_with_modifier(self):
        """备选仅用对应词条调用一次 Field.simulate(rival, True, hp)，按对象缓存。"""
        battle, terrain = _make_classic_battle(modifier="armored")
        mod = get_modifier("armored")
        expected = Field(battle.board, terrain=terrain, modifier=mod).simulate(
            battle.decision.rival, True, battle.hp
        )
        init_calls = []
        simulate_calls = []
        real_field = Field

        class SpyField(real_field):
            def __init__(self, *args, **kwargs):
                init_calls.append((args, kwargs))
                super().__init__(*args, **kwargs)

            def simulate(self, *args, **kwargs):
                simulate_calls.append((args, kwargs))
                return super().simulate(*args, **kwargs)

        surface = self._surface()
        with (
            patch.object(dv, "Field", SpyField),
            patch.object(dv, "get_modifier", wraps=get_modifier) as modifier_spy,
        ):
            dv.draw_duel(surface, battle, terrain, 0.0)
            dv.draw_duel(surface, battle, terrain, 2.0)

        self.assertEqual(len(init_calls), 1)
        field_args, field_kwargs = init_calls[0]
        self.assertEqual(len(field_args), 1)
        self.assertIs(field_args[0], battle.board)
        self.assertIs(field_kwargs["terrain"], terrain)
        self.assertEqual(field_kwargs["modifier"], mod)
        self.assertEqual(field_kwargs["modifier"].key, "armored")
        self.assertEqual(len(simulate_calls), 1)
        sim_args, sim_kwargs = simulate_calls[0]
        self.assertEqual(sim_kwargs, {})
        self.assertEqual(len(sim_args), 3)
        self.assertIs(sim_args[0], battle.decision.rival)
        self.assertIsNot(sim_args[0], battle.decision.team)
        self.assertIs(sim_args[1], True)
        self.assertEqual(sim_args[2], battle.hp)
        self.assertGreaterEqual(modifier_spy.call_count, 1)
        self.assertTrue(all(call.args == ("armored",) for call in modifier_spy.call_args_list))

        cached_ref, cached = dv._RIVAL_CACHE[id(battle)]
        self.assertIs(cached_ref(), battle)
        self.assertEqual(cached.damage, expected.damage)
        self.assertEqual(cached.leaks, expected.leaks)
        self.assertEqual(cached.frames, expected.frames)

        # 缓存按对象身份生效：内容相同的新 Battle 对象仍需各自推演一次。
        other, _ = _make_classic_battle(modifier="armored")
        with patch.object(dv, "Field", SpyField):
            dv.draw_duel(surface, other, terrain, 0.0)
        self.assertEqual(len(simulate_calls), 2)
        self.assertIs(simulate_calls[1][0][0], other.decision.rival)

    def test_actual_column_reads_battle_result_without_recomputing(self):
        """实战栏直接读取 battle.result，不重算 actual，也不改传给备选的参数。"""
        base, terrain = _make_classic_battle()
        battle = replace(base, result=Result(damage=9, leaks=2, frames=[]))
        simulate_calls = []
        real_field = Field

        class SpyField(real_field):
            def simulate(self, *args, **kwargs):
                simulate_calls.append((args, kwargs))
                return super().simulate(*args, **kwargs)

        calls = []
        with (
            patch.object(dv, "Field", SpyField),
            patch("emberhold.duel_view.txt", side_effect=_recording_txt(dv.txt, calls)),
        ):
            dv.draw_duel(self._surface(), battle, terrain, 0.0)

        self.assertEqual(len(simulate_calls), 1)
        self.assertIs(simulate_calls[0][0][0], battle.decision.rival)
        self.assertIsNot(simulate_calls[0][0][0], battle.decision.team)
        final_lines = [c["text"] for c in calls if c["text"].startswith("终局")]
        self.assertEqual(len(final_lines), 2)
        self.assertIn("损血 -9", final_lines[0])
        self.assertIn("突破 2", final_lines[0])

    def test_draw_is_read_only_for_battle_decision_and_terrain(self):
        """多次绘制前后 Battle、Decision、Result、Board 与地形完全不变。"""
        battle, terrain = _make_classic_battle(modifier="fog")
        battle_before = copy.deepcopy(battle)
        terrain_before = copy.deepcopy(terrain)
        attrs_before = set(vars(battle))
        board_obj = battle.board
        result_obj = battle.result
        team_obj = battle.decision.team
        rival_obj = battle.decision.rival
        adj_obj = terrain.adj
        frames_obj = battle.result.frames
        frames_before = [tuple(frame.before) for frame in frames_obj]

        surface = self._surface()
        dv.draw_duel(surface, battle, terrain, 0.0)
        dv.draw_duel(surface, battle, terrain, 1.3)
        dv.draw_duel(surface, battle, terrain, dv.TICK_SECONDS * 5)

        self.assertEqual(battle, battle_before)
        self.assertEqual(terrain, terrain_before)
        self.assertEqual(set(vars(battle)), attrs_before)
        self.assertIs(battle.board, board_obj)
        self.assertIs(battle.result, result_obj)
        self.assertIs(battle.decision.team, team_obj)
        self.assertIs(battle.decision.rival, rival_obj)
        self.assertIs(terrain.adj, adj_obj)
        self.assertIs(battle.result.frames, frames_obj)
        self.assertEqual([tuple(frame.before) for frame in frames_obj], frames_before)

    def test_shared_tick_loop_unit_positions_and_shorter_side(self):
        """双栏共用同一循环拍号；单位取当拍帧位置，较短一栏结束后保持终局。"""
        battle, terrain = _make_classic_battle(rival_short=True)
        actual_frames = battle.result.frames
        rival_result = dv._rival_result(battle, terrain)
        rival_frames = rival_result.frames
        self.assertGreater(len(actual_frames), len(rival_frames))
        self.assertGreater(len(rival_frames), 0)
        total = dv._loop_ticks(actual_frames, rival_frames)
        self.assertEqual(total, len(actual_frames))

        self.assertEqual(dv._sync_tick(0.0, total), 0)
        self.assertEqual(dv._sync_tick(dv.TICK_SECONDS * 1.5, total), 1)
        self.assertEqual(dv._sync_tick(dv.TICK_SECONDS * (total - 1), total), total - 1)
        self.assertEqual(dv._sync_tick(dv.TICK_SECONDS * total, total), 0)
        for bad in (-5.0, math.nan, math.inf, -math.inf, None, "bad"):
            self.assertEqual(dv._sync_tick(bad, total), 0)

        units0, damage0, kills0, leaks0 = dv._snapshot(actual_frames, battle.result, 0, battle.hp)
        expected_before0 = [
            (idx, kind, cell, health)
            for idx, kind, cell, health in sorted(actual_frames[0].before, key=lambda x: x[0])
        ]
        self.assertEqual(units0, expected_before0)
        self.assertEqual((damage0, kills0, leaks0), (0, 0, 0))

        units2, damage2, kills2, leaks2 = dv._snapshot(actual_frames, battle.result, 2, battle.hp)
        expected_before2 = [
            (idx, kind, cell, health)
            for idx, kind, cell, health in sorted(actual_frames[2].before, key=lambda x: x[0])
        ]
        self.assertEqual(units2, expected_before2)
        self.assertEqual(damage2, min(actual_frames[1].damage, battle.hp))
        self.assertEqual(kills2, sum(1 for fr in actual_frames[:2] for shot in fr.shots if shot[3]))
        self.assertEqual(leaks2, sum(len(fr.events) for fr in actual_frames[:2]))

        tick_over = len(rival_frames)
        self.assertLess(tick_over, total)
        units_done, damage_done, kills_done, leaks_done = dv._snapshot(
            rival_frames, rival_result, tick_over, battle.hp
        )
        self.assertEqual(units_done, [])
        self.assertEqual(damage_done, min(rival_result.damage, battle.hp))
        self.assertEqual(kills_done, sum(1 for fr in rival_frames for shot in fr.shots if shot[3]))
        self.assertEqual(leaks_done, rival_result.leaks)

        surface = self._surface()
        unit_draws = []
        real_draw_units = dv._draw_units

        def spy_units(layer, units, geom):
            unit_draws.append(list(units))
            return real_draw_units(layer, units, geom)

        with patch.object(dv, "_draw_units", side_effect=spy_units):
            dv.draw_duel(surface, battle, terrain, 0.0)
        self.assertEqual(len(unit_draws), 2)
        self.assertEqual(unit_draws[0], expected_before0)
        self.assertEqual(
            unit_draws[1],
            [
                (idx, kind, cell, health)
                for idx, kind, cell, health in sorted(rival_frames[0].before, key=lambda x: x[0])
            ],
        )

        dv.draw_duel(surface, battle, terrain, 0.0)
        frame_zero = pg.image.tobytes(surface, "RGB")
        dv.draw_duel(surface, battle, terrain, dv.TICK_SECONDS)
        frame_one = pg.image.tobytes(surface, "RGB")
        self.assertNotEqual(frame_zero, frame_one)
        dv.draw_duel(surface, battle, terrain, dv.TICK_SECONDS * total)
        self.assertEqual(pg.image.tobytes(surface, "RGB"), frame_zero)

        calls = []
        real_txt = dv.txt
        with patch("emberhold.duel_view.txt", side_effect=_recording_txt(real_txt, calls)):
            dv.draw_duel(surface, battle, terrain, dv.TICK_SECONDS * tick_over)
        self.assertIn(f"同步第 {tick_over + 1} / {total} 拍", [c["text"] for c in calls])

        # 非法/负秒数安全回到第 0 拍；无帧结果也能给出终局快照。
        for bad_seconds in (None, -3.0, math.nan, math.inf):
            dv.draw_duel(surface, battle, terrain, bad_seconds)
            self.assertEqual(pg.image.tobytes(surface, "RGB"), frame_zero)
        self.assertEqual(
            dv._snapshot([], Result(4, 1, []), 0, battle.hp),
            ([], 4, 0, 1),
        )

    def test_maps_show_towers_rocks_gates_core_and_real_routes(self):
        """左右栏各自画全塔位/障碍/城门/炉心，并绘制实战与备选各自的真实路径。"""
        battle, terrain = _make_classic_battle()
        surface = self._surface()
        tower_calls = []
        core_calls = []
        portal_calls = []
        rock_calls = []
        line_calls = []
        real_tower = dv.tower
        real_core = dv.core
        real_portal = dv.portal
        real_rock = dv._draw_rock
        real_lines = dv.pg.draw.lines

        def spy_tower(*args, **kwargs):
            tower_calls.append(args)
            return real_tower(*args, **kwargs)

        def spy_core(*args, **kwargs):
            core_calls.append((args, kwargs))
            return real_core(*args, **kwargs)

        def spy_portal(*args, **kwargs):
            portal_calls.append((args, kwargs))
            return real_portal(*args, **kwargs)

        def spy_rock(*args, **kwargs):
            rock_calls.append(args)
            return real_rock(*args, **kwargs)

        def spy_lines(*args, **kwargs):
            line_calls.append(args)
            return real_lines(*args, **kwargs)

        with (
            patch.object(dv, "tower", side_effect=spy_tower),
            patch.object(dv, "core", side_effect=spy_core),
            patch.object(dv, "portal", side_effect=spy_portal),
            patch.object(dv, "_draw_rock", side_effect=spy_rock),
            patch.object(dv.pg.draw, "lines", side_effect=spy_lines),
        ):
            dv.draw_duel(surface, battle, terrain, 0.0)

        kinds = [args[3] for args in tower_calls]
        board_count = len(battle.board)
        self.assertEqual(len(kinds), board_count * 2)
        self.assertEqual(sorted(kinds[:board_count]), sorted(battle.board.values()))
        self.assertEqual(sorted(kinds[board_count:]), sorted(battle.board.values()))
        self.assertEqual(set(kinds), {0, 1, 2, 3})
        self.assertEqual(len(core_calls), 2)
        self.assertEqual(len(portal_calls), 2 * len(terrain.spec.gates))
        self.assertEqual(len(rock_calls), 2 * len(terrain.rocks))

        left_geom = dv._Geometry(
            dv._MARGIN + (dv._COL_W - dv._MAP_AREA_W) // 2, dv._MAP_TOP, terrain.spec.size
        )
        right_col = dv._MARGIN + dv._COL_W + dv._GAP
        right_geom = dv._Geometry(
            right_col + (dv._COL_W - dv._MAP_AREA_W) // 2, dv._MAP_TOP, terrain.spec.size
        )
        route_calls = [
            (args[1], tuple(tuple(p) for p in args[3]))
            for args in line_calls
            if args[1] in (art.GOLD, art.CYAN)
        ]
        expected_routes = []
        for team, geom, color in (
            (battle.decision.team, left_geom, art.GOLD),
            (battle.decision.rival, right_geom, art.CYAN),
        ):
            for path in dv._unique_routes(team):
                expected_routes.append((color, tuple(geom.pixel(cell) for cell in path)))
        self.assertEqual(route_calls, expected_routes)
        self.assertEqual(
            sum(1 for color, _ in route_calls if color == art.GOLD),
            len(dv._unique_routes(battle.decision.team)),
        )
        self.assertEqual(
            sum(1 for color, _ in route_calls if color == art.CYAN),
            len(dv._unique_routes(battle.decision.rival)),
        )

        # 深靛底色、暖金/青色双栏标识与两栏不同的缩略地图。
        x0, y0 = dv.DUEL_RECT[:2]
        self.assertEqual(
            tuple(surface.get_at((x0 + 24, y0 + 62))[:3]), tuple(pg.Color(dv._BACKDROP)[:3])
        )
        self.assertEqual(
            tuple(surface.get_at((x0 + 100, y0 + dv._CARD_TOP + 1))[:3]),
            tuple(pg.Color(art.GOLD)[:3]),
        )
        self.assertEqual(
            tuple(surface.get_at((x0 + right_col + 100, y0 + dv._CARD_TOP + 1))[:3]),
            tuple(pg.Color(art.CYAN)[:3]),
        )
        left_map = pg.Rect(x0 + left_geom.x, y0 + left_geom.y, left_geom.span, left_geom.span)
        right_map = pg.Rect(x0 + right_geom.x, y0 + right_geom.y, right_geom.span, right_geom.span)
        self.assertNotEqual(
            pg.image.tobytes(surface.subsurface(left_map), "RGB"),
            pg.image.tobytes(surface.subsurface(right_map), "RGB"),
        )

    def test_text_uses_art_txt_width_limits_and_exact_hint(self):
        """所有文字（含中文）都经 art.txt 传入 maxw 截断，底部提示文案逐字一致。"""
        battle, terrain = _make_classic_battle()
        calls = []
        real_txt = dv.txt
        long_formation = "斥候×99  " + "重甲×88  " * 40 + "幽影×77"
        with (
            patch("emberhold.duel_view.txt", side_effect=_recording_txt(real_txt, calls)),
            patch.object(dv, "describe", return_value=long_formation),
        ):
            dv.draw_duel(self._surface(), battle, terrain, 0.0)

        texts = [c["text"] for c in calls]
        for required in (
            "双案同步对比",
            "实战",
            "备选",
            "真实战报回放",
            "同词条复演",
            "真实路线",
            "塔位",
            "岩石",
            "入口",
            "炉心",
            "再次按 V 返回战场",
        ):
            self.assertIn(required, texts)
        self.assertTrue(any("损血" in text for text in texts))
        self.assertTrue(any("击杀" in text for text in texts))
        self.assertTrue(any("编队" in text for text in texts))
        self.assertEqual(texts.count("再次按 V 返回战场"), 1)

        for call in calls:
            self.assertIsNotNone(call["maxw"], msg=f"未传 maxw: {call['text']!r}")
            self.assertGreater(call["maxw"], 0)
            effective = art.truncate_text(call["text"], call["n"], call["b"], call["maxw"])
            width = art.font(call["n"], call["b"]).size(effective)[0]
            self.assertLessEqual(width, call["maxw"], msg=f"文本过宽: {call['text']!r}")

        formation_calls = [c for c in calls if c["text"].startswith("编队")]
        self.assertEqual(len(formation_calls), 2)
        for call in formation_calls:
            self.assertEqual(call["maxw"], dv._COL_W - 32)
            truncated = art.truncate_text(call["text"], call["n"], call["b"], call["maxw"])
            self.assertTrue(truncated.endswith("…"))
            self.assertLess(len(truncated), len(call["text"]))
            width = art.font(call["n"], call["b"]).size(truncated)[0]
            self.assertLessEqual(width, call["maxw"])

    def test_citadel_21_map_fits_and_uses_all_four_gates(self):
        """21×21 余烬中庭同样完整落在双栏卡片内，并画出四入口与炉心。"""
        battle, terrain = _make_citadel_battle()
        self.assertEqual(terrain.spec.size, 21)
        surface = self._surface()
        sentinel = (7, 8, 9)
        surface.fill(sentinel)
        portal_calls = []
        core_calls = []
        real_portal = dv.portal
        real_core = dv.core

        def spy_portal(*args, **kwargs):
            portal_calls.append(args)
            return real_portal(*args, **kwargs)

        def spy_core(*args, **kwargs):
            core_calls.append(args)
            return real_core(*args, **kwargs)

        with (
            patch.object(dv, "portal", side_effect=spy_portal),
            patch.object(dv, "core", side_effect=spy_core),
        ):
            dv.draw_duel(surface, battle, terrain, 0.0)

        self.assertEqual(len(portal_calls), 2 * 4)
        self.assertEqual(len(core_calls), 2)
        geom_left = dv._Geometry(0, 0, 21)
        self.assertEqual((geom_left.cell, geom_left.span), (15, 315))
        self.assertLessEqual(geom_left.span, dv._COL_W - 12)
        x, y, w, h = dv.DUEL_RECT
        self._assert_region_color(surface, (0, y + h, 1280, 800 - y - h), sentinel)
        self._assert_region_color(surface, (x + w, y, 1280 - x - w, h), sentinel)
        self.assertNotEqual(tuple(surface.get_at((x + w // 2, y + h // 2))[:3]), sentinel)


if __name__ == "__main__":
    unittest.main()
