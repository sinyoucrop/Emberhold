"""随机场景布防实验回归测试。"""

import contextlib
import csv
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from emberhold.config import CITADEL_SPEC
from emberhold.robustness import Trial, batch, common_trials, metrics, simulate
from scripts.balance import CITADEL_LAYOUTS, LAYOUTS
from scripts.scenario_experiment import export, main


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

    def test_export(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "results"
            main(["--count", "1", "--layouts", "双狙", "机枪", "--output", str(folder)])
            with (folder / "scenario_details.csv").open(encoding="utf-8-sig", newline="") as file:
                data = list(csv.DictReader(file))
            self.assertEqual(len(data), 2)
            self.assertIn("(11, 6)", data[0]["不可布置原因"])
            with (folder / "scenario_summary.csv").open(encoding="utf-8-sig", newline="") as file:
                summary = list(csv.DictReader(file))
            self.assertEqual(summary[0]["有效胜率"], "")
            self.assertEqual(summary[-1]["场景数"], "0")
            with self.assertRaises(FileExistsError):
                export([], folder)

    def test_modes(self):
        with self.assertRaises(ValueError):
            simulate("空地", [], 1000, mode="invalid")
        with patch("emberhold.robustness.roll_modifiers") as roll:
            a = simulate("双狙", LAYOUTS["双狙"], 1000, mode="classic")
            b = simulate("双狙", LAYOUTS["双狙"], 1000, mode="terrain")
            self.assertIsNotNone(a.hp)
            self.assertIsNone(b.hp)
            roll.assert_not_called()

    def test_control_seed(self):
        from emberhold.runner import run_match

        with patch("emberhold.robustness.run_match", wraps=run_match) as run:
            for mode in ("classic", "terrain", "full"):
                simulate("空地", [], 1003, mode=mode)
            classic, terrain, full = [c.kwargs for c in run.call_args_list]
            self.assertEqual([c["seed"] for c in (classic, terrain, full)], [1003] * 3)
            self.assertEqual(terrain["terrain"], full["terrain"])
            self.assertIsNone(terrain["modifiers"])
            self.assertIsNotNone(full["modifiers"])

    def test_citadel_map_support(self):
        """验证 robustness 与 scenario_experiment 均支持余烬中庭地图并校验预设名。"""
        from emberhold.runner import run_match

        classic_trial = simulate(
            "四面均衡", CITADEL_LAYOUTS["四面均衡"], 1000, mode="classic", map_key="citadel"
        )
        self.assertIsNotNone(classic_trial.hp)
        self.assertGreater(classic_trial.waves, 0)

        with patch("emberhold.robustness.run_match", wraps=run_match) as run:
            rows = batch({"空地": CITADEL_LAYOUTS["空地"]}, [1], mode="full", map_key="citadel")
        self.assertEqual(len(rows), 1)
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["terrain"].spec, CITADEL_SPEC)
        self.assertEqual(kwargs["terrain"].seed, 1)
        self.assertEqual(len(kwargs["modifiers"]), len(CITADEL_SPEC.budget))
        self.assertEqual(kwargs["seed"], 1)

        with self.assertRaises(ValueError):
            simulate("空地", [], 1, map_key="unknown")

        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "citadel_results"
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                main(
                    [
                        "--map",
                        "citadel",
                        "--mode",
                        "classic",
                        "--count",
                        "1",
                        "--layouts",
                        "空地",
                        "--output",
                        str(folder),
                    ]
                )
            self.assertIn("余烬中庭（citadel）", stdout.getvalue())
            with (folder / "scenario_details.csv").open(encoding="utf-8-sig", newline="") as file:
                data = list(csv.DictReader(file))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["布局"], "空地")
            self.assertEqual(data[0]["剩余生命"], "0")

            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as ctx,
            ):
                main(
                    [
                        "--map",
                        "citadel",
                        "--layouts",
                        "双狙",
                        "--output",
                        str(Path(tmp) / "bad_out"),
                    ]
                )
            self.assertEqual(ctx.exception.code, 2)
