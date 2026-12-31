"""防线压力样本、选址与购买语义的无窗口回归测试。"""

import random
import unittest
from unittest.mock import patch

from emberhold.advisor import (
    Advisor,
    Comparison,
    Placement,
    best_by_kind,
    preview_purchase,
)
from emberhold.config import (
    ALL_MAP_SPECS,
    CLASSIC_SPEC,
    HP,
    TOWERS,
    get_map_spec,
    normalize_order,
)
from emberhold.defense_probes import Drill, GatePressure, Pressure
from emberhold.modifiers import ALL_MODIFIERS, get_modifier
from emberhold.rules import build_error, price, validate
from emberhold.simulation import Field
from emberhold.terrain import CLASSIC_MAP, generate_map


class DrillTests(unittest.TestCase):
    def test_classic_opening(self):
        """空场首波预算 25 下，4 斥候齐发/错峰各造成 8 点，单重甲造成 7 点。"""
        result = Drill(0, 12).measure({})
        self.assertEqual(result.case_count, 9)
        self.assertEqual([g.losses for g in result.gates], [(8, 8, 7)] * 3)
        self.assertEqual(result.rank, (0, 8, 69))
        self.assertAlmostEqual(result.mean, 23 / 3)

    def test_attack_profiles_are_legal(self):
        """所有地图和合法词条下，费用、解锁和延迟均符合裁判规则。"""
        for spec in ALL_MAP_SPECS:
            terrain = generate_map(62, spec=spec)
            path = Field({}, terrain).find_route(spec.gates[0], 0)
            for mod in ALL_MODIFIERS:
                for wave in range(mod.min_wave, len(spec.budget)):
                    with self.subTest(map=spec.key, mod=mod.key, wave=wave):
                        drill = Drill(wave, HP, terrain, mod)
                        present = set()
                        for probe in drill.probes:
                            team = probe.deploy(path, path)
                            validate({}, wave, team, terrain, mod)
                            self.assertLessEqual(price(team, mod), drill.budget)
                            present.update(probe.kinds)
                        self.assertEqual(2 in present, wave >= 2)

    def test_shadow_does_not_drag_ground_units_through_wall(self):
        board = {(4, 7): 3, (4, 8): 3, (4, 9): 3}
        drill = Drill(2, HP)
        field = Field(board)
        crossed = False
        for gate in CLASSIC_SPEC.gates:
            for pair in drill.paths(field, gate):
                for probe in drill.probes:
                    team = probe.deploy(*pair)
                    validate(board, 2, team)
                    for raw in team:
                        order = normalize_order(raw)
                        if set(order.path) & board.keys():
                            crossed = True
                            self.assertEqual(order.kind, 2)
        self.assertTrue(crossed)

    def test_damage_matches_recorded_simulation(self):
        """浓雾、电磁、溅射、错峰等均由同一个战斗模拟器执行。"""
        board = {(4, 6): 1, (11, 10): 2}
        for mod in ALL_MODIFIERS:
            with self.subTest(mod=mod.key):
                drill = Drill(3, 9, modifier=mod)
                result = drill.measure(board)
                field = Field(board, modifier=mod)
                for gate in result.gates:
                    for i, probe in enumerate(drill.probes):
                        damage = max(
                            field.simulate(probe.deploy(*pair), record=True).damage
                            for pair in drill.paths(field, gate.gate)
                        )
                        self.assertEqual(gate.losses[i], damage)

    def test_reject_bad_wave_hp_and_disconnected_map(self):
        for wave, hp in [(0, True), (0, 0), (0, HP + 1), (-1, HP), (6, HP)]:
            with self.subTest(wave=wave, hp=hp), self.assertRaises(ValueError):
                Drill(wave, hp)
        with self.assertRaisesRegex(ValueError, "无法到达"):
            Drill(0, HP).measure({(0, 1): 3, (1, 2): 3, (0, 3): 3})


class PlacementTests(unittest.TestCase):
    def test_purchase_does_not_modify_input(self):
        board = {(4, 6): 1}
        builds = (Placement((4, 12), 1), Placement((7, 7), 0))
        cost = sum(item.cost for item in builds)
        updated, left = preview_purchase(board, cost, builds, CLASSIC_MAP)
        self.assertEqual(board, {(4, 6): 1})
        self.assertEqual(left, 0)
        self.assertEqual(updated, {(4, 6): 1, (4, 12): 1, (7, 7): 0})
        with self.assertRaisesRegex(ValueError, "金币不足"):
            preview_purchase(board, cost - 1, builds, CLASSIC_MAP)
        self.assertEqual(board, {(4, 6): 1})

    def test_combination_cannot_close_a_gate(self):
        """两项分别合法，组合封死入口时不得推荐，试算不留下第一项。"""
        board = {(0, 1): 3}
        advisor = Advisor(board, 100, 0, HP)
        a, b = Placement((0, 3), 3), Placement((1, 2), 0)
        singles = [advisor.compare(a), advisor.compare(b)]
        self.assertEqual(list(advisor.pairs(singles)), [])
        with self.assertRaisesRegex(ValueError, "不能封死"):
            advisor.compare(a, b)
        self.assertEqual(advisor.board, board)

    def test_barricade_limit(self):
        board = {(2, y): 3 for y in [2, 3, 6, 7, 8, 9]}
        advisor = Advisor(board, 100, 2, HP)
        self.assertTrue(all(p.kind != 3 for p in advisor.candidates(1)))
        self.assertIn("上限", advisor.reason(Placement((2, 10), 3)))

    def test_repeated_position_and_invalid_kind(self):
        advisor = Advisor({}, 100, 0, HP)
        advisor.compare(Placement((7, 7), 1))
        for kind in (True, -1, 4):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                advisor.compare(Placement((7, 7), kind))
        with self.assertRaises(ValueError):
            advisor.compare(Placement((7, 7), 2), Placement((7, 7), 0))
        self.assertEqual(advisor.at((14, 8)), [])
        self.assertEqual(advisor.at((2, 4)), [])

    def test_cash_filters_and_save_option(self):
        for cash in (0, 10, 14, TOWERS[0].cost - 1):
            with self.subTest(cash=cash):
                advisor = Advisor({}, cash, 0, HP)
                self.assertIsNone(advisor.recommend())
                self.assertTrue(all(p.cost <= cash for p in advisor.candidates()))
        self.assertEqual(
            [r.builds[0].kind for r in Advisor({}, TOWERS[0].cost, 0, HP).at((4, 6))], [0, 3]
        )

    def test_advisor_snapshot_and_cache(self):
        board = {(4, 6): 1}
        advisor = Advisor(board, 60, 0, HP)
        board.clear()
        placement = Placement((8, 8), 1)
        with patch.object(advisor.drill, "measure", wraps=advisor.drill.measure) as measure:
            first = advisor.compare(placement)
            self.assertIs(first, advisor.compare(placement))
            self.assertEqual(measure.call_count, 1)
        self.assertEqual(advisor.board, {(4, 6): 1})
        self.assertEqual(board, {})

    def test_bad_parameters(self):
        for value in [-1, True, 1.25]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                Advisor({}, value, 0, HP)
        advisor = Advisor({}, 100, 0, HP)
        with self.assertRaises(ValueError):
            advisor.candidates(0)
        with self.assertRaises(ValueError):
            list(advisor.pairs([], -1))
        with self.assertRaises(ValueError):
            advisor.compare()


class RankingTests(unittest.TestCase):
    def test_single_and_pair_budget(self):
        """确保组合次数有界且输出可以按顺序购买。"""
        for spec in ALL_MAP_SPECS:
            terrain = generate_map(77, spec=spec)
            advisor = Advisor({}, 98, 3, 12, terrain=terrain, modifier=get_modifier("emp"))
            singles = list(advisor.trials(2))
            pairs = list(advisor.pairs(singles, 4))
            self.assertTrue(0 < len(singles) <= 2 * len(TOWERS))
            self.assertEqual(len(pairs), 4)
            self.assertEqual(len(best_by_kind(singles)), len(TOWERS))
            for result in singles + pairs:
                board, left = preview_purchase({}, 98, result.builds, terrain)
                self.assertEqual(left, 98 - result.cost)
                self.assertEqual(len(board), len(result.builds))
                self.assertEqual(result.after, advisor.drill.measure(board))
            self.assertEqual(list(advisor.pairs(singles, 0)), [])

    def test_position_search_is_reproducible(self):
        board = {(4, 6): 1, (4, 12): 1}
        state = random.getstate()
        first = Advisor(board, 98, 2, HP)
        second = Advisor(dict(reversed(board.items())), 98, 2, HP)
        self.assertEqual(first.recommend(2), second.recommend(2))
        self.assertEqual(random.getstate(), state)
        for p in first.candidates():
            self.assertFalse(build_error(board, 98, p.cell, p.kind))

    def test_advisor_never_uses_enemy_decision(self):
        with patch("emberhold.agent.plan", side_effect=AssertionError("不应读取本波计划")):
            best = Advisor({}, 120, 0, HP).recommend()
        self.assertTrue(best.useful)
        self.assertLess(best.after.rank, best.before.rank)
        self.assertTrue(best.explain())

    def test_economy_does_not_trade_away_survival(self):
        def pressure(*losses):
            return Pressure((GatePressure((0, 2), "北门", losses),), 10)

        before = pressure(12, 9)
        cheap = Comparison((Placement((4, 6), 3),), before, pressure(9, 5))
        high = Comparison((Placement((7, 7), 1),), before, pressure(7, 4))
        fatal = Comparison((Placement((8, 8), 0),), before, pressure(10, 0))
        self.assertLess(high.order(), cheap.order())
        self.assertLess(cheap.order(True), high.order(True))
        self.assertLess(high.order(True), fatal.order(True))
        self.assertGreater(cheap.efficiency, high.efficiency)
        self.assertIn("失守", high.explain())

    def test_large_map_has_four_gate_rows(self):
        spec = get_map_spec("citadel")
        advisor = Advisor({}, 200, 2, 16, terrain=generate_map(45, spec=spec))
        self.assertEqual(tuple(g.name for g in advisor.before.gates), spec.gate_names)
        self.assertEqual(advisor.before.case_count, 16)
