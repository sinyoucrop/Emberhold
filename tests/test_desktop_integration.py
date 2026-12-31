"""桌面端全链路无窗口集成测试：覆盖 CLI、主界面、教程、设置、存读档、蓝图、沙盒、生涯、QoL 与按钮不重叠。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

import main as app_main
from emberhold.archive import Archive, DesktopGame
from emberhold.art import VIOLET, H, W, center, font, label
from emberhold.blueprints import BlueprintPanel
from emberhold.career import CareerView
from emberhold.config import HP, START, TOWERS
from emberhold.game import Game
from emberhold.reports import save as save_report
from emberhold.sandbox import SandboxView
from emberhold.saves import load_match, save_match
from emberhold.settings import UserSettings, load_settings
from emberhold.title_screen import TitleScreen
from emberhold.tutorial import TUTORIAL_STEPS, TutorialGuide
from emberhold.ui_skin import clear_cache as clear_ui_cache


def _assert_no_rect_overlaps(
    case: unittest.TestCase, buttons: list[tuple[pg.Rect, object]]
) -> None:
    """校验所有可见按钮位于 1200×808 画布内且任意两枚不重叠。"""
    canvas = pg.Rect(0, 0, W, H)
    rects = [area for area, _ in buttons]
    for idx, area in enumerate(rects):
        case.assertTrue(canvas.contains(area), f"按钮越界: {area} ({buttons[idx][1]!r})")
        for other_idx in range(idx + 1, len(rects)):
            other = rects[other_idx]
            case.assertFalse(
                area.colliderect(other),
                f"按钮重叠: {buttons[idx][1]!r} {area} 与 {buttons[other_idx][1]!r} {other}",
            )


class DesktopIntegrationTests(unittest.TestCase):
    """端到端验证桌面端各子系统接线、状态同步与界面热区布局。"""

    def setUp(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        for cache in (font, label):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)
        clear_ui_cache()
        self.addCleanup(clear_ui_cache)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.saves_dir = self.tmp / "saves"
        self.reports_dir = self.tmp / "reports"
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        self.enterContext(patch("emberhold.archive.report_folder", return_value=self.reports_dir))

    def _click_btn(self, view, key) -> None:
        view.draw()
        matches = [area for area, action in view.buttons if action == key]
        self.assertTrue(
            matches, f"未找到可点击按钮 {key!r}，现有按钮: {[k for _, k in view.buttons]}"
        )
        view.mouse = matches[0].center
        view.click(1)

    def test_cli_ai_mode_direct_and_main_title_launch(self):
        """验证 --ai-mode / --direct 解析，默认启动进主菜单而 --direct 直达对局，退出触发自动暂存。"""
        defaults = app_main.parse_args([])
        self.assertIsNone(defaults.ai_mode)
        self.assertEqual(defaults.difficulty, "standard")
        self.assertFalse(defaults.direct)

        parsed = app_main.parse_args(
            ["--map", "citadel", "--ai-mode", "basic", "--direct", "--mute"]
        )
        self.assertEqual(parsed.ai_mode, "basic")
        self.assertTrue(parsed.direct)

        desktop = app_main.build_desktop_game(parsed)
        self.assertEqual(desktop.map_key, "citadel")
        self.assertEqual(desktop.ai_mode, "basic")
        self.assertTrue(desktop.audio.muted)
        self.assertIs(desktop.active, desktop)

        novice_desktop = app_main.build_desktop_game(
            app_main.parse_args(["--difficulty", "novice", "--direct", "--mute"])
        )
        self.assertEqual((novice_desktop.difficulty, novice_desktop.ai_mode), ("novice", "basic"))

        # 验证 main() 无参时进入 TitleScreen，--direct 时跳过 TitleScreen，且退出前调用 autosave_if_active。
        fake_screen = pg.Surface((W, H))
        quit_event = pg.event.Event(pg.QUIT)
        seen_active_types: list[type] = []
        autosave_calls: list[bool] = []

        orig_build = app_main.build_desktop_game

        def spy_build(*args, **kwargs):
            d = orig_build(*args, **kwargs)
            d._saves_folder = self.saves_dir
            d._settings_folder = self.tmp
            orig_auto = d.autosave_if_active

            def wrap_auto():
                autosave_calls.append(True)
                return orig_auto()

            d.autosave_if_active = wrap_auto  # type: ignore[method-assign]
            return d

        for argv, expect_title in (([], True), (["--direct"], False)):
            autosave_calls.clear()
            with (
                patch("main.userdata_folder", return_value=self.tmp),
                patch("main.build_desktop_game", side_effect=spy_build),
                patch("pygame.display.init"),
                patch("pygame.display.set_caption"),
                patch("pygame.display.set_icon"),
                patch("pygame.display.get_desktop_sizes", return_value=[(1440, 900)]),
                patch("pygame.display.set_mode", return_value=fake_screen),
                patch("pygame.display.flip"),
                patch("pygame.mouse.get_pos", return_value=(0, 0)),
                patch("pygame.event.get", return_value=[quit_event]),
                patch("pygame.quit"),
            ):
                # 捕获 open_title 是否被调用。
                orig_open_title = DesktopGame.open_title
                opened = []

                def track_open_title(self_dg):
                    opened.append(True)
                    return orig_open_title(self_dg)

                with patch.object(DesktopGame, "open_title", track_open_title):
                    code = app_main.main(argv)
                self.assertEqual(code, 0)
                self.assertEqual(bool(opened), expect_title)
                self.assertEqual(len(autosave_calls), 2 if expect_title else 1)
                seen_active_types.append(TitleScreen if opened else DesktopGame)
        self.assertEqual(seen_active_types, [TitleScreen, DesktopGame])

    def test_title_screen_navigation_and_continue_autosave(self):
        """验证主菜单全部入口流转、设置关闭回主界面以及继续游戏自动读档。"""
        d = DesktopGame(
            classic=True,
            muted=True,
            settings_folder=self.tmp,
            saves_folder=self.saves_dir,
            persist_settings=True,
            enable_title=True,
        )
        # 无存档时打开主界面：continue 不可用。
        title = d.open_title()
        self.assertIs(d.active, title)
        self.assertFalse(title.can_continue)
        title.draw()
        _assert_no_rect_overlaps(self, title.buttons)

        # 打开设置并返回主界面。
        self._click_btn(title, "settings")
        self.assertIs(d.active, d)
        self.assertEqual(d.modal, "settings")
        d.draw()
        _assert_no_rect_overlaps(self, d.buttons)
        self._click_btn(d, "toggle:show_coords")
        self.assertTrue(d.settings.show_coords)
        self.assertTrue(load_settings(self.tmp).show_coords)
        d.key(pg.K_ESCAPE)
        self.assertIsInstance(d.active, TitleScreen)

        # 打开生涯与沙盒并 Esc 返回主界面。
        self._click_btn(d.active, "career")
        self.assertIsInstance(d.active, CareerView)
        d.active.draw()
        _assert_no_rect_overlaps(self, d.active.buttons)
        d.active.key(pg.K_ESCAPE)
        self.assertIsInstance(d.active, TitleScreen)

        self._click_btn(d.active, "sandbox")
        self.assertIsInstance(d.active, SandboxView)
        sandbox = d.active
        sandbox.load_sample_board()
        entries = sandbox.run_comparison()
        self.assertEqual([e.ai_mode for e in entries], ["basic", "standard", "tactical"])
        sandbox.draw()
        _assert_no_rect_overlaps(self, sandbox.buttons)
        sandbox.key(pg.K_ESCAPE)
        self.assertIsInstance(d.active, TitleScreen)

        # 打开档案并关闭返回主界面。
        self._click_btn(d.active, "archive")
        self.assertIsInstance(d.active, Archive)
        d.active.draw()
        _assert_no_rect_overlaps(self, d.active.buttons)
        d.active.key(pg.K_ESCAPE)
        self.assertIsInstance(d.active, TitleScreen)

        # 开始新局 -> 造塔 -> 自动暂存 -> 返回主界面 -> 继续游戏精确还原。
        self._click_btn(d.active, "new_game")
        self.assertIs(d.active, d)
        self.assertEqual(d.modal, "new")
        d.action("reset_classic")
        d.tool = 1
        d.edit((4, 6))
        saved_path = d.autosave_if_active()
        self.assertIsNotNone(saved_path)
        self.assertTrue(saved_path.exists())

        # 同时写入一个损坏的 slot_2 和正常 slot_1，确保同时间戳优先自动暂存且损坏槽位不崩溃。
        (self.saves_dir / "slot_2.json").write_text("{broken", encoding="utf8")
        d.open_title()
        self.assertIsInstance(d.active, TitleScreen)
        self.assertTrue(d.active.can_continue)

        # 在内存中清空棋盘后点「继续游戏」恢复。
        d.board = {}
        d.cash = 0
        self._click_btn(d.active, "continue")
        self.assertIs(d.active, d)
        self.assertEqual(d.board, {(4, 6): 1})
        self.assertEqual(d.cash, START - TOWERS[1].cost)

        # 退出按钮设置 quit_requested。
        d.open_title()
        self._click_btn(d.active, "quit")
        self.assertTrue(d.quit_requested)

    def test_tutorial_full_flow_and_skip_at_every_step(self):
        """验证实时 DesktopGame 完整教程流转（兼容 4/5 步）、持久标记 tutorial_seen，以及每步均可跳过。"""
        d = DesktopGame(
            classic=True,
            muted=True,
            settings_folder=self.tmp,
            saves_folder=self.saves_dir,
            persist_settings=True,
            enable_title=True,
        )
        d.open_title()
        self._click_btn(d.active, "tutorial")
        self.assertIs(d.active, d)
        self.assertIsInstance(d.tutorial, TutorialGuide)
        self.assertTrue(d.tutorial.active)
        self.assertEqual(d.tutorial.step, 0)

        total_steps = len(TUTORIAL_STEPS)
        if total_steps >= 6:
            # 6 步“包教包会过第 1 波”流程：目标 -> 开热力+路 -> 放2塔 -> 开战 -> 复盘完成。
            d.draw()
            self._click_btn(d, "tut:next")
            self.assertEqual(d.tutorial.step, 1)

            d.key(pg.K_r)
            self.assertEqual(d.overlay_mode, 2)
            d.draw()
            self.assertEqual(d.tutorial.step, 2)

            d.mouse = center((11, 6), d.metrics)
            d.click(1)
            self.assertIn((11, 6), d.board)
            d.draw()
            self.assertEqual(d.tutorial.step, 3)

            d.mouse = center((11, 10), d.metrics)
            d.click(1)
            self.assertIn((11, 10), d.board)
            d.draw()
            self.assertEqual(d.tutorial.step, 4)

            d.key(pg.K_SPACE)
            self.assertTrue(d.pending)
            d.launch()
            d.action("skip")
            self.assertEqual(d.mode, "report")
            d.draw()
            self.assertEqual(d.tutorial.step, total_steps - 1)
        else:
            # 兼容 4/5 步教程流程。
            if total_steps >= 5:
                d.draw()
                self._click_btn(d, "tut:next")
                self.assertEqual(d.tutorial.step, 1)

            build_step = d.tutorial.step
            d.draw()
            d.mouse = center((4, 6), d.metrics)
            d.click(1)
            self.assertIn((4, 6), d.board)
            d.draw()
            self.assertEqual(d.tutorial.step, build_step + 1)

            heat_step = d.tutorial.step
            d.key(pg.K_h)
            self.assertEqual(d.overlay_mode, 1)
            d.draw()
            self.assertEqual(d.tutorial.step, heat_step + 1)

            d.key(pg.K_SPACE)
            self.assertTrue(d.pending)
            d.launch()
            d.action("skip")
            self.assertEqual(d.mode, "report")
            d.draw()
            self.assertEqual(d.tutorial.step, total_steps - 1)

        # 最终步骤：对比备选路线并点击完成教程。
        self._click_btn(d, "compare")
        d.draw()
        self.assertTrue(d.tutorial.compared)
        self._click_btn(d, "tut:finish")
        self.assertFalse(d.tutorial.active)
        self.assertTrue(d.tutorial.completed)
        self.assertTrue(d.settings.tutorial_seen)
        self.assertTrue(load_settings(self.tmp).tutorial_seen)

        # 每一步（0..total_steps-1）按 Esc 或点 tut:skip 都能立即无惩罚跳过。
        for target_step in range(total_steps):
            with self.subTest(skip_step=target_step):
                d.start_tutorial()
                d.tutorial.step = target_step
                d.draw()
                if target_step % 2 == 0:
                    d.key(pg.K_ESCAPE)
                    self.assertIsNone(d.tool)
                    self.assertTrue(d.tutorial.active)
                    d.key(pg.K_ESCAPE)
                else:
                    self._click_btn(d, "tut:skip")
                self.assertFalse(d.tutorial.active)
                self.assertTrue(d.tutorial.skipped)

    def test_settings_and_saves_modals_live_integration(self):
        """验证对局内设置弹窗实时联动音效/倍速/态势，以及存档弹窗保存/读取/删除闭环。"""
        d = DesktopGame(
            classic=True,
            muted=False,
            settings_folder=self.tmp,
            saves_folder=self.saves_dir,
            persist_settings=True,
            enable_title=True,
        )
        # 设置弹窗联动
        self._click_btn(d, "settings")
        self.assertEqual(d.modal, "settings")
        d.draw()
        _assert_no_rect_overlaps(self, d.buttons)
        self._click_btn(d, "vol_down")
        self.assertAlmostEqual(d.audio.volume, 0.7, places=2)
        self._click_btn(d, "speed:0.5")
        self.assertEqual(d.speed, 0.5)
        self._click_btn(d, "overlay:2")
        self.assertEqual(d.overlay_mode, 2)
        self._click_btn(d, "toggle:high_contrast")
        self.assertTrue(d.settings.high_contrast)
        self._click_btn(d, "close")
        self.assertEqual(d.modal, "")

        # 存档弹窗：保存 slot_1 -> 清空棋盘 -> 读取 slot_1 -> 删除 slot_1。
        d.tool = 1
        d.edit((4, 6))
        self._click_btn(d, "saves")
        self.assertEqual(d.modal, "saves")
        d.draw()
        _assert_no_rect_overlaps(self, d.buttons)
        self._click_btn(d, "save:slot_1")
        state = load_match("slot_1", folder=self.saves_dir)
        self.assertEqual(state.board, {(4, 6): 1})

        self._click_btn(d, "close")
        d.action("undo")
        self.assertEqual(d.board, {})

        self._click_btn(d, "saves")
        self._click_btn(d, "load:slot_1")
        self.assertEqual(d.modal, "")
        self.assertEqual(d.board, {(4, 6): 1})

        self._click_btn(d, "saves")
        self._click_btn(d, "ask_delete:slot_1")
        d.draw()
        _assert_no_rect_overlaps(self, d.buttons)
        self._click_btn(d, "confirm_delete:slot_1")
        with self.assertRaises(FileNotFoundError):
            load_match("slot_1", folder=self.saves_dir)
        d.key(pg.K_ESCAPE)
        self.assertEqual(d.modal, "")

    def test_blueprint_panel_apply_undo_redo_and_custom_save(self):
        """验证 L 键打开蓝图面板、套用清空 redo、单次 Z 撤销与自定义蓝图保存删除。"""
        d = DesktopGame(
            classic=True,
            muted=True,
            settings_folder=self.tmp,
            saves_folder=self.saves_dir,
        )
        # 制造一条 redo 记录，确认蓝图套用会清空 redo。
        d.tool = 0
        d.edit((4, 6))
        d.action("undo")
        self.assertEqual(len(d.redo), 1)

        d.key(pg.K_l)
        self.assertIsInstance(d.advisor, BlueprintPanel)
        d.draw()
        _assert_no_rect_overlaps(self, d.buttons)
        d.action("bp:apply")
        self.assertGreater(len(d.board), 0)
        self.assertEqual(d.redo, [])
        self.assertEqual(len(d.undo), 1)

        # 保存自定义蓝图并删除。
        d.action("bp:save")
        self.assertTrue(any(not bp.builtin for bp in d.advisor.blueprints))
        d.action("bp:delete")
        self.assertFalse(any(not bp.builtin for bp in d.advisor.blueprints))

        d.key(pg.K_l)
        self.assertIsNone(d.advisor)
        # 单次 Z 撤销完整还原蓝图前棋盘。
        d.key(pg.K_z)
        self.assertEqual((d.board, d.cash), ({}, START))

    def test_qol_redo_clear_wave_slowmo_damage_coords_contrast_and_shadow_route(self):
        """验证重做、清空本波、0.5× 慢放循环、伤害跳字、坐标标尺、高对比度与幽影穿障路线。"""
        settings = UserSettings(
            show_damage_numbers=True,
            show_coords=True,
            high_contrast=True,
            default_speed=0.5,
            default_overlay_mode=2,
        )
        g = Game(classic=True, muted=True, ai_mode="basic", settings=settings)
        self.assertEqual(g.speed, 0.5)
        self.assertEqual(g._speed_text(), "0.5×")
        self.assertEqual(g.overlay_mode, 2)

        # 重做与清空本波
        g.tool = 0
        g.edit((4, 6))
        g.edit((6, 6))
        self.assertEqual(len(g.board), 2)
        g.key(pg.K_z)
        self.assertEqual(len(g.board), 1)
        self.assertEqual(len(g.redo), 1)
        g.key(pg.K_y)
        self.assertEqual(len(g.board), 2)
        self.assertEqual(len(g.redo), 0)

        g.action("clear_wave")
        self.assertEqual((g.board, g.cash), ({}, START))
        # 清空本波本身可通过 Z 撤销恢复。
        g.key(pg.K_z)
        self.assertEqual(len(g.board), 2)

        # 慢放速度循环 0.5 -> 1 -> 2 -> 4 -> 0.5
        seen_speeds = [g._speed_text()]
        for _ in range(4):
            g.action("speed")
            seen_speeds.append(g._speed_text())
        self.assertEqual(seen_speeds, ["0.5×", "1×", "2×", "4×", "0.5×"])

        # 开战校验 ai_mode 写入 Battle，并在有射击帧验证浮动伤害数字与高对比度渲染。
        g.tool = 0
        g.edit((11, 8))
        g.launch()
        self.assertEqual(g.history[0].ai_mode, "basic")
        self.assertEqual(g.redo, [])

        shot_tick = next(t for t, fr in enumerate(g.battle.result.frames) if fr.shots)
        g.frame = shot_tick + 0.2
        rendered_texts: list[str] = []
        from emberhold import game as game_mod

        real_txt = game_mod.txt

        def spy_txt(surf, text, *args, **kwargs):
            rendered_texts.append(str(text))
            return real_txt(surf, text, *args, **kwargs)

        with patch("emberhold.game.txt", spy_txt):
            g.draw()
        # 校验伤害跳字、0.5× 标识与坐标标尺数字均被绘制，且日志不含易乱码的 U+2212 减号。
        self.assertTrue(any(t.startswith("-") and t[1:].isdigit() for t in rendered_texts))
        self.assertTrue(any("0.5×" in t for t in rendered_texts))
        self.assertIn("15", rendered_texts)
        self.assertFalse(any("\u2212" in t for t in rendered_texts))

        # 验证第 3 波起（w >= 2）放置路障后，态势模式 2 叠加紫色幽影穿障预测路线。
        g.action("skip")
        g.action("return")
        g.launch()
        g.action("skip")
        g.action("return")
        self.assertEqual(g.w, 2)
        g.board = {(2, 8): 3, (2, 7): 3, (2, 9): 3}
        g.overlay_mode = 2
        g._defense_key = None
        defense = g.defense_map()
        self.assertIsNotNone(defense.shadow_weakest_gate)

        dashed_colors: list[str] = []
        real_dashed = game_mod.dashed_route

        def spy_dashed(surf, path, color, *args, **kwargs):
            dashed_colors.append(color)
            return real_dashed(surf, path, color, *args, **kwargs)

        with patch("emberhold.game.dashed_route", spy_dashed):
            g.draw()
        self.assertIn(VIOLET, dashed_colors)

        # 确认余烬中庭 21×21 坐标标尺与所有按钮不重叠。
        citadel = DesktopGame(
            classic=True,
            map_key="citadel",
            muted=True,
            settings=settings,
            enable_title=True,
        )
        citadel.draw()
        _assert_no_rect_overlaps(self, citadel.buttons)

    def test_archive_ai_mode_and_difficulty_seed_challenge(self):
        """验证档案保留报告 ai_mode，种子挑战栏支持切换地图/难度/AI 档位并传入 reset。"""
        source = DesktopGame(classic=True, ai_mode="basic", difficulty="hard", muted=True)
        source.tool = 1
        source.edit((4, 6))
        source.launch()
        save_report(source.history, self.reports_dir)

        live = DesktopGame(classic=True, muted=True)
        live.action("archive")
        arc = live.active
        self.assertIsInstance(arc, Archive)
        arc.draw()
        _assert_no_rect_overlaps(self, arc.buttons)

        # 打开刚才保存的 basic/hard 战报，确认 Archive 正确恢复 ai_mode 与 difficulty。
        self._click_btn(arc, 0)
        self.assertEqual(arc.ai_mode, "basic")
        self.assertEqual(arc.difficulty, "hard")
        arc.draw()
        _assert_no_rect_overlaps(self, arc.buttons)

        # 返回档案列表，切换地图与 4 档难度（联动 AI 档位，不含独立 toggle_seed_ai）后发起种子挑战。
        arc.action("list")
        arc.draw()
        self.assertNotIn("toggle_seed_ai", {k for _, k in arc.buttons})
        self._click_btn(arc, "toggle_seed_map")
        self._click_btn(arc, "toggle_seed_difficulty")
        self.assertEqual((arc.seed_difficulty, arc.seed_ai_mode), ("hard", "tactical"))
        self._click_btn(arc, "toggle_seed_difficulty")
        self.assertEqual((arc.seed_difficulty, arc.seed_ai_mode), ("extreme", "tactical"))
        self._click_btn(arc, "toggle_seed_difficulty")
        self.assertEqual((arc.seed_difficulty, arc.seed_ai_mode), ("novice", "basic"))
        expected_map = arc.seed_map
        expected_diff = arc.seed_difficulty
        expected_ai = arc.seed_ai_mode
        for k in (pg.K_4, pg.K_2):
            arc.key(k)
        self._click_btn(arc, "seed")
        arc.draw()
        self.assertEqual({k for _, k in arc.buttons}, {"cancel", "confirm"})
        _assert_no_rect_overlaps(self, arc.buttons)
        self._click_btn(arc, "confirm")

        self.assertIs(live.active, live)
        self.assertEqual(live.seed, 42)
        self.assertEqual(live.map_key, expected_map)
        self.assertEqual(live.difficulty, expected_diff)
        self.assertEqual(live.ai_mode, expected_ai)

    def test_all_game_states_button_non_overlap(self):
        """遍历双地图与有/无主界面按钮下的准备、播放、战报与全部弹窗热区零重叠。"""
        for map_key in ("pass", "citadel"):
            for has_title in (False, True):
                with self.subTest(map_key=map_key, has_title=has_title):
                    d = DesktopGame(
                        classic=True,
                        map_key=map_key,
                        muted=True,
                        saves_folder=self.saves_dir,
                        enable_title=has_title,
                    )
                    d.tool = 1
                    cell = (4, 6) if map_key == "pass" else (10, 6)
                    d.edit(cell)
                    d.action("undo")
                    d.draw()
                    _assert_no_rect_overlaps(self, d.buttons)
                    # 验证悬停种子卡与图标工具条按钮均能触发悬停提示且无异常。
                    for target_key in (1, "saves", "settings"):
                        rect_hit = next(r for r, k in d.buttons if k == target_key)
                        d.mouse = rect_hit.center
                        d.draw()
                        self.assertIsNotNone(d._hover_tooltip)
                    d.mouse = (-1, -1)

                    for modal_action in ("help", "new", "settings", "saves"):
                        d.action(modal_action)
                        d.draw()
                        _assert_no_rect_overlaps(self, d.buttons)
                        d.action("quitmodal")

                    d.launch()
                    d.frame = 0.2
                    d.draw()
                    _assert_no_rect_overlaps(self, d.buttons)
                    if has_title:
                        title_btns = [r for r, k in d.buttons if k == "title"]
                        self.assertEqual(len(title_btns), 1)
                        self.assertLess(title_btns[0].bottom, 72)

                    d.action("skip")
                    d.draw()
                    _assert_no_rect_overlaps(self, d.buttons)
                    if has_title:
                        title_btns = [r for r, k in d.buttons if k == "title"]
                        self.assertEqual(len(title_btns), 1)
                        self.assertLess(title_btns[0].bottom, 72)

                    d.action("stats")
                    d.draw()
                    _assert_no_rect_overlaps(self, d.buttons)
                    d.action("quitmodal")

        # 确认仅存在手动存档（无自动暂存）时也能跨重启继续游戏
        manual_dir = self.tmp / "manual_only"
        d = DesktopGame(classic=True, muted=True, saves_folder=manual_dir)
        d.edit((4, 6))
        save_match(d, slot="slot_1", folder=manual_dir)
        d2 = DesktopGame(classic=True, muted=True, saves_folder=manual_dir)
        self.assertTrue(d2.continue_saved_game())
        self.assertEqual(d2.board, {(4, 6): 1})
        self.assertEqual(d2.hp, HP)

    def test_almanac_title_prep_help_and_combat_integration(self):
        """验证从主菜单、布防工具条、G 快捷键、F1 帮助弹窗及交战中打开/关闭动态图鉴且不破坏战局。"""
        from emberhold.almanac import AlmanacView

        d = DesktopGame(
            classic=True,
            muted=True,
            settings_folder=self.tmp,
            saves_folder=self.saves_dir,
            enable_title=True,
        )
        # 1. 从主菜单进入图鉴并 Esc 原路返回主菜单。
        d.open_title()
        self._click_btn(d.active, "almanac")
        self.assertIsInstance(d.active, AlmanacView)
        d.active.update(0.5)
        d.active.draw()
        _assert_no_rect_overlaps(self, d.active.buttons)
        d.active.key(pg.K_ESCAPE)
        self.assertIsInstance(d.active, TitleScreen)

        # 2. 进入对局布防：点击工具条图鉴图标（自动定位当前选中塔型）并关闭返回对局。
        d.title_screen = None
        d.tool = 2  # 迫击炮
        d.edit((4, 6))
        before = (dict(d.board), d.cash, d.hp)
        d.draw()
        _assert_no_rect_overlaps(self, d.buttons)
        self._click_btn(d, "almanac")
        self.assertIsInstance(d.active, AlmanacView)
        d.active.update(0.6)
        d.active.draw()
        d.active.key(pg.K_ESCAPE)
        self.assertIs(d.active, d)
        self.assertEqual((d.board, d.cash, d.hp), before)

        # 3. 从 F1 帮助弹窗点击「动态图鉴 G」打开图鉴并关闭。
        d.key(pg.K_F1)
        self.assertEqual(d.modal, "help")
        d.draw()
        _assert_no_rect_overlaps(self, d.buttons)
        self._click_btn(d, "almanac")
        self.assertEqual(d.modal, "")
        self.assertIsInstance(d.active, AlmanacView)
        d.active.key(pg.K_ESCAPE)
        self.assertIs(d.active, d)

        # 4. 交战中按 G 打开图鉴：图鉴 update 不推进战斗帧，关闭后原帧继续。
        d.launch()
        d.frame = 1.25
        d.key(pg.K_g)
        self.assertIsInstance(d.active, AlmanacView)
        d.active.update(2.0)
        d.active.draw()
        self.assertAlmostEqual(d.frame, 1.25)
        d.active.key(pg.K_ESCAPE)
        self.assertIs(d.active, d)
        self.assertEqual(d.mode, "play")
        self.assertAlmostEqual(d.frame, 1.25)


if __name__ == "__main__":
    unittest.main()
