"""布防战术可视化覆盖层回归测试（无窗口模式）。"""

import os
import unittest

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.art import center, font, label
from emberhold.config import CORE, GATES, GROUND, HP, ROCKS, START, dist
from emberhold.game import Game
from emberhold.simulation import Field
from emberhold.tactics import analyze_defense, preview_placement, risk_level


class TacticsOverlayTests(unittest.TestCase):
    """覆盖火力热力口径、避火路线、试放预估与界面无窗口渲染交互。"""

    def test_empty_board_and_risk_levels(self):
        """空场全部可通行格应为盲区，三门路线连续合法，风险档位边界准确。"""
        defense = analyze_defense({})
        self.assertEqual(defense.max_risk, 0.0)
        self.assertEqual(defense.covered_cells, 0)
        self.assertEqual(defense.total_cells, len(GROUND))
        self.assertEqual(defense.blindspots, frozenset(GROUND))
        self.assertEqual(defense.coverage_ratio, 0.0)
        self.assertEqual(len(defense.safest_routes), len(GATES))
        for idx, route in enumerate(defense.safest_routes):
            self.assertEqual(route.gate_index, idx)
            self.assertEqual(route.path[0], GATES[idx])
            self.assertEqual(route.path[-1], CORE)
            self.assertEqual(route.steps, len(route.path) - 1)
            self.assertEqual(route.exposure, 0.0)
            self.assertTrue(all(dist(a, b) == 1 for a, b in zip(route.path, route.path[1:])))
        self.assertIsNotNone(defense.weakest_gate)
        self.assertEqual(risk_level(0.0), 0)
        self.assertEqual(risk_level(11.0), 1)
        self.assertEqual(risk_level(11.5), 1)
        self.assertEqual(risk_level(12.0), 2)
        self.assertEqual(risk_level(23.3), 3)
        self.assertEqual(risk_level(40.0), 4)

    def test_overlapping_firepower_and_weakest_gate_adaptation(self):
        """重叠火力严格对齐 Field.risk（机枪+迫击炮=18.9），单狙换位可翻转最薄弱入口。"""
        # 机枪塔 (8, 8) + 迫击炮 (10, 8) 共同覆盖 (9, 8)：14×3/5 + 42/4 = 18.9
        board = {(8, 8): 0, (10, 8): 2, (11, 8): 3}
        snapshot = dict(board)
        defense = analyze_defense(board)
        self.assertEqual(board, snapshot)
        field = Field(board)
        self.assertEqual(defense.risk, field.risk)
        self.assertAlmostEqual(defense.risk[(9, 8)], 14.0 * 3 / 5 + 42.0 / 4.0)
        self.assertEqual(defense.coverage[(9, 8)], 2)
        self.assertEqual(risk_level(defense.risk[(9, 8)]), 2)
        # 路障位置不再属于可通行格，也不贡献火力。
        self.assertNotIn((11, 8), defense.risk)

        # 大纲第 4 节对照实验：单狙位于 (4, 6) 时南门最薄弱；改放 (4, 12) 时北门最薄弱。
        north_guarded = analyze_defense({(4, 6): 1})
        self.assertIsNotNone(north_guarded.weakest_gate)
        self.assertEqual(north_guarded.weakest_gate.gate_index, 2)
        self.assertEqual(north_guarded.weakest_gate.exposure, 0.0)

        south_guarded = analyze_defense({(4, 12): 1})
        self.assertIsNotNone(south_guarded.weakest_gate)
        self.assertEqual(south_guarded.weakest_gate.gate_index, 0)
        self.assertEqual(south_guarded.weakest_gate.exposure, 0.0)

    def test_preview_placement_boundaries(self):
        """试放预估须正确识别合法建塔、合法路障、非法地形与阻断双通路。"""
        base_board = {(11, 6): 1}
        pv = preview_placement(base_board, (11, 10), 1)
        self.assertIsNotNone(pv)
        self.assertGreater(pv.new_covered, 0)
        self.assertGreaterEqual(pv.total_in_range, pv.new_covered)
        self.assertEqual(base_board, {(11, 6): 1})

        # 路障不产生射程覆盖，但会合法返回路线变化预估。
        barricade_pv = preview_placement(base_board, (13, 9), 3)
        self.assertIsNotNone(barricade_pv)
        self.assertEqual(barricade_pv.new_covered, 0)
        self.assertEqual(barricade_pv.total_in_range, 0)

        # 岩石、入口、炉心、炉心护域、已占格、越界编号、封门均返回 None。
        for bad_cell in (next(iter(ROCKS)), GATES[0], CORE, (15, 7), (14, 8), (11, 6)):
            self.assertIsNone(preview_placement(base_board, bad_cell, 0))
        self.assertIsNone(preview_placement(base_board, (11, 10), 99))
        self.assertIsNone(preview_placement({(0, 1): 3, (0, 3): 3}, (1, 2), 3))

    def test_game_overlay_controls_cache_and_zero_rule_side_effects(self):
        """校验 H/R 快捷键、按钮切换、缓存失效、各态无窗口绘制以及开战零副作用。"""
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)
        g = Game(classic=True)
        self.assertEqual(g.overlay_mode, 0)

        # H 键循环 0 -> 1 -> 2 -> 0；R 键在 2 与 0 间直切。
        g.key(pg.K_h)
        self.assertEqual(g.overlay_mode, 1)
        g.key(pg.K_h)
        self.assertEqual(g.overlay_mode, 2)
        g.key(pg.K_h)
        self.assertEqual(g.overlay_mode, 0)
        g.key(pg.K_r)
        self.assertEqual(g.overlay_mode, 2)
        g.key(pg.K_r)
        self.assertEqual(g.overlay_mode, 0)

        # 通过界面按钮点击切换态势模式。
        g.draw()
        overlay_rects = [rect for rect, key in g.buttons if key == "overlay"]
        self.assertEqual(len(overlay_rects), 1)
        g.mouse = overlay_rects[0].center
        g.click(1)
        self.assertEqual(g.overlay_mode, 1)
        g.click(1)
        self.assertEqual(g.overlay_mode, 2)

        # 建造、出售、撤销均自动刷新缓存，并覆盖所有悬停场景无窗口绘制。
        before_cache = g.defense_map()
        g.tool = 1
        g.edit((11, 6))
        after_build = g.defense_map()
        self.assertIsNot(before_cache, after_build)
        self.assertGreater(after_build.covered_cells, 0)

        for hover_cell, tool in [
            ((11, 10), 1),  # 合法建塔预估
            ((13, 9), 3),  # 合法路障预估
            ((14, 8), 0),  # 炉心护域禁建悬停
            ((11, 6), 1),  # 已建塔悬停
            ((2, 2), None),  # 空地火力/盲区悬停
            (GATES[0], 1),  # 入口悬停
            (CORE, 1),  # 炉心悬停
            (next(iter(ROCKS)), 1),  # 岩石悬停
        ]:
            g.tool = tool
            g.mouse = center(hover_cell)
            g.draw()

        # 覆盖封门阻断通路试放提示。
        g.tool = 3
        g.edit((0, 1))
        g.edit((0, 3))
        g.mouse = center((1, 2))
        g.draw()
        g.action("undo")
        g.action("undo")
        self.assertNotIn((0, 1), g.board)
        self.assertNotIn((0, 3), g.board)

        # 无悬停时绘制底部图例条。
        g.mouse = (-1, -1)
        g.draw()

        # 开启态势覆盖层后正式开战，结算结果必须与关闭覆盖层时完全一致。
        g2 = Game(classic=True)
        g2.tool = 1
        g2.edit((11, 6))
        self.assertEqual((g.board, g.cash, g.hp), (g2.board, g2.cash, g2.hp))
        g.launch()
        g2.launch()
        self.assertEqual(g.battle.decision.team, g2.battle.decision.team)
        self.assertEqual(g.battle.result.damage, g2.battle.result.damage)
        self.assertEqual((g.hp, g.cash), (g2.hp, g2.cash))

        # 重开后状态与态势默认归零。
        g.reset()
        self.assertEqual(g.overlay_mode, 0)
        self.assertEqual((g.hp, g.cash), (HP, START))


if __name__ == "__main__":
    unittest.main()
