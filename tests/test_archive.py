"""无窗口档案交互与活动对局隔离测试。"""

import dataclasses
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pygame as pg

from emberhold.archive import PAGE_SIZE, DesktopGame
from emberhold.art import font, label
from emberhold.config import BUDGET, CLASSIC_SPEC, HP, START
from emberhold.modifiers import roll_modifiers
from emberhold.reports import save
from emberhold.runner import run_match
from emberhold.terrain import generate_map


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        for cache in (font, label):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("emberhold.archive.report_folder", return_value=self.root))
        self.live = DesktopGame(classic=True)
        self.live.edit((4, 6))

    def click(self, key):
        view = self.live.active
        view.draw()
        view.mouse = next(area.center for area, action in view.buttons if action == key)
        view.click(1)

    def test_archived_removal_review_is_read_only(self):
        """档案中重算单塔结果和返回战报，均不影响当前防线和原战报文件。"""
        source = DesktopGame(seed=42)
        source.edit((4, 8))
        source.edit((5, 6))
        source.launch()
        path = save(source.history, self.root)
        original = path.read_bytes()
        before = dict(self.live.board), self.live.cash, list(self.live.undo)
        self.click("archive")
        self.click(0)
        view = self.live.active
        self.click("advisor")
        self.click("replan")
        view.update(0.016)
        view.draw()
        self.assertEqual(view.advisor.alternative.damage, 10)
        self.assertTrue(view.advisor.alternate)
        self.assertEqual(view.battle.board, source.board)
        self.assertFalse({"retry", "challenge", "buy", "list"} & {k for _, k in view.buttons})
        view.action("challenge")
        self.assertIsNone(view.target)
        self.click("forward")
        self.assertFalse(view.advisor.alternate)
        self.click("close")
        self.assertIs(view, self.live.active)
        self.assertEqual(view.mode, "report")
        self.assertIsNone(view.advisor)
        view.key(pg.K_b)
        view.key(pg.K_ESCAPE)
        self.assertIsNone(view.advisor)
        self.assertEqual(view.mode, "report")
        self.click("close")
        self.assertIs(self.live.active, self.live)
        self.assertEqual((self.live.board, self.live.cash, self.live.undo), before)
        self.assertEqual(path.read_bytes(), original)

    def test_empty_and_seed_challenge(self):
        self.click("archive")
        a = self.live.active
        a.draw()
        self.assertFalse(a.rows)
        for k in (pg.K_7, pg.K_BACKSPACE, pg.K_4, pg.K_KP2, pg.K_RETURN):
            a.key(k)
        a.draw()
        self.assertEqual({k for _, k in a.buttons}, {"cancel", "confirm"})
        a.key(pg.K_ESCAPE)
        self.assertEqual(self.live.board, {(4, 6): 1})
        self.click("seed")
        self.click("confirm")
        self.assertIs(self.live.active, self.live)
        self.assertEqual(self.live.seed, 42)
        self.assertEqual(self.live.terrain, generate_map(42))
        self.assertEqual((self.live.board, self.live.cash, self.live.hp), ({}, START, HP))

    def test_bad_file_and_paging(self):
        save(run_match([], limit=10), self.root)
        for i in range(PAGE_SIZE):
            (self.root / f"bad{i}.json").write_text("{}", encoding="utf-8")
        self.live.key(pg.K_F2)
        a = self.live.active
        a.draw()
        self.assertTrue(all(not history for _, history in a.rows))
        self.click("older")
        self.assertEqual(a.page, 1)
        self.click(0)
        self.click("challenge")
        self.assertEqual(a.target, (True, None))
        self.click("cancel")
        a.key(pg.K_ESCAPE)
        a.key(pg.K_LEFT)
        self.assertEqual(a.page, 0)

    def test_pause_resume_and_read_only(self):
        self.live.launch()
        self.live.update(0.1)
        state = (self.live.frame, self.live.cash, self.live.hp, self.live.history.copy())
        file = save(run_match([], limit=12)[:2], self.root)
        raw = file.read_bytes()
        with patch("emberhold.game.save") as writer:
            self.live.key(pg.K_F2)
            self.click(0)
            a = self.live.active
            a.draw()
            self.assertFalse({"retry", "return", "reset", "start"} & {k for _, k in a.buttons})
            for key in ("retry", "return", "reset", "start", "new", "mode_switch"):
                a.action(key)
            self.assertEqual((a.mode, len(a.history)), ("report", 2))
            self.click("stats")
            a.draw()
            a.key(pg.K_LEFT)
            a.key(pg.K_ESCAPE)
            self.assertEqual(a.index, 0)
            a.key(pg.K_SPACE)
            a.update(0.2)
            a.draw()
            self.assertGreater(a.frame, 0)
            self.click("skip")
            a.key(pg.K_F2)
            writer.assert_not_called()
        self.assertIs(self.live.active, self.live)
        self.assertEqual((self.live.frame, self.live.cash, self.live.hp, self.live.history), state)
        self.assertEqual(file.read_bytes(), raw)

    def test_same_terrain_fresh_start(self):
        terrain = generate_map(1014)
        save(run_match([], seed=1014, terrain=terrain, modifiers=roll_modifiers(1014)), self.root)
        self.live.key(pg.K_F2)
        self.click(0)
        self.assertEqual(self.live.active.terrain, terrain)
        self.click("challenge")
        self.click("confirm")
        self.assertEqual(self.live.terrain, terrain)
        self.assertEqual(self.live.modifiers, roll_modifiers(1014))
        self.assertEqual((self.live.history, self.live.undo, self.live.board), ([], [], {}))

    def test_custom_terrain_replay_only(self):
        terrain = generate_map(1000)
        save(run_match([], seed=123, terrain=terrain), self.root)
        self.live.key(pg.K_F2)
        self.click(0)
        a = self.live.active
        self.assertEqual(a.terrain.rocks, terrain.rocks)
        self.click("challenge")
        self.assertTrue(a.error)
        self.assertIsNone(a.target)
        self.assertEqual(a.mode, "library")

    def test_library_completion_label_uses_spec_budget(self):
        """战报档案列表按对应地图 spec.budget 长度判定通关标签。"""
        short_spec = dataclasses.replace(CLASSIC_SPEC, budget=BUDGET[:2])
        save(run_match([(1, 11, 6), (1, 11, 10)], limit=40)[:2], self.root)
        self.live.key(pg.K_F2)
        archive = self.live.active
        rendered = []
        from emberhold import archive as archive_mod

        real_txt = archive_mod.txt

        def spy_txt(surf, text, *args, **kwargs):
            rendered.append(str(text))
            return real_txt(surf, text, *args, **kwargs)

        with (
            patch("emberhold.archive.get_map_spec", return_value=short_spec),
            patch("emberhold.archive.txt", spy_txt),
        ):
            archive.draw()
        self.assertTrue(any("通关  ·  2 波" in t for t in rendered))
