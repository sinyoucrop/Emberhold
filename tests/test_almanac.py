"""PvZ 风格动态战术图鉴（AlmanacView）无窗口单元测试。"""

import re
import unittest

import pygame as pg

from emberhold.almanac import CYCLE_SEC, ENEMY_ENTRIES, TOWER_ENTRIES, AlmanacView
from emberhold.art import H, W, font, label
from emberhold.audio import SoundBank
from emberhold.config import TOWERS, UNITS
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


class AlmanacTests(unittest.TestCase):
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

    def test_all_towers_and_enemies_animate_cleanly_full_cycle(self):
        """遍历全部 4 塔 + 3 敌军，在完整动画周期多时间点渲染且按钮零重叠。"""
        view = AlmanacView(audio=SoundBank(muted=True))
        self.assertFalse(view.pending)
        self.assertEqual(len(TOWER_ENTRIES), 4)
        self.assertEqual(len(ENEMY_ENTRIES), 3)

        # 动态图鉴文案须与 config.py 最新数值一致且不含过时割草/旧数值字样。
        all_texts: list[str] = []
        for entry in (*TOWER_ENTRIES, *ENEMY_ENTRIES):
            all_texts.extend(
                [
                    entry.role_tag,
                    entry.cost_text,
                    entry.good_title,
                    entry.good_text,
                    entry.warn_title,
                    entry.warn_text,
                    entry.tip,
                ]
            )
            all_texts.extend(val for _, _, val, _ in entry.stats)
        joined = "\n".join(all_texts)
        for stale_pat in (
            r"割草",
            r"潮水",
            r"75%",
            r"半径 ?2",
            r"(?<!\d)56(?!\d)",
            r"(?<!\d)84(?!\d)",
            r"(?<!\d)96(?!\d)",
            r"(?<!\d)10 ?血",
            r"(?<!\d)12 ?血",
        ):
            self.assertIsNone(re.search(stale_pat, joined), f"图鉴残留过时文案: {stale_pat!r}")
        for idx, tower in enumerate(TOWERS):
            self.assertIn(str(tower.cost), TOWER_ENTRIES[idx].cost_text)
        for idx, unit in enumerate(UNITS):
            self.assertIn(str(unit.cost), ENEMY_ENTRIES[idx].cost_text)
            stat_vals = " ".join(val for _, _, val, _ in ENEMY_ENTRIES[idx].stats)
            self.assertIn(str(unit.health), stat_vals)
            self.assertIn(str(unit.damage), stat_vals)

        for tab, count in (("towers", 4), ("enemies", 3)):
            view.set_tab(tab)
            for idx in range(count):
                view.select(idx)
                for step in range(9):
                    view.update(CYCLE_SEC / 8.0)
                    surf = view.draw()
                    self.assertEqual(surf.get_size(), (W, H))
                    if step == 0:
                        _assert_no_button_overlaps(self, view.buttons)

    def test_navigation_clicks_keyboard_and_close_callback(self):
        """校验鼠标切换标签/卡片/重播/返回，以及方向键/Tab/数字键/Space/Esc。"""
        closed: list[bool] = []
        view = AlmanacView(
            on_close=lambda: closed.append(True),
            initial_tab="enemies",
            initial_index=1,
        )
        self.assertEqual(view.tab, "enemies")
        self.assertEqual(view.index, 1)
        view.draw()
        _assert_no_button_overlaps(self, view.buttons)

        # 键盘切换卡片、重播、切页
        view.key(pg.K_DOWN)
        self.assertEqual(view.index, 2)
        view.key(pg.K_UP)
        self.assertEqual(view.index, 1)
        view.update(1.5)
        self.assertGreater(view._t, 1.0)
        view.key(pg.K_SPACE)
        self.assertEqual(view._t, 0.0)

        view.key(pg.K_TAB)
        self.assertEqual(view.tab, "towers")
        self.assertEqual(view.index, 0)
        view.key(pg.K_3)
        self.assertEqual(view.index, 2)

        # 点击标签、卡片、重播与返回按钮
        view.draw()
        btn_map = {act: area for area, act in view.buttons}
        self.assertIn("tab:enemies", btn_map)
        self.assertIn("pick:3", btn_map)
        self.assertIn("replay_anim", btn_map)
        self.assertIn("close", btn_map)

        view.mouse = btn_map["pick:3"].center
        view.click(1)
        self.assertEqual(view.index, 3)

        view.mouse = btn_map["tab:enemies"].center
        view.click(1)
        self.assertEqual(view.tab, "enemies")
        view.draw()
        btn_map = {act: area for area, act in view.buttons}
        view.mouse = btn_map["close"].center
        view.click(1)
        view.key(pg.K_ESCAPE)
        self.assertEqual(len(closed), 2)


if __name__ == "__main__":
    unittest.main()
