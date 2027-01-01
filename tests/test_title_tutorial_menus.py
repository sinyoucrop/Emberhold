"""主菜单、4 步可跳过新手教程、系统设置与存档管理弹窗的无窗口单元测试。"""

import os
import unittest
from dataclasses import dataclass
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold import ui_skin
from emberhold.art import H, W, font, label
from emberhold.config import HP
from emberhold.game import Game
from emberhold.menus import SaveLoadModal, SettingsModal
from emberhold.title_screen import TitleScreen
from emberhold.tutorial import (
    DEFAULT_TARGET_CELL,
    SECOND_TARGET_CELL,
    TUTORIAL_STEPS,
    TutorialGuide,
)


@dataclass
class DummySettings:
    volume: float = 0.8
    muted: bool = False
    default_speed: float = 1.0
    default_overlay_mode: int = 0
    show_damage_numbers: bool = True
    show_coords: bool = False
    high_contrast: bool = False
    tutorial_seen: bool = False


@dataclass(frozen=True)
class FrozenSettings:
    volume: float = 0.8
    muted: bool = False
    default_speed: float = 1.0
    default_overlay_mode: int = 0
    show_damage_numbers: bool = True
    show_coords: bool = False
    high_contrast: bool = False
    tutorial_seen: bool = True


@dataclass(frozen=True)
class DummySave:
    slot: str
    exists: bool = False
    corrupted: bool = False
    saved_at: str = ""
    map_key: str = "pass"
    difficulty: str = "standard"
    ai_mode: str = "tactical"
    classic: bool = True
    seed: int | None = None
    wave: int = 1
    total_waves: int = 6
    hp: int = 30
    cash: int = 140
    error: str = ""


def _assert_no_rect_overlaps(test_case: unittest.TestCase, rects: list[pg.Rect]) -> None:
    """检查一组按钮热区两两不重叠且全部落在 1200×808 逻辑画布内。"""
    canvas = pg.Rect(0, 0, W, H)
    for idx, area in enumerate(rects):
        test_case.assertTrue(canvas.contains(area), f"按钮越界: {area}")
        for other in rects[idx + 1 :]:
            test_case.assertFalse(area.colliderect(other), f"按钮重叠: {area} 与 {other}")


class _FontTestCase(unittest.TestCase):
    def setUp(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        ui_skin.clear_cache()
        self.addCleanup(ui_skin.clear_cache)
        for cache in (font, label):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)


class TitleScreenTests(_FontTestCase):
    def test_empty_saves_and_first_run_tutorial_hint(self):
        """无存档时禁用继续游戏并默认聚焦开始新局，首次游玩温和显示教程推荐。"""
        actions: list[str] = []
        screen = TitleScreen(
            settings=DummySettings(tutorial_seen=False),
            saves=(),
            on_action=actions.append,
        )
        self.assertFalse(screen.can_continue)
        self.assertTrue(screen.recommend_tutorial)
        self.assertEqual(screen.selected_action, "new_game")

        rendered: list[str] = []
        from emberhold import title_screen as ts_mod

        real_ts_txt = ts_mod.txt
        real_skin_txt = ui_skin.txt

        def spy_ts_txt(surf, text, *args, **kwargs):
            rendered.append(str(text))
            return real_ts_txt(surf, text, *args, **kwargs)

        def spy_skin_txt(surf, text, *args, **kwargs):
            rendered.append(str(text))
            return real_skin_txt(surf, text, *args, **kwargs)

        with (
            patch("emberhold.title_screen.txt", spy_ts_txt),
            patch("emberhold.ui_skin.txt", spy_skin_txt),
        ):
            surf = screen.draw()

        self.assertEqual(surf.get_size(), (W, H))
        self.assertIn("暂无进度", rendered)
        self.assertIn("推荐", rendered)
        self.assertIn("v2.1", rendered)
        self.assertIn("图鉴", rendered)
        self.assertIn("设置", rendered)
        self.assertIn("退出游戏", rendered)
        btn_keys = [key for _, key in screen.buttons]
        self.assertNotIn("continue", btn_keys)
        self.assertEqual(
            set(btn_keys),
            {"new_game", "tutorial", "almanac", "sandbox", "archive", "career", "settings", "quit"},
        )
        _assert_no_rect_overlaps(self, [r for r, _ in screen.buttons])
        # 底栏「设置」与「退出游戏」按钮清晰可见且与第一排两列等宽对齐。
        btn_map = {k: r for r, k in screen.buttons}
        self.assertEqual(btn_map["settings"].width, btn_map["tutorial"].width)
        self.assertEqual(btn_map["quit"].width, btn_map["almanac"].width)

        # 悬停底部图标按钮触发轻量 Tooltip 绘制且不抛异常。
        settings_rect = next(r for r, k in screen.buttons if k == "settings")
        screen.mouse = settings_rect.center
        self.assertEqual(screen.draw().get_size(), (W, H))

        # Esc 在主菜单不触发退出或其他破坏性操作。
        screen.key(pg.K_ESCAPE)
        self.assertEqual(actions, [])

        # 标记已看过教程后，「推荐」徽章消失。
        screen.refresh(settings=DummySettings(tutorial_seen=True))
        self.assertFalse(screen.recommend_tutorial)

    def test_with_valid_and_corrupt_saves_and_keyboard_navigation(self):
        """仅从有效存档启用继续游戏，键盘上下循环导航并支持回车与 F2 快捷键。"""
        saves = (
            DummySave(slot="autosave", exists=True, corrupted=True, error="坏文件"),
            DummySave(
                slot="slot_1",
                exists=True,
                saved_at="2026-12-30 15:20",
                map_key="pass",
                wave=3,
                hp=24,
                cash=112,
            ),
            DummySave(slot="slot_2", exists=False),
        )
        actions: list[str] = []
        screen = TitleScreen(
            settings=DummySettings(tutorial_seen=True),
            saves=saves,
            on_action=actions.append,
        )
        self.assertTrue(screen.can_continue)
        self.assertEqual(screen.selected_action, "continue")

        rendered: list[str] = []
        real_skin_txt = ui_skin.txt

        def spy_skin_txt(surf, text, *args, **kwargs):
            rendered.append(str(text))
            return real_skin_txt(surf, text, *args, **kwargs)

        with patch("emberhold.ui_skin.txt", spy_skin_txt):
            screen.update(0.25)
            screen.draw()

        self.assertTrue(any("灰壁 · W3 · 24HP" in text for text in rendered))
        self.assertNotIn("推荐", rendered)
        _assert_no_rect_overlaps(self, [r for r, _ in screen.buttons])

        # Enter 触发当前聚焦项 continue
        screen.key(pg.K_RETURN)
        self.assertEqual(actions[-1], "continue")

        # 向下移动到 new_game，再向上环绕到 quit
        screen.key(pg.K_DOWN)
        self.assertEqual(screen.selected_action, "new_game")
        screen.key(pg.K_UP)
        screen.key(pg.K_UP)
        self.assertEqual(screen.selected_action, "quit")
        screen.key(pg.K_RETURN)
        self.assertEqual(actions[-1], "quit")

        # F2 快捷打开战报档案，G 快捷打开动态图鉴
        screen.key(pg.K_F2)
        self.assertEqual(actions[-1], "archive")
        screen.key(pg.K_g)
        self.assertEqual(actions[-1], "almanac")

        # 点击按钮触发对应回调（含 almanac 与 sandbox）
        almanac_rect = next(r for r, k in screen.buttons if k == "almanac")
        screen.mouse = almanac_rect.center
        screen.draw()
        screen.click(1)
        self.assertEqual(actions[-1], "almanac")

        sandbox_rect = next(r for r, k in screen.buttons if k == "sandbox")
        screen.mouse = sandbox_rect.center
        screen.click(1)
        self.assertEqual(actions[-1], "sandbox")

    def test_keyboard_skips_disabled_continue(self):
        """无存档时方向键循环自动跳过被禁用的 continue 项。"""
        screen = TitleScreen(settings=DummySettings(), saves=())
        self.assertEqual(screen.selected_action, "new_game")
        screen.key(pg.K_UP)
        self.assertEqual(screen.selected_action, "quit")
        screen.key(pg.K_DOWN)
        self.assertEqual(screen.selected_action, "new_game")


class TutorialGuideTests(_FontTestCase):
    def test_full_six_step_learn_and_win_wave1(self):
        """验证 6 步新手教程完整推进，并且按推荐狙击和迫击炮 (13,6)+(14,10) 可 0 伤拿下第 1 波。"""
        finished: list[bool] = []
        game = Game(classic=True)
        guide = TutorialGuide(on_finish=finished.append)
        self.assertEqual(len(TUTORIAL_STEPS), 6)

        # Step 0 (1/6): 目标与胜负介绍，高亮左右门与炉心
        game.draw()
        guide.update(0.2)
        guide.draw(game)
        self.assertEqual(guide.step, 0)
        tut_buttons = [
            (r, k) for r, k in game.buttons if isinstance(k, str) and k.startswith("tut:")
        ]
        self.assertEqual({k for _, k in tut_buttons}, {"tut:skip", "tut:next"})
        _assert_no_rect_overlaps(self, [r for r, _ in tut_buttons])

        # Step 0 -> Step 1: 点击「明白，先看路线」
        self.assertTrue(guide.handle_action("tut:next", game))
        self.assertEqual(guide.step, 1)
        game.draw()
        guide.draw(game)
        self.assertEqual(guide.step, 1)

        # 仅按一次 H（热力图 mode=1）仍停留在 Step 1，提醒开启「热力+路」
        game.key(pg.K_h)
        self.assertEqual(game.overlay_mode, 1)
        guide.sync(game)
        self.assertEqual(guide.step, 1)

        # 按 R（或再按 H）进入 overlay_mode=2 自动推进至 Step 2
        game.key(pg.K_r)
        self.assertEqual(game.overlay_mode, 2)
        game.draw()
        guide.draw(game)
        self.assertEqual(guide.step, 2)

        # Step 2 -> Step 3: 放第 1 座狙击塔（目标格 (13,6)）
        game.tool = 1
        game.edit(DEFAULT_TARGET_CELL)
        self.assertEqual(len(game.board), 1)
        game.draw()
        guide.draw(game)
        self.assertEqual(guide.step, 3)

        # Step 3 -> Step 4: 补放迫击炮（目标格 (14,10)）封死南门
        self.assertEqual(game.tool, 2)
        game.edit(SECOND_TARGET_CELL)
        self.assertEqual(len(game.board), 2)
        game.draw()
        guide.draw(game)
        self.assertEqual(guide.step, 4)

        # Step 4 -> Step 5: 锁定开战，验证新手按教程实操可 0 伤守住第 1 波！
        game.action("start")
        game.launch()
        self.assertEqual(game.battle.result.damage, 0)
        self.assertEqual(game.hp, HP)
        game.action("skip")
        self.assertEqual(game.mode, "report")
        game.draw()
        guide.draw(game)
        self.assertEqual(guide.step, 5)
        self.assertFalse(guide.compared)

        # Step 5: 点击对比备选路线并点击「完成教程 · 继续打第 2 波」
        game.action("compare")
        game.draw()
        guide.draw(game)
        self.assertTrue(guide.compared)
        tut_buttons = [
            (r, k) for r, k in game.buttons if isinstance(k, str) and k.startswith("tut:")
        ]
        self.assertEqual({k for _, k in tut_buttons}, {"tut:skip", "tut:finish"})
        _assert_no_rect_overlaps(self, [r for r, _ in tut_buttons])

        self.assertTrue(guide.handle_action("tut:finish", game))
        self.assertFalse(guide.active)
        self.assertTrue(guide.completed)
        self.assertFalse(guide.skipped)
        self.assertEqual(finished, [False])

    def test_step1_smart_helper_enables_routes_overlay(self):
        """Step 1 点击卡片上的「开启热力+路」按钮会自动将 overlay_mode 设为 2 并推进。"""
        game = Game(classic=True)
        guide = TutorialGuide()
        guide.step = 1
        self.assertEqual(game.overlay_mode, 0)
        self.assertTrue(guide.handle_action("tut:next", game))
        self.assertEqual(game.overlay_mode, 2)
        self.assertEqual(guide.step, 2)

    def test_step0_auto_advances_if_player_builds_immediately(self):
        """若玩家在步骤 1/6 直接放塔，自动顺滑推进到补放第 2 座塔步骤，绝不卡住。"""
        game = Game(classic=True)
        guide = TutorialGuide()
        game.tool = 1
        game.edit((8, 4))
        guide.sync(game)
        self.assertEqual(guide.step, 3)

    def test_skippable_at_every_step_via_button_and_esc(self):
        """全部 6 个步骤均提供可立即点击的跳过按钮与 Esc 跳过，回调 skipped=True。"""
        self.assertEqual(len(TUTORIAL_STEPS), 6)
        for step_idx in range(len(TUTORIAL_STEPS)):
            for trigger in ("button", "esc"):
                with self.subTest(step=step_idx, trigger=trigger):
                    finished: list[bool] = []
                    game = Game(classic=True)
                    guide = TutorialGuide(on_finish=finished.append)
                    guide.step = step_idx
                    game.draw()
                    guide.draw(game)
                    skip_btn = [r for r, k in game.buttons if k == "tut:skip"]
                    self.assertEqual(len(skip_btn), 1)
                    if trigger == "button":
                        self.assertTrue(guide.handle_action("tut:skip", game))
                    else:
                        # 手持建筑时首次 Esc 先取消建筑选择，再次 Esc 才无惩罚跳过教程
                        self.assertTrue(guide.handle_key(pg.K_ESCAPE, game))
                        self.assertIsNone(game.tool)
                        self.assertTrue(guide.active)
                        self.assertTrue(guide.handle_key(pg.K_ESCAPE, game))
                    self.assertFalse(guide.active)
                    self.assertTrue(guide.skipped)
                    self.assertEqual(finished, [True])
                    # 非 tut 动作与退出后均不误消费
                    self.assertFalse(guide.handle_action("start", game))
                    self.assertFalse(guide.handle_action("tut:skip", game))

    def test_manual_next_never_deadlocks(self):
        """即使玩家一直点击下一步按钮，也能顺利走完 6 步并结束教程。"""
        finished: list[bool] = []
        guide = TutorialGuide(on_finish=finished.append)
        for expected in (1, 2, 3, 4, 5):
            self.assertTrue(guide.handle_action("tut:next"))
            self.assertEqual(guide.step, expected)
            self.assertTrue(guide.active)
        self.assertTrue(guide.handle_action("tut:next"))
        self.assertFalse(guide.active)
        self.assertEqual(finished, [False])


class SettingsModalTests(_FontTestCase):
    def test_volume_speed_overlay_toggles_and_reset(self):
        """测试音量条点击/步进、静音、倍速、默认态势、三项开关与重置默认。"""
        changes: list[DummySettings] = []
        closed_calls: list[bool] = []
        modal = SettingsModal(
            DummySettings(tutorial_seen=True),
            on_change=changes.append,
            on_close=lambda: closed_calls.append(True),
        )
        canvas = pg.Surface((W, H))
        modal.draw(canvas)
        _assert_no_rect_overlaps(self, [r for r, _ in modal.buttons])
        self.assertIsNotNone(modal.volume_bar_rect)

        # -10% 与 +10% 按钮
        vol_down = next(r for r, k in modal.buttons if k == "vol_down")
        self.assertTrue(modal.click(1, vol_down.center))
        self.assertAlmostEqual(modal.settings.volume, 0.7)

        # 直接点击音量条中点设为 50%
        bar = modal.volume_bar_rect
        self.assertTrue(modal.click(1, (bar.x + bar.width // 2, bar.centery)))
        self.assertAlmostEqual(modal.settings.volume, 0.5, places=1)

        # 静音切换（按钮 + M 键）
        mute_btn = next(r for r, k in modal.buttons if k == "toggle_mute")
        modal.click(1, mute_btn.center)
        self.assertTrue(modal.settings.muted)
        modal.key(pg.K_m)
        self.assertFalse(modal.settings.muted)

        # 倍速与默认态势切换
        for speed_val in (0.5, 2.0, 4.0):
            btn = next(r for r, k in modal.buttons if k == f"speed:{speed_val}")
            modal.click(1, btn.center)
            self.assertEqual(modal.settings.default_speed, speed_val)

        for ov in (1, 2, 0):
            btn = next(r for r, k in modal.buttons if k == f"overlay:{ov}")
            modal.click(1, btn.center)
            self.assertEqual(modal.settings.default_overlay_mode, ov)

        # 三项画面开关
        modal.action("toggle:show_damage_numbers")
        modal.action("toggle:show_coords")
        modal.action("toggle:high_contrast")
        self.assertFalse(modal.settings.show_damage_numbers)
        self.assertTrue(modal.settings.show_coords)
        self.assertTrue(modal.settings.high_contrast)

        # 恢复默认设置，同时保留 tutorial_seen 状态
        modal.action("reset_defaults")
        self.assertAlmostEqual(modal.settings.volume, 0.8)
        self.assertFalse(modal.settings.muted)
        self.assertEqual(modal.settings.default_speed, 1.0)
        self.assertEqual(modal.settings.default_overlay_mode, 0)
        self.assertTrue(modal.settings.show_damage_numbers)
        self.assertFalse(modal.settings.show_coords)
        self.assertFalse(modal.settings.high_contrast)
        self.assertTrue(modal.settings.tutorial_seen)
        self.assertGreaterEqual(len(changes), 10)

        # Esc 关闭弹窗
        self.assertTrue(modal.key(pg.K_ESCAPE))
        self.assertTrue(modal.closed)
        self.assertEqual(closed_calls, [True])

    def test_frozen_settings_dataclass_compatibility(self):
        """确保不可变 dataclass 设置对象也可通过 replace 安全更新。"""
        modal = SettingsModal(FrozenSettings())
        self.assertTrue(modal.action("vol_up"))
        self.assertAlmostEqual(modal.settings.volume, 0.9)
        self.assertTrue(modal.action("toggle:high_contrast"))
        self.assertTrue(modal.settings.high_contrast)


class SaveLoadModalTests(_FontTestCase):
    def _sample_saves(self) -> tuple[DummySave, ...]:
        return (
            DummySave(
                slot="autosave",
                exists=True,
                saved_at="2026-12-30 16:40",
                map_key="pass",
                difficulty="standard",
                ai_mode="tactical",
                classic=False,
                seed=4208,
                wave=3,
                total_waves=6,
                hp=24,
                cash=118,
            ),
            DummySave(
                slot="slot_1",
                exists=True,
                saved_at="2026-12-30 16:12",
                map_key="citadel",
                difficulty="hard",
                ai_mode="standard",
                classic=True,
                wave=5,
                total_waves=6,
                hp=18,
                cash=164,
            ),
            DummySave(
                slot="slot_2",
                exists=True,
                corrupted=True,
                error="JSON 解析失败（第 1 行）",
            ),
            DummySave(slot="slot_3", exists=False),
        )

    def test_save_load_corrupt_and_inline_delete_confirm(self):
        """核对手动保存、有效读档、损坏槽拦截、以及行内删除二次确认流程。"""
        saved_slots: list[str] = []
        loaded_slots: list[str] = []
        deleted_slots: list[str] = []
        closed: list[bool] = []

        modal = SaveLoadModal(
            self._sample_saves(),
            allow_save=True,
            on_save=saved_slots.append,
            on_load=loaded_slots.append,
            on_delete=deleted_slots.append,
            on_close=lambda: closed.append(True),
        )
        canvas = pg.Surface((W, H))
        modal.draw(canvas)
        _assert_no_rect_overlaps(self, [r for r, _ in modal.buttons])

        keys = {k for _, k in modal.buttons}
        # 自动暂存不可手动保存，有效槽可读取，损坏槽不可读取但可删除，空槽不可读/删。
        self.assertNotIn("save:autosave", keys)
        self.assertIn("load:autosave", keys)
        self.assertIn("save:slot_1", keys)
        self.assertIn("load:slot_1", keys)
        self.assertIn("save:slot_2", keys)
        self.assertNotIn("load:slot_2", keys)
        self.assertIn("ask_delete:slot_2", keys)
        self.assertIn("save:slot_3", keys)
        self.assertNotIn("load:slot_3", keys)
        self.assertNotIn("ask_delete:slot_3", keys)

        # 直接尝试读取损坏槽返回 False
        self.assertFalse(modal.action("load:slot_2"))
        self.assertEqual(loaded_slots, [])

        # 保存到空手动槽 slot_3
        save_btn = next(r for r, k in modal.buttons if k == "save:slot_3")
        modal.click(1, save_btn.center)
        self.assertEqual(saved_slots, ["slot_3"])

        # 读取有效手动槽 slot_1
        load_btn = next(r for r, k in modal.buttons if k == "load:slot_1")
        modal.click(1, load_btn.center)
        self.assertEqual(loaded_slots, ["slot_1"])

        # 行内删除确认：第一次点击不立即删除，按 Esc 取消确认不关闭弹窗
        del_btn = next(r for r, k in modal.buttons if k == "ask_delete:slot_2")
        modal.click(1, del_btn.center)
        self.assertEqual(modal.confirm_delete_slot, "slot_2")
        self.assertEqual(deleted_slots, [])

        modal.draw(canvas)
        _assert_no_rect_overlaps(self, [r for r, _ in modal.buttons])
        self.assertTrue(modal.key(pg.K_ESCAPE))
        self.assertIsNone(modal.confirm_delete_slot)
        self.assertFalse(modal.closed)

        # 再次点击删除并确认删除损坏存档
        modal.action("ask_delete:slot_2")
        modal.draw(canvas)
        confirm_btn = next(r for r, k in modal.buttons if k == "confirm_delete:slot_2")
        modal.click(1, confirm_btn.center)
        self.assertEqual(deleted_slots, ["slot_2"])
        self.assertIsNone(modal.confirm_delete_slot)

        # 再次按 Esc 关闭弹窗
        self.assertTrue(modal.key(pg.K_ESCAPE))
        self.assertTrue(modal.closed)
        self.assertEqual(closed, [True])

    def test_title_screen_load_only_mode_disables_saving(self):
        """主菜单打开存档弹窗时（allow_save=False）禁用所有手动保存按钮。"""
        saved: list[str] = []
        modal = SaveLoadModal(self._sample_saves(), allow_save=False, on_save=saved.append)
        canvas = pg.Surface((W, H))
        modal.draw(canvas)
        keys = {k for _, k in modal.buttons}
        self.assertFalse(any(k.startswith("save:") for k in keys))
        self.assertFalse(modal.action("save:slot_1"))
        self.assertEqual(saved, [])

    def test_integration_with_real_settings_and_saves_modules(self):
        """与 emberhold.settings 和 emberhold.saves 的真实对象端到端联动无异常。"""
        import tempfile
        from pathlib import Path

        from emberhold.saves import list_saves, save_match
        from emberhold.settings import UserSettings, load_settings, save_settings

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            saved_settings: list[UserSettings] = []
            modal = SettingsModal(
                load_settings(root),
                on_change=lambda s: (save_settings(s, root), saved_settings.append(s)),
            )
            modal.action("vol_down")
            modal.action("toggle:show_coords")
            reloaded = load_settings(root)
            self.assertAlmostEqual(reloaded.volume, 0.7)
            self.assertTrue(reloaded.show_coords)

            game = Game(classic=True)
            game.edit((4, 6))
            save_match(game, slot="slot_1", folder=root)
            summaries = list_saves(root)

            title = TitleScreen(settings=reloaded, saves=summaries)
            self.assertTrue(title.can_continue)
            self.assertEqual(title.draw().get_size(), (W, H))

            slm = SaveLoadModal(summaries, allow_save=True)
            canvas = pg.Surface((W, H))
            slm.draw(canvas)
            _assert_no_rect_overlaps(self, [r for r, _ in slm.buttons])
            self.assertIn("load:slot_1", {k for _, k in slm.buttons})


if __name__ == "__main__":
    unittest.main()
