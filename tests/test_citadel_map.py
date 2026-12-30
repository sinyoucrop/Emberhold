"""双地图体系与中心炉心大图「余烬中庭」的无窗口回归测试。"""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.agent import gates, plan
from emberhold.archive import DesktopGame
from emberhold.art import center, font, gate_direction, grid_metrics, label
from emberhold.config import (
    CITADEL_SPEC,
    CLASSIC_SPEC,
    HP,
    TOWERS,
    dist,
    get_map_spec,
)
from emberhold.game import Game
from emberhold.modifiers import MODIFIERS, NONE_MODIFIER, roll_modifiers
from emberhold.reports import load, save
from emberhold.rules import build_error, connected, validate
from emberhold.runner import random_layout, run_match
from emberhold.simulation import Field
from emberhold.stats import summarize_match
from emberhold.tactics import analyze_defense, preview_placement
from emberhold.terrain import CITADEL_MAP, GATE_CLEARANCE, build_map, generate_map
from scripts.balance import CITADEL_LAYOUTS, evaluate_layout


class CitadelMapTests(unittest.TestCase):
    """覆盖中心炉心 12 格护域、四门连通、随机生成、战报往返与双图界面切换。"""

    def test_map_specs_and_center_core_buffer(self):
        """验证双地图注册表、余烬中庭中心坐标、12 格完整菱形护域及禁建规则。"""
        self.assertEqual(get_map_spec("pass"), CLASSIC_SPEC)
        self.assertEqual(get_map_spec("citadel"), CITADEL_SPEC)
        with self.assertRaises(ValueError):
            get_map_spec("unknown_map")

        self.assertEqual(CITADEL_SPEC.size, 21)
        self.assertEqual(CITADEL_SPEC.core, (10, 10))
        self.assertEqual(CITADEL_SPEC.core_buffer, 3)
        self.assertEqual(CITADEL_SPEC.min_disjoint_paths, 3)
        self.assertEqual(CITADEL_SPEC.emp_targets, 2)
        self.assertEqual(len(CITADEL_SPEC.gates), 4)
        self.assertEqual(len(CITADEL_MAP.core_zone), 24)
        self.assertTrue(CITADEL_MAP.is_classic)
        self.assertTrue(connected(set(), terrain=CITADEL_MAP))

        for cell in sorted(CITADEL_MAP.core_zone):
            self.assertLessEqual(dist(cell, CITADEL_SPEC.core), CITADEL_SPEC.core_buffer)
            for kind in range(len(TOWERS)):
                with self.subTest(cell=cell, kind=kind):
                    err = build_error({}, 999, cell, kind, terrain=CITADEL_MAP)
                    self.assertIn("炉心护域", err)

        # 入口朝向应分别指向地图内侧。
        directions = [gate_direction(g, CITADEL_SPEC) for g in CITADEL_SPEC.gates]
        self.assertEqual(directions, ["down", "left", "up", "right"])

    def test_citadel_four_gate_connectivity_and_barricade_cap(self):
        """封死四门任一入口均须被拒绝；路障上限按 12 座执行。"""
        gate_seals = [
            ("北门", [(9, 0), (11, 0)], (10, 1)),
            ("东门", [(20, 9), (20, 11)], (19, 10)),
            ("南门", [(9, 20), (11, 20)], (10, 19)),
            ("西门", [(0, 9), (0, 11)], (1, 10)),
        ]
        for label_name, pre_cells, last_cell in gate_seals:
            with self.subTest(gate=label_name):
                board = {cell: 3 for cell in pre_cells}
                self.assertTrue(connected(set(board), terrain=CITADEL_MAP))
                err = build_error(board, 999, last_cell, 3, terrain=CITADEL_MAP)
                self.assertIn("不能封死", err)

        # 3 条不共格通路校验：用路障把 3 格护域外圈（距离 4）封至只剩南北 2 个口子应被拒绝。
        ring_dist4 = [
            (x, y)
            for x in range(CITADEL_SPEC.size)
            for y in range(CITADEL_SPEC.size)
            if dist((x, y), CITADEL_SPEC.core) == 4
        ]
        keep_two = {(10, 6), (10, 14)}
        seal_cells = [c for c in ring_dist4 if c not in keep_two]
        self.assertFalse(connected(set(seal_cells), terrain=CITADEL_MAP))
        # 若保留 3 个口子（如北/南/东），则满足 3 条不共格通路。
        keep_three = {(10, 6), (10, 14), (14, 10)}
        self.assertTrue(
            connected(set(c for c in ring_dist4 if c not in keep_three), terrain=CITADEL_MAP)
        )
        # 路障上限 12 座：放满 12 座后拒绝第 13 座路障，但仍允许放攻击塔。
        spots = sorted(c for c in CITADEL_MAP.buildable if c[0] == 1 and 1 <= c[1] <= 19)
        board = {cell: 3 for cell in spots[: CITADEL_SPEC.max_barricades]}
        extra = spots[CITADEL_SPEC.max_barricades]
        self.assertIn("上限", build_error(board, 999, extra, 3, terrain=CITADEL_MAP))
        self.assertEqual(build_error(board, 999, extra, 0, terrain=CITADEL_MAP), "")

    def test_citadel_procedural_generation_30_seeds(self):
        """连续 30 个种子在余烬中庭均生成确定、合法、避开四门净空与中心护域的地形。"""
        seen = set()
        for seed in range(1, 31):
            terrain = generate_map(seed, spec=CITADEL_SPEC)
            self.assertEqual(terrain, generate_map(seed, spec=CITADEL_SPEC))
            self.assertEqual(terrain.spec, CITADEL_SPEC)
            self.assertEqual(len(terrain.rocks), CITADEL_SPEC.random_rock_count)
            self.assertFalse(terrain.is_classic)
            self.assertTrue(connected(set(), terrain=terrain))
            for rock in terrain.rocks:
                self.assertGreater(dist(rock, CITADEL_SPEC.core), CITADEL_SPEC.core_buffer)
                for gate in CITADEL_SPEC.gates:
                    self.assertGreater(dist(rock, gate), GATE_CLEARANCE)
            seen.add(terrain.rocks)
        self.assertGreater(len(seen), 25)

        with self.assertRaises(ValueError):
            build_map([(10, 9)], spec=CITADEL_SPEC)  # 中心护域内禁放岩石
        with self.assertRaises(ValueError):
            build_map([(21, 0)], spec=CITADEL_SPEC)  # 越界坐标

    def test_citadel_tactics_simulation_and_report_roundtrip(self):
        """验证余烬中庭态势分析、编队校验、悬赏经济、战报存读与防篡改。"""
        board = {(8, 8): 1, (12, 8): 1, (12, 12): 1, (8, 12): 1}
        defense = analyze_defense(board, terrain=CITADEL_MAP)
        self.assertEqual(len(defense.safest_routes), 4)
        self.assertIsNotNone(defense.weakest_gate)
        preview = preview_placement(board, (10, 6), 2, base=defense, terrain=CITADEL_MAP)
        self.assertIsNotNone(preview)
        self.assertIsNone(preview_placement(board, (10, 7), 0, base=defense, terrain=CITADEL_MAP))
        self.assertIsNone(preview_placement(board, (10, 9), 0, base=defense, terrain=CITADEL_MAP))

        decision = plan(board, 0, HP, limit=80, terrain=CITADEL_MAP)
        validate(board, 0, decision.team, terrain=CITADEL_MAP)
        result = Field(board, terrain=CITADEL_MAP).simulate(decision.team, record=True, hp=HP)
        self.assertEqual(result.damage, decision.forecast)
        self.assertTrue(gates(decision.team, CITADEL_SPEC))

        # 余烬中庭词条悬赏应发放 CITADEL_SPEC.bounty_bonus（18 金）。
        bounty = MODIFIERS["bounty"]
        mods = (NONE_MODIFIER, bounty, NONE_MODIFIER, NONE_MODIFIER, NONE_MODIFIER, NONE_MODIFIER)
        bounty_hist = run_match(
            CITADEL_LAYOUTS["四面均衡"][:4], limit=60, terrain=CITADEL_MAP, modifiers=mods
        )
        self.assertGreaterEqual(len(bounty_hist), 3)
        self.assertEqual(
            bounty_hist[2].cash,
            bounty_hist[1].cash + CITADEL_SPEC.income + CITADEL_SPEC.bounty_bonus,
        )

        # 随机余烬中庭整局战报存读往返与篡改拦截。
        seed = 3030
        terrain = generate_map(seed, spec=CITADEL_SPEC)
        rand_mods = roll_modifiers(seed)
        layout = random_layout(seed, count=10, allow_barricade=True, terrain=terrain)
        history = run_match(layout, limit=60, terrain=terrain, modifiers=rand_mods, seed=seed)
        expected = summarize_match(history)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            saved = save(history, root)
            raw = json.loads(saved.read_text(encoding="utf8"))
            self.assertEqual(raw[0]["map"], "citadel")
            self.assertEqual(raw[0]["seed"], seed)
            self.assertEqual(len(raw[0]["rocks"]), CITADEL_SPEC.random_rock_count)

            loaded = load(saved)
            self.assertEqual(len(loaded), len(history))
            self.assertEqual(loaded[0].map_key, "citadel")
            self.assertEqual(summarize_match(loaded), expected)

            # 篡改未知地图或跨波切换地图均须拒绝。
            bad_map = copy.deepcopy(raw)
            bad_map[0]["map"] = "nonexistent"
            p_bad = root / "bad_map.json"
            p_bad.write_text(json.dumps(bad_map, ensure_ascii=False), encoding="utf8")
            with self.assertRaises(ValueError):
                load(p_bad)

            if len(raw) > 1:
                mixed_map = copy.deepcopy(raw)
                mixed_map[1]["map"] = "pass"
                p_mixed = root / "mixed_map.json"
                p_mixed.write_text(json.dumps(mixed_map, ensure_ascii=False), encoding="utf8")
                with self.assertRaises(ValueError):
                    load(p_mixed)

    def test_citadel_balance_layouts_valid(self):
        """余烬中庭平衡脚本空地应失守，四面均衡应能打通六波且预演等于实战。"""
        empty_hp, _ = evaluate_layout(CITADEL_LAYOUTS["空地"], terrain=CITADEL_MAP)
        bal_hp, bal_pat = evaluate_layout(CITADEL_LAYOUTS["四面均衡"], terrain=CITADEL_MAP)
        self.assertEqual(empty_hp, 0)
        self.assertGreater(bal_hp, 0)
        self.assertEqual(len(bal_pat), len(CITADEL_SPEC.budget))

    def test_dual_map_ui_and_archive_headless(self):
        """无窗口验证界面切换至余烬中庭、坐标命中、态势预览、战斗回放与档案同图挑战。"""
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with (
                patch("emberhold.game.save"),
                patch("emberhold.archive.report_folder", return_value=root),
            ):
                desktop = DesktopGame(classic=True)
                self.assertEqual(desktop.map_key, "pass")
                self.assertEqual(desktop.metrics, grid_metrics(16))
                desktop.draw()

                # 通过地图/重开弹窗切换至「余烬中庭」经典固定图。
                desktop.action("new")
                desktop.draw()
                desktop.action("choose_map:citadel")
                desktop.draw()
                desktop.action("reset_classic")
                self.assertEqual(desktop.map_key, "citadel")
                self.assertEqual(desktop.cash, CITADEL_SPEC.start_cash)
                self.assertEqual(desktop.metrics, grid_metrics(21))
                desktop.draw()

                # 验证鼠标像素到 21×21 逻辑格的反算精确命中中心护域与合法空地。
                desktop.tool = 1
                desktop.mouse = center((10, 9), desktop.metrics)
                self.assertEqual(desktop.cell, (10, 9))
                desktop.click(1)
                self.assertNotIn((10, 9), desktop.board)
                self.assertIn("炉心护域", desktop.message)

                for cell in ((8, 8), (12, 8), (12, 12), (8, 12)):
                    desktop.mouse = center(cell, desktop.metrics)
                    self.assertEqual(desktop.cell, cell)
                    desktop.click(1)
                self.assertEqual(len(desktop.board), 4)

                # 热力 + 四门路线预览、开战、逐拍播放、战报与统计弹窗全流程无异常绘制。
                desktop.overlay_mode = 2
                desktop.mouse = center((10, 7), desktop.metrics)
                desktop.draw()
                desktop.launch()
                for idx in range(min(5, len(desktop.battle.result.frames))):
                    desktop.frame = idx + 0.35
                    desktop.draw()
                desktop.action("skip")
                desktop.draw()
                desktop.action("stats")
                desktop.draw()
                desktop.action("quitmodal")

                # 将余烬中庭随机局写入档案目录，测试档案只读打开与同图挑战切换。
                citadel_seed = 4040
                citadel_terrain = generate_map(citadel_seed, spec=CITADEL_SPEC)
                hist = run_match(
                    [],
                    limit=30,
                    terrain=citadel_terrain,
                    modifiers=roll_modifiers(citadel_seed),
                    seed=citadel_seed,
                )
                save(hist, root)

                live = Game(classic=True, map_key="pass")
                self.assertEqual(live.map_key, "pass")
                desktop.reset(classic=True, map_key="pass")
                desktop.key(pg.K_F2)
                arch = desktop.active
                arch.draw()
                arch.action(0)
                arch.draw()
                self.assertEqual(arch.map_key, "citadel")
                self.assertEqual(arch.metrics, grid_metrics(21))
                arch.action("challenge")
                arch.draw()
                arch.action("confirm")
                self.assertIs(desktop.active, desktop)
                self.assertEqual(desktop.map_key, "citadel")
                self.assertEqual(desktop.seed, citadel_seed)
                self.assertEqual(desktop.terrain, citadel_terrain)


if __name__ == "__main__":
    unittest.main()
