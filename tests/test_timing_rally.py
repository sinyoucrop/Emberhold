"""个体错峰延迟出发（delay）与射程外协同集结（rally）的确定性模拟与回放测试。"""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.agent import Decision
from emberhold.art import font, label
from emberhold.config import (
    CITADEL_SPEC,
    HP,
    MAX_RALLY_GROUPS,
    MAX_SPAWN_DELAY,
    MORTAR_SPLASH_RATIO,
    START,
    TOWERS,
    Order,
    compact_order,
    normalize_order,
)
from emberhold.game import Game
from emberhold.reports import Battle, load, save
from emberhold.rules import price, validate
from emberhold.simulation import Field, effective_damage
from emberhold.terrain import CITADEL_MAP


class TimingAndRallyTests(unittest.TestCase):
    """覆盖 Order 兼容校验、错峰防迫击炮溅射、射程外等重甲合流、放行边界、战报往返与动画绘制。"""

    def test_order_normalization_and_validation_boundaries(self):
        """二元组与 Order 均可规范化并计价；非法 delay / rally 与 bool 冒充整数须被拒绝。"""
        path = Field({}).routes()[0]
        self.assertEqual(normalize_order((0, path)), Order(0, path, 0, 0))
        self.assertEqual(compact_order(0, path, 0, 0), (0, path))
        self.assertEqual(compact_order(0, path, 2, 1), Order(0, path, 2, 1))

        valid_team = (Order(0, path, delay=0, rally=1), Order(0, path, delay=2, rally=1))
        validate({}, 0, valid_team)
        self.assertEqual(price(valid_team), 16)

        bad_orders = [
            Order(0, path, delay=-1, rally=0),
            Order(0, path, delay=MAX_SPAWN_DELAY + 1, rally=0),
            Order(0, path, delay=True, rally=0),  # type: ignore[arg-type]
            Order(0, path, delay=0, rally=-1),
            Order(0, path, delay=0, rally=MAX_RALLY_GROUPS + 1),
            Order(0, path, delay=0, rally=False),  # type: ignore[arg-type]
        ]
        for bad in bad_orders:
            with self.subTest(order=bad):
                with self.assertRaises(ValueError):
                    validate({}, 0, (bad,))

    def test_delay_stagger_avoids_mortar_splash(self):
        """同路齐发会被迫击炮 1 格溅射波及；错峰拉开 >= 3 格后全程零溅射，突破伤害严格提升。"""
        # 1. 斥候错峰 3 拍（大于迫击炮 1 格溅射半径）：验证零溅射与 pending_gates 标记（3 斥候=24，使用第 2 波预算 30）。
        board = {(4, 8): 2}
        field = Field(board)
        mid_path = next(p for p in field.routes() if p[0] == (0, 8))
        bunched_scouts = (
            Order(0, mid_path, delay=0),
            Order(0, mid_path, delay=0),
            Order(0, mid_path, delay=0),
        )
        staggered_scouts = (
            Order(0, mid_path, delay=0),
            Order(0, mid_path, delay=3),
            Order(0, mid_path, delay=6),
        )
        validate(board, 1, bunched_scouts)
        validate(board, 1, staggered_scouts)
        res_bunched_scouts = field.simulate(bunched_scouts, record=True)
        res_staggered_scouts = field.simulate(staggered_scouts, record=True)
        self.assertEqual(len(res_bunched_scouts.frames[0].shots), 3)
        self.assertTrue(all(len(frame.shots) <= 1 for frame in res_staggered_scouts.frames))
        self.assertIn((0, 8), res_staggered_scouts.frames[0].pending_gates)

        # 2. 三迫击炮扼守中门前段：3 幽影（54 <= 68）齐发被溅射全灭（0 伤），错峰避开装填拍零溅射并突破 2 人（6 伤）。
        mortar_trio = {(1, 4): 2, (0, 12): 2, (3, 6): 2}
        pair_field = Field(mortar_trio)
        pair_path = pair_field.find_route((0, 8), weight=0.0)
        assert pair_path is not None
        bunched_shadows = tuple(Order(2, pair_path, delay=0) for _ in range(3))
        staggered_shadows = tuple(Order(2, pair_path, delay=d) for d in (0, 1, 4))
        validate(mortar_trio, 5, bunched_shadows)
        validate(mortar_trio, 5, staggered_shadows)
        res_bunched = pair_field.simulate(bunched_shadows, record=True)
        res_staggered = pair_field.simulate(staggered_shadows, record=True)
        splash_dmg = effective_damage(int(TOWERS[2].damage * MORTAR_SPLASH_RATIO), 2, 2)
        bunched_splash = sum(1 for fr in res_bunched.frames for s in fr.shots if s[2] == splash_dmg)
        staggered_splash = sum(
            1 for fr in res_staggered.frames for s in fr.shots if s[2] == splash_dmg
        )
        self.assertGreater(bunched_splash, 0)
        self.assertEqual(staggered_splash, 0)
        self.assertEqual(res_bunched.damage, 0)
        self.assertGreater(res_staggered.damage, res_bunched.damage)

    def test_rally_waits_outside_range_and_syncs_with_heavy_on_even_tick(self):
        """斥候先到射程外安全格等待重甲，待重甲抵达后在偶数拍同步踏入防塔射程。"""
        board = {(12, 8): 0}  # 机枪塔射程 5，中门前段为安全区
        field = Field(board)
        mid_path = field.find_route((0, 8), weight=0.0)
        assert mid_path is not None
        r_step = field.rally_step(mid_path, 0)
        self.assertIsNotNone(r_step)
        assert r_step is not None
        self.assertGreaterEqual(r_step, 3)
        self.assertEqual(field.cover[mid_path[r_step]], [])
        self.assertTrue(field.cover[mid_path[r_step + 1]])

        team = (
            Order(1, mid_path, delay=0, rally=1),  # 0: 重甲
            Order(0, mid_path, delay=0, rally=1),  # 1: 斥候
        )
        validate(board, 2, team)
        res = field.simulate(team, record=True)

        # 斥候必曾进入射程外等待态，且等待期间未受到任何攻击。
        wait_ticks = [t for t, fr in enumerate(res.frames) if 1 in fr.waiting]
        self.assertTrue(wait_ticks)
        for t in wait_ticks:
            self.assertFalse(any(shot[1] == 1 for shot in res.frames[t].shots))
            self.assertEqual(res.frames[t].after[1][0], mid_path[r_step])

        # 找到两人首次踏入射程格 (r_step + 1) 的拍号：须为同一偶数拍。
        enter_tick_heavy = next(
            t
            for t, fr in enumerate(res.frames)
            if 0 in fr.after and fr.after[0][0] == mid_path[r_step + 1]
        )
        enter_tick_scout = next(
            t
            for t, fr in enumerate(res.frames)
            if 1 in fr.after and fr.after[1][0] == mid_path[r_step + 1]
        )
        self.assertEqual(enter_tick_heavy, enter_tick_scout)
        self.assertEqual(enter_tick_heavy % 2, 0)

    def test_shadow_stops_precisely_at_rally_step_without_overshoot(self):
        """每拍走 2 格的幽影接近奇数下标安全格时应精确停靠，不得越界踏入火力网。"""
        board = {(12, 8): 0}
        field = Field(board)
        mid_path = field.find_route((0, 8), weight=0.0)
        assert mid_path is not None
        r_step = field.rally_step(mid_path, 2)
        assert r_step is not None

        team = (
            Order(1, mid_path, delay=0, rally=1),  # 重甲
            Order(2, mid_path, delay=0, rally=1),  # 幽影
        )
        validate(board, 3, team)
        res = field.simulate(team, record=True)

        shadow_wait_ticks = [t for t, fr in enumerate(res.frames) if 1 in fr.waiting]
        self.assertTrue(shadow_wait_ticks)
        for t in shadow_wait_ticks:
            self.assertEqual(res.frames[t].after[1][0], mid_path[r_step])
            self.assertFalse(any(shot[1] == 1 for shot in res.frames[t].shots))

    def test_rally_releases_when_ally_dies_and_no_deadlock(self):
        """同组慢兵半路被远程塔击杀时，快兵应自动解除等待继续推进，绝不死锁。"""
        # 北门前布两座强火力击杀北路慢兵；南门后段放一座机枪塔让南门斥候在射程外集结。
        board = {(2, 2): 1, (3, 2): 1, (13, 13): 0}
        field = Field(board)
        north_path = field.find_route((0, 2), weight=0.0)
        south_path = field.find_route((0, 13), weight=0.0)
        assert north_path is not None and south_path is not None

        # 北门派脆弱斥候（入口附近会被双狙击杀），南门派斥候同属 rally=1。
        team = (
            Order(0, north_path, delay=0, rally=1),
            Order(0, south_path, delay=0, rally=1),
        )
        validate(board, 0, team)
        res = field.simulate(team, record=True)
        # 北路斥候阵亡后，南路斥候应继续推进并最终结束模拟（无死锁）。
        self.assertLess(len(res.frames), 40)
        self.assertTrue(res.frames)

        # 单兵携带 rally=1 不应原地空等。
        solo = (Order(0, south_path, delay=0, rally=1),)
        solo_res = field.simulate(solo, record=True)
        self.assertFalse(any(fr.waiting for fr in solo_res.frames))

    def test_reports_roundtrip_with_delay_rally_and_tamper_checks(self):
        """带 delay/rally 的战报可完整存读重演；不含时序指令时保持经典精简格式；非法值被拦截。"""
        board = {(10, 6): 0}
        field = Field(board, terrain=CITADEL_MAP)
        north_path = field.find_route((10, 0), weight=0.0)
        assert north_path is not None

        team = (
            Order(1, north_path, delay=0, rally=1),
            Order(0, north_path, delay=2, rally=1),
            Order(0, north_path, delay=4, rally=0),
        )
        rival = ((0, north_path), (0, north_path))
        validate(board, 0, team, terrain=CITADEL_MAP)
        validate(board, 0, rival, terrain=CITADEL_MAP)

        res = field.simulate(team, record=True, hp=HP)
        alt = field.simulate(rival, record=False, hp=HP)
        # 保证 forecast >= comparison_damage 符合战报不变量。
        if res.damage < alt.damage:
            team, rival = rival, team
            res = field.simulate(team, record=True, hp=HP)
            alt = field.simulate(rival, record=False, hp=HP)
        decision = Decision(team, res.damage, rival, alt.damage, 2, 4, 1)
        battle = Battle(
            board,
            HP,
            CITADEL_SPEC.start_cash,
            decision,
            res,
            (dict(board), CITADEL_SPEC.start_cash),
            map_key=CITADEL_SPEC.key,
        )

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            saved = save([battle], root)
            raw = json.loads(saved.read_text(encoding="utf8"))
            self.assertEqual(raw[0]["map"], "citadel")
            self.assertEqual(raw[0]["orders"][0]["rally"], 1)
            self.assertNotIn("delay", raw[0]["orders"][0])
            self.assertEqual(raw[0]["orders"][1]["delay"], 2)
            self.assertEqual(raw[0]["orders"][1]["rally"], 1)
            self.assertNotIn("rally", raw[0]["orders"][2])

            loaded = load(saved)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].decision.team, team)
            self.assertEqual(loaded[0].result, res)

            # 篡改非法 delay / rally 类型与范围均须抛出 ValueError。
            for label_name, key, val in [
                ("bool_delay", "delay", True),
                ("neg_delay", "delay", -1),
                ("over_delay", "delay", MAX_SPAWN_DELAY + 1),
                ("bool_rally", "rally", False),
                ("over_rally", "rally", MAX_RALLY_GROUPS + 1),
            ]:
                with self.subTest(case=label_name):
                    tampered = copy.deepcopy(raw)
                    tampered[0]["orders"][0][key] = val
                    p = root / f"{label_name}.json"
                    p.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf8")
                    with self.assertRaises(ValueError):
                        load(p)

    def test_headless_animation_with_waiting_spread_and_pending(self):
        """无窗口渲染含射程外集结等待环、延迟待发徽章与同格多单位散开的完整动画帧。"""
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

        with patch("emberhold.game.save"):
            g = Game(classic=True, map_key="citadel")
            g.board = {(10, 6): 0}
            field = Field(g.board, terrain=g.terrain)
            north_path = field.find_route((10, 0), weight=0.0)
            assert north_path is not None
            team = (
                Order(1, north_path, delay=0, rally=1),
                Order(0, north_path, delay=0, rally=1),
                Order(0, north_path, delay=0, rally=1),
                Order(0, north_path, delay=4, rally=0),
            )
            res = field.simulate(team, record=True, hp=HP)
            decision = Decision(team, res.damage, team, res.damage, 1, 4, 1)
            g.history = [
                Battle(
                    dict(g.board),
                    HP,
                    START,
                    decision,
                    res,
                    (dict(g.board), START),
                    map_key=g.map_key,
                )
            ]
            g.index = 0
            g.start_play()
            for tick in range(len(res.frames)):
                for frac in (0.1, 0.5, 0.85):
                    g.frame = tick + frac
                    g.draw()


if __name__ == "__main__":
    unittest.main()
