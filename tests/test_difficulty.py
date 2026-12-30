"""难度档位（标准攻势 / 高压攻势）、战报向后兼容持久化与界面切换测试。"""

import json
import os
import tempfile
import unittest
from pathlib import Path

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
    HP,
    UNITS,
    get_map_spec,
    validate_difficulty,
)
from emberhold.defense_review import DefenseReview
from emberhold.game import Game
from emberhold.reports import Battle, load, save
from emberhold.simulation import Field
from emberhold.stats import summarize_match
from emberhold.terrain import default_map
from scripts.balance import CITADEL_LAYOUTS, LAYOUTS, evaluate_layout


class DifficultyConfigTests(unittest.TestCase):
    """验证难度校验、双地图高压预算与三兵种大波次基线。"""

    def test_validate_difficulty_and_map_specs(self):
        for diff in DIFFICULTIES:
            self.assertEqual(validate_difficulty(diff), diff)
        for bad in ("", "insane", None, 1, True):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_difficulty(bad)  # type: ignore[arg-type]

        for base in ALL_MAP_SPECS:
            std = get_map_spec(base.key, "standard")
            hard = get_map_spec(base.key, "hard")
            self.assertEqual(std.difficulty, "standard")
            self.assertEqual(hard.difficulty, "hard")
            self.assertEqual(std.budget, base.budget)
            self.assertEqual(hard.budget, base.hard_budget)
            self.assertEqual(len(hard.budget), len(std.budget))
            self.assertTrue(all(h > s for h, s in zip(hard.budget, std.budget, strict=True)))
            self.assertEqual(hard.with_difficulty("standard"), std)
            self.assertEqual(
                (hard.start_cash, hard.income, hard.core_buffer),
                (base.start_cash, base.income, base.core_buffer),
            )

    def test_swarm_unit_breakpoints(self):
        """斥候/重甲/幽影保持潮水割草造价、鲜明机制克制与高代价漏兵刻度。"""
        scout, heavy, shadow = UNITS
        self.assertEqual((scout.cost, scout.health, scout.damage), (5, 10, 2))
        self.assertEqual((heavy.cost, heavy.health, heavy.damage), (22, 84, 7))
        self.assertEqual((shadow.cost, shadow.health, shadow.damage), (15, 14, 4))

    def test_balance_presets_standard_and_hard(self):
        """双地图标准与高压难度均保持均衡混搭爽快可通、全纯单塔全败且高压更具压迫感。"""
        for map_key, good_name, mono_names in [
            ("pass", "混合", ("机枪", "火炮", "远程")),
            ("citadel", "四面均衡", ("内环机枪", "四隅狙击", "四门火炮")),
        ]:
            layouts = LAYOUTS if map_key == "pass" else CITADEL_LAYOUTS
            std_terrain = default_map(get_map_spec(map_key, "standard"))
            hard_terrain = default_map(get_map_spec(map_key, "hard"))
            std_hp, _ = evaluate_layout(layouts[good_name], terrain=std_terrain)
            hard_hp, _ = evaluate_layout(layouts[good_name], terrain=hard_terrain)
            self.assertGreaterEqual(std_hp, 10)
            self.assertLessEqual(std_hp, HP)
            self.assertGreater(hard_hp, 0)
            self.assertLess(hard_hp, std_hp)
            for mono_name in mono_names:
                mono_hp, _ = evaluate_layout(layouts[mono_name], terrain=std_terrain)
                self.assertEqual(mono_hp, 0, f"{map_key} 纯单塔 {mono_name} 应失守")


class DifficultyReportTests(unittest.TestCase):
    """验证标准模式保持 15 字段兼容，高压模式完整往返并拒绝篡改。"""

    def _run_two_waves(self, map_key: str, difficulty: str) -> list[Battle]:
        spec = get_map_spec(map_key, difficulty)
        terrain = default_map(spec)
        history: list[Battle] = []
        hp = HP
        for w in range(2):
            d = plan({}, w, hp, terrain=terrain)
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
            loaded = load(path)
            self.assertEqual([b.difficulty for b in loaded], ["standard", "standard"])

    def test_hard_report_roundtrip_stats_review_and_tamper_rejection(self):
        history = self._run_two_waves("pass", "hard")
        spec = get_map_spec("pass", "hard")
        with tempfile.TemporaryDirectory() as folder:
            path = save(history, Path(folder))
            raw = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(raw[0]["difficulty"], "hard")
            self.assertEqual(raw[0]["budget"], spec.budget[0])

            loaded = load(path)
            self.assertEqual([b.difficulty for b in loaded], ["hard", "hard"])
            summary = summarize_match(loaded)
            self.assertEqual(summary.total_budget, spec.budget[0] + spec.budget[1])

            review = DefenseReview(loaded, 0, default_map(spec))
            self.assertEqual(review.actual.damage, loaded[0].result.damage)
            with self.assertRaises(ValueError):
                DefenseReview(loaded, 0, default_map(get_map_spec("pass", "standard")))

            # 篡改第 2 波难度字段须被拒绝。
            raw[1]["difficulty"] = "standard"
            tampered = Path(folder) / "tampered_mismatch.json"
            tampered.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf8")
            with self.assertRaises(ValueError):
                load(tampered)

            # 未知难度标识须被拒绝。
            raw[0]["difficulty"] = "nightmare"
            bad_diff = Path(folder) / "tampered_bad.json"
            bad_diff.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf8")
            with self.assertRaises(ValueError):
                load(bad_diff)


class DifficultyUITests(unittest.TestCase):
    """验证新局弹窗的难度切换、HUD 预算更新与非默认难度徽章绘制。"""

    def setUp(self):
        pg.init()
        pg.font.init()
        self.addCleanup(pg.font.quit)
        for cache in (font, label):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

    def test_modal_difficulty_switch_and_render(self):
        game = Game(classic=True, muted=True)
        self.assertEqual(game.difficulty, DEFAULT_DIFFICULTY)
        self.assertEqual(game.spec.budget, CLASSIC_SPEC.budget)

        game.action("new")
        game.draw()
        actions = {action for _, action in game.buttons}
        self.assertIn("choose_difficulty:standard", actions)
        self.assertIn("choose_difficulty:hard", actions)

        game.action("choose_difficulty:hard")
        self.assertEqual(game.difficulty, "standard")
        self.assertEqual(game._modal_difficulty, "hard")
        game.draw()

        game.action("reset_classic")
        self.assertEqual(game.difficulty, "hard")
        self.assertEqual(game.spec.budget, CLASSIC_SPEC.hard_budget)
        self.assertIn(DIFFICULTY_LABELS["hard"], game.message)
        game.draw()

        # 切换到余烬中庭高压并开一局，验证 launch 写入 Battle.difficulty。
        game.action("new")
        game.action("choose_map:citadel")
        game.action("choose_difficulty:hard")
        game.action("reset_classic")
        self.assertEqual((game.map_key, game.difficulty), ("citadel", "hard"))
        game.launch()
        self.assertEqual(game.history[0].difficulty, "hard")

        with self.assertRaises(ValueError):
            Game(difficulty="invalid", muted=True)

        from main import build_desktop_game, parse_args

        args = parse_args(["--map", "citadel", "--difficulty", "hard", "--classic", "--mute"])
        self.assertEqual(args.difficulty, "hard")
        desktop = build_desktop_game(args)
        self.assertEqual((desktop.map_key, desktop.difficulty), ("citadel", "hard"))
        self.assertEqual(desktop.spec.budget, get_map_spec("citadel", "hard").budget)


if __name__ == "__main__":
    unittest.main()
