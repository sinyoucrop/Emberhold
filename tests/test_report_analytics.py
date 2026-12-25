"""战报单塔统计面板与回放时间轴点击跳转回归测试（无窗口模式）。"""

import os
import unittest
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.analytics import build_wave_analytics, seek_tick_from_x
from emberhold.art import font, label
from emberhold.config import TOWERS
from emberhold.game import Game
from emberhold.stats import summarize_match
from scripts.balance import LAYOUTS


class ReportAnalyticsTests(unittest.TestCase):
    """覆盖单塔输出排行口径、时间轴标记与定位、以及复盘统计弹窗无窗口交互。"""

    def setUp(self):
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

    def _play_waves(self, spec: list[tuple[int, int, int]], count: int) -> Game:
        """按给定经典布防脚本无窗口推进指定波数（不落盘写战报）。"""
        g = Game(classic=True)
        queue = list(spec)
        with patch("emberhold.game.save"):
            for _ in range(count):
                if g.end:
                    break
                while queue and g.cash >= TOWERS[queue[0][0]].cost:
                    g.tool, x, y = queue.pop(0)
                    g.edit((x, y))
                g.launch()
                g.action("skip")
                if not g.end and len(g.history) < count:
                    g.action("return")
        return g

    def test_seek_tick_from_x_clamping_and_boundaries(self):
        """进度条坐标到逻辑拍的映射须在边缘、越界、单帧与非法宽度下保持安全。"""
        self.assertEqual(seek_tick_from_x(766, 766, 388, 20), 0)
        self.assertEqual(seek_tick_from_x(1154, 766, 388, 20), 19)
        self.assertEqual(seek_tick_from_x(500, 766, 388, 20), 0)
        self.assertEqual(seek_tick_from_x(2000, 766, 388, 20), 19)
        mid = seek_tick_from_x(766 + 194, 766, 388, 21)
        self.assertEqual(mid, 10)
        self.assertEqual(seek_tick_from_x(900, 766, 388, 1), 0)
        self.assertEqual(seek_tick_from_x(900, 766, 0, 20), 0)

    def test_build_wave_analytics_matches_stats_and_ranks_towers(self):
        """单塔排行、标称伤害占比、时间轴事件标记须与 stats.py 严格一致。"""
        g = self._play_waves(LAYOUTS["路障"], 4)
        self.assertEqual(len(g.history), 4)
        expected_match = summarize_match(g.history)

        analytics = build_wave_analytics(g.history, 3)
        self.assertEqual(analytics.match_summary, expected_match)
        self.assertEqual(analytics.wave_summary, expected_match.waves[3])

        # 排序须单调非增（伤害优先），路障保留在列表末尾且标称伤害为 0。
        damages = [row.stat.damage for row in analytics.ranked_towers]
        self.assertEqual(damages, sorted(damages, reverse=True))
        self.assertEqual(analytics.ranked_towers[-1].stat.tower_id, 3)
        self.assertEqual(analytics.ranked_towers[-1].stat.damage, 0)
        if analytics.total_tower_damage > 0:
            self.assertAlmostEqual(sum(row.damage_share for row in analytics.ranked_towers), 1.0)
            self.assertAlmostEqual(analytics.ranked_towers[0].bar_ratio, 1.0)

        # 时间轴标记中的击杀与突破伤害之和须与该波总计一致。
        self.assertEqual(
            sum(m.kills for m in analytics.timeline_markers),
            analytics.wave_summary.kills,
        )
        # 非法索引抛出 ValueError。
        with self.assertRaises(ValueError):
            build_wave_analytics(g.history, -1)
        with self.assertRaises(ValueError):
            build_wave_analytics(g.history, len(g.history))
        with self.assertRaises(ValueError):
            build_wave_analytics(g.history, True)

    def test_timeline_click_seek_and_stats_modal_interaction(self):
        """校验回放进度条点击跳转、Tab 与按钮开关统计弹窗、弹窗内切波及零副作用。"""
        g = self._play_waves(LAYOUTS["双狙"], 4)
        locked = (g.hp, g.cash, len(g.history))

        # 战报界面点击“统计 Tab”按钮打开弹窗，并可在弹窗内切波。
        g.draw()
        stats_btns = [r for r, k in g.buttons if k == "stats"]
        self.assertEqual(len(stats_btns), 1)
        g.mouse = stats_btns[0].center
        g.click(1)
        self.assertEqual(g.modal, "stats")
        g.draw()

        start_index = g.index
        g.key(pg.K_LEFT)
        self.assertEqual(g.index, start_index - 1)
        g.draw()
        g.key(pg.K_RIGHT)
        self.assertEqual(g.index, start_index)
        g.key(pg.K_TAB)
        self.assertEqual(g.modal, "")

        # 按 Tab 键再次打开并按 Esc 关闭。
        g.key(pg.K_TAB)
        self.assertEqual(g.modal, "stats")
        g.key(pg.K_ESCAPE)
        self.assertEqual(g.modal, "")

        # 进入回放模式并点击进度条左/中/右端跳转逻辑拍。
        g.action("replay")
        g.draw()
        self.assertIsNotNone(g.timeline_rect)
        total_frames = len(g.battle.result.frames)
        self.assertGreater(total_frames, 2)

        bar = g.timeline_rect
        g.mouse = (bar.x + bar.width // 2, bar.centery)
        g.draw()
        g.click(1)
        self.assertTrue(g.paused)
        self.assertEqual(
            int(g.frame), seek_tick_from_x(bar.x + bar.width // 2, bar.x, bar.width, total_frames)
        )

        g.mouse = (bar.right - 1, bar.centery)
        g.click(1)
        self.assertEqual(int(g.frame), total_frames - 1)

        g.mouse = (bar.x, bar.centery)
        g.click(1)
        self.assertEqual(int(g.frame), 0)

        # 全程不得篡改对局生命、金币与历史长度。
        self.assertEqual((g.hp, g.cash, len(g.history)), locked)

        # 空地无塔对局也能正常渲染统计弹窗。
        empty_game = self._play_waves(LAYOUTS["空地"], 1)
        empty_game.action("stats")
        self.assertEqual(empty_game.modal, "stats")
        empty_game.draw()


if __name__ == "__main__":
    unittest.main()
