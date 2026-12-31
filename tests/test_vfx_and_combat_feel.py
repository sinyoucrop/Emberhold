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
from emberhold.modifiers import NONE_MODIFIER
from emberhold.sandbox import SandboxView
from emberhold.simulation import Field, Frame
from emberhold.terrain import CLASSIC_MAP
from emberhold.ui_skin import clear_cache as clear_skin_cache
from emberhold.vfx import CombatVFX, _tinted_sprite, clear_vfx_cache, compute_detour_steps


class CombatVfxAndAudioTests(unittest.TestCase):
    def setUp(self):
        pg.font.init()
        self.addCleanup(pg.font.quit)
        font.cache_clear()
        label.cache_clear()
        clear_skin_cache()
        clear_vfx_cache()
        self.addCleanup(font.cache_clear)
        self.addCleanup(label.cache_clear)
        self.addCleanup(clear_skin_cache)
        self.addCleanup(clear_vfx_cache)

    def test_tower_appearance_tracks_history_and_retry(self):
        game = Game(classic=True, muted=True)
        for kind, cell in ((1, (6, 5)), (1, (6, 10)), (0, (12, 10))):
            game.tool = kind
            game.edit(cell)
        game.launch()
        game.action("skip")
        game.draw()
        first = game._tower_xp.copy()
        self.assertGreater(sum(first.values()), 0)
        game.action("return")
        game.launch()
        while game.mode == "play":
            game.update(0.05)
        game.draw()
        second = game._tower_xp.copy()
        self.assertGreater(sum(second.values()), sum(first.values()))
        game.action("retry")
        game.draw()
        self.assertEqual(first, game._tower_xp)
        game.launch()
        game.action("skip")
        game.draw()
        self.assertEqual(second, game._tower_xp)
        game.action("prev")
        game.draw()
        self.assertEqual(first, game._tower_xp)

    def test_combat_labels_keep_clear_of_north_gate_and_each_other(self):
        area = pg.Rect(21, 90, 706, 675)
        taken = [pg.Rect(304, 90, 32, 32)]
        for width, height in ((24, 16), (48, 20), (32, 38)):
            box = pg.Rect(304, 42, width, height)
            placed = CombatVFX.place_label(box, area, taken)
            self.assertIsNotNone(placed)
            self.assertTrue(area.contains(placed))
            self.assertEqual(placed.collidelist(taken[:-1]), -1)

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
        self.assertEqual(len(vfx.sprite_bursts), 0)
        self.assertEqual(len(vfx.shield_arcs), 0)
        self.assertEqual(len(vfx.afterimages), 0)
        self.assertEqual(len(vfx.emotes), 0)
        self.assertEqual(len(vfx.rally_links), 0)
        self.assertEqual(vfx.tower_recoil((4, 6)), 0.0)

    def test_vendored_cc0_sprites_load_and_tint(self):
        emotes = (
            "emote_question.png",
            "emote_dots1.png",
            "emote_dots2.png",
            "emote_dots3.png",
            "emote_idea.png",
            "emote_exclamation.png",
            "emote_exclamations.png",
            "emote_alert.png",
            "emote_swirl.png",
            "emote_star.png",
            "emote_faceAngry.png",
            "emote_bars.png",
        )
        vfx_files = (
            "explosion_00.png",
            "explosion_01.png",
            "explosion_02.png",
            "explosion_03.png",
            "explosion_04.png",
            "explosion_05.png",
            "flash_00.png",
            "flash_01.png",
            "spark_04.png",
            "spark_06.png",
            "star_07.png",
            "star_08.png",
            "smoke_04.png",
            "smoke_07.png",
            "scorch_01.png",
            "magic_05.png",
            "crosshair_lock.png",
            "muzzle_02.png",
            "twirl_02.png",
            "light_02.png",
        )
        for name in emotes:
            spr = _tinted_sprite("emotes", name, 24, None)
            self.assertIsNotNone(spr, f"missing emote sprite: {name}")
        for name in vfx_files:
            spr = _tinted_sprite("vfx", name, 48, "#ffd46b")
            self.assertIsNotNone(spr, f"missing vfx sprite: {name}")

    def test_smart_ai_cues_chain_blasts_and_wave_clear_fx(self):
        vfx = CombatVFX(seed=99)
        metrics = grid_metrics(CLASSIC_SPEC.size)
        board = {(4, 6): 0, (6, 8): 1, (8, 8): 2, (5, 3): 3}
        field = Field(board, terrain=CLASSIC_MAP, modifier=NONE_MODIFIER)
        gate = CLASSIC_SPEC.gates[0]
        alt_route = field.find_route(gate, 1.0)
        self.assertIsNotNone(alt_route)
        base_route = field.find_route(gate, 0.0)
        self.assertIsNotNone(base_route)

        # 编队：0 号等待队友（rally=1），1 号同组重甲赶来，2 号幽影穿路障，3 号绕路
        team = (
            (0, alt_route, 0, 1),
            (1, base_route, 0, 1),
            (2, ((4, 3), (5, 3), (6, 3)), 0, 0),
            (0, alt_route, 0, 0),
        )
        detours = compute_detour_steps(team, board, CLASSIC_MAP, NONE_MODIFIER)

        # 第 1 拍：等待冒 ? + 队友连线 + 幽影穿障残影 + 重甲护盾弧 + 幽影闪避迫击炮
        before = [
            (0, 0, alt_route[1], 18),
            (1, 1, base_route[0], 110),
            (2, 2, (5, 3), 26),
            (3, 0, alt_route[detours[3]] if 3 in detours else alt_route[1], 18),
        ]
        shots = [
            ((4, 6), 1, 7, False),  # 机枪打重甲 -> ShieldArc
            ((8, 8), 2, 15, False),  # 迫击炮打幽影未死 -> 闪避残影
            ((6, 8), 1, 31, False),  # 狙击打重甲 -> 准星 + 星芒
        ]
        f1 = Frame(
            before=before,
            shots=shots,
            after={},
            events=[],
            damage=0,
            before_steps={3: detours[3]} if 3 in detours else {},
            waiting=frozenset({0}),
        )
        vfx.on_tick(f1, board, team, metrics, CLASSIC_SPEC.core, detour_steps=detours)
        self.assertTrue(any("emote_question.png" in e.emote_names for e in vfx.emotes))
        self.assertGreaterEqual(len(vfx.rally_links), 1)
        self.assertGreaterEqual(len(vfx.shield_arcs), 1)
        self.assertGreaterEqual(len(vfx.afterimages), 2)
        self.assertTrue(any("crosshair_lock.png" in b.frames for b in vfx.sprite_bursts))
        self.assertTrue(any("star_07.png" in b.frames for b in vfx.sprite_bursts))
        if 3 in detours:
            self.assertTrue(any("emote_idea.png" in e.emote_names for e in vfx.emotes))

        # 第 2 拍：0 号继续等待 -> 动态 ... 气泡
        f2 = Frame(before=before, shots=[], after={}, events=[], damage=0, waiting=frozenset({0}))
        vfx.on_tick(f2, board, team, metrics, CLASSIC_SPEC.core)
        self.assertTrue(any("emote_dots1.png" in e.emote_names for e in vfx.emotes))

        # 第 3 拍：0 号释放冲锋 -> ! 气泡；双幽影被炸死合并为 "影破×2!"；重甲二段爆破；守波礼花
        before3 = [
            (0, 0, alt_route[2], 18),
            (1, 1, base_route[2], 20),
            (2, 2, (9, 8), 10),
            (4, 2, (9, 9), 10),
            (5, 0, (10, 8), 10),
        ]
        shots3 = [
            ((6, 8), 1, 31, True),  # 狙击击杀重甲 -> 二段爆炸
            ((8, 8), 2, 15, True),  # 迫击炮主命中幽影
            ((8, 8), 4, 10, True),  # 迫击炮溅射幽影 -> 合并影破×2! + 连锁二段爆
            ((8, 8), 5, 19, True),  # 第三溅射目标 -> 连锁爆球
        ]
        f3 = Frame(before=before3, shots=shots3, after={}, events=[], damage=0)
        vfx.on_tick(
            f3,
            board,
            team,
            metrics,
            CLASSIC_SPEC.core,
            is_final_wave_tick=True,
            wave_survived=True,
        )
        self.assertTrue(any("emote_exclamation.png" in e.emote_names for e in vfx.emotes))
        self.assertTrue(any(p.text == "影破×2!" for p in vfx.popups))
        self.assertTrue(any("star_08.png" in b.frames for b in vfx.sprite_bursts))
        # 验证同拍多个浮字不会完全重合
        if len(vfx.popups) >= 2:
            coords = [(round(p.x), round(p.y)) for p in vfx.popups]
            self.assertEqual(len(coords), len(set(coords)))

        # 推进并渲染全部图层，然后确保完全消散归零
        canvas = pg.Surface((W, H))
        for _ in range(10):
            vfx.update(0.03)
            vfx.draw_under_units(canvas)
            vfx.draw_over_units(canvas)
        for _ in range(45):
            vfx.update(0.05)
        self.assertEqual(len(vfx.sprite_bursts), 0)
        self.assertEqual(len(vfx.shield_arcs), 0)
        self.assertEqual(len(vfx.afterimages), 0)
        self.assertEqual(len(vfx.emotes), 0)
        self.assertEqual(len(vfx.rally_links), 0)
        self.assertEqual(len(vfx.popups), 0)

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

    def test_proactive_smart_cues_stride2_fixes_tactical_feed_and_all_difficulties(self):
        """验证步长2幽影跨步绕火/穿障、弱口多门错峰、护航连线、压核、战术播报流与全难度满强度。"""
        metrics = grid_metrics(CLASSIC_SPEC.size)
        # 北门附近布重防，南门几乎空防 -> 触发弱口检测 + 幽影跨路障
        board = {
            (2, 2): 0,
            (3, 2): 1,
            (4, 2): 2,
            (5, 3): 3,  # 路障位于幽影路径奇数步 index=1
        }
        field = Field(board, terrain=CLASSIC_MAP, modifier=NONE_MODIFIER)
        gate_n = CLASSIC_SPEC.gates[0]
        gate_s = CLASSIC_SPEC.gates[-1]
        shadow_path = ((4, 3), (5, 3), (6, 3), (7, 3), (8, 3))
        north_path = (gate_n, (1, 2), (2, 3), (3, 3), (12, 8), (13, 8), CLASSIC_SPEC.core)
        south_path = (gate_s, (1, 13), (2, 13), (3, 13), (11, 8), (12, 8), CLASSIC_SPEC.core)

        team = (
            (0, south_path, 0, 0),  # 0: 南门弱口斥候
            (1, north_path, 0, 0),  # 1: 北门重甲（形成多门夹击 + 移动护航）
            (2, shadow_path, 0, 0),  # 2: 幽影（第0步跳到第2步，跨过 index=1 路障与绕火点）
            (0, south_path, 2, 0),  # 3: 错峰延迟入场斥候
            (0, north_path, 0, 1),  # 4: 集结等待斥候 A
            (0, south_path, 0, 1),  # 5: 集结等待斥候 B（跨门双等待，验证仍生成连线）
        )
        detours = {2: 1}  # 幽影绕火拐点在奇数步 1

        for diff in ("novice", "standard", "hard", "extreme"):
            vfx = CombatVFX(seed=77)
            # Tick 0: 弱口 + 多门夹击 + 跨门双等待连线 + 幽影跨步绕火/穿障/疾驰残影 + 枪口火焰
            f0 = Frame(
                before=[
                    (0, 0, south_path[0], 18),
                    (1, 1, north_path[0], 110),
                    (2, 2, shadow_path[0], 26),
                    (4, 0, north_path[1], 18),
                    (5, 0, south_path[1], 18),
                ],
                shots=[((2, 2), 1, 7, False)],  # MG 打重甲 -> muzzle_02 + light_02 + 硬扛
                after={
                    0: (south_path[1], 18, 5),
                    1: (north_path[0], 103, 6),
                    2: (shadow_path[2], 26, 2),  # 步长 2 跨过 shadow_path[1] 路障与绕火点！
                    4: (north_path[1], 18, 5),
                    5: (south_path[1], 18, 5),
                },
                events=[],
                damage=0,
                before_steps={0: 0, 1: 0, 2: 0, 4: 1, 5: 1},
                waiting=frozenset({4, 5}),
            )
            vfx.on_tick(
                f0,
                board,
                team,
                metrics,
                CLASSIC_SPEC.core,
                detour_steps=detours,
                tick=0,
                field=field,
                gates=CLASSIC_SPEC.gates,
                gate_names=CLASSIC_SPEC.gate_names,
                difficulty=diff,
                ai_mode="basic" if diff == "novice" else "tactical",
            )
            self.assertTrue(
                any("emote_idea.png" in e.emote_names for e in vfx.emotes),
                f"{diff}: Shadow odd-step detour skipped",
            )
            self.assertTrue(
                any("twirl_02.png" in b.frames for b in vfx.sprite_bursts),
                f"{diff}: Shadow mid-step barricade phase twirl missing",
            )
            self.assertTrue(
                any("muzzle_02.png" in b.frames for b in vfx.sprite_bursts),
                f"{diff}: Directional muzzle_02 flare missing",
            )
            self.assertTrue(
                any("light_02.png" in b.frames for b in vfx.sprite_bursts),
                f"{diff}: Shield glint light_02 missing",
            )
            self.assertGreaterEqual(len(vfx.afterimages), 2, f"{diff}: speed + phase afterimages")
            self.assertGreaterEqual(len(vfx.rally_links), 2, f"{diff}: cross-gate + rally links")
            self.assertGreaterEqual(len(vfx.tactical_feed), 2, f"{diff}: tactical feed empty")

            # Tick 2: 错峰单位 3 首次现身 + 重甲与斥候近距离移动护航 + 逼近炉心压核
            vfx.update(0.385)
            f2 = Frame(
                before=[
                    (0, 0, south_path[4], 18),  # 接近炉心 (left=2)
                    (1, 1, (11, 7), 90),  # 重甲在斥候附近 1 格 -> 触发护航连线
                    (3, 0, south_path[0], 18),  # delay=2 首次入场 -> 错峰!
                ],
                shots=[],
                after={
                    0: (south_path[5], 18, 1),
                    1: ((11, 7), 90, 3),
                    3: (south_path[1], 18, 5),
                },
                events=[],
                damage=0,
                before_steps={0: 4, 3: 0},
            )
            vfx.on_tick(
                f2,
                board,
                team,
                metrics,
                CLASSIC_SPEC.core,
                detour_steps=detours,
                tick=2,
                field=field,
                gates=CLASSIC_SPEC.gates,
                gate_names=CLASSIC_SPEC.gate_names,
                difficulty=diff,
            )
            feed_msgs = [m for _, m, _ in vfx.tactical_feed]
            self.assertTrue(any("错峰" in m for m in feed_msgs), f"{diff}: missing stagger feed")
            self.assertTrue(any("压核" in m for m in feed_msgs), f"{diff}: missing near-core feed")
            self.assertTrue(any("护航" in m or "掩护" in m for m in feed_msgs), f"{diff}: escort")

            # 验证 push_tactical_call 3 拍内去重、超 3 拍放行与 6 条上限
            self.assertFalse(vfx.push_tactical_call(3, "错峰延迟入场，规避炮火溅射", "#ff9944"))
            self.assertTrue(vfx.push_tactical_call(6, "错峰延迟入场，规避炮火溅射", "#ff9944"))
            for i in range(10):
                vfx.push_tactical_call(10 + i * 4, f"测试播报{i}", "#4dd8ff")
            self.assertEqual(len(vfx.tactical_feed), 6)

            # 验证 ~1.6s 内干净衰减归零 + reset() 立即清空
            canvas = pg.Surface((W, H))
            vfx.draw_under_units(canvas)
            vfx.draw_over_units(canvas)
            for _ in range(32):
                vfx.update(0.05)
            self.assertEqual(len(vfx.emotes), 0)
            self.assertEqual(len(vfx.popups), 0)
            self.assertEqual(len(vfx.rally_links), 0)
            self.assertEqual(len(vfx.afterimages), 0)
            self.assertEqual(len(vfx.sprite_bursts), 0)

            vfx.reset()
            self.assertEqual(len(vfx.tactical_feed), 0)

    def test_vfx_overlap_guards_emotes_barks_and_shadow_multikill(self):
        """回归测试：同格叠站气泡去重、战术喊话高于白色气泡、双幽影击杀不重复弹双杀且高于扣血字。"""
        vfx = CombatVFX(seed=123)
        metrics = grid_metrics(CLASSIC_SPEC.size)
        sc = metrics.scale
        board = {(8, 8): 0, (8, 9): 0}
        cell_nc = (12, 8)  # 距离炉心 (14, 8) 仅 2 步
        # 5 名同格斥候同时触发压核 -> 仅保留 1 个 !! 气泡，且压核! 喊话高于该气泡顶部
        before_nc = [(i, 0, cell_nc, 18) for i in range(5)]
        f_nc = Frame(before=before_nc, shots=[], after={}, events=[], damage=0)
        vfx.on_tick(f_nc, board, (), metrics, CLASSIC_SPEC.core, tick=0)
        excl_bubbles = [e for e in vfx.emotes if "emote_exclamations.png" in e.emote_names]
        self.assertEqual(len(excl_bubbles), 1)
        bark_nc = next((p for p in vfx.popups if p.text == "压核!"), None)
        self.assertIsNotNone(bark_nc)
        self.assertTrue(bark_nc.is_bark)
        self.assertLessEqual(bark_nc.y, excl_bubbles[0].y - 36.0 * excl_bubbles[0].scale)

        # 双幽影同拍被机枪击杀 -> 仅弹 影破×2!（不额外叠弹 双杀!），且 y 高于 -22 扣血数字
        vfx.reset()
        kill_cell = (9, 8)
        from emberhold.art import center

        _, ky = center(kill_cell, metrics)
        before_sk = [(0, 2, kill_cell, 10), (1, 2, kill_cell, 10)]
        shots_sk = [((8, 8), 0, 22, True), ((8, 9), 1, 22, True)]
        f_sk = Frame(before=before_sk, shots=shots_sk, after={}, events=[], damage=0)
        vfx.on_tick(f_sk, board, (), metrics, CLASSIC_SPEC.core, tick=1)
        texts = [p.text for p in vfx.popups]
        self.assertIn("影破×2!", texts)
        self.assertNotIn("双杀!", texts)
        shadow_pop = next(p for p in vfx.popups if p.text == "影破×2!")
        self.assertLessEqual(shadow_pop.y, ky - 44.0 * sc)

        # 末拍虽存活但发生同拍炉心突破 -> 不应叠放胜利 emote_star.png
        vfx.reset()
        f_leak = Frame(
            before=[(0, 0, CLASSIC_SPEC.core, 10)],
            shots=[],
            after={},
            events=[(0, 3)],
            damage=3,
        )
        vfx.on_tick(
            f_leak,
            board,
            (),
            metrics,
            CLASSIC_SPEC.core,
            is_final_wave_tick=True,
            wave_survived=True,
            tick=5,
        )
        self.assertFalse(any("emote_star.png" in e.emote_names for e in vfx.emotes))

    def test_hail_of_bullets_casings_mortar_shrapnel_sniper_laser_and_kinetics(self):
        """验证 B1 机枪连射抛壳、B2 迫击炮红圈飞石、B3 狙击激光电离迹、B4 硝烟微震与 A3 击退扬尘。"""
        vfx = CombatVFX(seed=2027)
        metrics = grid_metrics(CLASSIC_SPEC.size)
        board = {(4, 6): 0, (6, 8): 1, (8, 8): 2}
        before = [
            (0, 0, (4, 8), 18),  # 被机枪扫射
            (1, 1, (6, 10), 90),  # 重甲被狙击破甲
            (2, 0, (9, 8), 10),  # 被迫击炮击杀
        ]
        shots = [
            ((4, 6), 0, 12, False),
            ((6, 8), 1, 31, False),
            ((8, 8), 2, 30, True),
        ]
        frame = Frame(before=before, shots=shots, after={}, events=[], damage=0)
        vfx.on_tick(frame, board, (), metrics, CLASSIC_SPEC.core, tick=1)

        # B1: 5 发错峰机枪曳光 + 4 枚旋转黄铜弹壳
        mg_beams = [b for b in vfx.beams if b.style == "mg"]
        self.assertEqual(len(mg_beams), 5)
        self.assertTrue(any(b.age < -0.20 for b in mg_beams))
        self.assertEqual(len(vfx.casings), 4)

        # B3: 狙击极短激光锁线 + 高能轨炮光束 + 电离烟迹 + 重甲重力碎片
        self.assertTrue(any(b.style == "laser" for b in vfx.beams))
        self.assertTrue(any(b.style == "sniper" for b in vfx.beams))
        self.assertTrue(any(d.layer == "over" and d.color == "#7de8ff" for d in vfx.dust))
        self.assertTrue(any(sp.shape == "chunk" and sp.gravity > 0.0 for sp in vfx.sparks))

        # A3: 受击击退偏移 + 行军扬尘接口
        vfx.update(0.03)
        self.assertNotEqual(vfx.unit_hit_offset(0), (0, 0))
        self.assertNotEqual(vfx.unit_hit_offset(1), (0, 0))
        under_before = sum(1 for d in vfx.dust if d.layer == "under")
        vfx.emit_march_dust(240.0, 260.0, scale=1.0, density=2)
        under_after = sum(1 for d in vfx.dust if d.layer == "under")
        self.assertGreaterEqual(under_after - under_before, 2)

        # B2 & 完整渲染：飞行期红圈靶心 + 落地余烬焦坑 + 重力飞石 + 弹壳落地弹跳
        canvas = pg.Surface((W, H))
        vfx.draw_under_units(canvas)
        vfx.draw_over_units(canvas)
        saw_bounced_casing = False
        for _ in range(14):
            vfx.update(0.03)
            vfx.draw_under_units(canvas)
            vfx.draw_over_units(canvas)
            if any(c.bounced for c in vfx.casings):
                saw_bounced_casing = True
        self.assertTrue(saw_bounced_casing)
        self.assertTrue(any(sc_m.glow for sc_m in vfx.scorches))

        # <= 1.6s 全部瞬态粒子/弹壳/扬尘/击退干净衰减归零
        for _ in range(32):
            vfx.update(0.05)
        self.assertEqual(len(vfx.beams), 0)
        self.assertEqual(len(vfx.casings), 0)
        self.assertEqual(len(vfx.dust), 0)
        self.assertEqual(len(vfx.sparks), 0)
        self.assertEqual(len(vfx.shells), 0)
        self.assertEqual(len(vfx.scorches), 0)
        self.assertEqual(vfx.unit_hit_offset(0), (0, 0))

        # reset() 立即清空全部新增池
        vfx.on_tick(frame, board, (), metrics, CLASSIC_SPEC.core, tick=2)
        vfx.emit_march_dust(200.0, 200.0, scale=1.0, density=3)
        vfx.reset()
        self.assertEqual(len(vfx.casings), 0)
        self.assertEqual(len(vfx.dust), 0)
        self.assertEqual(vfx.unit_hit_offset(0), (0, 0))


if __name__ == "__main__":
    unittest.main()
