"""Round 2 UX 回归测试：顶栏去重与种子完整展示、就地建塔浮卡与快捷出售、波次横幅与微动效、敌情直达图鉴、教程底栏无透字。"""

import os
import unittest
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.almanac import AlmanacView
from emberhold.archive import DesktopGame
from emberhold.art import H, W, center, font, label
from emberhold.config import START, TOWERS
from emberhold.game import Game
from emberhold.tutorial import TutorialGuide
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


class Round2UxTests(unittest.TestCase):
    def setUp(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        font.cache_clear()
        label.cache_clear()
        clear_skin_cache()
        self.addCleanup(font.cache_clear)
        self.addCleanup(label.cache_clear)
        self.addCleanup(clear_skin_cache)

    def test_header_seed_never_truncates_and_system_cluster_no_overlaps(self):
        d = DesktopGame(classic=False, seed=20260, muted=True, enable_title=True)
        d.draw()
        _assert_no_overlaps(self, d.buttons)
        keys = [k for _, k in d.buttons]
        # 顶栏系统图标簇收口完整且仅 1 个静音按钮
        self.assertEqual(keys.count("mute"), 1)
        for k in ("mode_switch", "almanac", "saves", "mute", "settings", "help", "title"):
            self.assertIn(k, keys)
        # 地图种子按钮足够宽，能完整容纳 "灰壁 #20260" 不触发省略号截断
        seed_btn = next(r for r, k in d.buttons if k == "mode_switch")
        self.assertGreaterEqual(seed_btn.width, 130)
        text_w = label("灰壁 #20260", 13, "#edf5f6", True).get_width()
        self.assertLessEqual(text_w + 36, seed_btn.width)

    def test_tutorial_suppresses_bottom_legend_bleed(self):
        g = Game(classic=True, muted=True)
        g.overlay_mode = 2
        g.tutorial = TutorialGuide()
        rendered: list[str] = []
        from emberhold import game as game_mod

        real_txt = game_mod.txt

        def spy_txt(surf, text, *args, **kwargs):
            rendered.append(str(text))
            return real_txt(surf, text, *args, **kwargs)

        with patch("emberhold.game.txt", spy_txt):
            g.draw()
        self.assertFalse(any("覆盖" in t and "弱口" in t for t in rendered))

    def test_kingdom_rush_inspect_popover_and_quick_right_click_sell(self):
        d = DesktopGame(classic=True, muted=True, enable_title=True)
        d.tool = 1
        d.edit((6, 6))
        self.assertIn((6, 6), d.board)

        # 空闲态左键已建塔弹出就地检视浮卡，无按钮重叠
        d.tool = None
        d.mouse = center((6, 6), d.metrics)
        d.click(1)
        self.assertEqual(d.inspected_tile, (6, 6))
        d.draw()
        _assert_no_overlaps(self, d.buttons)
        self.assertIsNotNone(d._inspect_card_rect)
        sell_btn = next(r for r, k in d.buttons if k == "inspect_sell")
        self.assertIn("inspect_almanac", [k for _, k in d.buttons])

        # 点击浮卡「图鉴」跳转该塔条目并关闭浮卡
        alm_btn = next(r for r, k in d.buttons if k == "inspect_almanac")
        d.mouse = alm_btn.center
        d.click(1)
        self.assertIsInstance(d.active, AlmanacView)
        self.assertIsNone(d.inspected_tile)
        d.active.key(pg.K_ESCAPE)
        self.assertIs(d.active, d)

        # 重新点击塔并点击浮卡「出售」一键出售，且支持 Z 撤销
        d.mouse = center((6, 6), d.metrics)
        d.click(1)
        d.draw()
        sell_btn = next(r for r, k in d.buttons if k == "inspect_sell")
        d.mouse = sell_btn.center
        d.click(1)
        self.assertNotIn((6, 6), d.board)
        self.assertEqual(d.cash, START - TOWERS[1].cost + TOWERS[1].cost * 3 // 5)
        d.key(pg.K_z)
        self.assertIn((6, 6), d.board)

        # 空闲态右键已有塔触发快捷出售，并支持 Z 撤销
        d.tool = None
        d.inspected_tile = None
        d.mouse = center((6, 6), d.metrics)
        d.click(3)
        self.assertNotIn((6, 6), d.board)
        self.assertIn("快捷出售", d.message)
        d.key(pg.K_z)
        self.assertIn((6, 6), d.board)

    def test_enemy_card_click_jumps_to_almanac_and_rich_tooltip(self):
        d = DesktopGame(classic=True, muted=True, enable_title=True)
        d.draw()
        heavy_card = next(r for r, k in d.buttons if k == "almanac_enemy:1")
        d.mouse = heavy_card.center
        d.draw()
        self.assertIsNotNone(d._rich_tooltip)
        self.assertIn("重甲", d._rich_tooltip[0])

        d.click(1)
        self.assertIsInstance(d.active, AlmanacView)
        self.assertEqual(d.active.tab, "enemies")
        self.assertEqual(d.active.index, 1)

    def test_wave_banner_micro_vfx_and_combat_summary_panel(self):
        g = Game(classic=True, muted=True)
        g.tool = 1
        g.edit((4, 6))
        self.assertTrue(g._floaters)
        self.assertTrue(g._pulses)
        g.launch()
        self.assertIsNotNone(g._banner)
        g.update(0.2)
        g.draw()
        _assert_no_overlaps(self, g.buttons)
        # 推进完成横幅与浮字生命周期不崩溃
        g.update(2.0)
        g.draw()

    def test_zero_ellipsis_button_truncation_and_clean_tower_tooltip(self):
        """Round 3 像素守卫：确保游戏/弹窗/检视浮卡/教程/蓝图/沙盒内无按钮文字塌缩成省略号。"""
        from emberhold import art as art_mod
        from emberhold import ui_skin as skin_mod
        from emberhold.sandbox import SandboxView

        truncated_calls: list[str] = []
        real_truncate = skin_mod.truncate_text

        def spy_truncate(text, size, bold=False, maxw=0):
            out = real_truncate(text, size, bold, maxw)
            if out == "…" or out.endswith("…"):
                truncated_calls.append(f"{text!r} -> {out!r} (maxw={maxw})")
            return out

        real_art_truncate = art_mod.truncate_text

        def spy_art_truncate(text, size, bold=False, maxw=0):
            out = real_art_truncate(text, size, bold, maxw)
            if out == "…" or out.endswith("…"):
                truncated_calls.append(f"art:{text!r} -> {out!r} (maxw={maxw})")
            return out

        with (
            patch("emberhold.ui_skin.truncate_text", spy_truncate),
            patch("emberhold.art.truncate_text", spy_art_truncate),
        ):
            # 1. Prep + Inspect Popover + Tower rich tooltip (no orphan parenthesis wrap)
            g = Game(classic=False, seed=20260, muted=True)
            g.has_title = True
            g.tool = 1
            g.edit((6, 6))
            g.tool = None
            g.inspected_tile = (6, 6)
            g.draw()
            _assert_no_overlaps(self, g.buttons)

            # 悬停 4 座塔卡验证每行文本在 draw_rich_tooltip(max_width=280) 内不产生孤立右括号折行
            for k in range(4):
                card = next(r for r, key in g.buttons if key == k)
                g.mouse = card.center
                g.draw()
                self.assertIsNotNone(g._rich_tooltip)
                for line in g._rich_tooltip[1]:
                    wrapped = skin_mod.wrap_text(line, 13, False, 256, max_lines=3)
                    self.assertEqual(
                        len(wrapped), 1, f"塔卡 tooltip 意外折行: {line!r} -> {wrapped}"
                    )
            g.mouse = (-1, -1)

            # 2. All Game modals (help / new / pause / stats)
            for mod_name in ("help", "new", "pause"):
                g.modal = mod_name
                g.draw()
                _assert_no_overlaps(self, g.buttons)
            g.modal = ""

            # 3. Combat & Report & Stats
            g.launch()
            g.draw()
            _assert_no_overlaps(self, g.buttons)
            g.action("skip")
            g.draw()
            _assert_no_overlaps(self, g.buttons)
            g.modal = "stats"
            g.draw()
            _assert_no_overlaps(self, g.buttons)
            g.modal = ""

            # 4. Tutorial steps 0..5
            g2 = Game(classic=True, muted=True)
            g2.tutorial = TutorialGuide()
            for step_i in range(6):
                g2.tutorial.step = step_i
                g2.draw()
                _assert_no_overlaps(self, g2.buttons)

            # 5. Blueprints & Sandbox
            g3 = Game(classic=True, muted=True)
            g3.action("blueprint")
            g3.draw()
            _assert_no_overlaps(self, g3.buttons)

            sb = SandboxView(map_key="pass", wave=2)
            sb.action("sample")
            sb.run_comparison()
            sb.draw()
            _assert_no_overlaps(self, sb.buttons)
            sb.action("play")
            sb.draw()
            _assert_no_overlaps(self, sb.buttons)

        self.assertEqual(truncated_calls, [], f"发现意外省略号截断: {truncated_calls}")


if __name__ == "__main__":
    unittest.main()
