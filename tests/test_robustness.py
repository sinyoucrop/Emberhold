"""随机场景布防实验回归测试。"""

import unittest

from emberhold.robustness import simulate
from scripts.balance import LAYOUTS


class ScenarioTests(unittest.TestCase):
    def test_blocked_cell(self):
        trial = simulate("双狙", LAYOUTS["双狙"], 1000)
        self.assertIsNone(trial.hp)
        self.assertIn("(11, 6)", trial.reason)

    def test_repeatable(self):
        a, b = [simulate("机枪", LAYOUTS["机枪"], 1000) for _ in range(2)]
        self.assertIsNotNone(a.hp)
        self.assertEqual((a.hp, a.waves), (b.hp, b.waves))

    def test_bad_parameters(self):
        with self.assertRaises(ValueError):
            simulate("空地", [], -1)
        with self.assertRaises(ValueError):
            simulate("错误塔型", [(99, 1, 1)], 1000)
