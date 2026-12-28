"""同伤害下的历史布防择路与重试回归。"""

import unittest
from dataclasses import replace
from unittest.mock import patch

import pygame as pg

from emberhold.agent import Decision, gates, plan
from emberhold.art import font, label
from emberhold.config import CORE, GATES
from emberhold.defense_memory import prefer_less_covered
from emberhold.game import Game
from emberhold.modifiers import roll_modifiers
from emberhold.runner import run_match
from emberhold.terrain import generate_map
from scripts.balance import LAYOUTS


class DefenseMemoryTests(unittest.TestCase):
    def test_count_repeated_towers_without_simulation(self):
        a, b = (((0, (p, CORE)),) for p in (GATES[0], GATES[2]))
        d = Decision(a, 3, b, 3, 17, 2, 0)
        north, south = {(1, 2): 0}, {(1, 13): 0}
        with patch("emberhold.simulation.Field.simulate", side_effect=AssertionError):
            self.assertEqual(prefer_less_covered(d, [north, south]).team, a)
            self.assertEqual(prefer_less_covered(d, [{(1, 2): 3}]).team, a)
            result = prefer_less_covered(d, [north, north, south])
        self.assertEqual((result.team, result.rival, result.count), (b, a, 17))
        self.assertEqual(d.team, a)
        for other in (replace(d, alternative=0), replace(d, rival=((1, b[0][1]),))):
            self.assertIs(prefer_less_covered(other, [north]), other)

    def test_sold_tower_and_retry(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        for cache in (font, label):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)
        g = Game(seed=1005)
        g.edit((4, 12))
        g.launch()
        g.report(0)
        g.action("return")
        single = plan({}, 1, g.hp, terrain=g.terrain, modifier=g.modifiers[1], seed=g.seed)
        self.assertEqual(gates(single.team), "中门、南门")
        for _ in range(2):
            g.tool = 4
            g.edit((4, 12))
            self.assertFalse(g.board)
            g.launch()
            d = g.history[-1].decision
            self.assertEqual((d.team, d.rival), (single.rival, single.team))
            self.assertEqual(
                (gates(d.team), d.count, d.forecast, g.hp), ("中门", single.count, 10, 11)
            )
            g.report(1)
            g.action("retry")
            self.assertEqual(len(g.history), 1)
        g.reset()
        self.assertFalse(g.history)

    def test_runner_tie_break(self):
        terrain = generate_map(1047)
        mods = roll_modifiers(1047)
        history = run_match(LAYOUTS["机枪"], terrain=terrain, seed=1047, modifiers=mods)
        third = history[2]
        raw = plan(third.board, 2, third.hp, terrain=terrain, modifier=mods[2], seed=1047)
        self.assertNotEqual(third.decision.team, raw.team)
        self.assertEqual(gates(third.decision.team), "南门")
        self.assertEqual(gates(third.decision.rival), "中门、南门")
        self.assertEqual([b.result.damage for b in history], [3, 6, 0, 4, 9, 4])
