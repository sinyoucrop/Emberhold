"""验证离线对照的公平性和文件边界。"""

import csv
import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from emberhold.advisor import Advisor, Placement, preview_purchase
from emberhold.config import CLASSIC_SPEC, HP
from emberhold.terrain import CLASSIC_MAP
from scripts.advisor_experiment import (
    main,
    opening,
    random_control,
    run_case,
    save_csv,
    summary,
)


class ExperimentTests(unittest.TestCase):
    def test_control_keeps_types_and_price(self):
        from emberhold.config import TOWERS

        board = {(4, 6): 1}
        advisor = Advisor(board, 120, 0, HP)
        builds = (Placement((7, 7), 2), Placement((9, 9), 0))
        control = random_control(advisor, builds, 5)
        self.assertEqual(control, random_control(advisor, builds, 5))
        self.assertEqual([p.kind for p in control], [2, 0])
        updated, left = preview_purchase(board, 120, control, CLASSIC_MAP)
        self.assertEqual(left, 120 - TOWERS[2].cost - TOWERS[0].cost)
        self.assertEqual(len(updated), 3)
        self.assertEqual(random_control(advisor, (), 5), ())

    def test_opening_respects_income(self):
        from emberhold.config import TOWERS

        for wave in range(6):
            board, cash = opening(CLASSIC_MAP, wave, 17)
            self.assertEqual(
                cash + sum(TOWERS[k].cost for k in board.values()),
                CLASSIC_SPEC.start_cash + wave * CLASSIC_SPEC.income,
            )
            self.assertGreaterEqual(cash, CLASSIC_SPEC.start_cash)

    def test_repeated_case_and_roundtrip(self):
        row = run_case(CLASSIC_SPEC, 42, 1, sites=1, pair_limit=0)
        self.assertEqual(row, run_case(CLASSIC_SPEC, 42, 1, sites=1, pair_limit=0))
        self.assertEqual(row.hold_damage, 10)
        self.assertIn("同价随机", summary([row]))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "实验.csv"
            save_csv(path, [row])
            with path.open(encoding="utf-8-sig", newline="") as f:
                saved = list(csv.DictReader(f))
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["suggestion"], row.suggestion)
            self.assertEqual(int(saved[0]["improvement"]), row.improvement)
            with self.assertRaises(FileExistsError):
                save_csv(path, [row])

    def test_cli_validates_before_running(self):
        for args in [["--waves", "0"], ["--waves", "1", "1"], ["--sites", "0"], ["--seeds", "-1"]]:
            with (
                self.subTest(args=args),
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                main(args)
        out = io.StringIO()
        with redirect_stdout(out):
            main(["--map", "pass", "--waves", "1", "--sites", "1", "--single", "--economy"])
        self.assertIn("1 个独立局面", out.getvalue())
