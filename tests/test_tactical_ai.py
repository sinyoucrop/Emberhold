"""阶段三攻城 AI 协同战术（分兵/错峰防群伤、射程外集结强冲）的无窗口单元测试。"""

import os
import unittest
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.agent import plan, tactics_tags
from emberhold.art import font, label
from emberhold.config import (
    CITADEL_SPEC,
    CLASSIC_SPEC,
    HP,
    Order,
    normalize_order,
)
from emberhold.game import Game
from emberhold.rules import validate
from emberhold.simulation import Field
from emberhold.terrain import CITADEL_MAP
from scripts.balance import CITADEL_LAYOUTS, LAYOUTS


class TacticalAITests(unittest.TestCase):
    """覆盖战术标签、迫击炮防群伤、射程外集结强冲、确定性、性能与战报渲染。"""

    def test_tactics_tags_classification(self):
        """验证多门分兵、分路规避、错峰防溅射与射程外集结的标签判定边界。"""
        field = Field({})
        routes = field.routes()
        north = next(p for p in routes if p[0] == CLASSIC_SPEC.gates[0])
        mid = next(p for p in routes if p[0] == CLASSIC_SPEC.gates[1])

        self.assertEqual(tactics_tags(((0, north), (0, north))), ())
        self.assertEqual(tactics_tags(((0, north), (0, mid))), ("多门分兵",))
        self.assertEqual(
            tactics_tags((Order(0, north, delay=0), Order(0, north, delay=2))),
            ("错峰防溅射",),
        )
        # 单兵携带 rally=1 不构成多人集结。
        self.assertEqual(tactics_tags((Order(0, north, delay=0, rally=1),)), ())
        self.assertEqual(
            tactics_tags(
                (
                    Order(1, north, delay=0, rally=1),
                    Order(0, mid, delay=2, rally=1),
                )
            ),
            ("多门分兵", "错峰防溅射", "射程外集结"),
        )

    def test_ai_counters_mortar_defense_via_split_or_stagger(self):
        """面对纯迫击炮防线时，启用协同战术应主动分兵或错峰，打出严格高于基线的损血。"""
        # 余烬中庭「四门火炮」第 4 波（8 座迫击炮）形成四面群伤网。
        board = {(x, y): k for k, x, y in CITADEL_LAYOUTS["四门火炮"][:8]}
        base = plan(board, 3, HP, terrain=CITADEL_MAP, use_tactics=False)
        tact = plan(board, 3, HP, terrain=CITADEL_MAP, use_tactics=True)

        validate(board, 3, tact.team, terrain=CITADEL_MAP)
        out = Field(board, terrain=CITADEL_MAP).simulate(tact.team, record=True, hp=HP)
        self.assertEqual(out.damage, tact.forecast)
        self.assertGreater(tact.forecast, base.forecast)
        tags = tactics_tags(tact.team, CITADEL_SPEC)
        self.assertTrue(
            {"多门分兵", "分路规避", "错峰防溅射"} & set(tags),
            f"预期触发防群伤战术，实际标签为 {tags}",
        )

        # 灰壁关隘：双迫击炮封中门前段，AI 应通过避让分流或错峰破防。
        mortar_pair = {(1, 4): 2, (1, 12): 2}
        d_pair = plan(mortar_pair, 2, HP, use_tactics=True)
        out_pair = Field(mortar_pair).simulate(d_pair.team, record=True, hp=HP)
        self.assertEqual(out_pair.damage, d_pair.forecast)
        self.assertGreater(d_pair.forecast, 0)

    def test_ai_uses_outside_range_rally_for_heavy_push(self):
        """面对核前机枪阵，启用协同战术可主动利用射程外等重甲合流强冲取得更高损血。"""
        board = {(14, 6): 0, (14, 10): 0, (12, 6): 0, (12, 10): 0, (10, 8): 0}
        base = plan(board, 5, HP, use_tactics=False)
        tact = plan(board, 5, HP, use_tactics=True)

        validate(board, 5, tact.team)
        out = Field(board).simulate(tact.team, record=True, hp=HP)
        self.assertEqual(out.damage, tact.forecast)
        self.assertGreater(tact.forecast, base.forecast)
        orders = [normalize_order(item) for item in tact.team]
        self.assertTrue(any(o.rally > 0 for o in orders), f"预期使用射程外集结，实际为 {orders}")
        self.assertIn("射程外集结", tactics_tags(tact.team))

    def test_simulate_telemetry_matches_record_modes(self):
        """Field.simulate 在 record=False 与 True 下 7 项结算及承压遥测指标须严格一致。"""
        cases = [
            # 零伤严密防线 + 射程外集结
            ({(11, 6): 1, (11, 10): 1}, 0, None, "tactical"),
            # 迫击炮溅射 + 错峰防群伤
            (
                {(x, y): k for k, x, y in CITADEL_LAYOUTS["四门火炮"][:8]},
                3,
                CITADEL_MAP,
                "tactical",
            ),
            # 混合机枪阵 + 突破损血 + 快慢脱节计数
            ({(x, y): k for k, x, y in LAYOUTS["机枪"][:6]}, 5, None, "basic"),
            ({(x, y): k for k, x, y in LAYOUTS["机枪"][:6]}, 5, None, "tactical"),
        ]
        for board, wave, terrain, ai_mode in cases:
            with self.subTest(wave=wave, citadel=terrain is not None, ai_mode=ai_mode):
                kwargs = {"terrain": terrain} if terrain is not None else {}
                decision = plan(board, wave, HP, ai_mode=ai_mode, **kwargs)
                field = Field(board, **kwargs)
                fast = field.simulate(decision.team, record=False, hp=HP)
                full = field.simulate(decision.team, record=True, hp=HP)
                self.assertEqual(fast.frames, [])
                self.assertTrue(full.frames)
                fast_metrics = (
                    fast.damage,
                    fast.leaks,
                    fast.splash_hits,
                    fast.desync_deaths,
                    fast.min_left,
                    fast.penetration_score,
                    fast.shots_absorbed,
                )
                full_metrics = (
                    full.damage,
                    full.leaks,
                    full.splash_hits,
                    full.desync_deaths,
                    full.min_left,
                    full.penetration_score,
                    full.shots_absorbed,
                )
                self.assertEqual(fast_metrics, full_metrics)
                self.assertEqual(fast.damage, decision.forecast)

    def test_zero_damage_defense_avoids_shortest_path_suicide(self):
        """零伤严密防线下协同 AI 应保持推进深度优势并触发非空战术标签，且无孤立单兵 rally。"""
        cases = [
            ("pass_dual_sniper_w1", {(11, 6): 1, (11, 10): 1}, 0, None, CLASSIC_SPEC),
            (
                "pass_mixed_w2",
                {(11, 6): 1, (14, 6): 0, (11, 10): 1, (14, 10): 0},
                1,
                None,
                CLASSIC_SPEC,
            ),
            (
                "citadel_balanced_w1",
                {(x, y): k for k, x, y in CITADEL_LAYOUTS["四面均衡"][:5]},
                0,
                CITADEL_MAP,
                CITADEL_SPEC,
            ),
        ]
        for label_name, board, wave, terrain, spec in cases:
            with self.subTest(case=label_name):
                kwargs = {"terrain": terrain} if terrain is not None else {}
                basic = plan(board, wave, HP, ai_mode="basic", **kwargs)
                tact = plan(board, wave, HP, ai_mode="tactical", **kwargs)
                field = Field(board, **kwargs)
                res_basic = field.simulate(basic.team, record=False, hp=HP)
                res_tact = field.simulate(tact.team, record=False, hp=HP)
                self.assertEqual(res_basic.damage, 0)
                self.assertEqual(res_tact.damage, 0)

                tags = tactics_tags(tact.team, spec)
                self.assertTrue(tags, f"{label_name} 零伤防线预期触发战术标签")
                self.assertTrue(
                    {"射程外集结", "多门分兵", "错峰防溅射", "分路规避"} & set(tags),
                    f"{label_name} 标签异常: {tags}",
                )
                # 推进深度须不逊于 basic（本组典型布防均实现严格更深入逼近）。
                self.assertLess(res_tact.min_left, res_basic.min_left)
                self.assertGreater(res_tact.penetration_score, res_basic.penetration_score)

                # 不得包含仅 1 名单位的孤立集结编组号。
                orders = [normalize_order(item) for item in tact.team]
                rally_counts: dict[int, int] = {}
                for order in orders:
                    if order.rally > 0:
                        rally_counts[order.rally] = rally_counts.get(order.rally, 0) + 1
                self.assertTrue(
                    all(cnt >= 2 for cnt in rally_counts.values()),
                    f"{label_name} 存在孤立单兵 rally: {rally_counts}",
                )

    def test_citadel_wave6_determinism_and_performance(self):
        """余烬中庭第 6 波满预算（120）下，协同搜索须严格确定、合法且推演迅速。"""
        board = {(x, y): k for k, x, y in CITADEL_LAYOUTS["四面均衡"][:8]}
        first = plan(board, 5, HP, terrain=CITADEL_MAP, seed=77)
        second = plan(board, 5, HP, terrain=CITADEL_MAP, seed=77)
        self.assertEqual(
            (first.team, first.rival, first.forecast, first.count, first.genetic_count),
            (second.team, second.rival, second.forecast, second.count, second.genetic_count),
        )
        self.assertLessEqual(first.count, CITADEL_SPEC.max_plans)
        self.assertLess(first.ms, 1500)
        validate(board, 5, first.team, terrain=CITADEL_MAP)
        out = Field(board, terrain=CITADEL_MAP).simulate(first.team, record=True, hp=HP)
        self.assertEqual(out.damage, first.forecast)

    def test_report_panel_renders_tactics_tags_headless(self):
        """无窗口渲染含协同战术标签的战报复盘面板与帮助弹窗无异常。"""
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

        with patch("emberhold.game.save"):
            g = Game(classic=True, map_key="citadel")
            for k, x, y in CITADEL_LAYOUTS["四门火炮"][:4]:
                g.board[(x, y)] = k
            # 直接推进 3 波以触发第 3 波协同防群伤复盘界面绘制。
            for _ in range(3):
                g.launch()
                g.action("skip")
                g.draw()
                if g.end:
                    break
                g.action("return")
            g.action("help")
            g.draw()


if __name__ == "__main__":
    unittest.main()
