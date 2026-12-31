"""四档统一难度条（新手 / 标准 / 困难 / 极难）、战报向后兼容持久化与界面切换测试。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame as pg

from emberhold.agent import plan
from emberhold.art import font, label
from emberhold.config import (
    ALL_MAP_SPECS,
    CLASSIC_SPEC,
    DEFAULT_DIFFICULTY,
    DIFFICULTIES,
    DIFFICULTY_LABELS,
    DIFFICULTY_PROFILES,
    DIFFICULTY_SHORT_LABELS,
    HEAVY_ARMOR,
    HP,
    MG_SHADOW_BONUS,
    MORTAR_SPLASH_RADIUS,
    MORTAR_SPLASH_RATIO,
    SHADOW_MORTAR_RESIST,
    SNIPER_HEAVY_BONUS,
    TOWERS,
    UNITS,
    DifficultyProfile,
    get_difficulty_profile,
    get_map_spec,
    validate_difficulty,
)
from emberhold.defense_review import DefenseReview, plan_wave
from emberhold.game import Game
from emberhold.reports import Battle, load, save
from emberhold.simulation import Field
from emberhold.stats import summarize_match
from emberhold.terrain import default_map
from scripts.balance import CITADEL_LAYOUTS, LAYOUTS, evaluate_layout


class DifficultyConfigTests(unittest.TestCase):
    """验证四档难度配置、方案 B 策略映射、双地图预算递增与反割草平衡门禁。"""

    def test_validate_difficulty_and_map_specs(self):
        self.assertEqual(DIFFICULTIES, ("novice", "standard", "hard", "extreme"))
        self.assertEqual(DEFAULT_DIFFICULTY, "standard")
        expected_labels = {
            "novice": "新手",
            "standard": "标准",
            "hard": "困难",
            "extreme": "极难",
        }
        expected_ai = {
            "novice": "basic",
            "standard": "tactical",
            "hard": "tactical",
            "extreme": "tactical",
        }
        for diff in DIFFICULTIES:
            self.assertEqual(validate_difficulty(diff), diff)
            profile = get_difficulty_profile(diff)
            self.assertIsInstance(profile, DifficultyProfile)
            self.assertIs(profile, DIFFICULTY_PROFILES[diff])
            self.assertEqual(profile.label, expected_labels[diff])
            self.assertEqual(DIFFICULTY_LABELS[diff], expected_labels[diff])
            self.assertEqual(DIFFICULTY_SHORT_LABELS[diff], expected_labels[diff])
            self.assertEqual(profile.ai_mode, expected_ai[diff])
        for bad in ("", "insane", None, 1, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_difficulty(bad)  # type: ignore[arg-type]
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                get_difficulty_profile(bad)  # type: ignore[arg-type]

        for base in ALL_MAP_SPECS:
            specs = {diff: get_map_spec(base.key, diff) for diff in DIFFICULTIES}
            nov, std, hard, ext = (specs[d] for d in DIFFICULTIES)
            for diff, sp in specs.items():
                self.assertEqual(sp.difficulty, diff)
                self.assertEqual(len(sp.budget), len(base.budget))
                # 跨档切换不得改变推演上限、经济与护域规则（保证三档 tactical 参数完全一致）。
                self.assertEqual(
                    (sp.max_plans, sp.start_cash, sp.income, sp.bounty_bonus, sp.core_buffer),
                    (
                        base.max_plans,
                        base.start_cash,
                        base.income,
                        base.bounty_bonus,
                        base.core_buffer,
                    ),
                )
            self.assertEqual(nov.budget, base.novice_budget)
            self.assertEqual(std.budget, base.budget)
            self.assertEqual(hard.budget, base.hard_budget)
            self.assertEqual(ext.budget, base.extreme_budget)
            self.assertTrue(
                all(
                    n < s < h < e
                    for n, s, h, e in zip(
                        nov.budget, std.budget, hard.budget, ext.budget, strict=True
                    )
                ),
                f"{base.key} 四档每波预算必须严格递增",
            )
            # 连续往返切换不得丢失原始标准预算或改动 max_plans。
            self.assertEqual(ext.with_difficulty("novice").with_difficulty("standard"), std)
            self.assertEqual(nov.with_difficulty("hard").with_difficulty("extreme"), ext)

    def test_swarm_unit_breakpoints(self):
        """校验重平衡后的四塔、三兵数值与核心克制常数。"""
        self.assertEqual(HP, 20)
        self.assertEqual(
            [(t.cost, t.radius, t.damage, t.interval) for t in TOWERS],
            [(38, 4, 14, 1), (50, 7, 13, 3), (46, 5, 42, 4), (12, 0, 0, 1)],
        )
        scout, heavy, shadow = UNITS
        self.assertEqual((scout.cost, scout.health, scout.damage), (6, 14, 2))
        self.assertEqual((heavy.cost, heavy.health, heavy.damage), (22, 108, 7))
        self.assertEqual((shadow.cost, shadow.health, shadow.damage), (15, 18, 3))
        self.assertEqual(HEAVY_ARMOR, 9)
        self.assertEqual(SNIPER_HEAVY_BONUS, 26)
        self.assertEqual(MG_SHADOW_BONUS, 4)
        self.assertEqual(MORTAR_SPLASH_RADIUS, 2)
        self.assertEqual(MORTAR_SPLASH_RATIO, 0.65)
        self.assertEqual(SHADOW_MORTAR_RESIST, 0.20)

    def test_balance_presets_all_four_difficulties(self):
        """双地图四档平衡门禁：单塔全败、主流混搭不割草、极难新解惊险通关且跨档严格单调。"""
        cases = [
            (
                "pass",
                ("机枪", "火炮", "远程"),
                ("双狙", "混合", "路障"),
                ("混合",),
            ),
            (
                "citadel",
                ("内环机枪", "四隅狙击", "四门火炮"),
                ("四面均衡", "路障导流"),
                ("四面均衡",),
            ),
        ]
        for map_key, mono_names, mainstream_names, precision_names in cases:
            layouts = LAYOUTS if map_key == "pass" else CITADEL_LAYOUTS
            terrains = {diff: default_map(get_map_spec(map_key, diff)) for diff in DIFFICULTIES}

            # 标准/困难/极难下全部纯单塔阵必败（0 HP）。
            for diff in ("standard", "hard", "extreme"):
                for mono_name in mono_names:
                    with self.subTest(map_key=map_key, diff=diff, mono=mono_name):
                        mono_hp, _ = evaluate_layout(layouts[mono_name], terrain=terrains[diff])
                        self.assertEqual(mono_hp, 0, f"{map_key}/{diff} 纯单塔 {mono_name} 应失守")

            # 标准档主流混搭不再满血割草（0 < hp < HP）。
            for mix_name in mainstream_names:
                with self.subTest(map_key=map_key, mix=mix_name):
                    std_hp, _ = evaluate_layout(layouts[mix_name], terrain=terrains["standard"])
                    self.assertGreater(std_hp, 0)
                    self.assertLess(std_hp, HP)

            # 原有购买队列不变，新胜例单独验证，不能用它替换旧数据。
            for name, layout in layouts.items():
                with self.subTest(map_key=map_key, extreme=name):
                    self.assertEqual(evaluate_layout(layout, terrain=terrains["extreme"])[0], 0)
            from scripts.balance import CLOSE_WINS

            victory, pattern = evaluate_layout(CLOSE_WINS[map_key], terrain=terrains["extreme"])
            self.assertEqual(len(pattern), 6)
            self.assertIn(victory, (1, 2, 3))

            # 同一代表布局跨 4 档严格单调：novice >= standard >= hard >= extreme 且 extreme < standard。
            for check_name in dict.fromkeys((*mainstream_names, *precision_names)):
                with self.subTest(map_key=map_key, monotonic=check_name):
                    hps = [
                        evaluate_layout(layouts[check_name], terrain=terrains[diff])[0]
                        for diff in DIFFICULTIES
                    ]
                    self.assertGreaterEqual(hps[0], hps[1])
                    self.assertGreaterEqual(hps[1], hps[2])
                    self.assertGreaterEqual(hps[2], hps[3])
                    self.assertLess(hps[3], hps[1])


class DifficultyReportTests(unittest.TestCase):
    """验证标准模式保持 15 字段兼容，新手/困难/极难与显式 ai_mode 覆盖完整往返并拒绝篡改。"""

    def _run_two_waves(
        self, map_key: str, difficulty: str, *, ai_mode: str | None = None
    ) -> list[Battle]:
        spec = get_map_spec(map_key, difficulty)
        terrain = default_map(spec)
        resolved_ai = get_difficulty_profile(difficulty).ai_mode if ai_mode is None else ai_mode
        history: list[Battle] = []
        hp = HP
        for w in range(2):
            d = plan({}, w, hp, terrain=terrain, ai_mode=resolved_ai)
            res = Field({}, terrain=terrain).simulate(d.team, True, hp)
            history.append(
                Battle(
                    {},
                    hp,
                    spec.start_cash,
                    d,
                    res,
                    ({}, spec.start_cash),
                    map_key=spec.key,
                    difficulty=difficulty,
                    ai_mode=resolved_ai,
                )
            )
            hp -= res.damage
        return history

    def test_standard_classic_report_preserves_15_fields(self):
        history = self._run_two_waves(CLASSIC_SPEC.key, DEFAULT_DIFFICULTY)
        with tempfile.TemporaryDirectory() as folder:
            path = save(history, Path(folder))
            raw = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(len(raw[0]), 15)
            self.assertNotIn("difficulty", raw[0])
            self.assertNotIn("ai_mode", raw[0])
            loaded = load(path)
            self.assertEqual([b.difficulty for b in loaded], ["standard", "standard"])
            self.assertEqual([b.ai_mode for b in loaded], ["tactical", "tactical"])

    def test_novice_omits_default_ai_mode_and_restores_basic(self):
        history = self._run_two_waves("pass", "novice")
        with tempfile.TemporaryDirectory() as folder:
            path = save(history, Path(folder))
            raw = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(raw[0]["difficulty"], "novice")
            self.assertNotIn("ai_mode", raw[0])
            loaded = load(path)
            self.assertEqual([b.difficulty for b in loaded], ["novice", "novice"])
            self.assertEqual([b.ai_mode for b in loaded], ["basic", "basic"])

    def test_hard_and_extreme_report_roundtrip_override_and_tamper_rejection(self):
        for diff in ("hard", "extreme"):
            with self.subTest(difficulty=diff):
                history = self._run_two_waves("pass", diff)
                spec = get_map_spec("pass", diff)
                with tempfile.TemporaryDirectory() as folder:
                    path = save(history, Path(folder))
                    raw = json.loads(path.read_text(encoding="utf8"))
                    self.assertEqual(raw[0]["difficulty"], diff)
                    self.assertNotIn("ai_mode", raw[0])
                    self.assertEqual(raw[0]["budget"], spec.budget[0])

                    loaded = load(path)
                    self.assertEqual([b.difficulty for b in loaded], [diff, diff])
                    self.assertEqual([b.ai_mode for b in loaded], ["tactical", "tactical"])
                    summary = summarize_match(loaded)
                    self.assertEqual(summary.total_budget, spec.budget[0] + spec.budget[1])

                    review = DefenseReview(loaded, 0, default_map(spec))
                    self.assertEqual(review.actual.damage, loaded[0].result.damage)
                    with self.assertRaises(ValueError):
                        DefenseReview(loaded, 0, default_map(get_map_spec("pass", "standard")))

                    # 篡改第 2 波难度字段须被拒绝。
                    bad_cross = json.loads(json.dumps(raw))
                    bad_cross[1]["difficulty"] = "standard"
                    tampered = Path(folder) / "tampered_mismatch.json"
                    tampered.write_text(json.dumps(bad_cross, ensure_ascii=False), encoding="utf8")
                    with self.assertRaises(ValueError):
                        load(tampered)

                    # 未知难度标识须被拒绝。
                    bad_unknown = json.loads(json.dumps(raw))
                    bad_unknown[0]["difficulty"] = "nightmare"
                    bad_diff = Path(folder) / "tampered_bad.json"
                    bad_diff.write_text(
                        json.dumps(bad_unknown, ensure_ascii=False), encoding="utf8"
                    )
                    with self.assertRaises(ValueError):
                        load(bad_diff)

        # 显式 ai_mode 覆盖（例如极难档手动指定 basic）须持久化并原样还原。
        override_history = self._run_two_waves("pass", "extreme", ai_mode="basic")
        with tempfile.TemporaryDirectory() as folder:
            path = save(override_history, Path(folder))
            raw = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(raw[0]["difficulty"], "extreme")
            self.assertEqual(raw[0]["ai_mode"], "basic")
            loaded = load(path)
            self.assertEqual([b.difficulty for b in loaded], ["extreme", "extreme"])
            self.assertEqual([b.ai_mode for b in loaded], ["basic", "basic"])


class DifficultyUITests(unittest.TestCase):
    """验证新局弹窗 4 档难度条交互（无独立 choose_ai）、HUD 渲染及 CLI 联动。"""

    def setUp(self):
        pg.init()
        pg.font.init()
        self.addCleanup(pg.font.quit)
        for cache in (font, label):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

    def test_modal_difficulty_bar_and_cli(self):
        game = Game(classic=True, muted=True)
        self.assertEqual(game.difficulty, DEFAULT_DIFFICULTY)
        self.assertEqual(game.ai_mode, "tactical")
        self.assertEqual(game.spec.budget, CLASSIC_SPEC.budget)

        game.action("new")
        game.draw()
        actions = {action for _, action in game.buttons}
        for diff in DIFFICULTIES:
            self.assertIn(f"choose_difficulty:{diff}", actions)
        self.assertFalse(any(str(a).startswith("choose_ai:") for a in actions))

        # 切换新手档联动 basic；取消不改变当前对局。
        game.action("choose_difficulty:novice")
        self.assertEqual(game.difficulty, "standard")
        self.assertEqual(game._modal_difficulty, "novice")
        self.assertEqual(game._modal_ai_mode, "basic")
        game.draw()
        game.action("quitmodal")
        self.assertEqual((game.difficulty, game.ai_mode), ("standard", "tactical"))

        # 确认切入新手档后开波传入 basic 且使用新手预算。
        game.action("new")
        game.action("choose_difficulty:novice")
        game.action("reset_classic")
        self.assertEqual((game.difficulty, game.ai_mode), ("novice", "basic"))
        self.assertEqual(game.spec.budget, CLASSIC_SPEC.novice_budget)
        self.assertIn(DIFFICULTY_LABELS["novice"], game.message)
        with patch("emberhold.game.plan_wave", wraps=plan_wave) as mocked:
            game.launch()
            self.assertEqual(mocked.call_args.kwargs["ai_mode"], "basic")
        game.draw()

        # 切换至极难档（余烬中庭）验证联动 tactical 与预算。
        game.action("new")
        game.action("choose_map:citadel")
        game.action("choose_difficulty:extreme")
        self.assertEqual(game._modal_ai_mode, "tactical")
        game.draw()
        game.action("reset_classic")
        self.assertEqual(
            (game.map_key, game.difficulty, game.ai_mode), ("citadel", "extreme", "tactical")
        )
        self.assertEqual(game.spec.budget, get_map_spec("citadel", "extreme").budget)
        self.assertIn(DIFFICULTY_LABELS["extreme"], game.message)
        with patch("emberhold.game.save"):
            game.launch()
        self.assertEqual(game.history[0].difficulty, "extreme")
        self.assertEqual(game.history[0].ai_mode, "tactical")
        game.draw()

        with self.assertRaises(ValueError):
            Game(difficulty="invalid", muted=True)

        from main import build_desktop_game, parse_args

        args = parse_args(["--map", "citadel", "--difficulty", "extreme", "--classic", "--mute"])
        self.assertEqual(args.difficulty, "extreme")
        self.assertIsNone(args.ai_mode)
        desktop = build_desktop_game(args)
        self.assertEqual(
            (desktop.map_key, desktop.difficulty, desktop.ai_mode),
            ("citadel", "extreme", "tactical"),
        )
        self.assertEqual(desktop.spec.budget, get_map_spec("citadel", "extreme").budget)

        novice_args = parse_args(["--difficulty", "novice", "--classic", "--mute"])
        novice_desktop = build_desktop_game(novice_args)
        self.assertEqual((novice_desktop.difficulty, novice_desktop.ai_mode), ("novice", "basic"))

        override_args = parse_args(
            ["--difficulty", "extreme", "--ai-mode", "basic", "--classic", "--mute"]
        )
        self.assertEqual(override_args.ai_mode, "basic")
        override_desktop = build_desktop_game(override_args)
        self.assertEqual(
            (override_desktop.difficulty, override_desktop.ai_mode), ("extreme", "basic")
        )


if __name__ == "__main__":
    unittest.main()
