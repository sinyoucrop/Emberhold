"""生涯战绩、防线蓝图与攻防沙盒的纯数据层及无窗口界面单元测试。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pygame as pg

from emberhold.agent import AI_MODES, plan
from emberhold.art import H, W, center, font, label
from emberhold.blueprints import (
    BUILTIN_BLUEPRINTS,
    Blueprint,
    BlueprintPanel,
    delete_blueprint,
    evaluate_blueprint,
    load_blueprints,
    save_blueprint,
)
from emberhold.career import CareerView, compute_career
from emberhold.config import DIFFICULTIES, HP, START, TOWERS, get_map_spec
from emberhold.game import Game
from emberhold.modifiers import ALL_MODIFIERS, get_modifier
from emberhold.reports import Battle
from emberhold.reports import save as save_report
from emberhold.sandbox import SANDBOX_RICH_CASH, SandboxView, compare_ai_modes
from emberhold.simulation import Field
from emberhold.terrain import CITADEL_MAP, CLASSIC_MAP, default_map
from emberhold.ui_skin import clear_cache as clear_skin_cache


def _assert_no_button_overlaps(
    case: unittest.TestCase, buttons: list[tuple[pg.Rect, object]]
) -> None:
    canvas = pg.Rect(0, 0, W, H)
    for idx, (area, key) in enumerate(buttons):
        case.assertTrue(canvas.contains(area), f"按钮越界: {key!r} {area}")
        for other_idx in range(idx + 1, len(buttons)):
            other, other_key = buttons[other_idx]
            case.assertFalse(
                area.colliderect(other),
                f"按钮重叠: {key!r} {area} 与 {other_key!r} {other}",
            )


def _build_full_match(
    map_key: str,
    difficulty: str,
    board: dict[tuple[int, int], int],
    *,
    waves: int = 6,
) -> list[Battle]:
    """用真实模拟器与轻量规划生成可被 reports.load() 完整复核的战报历史。"""
    spec = get_map_spec(map_key, difficulty)
    terrain = default_map(spec)
    history: list[Battle] = []
    hp = HP
    cash = spec.start_cash
    for w in range(waves):
        if hp <= 0:
            break
        decision = plan(
            board,
            w,
            hp,
            limit=32,
            terrain=terrain,
            ai_mode="basic",
        )
        result = Field(board, terrain=terrain).simulate(decision.team, record=True, hp=hp)
        history.append(
            Battle(
                board=dict(board),
                hp=hp,
                cash=cash,
                decision=decision,
                result=result,
                opening=(dict(board), cash),
                rocks=None,
                modifier="none",
                seed=None,
                map_key=spec.key,
                difficulty=difficulty,
            )
        )
        hp -= result.damage
        cash += spec.income
    return history


class CareerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.font.init()

    def setUp(self):
        font.cache_clear()
        label.cache_clear()
        clear_skin_cache()
        self.addCleanup(font.cache_clear)
        self.addCleanup(label.cache_clear)
        self.addCleanup(clear_skin_cache)

    def test_compute_career_empty_and_missing_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does-not-exist"
            stats = compute_career(missing)
            self.assertEqual(stats.total_matches, 0)
            self.assertEqual(stats.completed_wins, 0)
            self.assertEqual(stats.win_rate, 0.0)
            self.assertEqual(stats.favorite_tower, "暂无")
            self.assertIsNone(stats.favorite_tower_kind)
            self.assertEqual(stats.skipped_files, 0)
            self.assertEqual(len(stats.achievements), 8)
            self.assertTrue(all(not a.unlocked for a in stats.achievements))

    def test_compute_career_aggregates_and_skips_corrupt_json(self):
        # 构造强防线（灰壁标准满血、灰壁高压胜、余烬中庭胜）以及多份损坏文件。
        strong_pass = {
            (2, 2): 1,
            (2, 8): 1,
            (2, 13): 1,
            (5, 5): 2,
            (5, 10): 2,
            (8, 2): 0,
            (8, 6): 1,
            (8, 10): 1,
            (8, 14): 0,
            (11, 5): 2,
            (11, 8): 0,
            (11, 11): 2,
        }
        strong_citadel = {
            (10, 4 + 2): 1,
            (14, 10): 1,
            (10, 14): 1,
            (6, 10): 1,
            (8, 8): 2,
            (12, 8): 2,
            (12, 12): 2,
            (8, 12): 2,
            (10, 2): 0,
            (18, 10): 0,
            (10, 18): 0,
            (2, 10): 0,
        }
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            h1 = _build_full_match("pass", "standard", strong_pass)
            h2 = _build_full_match("pass", "extreme", strong_pass)
            h3 = _build_full_match("citadel", "standard", strong_citadel)
            save_report(h1, folder=folder)
            save_report(h2, folder=folder)
            save_report(h3, folder=folder)
            # 写入两份损坏战报文件验证健壮跳过
            (folder / "broken_syntax.json").write_text("{not valid json", encoding="utf8")
            (folder / "broken_schema.json").write_text(json.dumps([{"wave": 1}]), encoding="utf8")

            stats = compute_career(folder)
            self.assertEqual(stats.total_matches, 3)
            self.assertEqual(stats.skipped_files, 2)
            self.assertEqual(stats.completed_wins, 3)
            self.assertAlmostEqual(stats.win_rate, 1.0)
            self.assertEqual(stats.per_map["pass"].matches, 2)
            self.assertEqual(stats.per_map["pass"].wins, 2)
            self.assertEqual(stats.per_map["citadel"].matches, 1)
            self.assertEqual(stats.per_map["citadel"].wins, 1)
            self.assertEqual(stats.per_difficulty["extreme"].wins, 1)
            self.assertEqual(stats.per_difficulty["hard"].wins, 0)
            # 4×2 紧凑矩阵：两张地图 × 四档难度共 8 个记录桶。
            self.assertEqual(len(stats.records), len(DIFFICULTIES) * 2)
            self.assertEqual(
                {(rec.map_key, rec.difficulty) for rec in stats.records},
                {(mk, diff) for mk in ("pass", "citadel") for diff in DIFFICULTIES},
            )
            self.assertEqual(stats.total_waves_cleared, 18)
            self.assertGreater(stats.total_kills, 0)
            self.assertIn(stats.favorite_tower, [t.name for t in TOWERS])
            self.assertIsNotNone(stats.favorite_tower_kind)

            ach_map = {a.key: a for a in stats.achievements}
            self.assertTrue(ach_map["first_win"].unlocked)
            # 极难胜局同样解锁 hard_victory（「高压守城」覆盖困难与极难）。
            self.assertTrue(ach_map["hard_victory"].unlocked)
            self.assertTrue(ach_map["dual_conqueror"].unlocked)
            self.assertTrue(ach_map["iron_bastion"].unlocked)
            if stats.per_map["pass"].best_hp == HP:
                self.assertTrue(ach_map["perfect_defense"].unlocked)

            closed = []
            view = CareerView(folder, on_close=lambda: closed.append(True))
            view.update(0.25)
            surface = view.draw()
            self.assertEqual(surface.get_size(), (1200, 808))
            _assert_no_button_overlaps(self, view.buttons)

            # 悬停 4×2 矩阵行、成就卡片与 KPI 卡片触发 tooltip 渲染
            view.mouse = (260, 292)
            view.draw()
            view.mouse = (260, 406)
            view.draw()
            view.mouse = (150, 560)
            view.draw()
            view.mouse = (120, 130)
            view.draw()

            # 点击刷新与关闭按钮，以及 Esc 快捷键
            buttons = {act: rect for rect, act in view.buttons}
            self.assertIn("refresh", buttons)
            self.assertIn("close", buttons)
            view.mouse = buttons["refresh"].center
            view.click(1)
            view.key(pg.K_r)
            view.mouse = buttons["close"].center
            view.click(1)
            view.key(pg.K_ESCAPE)
            self.assertEqual(len(closed), 2)


class BlueprintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.font.init()

    def setUp(self):
        font.cache_clear()
        label.cache_clear()
        clear_skin_cache()
        self.addCleanup(font.cache_clear)
        self.addCleanup(label.cache_clear)
        self.addCleanup(clear_skin_cache)

    def test_builtin_presets_are_all_legal(self):
        for bp in BUILTIN_BLUEPRINTS:
            terrain = CLASSIC_MAP if bp.map_key == "pass" else CITADEL_MAP
            pv = evaluate_blueprint({}, 9999, bp, terrain)
            self.assertEqual(pv.blocked_count, 0, f"内置蓝图 {bp.map_key}/{bp.name} 存在非法位置")
            self.assertEqual(pv.unaffordable_count, 0)
            self.assertEqual(pv.ready_count, len(bp.towers))
            self.assertEqual(pv.built_count, len(bp.towers))

    def test_evaluate_blueprint_categories_and_immutability(self):
        # 构造涵盖 existing / ready / unaffordable / blocked 四类状态的蓝图
        rock_cell = next(iter(CLASSIC_MAP.rocks))
        core_zone_cell = next(iter(CLASSIC_MAP.core_zone))
        existing_board = {(8, 6): 1, (11, 8): 0}
        snapshot = dict(existing_board)
        bp = Blueprint(
            name="测试混合",
            map_key="pass",
            towers=(
                ((8, 6), 1),  # existing
                ((11, 8), 2),  # blocked: occupied different
                ((8, 7), 1),  # blocked: 8-neighbor spacing conflict with (8, 6)
                (rock_cell, 0),  # blocked: rock
                (core_zone_cell, 3),  # blocked: core zone
                ((8, 10), 1),  # ready (50 gold)
                ((5, 7), 2),  # unaffordable (56 gold > remaining 10)
            ),
        )
        pv = evaluate_blueprint(existing_board, 60, bp, CLASSIC_MAP)
        self.assertEqual(existing_board, snapshot)
        self.assertEqual(pv.existing_count, 1)
        self.assertEqual(pv.ready_count, 1)
        self.assertEqual(pv.unaffordable_count, 1)
        self.assertEqual(pv.blocked_count, 4)
        self.assertEqual(pv.total_cost, TOWERS[1].cost)
        self.assertEqual(pv.new_cash, 60 - TOWERS[1].cost)
        self.assertEqual(pv.new_board[(8, 10)], 1)
        self.assertNotIn((5, 7), pv.new_board)

    def test_persistence_and_corrupt_file_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            # 损坏 JSON 文件时仍能正常返回内置预设
            (folder / "blueprints.json").write_text("{bad json", encoding="utf8")
            loaded = load_blueprints(folder, map_key="pass")
            self.assertGreaterEqual(len(loaded), 3)
            self.assertTrue(all(bp.builtin for bp in loaded))

            # 保存自定义方案、覆盖、删除以及保护内置预设
            saved = save_blueprint("测试阵型", "pass", {(8, 6): 1, (8, 10): 0}, folder=folder)
            self.assertFalse(saved.builtin)
            reloaded = load_blueprints(folder, map_key="pass")
            self.assertTrue(any(bp.name == "测试阵型" and not bp.builtin for bp in reloaded))

            with self.assertRaises(ValueError):
                save_blueprint("双狙核心", "pass", {(8, 6): 1}, folder=folder)
            with self.assertRaises(ValueError):
                save_blueprint("空图测试", "pass", {}, folder=folder)
            self.assertFalse(delete_blueprint("双狙核心", folder=folder))
            self.assertTrue(delete_blueprint("测试阵型", folder=folder))
            self.assertFalse(delete_blueprint("测试阵型", folder=folder))

    def test_blueprint_panel_apply_undo_save_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            game = Game(classic=True, map_key="pass", muted=True)
            panel = BlueprintPanel(game, folder=folder)
            game.advisor = panel
            game.modal = "advisor"

            # 绘制含幽灵预览的面板并测试点格与悬停提示
            game.draw()
            _assert_no_button_overlaps(self, game.buttons)
            pv = panel.preview(game)
            self.assertIsNotNone(pv)
            game.mouse = center(pv.items[0].cell, game.metrics)
            game.draw()
            panel.pick(pv.items[0].cell)
            self.assertTrue(panel.notice)

            # 一键按预算套用：检查一次撤销快照 + 播放 build 音效
            with patch.object(game.audio, "play") as play_mock:
                new_board, new_cash, built = panel.apply_to(game)
            self.assertGreater(built, 0)
            self.assertEqual(game.board, new_board)
            self.assertEqual(game.cash, new_cash)
            self.assertEqual(len(game.undo), 1)
            play_mock.assert_called_with("build")

            # 保存当前防线为自动命名自定义蓝图并验证可删除
            saved = panel.save_current(game)
            self.assertIsNotNone(saved)
            self.assertTrue(saved.name.startswith("自建方案 #"))
            game.draw()
            self.assertTrue(panel.delete_selected())

            # 退出面板后按 Z 整组撤销回空棋盘与初始金币
            game.advisor = None
            game.modal = ""
            game.key(pg.K_z)
            self.assertEqual(game.board, {})
            self.assertEqual(game.cash, START)
            self.assertEqual(game.undo, [])

            # 测试键盘改名输入
            game.board = {(8, 6): 1}
            panel2 = BlueprintPanel(game, folder=folder)
            panel2.action("edit_name")
            panel2.key(pg.K_a)
            panel2.key(pg.K_1)
            panel2.key(pg.K_RETURN)
            self.assertTrue(any(bp.name == "A1" for bp in panel2.blueprints))


class SandboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pg.font.init()

    def setUp(self):
        font.cache_clear()
        label.cache_clear()
        clear_skin_cache()
        self.addCleanup(font.cache_clear)
        self.addCleanup(label.cache_clear)
        self.addCleanup(clear_skin_cache)

    def test_compare_ai_modes_returns_all_three_consistent_entries(self):
        board = {(8, 6): 1, (8, 10): 1, (11, 8): 0}
        entries = compare_ai_modes(
            board,
            wave=2,
            hp=HP,
            terrain=CLASSIC_MAP,
            modifier=get_modifier("emp"),
            seed=42,
        )
        self.assertEqual(tuple(e.ai_mode for e in entries), AI_MODES)
        for entry in entries:
            self.assertEqual(entry.result.damage, entry.decision.forecast)
            self.assertGreater(len(entry.result.frames), 0)
            self.assertGreater(entry.decision.count, 0)

    def test_compare_ai_modes_on_citadel_hard(self):
        spec = get_map_spec("citadel", "hard")
        terrain = default_map(spec)
        board = {(10, 6): 1, (14, 10): 1, (10, 14): 0, (6, 10): 0}
        entries = compare_ai_modes(
            board,
            wave=1,
            hp=HP,
            terrain=terrain,
            modifier=get_modifier("fog"),
        )
        self.assertEqual(len(entries), 3)
        for entry in entries:
            self.assertEqual(entry.result.damage, entry.decision.forecast)

    def test_sandbox_view_full_interaction_and_playback(self):
        closed = []
        view = SandboxView(map_key="pass", wave=2, on_close=lambda: closed.append(True))
        self.assertEqual(view.cash, SANDBOX_RICH_CASH)
        surf = view.draw()
        self.assertEqual(surf.get_size(), (1200, 808))
        _assert_no_button_overlaps(self, view.buttons)

        # 建造与违规检测（8 邻紧贴攻击塔应被阻止）
        view.tool = 1
        view.mouse = center((8, 6), view.metrics)
        view.click(1)
        self.assertEqual(view.board.get((8, 6)), 1)
        view.mouse = center((8, 7), view.metrics)
        view.click(1)
        self.assertNotIn((8, 7), view.board)
        self.assertIn("紧贴", view.message)

        # 切换波次、词条（覆盖全部 7 项）、4 档难度循环、资金模式
        view.action("wave_next")
        self.assertEqual(view.wave, 3)
        for _ in range(len(ALL_MODIFIERS)):
            view.action("mod_next")
        self.assertEqual(view.modifier_idx, 0)
        seen_diffs = [view.difficulty]
        for _ in range(len(DIFFICULTIES)):
            view.action("toggle_diff")
            seen_diffs.append(view.difficulty)
        self.assertEqual(seen_diffs, ["standard", "hard", "extreme", "novice", "standard"])
        view.action("toggle_diff")
        self.assertEqual(view.difficulty, "hard")
        view.action("toggle_budget")
        self.assertFalse(view.rich_budget)
        view.action("toggle_budget")
        self.assertTrue(view.rich_budget)

        # 载入示范防线并执行 Space 三档 AI 同盘对决
        view.action("sample")
        self.assertGreater(len(view.board), 0)
        view.key(pg.K_SPACE)
        self.assertIsNotNone(view.entries)
        self.assertEqual(len(view.entries), 3)
        view.draw()
        _assert_no_button_overlaps(self, view.buttons)

        # 切换 AI 卡片并启动逐拍回放（暂停/步进/倍速/停止）
        view.action("ai:0")
        self.assertEqual(view.selected_idx, 0)
        view.key(pg.K_RETURN)
        self.assertTrue(view.playing)
        view.update(0.5)
        view.draw()
        _assert_no_button_overlaps(self, view.buttons)
        view.key(pg.K_SPACE)
        self.assertTrue(view.paused)
        view.key(pg.K_RIGHT)
        view.key(pg.K_LEFT)
        view.action("speed")
        self.assertEqual(view.speed, 2)
        view.key(pg.K_ESCAPE)
        self.assertFalse(view.playing)

        # 切换大图与随机地形
        view.action("toggle_map")
        self.assertEqual(view.map_key, "citadel")
        view.action("toggle_terrain")
        self.assertFalse(view.classic_terrain)
        view.draw()

        # 非回放态按 Esc 触发 on_close
        view.key(pg.K_ESCAPE)
        self.assertEqual(len(closed), 1)


if __name__ == "__main__":
    unittest.main()
