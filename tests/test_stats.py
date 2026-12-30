"""战报统计聚合模块的无窗口单元测试。"""

import dataclasses
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from emberhold.agent import Decision, plan
from emberhold.config import BUDGET, CLASSIC_SPEC, GATES, HP, INCOME, START, TOWERS, UNITS
from emberhold.reports import Battle, load, save
from emberhold.simulation import Field, Frame, Result
from emberhold.stats import summarize_match, summarize_wave
from scripts.balance import LAYOUTS


def _build_match(spec: list[tuple[int, int, int]]) -> list[Battle]:
    """按固定购买顺序模拟整局战斗，返回可用于统计验证的 Battle 列表。"""
    board: dict[tuple[int, int], int] = {}
    cash = START
    hp = HP
    queue = list(spec)
    history: list[Battle] = []
    for wave_idx in range(len(BUDGET)):
        opening = (dict(board), cash)
        while queue and cash >= TOWERS[queue[0][0]].cost:
            kind, x, y = queue.pop(0)
            board[x, y] = kind
            cash -= TOWERS[kind].cost
        decision = plan(board, wave_idx, hp)
        result = Field(board).simulate(decision.team, True, hp)
        history.append(Battle(dict(board), hp, cash, decision, result, opening))
        hp -= result.damage
        if not hp:
            break
        cash += INCOME
    return history


def _single_wave_battle() -> Battle:
    """构造一波空地标准 Battle，便于异常用例按字段就地替换。"""
    decision = plan({}, 0, HP)
    result = Field({}).simulate(decision.team, True, HP)
    return Battle({}, HP, START, decision, result, ({}, START))


class StatsTests(unittest.TestCase):
    """覆盖 summarize_wave 与 summarize_match 的统计口径、边界条件及非法输入拦截。"""

    def test_single_wave_overkill_barricade_and_tower_order(self):
        """验证标称含过杀伤害口径、路障保留零计数及按 (行, 列) 排序。"""
        board = {(2, 3): 2, (3, 2): 3, (1, 1): 3}
        path = next(p for p in Field(board).routes() if p[0] == GATES[0])
        team = ((0, path),)
        result = Field(board).simulate(team, record=True, hp=HP)
        decision = Decision(team, result.damage, team, result.damage, 1, 1, 5)
        battle = Battle(board, HP, START, decision, result, (dict(board), START))

        summary = summarize_wave(battle, 0)
        self.assertEqual(summary.wave, 1)
        self.assertEqual((summary.hp_before, summary.hp_after), (HP, HP))
        self.assertEqual(
            (summary.damage, summary.kills, summary.leaks, summary.ticks), (0, 1, 0, 1)
        )
        self.assertEqual((summary.cost, summary.budget), (UNITS[0].cost, BUDGET[0]))
        self.assertEqual(summary.gates, ("北门",))
        self.assertEqual(summary.unit_counts, {"斥候": 1, "重甲": 0, "幽影": 0})
        self.assertEqual([t.cell for t in summary.towers], [(1, 1), (3, 2), (2, 3)])
        barricade_a, barricade_b, mortar = summary.towers
        self.assertEqual((barricade_a.shots, barricade_a.damage, barricade_a.kills), (0, 0, 0))
        self.assertEqual((barricade_b.shots, barricade_b.damage, barricade_b.kills), (0, 0, 0))
        # 斥候生命为 30，迫击炮单发标称伤害为 30；统计须累加标称命中伤害。
        self.assertEqual(
            (mortar.name, mortar.shots, mortar.damage, mortar.kills),
            ("迫击炮", 1, TOWERS[2].damage, 1),
        )

    def test_multi_gate_order_and_match_outcomes_roundtrip(self):
        """验证入口按固定顺序去重、三类对局状态区分以及战报存读往返一致。"""
        routes = Field({}).routes()
        north_route = next(p for p in routes if p[0] == GATES[0])
        south_route = next(p for p in routes if p[0] == GATES[2])
        # 故意先放南门再放北门，且南门重复出现，验证输出按北门->南门去重。
        team = ((0, south_route), (0, north_route), (0, south_route))
        result = Field({}).simulate(team, record=True, hp=HP)
        decision = Decision(team, result.damage, team, result.damage, 1, len(routes), 3)
        multi_gate_battle = Battle({}, HP, START, decision, result, ({}, START))
        self.assertEqual(summarize_wave(multi_gate_battle, 0).gates, ("北门", "南门"))

        win_history = _build_match(LAYOUTS["双狙"])
        win_summary = summarize_match(win_history)
        self.assertEqual(win_summary.waves_played, len(BUDGET))
        self.assertEqual(win_summary.waves_cleared, len(BUDGET))
        self.assertTrue(win_summary.complete)
        self.assertTrue(win_summary.won)
        self.assertGreater(win_summary.final_hp, 0)
        self.assertEqual(win_summary.total_damage, HP - win_summary.final_hp)
        self.assertEqual(win_summary.total_budget, sum(BUDGET))
        self.assertEqual(win_summary.total_enemy_cost, sum(w.cost for w in win_summary.waves))
        self.assertEqual(
            win_summary.mean_ms,
            sum(w.ms for w in win_summary.waves) / len(win_summary.waves),
        )
        self.assertEqual(win_summary.max_ms, max(w.ms for w in win_summary.waves))

        defeat_history = _build_match(LAYOUTS["空地"])
        defeat_summary = summarize_match(defeat_history)
        self.assertTrue(defeat_summary.complete)
        self.assertFalse(defeat_summary.won)
        self.assertEqual(defeat_summary.final_hp, 0)
        self.assertEqual(defeat_summary.waves_cleared, defeat_summary.waves_played - 1)
        self.assertEqual(defeat_summary.total_damage, HP)

        partial_summary = summarize_match(win_history[:1])
        self.assertFalse(partial_summary.complete)
        self.assertFalse(partial_summary.won)
        self.assertEqual((partial_summary.waves_played, partial_summary.waves_cleared), (1, 1))

        with tempfile.TemporaryDirectory() as folder:
            output = save(win_history, Path(folder))
            self.assertEqual(summarize_match(load(output)), win_summary)

    def test_unrecorded_result_boundary(self):
        """关闭回放记录时 frames 为空，ticks/shots/kills 为 0 但其余结算指标仍准确。"""
        board = {(4, 6): 1}
        decision = plan(board, 0, HP)
        recorded = Field(board).simulate(decision.team, record=True, hp=HP)
        unrecorded = Field(board).simulate(decision.team, record=False, hp=HP)
        rec_sum = summarize_wave(
            Battle(board, HP, START, decision, recorded, (dict(board), START)), 0
        )
        raw_sum = summarize_wave(
            Battle(board, HP, START, decision, unrecorded, (dict(board), START)), 0
        )

        self.assertEqual((raw_sum.ticks, raw_sum.kills), (0, 0))
        self.assertTrue(all((t.shots, t.damage, t.kills) == (0, 0, 0) for t in raw_sum.towers))
        self.assertEqual(raw_sum.damage, rec_sum.damage)
        self.assertEqual(raw_sum.leaks, rec_sum.leaks)
        self.assertEqual(raw_sum.cost, rec_sum.cost)
        self.assertEqual(raw_sum.gates, rec_sum.gates)
        self.assertEqual(raw_sum.unit_counts, rec_sum.unit_counts)

    def test_rejects_invalid_inputs(self):
        """非法波次、空/超长对局、生命链断裂、非法编号或开火坐标均须抛出 ValueError。"""
        base = _single_wave_battle()
        for bad_wave in (True, False, -1, len(BUDGET)):
            with self.subTest(wave=bad_wave):
                with self.assertRaises(ValueError):
                    summarize_wave(base, bad_wave)

        with self.assertRaises(ValueError):
            summarize_match([])
        with self.assertRaises(ValueError):
            summarize_match([base] * (len(BUDGET) + 1))

        bad_wave_cases = [
            ("zero_hp", dataclasses.replace(base, hp=0)),
            ("bool_hp", dataclasses.replace(base, hp=True)),
            ("over_damage", dataclasses.replace(base, result=Result(HP + 1, 1, []))),
            ("negative_damage", dataclasses.replace(base, result=Result(-1, 0, []))),
            ("unknown_tower", dataclasses.replace(base, board={(4, 6): 99})),
            ("bool_tower", dataclasses.replace(base, board={(4, 6): True})),
            (
                "unknown_unit",
                dataclasses.replace(
                    base,
                    decision=dataclasses.replace(
                        base.decision, team=((99, base.decision.team[0][1]),)
                    ),
                ),
            ),
            (
                "bool_unit",
                dataclasses.replace(
                    base,
                    decision=dataclasses.replace(
                        base.decision, team=((True, base.decision.team[0][1]),)
                    ),
                ),
            ),
            (
                "empty_path",
                dataclasses.replace(
                    base,
                    decision=dataclasses.replace(base.decision, team=((0, ()),)),
                ),
            ),
            (
                "bad_gate",
                dataclasses.replace(
                    base,
                    decision=dataclasses.replace(base.decision, team=((0, ((1, 1), (2, 1))),)),
                ),
            ),
            (
                "shot_unknown_cell",
                dataclasses.replace(
                    base,
                    result=Result(0, 0, [Frame([], [((10, 10), 0, 14, False)], {}, [], 0)]),
                ),
            ),
            (
                "shot_from_barricade",
                dataclasses.replace(
                    base,
                    board={(4, 6): 3},
                    result=Result(0, 0, [Frame([], [((4, 6), 0, 14, False)], {}, [], 0)]),
                ),
            ),
            (
                "negative_shot_damage",
                dataclasses.replace(
                    base,
                    board={(4, 6): 0},
                    result=Result(0, 0, [Frame([], [((4, 6), 0, -5, False)], {}, [], 0)]),
                ),
            ),
            (
                "bool_shot_damage",
                dataclasses.replace(
                    base,
                    board={(4, 6): 0},
                    result=Result(0, 0, [Frame([], [((4, 6), 0, True, False)], {}, [], 0)]),
                ),
            ),
        ]
        for label, battle in bad_wave_cases:
            with self.subTest(case=label):
                with self.assertRaises(ValueError):
                    summarize_wave(battle, 0)

        win_history = _build_match(LAYOUTS["双狙"])
        broken_chain = [
            win_history[0],
            dataclasses.replace(
                win_history[1], hp=win_history[0].hp - win_history[0].result.damage - 1
            ),
        ]
        with self.assertRaises(ValueError):
            summarize_match(broken_chain)

        defeat_history = _build_match(LAYOUTS["空地"])
        with self.assertRaises(ValueError):
            summarize_match(defeat_history + [base])

    def test_tower_totals_match_frame_shots(self):
        """整局逐波各塔开火与击杀之和须与回放帧事件及总计严格一致。"""
        history = _build_match(LAYOUTS["双狙"])
        match_sum = summarize_match(history)
        for battle, wave_sum in zip(history, match_sum.waves):
            expected_shots = sum(len(frame.shots) for frame in battle.result.frames)
            self.assertEqual(sum(t.shots for t in wave_sum.towers), expected_shots)
            self.assertEqual(sum(t.kills for t in wave_sum.towers), wave_sum.kills)
        self.assertEqual(sum(w.kills for w in match_sum.waves), match_sum.total_kills)

    def test_summarize_match_uses_spec_budget(self):
        """summarize_match 按地图规格 budget 长度判定通关与上限，并拒绝混用地图。"""
        short_spec = dataclasses.replace(CLASSIC_SPEC, budget=BUDGET[:2])
        win_history = _build_match(LAYOUTS["双狙"])
        with patch("emberhold.stats.get_map_spec", return_value=short_spec):
            summary = summarize_match(win_history[:2])
            self.assertTrue(summary.complete)
            self.assertTrue(summary.won)
            with self.assertRaises(ValueError):
                summarize_match(win_history[:3])

        mixed = [win_history[0], dataclasses.replace(win_history[1], map_key="citadel")]
        with self.assertRaises(ValueError):
            summarize_match(mixed)


if __name__ == "__main__":
    unittest.main()
