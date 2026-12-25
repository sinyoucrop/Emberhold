"""首波单塔对照实验的无窗口测试。"""

import unittest

from emberhold.config import CORE, GATES
from scripts.route_experiment import compare_routes


class RouteTests(unittest.TestCase):
    def test_moving_sniper_switches_gate(self):
        """大纲第 4 节的两次实验均以中门 17 步路线为对照。"""
        for y, gate, steps in [(6, 2, 24), (12, 0, 21)]:
            with self.subTest(y=y):
                trial = compare_routes((4, y))
                self.assertEqual((trial.damage, trial.direct_damage, trial.gain), (9, 0, 9))
                self.assertEqual(len(trial.team), 3)
                for (kind, path), (other, direct) in zip(trial.team, trial.direct, strict=True):
                    self.assertEqual((kind, other), (0, 0))
                    self.assertEqual((path[0], len(path) - 1), (GATES[gate], steps))
                    self.assertEqual((direct[0], len(direct) - 1), (GATES[1], 17))

    def test_rejects_invalid_builds(self):
        for cell, kind in [(CORE, 1), ((16, 0), 0), ((4, 6), -1), ((4, 6), 3)]:
            with self.subTest(cell=cell, kind=kind), self.assertRaises(ValueError):
                compare_routes(cell, kind)
