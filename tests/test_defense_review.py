"""用真实波次和存档验证战报对照、历史隔离、批量导出。"""

import csv
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pygame as pg

from emberhold.config import Order
from emberhold.defense_memory import prefer_less_covered
from emberhold.defense_review import DefenseReview, Outcome, plan_wave
from emberhold.game import Game
from emberhold.reports import save
from emberhold.simulation import Field
from emberhold.terrain import CLASSIC_MAP, generate_map
from scripts.review_defense import analyze, changes, main, save_csv


def example_game() -> Game:
    """按灰壁 42 号首波推荐方案建两座狙击塔，再记录下一波。"""
    pg.font.init()
    game = Game(seed=42)
    game.edit((4, 8))
    game.edit((5, 6))
    game.launch()
    game.action("skip")
    game.action("return")
    game.launch()
    return game


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.game = example_game()

    def setUp(self):
        self.history = deepcopy(self.game.history)
        self.review = DefenseReview(self.history, 0, self.game.terrain)

    def test_real_first_wave_and_independent_removals(self):
        self.assertEqual(self.review.actual.damage, 0)
        self.assertEqual([item.cell for item in self.review.rows], [(4, 8), (5, 6)])
        self.assertEqual([item.delta for item in self.review.rows], [0, 0])
        for item in self.review.rows:
            self.assertEqual(item.fixed.team, self.history[0].decision.team)
            self.assertEqual(item.fixed.leaks * 2, item.fixed.damage)
        self.assertEqual(self.review.replan((4, 8)).damage, 8)
        self.assertEqual(self.review.replan((5, 6)).damage, 8)
        self.assertEqual(self.history, self.game.history)

    def test_only_prior_waves_are_visible(self):
        with patch(
            "emberhold.defense_review.prefer_less_covered", wraps=prefer_less_covered
        ) as memory:
            self.review.replan((4, 8))
            memory.assert_not_called()
            second = DefenseReview(self.history, 1, self.game.terrain)
            second.replan((5, 6))
            memory.assert_called_once()
            self.assertEqual(len(second.previous), 1)
            self.assertIs(second.previous[0], self.history[0])

    def test_second_wave_independent_simulator_agrees(self):
        review = DefenseReview(self.history, 1, self.game.terrain)
        battle = self.history[1]
        for item in review.rows:
            board = {p: k for p, k in battle.board.items() if p != item.cell}
            field = Field(board, terrain=self.game.terrain, modifier=self.game.modifiers[1])
            result = field.simulate(battle.decision.team, True, battle.hp)
            self.assertEqual(item.fixed.damage, result.damage)
            self.assertEqual(item.fixed.leaks, result.leaks)

    def test_repeat_requests_reuse_the_same_search(self):
        with patch("emberhold.defense_review.plan_wave", wraps=plan_wave) as planner:
            self.assertIsNone(self.review.cached((5, 6)))
            a = self.review.replan((5, 6))
            b = self.review.replan((5, 6))
            self.assertIs(a, b)
            planner.assert_called_once()
            board, hp, previous, terrain, modifier, seed = planner.call_args.args
            self.assertEqual(board, {(4, 8): 1})
            self.assertEqual(hp, self.history[0].hp)
            self.assertEqual(previous, [])
            self.assertIs(terrain, self.game.terrain)
            self.assertEqual(modifier, self.game.modifiers[0])
            self.assertEqual(seed, 42)

    def test_mismatched_forecast_never_enters_cache(self):
        decision = deepcopy(self.history[0].decision)
        decision.forecast = 30
        with patch("emberhold.defense_review.plan_wave", return_value=decision):
            with self.assertRaises(RuntimeError):
                self.review.replan((5, 6))
        self.assertIsNone(self.review.cached((5, 6)))

    def test_invalid_selection_and_terrain(self):
        for index in (-1, 2):
            with self.assertRaises(ValueError):
                DefenseReview(self.history, index, self.game.terrain)
        with self.assertRaises(ValueError):
            DefenseReview(self.history, 0, generate_map(43))
        with self.assertRaises(ValueError):
            self.review.replan((0, 0))

    def test_classic_board_does_not_use_random_defense_memory(self):
        game = Game(classic=True)
        game.edit((11, 6))
        with patch("emberhold.defense_review.prefer_less_covered", side_effect=AssertionError):
            game.launch()
            game.launch()
            review = DefenseReview(game.history, 1, CLASSIC_MAP)
            result = review.replan((11, 6))
            self.assertLessEqual(result.damage, game.history[1].hp)

    def test_compare_old_orders_and_tactical_orders(self):
        route = ((0, 2), (1, 2))
        old = Outcome(((0, route),), 3, 1)
        same = Outcome((Order(0, route),), 0, 0)
        delay = Outcome((Order(0, route, 2),), 3, 1)
        changed = Outcome((Order(1, ((0, 8), (1, 8))),), 7, 1)
        self.assertEqual(changes(old, same), "指令相同")
        self.assertEqual(changes(old, delay), "时序")
        self.assertEqual(changes(old, changed), "编队、入口集合、路线序列")


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example = example_game().history

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = save(self.example, self.root)
        self.csv = self.root / "results" / "复盘.csv"

    def test_select_wave_with_full_history(self):
        before = self.path.read_bytes()
        with patch("emberhold.defense_review.plan_wave", wraps=plan_wave) as planner:
            rows = analyze(self.path, wave=2, top=1, replan=True)
            planner.assert_called_once()
            self.assertEqual(len(planner.call_args.args[2]), 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["波次"], 2)
        self.assertEqual(rows[0]["种子"], 42)
        self.assertIsInstance(rows[0]["重算损血"], int)
        self.assertEqual(self.path.read_bytes(), before)

    def test_default_export_leaves_replan_fields_empty(self):
        with patch("emberhold.defense_review.plan_wave", side_effect=AssertionError):
            rows = analyze(self.path)
        self.assertEqual([r["波次"] for r in rows], [1, 1, 2, 2])
        self.assertEqual([r["原指令损血差排名"] for r in rows], [1, 2, 1, 2])
        save_csv(self.csv, rows)
        with self.csv.open(encoding="utf-8-sig", newline="") as stream:
            data = list(csv.DictReader(stream))
        self.assertEqual(data[0]["实战损血"], "0")
        self.assertEqual(data[0]["重算损血"], "")
        self.assertEqual(data[0]["建筑"], "狙击塔")
        before = self.csv.read_bytes()
        with self.assertRaises(FileExistsError):
            save_csv(self.csv, rows)
        self.assertEqual(self.csv.read_bytes(), before)

    def test_command_reproduces_reference_example(self):
        args = [str(self.path), "--wave", "1", "--replan", "--csv", str(self.csv)]
        with redirect_stdout(io.StringIO()) as out:
            main(args)
        self.assertIn("共 2 次", out.getvalue())
        self.assertIn("实战 0  移除后原指令 0  重算 8", out.getvalue())
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            main(args)
        self.assertEqual(error.exception.code, 2)

    def test_other_map_and_barricade(self):
        game = Game(map_key="citadel", seed=42)
        game.tool = 3
        game.edit((10, 6))
        game.launch()
        path = save(game.history, self.root)
        rows = analyze(path, replan=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["地图"], game.spec.name)
        self.assertEqual(rows[0]["建筑"], "路障")
        self.assertEqual(rows[0]["原指令损血差"], 0)

    def test_empty_board_skipped(self):
        game = Game(classic=True)
        game.launch()
        path = save(game.history, self.root)
        self.assertEqual(analyze(path), [])
        with self.assertRaises(ValueError):
            save_csv(self.csv, [])
        self.assertFalse(self.csv.exists())

    def test_invalid_filters(self):
        for wave, top in ((0, 1), (3, 1), (1, 0), (1, -2)):
            with self.subTest(wave=wave, top=top), self.assertRaises(ValueError):
                analyze(self.path, wave=wave, top=top)

    def test_corrupt_later_wave_blocks_partial_export(self):
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data[1]["remaining"] = -1
        self.path.write_text(json.dumps(data), encoding="utf-8")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main([str(self.path), "--wave", "1", "--csv", str(self.csv)])
        self.assertFalse(self.csv.exists())
