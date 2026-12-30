"""Round 1 UX 回归测试：悬停合法性、暂停菜单、遮罩关闭、空防确认、教程防穿透与热键、沙盒撤销、蓝图 IME 输入与新音效。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.art import H, W, center, font, label
from emberhold.audio import SOUND_EVENTS, synthesize_pcm
from emberhold.blueprints import BlueprintPanel
from emberhold.config import TOWERS
from emberhold.game import Game
from emberhold.sandbox import SandboxView
from emberhold.tutorial import TUTORIAL_BANNER_RECT, TutorialGuide
from emberhold.ui_skin import clear_cache as clear_skin_cache


def _assert_no_overlaps(case: unittest.TestCase, buttons: list[tuple[pg.Rect, object]]) -> None:
    canvas = pg.Rect(0, 0, W, H)
    for idx, (area, key) in enumerate(buttons):
        case.assertTrue(canvas.contains(area), f"按钮越界: {key!r} {area}")
        for other, other_key in buttons[idx + 1 :]:
            case.assertFalse(
                area.colliderect(other),
                f"按钮重叠: {key!r} {area} 与 {other_key!r} {other}",
            )


class Round1UxTests(unittest.TestCase):
    def setUp(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        font.cache_clear()
        label.cache_clear()
        clear_skin_cache()
        self.addCleanup(font.cache_clear)
        self.addCleanup(label.cache_clear)
        self.addCleanup(clear_skin_cache)

    def test_new_audio_events_synthesized_and_triggered(self):
        for ev in ("error", "undo", "wave_start", "select"):
            self.assertIn(ev, SOUND_EVENTS)
            self.assertGreater(len(synthesize_pcm(ev)), 0)

        g = Game(classic=True, muted=True)
        with patch.object(g.audio, "play", return_value=True) as play_mock:
            # 选中可负担塔播放 select
            g.action(0)
            play_mock.assert_called_with("select")
            play_mock.reset_mock()

            # 金币不足时点选高价塔播放 error
            g.cash = 10
            g.action(2)
            play_mock.assert_called_with("error")
            self.assertIn("金币不足", g.message)
            play_mock.reset_mock()

            # 撤销播放 undo
            g.cash = 140
            g.tool = 1
            g.edit((4, 6))
            play_mock.reset_mock()
            g.action("undo")
            play_mock.assert_called_with("undo")
            play_mock.reset_mock()

            # 开波播放 wave_start
            g.edit((4, 6))
            play_mock.reset_mock()
            g.launch()
            self.assertIn("wave_start", [c.args[0] for c in play_mock.call_args_list])

    def test_hover_validity_and_sell_mode_tags(self):
        g = Game(classic=True, muted=True)
        g.overlay_mode = 0
        g.cash = 20  # 买不起狙击塔
        g.tool = 1
        g.mouse = center((4, 6), g.metrics)
        rendered: list[str] = []
        from emberhold import game as game_mod

        real_txt = game_mod.txt

        def spy_txt(surf, text, *args, **kwargs):
            rendered.append(str(text))
            return real_txt(surf, text, *args, **kwargs)

        with patch("emberhold.game.txt", spy_txt):
            g.draw()
        self.assertIn("金币不足", rendered)
        self.assertIn(f"差{TOWERS[1].cost - g.cash}金", rendered)

        # 出售模式悬停已有塔显示退款标签，悬停空地不误标可建
        g.cash = 140
        g.tool = 1
        g.edit((4, 6))
        g.tool = 4
        rendered.clear()
        g.mouse = center((4, 6), g.metrics)
        with patch("emberhold.game.txt", spy_txt):
            g.draw()
        expected_refund = TOWERS[1].cost * 3 // 5
        self.assertIn(f"出售 +{expected_refund}金", rendered)

    def test_empty_defense_guard_and_pause_modal_and_backdrop_dismiss(self):
        g = Game(classic=True, muted=True)
        g.has_title = True

        # 空防首次按空格警告，不直接开波；再次按空格确认开波
        g.key(pg.K_SPACE)
        self.assertFalse(g.pending)
        self.assertIn("尚未布防", g.message)
        g.key(pg.K_SPACE)
        self.assertTrue(g.pending)
        g.launch()

        # 战斗中 Esc 打开暂停菜单，再按 Esc 恢复播放
        self.assertEqual(g.mode, "play")
        self.assertFalse(g.paused)
        g.key(pg.K_ESCAPE)
        self.assertEqual(g.modal, "pause")
        self.assertTrue(g.paused)
        g.draw()
        _assert_no_overlaps(self, g.buttons)
        g.key(pg.K_ESCAPE)
        self.assertEqual(g.modal, "")
        self.assertFalse(g.paused)

        # 战斗快捷键：S / 1-4 切倍速，Enter 跳至战报
        g.key(pg.K_4)
        self.assertEqual(g.speed, 4.0)
        g.key(pg.K_s)
        self.assertEqual(g.speed, 0.5)
        g.key(pg.K_RETURN)
        self.assertEqual(g.mode, "report")

        # 战报快捷键：C 对比，R 回放，Tab 统计 + 点击遮罩关闭弹窗
        g.key(pg.K_c)
        self.assertTrue(g.alternate)
        g.key(pg.K_TAB)
        self.assertEqual(g.modal, "stats")
        g.draw()
        g.mouse = (10, 10)  # 弹窗外遮罩区域
        g.click(1)
        self.assertEqual(g.modal, "")

        # 布防态 Esc 先取消工具，工具为空时再按 Esc 打开系统菜单
        g.action("return")
        self.assertEqual(g.mode, "prep")
        g.tool = 1
        g.key(pg.K_ESCAPE)
        self.assertIsNone(g.tool)
        self.assertEqual(g.modal, "")
        g.key(pg.K_ESCAPE)
        self.assertEqual(g.modal, "pause")
        g.draw()
        _assert_no_overlaps(self, g.buttons)
        g.mouse = (10, 10)
        g.click(1)
        self.assertEqual(g.modal, "")

    def test_tutorial_non_occluding_click_consumption_and_esc_tool_deselect(self):
        g = Game(classic=True, muted=True)
        guide = TutorialGuide()
        g.tutorial = guide
        g.draw()

        # 引导条完全位于 16x16 棋盘底缘 (y=746) 之外，不遮挡 13-15 行
        board_bottom = g.metrics.y + g.metrics.cell * g.spec.size
        self.assertGreaterEqual(TUTORIAL_BANNER_RECT.top, board_bottom)
        _assert_no_overlaps(self, g.buttons)

        # 点击引导条空白背景不穿透建塔
        g.tool = 1
        g.mouse = (TUTORIAL_BANNER_RECT.x + 120, TUTORIAL_BANNER_RECT.centery)
        g.click(1)
        self.assertEqual(g.board, {})

        # Step 2 放塔阶段按 Esc 先取消工具而不直接退出教程；再按 Esc 才跳过
        guide.step = 2
        g.tool = 1
        g.key(pg.K_ESCAPE)
        self.assertTrue(guide.active)
        self.assertIsNone(g.tool)
        # sync() 不再每帧强行重置回 tool=1
        guide.sync(g)
        self.assertIsNone(g.tool)
        g.key(pg.K_ESCAPE)
        self.assertFalse(guide.active)
        self.assertTrue(guide.skipped)

    def test_sandbox_undo_overlay_speed_mute_right_click_and_timeline_seek(self):
        view = SandboxView(map_key="pass", wave=2)
        view.tool = 1
        view.mouse = center((8, 6), view.metrics)
        view.click(1)
        self.assertIn((8, 6), view.board)

        # Z 撤销
        view.key(pg.K_z)
        self.assertNotIn((8, 6), view.board)

        # 右键取消选中工具
        view.tool = 1
        view.click(3)
        self.assertIsNone(view.tool)

        # H 切换态势叠加，M 切换静音，S 循环倍速 (含 0.5x)
        view.key(pg.K_h)
        self.assertEqual(view.overlay_mode, 1)
        view.key(pg.K_h)
        self.assertEqual(view.overlay_mode, 2)
        was_muted = view.audio.muted
        view.key(pg.K_m)
        self.assertEqual(view.audio.muted, not was_muted)
        speeds = [view._speed_text()]
        for _ in range(4):
            view.key(pg.K_s)
            speeds.append(view._speed_text())
        self.assertEqual(speeds, ["1×", "2×", "4×", "0.5×", "1×"])

        # 示范防线 + 对决 + 回放时间轴点击与拖动跳转
        view.action("sample")
        view.key(pg.K_SPACE)
        view.key(pg.K_RETURN)
        view.draw()
        _assert_no_overlaps(self, view.buttons)
        self.assertIsNotNone(view.timeline_rect)
        bar = view.timeline_rect
        view.mouse = (bar.x + bar.width // 2, bar.centery)
        view.click(1)
        self.assertTrue(view.paused)
        mid_frame = view.frame
        view.drag((bar.right - 2, bar.centery), (1, 0, 0))
        self.assertGreaterEqual(view.frame, mid_frame)
        view.mouse_up(1)

    def test_blueprint_utf8_text_input_and_apply_auto_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            g = Game(classic=True, muted=True, blueprints_folder=Path(tmp))
            g.board = {(8, 6): 1}
            g.action("blueprint")
            self.assertIsInstance(g.advisor, BlueprintPanel)
            g.advisor.action("edit_name")
            self.assertTrue(g.is_text_editing())
            g.text_input("中路双狙")
            self.assertEqual(g.advisor.custom_name, "中路双狙")
            g.key(pg.K_RETURN)
            self.assertTrue(any(bp.name == "中路双狙" for bp in g.advisor.blueprints))

            # UI 点击/回车套用蓝图后自动关闭面板并立即允许继续布防
            g.board = {}
            g.cash = 140
            g.advisor.select(0)
            g.draw()
            _assert_no_overlaps(self, g.buttons)
            g.action("apply")
            self.assertIsNone(g.advisor)
            self.assertEqual(g.modal, "")
            self.assertGreater(len(g.board), 0)


if __name__ == "__main__":
    unittest.main()
