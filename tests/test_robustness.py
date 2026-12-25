"""随机场景布防实验回归测试。"""

import unittest

from emberhold.robustness import Trial, batch, common_trials, metrics, simulate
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

    def test_metrics(self):
        rows = [Trial("甲", 1, 10, 6, 10), Trial("甲", 2, 0, 4, 20), Trial("甲", 3)]
        m = metrics(rows)
        self.assertEqual((m.total, m.valid, m.wins), (3, 2, 1))
        self.assertEqual((m.availability, m.win_rate, m.success), (2 / 3, 0.5, 1 / 3))
        self.assertEqual((m.mean_hp, m.sd_hp, m.loss_wave, m.ms_per_wave), (5, 5, 4, 14))

    def test_empty_and_invalid(self):
        self.assertIsNone(metrics([]).success)
        m = metrics([Trial("甲", 1)])
        self.assertEqual(m.success, 0)
        self.assertIsNone(m.win_rate)
        self.assertIsNone(m.mean_hp)
        with self.assertRaises(ValueError):
            batch({"甲": []}, [1, 1])

    def test_paired(self):
        rows = batch({"双狙": LAYOUTS["双狙"], "机枪": LAYOUTS["机枪"]}, [1000, 1003])
        self.assertEqual(len(rows), 4)
        self.assertEqual([r.seed for r in common_trials(rows)], [1003, 1003])
