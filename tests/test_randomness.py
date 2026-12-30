"""随机地形、波次词条抽取、随机模式战报往返与界面切换的无窗口单元测试。"""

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

from emberhold.art import center, font, label
from emberhold.config import BUDGET, CORE, GATES, HP, MAX_BARRICADES, START, dist
from emberhold.game import Game
from emberhold.modifiers import NONE_MODIFIER, get_modifier, roll_modifiers
from emberhold.reports import load, save
from emberhold.rules import connected
from emberhold.runner import random_layout, run_match
from emberhold.stats import summarize_match
from emberhold.terrain import (
    CLASSIC_MAP,
    CORE_BUFFER,
    DEFAULT_ROCK_COUNT,
    GATE_CLEARANCE,
    build_map,
    generate_map,
)
from scripts.audit_report import audit_report


class RandomnessTests(unittest.TestCase):
    """覆盖随机地形合法性、词条抽取约束、战报持久化扩展与界面随机/经典模式交互。"""

    def test_procedural_map_generation_50_seeds(self):
        """连续 50 个随机种子均生成合法、同种子复现、不同种子差异化的成簇地形。"""
        seen_layouts = set()
        for seed in range(1, 51):
            terrain = generate_map(seed)
            self.assertEqual(terrain, generate_map(seed))
            self.assertEqual(terrain.seed, seed)
            self.assertEqual(len(terrain.rocks), DEFAULT_ROCK_COUNT)
            self.assertFalse(terrain.is_classic)
            self.assertTrue(connected(set(), terrain=terrain))
            for rock in terrain.rocks:
                self.assertGreater(dist(rock, CORE), CORE_BUFFER)
                for gate in GATES:
                    self.assertGreater(dist(rock, gate), GATE_CLEARANCE)
            seen_layouts.add(terrain.rocks)
        self.assertGreater(len(seen_layouts), 45)

        # 非法参数校验。
        with self.assertRaises(ValueError):
            generate_map(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            generate_map(1, rock_count=-1)
        with self.assertRaises(ValueError):
            build_map([(15, 8)])  # 岩石不可压在炉心上
        with self.assertRaises(ValueError):
            build_map([(14, 8)])  # 岩石不可落入炉心护域

    def test_roll_modifiers_constraints_and_determinism(self):
        """第 1 波固定常规，第 2–6 波不连抽同词条，暗影突袭不早于第 3 波，悬赏至多 1 次。"""
        distinct_sequences = set()
        for seed in range(100, 160):
            seq = roll_modifiers(seed)
            self.assertEqual(seq, roll_modifiers(seed))
            self.assertEqual(len(seq), len(BUDGET))
            self.assertEqual(seq[0], NONE_MODIFIER)
            for idx in range(1, len(seq)):
                self.assertFalse(seq[idx].is_none)
                self.assertGreaterEqual(idx, seq[idx].min_wave)
                self.assertNotEqual(seq[idx].key, seq[idx - 1].key)
            self.assertLessEqual(sum(1 for mod in seq if mod.is_positive), 1)
            self.assertFalse(seq[-1].is_positive)
            self.assertEqual(roll_modifiers(seed, waves=5), seq[:5])
            distinct_sequences.add(tuple(mod.key for mod in seq))
        self.assertGreater(len(distinct_sequences), 20)

        with self.assertRaises(ValueError):
            roll_modifiers(False)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            roll_modifiers(1, waves=0)
        with self.assertRaises(ValueError):
            get_modifier("unknown_modifier")

    def test_bounty_requires_an_income_phase(self):
        """种子 1000 曾在末波抽到悬赏，前五波与已有战报中的词条仍应有效。"""
        mods = roll_modifiers(1000)
        self.assertEqual([m.key for m in mods[:5]], ["none", "emp", "armored", "surge", "fog"])
        self.assertFalse(mods[-1].is_positive)
        self.assertNotEqual(mods[-1], mods[-2])
        self.assertTrue(any(m.is_positive for seed in range(50) for m in roll_modifiers(seed)))

    def test_random_mode_report_roundtrip_and_tamper_checks(self):
        """随机地形与词条对局战报可完整存读校验，篡改地形/词条/种子均须抛出 ValueError。"""
        seed = 2026
        terrain = generate_map(seed)
        mods = roll_modifiers(seed)
        spec = random_layout(seed, count=8, allow_barricade=True, terrain=terrain)
        history = run_match(spec, limit=80, terrain=terrain, modifiers=mods, seed=seed)
        expected = summarize_match(history)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            saved = save(history, root)
            raw = json.loads(saved.read_text(encoding="utf8"))
            self.assertEqual(raw[0]["seed"], seed)
            self.assertEqual(len(raw[0]["rocks"]), DEFAULT_ROCK_COUNT)
            self.assertNotIn("modifier", raw[0])  # 第 1 波无词条不冗余写入
            if len(raw) > 1:
                self.assertEqual(raw[1]["modifier"], mods[1].key)

            loaded = load(saved)
            self.assertEqual(loaded, [b for b in loaded])
            self.assertEqual(summarize_match(loaded), expected)
            self.assertEqual(audit_report(saved), expected)

            # 篡改词条为未知值、或在第 1 波写入第 3 波才解锁的词条、或跨波偷换岩石均须拒绝。
            bad_mod = copy.deepcopy(raw)
            bad_mod[0]["modifier"] = "invalid_mod"
            p_bad_mod = root / "bad_mod.json"
            p_bad_mod.write_text(json.dumps(bad_mod, ensure_ascii=False), encoding="utf8")
            with self.assertRaises(ValueError):
                load(p_bad_mod)

            early_raid = copy.deepcopy(raw)
            early_raid[0]["modifier"] = "shadow_raid"
            p_early = root / "early_raid.json"
            p_early.write_text(json.dumps(early_raid, ensure_ascii=False), encoding="utf8")
            with self.assertRaises(ValueError):
                load(p_early)

            if len(raw) > 1:
                swap_rocks = copy.deepcopy(raw)
                swap_rocks[1]["rocks"] = [list(c) for c in sorted(generate_map(seed + 1).rocks)]
                p_swap = root / "swap_rocks.json"
                p_swap.write_text(json.dumps(swap_rocks, ensure_ascii=False), encoding="utf8")
                with self.assertRaises(ValueError):
                    load(p_swap)

            # 超过路障上限的篡改战报须被拒绝。
            over_bar = copy.deepcopy(raw[:1])
            free_cells = sorted(terrain.buildable)[: MAX_BARRICADES + 1]
            over_bar[0]["towers"] = [[list(c), "路障"] for c in free_cells]
            p_over = root / "over_bar.json"
            p_over.write_text(json.dumps(over_bar, ensure_ascii=False), encoding="utf8")
            with self.assertRaises(ValueError):
                load(p_over)

    def test_game_default_random_mode_and_ui_switching(self):
        """Game() 默认启动随机模式，支持一键切换经典/随机、渲染各弹窗与完整多波推进。"""
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

        with patch("emberhold.game.save"):
            g = Game()
            self.assertFalse(g.classic)
            self.assertIsNotNone(g.seed)
            self.assertFalse(g.terrain.is_classic)
            self.assertEqual(g.modifiers[0], NONE_MODIFIER)
            self.assertFalse(g.modifiers[1].is_none)
            g.draw()

            # 开局空盘点击顶栏模式按钮直接切到经典图，再点切回随机新图。
            g.action("mode_switch")
            self.assertTrue(g.classic)
            self.assertIsNone(g.seed)
            self.assertEqual(g.terrain, CLASSIC_MAP)
            g.draw()

            g.action("mode_switch")
            self.assertFalse(g.classic)
            self.assertIsNotNone(g.seed)
            g.draw()

            # 固定种子进入随机模式，验证核心禁建区拦截、建造、开战与重开弹窗。
            g.reset(classic=False, seed=2026)
            self.assertEqual(g.seed, 2026)
            g.tool = 0
            g.edit((14, 8))
            self.assertNotIn((14, 8), g.board)
            self.assertIn("炉心护域", g.message)

            build_spots = sorted(g.terrain.buildable, key=lambda c: (abs(c[0] - 11), abs(c[1] - 8)))
            first_spot = build_spots[0]
            second_spot = next(
                c
                for c in build_spots[1:]
                if max(abs(c[0] - first_spot[0]), abs(c[1] - first_spot[1])) > 1
            )
            g.tool = 2  # 迫击炮
            g.edit(first_spot)
            g.tool = 0  # 机枪塔
            g.edit(second_spot)
            self.assertEqual(len(g.board), 2)

            # 悬停炉心护域与已建塔绘制，再执行第 1、2 波完整推进（覆盖词条波次与迫击炮溅射动画）。
            g.mouse = center((14, 8))
            g.draw()
            g.launch()
            for idx in range(len(g.battle.result.frames)):
                g.frame = idx + 0.25
                g.draw()
            g.action("skip")
            g.draw()
            g.action("stats")
            g.draw()
            g.action("quitmodal")
            g.action("help")
            g.draw()
            g.action("quitmodal")

            if not g.end:
                g.action("return")
                self.assertEqual(g.w, 1)
                self.assertFalse(g.current_modifier.is_none)
                g.overlay_mode = 2
                g.draw()
                g.launch()
                self.assertEqual(g.battle.modifier, g.modifiers[1].key)
                self.assertEqual(g.battle.seed, 2026)
                g.action("skip")
                g.draw()

            # 弹窗中点击经典固定图与随机新图。
            g.action("new")
            g.draw()
            g.action("reset_classic")
            self.assertTrue(g.classic)
            self.assertEqual((g.hp, g.cash), (HP, START))
            g.action("reset_random")
            self.assertFalse(g.classic)
            self.assertIsNotNone(g.seed)

    def test_random_mode_multi_seed_headless_sanity(self):
        """10 组随机地形 + 波次词条无头推演均满足预演等于实战且全程无规则异常。"""
        for seed in range(501, 511):
            terrain = generate_map(seed)
            mods = roll_modifiers(seed)
            spec = random_layout(seed, count=8, allow_barricade=True, terrain=terrain)
            history = run_match(spec, limit=60, terrain=terrain, modifiers=mods, seed=seed)
            self.assertTrue(1 <= len(history) <= len(BUDGET))
            for battle in history:
                self.assertEqual(battle.decision.forecast, battle.result.damage)
                self.assertGreaterEqual(battle.decision.forecast, battle.decision.alternative)


if __name__ == "__main__":
    unittest.main()
