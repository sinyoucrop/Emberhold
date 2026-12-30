"""无头对局执行器与多布局批量评测脚本的无窗口单元测试。所有临时文件均写入系统临时目录。"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from emberhold.config import BUDGET, BUILDABLE, CITADEL_SPEC, CORE, GATES, ROCKS, START, TOWERS
from emberhold.reports import load, save
from emberhold.runner import (
    evaluate_layouts,
    load_blueprints,
    random_layout,
    run_match,
    validate_spec,
)
from emberhold.stats import summarize_match
from scripts.audit_report import audit_report
from scripts.balance import LAYOUTS, evaluate_layout
from scripts.evaluate import build_aggregate, main

REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_main(argv: list[str]) -> tuple[int, str, str]:
    """在当前进程调用 scripts.evaluate.main() 并捕获退出码与标准流。"""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class RunnerTests(unittest.TestCase):
    """覆盖 emberhold.runner 的执行一致性、蓝图校验与随机布局生成。"""

    def test_run_match_matches_balance_on_all_presets(self):
        """全部 9 套预设布局的终局生命、逐波损血与出兵序均与 scripts.balance 完全一致。"""
        for name, spec in LAYOUTS.items():
            with self.subTest(layout=name):
                expected_hp, expected_pattern = evaluate_layout(spec)
                history = run_match(spec)
                summary = summarize_match(history)
                actual_pattern = [
                    f"{b.result.damage}:" + "".join(str(item[0]) for item in b.decision.team)
                    for b in history
                ]
                self.assertEqual(summary.final_hp, expected_hp)
                self.assertEqual(actual_pattern, expected_pattern)
                # 首波建造前快照必须保留空棋盘与初始资金。
                self.assertEqual(history[0].opening, ({}, START))
                if spec:
                    self.assertGreater(len(history[0].board), 0)
                    self.assertLess(history[0].cash, START)

    def test_run_match_roundtrip_with_reports_and_audit(self):
        """run_match 产出的 Battle 经 reports.save/load 与 audit_report 全链路一致。"""
        history = run_match(LAYOUTS["双狙"])
        expected = summarize_match(history)
        with tempfile.TemporaryDirectory() as folder:
            saved = save(history, Path(folder))
            self.assertEqual(summarize_match(load(saved)), expected)
            self.assertEqual(audit_report(saved), expected)

    def test_run_match_record_false_preserves_damage(self):
        """关闭帧记录时伤害与突破数不变，帧列表为空。"""
        with_frames = run_match(LAYOUTS["空地"], record=True)
        without_frames = run_match(LAYOUTS["空地"], record=False)
        self.assertEqual(len(with_frames), len(without_frames))
        for full, light in zip(with_frames, without_frames):
            self.assertEqual(full.result.damage, light.result.damage)
            self.assertEqual(full.result.leaks, light.result.leaks)
            self.assertEqual(light.result.frames, [])

    def test_validate_spec_and_run_match_reject_invalid_inputs(self):
        """非法类型、bool 冒充 int、不可建格、重复格、阻断双通路与非法 limit 均抛出 ValueError。"""
        rock = next(iter(ROCKS))
        bad_specs = [
            "not-a-spec",
            [(0, 1)],
            [(True, 1, 1)],
            [(0, False, 1)],
            [(len(TOWERS), 1, 1)],
            [(-1, 1, 1)],
            [(0, rock[0], rock[1])],
            [(0, GATES[0][0], GATES[0][1])],
            [(0, CORE[0], CORE[1])],
            [(0, 99, 99)],
            [(0, 1, 1), (1, 1, 1)],
        ]
        for bad in bad_specs:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_spec(bad)  # type: ignore[arg-type]

        # 两个相邻路障同时封死炉心上下两路，必须在落子校验阶段被拒绝。
        with self.assertRaises(ValueError):
            run_match([(3, 15, 7), (3, 15, 9)])

        for bad_limit in (0, -5, True, "100"):
            with self.subTest(bad_limit=bad_limit):
                with self.assertRaises(ValueError):
                    run_match([], limit=bad_limit)  # type: ignore[arg-type]

        with self.assertRaises(ValueError):
            run_match([], record=1)  # type: ignore[arg-type]

    def test_random_layout_deterministic_and_playable(self):
        """同种子随机布局可完全复现、不阻断双通路，且允许按需开启路障。"""
        first = random_layout(100, count=9)
        second = random_layout(100, count=9)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 9)
        self.assertTrue(all(k in (0, 1, 2) and (x, y) in BUILDABLE for k, x, y in first))
        # 验证生成的队列可无异常走完六波无头推演。
        history = run_match(first, limit=40)
        self.assertTrue(1 <= len(history) <= len(BUDGET))

        # 采样大量建筑开启路障时应能出现路障编号 3。
        with_barricades = random_layout(7, count=30, allow_barricade=True)
        self.assertIn(3, {k for k, _, _ in with_barricades})

        with self.assertRaises(ValueError):
            random_layout(True, count=3)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            random_layout(1, count=-1)
        with self.assertRaises(ValueError):
            random_layout(1, count=len(BUILDABLE))
        with self.assertRaises(ValueError):
            random_layout(1, count=3, allow_barricade=1)  # type: ignore[arg-type]

    def test_load_blueprints_valid_and_invalid(self):
        """支持数字编号与中文建筑名、空蓝图对照，并拦截各类损坏蓝图。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            good = root / "good.json"
            good.write_text(
                json.dumps(
                    {
                        "空地对照": [],
                        "混合写法": [["狙击塔", 11, 6], [1, 11, 10], ["路障", 13, 9]],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf8",
            )
            loaded = load_blueprints(good)
            self.assertEqual(loaded["空地对照"], [])
            self.assertEqual(loaded["混合写法"], [(1, 11, 6), (1, 11, 10), (3, 13, 9)])

            bad_payloads: list[tuple[str, str]] = [
                ("empty_obj", "{}"),
                ("list_top", "[]"),
                ("blank_name", '{"   ": []}'),
                ("dup_stripped", '{"A": [], " A ": []}'),
                ("non_list_steps", '{"A": 123}'),
                ("bad_len", '{"A": [[0, 1]]}'),
                ("unknown_name", '{"A": [["激光塔", 1, 1]]}'),
                ("bool_kind", '{"A": [[true, 1, 1]]}'),
                ("invalid_json", "{broken"),
            ]
            for label, content in bad_payloads:
                with self.subTest(case=label):
                    bad_file = root / f"{label}.json"
                    bad_file.write_text(content, encoding="utf8")
                    with self.assertRaises(ValueError):
                        load_blueprints(bad_file)

            with self.assertRaises(OSError):
                load_blueprints(root / "missing.json")

    def test_evaluate_layouts_save_reports_and_errors(self):
        """evaluate_layouts 导出标准战报可被 audit_report 验证，空集合触发 ValueError。"""
        with tempfile.TemporaryDirectory() as folder:
            out_dir = Path(folder) / "reports"
            records = evaluate_layouts(
                {"空地": LAYOUTS["空地"], "双狙": LAYOUTS["双狙"]},
                source="preset",
                limit=60,
                save_dir=out_dir,
            )
            self.assertEqual(len(records), 2)
            self.assertFalse(records[0].summary.won)
            self.assertTrue(records[1].summary.won)
            for rec in records:
                self.assertIsNotNone(rec.report_path)
                path = Path(rec.report_path or "")
                self.assertTrue(path.is_file())
                self.assertEqual(audit_report(path), rec.summary)

        with self.assertRaises(ValueError):
            evaluate_layouts({})
        with self.assertRaises(ValueError):
            build_aggregate([], limit=100)


class EvaluateCliTests(unittest.TestCase):
    """覆盖 scripts.evaluate 的文本/JSON 输出、参数组合、异常退出码与零 pygame 依赖。"""

    def test_cli_presets_json_blueprint_random_and_save_reports(self):
        """验证筛选预设、自定义蓝图、随机布局、限流、战报落地与 JSON 结构一致。"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bp_file = root / "custom.json"
            bp_file.write_text(
                json.dumps({"双狙蓝图": [["狙击塔", 11, 6], ["狙击塔", 11, 10]]}),
                encoding="utf8",
            )
            report_dir = root / "saved"

            code, out, err = _run_main(
                [
                    "--layouts",
                    "空地",
                    "--blueprint",
                    str(bp_file),
                    "--random",
                    "1",
                    "--seed",
                    "42",
                    "--buildings",
                    "4",
                    "--limit",
                    "50",
                    "--save-reports",
                    str(report_dir),
                ]
            )
            self.assertEqual((code, err), (0, ""))
            self.assertIn("共 3 套布防", out)
            self.assertIn("空地 [preset]", out)
            self.assertIn("双狙蓝图 [blueprint]", out)
            self.assertIn("随机#1(seed=42) [random]", out)
            self.assertIn("战报文件：", out)
            saved_files = sorted(report_dir.glob("*.json"))
            self.assertEqual(len(saved_files), 3)
            for saved in saved_files:
                audit_report(saved)

            jcode, jout, jerr = _run_main(["--layouts", "双狙", "空地", "--limit", "50", "--json"])
            self.assertEqual((jcode, jerr), (0, ""))
            payload = json.loads(jout)
            self.assertEqual(payload["limit"], 50)
            self.assertEqual(payload["total_layouts"], 2)
            self.assertEqual(payload["wins"], 1)
            self.assertAlmostEqual(payload["win_rate"], 0.5)
            self.assertEqual([r["name"] for r in payload["results"]], ["双狙", "空地"])
            self.assertEqual(payload["results"][0]["summary"]["won"], True)
            self.assertEqual(payload["results"][1]["summary"]["final_hp"], 0)

    def test_cli_error_exit_codes(self):
        """语义错误或文件缺失返回 1 且 stdout 为空；命令行语法错误返回 2。"""
        cases = [
            ["--layouts", "不存在的布局"],
            ["--random", "-1"],
            ["--buildings", "-1"],
            ["--limit", "0"],
            ["--blueprint", "/nonexistent/path/for/emberhold_test.json"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                code, out, err = _run_main(argv)
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertIn("批量评测失败：", err)

        with tempfile.TemporaryDirectory() as folder:
            dup_bp = Path(folder) / "dup.json"
            dup_bp.write_text(json.dumps({"双狙": []}), encoding="utf8")
            code, out, err = _run_main(["--layouts", "双狙", "--blueprint", str(dup_bp)])
            self.assertEqual(code, 1)
            self.assertEqual(out, "")
            self.assertIn("重名", err)

        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(SystemExit) as ctx:
                main(["--unknown-flag"])
        self.assertEqual(ctx.exception.code, 2)

    def test_subprocess_cli_and_no_pygame_import(self):
        """真实子进程运行模块入口，确认输出正常且不导入 pygame。"""
        env = dict(os.environ, PYTHONUTF8="1")
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "scripts.evaluate",
                "--layouts",
                "空地",
                "--limit",
                "40",
                "--json",
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["total_layouts"], 1)
        self.assertEqual(payload["results"][0]["summary"]["final_hp"], 0)

        check_code = (
            "import sys, emberhold.runner, scripts.evaluate; "
            "assert 'pygame' not in sys.modules, list(sys.modules)"
        )
        no_pg = subprocess.run(
            [sys.executable, "-c", check_code],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(no_pg.returncode, 0, msg=no_pg.stderr)

    def test_cli_citadel_random_terrain_and_modifiers(self):
        """验证余烬中庭地图、随机地形、波次词条、默认推演上限及战报保存闭环。"""
        with tempfile.TemporaryDirectory() as folder:
            report_dir = Path(folder) / "citadel_reports"
            code, out, err = _run_main(
                [
                    "--map",
                    "citadel",
                    "--layouts",
                    "空地",
                    "四面均衡",
                    "--limit",
                    "30",
                    "--json",
                ]
            )
            self.assertEqual((code, err), (0, ""))
            payload = json.loads(out)
            self.assertEqual(payload["map"], "citadel")
            self.assertEqual(payload["map_name"], "余烬中庭")
            self.assertFalse(payload["random_terrain"])
            self.assertIsNone(payload["seed"])
            self.assertEqual(payload["modifiers"], [])
            self.assertEqual(payload["total_layouts"], 2)
            self.assertEqual(payload["results"][0]["summary"]["final_hp"], 0)
            self.assertGreaterEqual(payload["results"][1]["summary"]["waves_played"], 1)

            tcode, tout, terr = _run_main(
                [
                    "--map",
                    "citadel",
                    "--random-terrain",
                    "--modifiers",
                    "--random",
                    "1",
                    "--seed",
                    "42",
                    "--buildings",
                    "4",
                    "--limit",
                    "30",
                    "--save-reports",
                    str(report_dir),
                ]
            )
            self.assertEqual((tcode, terr), (0, ""))
            self.assertIn("余烬中庭(citadel)", tout)
            self.assertIn("随机地形#42", tout)
            self.assertIn("词条：", tout)
            saved_files = sorted(report_dir.glob("*.json"))
            self.assertEqual(len(saved_files), 1)
            raw = json.loads(saved_files[0].read_text(encoding="utf8"))
            self.assertEqual(raw[0]["map"], "citadel")
            self.assertEqual(raw[0]["seed"], 42)
            self.assertEqual(len(raw[0]["rocks"]), CITADEL_SPEC.random_rock_count)
            audit_report(saved_files[0])

            mcode, mout, merr = _run_main(
                ["--map", "pass", "--modifiers", "--layouts", "空地", "--limit", "30", "--json"]
            )
            self.assertEqual((mcode, merr), (0, ""))
            mpayload = json.loads(mout)
            self.assertEqual(mpayload["map"], "pass")
            self.assertEqual(mpayload["seed"], 42)
            self.assertEqual(len(mpayload["modifiers"]), len(BUDGET))
            self.assertEqual(mpayload["modifiers"][0], "none")

            # 传入其他地图的预设名应返回退出码 1。
            bad_code, bad_out, bad_err = _run_main(["--map", "citadel", "--layouts", "双狙"])
            self.assertEqual(bad_code, 1)
            self.assertEqual(bad_out, "")
            self.assertIn("未知预设布局", bad_err)

            # 不传 --limit 时余烬中庭默认采用 CITADEL_SPEC.max_plans（600）。
            from emberhold.runner import evaluate_layouts as real_eval

            with patch("scripts.evaluate.evaluate_layouts", wraps=real_eval) as spy_eval:
                dcode, _, derr = _run_main(["--map", "citadel", "--layouts", "空地", "--json"])
            self.assertEqual((dcode, derr), (0, ""))
            self.assertEqual(spy_eval.call_args.kwargs["limit"], CITADEL_SPEC.max_plans)


if __name__ == "__main__":
    unittest.main()
