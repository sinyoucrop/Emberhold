"""首波单塔对照实验的无窗口测试。"""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout

from emberhold.config import CORE, GATES
from scripts.route_experiment import compare_routes, main, run_trials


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

    def test_fixed_positions(self):
        """每个坐标只放一座塔，调换实验顺序不应影响结果。"""
        cells = [(4, 6), (11, 10)]
        trials = run_trials(cells, all_towers=True)
        self.assertEqual([t.cell for t in trials], [cells[0]] * 3 + [cells[1]] * 3)
        self.assertEqual([t.tower for t in trials[:3]], ["机枪塔", "狙击塔", "迫击炮"])
        self.assertEqual(run_trials(cells[::-1], all_towers=True), trials[3:] + trials[:3])

    def test_cli_validates_all_positions_before_printing(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as stop:
            main(["--cell", "4", "6", "--cell", "15", "8", "--all-towers"])
        self.assertEqual(stop.exception.code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("无法建造", err.getvalue())
