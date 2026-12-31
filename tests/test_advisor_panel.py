"""无窗口操作真实游戏界面，覆盖预览、组合购买与历史复盘的边界。"""

import unittest
from unittest.mock import patch

import pygame as pg

from emberhold.advisor_panel import AdvisorPanel
from emberhold.archive import DesktopGame
from emberhold.art import center
from emberhold.config import START, TOWERS
from emberhold.review_panel import ReviewPanel


class GamePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.font.init()

    def setUp(self):
        self.game = DesktopGame(seed=42)
        save = patch("emberhold.game.save")
        self.save = save.start()
        self.addCleanup(save.stop)

    def press(self, key):
        """每次重绘后只按真实可点击的按钮，禁用或被遮挡的按钮会令测试失败。"""
        g = self.game
        g.draw()
        buttons = {action: rect for rect, action in g.buttons}
        self.assertIn(key, buttons)
        g.mouse = buttons[key].center
        g.click(1)

    def pick(self, cell):
        g = self.game
        g.mouse = center(cell, g.metrics)
        g.click(1)

    def ready(self):
        g = self.game
        g.key(pg.K_b)
        self.assertIsInstance(g.advisor, AdvisorPanel)
        for _ in range(20):
            g.update(1 / 60)
            if not g.advisor.busy:
                return g.advisor
        self.fail("超过单座与组合试算的上限")

    def report(self):
        g = self.game
        g.action("start")
        g.launch()
        g.action("skip")

    def test_cancel_during_scan(self):
        g = self.game
        self.press("advisor")
        g.update(1)
        self.assertTrue(g.advisor.busy)
        self.assertLessEqual(len(g.advisor.singles), 2)
        self.pick((4, 8))
        g.action("buy")
        self.assertEqual(g.advisor.tab, "auto")
        g.draw()
        self.assertEqual({a for _, a in g.buttons}, {"close"})
        g.key(pg.K_ESCAPE)
        g.update(1)
        self.assertIsNone(g.advisor)
        self.assertEqual((g.board, g.undo, g.cash), ({}, [], START))

    def test_modal_blocks_gameplay_and_archive_shortcuts(self):
        g = self.game
        g.edit((4, 8))
        before = dict(g.board), g.cash, list(g.undo), g.tool
        self.ready()
        for key in (pg.K_z, pg.K_SPACE, pg.K_RETURN, pg.K_3, pg.K_F1, pg.K_F2, pg.K_h):
            g.key(key)
        g.draw()
        self.assertFalse({"start", "archive", "undo", "mode_switch"} & {k for _, k in g.buttons})
        self.assertIsNone(g.archive)
        self.assertFalse(g.pending)
        g.click(3)
        self.assertEqual(g.modal, "")
        self.assertEqual((g.board, g.cash, g.undo, g.tool), before)

    def test_pair_charged_once_and_undone_together(self):
        # 种子 1 首波参谋推荐双狙组合（种子 42 新数值下仅单狙即可零伤）。
        self.game = DesktopGame(seed=1)
        g = self.game
        choice = self.ready().choice
        self.assertEqual(len(choice.builds), 2)
        self.assertEqual((g.board, g.cash), ({}, START))
        self.press("buy")
        g.click(1)
        self.assertIsNone(g.advisor)
        self.assertEqual(g.board, {b.cell: b.kind for b in choice.builds})
        self.assertEqual(g.cash, START - choice.cost)
        self.assertEqual(g.undo, [({}, START)])
        g.key(pg.K_z)
        self.assertEqual((g.board, g.cash, g.undo), ({}, START, []))

    def test_manual_pin_rejects_overlap_and_accepts_another_cell(self):
        g = self.game
        panel = self.ready()
        self.pick((4, 8))
        self.assertEqual(panel.tab, "manual")
        self.assertGreater(len(panel.options), 1)
        self.press("pin")
        pin = panel.pin
        self.assertEqual(panel.draft, (pin,))
        self.pick(pin.cell)
        self.assertIsNone(panel.choice)
        self.assertTrue(panel.note)
        self.pick((5, 6))
        self.assertEqual(panel.draft[0], pin)
        self.assertEqual(panel.draft[1].cell, (5, 6))
        self.assertEqual(g.board, {})
        self.press("pin")
        self.assertIsNone(panel.pin)
        self.assertEqual(len(panel.draft), 1)

    def test_occupied_cell_and_rock_clear_previous_choice(self):
        g = self.game
        g.edit((4, 8))
        panel = self.ready()
        for cell in ((4, 8), next(iter(g.terrain.rocks)), g.spec.core):
            self.pick(cell)
            self.assertEqual(panel.draft, ())
            self.assertTrue(panel.note)
            g.draw()
            self.assertNotIn("buy", {a for _, a in g.buttons})
        self.press("auto")
        self.assertIsNotNone(panel.choice)

    def test_browse_and_sort_reuse_search(self):
        g = self.game
        panel = self.ready()
        with patch.object(panel.advisor, "trials", side_effect=AssertionError):
            self.press("single")
            self.assertEqual(len({r.builds[0].kind for r in panel.options}), len(panel.options))
            self.press("pick:1")
            self.assertEqual(panel.selected, 1)
            g.key(pg.K_1)
            g.key(pg.K_LEFT)
            self.assertEqual(panel.selected, len(panel.options) - 1)
            g.key(pg.K_RIGHT)
            self.assertEqual(panel.selected, 0)
            g.key(pg.K_e)
            self.assertTrue(panel.economy)
            self.assertEqual(panel.options, sorted(panel.options, key=lambda r: r.order(True)))
            g.key(pg.K_TAB)
            self.assertTrue(panel.details)
            self.press("detail")
            self.assertFalse(panel.details)

    def test_not_enough_money(self):
        g = self.game
        g.cash = min(t.cost for t in TOWERS) - 1
        panel = self.ready()
        self.assertFalse(panel.options)
        self.assertIn("金币", panel.note)
        g.draw()
        self.assertNotIn("buy", {a for _, a in g.buttons})
        g.action("buy")
        self.assertIs(g.advisor, panel)
        self.press("close")
        self.assertEqual(g.undo, [])

    def test_changed_resources_invalidate_snapshot(self):
        g = self.game
        self.ready()
        g.cash += 1
        self.press("buy")
        self.assertIsNone(g.advisor)
        self.assertIn("变化", g.message)
        self.assertEqual((g.board, g.cash, g.undo), ({}, START + 1, []))

    def test_second_build_rejected_after_preview(self):
        self.game = DesktopGame(seed=1)
        g = self.game
        self.ready()
        with patch("emberhold.advisor.build_error", side_effect=["", "通路已封闭"]) as check:
            self.press("buy")
        self.assertEqual(check.call_count, 2)
        self.assertIn("通路已封闭", g.message)
        self.assertEqual((g.board, g.cash, g.undo), ({}, START, []))

    def test_four_gate_matrix_and_cancel(self):
        self.game = DesktopGame(seed=42, map_key="citadel")
        panel = self.ready()
        self.assertEqual(len(panel.choice.after.gates), 4)
        self.press("detail")
        self.game.draw()
        self.game.key(pg.K_b)
        self.assertIsNone(self.game.advisor)

    def test_pending_and_playback_cannot_preview(self):
        g = self.game
        g.action("start")
        g.key(pg.K_b)
        self.assertIsNone(g.advisor)
        g.launch()
        g.key(pg.K_b)
        self.assertIsNone(g.advisor)
        g.action("skip")
        self.press("advisor")
        self.assertIsInstance(g.advisor, ReviewPanel)
        self.assertIsNone(g.advisor.choice)
        g.key(pg.K_TAB)
        g.update(1)
        self.press("close")
        self.assertEqual(g.mode, "report")

    def test_review_does_not_settle_twice_or_modify_history(self):
        self.game = DesktopGame(seed=42)
        g = self.game
        self.ready()
        self.press("buy")
        self.report()
        original = g.battle
        before = g.cash, g.hp, dict(g.board), original.result.damage
        self.press("advisor")
        panel = g.advisor
        self.press("replan")
        g.update(1)
        self.assertTrue(panel.alternate)
        self.assertGreater(panel.alternative.damage, original.result.damage)
        expected_alt = panel.alternative.damage
        self.press("replan")
        self.assertFalse(panel.alternate)
        self.press("forward")
        self.assertIsNone(panel.alternative)
        first_cell = panel.review.rows[0].cell
        self.pick(first_cell)
        self.assertEqual(panel.choice.cell, first_cell)
        self.assertEqual(panel.alternative.damage, expected_alt)
        for action in ("buy", "retry", "return", "replay", "start"):
            g.action(action)
        self.press("close")
        self.assertEqual(g.mode, "report")
        self.assertEqual(g.history, [original])
        self.assertEqual((g.cash, g.hp, g.board, g.battle.result.damage), before)
        self.assertFalse(g.pending)
        self.save.assert_not_called()
        g.action("retry")
        self.assertEqual((g.board, g.cash, g.history), ({}, START, []))

    def test_historical_report_uses_locked_board(self):
        g = self.game
        g.edit((4, 8))
        self.report()
        g.action("return")
        g.edit((5, 6))
        g.action("history")
        g.key(pg.K_b)
        self.assertEqual(g.advisor.review.board, {(4, 8): 1})
        self.assertEqual(g.advisor.review.hp, g.battle.hp)
        g.key(pg.K_ESCAPE)
        g.action("return")
        self.assertIn((5, 6), g.board)
        self.assertEqual(len(g.undo), 1)
