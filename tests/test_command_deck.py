"""Feature integration on both boards. Never load or save user data."""

import unittest
from copy import deepcopy
from unittest.mock import patch

import pygame as pg

from emberhold.art import center
from emberhold.ceremony import WAVE, ceremony_kind
from emberhold.config import TOWERS
from emberhold.game import Game
from emberhold.modifiers import ACTIVE_MODIFIERS
from emberhold.title_screen import TitleScreen
from main import soundtrack


class FrontendChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.font.init()

    def click(self, g, key):
        g.draw()
        g.mouse = next(r.center for r, k in g.buttons if k == key)
        g.click(1)
        g.mouse = (-1, -1)

    def test_map_tools_and_previews_are_read_only(self):
        for map_key in ("pass", "citadel"):
            g = Game(classic=True, map_key=map_key, muted=True)
            q = next(iter(sorted(g.terrain.buildable)))
            g.tool = 0
            g.edit(q)
            saved = deepcopy((g.board, g.cash, g.hp, g.undo))
            for idx in (0, 3, 4, 5, 6, 7, 8):
                self.click(g, "deck:expand")
                self.click(g, f"deck:layer{idx}")
                self.assertFalse(g.deck.expanded)
                g.draw()
                self.assertEqual(g.deck.layer, idx)
            for k in range(4):
                g.tool = k
                g.mouse = center(
                    next(p for p in g.terrain.buildable if not g._hover_build_error(p, k)),
                    g.metrics,
                )
                g.draw()
            self.assertEqual(saved, (g.board, g.cash, g.hp, g.undo))
            self.click(g, "routes_preview")
            self.assertEqual((g.overlay_mode, g.deck.layer), (2, 0))
            g.key(pg.K_F9)
            self.assertTrue(g.deck.focus)
            g.draw()
            g.mouse = center(q, g.metrics)
            g.click(1)
            self.assertFalse(g.deck.focus)
            self.assertEqual(saved, (g.board, g.cash, g.hp, g.undo))

    def test_event_jump_tracking_and_reports(self):
        for key in ("pass", "citadel"):
            g = Game(classic=True, map_key=key, muted=True)
            g.tool = 1
            q = (6, 5) if key == "pass" else (8, 8)
            g.edit(q)
            self.assertEqual(g.cash, g.spec.start_cash - TOWERS[1].cost)
            g.launch()
            saved = deepcopy((g.board, g.cash, g.hp, g.battle.result.frames))
            g.draw()
            self.assertTrue(g.deck.events)
            self.click(g, "deck:jump")
            self.assertTrue(g.paused)
            self.assertIn(int(g.frame), g.deck.events)
            g.key(pg.K_d)
            self.assertTrue(g.deck.director)
            g.draw()
            g.mouse = center(q, g.metrics)
            g.click(1)
            self.assertIsNotNone(g.deck.selected)
            g.click(3)
            self.assertIsNone(g.deck.selected)
            g.action("skip")
            self.assertEqual(ceremony_kind(g), WAVE)
            for n in (1, 2, 3, 4):
                self.click(g, f"deck:report{n}")
                g.update(1.5)
                g.draw()
                self.assertEqual(g.deck.report_layer, n)
            g.key(pg.K_v)
            self.assertEqual(g.deck.report_layer, 0)
            self.assertEqual(saved, (g.board, g.cash, g.hp, g.battle.result.frames))
            g.action("retry")
            self.assertEqual(g.cash, g.spec.start_cash)

    def test_earlier_wave_uses_its_own_hp(self):
        g = Game(classic=True, muted=True)
        with patch("emberhold.game.save"):
            while not g.end:
                g.launch()
                g.action("skip")
                if not g.end:
                    g.action("return")
        self.assertEqual(g.hp, 0)
        g.report(0)
        self.assertEqual(ceremony_kind(g), WAVE)

    def test_toggles_and_weather(self):
        g = Game(classic=True, muted=True)
        g.action("settings")
        old = g.deck.music
        g._settings_modal.action("music")
        self.assertNotEqual(old, g.deck.music)
        g._settings_modal.action("director")
        g._settings_modal.action("reduced")
        self.assertTrue(g.deck.reduced)
        self.assertFalse(g.deck.director)
        g.action("quitmodal")
        g.key(pg.K_F8)
        for modifier in ACTIVE_MODIFIERS:
            g.modifiers = (modifier,) * 6
            g.draw()

    def test_demo_has_no_persistent_side_effects(self):
        with patch("emberhold.game.save") as save:
            title = TitleScreen()
            title.update(37)
            title.draw()
            self.assertTrue(title._demo)
            self.assertEqual(len(title._demo.history), 1)
            title.key(pg.K_ESCAPE)
            self.assertEqual(title._idle, 0)
            save.assert_not_called()

    def test_music_does_not_leak_later_danger(self):
        from emberhold.archive import DesktopGame

        g = DesktopGame(classic=True, muted=True)
        g.launch()
        g.hp = 0
        self.assertEqual(soundtrack(g, g), "battle")
