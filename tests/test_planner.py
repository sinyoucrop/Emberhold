"""混合规划器回归：路线最优性、候选合法性、可复现性和真实试算预算。"""

import contextlib
import io
import unittest
from heapq import heappop, heappush
from unittest.mock import patch

from emberhold.agent import plan
from emberhold.config import CITADEL_SPEC, CORE, GATES, HP
from emberhold.modifiers import NONE_MODIFIER, get_modifier, roll_modifiers
from emberhold.rules import validate
from emberhold.simulation import Field
from emberhold.terrain import generate_map
from scripts.compare_planners import compare, main


def dijkstra_cost(field, gate, weight, shadow):
    """用不带启发项的 Dijkstra 独立计算最小代价，允许等价最优路径不同。"""
    risk = field._shadow_risk if shadow else field.risk
    queue = [(0.0, gate)]
    visited = set()
    while queue:
        cost, cell = heappop(queue)
        if cell == CORE:
            return cost
        if cell in visited:
            continue
        visited.add(cell)
        for nxt in field.terrain.adj[cell]:
            if nxt in risk and nxt not in visited:
                heappush(queue, (cost + 1 + weight * risk[cell], nxt))
    raise AssertionError("测试地图缺少通路")


class PlannerTests(unittest.TestCase):
    """覆盖经典图、障碍物混编、词条、搜索上限与遗传算法对照。"""

    def test_astar_matches_dijkstra(self):
        """比较三种风险偏好、三扇门、两个通行层和多个词条。"""
        board = {(4, 7): 3, (4, 8): 3, (4, 9): 3, (9, 7): 2, (12, 6): 1, (11, 10): 0}
        for mod in (NONE_MODIFIER, get_modifier("emp"), get_modifier("fog")):
            field = Field(board, modifier=mod)
            for shadow in (False, True):
                risk = field._shadow_risk if shadow else field.risk
                for weight in (0, 0.12, 1):
                    for gate in GATES:
                        path = field.find_route(gate, weight, pass_barricades=shadow)
                        self.assertIsNotNone(path)
                        validate(board, 2, ((2 if shadow else 0, path),), modifier=mod)
                        actual = sum(1 + weight * risk[p] for p in path[:-1])
                        self.assertAlmostEqual(actual, dijkstra_cost(field, gate, weight, shadow))

    def test_every_candidate_legal_and_counted(self):
        """连未入选的子代和直行对照也要合法；穿障幽影不得携带普通兵穿墙。"""
        board = {(4, 7): 3, (4, 8): 3, (4, 9): 3}
        simulate = Field.simulate
        for w, limit in [(2, 1), (2, 2), (2, 95), (2, 400), (5, 400)]:
            seen = set()

            def checked(field, team, **kwargs):
                validate(board, w, team)
                self.assertNotIn(team, seen)
                seen.add(team)
                return simulate(field, team, **kwargs)

            with patch.object(Field, "simulate", checked):
                d = plan(board, w, HP, limit)
            self.assertEqual(d.count, len(seen))
            self.assertLessEqual(d.count, limit)
            self.assertIn(d.team, seen)
            self.assertIn(d.rival, seen)
            self.assertGreaterEqual(d.forecast, d.alternative)
            if limit < 96:
                self.assertEqual(d.genetic_count, 0)
            else:
                self.assertGreater(d.genetic_count, 0)
                self.assertLessEqual(d.genetic_count, 48)

    def test_evolution_is_repeatable(self):
        """相同种子与局面不得因机器速度改变队伍、路线或候选数。"""
        board = {(11, 6): 1, (11, 10): 1, (12, 9): 2}
        for seed in (None, 2026):
            a, b = [
                plan(board, 4, HP, seed=seed, modifier=get_modifier("shadow_raid"))
                for _ in range(2)
            ]
            self.assertEqual(
                (a.team, a.rival, a.count, a.genetic_count),
                (b.team, b.rival, b.count, b.genetic_count),
            )
            self.assertGreater(a.genetic_count, 0)
        self.assertEqual(plan(board, 1, HP).genetic_count, 0)

    def test_genetic_comparison(self):
        """固定样本中遗传重组能找到原束搜索错过的混编方案。"""
        trial = list(compare(4))[-1]
        self.assertEqual(trial.wave, 6)
        self.assertEqual(trial.beam.genetic_count, 0)
        self.assertGreater(trial.hybrid.genetic_count, 0)
        self.assertGreater(trial.hybrid.forecast, trial.beam.forecast)

    def test_invalid_parameters(self):
        """无效的搜索预算、负波次或已结束对局应给出明确异常。"""
        for limit in [True, 0, -1, 2.5]:
            with self.assertRaises(ValueError):
                plan({}, 0, HP, limit)
        with self.assertRaises(ValueError):
            plan({}, -1, HP)
        with self.assertRaises(ValueError):
            plan({}, 0, 0)

    def test_compare_citadel_uses_map_spec(self):
        """余烬中庭对比须使用对应地图规格、词条与 600 队搜索上限。"""
        with patch("scripts.compare_planners.plan", wraps=plan) as spy_plan:
            trials = list(compare(1, map_key="citadel"))
        self.assertEqual([t.wave for t in trials], [3, 4, 5, 6])
        terrain = generate_map(1, spec=CITADEL_SPEC)
        mods = roll_modifiers(1, waves=len(CITADEL_SPEC.budget))
        for trial in trials:
            self.assertEqual(trial.beam.genetic_count, 0)
            self.assertGreater(trial.hybrid.genetic_count, 0)
            self.assertLessEqual(trial.beam.count, CITADEL_SPEC.max_plans)
            self.assertLessEqual(trial.hybrid.count, CITADEL_SPEC.max_plans)
            validate(
                trial.board,
                trial.wave - 1,
                trial.hybrid.team,
                terrain=terrain,
                modifier=mods[trial.wave - 1],
            )
        self.assertTrue(
            all(call.kwargs["limit"] == CITADEL_SPEC.max_plans for call in spy_plan.call_args_list)
        )

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            main(["--map", "citadel", "--start", "1", "--seeds", "1"])
        output = stdout.getvalue()
        self.assertIn("余烬中庭（citadel）", output)
        self.assertIn(f"最多 {CITADEL_SPEC.max_plans} 队", output)
