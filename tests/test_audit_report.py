"""离线战报审计脚本的无窗口单元测试。所有临时文件均写入系统临时目录。"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from emberhold.agent import Decision, plan
from emberhold.config import BUDGET, GATES, HP, INCOME, START, TOWERS
from emberhold.reports import Battle, load, save
from emberhold.simulation import Field
from emberhold.stats import summarize_match
from scripts.audit_report import audit_report, format_report, main
from scripts.balance import LAYOUTS

REPO_ROOT = Path(__file__).resolve().parents[1]


def _build_match(spec: list[tuple[int, int, int]]) -> list[Battle]:
    """按固定购买顺序模拟整局战斗，生成可用于审计测试的 Battle 列表。"""
    board: dict[tuple[int, int], int] = {}
    cash = START
    hp = HP
    queue = list(spec)
    history: list[Battle] = []
    for wave_idx in range(len(BUDGET)):
        opening = (dict(board), cash)
        while queue and cash >= TOWERS[queue[0][0]].cost:
            kind, x, y = queue.pop(0)
            board[x, y] = kind
            cash -= TOWERS[kind].cost
        decision = plan(board, wave_idx, hp)
        result = Field(board).simulate(decision.team, True, hp)
        history.append(Battle(dict(board), hp, cash, decision, result, opening))
        hp -= result.damage
        if not hp:
            break
        cash += INCOME
    return history


def _run_main(argv: list[str]) -> tuple[int, str, str]:
    """在当前进程调用 main()，捕获退出码与标准输出/标准错误。"""
    stdout = io.StringIO()
    stderr = io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        code = main(argv)
    return code, stdout.getvalue(), stderr.getvalue()


class AuditReportTests(unittest.TestCase):
    """覆盖 scripts.audit_report 的输出格式、统计一致性、异常处理与子进程入口。"""

    def test_audit_outcomes_text_and_json(self):
        """通关、失守与局部对局战报在文本与 JSON 模式下均与 summarize_match 一致。"""
        win_history = _build_match(LAYOUTS["双狙"])
        defeat_history = _build_match(LAYOUTS["空地"])
        partial_history = win_history[:1]
        cases = [
            ("双狙通关", win_history, "won", "六波通关"),
            ("空地失守", defeat_history, "defeat", "炉心失守"),
            ("单波局部", partial_history, "partial", "局部对局"),
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for label, history, status_code, status_label in cases:
                with self.subTest(case=label):
                    report_path = save(history, root)
                    expected = summarize_match(load(report_path))
                    self.assertEqual(audit_report(report_path), expected)

                    code, out, err = _run_main([str(report_path)])
                    self.assertEqual(code, 0)
                    self.assertEqual(err, "")
                    self.assertIn(f"对局结果：{status_label}", out)
                    self.assertIn(
                        f"波次进度：{expected.waves_cleared} / {expected.waves_played}", out
                    )
                    self.assertIn(f"终局炉心：{expected.final_hp} / {HP}", out)
                    self.assertIn(f"规划耗时均值 {expected.mean_ms:.1f} ms", out)

                    jcode, jout, jerr = _run_main([str(report_path), "--json"])
                    self.assertEqual(jcode, 0)
                    self.assertEqual(jerr, "")
                    payload = json.loads(jout)
                    self.assertEqual(payload["source"], str(report_path))
                    self.assertEqual(payload["status"], status_code)
                    summary = payload["summary"]
                    self.assertEqual(summary["complete"], expected.complete)
                    self.assertEqual(summary["won"], expected.won)
                    self.assertEqual(summary["final_hp"], expected.final_hp)
                    self.assertEqual(summary["total_damage"], expected.total_damage)
                    self.assertEqual(summary["total_kills"], expected.total_kills)
                    self.assertEqual(len(summary["waves"]), len(expected.waves))

    def test_towers_detail_order_and_overkill_label(self):
        """--towers 按 (行, 列) 排序含路障零计数，并显式标注含过杀的标称伤害。"""
        board = {(2, 3): 2, (3, 2): 3, (1, 1): 3}
        routes = Field(board).routes()
        path = next(p for p in routes if p[0] == GATES[0])
        team = ((0, path),)
        result = Field(board).simulate(team, record=True, hp=HP)
        decision = Decision(team, result.damage, team, result.damage, 1, len(routes), 2)
        battle = Battle(board, HP, START, decision, result, (dict(board), START))

        empty_decision = plan({}, 0, HP)
        empty_result = Field({}).simulate(empty_decision.team, True, HP)
        empty_battle = Battle({}, HP, START, empty_decision, empty_result, ({}, START))

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report_path = save([battle], root)
            code, out, err = _run_main([str(report_path), "--towers"])
            self.assertEqual((code, err), (0, ""))
            tower_lines = [
                line.strip() for line in out.splitlines() if line.strip().startswith("-")
            ]
            self.assertEqual(
                tower_lines,
                [
                    "- 路障 (1, 1)：开火 0 次 | 标称伤害 0 | 击杀 0",
                    "- 路障 (3, 2)：开火 0 次 | 标称伤害 0 | 击杀 0",
                    f"- 迫击炮 (2, 3)：开火 1 次 | 标称伤害 {TOWERS[2].damage} | 击杀 1",
                ],
            )

            empty_path = save([empty_battle], root)
            text = format_report(audit_report(empty_path), empty_path, show_towers=True)
            self.assertIn("单塔明细：本波无建筑", text)

    def test_error_paths_return_nonzero_and_clean_stdout(self):
        """缺失文件、目录、坏编码、坏 JSON、篡改损血均返回 1 且 stdout 为空。"""
        decision = plan({}, 0, HP)
        result = Field({}).simulate(decision.team, True, HP)
        battle = Battle({}, HP, START, decision, result, ({}, START))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            missing = root / "missing.json"

            bad_utf8 = root / "bad_utf8.json"
            bad_utf8.write_bytes(b"\xff\xfe\x00")

            bad_json = root / "bad.json"
            bad_json.write_text("{broken", encoding="utf8")

            valid = save([battle], root)
            raw = json.loads(valid.read_text(encoding="utf8"))
            raw[0]["actual"] -= 1
            raw[0]["forecast"] -= 1
            raw[0]["remaining"] += 1
            tampered = root / "tampered.json"
            tampered.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf8")

            for label, target in [
                ("missing", missing),
                ("directory", root),
                ("bad_utf8", bad_utf8),
                ("bad_json", bad_json),
                ("tampered", tampered),
            ]:
                with self.subTest(error=label):
                    code, out, err = _run_main([str(target)])
                    self.assertEqual(code, 1)
                    self.assertEqual(out, "")
                    self.assertIn("战报审计失败", err)

            with self.assertRaises(SystemExit) as ctx:
                _run_main([])
            self.assertEqual(ctx.exception.code, 2)

    def test_cli_subprocess_and_no_pygame(self):
        """真实 python -m 子进程在正常与失败路径退出码准确，且全程不导入 pygame。"""
        env = {**os.environ, "PYTHONUTF8": "1"}
        probe = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, scripts.audit_report; assert 'pygame' not in sys.modules",
            ],
            cwd=REPO_ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf8",
            timeout=15,
            check=False,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)

        decision = plan({}, 0, HP)
        result = Field({}).simulate(decision.team, True, HP)
        battle = Battle({}, HP, START, decision, result, ({}, START))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report_path = save([battle], root)

            for extra_args in ([], ["--towers"], ["--json"]):
                with self.subTest(args=extra_args):
                    proc = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "scripts.audit_report",
                            str(report_path),
                            *extra_args,
                        ],
                        cwd=REPO_ROOT,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        encoding="utf8",
                        timeout=15,
                        check=False,
                    )
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(proc.stderr, "")
                    if "--json" in extra_args:
                        data = json.loads(proc.stdout)
                        self.assertEqual(data["status"], "partial")
                    else:
                        self.assertIn("局部对局", proc.stdout)

            bad = subprocess.run(
                [sys.executable, "-m", "scripts.audit_report", str(root / "nope.json")],
                cwd=REPO_ROOT,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf8",
                timeout=15,
                check=False,
            )
            self.assertEqual(bad.returncode, 1)
            self.assertEqual(bad.stdout, "")
            self.assertIn("战报审计失败", bad.stderr)

    def test_json_keeps_full_unit_counts_while_text_omits_zero(self):
        """首波未解锁幽影时，文本模式省略 0 计数兵种，JSON 模式仍完整保留。"""
        decision = plan({}, 0, HP)
        result = Field({}).simulate(decision.team, True, HP)
        battle = Battle({}, HP, START, decision, result, ({}, START))
        with tempfile.TemporaryDirectory() as folder:
            report_path = save([battle], Path(folder))
            code, text_out, text_err = _run_main([str(report_path)])
            self.assertEqual((code, text_err), (0, ""))
            self.assertNotIn("幽影×0", text_out)

            jcode, json_out, json_err = _run_main([str(report_path), "--json"])
            self.assertEqual((jcode, json_err), (0, ""))
            counts = json.loads(json_out)["summary"]["waves"][0]["unit_counts"]
            self.assertEqual(counts.get("幽影"), 0)
            self.assertEqual(set(counts.keys()), {"斥候", "重甲", "幽影"})


if __name__ == "__main__":
    unittest.main()
