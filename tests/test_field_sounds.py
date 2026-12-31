"""独立机械环境短音色的格式、长度、非静音、峰值与确定性测试。"""

import array
import math
import os
import sys
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

from emberhold.audio import DEFAULT_SAMPLE_RATE
from emberhold.field_sounds import CHANNELS, SAMPLE_KEYS, samples

EXPECTED_DURATIONS = {
    "wind": 0.82,
    "crow": 0.28,
    "lava": 0.78,
    "steam": 0.58,
    "spinup": 0.56,
    "casing": 0.20,
    "charge": 0.42,
    "falling": 0.32,
    "stomp": 0.30,
    "medal": 0.48,
    "cheer": 0.64,
    "alarm": 0.50,
}
SOFT_PEAK_LIMIT = 0.30


def _decode(pcm: bytes) -> list[int]:
    """按小端 16-bit 解码，返回有符号整数样本。"""
    values = array.array("h")
    values.frombytes(pcm)
    if sys.byteorder != "little":
        values.byteswap()
    return list(values)


class FieldSoundsTests(unittest.TestCase):
    """验证 samples() 的接口契约及 12 个短音色的可播放质量。"""

    @classmethod
    def setUpClass(cls):
        cls.bank = samples()

    def test_keys_exact_and_values_are_sample_dicts(self):
        """键集合与顺序固定，每个值都是与现有合成器兼容的样本字典。"""
        self.assertEqual(tuple(self.bank), SAMPLE_KEYS)
        self.assertEqual(
            SAMPLE_KEYS,
            (
                "wind",
                "crow",
                "lava",
                "steam",
                "spinup",
                "casing",
                "charge",
                "falling",
                "stomp",
                "medal",
                "cheer",
                "alarm",
            ),
        )
        for key, sample in self.bank.items():
            with self.subTest(key=key):
                self.assertIsInstance(sample, dict)
                self.assertEqual(set(sample), {"sample_rate", "channels", "pcm"})
                self.assertEqual(sample["sample_rate"], DEFAULT_SAMPLE_RATE)
                self.assertEqual(sample["sample_rate"], 22050)
                self.assertEqual(sample["channels"], CHANNELS)
                self.assertEqual(sample["channels"], 1)
                self.assertIsInstance(sample["pcm"], bytes)

    def test_pcm_format_is_16bit_little_endian_mono(self):
        """PCM 字节数为偶数，可按小端有符号 16-bit 解码且无溢出样本。"""
        for key, sample in self.bank.items():
            with self.subTest(key=key):
                pcm = sample["pcm"]
                self.assertGreater(len(pcm), 0)
                self.assertEqual(len(pcm) % 2, 0)
                frames = _decode(pcm)
                self.assertEqual(len(frames), len(pcm) // 2)
                self.assertGreaterEqual(min(frames), -32767)
                self.assertLessEqual(max(frames), 32767)
                self.assertNotIn(-32768, frames)

    def test_lengths_are_short_and_match_design(self):
        """每个音色长度与设计时长一致，整体保持在短音效范围内。"""
        self.assertEqual(set(EXPECTED_DURATIONS), set(SAMPLE_KEYS))
        for key, sample in self.bank.items():
            with self.subTest(key=key):
                frames = len(sample["pcm"]) // (2 * sample["channels"])
                duration = frames / sample["sample_rate"]
                self.assertLessEqual(duration, 0.90)
                self.assertGreaterEqual(duration, 0.10)
                self.assertAlmostEqual(duration, EXPECTED_DURATIONS[key], delta=0.01)

    def test_all_tones_are_audible_and_distinct(self):
        """全部音色非静音、能量可用且彼此不相同。"""
        rendered = {}
        for key, sample in self.bank.items():
            with self.subTest(key=key):
                frames = _decode(sample["pcm"])
                peak = max(abs(v) for v in frames) / 32767.0
                rms = math.sqrt(sum(v * v for v in frames) / len(frames)) / 32767.0
                self.assertGreater(peak, 0.02)
                self.assertGreater(rms, 0.004)
                rendered[key] = sample["pcm"]
        self.assertEqual(len(set(rendered.values())), len(SAMPLE_KEYS))

    def test_peaks_are_soft_and_unclipped(self):
        """峰值高于最低可闻阈值且远低于满幅，不触发硬削波。"""
        for key, sample in self.bank.items():
            with self.subTest(key=key):
                frames = _decode(sample["pcm"])
                peak = max(abs(v) for v in frames) / 32767.0
                self.assertGreater(peak, 0.02)
                self.assertLessEqual(peak, SOFT_PEAK_LIMIT)
                self.assertLess(peak, 0.88)
                self.assertLess(max(abs(v) for v in frames), 32767)

    def test_edges_are_smooth_to_avoid_clicks(self):
        """首尾样本从零起落，且相邻采样无异常大跳变，避免爆音。"""
        for key, sample in self.bank.items():
            with self.subTest(key=key):
                frames = _decode(sample["pcm"])
                self.assertLessEqual(abs(frames[0]), 1)
                self.assertLessEqual(abs(frames[-1]), 1)
                max_step = max(abs(a - b) for a, b in zip(frames, frames[1:])) / 32767.0
                self.assertLess(max_step, 0.15)

    def test_generation_is_deterministic_and_fresh(self):
        """重复调用逐字节一致，且每次返回独立的顶层与样本字典。"""
        again = samples()
        self.assertEqual(self.bank, again)
        self.assertIsNot(self.bank, again)
        for key in SAMPLE_KEYS:
            self.assertEqual(self.bank[key]["pcm"], again[key]["pcm"])
            self.assertIsNot(self.bank[key], again[key])
            self.assertIs(self.bank[key]["pcm"].__class__, bytes)


if __name__ == "__main__":
    unittest.main()
