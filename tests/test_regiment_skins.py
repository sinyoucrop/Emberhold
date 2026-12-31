"""兵种主题皮肤像素回归测试（无窗口模式）。"""

import itertools
import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame as pg

from emberhold.regiments import (
    _BASE,
    _EXTRA_INKS,
    _GUARD_TRIMS,
    _RED_ACCENTS,
    _SHADE_VIOLETS,
    fighter,
)

KINDS = (0, 1, 2)
GAITS = (0, 1, 2, 3)
STRIDES = (0, 1)
VARIANTS = (0, 1, 2, 3)
FLAGS = (False, True)
ALL_ARGS = tuple(itertools.product(KINDS, GAITS, STRIDES, VARIANTS, FLAGS, FLAGS, FLAGS, FLAGS))
FLASH_INK = (255, 244, 218)


def _rgba_bytes(surface):
    return pg.image.tobytes(surface, "RGBA")


def _hex_rgb(value):
    return tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))


def _cell_colors(surface):
    colors = set()
    for y in range(0, 44, 2):
        for x in range(0, 44, 2):
            pixel = surface.get_at((x, y))
            if pixel.a:
                colors.add((pixel.r, pixel.g, pixel.b))
    return colors


def _face_top(kind, gait):
    """基础脸部区域的上边界（y 像素）：任何指挥官冠饰都必须位于其上方。"""
    bob = int(gait == 1)
    if kind == 0:
        return 2 * (9 + bob)
    if kind == 1:
        return 2 * (8 + bob)
    return 14


class RegimentSkinTests(unittest.TestCase):
    """覆盖全部组合渲染、尺寸、缓存、翻转、配色差异、冠饰与裂痕。"""

    @classmethod
    def setUpClass(cls):
        pg.init()

    def test_all_combinations_render_with_fixed_size_and_cache(self):
        """全部 1536 种组合无异常，均为 44x44 带透明通道，并命中 LRU 缓存。"""
        fighter.cache_clear()
        for args in ALL_ARGS:
            surface = fighter(*args)
            self.assertIsInstance(surface, pg.Surface)
            self.assertEqual(surface.get_size(), (44, 44))
            self.assertTrue(surface.get_flags() & pg.SRCALPHA)
            self.assertGreater(surface.get_bounding_rect().width, 0)

        fighter.cache_clear()
        key = (0, 2, 1, 1, False, False, True, False)
        first = fighter(*key)
        second = fighter(*key)
        self.assertIs(first, second)
        info = fighter.cache_info()
        self.assertEqual(info.maxsize, 512)
        self.assertEqual(info.hits, 1)
        self.assertEqual(info.misses, 1)

    def test_flip_matches_horizontal_mirror_for_all_combinations(self):
        """每个组合的翻转结果严格等于水平镜像，且原始朝向不是左右对称图。"""
        for args in ALL_ARGS:
            kind, gait, stride, variant, cracked, elite, flip, flash = args
            normal = fighter(kind, gait, stride, variant, cracked, elite, False, flash)
            flipped = fighter(kind, gait, stride, variant, cracked, elite, True, flash)
            mirrored = pg.transform.flip(normal, True, False)
            self.assertEqual(_rgba_bytes(flipped), _rgba_bytes(mirrored), args)
        for kind in KINDS:
            for variant in VARIANTS:
                normal = fighter(kind, 0, 1, variant, False, False, False, False)
                flipped = fighter(kind, 0, 1, variant, False, False, False, True)
                self.assertNotEqual(_rgba_bytes(normal), _rgba_bytes(flipped))

    def test_four_colorways_differ_in_pixels_and_silhouette(self):
        """同兵种四配色在 RGB 与透明轮廓上都真实不同，三兵种之间也彼此不同。"""
        for kind, gait, stride, cracked, elite in itertools.product(
            KINDS, GAITS, STRIDES, FLAGS, FLAGS
        ):
            images = [
                fighter(kind, gait, stride, variant, cracked, elite, False, False)
                for variant in VARIANTS
            ]
            for left, right in itertools.combinations(range(4), 2):
                first, second = images[left], images[right]
                rgb_diff = 0
                alpha_diff = 0
                for y in range(0, 44, 2):
                    for x in range(0, 44, 2):
                        a = first.get_at((x, y))
                        b = second.get_at((x, y))
                        if (a.r, a.g, a.b, a.a) != (b.r, b.g, b.b, b.a):
                            rgb_diff += 1
                        if (a.a > 0) != (b.a > 0):
                            alpha_diff += 1
                self.assertGreaterEqual(rgb_diff, 24, (kind, gait, left, right))
                self.assertGreaterEqual(alpha_diff, 4, (kind, gait, left, right))
        for gait, variant in itertools.product(GAITS, VARIANTS):
            rendered = [
                _rgba_bytes(fighter(kind, gait, 0, variant, False, False, False, False))
                for kind in KINDS
            ]
            self.assertEqual(len(set(rendered)), 3)

    def test_theme_motifs_and_colorways_are_present(self):
        """斥候骨面具/皮甲/双刀，重甲牛角/铁面/重盾/战旗，幽影紫袍/幽蓝/黑雾/骷髅面具均可见。"""
        expected = {
            0: (_BASE["W"], _EXTRA_INKS["I"], _EXTRA_INKS["F"], _EXTRA_INKS["n"]),
            1: (_BASE["M"], _BASE["Y"], _EXTRA_INKS["H"], _BASE["r"]),
            2: (
                _BASE["C"],
                _EXTRA_INKS["U"],
                _EXTRA_INKS["k"],
                _EXTRA_INKS["K"],
                _BASE["W"],
                _EXTRA_INKS["n"],
            ),
        }
        for kind, gait, variant, cracked, elite in itertools.product(
            KINDS, GAITS, VARIANTS, FLAGS, FLAGS
        ):
            surface = fighter(kind, gait, 0, variant, cracked, elite, False, False)
            colors = _cell_colors(surface)
            self.assertIn(_hex_rgb(_RED_ACCENTS[variant]), colors)
            for hex_color in expected[kind]:
                self.assertIn(_hex_rgb(hex_color), colors, (kind, variant, hex_color))
            if kind == 1:
                self.assertIn(_hex_rgb(_GUARD_TRIMS[variant]), colors)
            if kind == 2:
                self.assertIn(_hex_rgb(_SHADE_VIOLETS[variant]), colors)
                self.assertIn(_hex_rgb(_RED_ACCENTS[variant]), colors)

    def test_commander_crest_stays_above_face(self):
        """精英冠饰只出现在脸部上沿以上，不覆盖骨面具、骷髅面或铁面具。"""
        for kind, gait, stride, variant, cracked in itertools.product(
            KINDS, GAITS, STRIDES, VARIANTS, FLAGS
        ):
            base = fighter(kind, gait, stride, variant, cracked, False, False, False)
            elite = fighter(kind, gait, stride, variant, cracked, True, False, False)
            face_y = _face_top(kind, gait)
            changed_above = False
            for y in range(44):
                for x in range(44):
                    same = base.get_at((x, y)) == elite.get_at((x, y))
                    if y < face_y:
                        changed_above = changed_above or not same
                    else:
                        self.assertTrue(same, (kind, gait, variant, x, y))
            self.assertTrue(changed_above, (kind, gait, variant))

    def test_guard_cracks_are_clear_and_keep_silhouette(self):
        """重甲受损时盾面裂痕有 15 格亮色裂纹与暗缝，且不改变透明轮廓；其他兵种不受影响。"""
        crack_white = _hex_rgb(_BASE["W"])
        for variant, gait, stride, elite in itertools.product(VARIANTS, GAITS, STRIDES, FLAGS):
            normal = fighter(1, gait, stride, variant, False, elite, False, False)
            cracked = fighter(1, gait, stride, variant, True, elite, False, False)
            changed = 0
            bright = 0
            for y in range(0, 44, 2):
                for x in range(0, 44, 2):
                    a = normal.get_at((x, y))
                    b = cracked.get_at((x, y))
                    self.assertEqual(a.a, b.a)
                    if (a.r, a.g, a.b) != (b.r, b.g, b.b):
                        changed += 1
                        if (b.r, b.g, b.b) == crack_white and (a.r, a.g, a.b) != crack_white:
                            bright += 1
            self.assertGreaterEqual(changed, 36, (variant, gait))
            self.assertEqual(bright, 15, (variant, gait))
        for kind, variant in itertools.product((0, 2), VARIANTS):
            normal = fighter(kind, 0, 0, variant, False, False, False, False)
            cracked = fighter(kind, 0, 0, variant, True, False, False, False)
            self.assertEqual(_rgba_bytes(normal), _rgba_bytes(cracked))

    def test_hit_flash_is_single_solid_silhouette(self):
        """受击闪白仅保留原轮廓，所有不透明像素统一为 (255,244,218)，四配色轮廓不同。"""
        for kind, gait, stride, variant, cracked, elite, flip in itertools.product(
            KINDS, GAITS, STRIDES, VARIANTS, FLAGS, FLAGS, FLAGS
        ):
            normal = fighter(kind, gait, stride, variant, cracked, elite, flip, False)
            flashed = fighter(kind, gait, stride, variant, cracked, elite, flip, True)
            expected = pg.mask.from_surface(normal).to_surface(
                setcolor=(*FLASH_INK, 255), unsetcolor=(0, 0, 0, 0)
            )
            self.assertEqual(_rgba_bytes(flashed), _rgba_bytes(expected))
            if stride == 0 and not cracked and not elite and not flip:
                opaque = {
                    (pixel.r, pixel.g, pixel.b, pixel.a)
                    for y in range(44)
                    for x in range(44)
                    if (pixel := flashed.get_at((x, y))).a
                }
                self.assertEqual(opaque, {(*FLASH_INK, 255)})
        for kind in KINDS:
            silhouettes = {
                _rgba_bytes(fighter(kind, 0, 0, variant, False, False, False, True))
                for variant in VARIANTS
            }
            self.assertEqual(len(silhouettes), 4)


if __name__ == "__main__":
    unittest.main()
