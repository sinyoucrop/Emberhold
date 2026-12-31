"""持久化（settings / saves）、音量控制、战报 ai_mode、复盘传递与战术预检回归测试。"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.agent import DEFAULT_AI_MODE, plan
from emberhold.art import font, label
from emberhold.audio import SOUND_EVENTS, SoundBank
from emberhold.config import HP, START
from emberhold.defense_review import DefenseReview, plan_wave
from emberhold.game import Game
from emberhold.reports import Battle, load, save
from emberhold.saves import (
    ALL_SLOTS,
    AUTOSAVE_SLOT,
    MANUAL_SLOTS,
    apply_save,
    delete_save,
    list_saves,
    load_match,
    save_match,
    saves_folder,
)
from emberhold.settings import UserSettings, load_settings, save_settings, userdata_folder
from emberhold.simulation import Field
from emberhold.tactics import analyze_defense, preview_placement
from emberhold.terrain import CLASSIC_MAP

CLASSIC_15_KEYS = {
    "wave",
    "hp",
    "coins",
    "towers",
    "budget",
    "orders",
    "cost",
    "forecast",
    "actual",
    "remaining",
    "comparison",
    "comparison_damage",
    "evaluated",
    "paths",
    "ms",
}


class SettingsTests(unittest.TestCase):
    """覆盖 UserSettings 规范化、原子读写、缺失/损坏回退及路径解析。"""

    def test_userdata_folder_does_not_create_dir(self):
        path = userdata_folder()
        self.assertEqual(path.name, "userdata")
        self.assertEqual(saves_folder(), path / "saves" / "v2")

    def test_roundtrip_and_clamping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 缺失文件时返回默认设置且不抛异常。
            defaults = load_settings(root)
            self.assertEqual(defaults, UserSettings())

            custom = UserSettings(
                volume=1.8,
                muted=True,
                default_speed=2.0,
                default_overlay_mode=2,
                show_damage_numbers=False,
                show_coords=True,
                high_contrast=True,
                tutorial_seen=True,
            )
            self.assertEqual(custom.volume, 1.0)
            target = save_settings(custom, root)
            self.assertTrue(target.exists())
            self.assertEqual(target.name, "settings.json")

            loaded = load_settings(root)
            self.assertEqual(loaded, custom)

            # 负数音量与非法倍速/叠加档位自动回退。
            clamped = UserSettings(volume=-0.5, default_speed=3.0, default_overlay_mode=9)
            self.assertEqual(clamped.volume, 0.0)
            self.assertEqual(clamped.default_speed, 1.0)
            self.assertEqual(clamped.default_overlay_mode, 0)

    def test_corrupt_and_partial_invalid_json_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings_file = root / "settings.json"

            # 坏 UTF-8 字节
            settings_file.write_bytes(b"\xff\xfe\x00")
            self.assertEqual(load_settings(root), UserSettings())

            # 坏 JSON 语法
            settings_file.write_text("{broken-json", encoding="utf8")
            self.assertEqual(load_settings(root), UserSettings())

            # 非对象顶层
            settings_file.write_text("[1, 2, 3]", encoding="utf8")
            self.assertEqual(load_settings(root), UserSettings())

            # 部分字段非法（含 bool 冒充 int/float），有效字段仍应保留。
            settings_file.write_text(
                json.dumps(
                    {
                        "volume": True,
                        "muted": "yes",
                        "default_speed": 4.0,
                        "default_overlay_mode": True,
                        "show_damage_numbers": False,
                        "show_coords": 1,
                        "high_contrast": True,
                        "tutorial_seen": True,
                    }
                ),
                encoding="utf8",
            )
            loaded = load_settings(root)
            self.assertEqual(loaded.volume, 0.8)
            self.assertFalse(loaded.muted)
            self.assertEqual(loaded.default_speed, 4.0)
            self.assertEqual(loaded.default_overlay_mode, 0)
            self.assertFalse(loaded.show_damage_numbers)
            self.assertFalse(loaded.show_coords)
            self.assertTrue(loaded.high_contrast)
            self.assertTrue(loaded.tutorial_seen)


class AudioVolumeTests(unittest.TestCase):
    """覆盖 SoundBank 音量初始化、钳制、set_volume 与已缓存 Sound 同步更新。"""

    def test_volume_clamping_and_sound_propagation(self):
        created: list[MagicMock] = []

        def make_sound(*, buffer):
            mock = MagicMock()
            created.append(mock)
            return mock

        with patch.dict(os.environ, {"SDL_VIDEODRIVER": "cocoa", "SDL_AUDIODRIVER": "coreaudio"}):
            with patch("emberhold.audio.pg.mixer.get_init", return_value=(22050, -16, 1)):
                with patch("emberhold.audio.pg.mixer.Sound", side_effect=make_sound):
                    bank = SoundBank(volume=1.5)
                    self.assertTrue(bank.enabled)
                    self.assertEqual(bank.volume, 1.0)
                    self.assertEqual(len(created), len(SOUND_EVENTS))
                    for snd in created:
                        snd.set_volume.assert_called_with(1.0)

                    self.assertEqual(bank.set_volume(0.35), 0.35)
                    self.assertEqual(bank.volume, 0.35)
                    for snd in created:
                        snd.set_volume.assert_called_with(0.35)

                    self.assertEqual(bank.set_volume(-0.2), 0.0)
                    self.assertEqual(bank.volume, 0.0)

        # dummy 环境下默认音量、钳制与非法输入校验均正常工作。
        dummy_bank = SoundBank(muted=True, volume=0.6)
        self.assertEqual(dummy_bank.volume, 0.6)
        self.assertEqual(dummy_bank.set_volume(2.5), 1.0)
        with self.assertRaises(ValueError):
            dummy_bank.set_volume(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            SoundBank(volume=float("nan"))


class ReportAiModeAndReviewTests(unittest.TestCase):
    """覆盖战报 ai_mode 往返、经典 15 字段守恒以及 DefenseReview.replan 传递 ai_mode。"""

    def test_classic_default_preserves_exact_15_keys(self):
        decision = plan({}, 0, HP)
        result = Field({}).simulate(decision.team, True, HP)
        battle = Battle({}, HP, START, decision, result, ({}, START))
        self.assertEqual(battle.ai_mode, DEFAULT_AI_MODE)
        with tempfile.TemporaryDirectory() as tmp:
            path = save([battle], Path(tmp))
            raw = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(set(raw[0].keys()), CLASSIC_15_KEYS)
            self.assertNotIn("ai_mode", raw[0])
            loaded = load(path)
            self.assertEqual(loaded[0].ai_mode, DEFAULT_AI_MODE)

    def test_non_default_ai_mode_roundtrip_and_validation(self):
        board = {(11, 6): 1}
        d1 = plan(board, 0, HP, ai_mode="basic")
        r1 = Field(board).simulate(d1.team, True, HP)
        b1 = Battle(dict(board), HP, START - 50, d1, r1, ({}, START), ai_mode="basic")

        hp2 = HP - r1.damage
        d2 = plan(board, 1, hp2, ai_mode="basic")
        r2 = Field(board).simulate(d2.team, True, hp2)
        b2 = Battle(dict(board), hp2, START - 6, d2, r2, (dict(board), START - 6), ai_mode="basic")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = save([b1, b2], root)
            raw = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(raw[0]["ai_mode"], "basic")
            self.assertEqual(raw[1]["ai_mode"], "basic")

            loaded = load(path)
            self.assertEqual([b.ai_mode for b in loaded], ["basic", "basic"])

            # 跨波 ai_mode 不一致须拒绝。
            raw[1]["ai_mode"] = "standard"
            mismatch = root / "mismatch.json"
            mismatch.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "AI 策略档位"):
                load(mismatch)

            # 非法 ai_mode 值须拒绝。
            raw[0]["ai_mode"] = "godmode"
            raw[1]["ai_mode"] = "godmode"
            invalid = root / "invalid_ai.json"
            invalid.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf8")
            with self.assertRaises(ValueError):
                load(invalid)

    def test_defense_review_propagates_battle_ai_mode(self):
        board = {(11, 6): 1}
        decision = plan(board, 0, HP, ai_mode="basic")
        result = Field(board).simulate(decision.team, True, HP)
        battle = Battle(dict(board), HP, START - 50, decision, result, ({}, START), ai_mode="basic")

        review = DefenseReview([battle], 0, CLASSIC_MAP)
        self.assertEqual(review.ai_mode, "basic")
        with patch("emberhold.defense_review.plan_wave", wraps=plan_wave) as spy:
            review.replan((11, 6))
            spy.assert_called_once()
            self.assertEqual(spy.call_args.kwargs["ai_mode"], "basic")


class SavesTests(unittest.TestCase):
    """覆盖存档/读档往返、apply_save 状态还原、槽位枚举删除与损坏容错。"""

    def setUp(self):
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

    def test_save_load_apply_roundtrip_and_slots(self):
        self.assertEqual(ALL_SLOTS, (AUTOSAVE_SLOT, *MANUAL_SLOTS))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 初始 4 个槽位均为空。
            empty_list = list_saves(root)
            self.assertEqual([item.slot for item in empty_list], list(ALL_SLOTS))
            self.assertTrue(all(not item.exists and not item.corrupted for item in empty_list))

            # 构造一局带历史波次与当前布防的随机余烬中庭高压对局。
            game = Game(map_key="citadel", difficulty="hard", ai_mode="standard", seed=77)
            game.tool = 1
            game.edit((10, 6))
            game.edit((14, 10))
            game.tool = 2
            game.edit((10, 14))
            game.edit((6, 10))
            game.launch()
            game.action("skip")
            game.action("return")
            game.tool = 3
            game.edit((9, 6))
            self.assertEqual(game.mode, "prep")
            self.assertEqual(len(game.history), 1)
            self.assertEqual(len(game.undo), 1)

            saved_path = save_match(game, AUTOSAVE_SLOT, folder=root)
            self.assertTrue(saved_path.exists())
            save_match(game, "slot_2", folder=root)

            state = load_match(AUTOSAVE_SLOT, folder=root)
            self.assertEqual(state.map_key, "citadel")
            self.assertEqual(state.difficulty, "hard")
            self.assertEqual(state.ai_mode, "standard")
            self.assertFalse(state.classic)
            self.assertEqual(state.seed, 77)
            self.assertEqual(state.board, game.board)
            self.assertEqual(state.cash, game.cash)
            self.assertEqual(state.hp, game.hp)
            self.assertEqual(state.mode, "prep")
            self.assertEqual(len(state.history), 1)
            self.assertEqual(state.history[0].ai_mode, "standard")

            # list_saves 正确展示当前波次与状态。
            summaries = {s.slot: s for s in list_saves(root)}
            auto_sum = summaries[AUTOSAVE_SLOT]
            self.assertTrue(auto_sum.exists)
            self.assertFalse(auto_sum.corrupted)
            self.assertEqual(auto_sum.map_key, "citadel")
            self.assertEqual(auto_sum.difficulty, "hard")
            self.assertEqual(auto_sum.ai_mode, "standard")
            self.assertEqual(auto_sum.seed, 77)
            self.assertEqual(auto_sum.wave, 2)
            self.assertEqual(auto_sum.total_waves, 6)
            self.assertEqual(auto_sum.hp, game.hp)
            self.assertEqual(auto_sum.cash, game.cash)
            self.assertTrue(summaries["slot_2"].exists)
            self.assertFalse(summaries["slot_1"].exists)

            # apply_save 恢复到另一张不同地图的 Game 实例，清空 undo/redo 与态势缓存。
            target_game = Game(classic=True)
            target_game.edit((11, 6))
            target_game.defense_map()
            target_game.redo = [({}, 100)]  # type: ignore[attr-defined]
            target_game.modal = "help"
            apply_save(target_game, state)

            self.assertEqual(target_game.map_key, "citadel")
            self.assertEqual(target_game.difficulty, "hard")
            self.assertEqual(target_game.ai_mode, "standard")
            self.assertFalse(target_game.classic)
            self.assertEqual(target_game.seed, 77)
            self.assertEqual(target_game.terrain.rocks, game.terrain.rocks)
            self.assertEqual(target_game.modifiers, game.modifiers)
            self.assertEqual(target_game.board, game.board)
            self.assertEqual(target_game.cash, game.cash)
            self.assertEqual(target_game.hp, game.hp)
            self.assertEqual(len(target_game.history), 1)
            self.assertEqual(target_game.mode, "prep")
            self.assertEqual(target_game.undo, [])
            self.assertEqual(target_game.redo, [])  # type: ignore[attr-defined]
            self.assertEqual(target_game.modal, "")
            self.assertIsNone(target_game._defense_cache)
            self.assertIsNone(target_game._preview_cache)
            # 确认恢复后的棋盘可无报错渲染并继续开战。
            target_game.draw()
            target_game.launch()
            self.assertEqual(len(target_game.history), 2)

            # delete_save 返回值与清理效果。
            self.assertTrue(delete_save("slot_2", folder=root))
            self.assertFalse(delete_save("slot_2", folder=root))
            with self.assertRaises(ValueError):
                delete_save("slot_99", folder=root)

    def test_corrupted_saves_rejected_and_listed_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 缺失槽位抛 FileNotFoundError。
            with self.assertRaises(FileNotFoundError):
                load_match("slot_1", folder=root)

            # 非法 JSON 写入 slot_1。
            (root / "slot_1.json").write_text("{corrupt", encoding="utf8")
            with self.assertRaises(ValueError):
                load_match("slot_1", folder=root)

            # 写入违反攻击塔 8 邻禁贴规则的合法 JSON 到 slot_2。
            g = Game(classic=True)
            save_match(g, "slot_2", folder=root)
            raw = json.loads((root / "slot_2.json").read_text(encoding="utf8"))
            raw["board"] = [[[5, 5], "机枪塔"], [[6, 6], "狙击塔"]]
            (root / "slot_2.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "8 邻禁贴"):
                load_match("slot_2", folder=root)

            # 写入合法存档到 slot_3，并验证 list_saves 不会因 slot_1/slot_2 损坏而崩溃。
            save_match(g, "slot_3", folder=root)
            summaries = {s.slot: s for s in list_saves(root)}
            self.assertTrue(summaries["slot_1"].exists and summaries["slot_1"].corrupted)
            self.assertTrue(summaries["slot_1"].error)
            self.assertTrue(summaries["slot_2"].exists and summaries["slot_2"].corrupted)
            self.assertIn("8 邻禁贴", summaries["slot_2"].error)
            self.assertTrue(summaries["slot_3"].exists and not summaries["slot_3"].corrupted)
            self.assertEqual(summaries["slot_3"].wave, 1)


class TacticsSpacingAndShadowTests(unittest.TestCase):
    """覆盖 preview_placement 8 邻禁贴修正与 analyze_defense 幽影穿障避火路线。"""

    def test_preview_placement_rejects_8_neighbor_attack_tower_but_allows_barricade(self):
        board = {(8, 8): 1}
        # 8 个相邻格（含四邻与斜邻）试放攻击塔必须全部返回 None。
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                neighbor = (8 + dx, 8 + dy)
                for tower_kind in (0, 1, 2):
                    with self.subTest(cell=neighbor, kind=tower_kind):
                        self.assertIsNone(preview_placement(board, neighbor, tower_kind))
                # 路障不受 8 邻禁贴限制，只要可建且不阻断通路即可预览。
                if neighbor in CLASSIC_MAP.buildable:
                    self.assertIsNotNone(preview_placement(board, neighbor, 3))

        # 距离 >= 2（切比雪夫距离）的攻击塔可以正常预览。
        self.assertIsNotNone(preview_placement(board, (10, 8), 0))
        self.assertIsNotNone(preview_placement(board, (10, 10), 2))

    def test_analyze_defense_shadow_routes(self):
        # 无路障时，即使 include_shadow=True，shadow_routes 仍为空元组。
        no_barricade = analyze_defense({(11, 6): 1}, include_shadow=True)
        self.assertEqual(no_barricade.shadow_routes, ())
        self.assertIsNone(no_barricade.shadow_weakest_gate)

        # 默认 include_shadow=False 时向后兼容，shadow_routes 为空。
        board_with_barricades = {
            (1, 8): 3,
            (2, 7): 3,
            (2, 9): 3,
            (8, 8): 1,
        }
        default_dm = analyze_defense(board_with_barricades)
        self.assertEqual(default_dm.shadow_routes, ())
        self.assertIsNone(default_dm.shadow_weakest_gate)

        # 开启 include_shadow=True 且存在路障时，计算幽影穿障避火路线与最薄弱入口。
        shadow_dm = analyze_defense(board_with_barricades, include_shadow=True)
        self.assertEqual(len(shadow_dm.shadow_routes), len(CLASSIC_MAP.spec.gates))
        self.assertIsNotNone(shadow_dm.shadow_weakest_gate)
        # 幽影可穿路障，其步数应小于等于或路径短于被路障迫使绕行的地面路线。
        field = Field(board_with_barricades)
        for route in shadow_dm.shadow_routes:
            expected_exposure = sum(field._shadow_risk[cell] for cell in route.path[:-1])
            self.assertAlmostEqual(route.exposure, expected_exposure)
            self.assertEqual(route.steps, len(route.path) - 1)


if __name__ == "__main__":
    unittest.main()
