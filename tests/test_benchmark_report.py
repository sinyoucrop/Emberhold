"""AI 策略档位切换与全链路消融基准 SVG 报告脚本的无窗口单元测试。"""

import io
import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.agent import AI_MODE_LABELS, AI_MODES, plan, validate_ai_mode
from emberhold.art import font, label
from emberhold.config import CLASSIC_SPEC, HP, normalize_order
from emberhold.defense_review import plan_wave
from emberhold.game import Game
from emberhold.modifiers import NONE_MODIFIER
from emberhold.simulation import Field
from emberhold.terrain import CLASSIC_MAP
from scripts import benchmark_report
from scripts.balance import LAYOUTS


class AIModeTests(unittest.TestCase):
    """覆盖 basic / standard / tactical 三档规划语义、兼容性与异常边界。"""

    def test_validate_ai_mode(self):
        for mode in AI_MODES:
            self.assertEqual(validate_ai_mode(mode), mode)
            self.assertIn(mode, AI_MODE_LABELS)
        for bad in ("", "unknown", None, 123, True):
            with self.assertRaises(ValueError):
                validate_ai_mode(bad)  # type: ignore[arg-type]

    def test_basic_uses_only_ground_shortest_paths(self):
        # 混合迫击炮与路障的防线会诱导完全体使用绕火/穿障与时序战术。
        board = {(x, y): k for k, x, y in LAYOUTS["路障"][:4]}
        board[(5, 6)] = 2
        field = Field(board)
        expected_shortest = {
            path
            for g in CLASSIC_SPEC.gates
            if (path := field.find_route(g, 0, pass_barricades=False)) is not None
        }

        basic = plan(board, 3, HP, seed=42, ai_mode="basic")
        self.assertEqual(basic.paths, len(expected_shortest))
        self.assertEqual(basic.genetic_count, 0)
        for raw in basic.team:
            order = normalize_order(raw)
            self.assertIn(order.path, expected_shortest)
            self.assertEqual((order.delay, order.rally), (0, 0))
            self.assertTrue(all(cell not in board for cell in order.path))

        # basic 档强制忽略绕火、遗传与协同战术。
        basic_flags = plan(
            board, 3, HP, seed=42, ai_mode="basic", use_genetic=True, use_tactics=True
        )
        self.assertEqual(
            (basic.team, basic.forecast, basic.count, basic.paths),
            (basic_flags.team, basic_flags.forecast, basic_flags.count, basic_flags.paths),
        )

    def test_tactical_matches_default_and_standard_disables_timing(self):
        board = {(x, y): k for k, x, y in LAYOUTS["中场"][:3]}
        default_dec = plan(board, 2, HP, seed=7)
        tactical_dec = plan(board, 2, HP, seed=7, ai_mode="tactical")
        self.assertEqual(
            (
                default_dec.team,
                default_dec.rival,
                default_dec.forecast,
                default_dec.alternative,
                default_dec.count,
                default_dec.paths,
                default_dec.genetic_count,
            ),
            (
                tactical_dec.team,
                tactical_dec.rival,
                tactical_dec.forecast,
                tactical_dec.alternative,
                tactical_dec.count,
                tactical_dec.paths,
                tactical_dec.genetic_count,
            ),
        )

        standard_dec = plan(board, 2, HP, seed=7, ai_mode="standard")
        explicit_no_tact = plan(board, 2, HP, seed=7, use_genetic=True, use_tactics=False)
        self.assertEqual(
            (standard_dec.team, standard_dec.forecast, standard_dec.count),
            (explicit_no_tact.team, explicit_no_tact.forecast, explicit_no_tact.count),
        )
        for raw in standard_dec.team:
            order = normalize_order(raw)
            self.assertEqual((order.delay, order.rally), (0, 0))

    def test_invalid_ai_mode_rejected(self):
        with self.assertRaises(ValueError):
            plan({}, 0, HP, ai_mode="invalid")
        with self.assertRaises(ValueError):
            plan_wave({}, HP, [], CLASSIC_MAP, NONE_MODIFIER, 42, ai_mode="invalid")
        with self.assertRaises(ValueError):
            Game(ai_mode="invalid")


class GameAIModeUITests(unittest.TestCase):
    """验证新局弹窗四档难度条联动 AI 策略档位、取消不生效、开局生效与无窗口渲染。"""

    def setUp(self):
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

    def test_modal_ai_mode_switch_and_render(self):
        with patch("emberhold.game.save"):
            g = Game(classic=True)
            self.assertEqual((g.difficulty, g.ai_mode), ("standard", "tactical"))

            # 在弹窗内切换难度条后点「继续对局」，不应修改当前对局难度或 AI 档位。
            g.action("new")
            g.draw()
            actions = {action for _, action in g.buttons}
            self.assertFalse(any(str(a).startswith("choose_ai:") for a in actions))
            g.action("choose_difficulty:novice")
            g.draw()
            g.action("quitmodal")
            self.assertEqual((g.difficulty, g.ai_mode), ("standard", "tactical"))

            # 重新打开弹窗，切换到新手档（联动 basic）并开经典图，验证 launch 传入 basic。
            g.action("new")
            g.action("choose_difficulty:novice")
            g.action("reset_classic")
            self.assertEqual((g.difficulty, g.ai_mode), ("novice", "basic"))
            g.draw()
            with patch("emberhold.game.plan_wave", wraps=plan_wave) as mocked:
                g.launch()
                self.assertEqual(mocked.call_args.kwargs["ai_mode"], "basic")
            g.draw()
            g.action("skip")
            g.draw()

            # 切换至困难档并验证联动 tactical 与渲染无异常。
            g.action("new")
            g.action("choose_difficulty:hard")
            g.action("reset_classic")
            self.assertEqual((g.difficulty, g.ai_mode), ("hard", "tactical"))
            g.draw()
            g.launch()
            g.action("skip")
            g.draw()


class BenchmarkReportTests(unittest.TestCase):
    """用单地图单种子小样本验证报告生成、SVG 合法性与防覆盖保护。"""

    def test_small_sample_generation_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "bench_out"
            stdout_buf = io.StringIO()
            with redirect_stdout(stdout_buf):
                rc = benchmark_report.main(
                    [
                        "--output",
                        str(out_dir),
                        "--start",
                        "42",
                        "--seeds",
                        "1",
                        "--maps",
                        "pass",
                        "--waves",
                        "1",
                    ]
                )
            self.assertEqual(rc, 0)

            expected_files = (
                "benchmark_report.md",
                "benchmark_data.json",
                "ablation_damage.svg",
                "advisor_comparison.svg",
            )
            for name in expected_files:
                self.assertTrue((out_dir / name).is_file(), f"缺少产出文件: {name}")

            # 校验两张 SVG 为合法 XML，根节点为 <svg> 且包含关键中文标签。
            ablation_svg = (out_dir / "ablation_damage.svg").read_text(encoding="utf-8")
            advisor_svg = (out_dir / "advisor_comparison.svg").read_text(encoding="utf-8")
            root_ab = ET.fromstring(ablation_svg)
            root_ad = ET.fromstring(advisor_svg)
            self.assertTrue(root_ab.tag.endswith("svg"))
            self.assertTrue(root_ad.tag.endswith("svg"))
            self.assertIn("基础直攻", ablation_svg)
            self.assertIn("完全体协同", ablation_svg)
            self.assertIn("参谋推荐", advisor_svg)

            # 校验 JSON 结构与样本计数。
            payload = json.loads((out_dir / "benchmark_data.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["meta"]["maps"], ["pass"])
            self.assertEqual(payload["meta"]["ablation_waves"], [3, 4, 5, 6])
            pass_ab = payload["ablation"]["pass"]
            self.assertEqual(pass_ab["trials_count"], 4)
            self.assertEqual(
                [v["key"] for v in pass_ab["variants"]], ["basic", "beam", "standard", "tactical"]
            )
            self.assertEqual(payload["advisor"]["pass"]["cases"], 1)

            # 校验 Markdown 内嵌图表与局限性说明。
            md = (out_dir / "benchmark_report.md").read_text(encoding="utf-8")
            self.assertIn("ablation_damage.svg", md)
            self.assertIn("advisor_comparison.svg", md)
            self.assertIn("攻城 AI 四档消融对照", md)
            self.assertIn("防守参谋独立复测汇总", md)
            self.assertIn("局限性与解释边界", md)

            # 拒绝覆盖已存在目录。
            before_md = md
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as err:
                benchmark_report.main(
                    [
                        "--output",
                        str(out_dir),
                        "--start",
                        "42",
                        "--seeds",
                        "1",
                        "--maps",
                        "pass",
                        "--waves",
                        "1",
                    ]
                )
            self.assertEqual(err.exception.code, 2)
            self.assertEqual(
                (out_dir / "benchmark_report.md").read_text(encoding="utf-8"), before_md
            )

    def test_cli_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "invalid_out"
            bad_invocations = (
                ["--output", str(out_dir), "--seeds", "0"],
                ["--output", str(out_dir), "--maps", "pass", "pass"],
                ["--output", str(out_dir), "--waves", "1", "1"],
                ["--output", str(out_dir), "--maps", "pass", "--waves", "7"],
            )
            for argv in bad_invocations:
                with (
                    self.subTest(argv=argv),
                    redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as err,
                ):
                    benchmark_report.main(argv)
                self.assertEqual(err.exception.code, 2)
                self.assertFalse(out_dir.exists())


if __name__ == "__main__":
    unittest.main()
