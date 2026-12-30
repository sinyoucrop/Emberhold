"""UI 皮肤基础组件（ui_skin / art）与 Round 1 主菜单/弹窗/档案 P0 修复单元测试。"""

import os
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold import ui_skin
from emberhold.archive import PAGE_SIZE, Archive, DesktopGame
from emberhold.art import GOLD, TEAL, H, W, font, label, truncate_text, txt
from emberhold.menus import SaveLoadModal, SettingsModal
from emberhold.reports import save as save_report
from emberhold.runner import run_match
from emberhold.title_screen import TitleScreen


@dataclass
class _StubSettings:
    volume: float = 0.8
    muted: bool = False
    default_speed: float = 1.0
    default_overlay_mode: int = 0
    show_damage_numbers: bool = True
    show_coords: bool = False
    high_contrast: bool = False
    tutorial_seen: bool = False


@dataclass(frozen=True)
class _StubSave:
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


class _UiBaseTest(unittest.TestCase):
    def setUp(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        ui_skin.clear_cache()
        self.addCleanup(ui_skin.clear_cache)
        for cache in (font, label):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)


class UiSkinPrimitivesTests(_UiBaseTest):
    def test_typo_easing_and_text_helpers(self):
        self.assertEqual(
            ui_skin.TYPO,
            {"display": 48, "h1": 24, "h2": 18, "body": 15, "caption": 13, "micro": 11},
        )
        self.assertEqual(ui_skin.clamp01(-0.5), 0.0)
        self.assertEqual(ui_skin.clamp01(1.5), 1.0)
        self.assertAlmostEqual(ui_skin.ease_out_quad(0.0), 0.0)
        self.assertAlmostEqual(ui_skin.ease_out_quad(1.0), 1.0)
        self.assertAlmostEqual(ui_skin.ease_out_cubic(0.5), 0.875)
        self.assertGreater(ui_skin.ease_out_back(0.6), 1.0)
        self.assertAlmostEqual(ui_skin.ease_out_back(1.0), 1.0)

        long_cn = "这是一段很长的中文说明文本用于验证省略号截断效果是否正常"
        clipped = truncate_text(long_cn, 15, False, 120)
        self.assertTrue(clipped.endswith("…"))
        self.assertLessEqual(font(15, False).size(clipped)[0], 120)

        lines = ui_skin.wrap_text(long_cn, 14, False, 110, max_lines=2)
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[-1].endswith("…"))

        surf = pg.Surface((320, 80))
        txt(surf, long_cn, 10, 40, 15, maxw=100, ellipsis=True)

    def test_new_icons_and_widget_primitives_render_cleanly(self):
        for name in ("shovel", "book", "warning", "step"):
            self.assertIn(name, ui_skin.ICON_NAMES)
            icon_surf = ui_skin.icon_surface(name, size=24, color=GOLD)
            self.assertIsNotNone(icon_surf)
            self.assertEqual(icon_surf.get_size(), (24, 24))

        surf = pg.Surface((W, H))
        ui_skin.draw_icon_button(surf, (20, 20, 44, 44), "shovel", badge="5", hover=True)
        b_rect = ui_skin.draw_badge(surf, 100, 24, "测试胶囊", icon="star")
        self.assertGreater(b_rect.width, 40)

        ui_skin.draw_stat_bar(
            surf, (20, 90, 240, 30), 60, 100, label_text="伤害", value_text="60", compare_value=40
        )
        ui_skin.draw_progress_bar(
            surf,
            (20, 140, 280, 14),
            0.5,
            milestones=((0.0, TEAL, "W1"), (0.5, GOLD, "W3"), (1.0, GOLD, "W6")),
            current_idx=1,
            markers=((0.3, "#ff707a"),),
        )
        ui_skin.draw_toast(surf, "当前尚未布防", (600, 740), kind="warning")
        ui_skin.draw_card(surf, (20, 180, 240, 64), selected=True, stripe=True)

        tab_btns = ui_skin.draw_tabs(
            surf,
            (20, 260, 320, 42),
            (("t1", "建筑", "shield", "4"), ("t2", "敌军", "sword", "3")),
            "t1",
            mouse=(40, 280),
        )
        self.assertEqual([k for _, k in tab_btns], ["t1", "t2"])

        hdr_btns = ui_skin.draw_screen_header(
            surf, "测试顶栏", chips=[("12 份", GOLD)], actions=[("refresh", "retry", "normal")]
        )
        self.assertEqual({k for _, k in hdr_btns}, {"close", "refresh"})

        card, content, modal_btns = ui_skin.draw_modal_shell(
            surf, (200, 120, 600, 400), "弹窗标题", icon="settings"
        )
        self.assertEqual(card, pg.Rect(200, 120, 600, 400))
        self.assertTrue(card.contains(content))
        self.assertEqual([k for _, k in modal_btns], ["close"])

        ui_skin.draw_toggle(surf, (20, 320, 48, 24), True, hover=True)
        ui_skin.draw_tooltip(surf, "第一行提示\n第二行补充说明", (400, 300))
        ui_skin.draw_rich_tooltip(surf, "狙击塔", ["射程 7 格", "无视 3 点护甲"], (400, 300))

        slider_rect = pg.Rect(20, 360, 200, 24)
        ui_skin.draw_slider(surf, slider_rect, 0.5)
        self.assertAlmostEqual(ui_skin.slider_value_from_x(slider_rect, 120), 0.5)
        self.assertAlmostEqual(ui_skin.slider_value_from_x(slider_rect, 0), 0.0)
        self.assertAlmostEqual(ui_skin.slider_value_from_x(slider_rect, 999), 1.0)

        pager_btns = ui_skin.draw_pager(surf, (20, 410, 320, 40), 1, 3)
        self.assertEqual({k for _, k in pager_btns}, {"prev", "next"})


class Round1MenuAndArchiveP0Tests(_UiBaseTest):
    def test_title_promotes_new_game_when_no_save_and_unifies_hover_focus(self):
        screen = TitleScreen(settings=_StubSettings(tutorial_seen=False), saves=())
        screen.draw()
        btn_map = {k: r for r, k in screen.buttons}
        self.assertNotIn("continue", btn_map)
        # 无存档时「开始游戏」直接置顶为首个 Hero CTA
        self.assertLess(btn_map["new_game"].top, 140)
        self.assertGreaterEqual(btn_map["new_game"].height, 80)

        # 鼠标悬停同步唯一聚焦索引
        screen.mouse = btn_map["almanac"].center
        screen.draw()
        self.assertEqual(screen.selected_action, "almanac")

    def test_settings_and_saves_backdrop_click_drag_and_formatting(self):
        closed: list[str] = []
        s_modal = SettingsModal(_StubSettings(), on_close=lambda: closed.append("settings"))
        canvas = pg.Surface((W, H))
        s_modal.draw(canvas)
        # 仅有一个 close 按钮（无顶部与底部重复关闭键）
        self.assertEqual(sum(1 for _, k in s_modal.buttons if k == "close"), 1)

        # 整行点击切换开关
        toggle_row = next(r for r, k in s_modal.buttons if k == "toggle:show_coords")
        self.assertGreater(toggle_row.width, 400)
        self.assertTrue(s_modal.click(1, (toggle_row.x + 30, toggle_row.centery)))
        self.assertTrue(s_modal.settings.show_coords)

        # 音量条点击 + 拖拽
        bar = s_modal.volume_bar_rect
        self.assertIsNotNone(bar)
        self.assertTrue(s_modal.click(1, (bar.x + int(bar.width * 0.2), bar.centery)))
        self.assertTrue(s_modal.drag((bar.x + int(bar.width * 0.9), bar.centery)))
        self.assertAlmostEqual(s_modal.settings.volume, 0.9, places=1)
        s_modal.release(1)

        # 点击弹窗外部遮罩直接关闭
        self.assertTrue(s_modal.click(1, (10, 10)))
        self.assertTrue(s_modal.closed)

        saves = (
            _StubSave(
                slot="slot_1",
                exists=True,
                saved_at="2026-12-30T22:08:50",
                map_key="pass",
                wave=2,
                hp=28,
                cash=90,
            ),
        )
        sl_modal = SaveLoadModal(saves, allow_save=True, on_close=lambda: closed.append("saves"))
        rendered: list[str] = []
        from emberhold import menus as menus_mod

        real_txt = menus_mod.txt

        def spy_txt(s, text, *args, **kwargs):
            rendered.append(str(text))
            return real_txt(s, text, *args, **kwargs)

        with patch("emberhold.menus.txt", spy_txt):
            sl_modal.draw(canvas)
        self.assertEqual(sum(1 for _, k in sl_modal.buttons if k == "close"), 1)
        self.assertTrue(any("2026-12-30 22:08" in t for t in rendered))
        self.assertFalse(any("2026-12-30T22:08" in t for t in rendered))
        self.assertTrue(sl_modal.click(1, (10, 10)))
        self.assertTrue(sl_modal.closed)
        self.assertEqual(closed, ["settings", "saves"])

    def test_title_new_game_cancel_returns_to_title_and_archive_ux(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("emberhold.archive.report_folder", return_value=root):
                d = DesktopGame(classic=True, muted=True, enable_title=True)
                d.open_title()
                d.active.draw()
                new_btn = next(r for r, k in d.active.buttons if k == "new_game")
                d.active.mouse = new_btn.center
                d.active.click(1)
                self.assertEqual(d.modal, "new")
                d.draw()

                # Esc 取消新局弹窗应返回主菜单，而非落到未开始的棋盘
                d.key(pg.K_ESCAPE)
                self.assertIsInstance(d.active, TitleScreen)

                # 再次打开并点击「取消」按钮同样返回主菜单
                d.active.draw()
                new_btn = next(r for r, k in d.active.buttons if k == "new_game")
                d.active.mouse = new_btn.center
                d.active.click(1)
                d.draw()
                cancel_btn = next(r for r, k in d.buttons if k == "quitmodal")
                d.mouse = cancel_btn.center
                d.click(1)
                self.assertIsInstance(d.active, TitleScreen)

                # 验证战报档案整行可点击、滚轮翻页与确认框点击外部取消
                for _ in range(PAGE_SIZE + 1):
                    save_report(run_match([], limit=8)[:1], root)
                arc = Archive(d, root)
                arc.draw()
                row0_rect = next(r for r, k in arc.buttons if k == 0)
                self.assertGreater(row0_rect.width, 900)
                arc.click(5)  # 滚轮向下翻页
                self.assertEqual(arc.page, 1)
                arc.click(4)  # 滚轮向上翻页
                self.assertEqual(arc.page, 0)

                # 种子确认框点击遮罩外部取消
                for k in (pg.K_4, pg.K_2, pg.K_RETURN):
                    arc.key(k)
                arc.draw()
                self.assertIsNotNone(arc.target)
                arc.mouse = (10, 10)
                arc.click(1)
                self.assertIsNone(arc.target)


class Round2AlmanacCareerLegacyTests(_UiBaseTest):
    def test_draw_card_top_highlight_not_harsh_white(self):
        surf = pg.Surface((300, 120))
        surf.fill((12, 20, 30))
        ui_skin.draw_card(surf, (20, 20, 260, 80), selected=False, hover=False, radius=10)
        px = surf.get_at((150, 21))
        self.assertNotEqual((px.r, px.g, px.b), (255, 255, 255))

    def test_almanac_select_entry_tab_memory_wheel_and_matchup_jump(self):
        from emberhold.almanac import AlmanacView

        closed: list[bool] = []
        view = AlmanacView(on_close=lambda: closed.append(True))

        # select_entry 支持 slug / 中文名 / 索引 / 非法值
        self.assertTrue(view.select_entry("enemies", "shadow"))
        self.assertEqual((view.tab, view.index), ("enemies", 2))
        self.assertTrue(view.select_entry("towers", "迫击炮"))
        self.assertEqual((view.tab, view.index), ("towers", 2))
        self.assertTrue(view.select_entry("enemies", 1))
        self.assertEqual((view.tab, view.index), ("enemies", 1))
        self.assertFalse(view.select_entry("enemies", "nonexistent"))

        # 切页保持各自上次选中的条目索引
        view.set_tab("towers")
        self.assertEqual((view.tab, view.index), ("towers", 2))
        view.set_tab("enemies")
        self.assertEqual((view.tab, view.index), ("enemies", 1))

        # 滚轮切换条目 + 按钮零重叠 + 克制速览跳转
        view.wheel(-1)
        self.assertEqual(view.index, 2)
        view.wheel(1)
        self.assertEqual(view.index, 1)

        view.draw()
        jump_btn = next((r, k) for r, k in view.buttons if k.startswith("jump:towers:1"))
        view.mouse = jump_btn[0].center
        view.click(1)
        self.assertEqual((view.tab, view.index), ("towers", 1))

        # 右键返回
        view.click(3)
        self.assertEqual(closed, [True])

        # DesktopGame 支持 almanac:<tab>:<key> 直达
        d = DesktopGame(classic=True, muted=True)
        d.action("almanac:enemies:heavy")
        self.assertIsNotNone(d.almanac_view)
        self.assertEqual((d.almanac_view.tab, d.almanac_view.index), ("enemies", 1))

    def test_career_inline_descriptions_empty_state_and_right_click_back(self):
        from emberhold.career import CareerView

        with tempfile.TemporaryDirectory() as tmp:
            closed: list[bool] = []
            view = CareerView(Path(tmp), on_close=lambda: closed.append(True))
            rendered: list[str] = []
            from emberhold import art as art_mod

            real_txt = art_mod.txt

            def spy_txt(s, text, *args, **kwargs):
                rendered.append(str(text))
                return real_txt(s, text, *args, **kwargs)

            with patch("emberhold.art.txt", spy_txt):
                view.draw()
            # 0 局空态引导 + 成就解锁条件直接内嵌渲染（无需悬停）
            self.assertTrue(any("尚未完成任何对局" in t for t in rendered))
            self.assertTrue(any("完成任意一场" in t for t in rendered))
            view.click(3)
            self.assertEqual(closed, [True])

    def test_advisor_and_review_panels_wheel_and_ui_skin_rendering(self):
        from emberhold.advisor_panel import AdvisorPanel
        from emberhold.review_panel import ReviewPanel

        d = DesktopGame(seed=42, muted=True)
        d.key(pg.K_b)
        self.assertIsInstance(d.advisor, AdvisorPanel)
        for _ in range(25):
            d.update(1 / 60)
            if not d.advisor.busy:
                break
        self.assertFalse(d.advisor.busy)
        d.draw()
        d.advisor.wheel(-1)
        self.assertEqual(d.advisor.selected, 1)
        d.advisor.wheel(1)
        self.assertEqual(d.advisor.selected, 0)
        d.action("buy")

        d.action("start")
        d.launch()
        d.action("skip")
        d.action("advisor")
        self.assertIsInstance(d.advisor, ReviewPanel)
        d.draw()
        if len(d.advisor.review.rows) > 1:
            d.advisor.wheel(-1)
            self.assertEqual(d.advisor.selected, 1)


class Round3PolishRegressionTests(_UiBaseTest):
    def test_compact_buttons_and_career_progress_no_ellipsis_collapse(self):
        """验证紧凑按钮（档案 / 退出[Esc] / 撤销[Z]）及生涯老兵进度均不发生省略号裁切。"""
        from emberhold import art as art_mod
        from emberhold.career import CareerView

        truncated_calls: list[tuple[str, str]] = []
        real_trunc = art_mod.truncate_text

        def spy_trunc(text, size, bold=False, maxw=0):
            out = real_trunc(text, size, bold, maxw)
            if out != str(text):
                truncated_calls.append((str(text), out))
            return out

        surf = pg.Surface((W, H))
        with patch("emberhold.art.truncate_text", spy_trunc):
            # 1. 紧凑按钮实测：78px 档案、100px 退出[Esc]、88px 撤销[Z]
            ui_skin.draw_button(surf, (160, 16, 78, 40), "档案", icon="archive", font_size=14)
            ui_skin.draw_button(surf, (1058, 100, 100, 36), "退出", badge="Esc", font_size=14)
            ui_skin.draw_button(
                surf, (760, 450, 92, 38), "撤销", icon="undo", badge="Z", font_size=13
            )

            # 2. DesktopGame.header() 与 AdvisorPanel 渲染不触发按钮截断
            d = DesktopGame(seed=42, muted=True)
            d.draw()
            d.key(pg.K_b)
            for _ in range(25):
                d.update(1 / 60)
                if not d.advisor.busy:
                    break
            d.draw()

            # 3. 生涯成就「战术老兵」双项进度不被截断
            with tempfile.TemporaryDirectory() as tmp:
                view = CareerView(Path(tmp))
                # 注入未达成的 5/5局 · 17/60 进度校验完整渲染
                from dataclasses import replace

                achs = list(view.stats.achievements)
                achs[-1] = replace(achs[-1], unlocked=False, progress="5/5局 · 17/60", ratio=0.64)
                view.stats = replace(view.stats, achievements=tuple(achs))
                view.draw()

        collapsed = [
            (orig, out)
            for orig, out in truncated_calls
            if orig in ("档案", "退出", "撤销", "5/5局 · 17/60") or out == "…"
        ]
        self.assertEqual(collapsed, [], f"检测到紧凑按钮或进度文本被意外截断: {collapsed}")


if __name__ == "__main__":
    unittest.main()
