"""按真实射击放行、库存、塔兵克制和读档后重试的无窗口回归。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pygame as pg

from emberhold.agent import plan
from emberhold.art import font, label
from emberhold.chronicle import events
from emberhold.config import HP, FireGate, Order, get_map_spec, normalize_order
from emberhold.game import Game
from emberhold.modifiers import NONE_MODIFIER, get_modifier
from emberhold.reports import fire_summary, load, save
from emberhold.rules import build_error, inventory, validate
from emberhold.saves import apply_save, load_match, save_match
from emberhold.simulation import Field
from emberhold.terrain import default_map


class FireControlTests(unittest.TestCase):
    def test_inventory_and_budget(self):
        t = default_map(get_map_spec("pass", "extreme"))
        path = Field({}, t).routes()[0]
        self.assertEqual(inventory(5, 96, NONE_MODIFIER), (9, 3, 2))
        self.assertEqual(inventory(1, 41, NONE_MODIFIER)[2], 0)
        self.assertEqual(inventory(5, 96, get_modifier("shadow_raid"))[2], 2)
        validate({}, 5, tuple((kind, path) for kind in (1, 1, 2, 2, 0, 0, 0)), t)
        with self.assertRaisesRegex(ValueError, "库存"):
            validate({}, 5, ((2, path),) * 3, t)
        with self.assertRaisesRegex(ValueError, "预算"):
            validate({}, 5, ((1, path),) * 3 + ((2, path),) * 2 + ((0, path),), t)

    def test_mortar_waits_for_real_shot(self):
        board = {(11, 8): 2}
        d = plan(board, 1, HP)
        field = Field(board)
        self.assertEqual((d.forecast, d.alternative), (9, 7))
        orders = tuple(map(normalize_order, d.team))
        self.assertEqual(d.rival, tuple((o.kind, o.path) for o in orders))
        control = next(o.gate for o in orders if o.gate)
        self.assertEqual(control.towers, ((11, 8),))
        for delay in (0, 2):
            team = list(orders)
            team[control.lead] = team[control.lead]._replace(delay=delay)
            validate(board, 1, tuple(team))
            result = field.simulate(tuple(team), True)
            fast = field.simulate(tuple(team))
            self.assertEqual(
                (fast.damage, fast.releases, fast.waits),
                (result.damage, result.releases, result.waits),
            )
            shot = next(i for i, f in enumerate(result.frames) if f.shots)
            release = next(
                i
                for i, f in enumerate(result.frames)
                if any(reason == "趁装填推进" for _, reason in f.signals)
            )
            self.assertEqual((shot, release), (26 + delay, 26 + delay))
            self.assertEqual(result.frames[shot].shots[0][1], control.lead)
            self.assertEqual(result.frames[shot].reloads[0][1], 4)
            self.assertGreater(result.waits, 0)
            self.assertLess(result.splash_hits, field.simulate(d.rival).splash_hits)
            self.assertEqual(result.damage, 9)
            # 固定错峰 3 拍恰能躲过第一发，但同样的时差不能适应先锋晚到。
            fixed = tuple(Order(o.kind, o.path, 3 if o.gate else o.delay) for o in team)
            self.assertEqual(field.simulate(fixed).damage, 9 if not delay else 7)

    def test_intercept_reserve_timeout_and_removal(self):
        b = {(7, 7): 2, (4, 5): 0}
        f = Field(b)
        path = f.find_route((0, 8), 0)
        g = FireGate(0, ((7, 7),), 0, 1)
        team = ((0, path), Order(0, path, gate=g), Order(0, path, gate=g))
        validate(b, 0, team)
        frames = f.simulate(team, True).frames
        self.assertEqual(frames[5].shots, [((4, 5), 0, 14, True)])
        self.assertIn((1, "补派先锋"), frames[5].signals)
        self.assertIn((2, "超时推进"), frames[6].signals)
        self.assertIn((2, "威胁解除"), Field({}).simulate(team, True).frames[0].signals)
        with self.assertRaises(ValueError):
            validate(b, 0, team[:2] + (Order(0, path, gate=g._replace(lead=2)),))

    def test_crossfire_requires_both_towers(self):
        board = {(0, 7): 0, (0, 10): 1}
        field = Field(board)
        path = Field({}).find_route((0, 2), 0)
        # 狙击在第 1、4 拍开火，机枪第 3 拍打空。第 4 拍两者同时处于装填期。
        gate = FireGate(0, tuple(board), 0)
        team = ((1, path), Order(0, path, gate=gate))
        validate(board, 1, team)
        frames = field.simulate(team, True).frames
        self.assertEqual([f.signals for f in frames[:4]], [((1, "等待火力间隙"),)] * 4)
        self.assertIn((1, "趁装填推进"), frames[4].signals)
        self.assertEqual(
            Field({(0, 10): 1}).simulate(team, True).frames[1].signals, ((1, "趁装填推进"),)
        )

    def test_agent_changes_composition_when_counter_is_missing(self):
        from emberhold.config import TOWERS
        from scripts.balance import CLOSE_WINS, LAYOUTS

        for difficulty, wave, layout, tower, replacement, unit in (
            ("standard", 5, LAYOUTS["前置"], 0, 1, 2),
            ("extreme", 3, CLOSE_WINS["pass"][:6], 1, 0, 1),
            ("extreme", 5, CLOSE_WINS["pass"], 2, 0, 0),
        ):
            terrain = default_map(get_map_spec("pass", difficulty))
            before = {(x, y): k for k, x, y in layout}
            after = {p: replacement if k == tower else k for p, k in before.items()}
            decisions = []
            for board in (before, after):
                money = terrain.spec.start_cash + wave * terrain.spec.income
                self.assertLessEqual(sum(TOWERS[k].cost for k in board.values()), money)
                decisions.append(plan(board, wave, HP, terrain=terrain))
            base, changed = decisions
            with self.subTest(tower=tower):
                self.assertGreater(changed.forecast, base.forecast)
                self.assertGreater(
                    sum(o[0] == unit for o in changed.team), sum(o[0] == unit for o in base.team)
                )

    def test_independent_clocks_and_magazine(self):
        for kind, expected in [(0, [0, 1, 2, 5]), (1, [0, 3, 6]), (2, [0, 4, 8])]:
            field = Field({(3, 9): kind})
            path = field.find_route((0, 8), 0)
            ticks = [t for t, f in enumerate(field.simulate(((1, path),), True).frames) if f.shots]
            self.assertEqual(ticks[: len(expected)], expected)
        f = Field({(3, 9): 0}, modifier=get_modifier("emp"))
        ticks = [t for t, fr in enumerate(f.simulate(((1, path),), True).frames) if fr.shots]
        self.assertEqual(ticks[:4], [0, 2, 4, 8])

    def test_same_tile_same_budget_counter_matrix(self):
        """两图每个入口选最短路中段的相邻塔位，用 50 金分别购一座塔。"""
        for key, spots in [
            ("pass", [(7, 5), (8, 8), (6, 10)]),
            ("citadel", [(7, 5), (15, 7), (7, 15), (5, 7)]),
        ]:
            terrain = default_map(get_map_spec(key, "extreme"))
            for entry, spot in zip(terrain.spec.gates, spots, strict=True):
                path = Field({}, terrain).find_route(entry, 0)
                for counter, (unit, n) in enumerate(((2, 2), (1, 2), (0, 8))):
                    team = ((unit, path),) * n
                    leaks = []
                    for tower in range(3):
                        self.assertFalse(build_error({}, 50, spot, tower, terrain))
                        board = {spot: tower}
                        validate(board, 5, team, terrain)
                        leaks.append(Field(board, terrain).simulate(team).leaks)
                    with self.subTest(map=key, entry=entry, unit=unit):
                        defended = leaks.pop(counter)
                        self.assertGreaterEqual((min(leaks) - defended) / n, 0.25)


class RetryTests(unittest.TestCase):
    def setUp(self):
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(font.cache_clear)
        self.addCleanup(label.cache_clear)

    def test_retry_after_prep_and_result_saves(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            game = Game(classic=True)
            game.tool = 2
            game.edit((11, 8))
            game.launch()
            game.action("skip")
            game.action("return")
            opening = (dict(game.board), game.cash, game.hp)
            self.assertGreater(game.hp, 0)
            game.tool = 0
            game.edit((14, 6))
            self.assertLess(game.cash, opening[1])
            saved = save_match(game, "slot_1", root)
            payload = json.loads(saved.read_text(encoding="utf8"))
            payload["history"][0]["coins"] += 1
            (root / "slot_3.json").write_text(json.dumps(payload), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "金币"):
                load_match("slot_3", root)
            for phase in ("live", "prep", "report"):
                if phase == "prep":
                    apply_save(game, load_match("slot_1", root))
                game.launch()
                game.action("skip")
                if phase == "report":
                    save_match(game, "slot_2", root)
                    apply_save(game, load_match("slot_2", root))
                game.action("retry")
                self.assertEqual((game.board, game.cash, game.hp), opening)
                self.assertEqual(len(game.history), 1)
                game.tool = 0
                game.edit((14, 6))

    def test_retry_lost_extreme_wave_keeps_seed_and_cash(self):
        with tempfile.TemporaryDirectory() as folder, patch("emberhold.game.save"):
            game = Game(map_key="citadel", difficulty="extreme", seed=1016)
            original = (game.hp, game.cash, game.seed, game.modifiers)
            for _ in range(2):
                game.launch()
                game.action("skip")
                self.assertEqual(game.hp, 0)
                save_match(game, "autosave", Path(folder))
                apply_save(game, load_match("autosave", Path(folder)))
                game.action("retry")
                self.assertEqual((game.hp, game.cash, game.seed, game.modifiers), original)
                self.assertEqual((game.board, game.history), ({}, []))

    def test_versioned_storage_and_order_roundtrip(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("emberhold.saves.userdata_folder", return_value=Path(folder)),
        ):
            root = Path(folder)
            legacy = root / "saves" / "autosave.json"
            legacy.parent.mkdir()
            legacy.write_text('{"version":1}', encoding="utf8")
            game = Game(classic=True)
            game.tool = 2
            game.edit((11, 8))
            game.launch()
            game.action("skip")
            game.action("return")
            game.launch()
            self.assertGreater(game.battle.result.releases, 0)
            self.assertIn("T26 迫击炮击中斥候", fire_summary(game.battle))
            self.assertIn("突破 1 人", fire_summary(game.battle))
            marks = events(game.battle)
            self.assertIn("趁装填推进", marks[26])
            self.assertNotIn("集结释放", marks[26])
            save_match(game, "autosave")
            self.assertEqual(legacy.read_text(encoding="utf8"), '{"version":1}')
            self.assertEqual(load_match("autosave").history[-1].result, game.battle.result)
            path = save(game.history, root)
            self.assertEqual(load(path)[-1].result, game.battle.result)
            data = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(len(data[-1]), 15)
            order = next(o for o in data[-1]["orders"] if "gate" in o)
            order["gate"]["timeout"] = True
            path.write_text(json.dumps(data), encoding="utf8")
            with self.assertRaises(ValueError):
                load(path)
            del data[0]["orders"][0]["rules"]
            path.write_text(json.dumps(data), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "版本"):
                load(path)
