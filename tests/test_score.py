"""无窗口测试 emberhold.score：签名、确定性原创分层合成、八场景鼓组淡入切换、静音、
非阻塞与关闭、以及与已有 SoundBank 共存。不依赖 game.py、不打开窗口、不访问用户数据。
"""

import array
import inspect
import math
import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame as pg

from emberhold import audio as audio_mod
from emberhold import score as score_mod
from emberhold.score import SCENES, Score


class ScoreSynthesisTests(unittest.TestCase):
    """纯合成与谱面测试：无需初始化混音器，覆盖原创性、分层与确定性。"""

    def test_public_interface_signature_and_scene_names(self):
        """Score 必须无参构造，update(scene, volume, dt) 与 close() 签名符合约定。"""
        self.assertEqual(list(inspect.signature(Score).parameters), [])
        self.assertEqual(
            list(inspect.signature(Score.update).parameters), ["self", "scene", "volume", "dt"]
        )
        self.assertEqual(list(inspect.signature(Score.close).parameters), ["self"])
        self.assertEqual(
            SCENES,
            ("title", "prep", "plan", "battle", "final", "danger", "win", "loss"),
        )

    def test_original_scores_are_layered_and_different_per_mood(self):
        """谱面由多音色旋律、和声与多套鼓组组成；乐句完整落在循环内且各情绪互不相同。"""
        self.assertEqual(set(score_mod._MELODY_SPECS), {"calm", "battle", "win", "loss"})
        self.assertEqual(set(score_mod._DRUM_SPECS), {"calm", "battle", "war", "win", "loss"})
        self.assertEqual(
            set(score_mod._SOUND_KEYS),
            {"pad"}
            | {f"melody_{name}" for name in ("calm", "battle", "win", "loss")}
            | {f"drums_{name}" for name in ("calm", "battle", "war", "win", "loss")},
        )
        for name, spec in score_mod._MELODY_SPECS.items():
            with self.subTest(melody=name):
                beats = spec["beats"]
                voices = set()
                total_notes = 0
                for voice, notes in spec["events"]:
                    voices.add(voice)
                    total_notes += len(notes)
                    for start, midi, dur, amp in notes:
                        self.assertTrue(0.0 <= start < beats)
                        self.assertGreater(dur, 0.0)
                        self.assertLessEqual(start + dur, beats + 1e-9)
                        self.assertIn(midi, range(36, 97))
                        self.assertTrue(0.0 < amp <= 0.8)
                self.assertIn("flute", voices)
                self.assertIn("lute", voices)
                self.assertGreaterEqual(total_notes, 8)
        self.assertEqual(set(score_mod._TONE_VOICES), {"flute", "lute", "bell", "pad"})
        self.assertIn("bell", {voice for voice, _ in score_mod._MELODY_SPECS["win"]["events"]})
        self.assertGreaterEqual(len(score_mod._PAD_CHORDS), 4)
        for name, spec in score_mod._DRUM_SPECS.items():
            with self.subTest(drums=name):
                self.assertGreaterEqual(len(spec["hits"]), 2)
                for beat, kind, amp in spec["hits"]:
                    self.assertTrue(0.0 <= beat < spec["beats"])
                    self.assertIn(kind, {"frame", "tabor", "shaker"})
                    self.assertTrue(0.0 < amp <= 1.0)
        # 鼓组至少包含 frame/tabor/shaker 三种打击音色，且不同情绪的鼓组谱不同。
        hit_patterns = {
            name: tuple((beat, kind) for beat, kind, _ in spec["hits"])
            for name, spec in score_mod._DRUM_SPECS.items()
        }
        self.assertEqual(len(set(hit_patterns.values())), len(hit_patterns))
        drum_kinds = {
            kind for spec in score_mod._DRUM_SPECS.values() for _, kind, _ in spec["hits"]
        }
        self.assertEqual(drum_kinds, {"frame", "tabor", "shaker"})

    def test_synthesized_loops_are_deterministic_non_silent_and_gentle(self):
        """所有循环非空、确定、温和不削波；不同旋律与鼓组内容互不相同。"""
        buffers = {}
        for key in score_mod._SOUND_KEYS:
            with self.subTest(key=key):
                buf = score_mod._synthesize_loop(key, 22050)
                buffers[key] = buf
                self.assertGreater(len(buf), 22050)
                self.assertTrue(all(math.isfinite(v) for v in buf))
                peak = max(abs(v) for v in buf)
                rms = math.sqrt(sum(v * v for v in buf) / len(buf))
                active = sum(1 for v in buf if abs(v) > 1e-3) / len(buf)
                self.assertGreater(active, 0.05)
                self.assertLessEqual(peak, 0.9)
                self.assertGreater(rms, 0.005)
                self.assertLess(rms, 0.3)
        melodies = [buffers[f"melody_{name}"] for name in ("calm", "battle", "win", "loss")]
        for i in range(len(melodies)):
            for j in range(i + 1, len(melodies)):
                self.assertNotEqual(melodies[i], melodies[j])
        drums = [buffers[f"drums_{name}"] for name in ("calm", "battle", "war", "win", "loss")]
        for i in range(len(drums)):
            for j in range(i + 1, len(drums)):
                self.assertNotEqual(drums[i], drums[j])
        # 同一份谱面重复合成逐样本一致，不依赖随机数或外部音频素材。
        self.assertEqual(score_mod._synthesize_loop("melody_win", 22050), buffers["melody_win"])
        self.assertEqual(score_mod._synthesize_loop("drums_war", 22050), buffers["drums_war"])
        self.assertEqual(score_mod._synthesize_loop("pad", 22050), buffers["pad"])

    def test_pcm_layout_matches_mixer_format_and_is_not_hard_clipped(self):
        """PCM 字节流与采样率/声道数匹配，立体声为单声道两倍，且不存在硬削波。"""
        mono = score_mod._synthesize_pcm("melody_battle", 22050, 1)
        left = score_mod._synthesize_pcm("melody_battle", 22050, 2)
        right = score_mod._synthesize_pcm("melody_battle", 22050, 2)
        frames = len(score_mod._synthesize_loop("melody_battle", 22050))
        self.assertEqual(len(mono), frames * 2)
        self.assertEqual(len(left), frames * 4)
        self.assertEqual(left, right)
        samples = array.array("h")
        samples.frombytes(left)
        if sys.byteorder == "big":
            samples.byteswap()
        self.assertLess(max(abs(v) for v in samples), 32767)
        self.assertGreater(max(abs(v) for v in samples), 1000)
        # 缓存按 (层, 采样率, 声道数) 复用同一份不可变字节流。
        self.assertIs(
            score_mod._cached_pcm("pad", 22050, 2), score_mod._cached_pcm("pad", 22050, 2)
        )

    def test_scene_mix_covers_eight_scenes_and_switches_drum_groups(self):
        """八个场景均有合法混音目标，鼓组随场景在 calm/battle/war/win/loss 间切换。"""
        expected_drums = {
            "title": "calm",
            "prep": "calm",
            "plan": "calm",
            "battle": "battle",
            "final": "war",
            "danger": "war",
            "win": "win",
            "loss": "loss",
        }
        expected_melody = {
            "title": "calm",
            "prep": "calm",
            "plan": "calm",
            "battle": "battle",
            "final": "battle",
            "danger": "battle",
            "win": "win",
            "loss": "loss",
        }
        self.assertEqual(set(score_mod._SCENE_MIX), set(SCENES))
        for scene in SCENES:
            with self.subTest(scene=scene):
                pad, melody_variant, melody_gain, drum_variant, drum_gain = score_mod._SCENE_MIX[
                    scene
                ]
                self.assertTrue(0.0 < pad <= 1.0)
                self.assertTrue(0.0 < melody_gain <= 1.0)
                self.assertTrue(0.0 < drum_gain <= 1.0)
                self.assertEqual(melody_variant, expected_melody[scene])
                self.assertEqual(drum_variant, expected_drums[scene])
                self.assertIn(melody_variant, score_mod._MELODY_SPECS)
                self.assertIn(drum_variant, score_mod._DRUM_SPECS)
        self.assertEqual(
            {drum for _, _, _, drum, _ in score_mod._SCENE_MIX.values()},
            {"calm", "battle", "war", "win", "loss"},
        )


class _ScoreTestCase(unittest.TestCase):
    """混音器集成测试基类：强制无窗口 dummy 驱动并在结束时清理混音器。"""

    def setUp(self):
        self._env = patch.dict(os.environ, {"SDL_AUDIODRIVER": "dummy", "SDL_VIDEODRIVER": "dummy"})
        self._env.start()
        self.addCleanup(self._env.stop)
        pg.mixer.quit()
        self.addCleanup(self._cleanup_audio)
        self._scores = []

    def _cleanup_audio(self):
        for score in self._scores:
            try:
                score.close()
            except Exception:
                pass
            worker = getattr(score, "_worker_thread", None)
            if worker is not None and worker.is_alive():
                worker.join(timeout=3.0)
        pg.mixer.quit()

    @staticmethod
    def _slow_pcm(key, sample_rate, channels):
        """模拟慢速合成：每次取缓冲耗时 0.1 秒并返回 1 秒静音 PCM。"""
        time.sleep(0.1)
        return b"\x00\x00" * (sample_rate * channels)

    def _join_worker(self, score, timeout=25.0):
        worker = getattr(score, "_worker_thread", None)
        if worker is not None:
            worker.join(timeout)
            self.assertFalse(worker.is_alive(), "后台合成超时")

    def _join_quietly(self, score):
        worker = getattr(score, "_worker_thread", None)
        if worker is not None and worker.is_alive():
            worker.join(timeout=3.0)

    def make_score(self, wait=True):
        score = Score()
        self._scores.append(score)
        if wait:
            self._join_worker(score)
            self.assertTrue(score.ready, f"Score 未就绪: {score.error}")
        return score

    def settle(self, score, scene, volume=0.8, frames=260, dt=0.03):
        for _ in range(frames):
            score.update(scene, volume, dt)


class ScorePlaybackTests(_ScoreTestCase):
    """使用 dummy 混音器验证每帧播放、淡入淡出、静音、降级与关闭行为。"""

    def test_constructor_update_and_close_do_not_block_on_synthesis(self):
        """构造与 update 不等待合成；后台线程完成前调用 update 安全且返回迅速。"""
        with patch.object(score_mod, "_cached_pcm", side_effect=self._slow_pcm) as slow:
            start = time.perf_counter()
            score = Score()
            self._scores.append(score)
            self.addCleanup(self._join_quietly, score)
            self.assertLess(time.perf_counter() - start, 0.35)
            self.assertFalse(score.ready)
            self.assertTrue(score._worker_thread.daemon)
            start = time.perf_counter()
            for scene in SCENES:
                score.update(scene, 0.8, 0.016)
            self.assertLess(time.perf_counter() - start, 0.1)
            self.assertFalse(score.ready)
            self.assertEqual(score.active_layers(), ())
            self._join_worker(score, timeout=15.0)
            self.assertTrue(score.ready, score.error)
            self.assertGreater(slow.call_count, 0)
            self.settle(score, "battle", frames=60)
            start = time.perf_counter()
            for index in range(300):
                score.update(SCENES[index % len(SCENES)], 0.4 + (index % 5) * 0.1, 0.016)
            self.assertLess(time.perf_counter() - start, 0.25)
            start = time.perf_counter()
            score.close()
            self.assertLess(time.perf_counter() - start, 0.3)

    def test_all_eight_scenes_start_pad_melody_and_matching_drums(self):
        """八种场景逐一稳定后都同时播放铺底、对应情绪旋律与对应鼓组，且旧层已退出。"""
        score = self.make_score()
        for scene in SCENES:
            with self.subTest(scene=scene):
                self.settle(score, scene)
                pad, melody_variant, melody_gain, drum_variant, drum_gain = score_mod._SCENE_MIX[
                    scene
                ]
                levels = score.layer_levels()
                self.assertAlmostEqual(levels["pad"], pad, delta=0.02)
                self.assertAlmostEqual(levels[f"melody:{melody_variant}"], melody_gain, delta=0.02)
                self.assertAlmostEqual(levels[f"drums:{drum_variant}"], drum_gain, delta=0.02)
                self.assertEqual(
                    set(score.active_layers()),
                    {"pad", f"melody:{melody_variant}", f"drums:{drum_variant}"},
                )
                channels = [
                    slot.channel_index for slot in score._slots.values() if slot.channel is not None
                ]
                self.assertEqual(len(channels), 3)
                self.assertEqual(len(set(channels)), 3)
                total_channels = pg.mixer.get_num_channels()
                channel_base = total_channels - score_mod.RESERVED_CHANNELS
                self.assertTrue(all(channel_base <= index < total_channels for index in channels))
                for key in score.active_layers():
                    self.assertTrue(score._slots[key].channel.get_busy())
        self.assertEqual(score.scene, "loss")

    def test_drums_fade_in_and_crossfade_when_scene_changes(self):
        """场景切换时旧鼓组单调淡出、新鼓组从 0 淡入，同组过渡最多两条通道。"""
        score = self.make_score()
        self.settle(score, "title")
        before = score.layer_levels()
        self.assertAlmostEqual(before["drums:calm"], 0.30, delta=0.02)
        self.assertEqual(before["drums:battle"], 0.0)
        score.update("battle", 0.8, 0.04)
        mid = score.layer_levels()
        self.assertGreater(mid["drums:battle"], 0.0)
        self.assertLess(mid["drums:battle"], 0.70)
        self.assertGreater(mid["drums:calm"], 0.0)
        self.assertLess(mid["drums:calm"], before["drums:calm"])
        self.assertIn("drums:calm", score.active_layers())
        self.assertIn("drums:battle", score.active_layers())
        self.assertLessEqual(sum(1 for key in score.active_layers() if key.startswith("drums:")), 2)
        last_calm = mid["drums:calm"]
        last_battle = mid["drums:battle"]
        for _ in range(12):
            score.update("battle", 0.8, 0.04)
            current = score.layer_levels()
            self.assertLess(current["drums:calm"], last_calm)
            self.assertGreater(current["drums:battle"], last_battle)
            last_calm = current["drums:calm"]
            last_battle = current["drums:battle"]
        self.settle(score, "battle")
        final = score.layer_levels()
        self.assertAlmostEqual(final["drums:battle"], 0.70, delta=0.02)
        self.assertLess(final["drums:calm"], 0.002)
        self.assertNotIn("drums:calm", score.active_layers())
        self.assertIn("drums:battle", score.active_layers())
        self.settle(score, "win")
        self.assertIn("drums:win", score.active_layers())
        self.assertNotIn("drums:battle", score.active_layers())
        self.settle(score, "loss")
        self.assertIn("drums:loss", score.active_layers())
        self.assertNotIn("drums:win", score.active_layers())

    def test_volume_clamp_mute_resume_and_invalid_values(self):
        """音量 0 立即静音并暂停通道，恢复后继续；越界音量钳制，非法音量保持原值。"""
        score = self.make_score()
        self.settle(score, "battle", volume=0.8)
        self.assertFalse(score.silent)
        self.assertFalse(score._paused)
        for key in score.active_layers():
            self.assertGreater(score._slots[key].applied, 0.0)
        score.update("battle", 0.0, 0.016)
        self.assertEqual(score.volume, 0.0)
        self.assertTrue(score.silent)
        self.assertTrue(score._paused)
        for slot in score._slots.values():
            if slot.channel is not None:
                self.assertEqual(slot.applied, 0.0)
        score.update("battle", 0.0, 0.5)
        self.assertTrue(score.silent)
        self.assertTrue(score._paused)
        score.update("battle", 0.5, 0.016)
        self.assertFalse(score.silent)
        self.assertFalse(score._paused)
        self.assertEqual(score.volume, 0.5)
        for key in score.active_layers():
            slot = score._slots[key]
            self.assertAlmostEqual(slot.applied, 0.5 * slot.gain, delta=0.002)
            self.assertGreater(slot.applied, 0.0)
        score.update("battle", 3.5, 0.016)
        self.assertEqual(score.volume, 1.0)
        score.update("battle", -2.0, 0.016)
        self.assertEqual(score.volume, 0.0)
        score.update("battle", 0.25, 0.016)
        for invalid in (float("nan"), float("inf"), "bad", None):
            score.update("battle", invalid, 0.016)
            self.assertEqual(score.volume, 0.25)
        self.assertFalse(score.silent)

    def test_invalid_scene_and_dt_keep_mix_stable_and_large_dt_does_not_overshoot(self):
        """未知场景/非法 dt 不改变混音状态；正 dt 平滑趋近目标且不越界。"""
        score = self.make_score()
        self.settle(score, "title")
        state = score.layer_levels()
        score.update("no-such-scene", 0.8, 0.0)
        self.assertEqual(score.scene, "title")
        self.assertEqual(score.layer_levels(), state)
        score.update("battle", 0.8, 0.0)
        self.assertEqual(score.layer_levels(), state)
        for bad_dt in (-0.5, float("nan"), float("inf"), "bad", None):
            score.update("title", 0.8, bad_dt)
            self.assertEqual(score.layer_levels(), state)
        score.update("title", 0.8, 0.0)
        self.assertEqual(score.scene, "title")
        score.update("win", 0.8, 10.0)
        levels = score.layer_levels()
        for slot in score._slots.values():
            self.assertGreaterEqual(slot.gain, 0.0)
            self.assertLessEqual(slot.gain, 1.0)
        self.assertAlmostEqual(levels["pad"], 0.42, delta=0.01)
        self.assertAlmostEqual(levels["melody:win"], 0.78, delta=0.01)
        self.assertAlmostEqual(levels["drums:win"], 0.62, delta=0.01)
        self.assertLess(levels["drums:calm"], 0.002)
        self.assertLess(levels["melody:calm"], 0.002)

    @staticmethod
    def _cycle_scenes(score):
        """连续 400 帧轮换全部场景和主音量，行为与耗时测试共用同一负载。"""
        for index in range(400):
            score.update(SCENES[index % len(SCENES)], 0.6 + (index % 4) * 0.1, 0.016)

    def test_scene_switches_are_nonblocking_on_mixer_channels(self):
        """使用 SDL dummy 驱动的真实混音通道，计时不包含合成和模拟对象的创建与记录。"""
        score = self.make_score()
        self.settle(score, "battle")
        self.assertIn("melody:battle", score.active_layers())

        start = time.perf_counter()
        self._cycle_scenes(score)
        self.assertLess(time.perf_counter() - start, 0.25)

        # 防止退化为无声模式或跳过更新时，空跑也能满足耗时要求。
        self.assertFalse(score.silent, score.error)
        self.assertEqual(score.scene, "loss")
        self.assertIn("melody:loss", score.active_layers())
        self.assertTrue(score._slots["melody:loss"].channel.get_busy())

    def test_channel_volumes_pan_mute_and_close_are_scoped(self):
        """用假通道观测每帧音量/声像写入、暂停恢复与关闭只作用于自有通道。"""
        channels = {}

        def make_channel(index):
            channel = MagicMock(name=f"channel-{index}")
            channels[index] = channel
            return channel

        with (
            patch.object(score_mod.pg.mixer, "get_init", return_value=(22050, -16, 2)),
            patch.object(score_mod.pg.mixer, "get_num_channels", return_value=16),
            patch.object(score_mod.pg.mixer, "set_reserved") as set_reserved,
            patch.object(score_mod.pg.mixer, "init") as init_mock,
            patch.object(score_mod.pg.mixer, "Sound") as sound_cls,
            patch.object(score_mod.pg.mixer, "Channel", side_effect=make_channel),
            patch.object(score_mod.pg.mixer, "quit") as quit_mock,
        ):
            score = self.make_score()
            self.assertTrue(score.ready, score.error)
            set_reserved.assert_not_called()
            init_mock.assert_not_called()
            self.assertEqual(sound_cls.call_count, len(score_mod._SOUND_KEYS))
            for sound_call in sound_cls.call_args_list:
                raw = sound_call.kwargs["buffer"]
                self.assertIsInstance(raw, bytes)
                self.assertGreater(len(raw), 0)
                self.assertEqual(len(raw) % 4, 0)
            self.settle(score, "battle")
            self.assertEqual(set(channels), {10, 11, 12})
            self._cycle_scenes(score)
            self.settle(score, "battle")
            levels = score.layer_levels()
            for key in ("pad", "melody:battle", "drums:battle"):
                slot = score._slots[key]
                channel = channels[slot.channel_index]
                nonzero = [
                    volume_call
                    for volume_call in channel.set_volume.call_args_list
                    if volume_call.args != (0.0, 0.0)
                ]
                self.assertTrue(nonzero)
                left, right = nonzero[-1].args
                self.assertAlmostEqual(left, slot.applied * slot.left, delta=0.002)
                self.assertAlmostEqual(right, slot.applied * slot.right, delta=0.002)
                self.assertAlmostEqual(slot.applied, 0.8 * levels[key], delta=0.003)
                self.assertGreater(left, 0.0)
            pad_channel = channels[score._slots["pad"].channel_index]
            melody_channel = channels[score._slots["melody:battle"].channel_index]
            drum_channel = channels[score._slots["drums:battle"].channel_index]
            pad_left, pad_right = pad_channel.set_volume.call_args_list[-1].args
            self.assertAlmostEqual(pad_left, pad_right, places=4)
            melody_left, melody_right = melody_channel.set_volume.call_args_list[-1].args
            self.assertGreater(melody_left, melody_right)
            drum_left, drum_right = drum_channel.set_volume.call_args_list[-1].args
            self.assertGreater(drum_right, drum_left)
            score.update("battle", 0.0, 0.016)
            self.assertTrue(pad_channel.pause.called)
            self.assertTrue(melody_channel.pause.called)
            self.assertTrue(drum_channel.pause.called)
            self.assertEqual(pad_channel.set_volume.call_args_list[-1].args, (0.0, 0.0))
            score.update("battle", 0.6, 0.016)
            self.assertTrue(pad_channel.unpause.called)
            self.assertTrue(melody_channel.unpause.called)
            self.assertGreater(pad_channel.set_volume.call_args_list[-1].args[0], 0.0)
            owned = set(channels)
            play_counts = {index: channels[index].play.call_count for index in owned}
            score.close()
            for channel in channels.values():
                self.assertTrue(channel.stop.called)
            self.assertEqual(score.active_layers(), ())
            quit_mock.assert_not_called()
            self.settle(score, "battle", frames=5)
            self.assertEqual(score.active_layers(), ())
            self.assertEqual(set(channels), owned)
            self.assertEqual(
                {index: channels[index].play.call_count for index in owned}, play_counts
            )

    def test_silent_fallback_when_mixer_unavailable_or_format_unsupported(self):
        """混音器初始化失败或格式不支持时静默降级：update/close 均不抛异常且无通道占用。"""
        cases = (
            ("init_error", None, pg.error("no audio device")),
            ("init_returns_none", None, None),
            ("unsupported_format", (22050, -8, 2), None),
        )
        for label, fmt, init_error in cases:
            with self.subTest(case=label):
                pg.mixer.quit()

                def fake_init(**kwargs):
                    if init_error is not None:
                        raise init_error
                    return None

                with (
                    patch.object(score_mod.pg.mixer, "get_init", return_value=fmt),
                    patch.object(score_mod.pg.mixer, "init", side_effect=fake_init) as init_mock,
                ):
                    score = self.make_score(wait=False)
                    self._join_worker(score)
                    self.assertFalse(score.ready)
                    self.assertTrue(score.silent)
                    self.assertTrue(score.error)
                    start = time.perf_counter()
                    for scene in SCENES:
                        for volume in (0.0, 0.4, 1.0):
                            score.update(scene, volume, 0.016)
                    self.assertLess(time.perf_counter() - start, 0.1)
                    self.assertEqual(score.active_layers(), ())
                    self.assertEqual(set(score.layer_levels().values()), {0.0})
                    self.assertLessEqual(init_mock.call_count, 1)
                    score.close()
                    score.close()
                    self.assertTrue(score.silent)
                    score.update("battle", 0.8, 0.016)
                    self.assertEqual(score.active_layers(), ())

    def test_close_stops_owned_channels_is_idempotent_and_keeps_mixer(self):
        """close 释放自有通道与引用、可重复调用、快速返回，并保持全局混音器不退出。"""
        score = self.make_score()
        self.settle(score, "battle")
        active = score.active_layers()
        self.assertTrue(active)
        channels = [score._slots[key].channel for key in active]
        self.assertTrue(all(channel.get_busy() for channel in channels))
        init_before = pg.mixer.get_init()
        start = time.perf_counter()
        score.close()
        self.assertLess(time.perf_counter() - start, 0.3)
        self.assertEqual(score.active_layers(), ())
        self.assertTrue(score.silent)
        self.assertFalse(score.ready)
        self.assertTrue(all(not channel.get_busy() for channel in channels))
        self.assertEqual(pg.mixer.get_init(), init_before)
        self.assertEqual(score._sounds, {})
        score.close()
        for scene in SCENES:
            score.update(scene, 0.8, 0.1)
        self.assertEqual(score.active_layers(), ())
        self.assertTrue(score.silent)
        with patch.object(score_mod, "_cached_pcm", side_effect=self._slow_pcm):
            fresh = Score()
            self._scores.append(fresh)
            start = time.perf_counter()
            fresh.close()
            self.assertLess(time.perf_counter() - start, 0.5)
            fresh.update("title", 0.8, 0.016)
            self.assertFalse(fresh.ready)
            self.assertTrue(fresh.silent)
            self.assertTrue(fresh._worker_thread.daemon)
            self._join_quietly(fresh)
        self.assertEqual(pg.mixer.get_init(), init_before)


class ScoreSoundBankCoexistenceTests(_ScoreTestCase):
    """验证 Score 不干扰已有 SoundBank（初始化顺序、属性、播放与全局混音器）。"""

    def test_does_not_affect_existing_soundbank(self):
        """SoundBank 先建或后建都能继续播放；Score 不改其音量/静音/enabled，也不退出混音器。"""
        with patch.object(audio_mod, "_is_dummy_driver", return_value=False):
            # 顺序一：SoundBank 先初始化单声道混音器。
            bank = audio_mod.SoundBank(muted=False, volume=0.7)
            self.assertTrue(bank.enabled)
            self.assertEqual(pg.mixer.get_init(), (22050, -16, 1))
            self.assertTrue(bank.play("build"))
            init_before = pg.mixer.get_init()
            score = self.make_score()
            self.assertTrue(score.ready, score.error)
            self.settle(score, "battle", volume=0.35)
            self.assertEqual(pg.mixer.get_init(), init_before)
            self.assertTrue(bank.enabled)
            self.assertEqual((bank.muted, bank.volume), (False, 0.7))
            self.assertTrue(bank.play("leak"))
            self.assertTrue(bank.play("victory"))
            own_channels = [
                slot.channel_index for slot in score._slots.values() if slot.channel is not None
            ]
            self.assertTrue(own_channels)
            total_channels = pg.mixer.get_num_channels()
            channel_base = total_channels - score_mod.RESERVED_CHANNELS
            self.assertTrue(all(channel_base <= index < total_channels for index in own_channels))
            score.close()
            self.assertEqual(pg.mixer.get_init(), init_before)
            self.assertTrue(bank.enabled)
            self.assertTrue(bank.play("build"))
            self.assertEqual((bank.muted, bank.volume), (False, 0.7))
            pg.mixer.quit()

            # 顺序二：Score 先初始化混音器，SoundBank 之后仍可正常创建与播放。
            score2 = self.make_score()
            self.settle(score2, "win", volume=0.8)
            init_after_score = pg.mixer.get_init()
            self.assertIsNotNone(init_after_score)
            bank2 = audio_mod.SoundBank(muted=False, volume=0.6)
            self.assertTrue(bank2.enabled)
            self.assertEqual((bank2.muted, bank2.volume), (False, 0.6))
            self.assertTrue(bank2.play("build"))
            self.assertTrue(bank2.play("click"))
            bank2.set_volume(0.2)
            self.assertEqual(score2.volume, 0.8)
            self.assertFalse(score2.silent)
            self.assertTrue(score2.active_layers())
            score2.close()
            self.assertEqual(pg.mixer.get_init(), init_after_score)
            self.assertTrue(bank2.enabled)
            self.assertTrue(bank2.play("leak"))
            self.assertEqual(bank2.volume, 0.2)


if __name__ == "__main__":
    unittest.main()
