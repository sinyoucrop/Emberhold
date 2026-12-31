"""余烬要塞主菜单天际线机械细节（skyline）的无头单元测试。

只依赖 pygame 与 emberhold.skyline：使用记录调用的轻量假画布检查确定性、
时间变化、坐标对齐与画面边界，并用真实 Surface 验证安全区与无全屏闪烁。
"""

import inspect
import os
import pathlib
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame as pg

from emberhold import skyline as sk

BASE_W = 1280
BASE_H = 800
TEXT_RECT = pg.Rect(30, 40, 543, 190)
MENU_RECT = pg.Rect(789, 40, 436, 577)
GROUND_Y = 611
RESOLUTIONS = ((640, 400), (1280, 800), (1600, 1000), (1920, 1200))
EVENT_TIMES = (0.2, 1.2, 3.05, 6.12, 6.16, 6.5, 8.2, 10.15)
SAMPLE_TIMES = tuple(float(k) for k in range(0, 241, 8)) + EVENT_TIMES


class FakeSurface:
    """仅实现 get_width / get_height / blit / fill 的轻量假画布。"""

    def __init__(self, width=BASE_W, height=BASE_H):
        self.width = width
        self.height = height
        self.blits = []
        self.fills = []

    def get_width(self):
        return self.width

    def get_height(self):
        return self.height

    def blit(self, surf, dest, *args, **kwargs):
        x, y = int(dest[0]), int(dest[1])
        self.blits.append((surf, (x, y)))
        return pg.Rect(x, y, surf.get_width(), surf.get_height())

    def fill(self, color, rect=None, *args, **kwargs):
        self.fills.append((tuple(color), tuple(int(v) for v in rect)))


def record(seconds, px=0.0, width=BASE_W, height=BASE_H):
    fake = FakeSurface(width, height)
    ret = sk.draw_skyline(fake, seconds, px)
    return fake, ret


def signature(fake, full=False):
    blits = []
    for surf, dest in fake.blits:
        if full:
            blits.append((surf.get_size(), dest, pg.image.tobytes(surf, "RGBA")))
        else:
            blits.append((surf.get_size(), dest))
    return blits, list(fake.fills)


def opaque_bounds(surf, min_alpha=1):
    rect = surf.get_bounding_rect(min_alpha=min_alpha)
    if rect.width <= 0 or rect.height <= 0:
        return None
    return (rect.left, rect.top, rect.right - 1, rect.bottom - 1)


def max_alpha(surf):
    w, h = surf.get_size()
    return max(surf.get_at((x, y)).a for y in range(h) for x in range(w))


def rgb_bytes(surf):
    return pg.image.tobytes(surf, "RGB")


def region_is_black(buf, width, rect):
    for y in range(rect.top, rect.bottom):
        start = (y * width + rect.left) * 3
        end = (y * width + rect.right) * 3
        if any(buf[start:end]):
            return False
    return True


def scaled_ui_rects(width, height):
    sx = width / BASE_W
    sy = height / BASE_H
    text = pg.Rect(
        round(30 * sx),
        round(40 * sy),
        round(543 * sx),
        round(190 * sy),
    )
    menu = pg.Rect(
        round(789 * sx),
        round(40 * sy),
        round(436 * sx),
        round(577 * sy),
    )
    return text, menu


class TestPublicContract(unittest.TestCase):
    def test_signature_and_minimal_protocol(self):
        sig = inspect.signature(sk.draw_skyline)
        self.assertEqual(list(sig.parameters), ["s", "seconds", "px"])
        self.assertIn(sig.return_annotation, (None, "None"))
        fake, ret = record(1.0)
        self.assertIsNone(ret)
        self.assertGreater(len(fake.blits) + len(fake.fills), 0)

    def test_invalid_targets_are_safe(self):
        self.assertIsNone(sk.draw_skyline(None, 1.0, 0.0))
        self.assertIsNone(sk.draw_skyline(object(), 1.0, 0.0))
        for size in ((0, 0), (0, 400), (400, 0)):
            empty = FakeSurface(*size)
            self.assertIsNone(sk.draw_skyline(empty, 1.0, 0.0))
            self.assertEqual(empty.blits, [])
            self.assertEqual(empty.fills, [])

    def test_imports_stay_clean_and_read_only(self):
        src = pathlib.Path(sk.__file__).read_text(encoding="utf-8")
        for banned in ("emberhold.game", "from .game", "import game", "saves", "random"):
            self.assertNotIn(banned, src)
        import_lines = [
            line.strip()
            for line in src.splitlines()
            if line.startswith("import ") or line.startswith("from ")
        ]
        self.assertEqual(
            import_lines,
            [
                "from __future__ import annotations",
                "import math",
                "from functools import lru_cache",
                "from typing import NamedTuple",
                "import pygame as pg",
            ],
        )


class TestDeterminismAndTimeVariation(unittest.TestCase):
    def test_same_inputs_produce_identical_draw_calls(self):
        for seconds, px in ((0.0, 0.0), (3.05, 4.0), (6.12, -7.0), (6.5, 0.0), (17.8, 2.0)):
            first = signature(record(seconds, px)[0], full=True)
            second = signature(record(seconds, px)[0], full=True)
            self.assertEqual(first, second, f"t={seconds} px={px} 应完全确定")

    def test_bad_numeric_inputs_fall_back_deterministically(self):
        base = signature(record(0.0, 0.0)[0], full=True)
        for bad in (float("nan"), float("inf"), -float("inf"), None, "not-a-number"):
            fake, _ = record(bad, bad)
            self.assertEqual(signature(fake, full=True), base)

    def test_exactly_periodic_every_240_seconds(self):
        for seconds in (0.0, 0.2, 3.05, 6.12, 6.5, 23.999):
            base = signature(record(seconds, 0.0)[0], full=True)
            self.assertEqual(signature(record(seconds + 240.0, 0.0)[0], full=True), base)
            self.assertEqual(signature(record(seconds + 2400.0, 0.0)[0], full=True), base)
        self.assertEqual(
            signature(record(240.0, 0.0)[0], full=True),
            signature(record(0.0, 0.0)[0], full=True),
        )

    def test_watchtower_sweep_changes_over_time(self):
        frames = {sk._watchtower_frame(k * 0.05) for k in range(480)}
        self.assertGreaterEqual(len(frames), 20)
        angles = [sk._watchtower_angle_deg(f) for f in sorted(frames)]
        self.assertGreaterEqual(min(angles), 160.0)
        self.assertLessEqual(max(angles), 204.0)
        textures = {
            pg.image.tobytes(sk._tower_beam(1, f)[0], "RGBA") for f in range(sk._TOWER_FRAMES)
        }
        self.assertEqual(len(textures), sk._TOWER_FRAMES, "24 档扫光应各有不同像素")
        self.assertNotEqual(
            signature(record(0.0)[0]), signature(record(1.0)[0]), "扫光应随时间转动"
        )

    def test_steam_is_intermittent_and_rises(self):
        self.assertTrue(sk._steam_puffs(0.1))
        self.assertTrue(sk._steam_puffs(1.2))
        self.assertFalse(sk._steam_puffs(3.0))
        self.assertFalse(sk._steam_puffs(7.9))
        seen_heights = set()
        visible = 0
        for k in range(160):
            puffs = sk._steam_puffs(k * 0.05)
            if puffs:
                visible += 1
                seen_heights.add(round(puffs[0].dy, 2))
                self.assertLessEqual(len(puffs), len(sk._STEAM_DELAYS))
                for puff in puffs:
                    self.assertIn(puff.level, (0, 1, 2))
                    self.assertIn(puff.variant, (0, 1))
        self.assertGreater(visible / 160.0, 0.2)
        self.assertLess(visible / 160.0, 0.45, "蒸汽应间歇而非常驻")
        self.assertGreater(len(seen_heights), 8)
        fake, _ = record(1.2)
        self.assertTrue(any(s.get_size() == (16, 11) for s, _ in fake.blits))

    def test_enemy_only_appears_occasionally_and_animates(self):
        self.assertIsNone(sk._enemy_state(0.0))
        self.assertIsNone(sk._enemy_state(sk._ENEMY_START - 0.01))
        enter = sk._enemy_state(sk._ENEMY_START + 0.2)
        self.assertIsNotNone(enter)
        self.assertIsNotNone(sk._enemy_state(6.5))
        self.assertEqual(sk._enemy_state(6.5).x, sk._ENEMY_PEEK_X)
        self.assertEqual(sk._enemy_state(6.5).frame, 2)
        self.assertIsNone(sk._enemy_state(sk._ENEMY_END))
        frames = set()
        visible = 0
        for k in range(600):
            state = sk._enemy_state(k * 0.05)
            if state is None:
                continue
            visible += 1
            frames.add(state.frame)
            self.assertGreaterEqual(state.x, sk._ENEMY_HIDE_X)
            self.assertLessEqual(state.x, sk._ENEMY_PEEK_X)
        self.assertEqual(frames, {0, 1, 2})
        self.assertLess(visible / 600.0, 0.25, "敌人应偶现而非长期驻留")
        self.assertGreater(visible, 50)
        off, _ = record(0.0)
        on, _ = record(6.5)
        self.assertFalse(any(s.get_size() == (8, 11) for s, _ in off.blits))
        self.assertEqual(sum(1 for s, _ in on.blits if s.get_size() == (8, 11)), 1)

    def test_lightning_is_brief_rare_and_has_levels(self):
        self.assertEqual(sk._lightning_level(0.0), 0)
        self.assertEqual(sk._lightning_level(sk._LIGHTNING_OFFSET + 0.02), 2)
        self.assertEqual(sk._lightning_level(sk._LIGHTNING_OFFSET + 0.06), 1)
        self.assertEqual(sk._lightning_level(sk._LIGHTNING_OFFSET + 0.10), 2)
        self.assertEqual(sk._lightning_level(sk._LIGHTNING_OFFSET + sk._LIGHTNING_END), 0)
        seen = set()
        total = 3200
        for k in range(total):
            seen.add(sk._lightning_level(k * 0.005))
        self.assertEqual(seen, {0, 1, 2})
        nonzero = sum(1 for k in range(total) if sk._lightning_level(k * 0.005) > 0)
        self.assertLess(nonzero / total, 0.03, "闪电应偶发")
        self.assertGreater(nonzero, 0)
        distinct = {pg.image.tobytes(sk._lightning_sprite(1, level), "RGBA") for level in (1, 2)}
        self.assertEqual(len(distinct), 2)
        fake, _ = record(sk._LIGHTNING_OFFSET + 0.02)
        sizes = [s.get_size() for s, _ in fake.blits]
        self.assertIn((24, 106), sizes)
        self.assertIn((40, 40), sizes)

    def test_hammer_strike_is_short_and_animates(self):
        self.assertEqual(sk._hammer_particles(0.0), ())
        self.assertTrue(sk._hammer_particles(sk._HAMMER_OFFSET + 0.05))
        self.assertEqual(sk._hammer_particles(sk._HAMMER_OFFSET + sk._HAMMER_DURATION), ())
        self.assertTrue(sk._hammer_glint_visible(sk._HAMMER_OFFSET))
        self.assertFalse(sk._hammer_glint_visible(sk._HAMMER_OFFSET + 0.10))
        visible = 0
        seen_positions = set()
        for k in range(500):
            sparks = sk._hammer_particles(k * 0.01)
            if sparks:
                visible += 1
                self.assertLessEqual(len(sparks), 7)
                for spark in sparks:
                    seen_positions.add((round(spark.dx, 2), round(spark.dy, 2)))
                    self.assertIn(spark.color, (0, 1, 2))
        self.assertGreater(visible, 20)
        self.assertLess(visible / 500.0, 0.10, "敲击火星应短促")
        self.assertGreater(len(seen_positions), 20)
        fake, _ = record(sk._HAMMER_OFFSET + 0.05)
        colors = [c for c, _ in fake.fills]
        self.assertGreater(len(colors), 0)
        for color in colors:
            self.assertIn(color, sk._HAMMER_COLORS)

    def test_draw_calls_vary_across_time(self):
        unique = set()
        for k in range(48):
            blits, fills = signature(record(k * 0.5)[0])
            unique.add((tuple(blits), tuple(fills)))
        self.assertGreater(len(unique), 12, "连续时间里绘制结果应变化")


class TestAlignmentAndBounds(unittest.TestCase):
    def test_anchors_sit_on_expected_buildings(self):
        bastion_a = pg.Rect(63, 323, 259, 325)
        core_keep = pg.Rect(310, 370, 273, 280)
        gate_tower = pg.Rect(561, 454, 222, 208)
        self.assertTrue(bastion_a.collidepoint(*sk._TOWER_PIVOT))
        self.assertTrue(core_keep.collidepoint(*sk._STEAM_ORIGIN))
        self.assertTrue(core_keep.collidepoint(*sk._ANVIL))
        self.assertTrue(gate_tower.collidepoint(sk._ENEMY_PEEK_X, GROUND_Y))
        self.assertEqual(sk._WALL_GROUND_Y, float(GROUND_Y))
        self.assertGreaterEqual(sk._TOWER_PIVOT[1], bastion_a.top)
        self.assertGreaterEqual(sk._ENEMY_HIDE_X, gate_tower.left)
        self.assertGreaterEqual(sk._LIGHTNING_ORIGIN[0], 700)
        self.assertLessEqual(sk._LIGHTNING_ORIGIN[0], 760)
        self.assertLess(sk._LIGHTNING_ORIGIN[1], 424)

    def test_enemy_feet_align_to_walkway_at_all_resolutions(self):
        for width, height in RESOLUTIONS:
            ps = max(1, round(min(width / BASE_W, height / BASE_H)))
            fake, _ = record(6.5, 0.0, width, height)
            found = [(s, d) for s, d in fake.blits if s.get_size() == (8 * ps, 11 * ps)]
            self.assertEqual(len(found), 1, f"{width}x{height}")
            surf, (x, y) = found[0]
            bounds = opaque_bounds(surf)
            self.assertIsNotNone(bounds)
            self.assertEqual(y + bounds[3], round(GROUND_Y * height / BASE_H))
            self.assertGreaterEqual(x, 0)
            self.assertLessEqual(x + surf.get_width(), width)

    def test_parallax_moves_building_effects_and_far_lightning_together(self):
        zero, _ = record(1.0, 0.0)
        moved, _ = record(1.0, 4.0)
        dx = -4
        self.assertEqual(len(zero.blits), len(moved.blits))
        for (s0, (x0, y0)), (s1, (x1, y1)) in zip(zero.blits, moved.blits):
            self.assertEqual(s0.get_size(), s1.get_size())
            self.assertEqual((x1, y1), (x0 + dx, y0))

        zl, _ = record(6.12, 0.0)
        ml, _ = record(6.12, 6.0)
        dx_far = -round(6.0 * 0.35)
        for (s0, (x0, y0)), (s1, (x1, y1)) in zip(zl.blits, ml.blits):
            if s0.get_size() in ((24, 106), (40, 40)):
                self.assertEqual((x1, y1), (x0 + dx_far, y0))
            else:
                self.assertEqual((x1, y1), (x0 - 6, y0))

    def test_enemy_stays_left_of_menu_under_parallax(self):
        for px in (-12.0, -6.0, 0.0, 6.0, 12.0):
            fake, _ = record(6.5, px)
            enemies = [(s, d) for s, d in fake.blits if s.get_size() == (8, 11)]
            self.assertEqual(len(enemies), 1)
            surf, (x, y) = enemies[0]
            self.assertLess(x + surf.get_width(), MENU_RECT.left)
            self.assertEqual(y + surf.get_height() - 1, GROUND_Y)

    def test_every_draw_call_stays_inside_canvas_and_avoids_ui(self):
        for width, height in RESOLUTIONS:
            text_rect, menu_rect = scaled_ui_rects(width, height)
            for px in (-12.0, -6.0, 0.0, 6.0, 12.0):
                for seconds in SAMPLE_TIMES:
                    fake, _ = record(seconds, px, width, height)
                    tag = f"{width}x{height} t={seconds} px={px}"
                    for surf, (x, y) in fake.blits:
                        sw, sh = surf.get_size()
                        self.assertGreaterEqual(x, 0, tag)
                        self.assertGreaterEqual(y, 0, tag)
                        self.assertLessEqual(x + sw, width, tag)
                        self.assertLessEqual(y + sh, height, tag)
                        r = pg.Rect(x, y, sw, sh)
                        self.assertFalse(r.colliderect(text_rect), f"{tag} 遮挡标题文案 {r}")
                        self.assertFalse(r.colliderect(menu_rect), f"{tag} 遮挡菜单 {r}")
                        self.assertLessEqual(
                            sw * sh, width * height * 0.05, f"{tag} 单次 blit 过大"
                        )
                    for color, (x, y, rw, rh) in fake.fills:
                        self.assertGreater(rw, 0, tag)
                        self.assertGreater(rh, 0, tag)
                        self.assertGreaterEqual(x, 0, tag)
                        self.assertGreaterEqual(y, 0, tag)
                        self.assertLessEqual(x + rw, width, tag)
                        self.assertLessEqual(y + rh, height, tag)
                        r = pg.Rect(x, y, rw, rh)
                        self.assertFalse(r.colliderect(text_rect), f"{tag} fill 遮挡文案 {r}")
                        self.assertFalse(r.colliderect(menu_rect), f"{tag} fill 遮挡菜单 {r}")
                        self.assertIn(color, sk._HAMMER_COLORS)

    def test_no_single_draw_call_covers_large_area(self):
        for seconds in EVENT_TIMES:
            fake, _ = record(seconds)
            total_area = 0
            for surf, _ in fake.blits:
                sw, sh = surf.get_size()
                self.assertLessEqual(sw * sh, BASE_W * BASE_H * 0.01)
                total_area += sw * sh
            for _c, (_x, _y, rw, rh) in fake.fills:
                total_area += rw * rh
            self.assertLess(total_area, BASE_W * BASE_H * 0.03, f"t={seconds} 覆盖面积过大")

    def test_real_surface_keeps_text_and_menu_black(self):
        for seconds in EVENT_TIMES:
            surf = pg.Surface((BASE_W, BASE_H))
            surf.fill((0, 0, 0))
            self.assertIsNone(sk.draw_skyline(surf, seconds, 0.0))
            buf = rgb_bytes(surf)
            self.assertTrue(region_is_black(buf, BASE_W, TEXT_RECT), f"t={seconds} 文案区被绘制")
            self.assertTrue(region_is_black(buf, BASE_W, MENU_RECT), f"t={seconds} 菜单区被绘制")
            self.assertTrue(any(buf), f"t={seconds} 应绘制局部细节")

    def test_low_alpha_sprites_and_no_fullscreen_flash(self):
        for frame in range(sk._TOWER_FRAMES):
            beam, _pivot = sk._tower_beam(1, frame)
            self.assertLessEqual(max_alpha(beam), 32)
        for level in range(3):
            for variant in (0, 1):
                self.assertLessEqual(max_alpha(sk._steam_puff(1, level, variant)), 70)
        self.assertLessEqual(max_alpha(sk._lightning_sprite(1, 2)), 140)
        self.assertLessEqual(max_alpha(sk._strike_glint(1)), 160)
        self.assertLessEqual(max_alpha(sk._tower_lens(1, True)), 190)
        self.assertLessEqual(max_alpha(sk._glow(40, (154, 144, 170), 38)), 38)
        for level in (1, 2):
            self.assertLessEqual(max_alpha(sk._lightning_sprite(1, level)), 140)

        # 闪电峰值帧对比静默帧：变化像素仅限局部、平均亮度变化极小，绝无全屏闪烁。
        quiet = pg.Surface((BASE_W, BASE_H))
        quiet.fill((0, 0, 0))
        sk.draw_skyline(quiet, sk._LIGHTNING_OFFSET - 0.02, 0.0)
        flash = pg.Surface((BASE_W, BASE_H))
        flash.fill((0, 0, 0))
        sk.draw_skyline(flash, sk._LIGHTNING_OFFSET + 0.02, 0.0)
        quiet_bytes = rgb_bytes(quiet)
        flash_bytes = rgb_bytes(flash)
        changed_channels = 0
        changed_pixels = 0
        total_delta = 0
        max_delta = 0
        pixels = BASE_W * BASE_H
        for i in range(pixels):
            j = i * 3
            deltas = [
                abs(quiet_bytes[j] - flash_bytes[j]),
                abs(quiet_bytes[j + 1] - flash_bytes[j + 1]),
                abs(quiet_bytes[j + 2] - flash_bytes[j + 2]),
            ]
            for delta in deltas:
                if delta:
                    changed_channels += 1
                    total_delta += delta
                    max_delta = max(max_delta, delta)
            if any(deltas):
                changed_pixels += 1
        self.assertGreater(changed_channels, 0, "闪电峰值应可见")
        self.assertLess(changed_pixels / pixels, 0.01, "闪电影响范围应极小")
        self.assertLess(total_delta / (pixels * 3), 0.5, "全画面平均亮度不应被拉起")
        self.assertLessEqual(max_delta, 160, "闪电峰值应保持低对比度")

    def test_small_and_large_canvases_are_safe(self):
        for width, height in ((1, 1), (40, 40), (200, 800), (2560, 1600)):
            for seconds in (0.2, 3.05, 6.12, 6.5):
                fake, _ = record(seconds, 0.0, width, height)
                for surf, (x, y) in fake.blits:
                    sw, sh = surf.get_size()
                    self.assertGreaterEqual(x, 0)
                    self.assertGreaterEqual(y, 0)
                    self.assertLessEqual(x + sw, width)
                    self.assertLessEqual(y + sh, height)
                for _c, (x, y, rw, rh) in fake.fills:
                    self.assertGreater(rw, 0)
                    self.assertGreater(rh, 0)
                    self.assertGreaterEqual(x, 0)
                    self.assertGreaterEqual(y, 0)
                    self.assertLessEqual(x + rw, width)
                    self.assertLessEqual(y + rh, height)

    def test_draw_budget_and_cache_are_bounded(self):
        counts = []
        for k in range(960):
            fake, _ = record(k * 0.25, (k % 5 - 2) * 3.0)
            counts.append(len(fake.blits) + len(fake.fills))
        self.assertLessEqual(max(counts), 20, f"单帧绘制调用过多: {max(counts)}")
        self.assertLessEqual(sum(counts) / len(counts), 8.0)
        for k in range(240):
            record(k, 0.0)
        self.assertLessEqual(sk._tower_beam.cache_info().currsize, 24)
        self.assertLessEqual(sk._tower_lens.cache_info().currsize, 8)
        self.assertLessEqual(sk._steam_puff.cache_info().currsize, 16)
        self.assertLessEqual(sk._enemy_sprite.cache_info().currsize, 12)
        self.assertLessEqual(sk._lightning_sprite.cache_info().currsize, 8)
        self.assertLessEqual(sk._strike_glint.cache_info().currsize, 4)
        self.assertLessEqual(sk._glow.cache_info().currsize, 32)


if __name__ == "__main__":
    unittest.main()
