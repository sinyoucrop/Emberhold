"""首波单塔对照实验的无窗口测试。"""

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from emberhold.config import CORE, GATES
from scripts.route_experiment import compare_routes, main, run_trials, step_counts


class RouteTests(unittest.TestCase):
    def test_moving_sniper_switches_gate(self):
        """大纲第 4 节的两次实验均以中门 17 步路线为对照。"""
        cases = [
            (6, (10, 0, 10), ((0, GATES[2], 24),) * 5),
            (12, (10, 2, 8), ((0, GATES[0], 21),) * 5),
        ]
        for y, expected_scores, expected in cases:
            with self.subTest(y=y):
                trial = compare_routes((4, y))
                self.assertEqual((trial.damage, trial.direct_damage, trial.gain), expected_scores)
                self.assertEqual(len(trial.team), len(expected))
                for (kind, path), (other, direct), exp in zip(
                    trial.team, trial.direct, expected, strict=True
                ):
                    self.assertEqual((kind, other), (exp[0], exp[0]))
                    self.assertEqual((path[0], len(path) - 1), (exp[1], exp[2]))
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

    def test_export_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            path = Path(tmp) / "数据" / "对照.csv"
            main(["--all-towers", "--csv", str(path)])
            original = path.read_bytes()
            with path.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 6)
            self.assertEqual((rows[1]["列"], rows[1]["行"], rows[1]["塔型"]), ("4", "6", "狙击塔"))
            self.assertEqual((rows[1]["智能入口"], rows[1]["智能步数"]), ("南门", "24"))
            self.assertEqual((rows[4]["最短路步数"], rows[4]["损血差"]), ("17", "8"))
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(["--csv", str(path)])
            self.assertEqual(path.read_bytes(), original)

    def test_split_routes_keep_unit_order(self):
        trial = compare_routes((4, 6))
        self.assertEqual(step_counts((trial.team[0], trial.direct[0], trial.team[1])), "24、17、24")
