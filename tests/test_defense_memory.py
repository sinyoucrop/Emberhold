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
        g = Game(seed=1003)
        g.tool = 1
        g.edit((4, 12))
        g.edit((11, 6))
        g.launch()
        g.report(0)
        g.action("return")
        single = plan({}, 1, g.hp, terrain=g.terrain, modifier=g.modifiers[1], seed=g.seed)
        self.assertEqual(gates(single.team), "中门、南门")
        for _ in range(2):
            g.tool = 4
            g.edit((4, 12))
            g.edit((11, 6))
            self.assertFalse(g.board)
            g.launch()
            d = g.history[-1].decision
            self.assertEqual((d.team, d.rival), (single.rival, single.team))
            self.assertEqual(
                (gates(d.team), d.count, d.forecast, g.hp), ("中门", single.count, 12, 8)
            )
            g.report(1)
            g.action("retry")
            self.assertEqual(len(g.history), 1)
        g.reset()
        self.assertFalse(g.history)

    def test_runner_tie_break(self):
        terrain = generate_map(1091)
        mods = roll_modifiers(1091)
        spec = [(1, 11, 6), (1, 11, 10), (0, 14, 6), (0, 14, 10), (2, 9, 8)]
        history = run_match(spec, terrain=terrain, seed=1091, modifiers=mods)
        chosen = history[2]
        raw = plan(chosen.board, 2, chosen.hp, terrain=terrain, modifier=mods[2], seed=1091)
        # 零伤协同方案（南门集结）不得被 prefer_less_covered 反向退换为无战术备选（中门）。
        self.assertEqual(chosen.decision.team, raw.team)
        self.assertEqual(gates(chosen.decision.team), "南门")
        self.assertEqual(gates(chosen.decision.rival), "中门")
        self.assertEqual([b.result.damage for b in history], [0, 0, 0, 0, 0, 0])
