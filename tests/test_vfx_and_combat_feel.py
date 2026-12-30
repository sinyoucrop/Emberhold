"""战场视觉冲击特效（vfx.py）、升级音效（audio.py）与战斗回放集成的无窗口单元测试。"""

import os
import unittest
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.art import H, W, font, grid_metrics, label
from emberhold.audio import SOUND_EVENTS, synthesize_pcm
from emberhold.config import CLASSIC_SPEC
from emberhold.game import Game
from emberhold.sandbox import SandboxView
from emberhold.simulation import Frame
from emberhold.ui_skin import clear_cache as clear_skin_cache
from emberhold.vfx import CombatVFX


class CombatVfxAndAudioTests(unittest.TestCase):
    def setUp(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        font.cache_clear()
        label.cache_clear()
        clear_skin_cache()
        self.addCleanup(font.cache_clear)
        self.addCleanup(label.cache_clear)
        self.addCleanup(clear_skin_cache)

    def test_new_combat_audio_events_valid_pcm(self):
        for ev in (
            "shot_mg",
            "shot_sniper",
            "shot_mortar",
            "leak",
            "kill",
            "kill_shadow",
            "kill_multi",
            "armor_hit",
            "pierce_hit",
        ):
            self.assertIn(ev, SOUND_EVENTS)
            pcm = synthesize_pcm(ev, sample_rate=22050, channels=1)
            self.assertGreater(len(pcm), 0)
            self.assertEqual(len(pcm) % 2, 0)

    def test_vfx_weapons_mortar_blast_shadow_kill_and_core_leak_lifecycle(self):
        vfx = CombatVFX(seed=42)
        metrics = grid_metrics(CLASSIC_SPEC.size)
        board = {(4, 6): 0, (6, 8): 1, (8, 8): 2}
        # 构造涵盖机枪/狙击破重甲/迫击炮双杀/幽影击杀/炉心突破的一拍
        before = [
            (0, 0, (4, 8), 18),  # 斥候（被机枪命中）
            (1, 1, (6, 10), 90),  # 重甲（被狙击破甲命中）
            (2, 2, (9, 8), 10),  # 幽影（被迫击炮击杀）
            (3, 0, (9, 9), 10),  # 斥候（被迫击炮溅射击杀 -> 双杀）
            (4, 0, (14, 8), 10),  # 突破炉心
        ]
        shots = [
            ((4, 6), 0, 12, False),
            ((6, 8), 1, 22, False),
            ((8, 8), 2, 30, True),
            ((8, 8), 3, 19, True),
        ]
        events = [(4, 3)]
        frame = Frame(before=before, shots=shots, after={}, events=events, damage=3)

        vfx.on_tick(frame, board, (), metrics, CLASSIC_SPEC.core)

        # 验证三类武器后坐力、瞄准角、枪口闪光与炮弹/光束
        self.assertIsNotNone(vfx.tower_aim((4, 6)))
        self.assertIsNotNone(vfx.tower_aim((6, 8)))
        self.assertIsNotNone(vfx.tower_aim((8, 8)))
        self.assertGreater(vfx.tower_flash((4, 6)), 0.0)
        self.assertGreater(vfx.tower_flash((6, 8)), 0.0)
        self.assertEqual(len(vfx.shells), 1)
        self.assertGreaterEqual(len(vfx.beams), 3)  # MG 双发曳光 + Sniper 轨光束
        self.assertGreater(vfx.unit_flash_strength(0), 0.0)
        self.assertGreater(vfx.unit_flash_strength(2), 0.0)
        # 验证炉心突破红边警报与强震屏 + 幽影击杀/双杀警示浮字
        self.assertTrue(any("核心" in p.text for p in vfx.popups))
        self.assertTrue(any("影破" in p.text for p in vfx.popups))
        self.assertTrue(any("双杀" in p.text for p in vfx.popups))

        canvas = pg.Surface((W, H))
        # 推进经过迫击炮落点引爆 (0.14s) 并渲染全套图层
        for _ in range(12):
            vfx.update(0.03)
            vfx.draw_under_units(canvas)
            vfx.draw_over_units(canvas)
            vfx.draw_screen_overlay(canvas)
        self.assertGreater(len(vfx.scorches), 0)

        # 充分推进后所有瞬态粒子平滑消散归零
        for _ in range(40):
            vfx.update(0.05)
        self.assertEqual(len(vfx.beams), 0)
        self.assertEqual(len(vfx.shells), 0)
        self.assertEqual(len(vfx.rings), 0)
        self.assertEqual(len(vfx.sparks), 0)
        self.assertEqual(len(vfx.popups), 0)
        self.assertEqual(vfx.shake_offset(), (0, 0))

        # reset() 立即清空
        vfx.on_tick(frame, board, (), metrics, CLASSIC_SPEC.core)
        vfx.reset()
        self.assertEqual(len(vfx.beams), 0)
        self.assertEqual(len(vfx.shells), 0)
        self.assertEqual(vfx.tower_recoil((4, 6)), 0.0)

    def test_game_and_sandbox_playback_vfx_integration(self):
        g = Game(classic=True, muted=True)
        g.tool = 0
        g.edit((8, 8))
        g.tool = 2
        g.edit((10, 6))
        g.launch()
        self.assertEqual(g.mode, "play")
        with patch.object(g.audio, "play", return_value=True):
            for _ in range(25):
                g.update(0.06)
                surf = g.draw()
                self.assertEqual(surf.get_size(), (W, H))
                if g.mode != "play":
                    break

        sb = SandboxView(map_key="pass", wave=2)
        sb.action("sample")
        sb.run_comparison()
        sb.action("play")
        for _ in range(15):
            sb.update(0.06)
            surf = sb.draw()
            self.assertEqual(surf.get_size(), (W, H))
        sb.action("stop")
        self.assertEqual(len(sb.vfx.beams), 0)


if __name__ == "__main__":
    unittest.main()
