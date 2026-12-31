"""余烬要塞主菜单城墙上活组件（city_life）的无头单元测试。

只依赖 pygame 与 emberhold.city_life：使用记录调用的轻量假画布 FakeSurface，
不导入 game.py、不触碰存档后端；另用纯 Surface 做少量像素级安全区校验。
"""

import inspect
import math
import os
import pathlib
import subprocess
import sys
import time
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame as pg

from emberhold import city_life as cl

BASE_W = 1280
BASE_H = 800
GROUND_Y = 611
# title_screen 城墙步道上的既有道具占位（x 区间，y 580..614；含火盆、旗帜、牌匾）
WALL_PROPS_X = (
    (107, 126),
    (249, 263),
    (301, 320),
    (543, 574),
    (737, 756),
    (1051, 1070),
    (1109, 1123),
    (1133, 1162),
)
TEXT_RECT = pg.Rect(30, 40, 543, 190)  # 左上皮徽/标题/饰线/副标安全框 (30..572, 40..229)
MENU_RECT = pg.Rect(789, 40, 436, 577)  # 右侧菜单与底栏安全框 (789..1224, 40..616)
GROUND_SPRITE_SIZES = ((14, 18), (12, 26), (26, 36), (36, 20))
SKY_DEST = (int(cl._SKY_RECT[0]), int(cl._SKY_RECT[1]))
SKY_SIZE = (226, 304)


class FakeSurface:
    """仅实现 get_width / get_height / blit / fill 的轻量假画布。"""

    def __init__(self, width=BASE_W, height=BASE_H):
        self.width = width
        self.height = height
        self.blits = []  # [(surface, (x, y))]
        self.fills = []  # [(color, (x, y, w, h))]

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


def record(seconds, parallax=0.0, width=BASE_W, height=BASE_H):
    fake = FakeSurface(width, height)
    ret = cl.draw_city(fake, seconds, parallax)
    return fake, ret


def signature(fake):
    """把假画布上的调用压成可比较的序列（表面尺寸 + 目标位置 + 填充色/矩形）。"""
    blits = [(surf.get_size(), dest) for surf, dest in fake.blits]
    fills = [(color, rect) for color, rect in fake.fills]
    return blits, fills


def opaque_bounds(surf, min_alpha=1):
    rect = surf.get_bounding_rect(min_alpha=min_alpha)
    if rect.width <= 0 or rect.height <= 0:
        return None
    return (rect.left, rect.top, rect.right - 1, rect.bottom - 1)


def scale_for(width, height):
    return width / BASE_W, height / BASE_H, max(1, round(min(width / BASE_W, height / BASE_H)))


class TestPublicContract(unittest.TestCase):
    def test_signature_and_default_parallax(self):
        sig = inspect.signature(cl.draw_city)
        self.assertEqual(list(sig.parameters), ["s", "seconds", "parallax"])
        self.assertEqual(sig.parameters["parallax"].default, 0.0)
        self.assertIn(sig.return_annotation, (None, "None"))

    def test_returns_none_and_only_uses_minimal_protocol(self):
        fake, ret = record(6.5)
        self.assertIsNone(ret)
        self.assertGreater(len(fake.blits), 10)
        self.assertIsNone(cl.draw_city(None, 1.0))
        self.assertIsNone(cl.draw_city(object(), 1.0))
        empty = FakeSurface(0, 0)
        self.assertIsNone(cl.draw_city(empty, 1.0))
        self.assertEqual(empty.blits, [])
        self.assertEqual(empty.fills, [])

    def test_does_not_import_game_or_save_backend(self):
        src = pathlib.Path(cl.__file__).read_text(encoding="utf-8")
        for banned in ("from .game", "import game", "emberhold.game", "saves"):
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
                "import random",
                "from functools import lru_cache",
                "from typing import NamedTuple",
                "import pygame as pg",
            ],
        )
        # 进程内 sys.modules 会被全量 discover 时其他测试模块污染，故用干净子进程验证运行时导入
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["SDL_VIDEODRIVER"] = "dummy"
        env["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
        code = (
            "import sys; import emberhold.city_life; "
            "assert 'emberhold.game' not in sys.modules, 'imported game'; "
            "assert 'emberhold.saves' not in sys.modules, 'imported saves'; "
            "print('city_life-import-clean')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(pathlib.Path(cl.__file__).resolve().parents[1]),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("city_life-import-clean", proc.stdout)

    def test_no_bird_graphics_are_added(self):
        """需求明确不画飞鸟（归鸦由 title_screen 自带）：绘制段与精灵构建段不得含鸟类图元。"""
        src = pathlib.Path(cl.__file__).read_text(encoding="utf-8")
        drawing_code = src.split("# 绘制\n", 1)[1]
        for token in ("bird", "crow", "raven", "wing", "飞鸟", "鸟", "鸦", "翼", "翅"):
            self.assertNotIn(token, drawing_code.lower())
        # 只做矩形填充与像素贴图，不调用线条/多边形画鸟
        self.assertNotIn("pg.draw.lines", src)
        self.assertNotIn("pg.draw.polygon", src)
        self.assertNotIn("pg.draw.ellipse", src)

    def test_bad_numeric_inputs_are_safe_and_deterministic(self):
        base = signature(record(0.0, 0.0)[0])
        for bad in (float("nan"), float("inf"), -float("inf"), None, "not-a-number"):
            fake, _ = record(bad, bad)
            self.assertEqual(signature(fake), base)

        for seconds, parallax in ((-3.5, 4.0), (1e9, -12.0), (240.0, 0.0), (720.0, 0.0)):
            fake, _ = record(seconds, parallax)
            for _surf, (x, y) in fake.blits:
                self.assertTrue(-40 <= x <= BASE_W and -40 <= y <= BASE_H)
            for _color, (x, y, w, h) in fake.fills:
                self.assertTrue(0 <= x < BASE_W and 0 <= y < BASE_H)
                self.assertTrue(w > 0 and h > 0 and x + w <= BASE_W and y + h <= BASE_H)

    def test_deterministic_and_exactly_periodic_every_240_seconds(self):
        self.assertEqual(signature(record(7.3, 3.0)[0]), signature(record(7.3, 3.0)[0]))
        for t in (0.0, 5.0, 7.3, 11.2, 23.999):
            self.assertEqual(
                signature(record(t)[0]),
                signature(record(t + 240.0)[0]),
                f"t={t} 在整幕 240s 循环后应完全一致",
            )
            self.assertEqual(signature(record(t)[0]), signature(record(t + 2400.0)[0]))
        self.assertEqual(signature(record(240.0, 0.0)[0]), signature(record(0.0, 0.0)[0]))


class TestGroundAlignment(unittest.TestCase):
    def test_ground_entities_bottom_row_is_exactly_wall_walkway(self):
        seen_sizes = set()
        for seconds in (0.5, 2.0, 4.8, 6.5, 9.5, 11.2, 12.0, 16.0, 24.0, 36.0):
            for parallax in (0.0, 5.0, -7.0):
                fake, _ = record(seconds, parallax)
                for surf, (x, y) in fake.blits:
                    if surf.get_size() not in GROUND_SPRITE_SIZES:
                        continue
                    seen_sizes.add(surf.get_size())
                    bounds = opaque_bounds(surf)
                    self.assertIsNotNone(bounds)
                    self.assertEqual(
                        y + bounds[3], GROUND_Y, f"{seconds=} {parallax=} {surf.get_size()}"
                    )
                    self.assertLess(y + bounds[3], 630)
        self.assertEqual(seen_sizes, set(GROUND_SPRITE_SIZES))

    def test_fill_rects_stay_on_or_above_ground(self):
        for seconds in (2.0, 4.8, 6.5, 11.2, 12.0, 24.0, 36.0):
            fake, _ = record(seconds)
            for _color, (x, y, w, h) in fake.fills:
                self.assertLessEqual(y + h, GROUND_Y, f"{seconds=} fill 越过步道地面")

    def test_ground_alignment_scales_with_surface(self):
        for width, height in ((640, 400), (1280, 800), (1600, 1000), (1920, 1200)):
            _sx, _sy, ps = scale_for(width, height)
            ground = round(GROUND_Y * height / BASE_H)
            fake, _ = record(6.5, 0.0, width, height)
            expected_sizes = {(w * ps, h * ps) for w, h in GROUND_SPRITE_SIZES}
            found = set()
            for surf, (x, y) in fake.blits:
                if surf.get_size() not in expected_sizes:
                    continue
                found.add(surf.get_size())
                bounds = opaque_bounds(surf)
                self.assertEqual(y + bounds[3], ground, f"{width}x{height} {surf.get_size()}")
            self.assertEqual(found, expected_sizes)
            lamp_count = sum(1 for surf, _ in fake.blits if surf.get_size() == (26 * ps, 36 * ps))
            self.assertEqual(lamp_count, 4)

    def test_parallax_shifts_wall_layer_and_keeps_sky_static(self):
        zero, _ = record(6.5, 0.0)
        for parallax in (4.0, 9.6, -7.2):
            moved, _ = record(6.5, parallax)
            dx = -round(parallax)
            self.assertEqual(len(zero.blits), len(moved.blits))
            self.assertEqual(len(zero.fills), len(moved.fills))
            for (s0, (x0, y0)), (s1, (x1, y1)) in zip(zero.blits, moved.blits):
                self.assertEqual(s0.get_size(), s1.get_size())
                if (x0, y0) == SKY_DEST:
                    self.assertEqual((x1, y1), SKY_DEST, "天空色雾不应随城墙视差移动")
                else:
                    self.assertEqual((x1, y1), (x0 + dx, y0))
            star_shift = -round(parallax * 0.1)
            for (c0, r0), (c1, r1) in zip(zero.fills, moved.fills):
                self.assertEqual(c0, c1)
                if r0[1] < 450:  # 星点：仅按 0.1 倍视差漂浮
                    self.assertEqual(r1[0] - r0[0], star_shift)
                    self.assertEqual(r1[1:], r0[1:])
                else:
                    self.assertEqual(r1, (r0[0] + dx, r0[1], r0[2], r0[3]))


class TestHandoverGuards(unittest.TestCase):
    def test_guard_cycle_positions_and_roles(self):
        s0 = cl._guard_states(0.0)
        self.assertEqual(len(s0), 2)
        incoming, on_duty = s0
        self.assertEqual((incoming.x, incoming.facing, incoming.duty), (340.0, 1, "approach"))
        self.assertEqual(
            (on_duty.x, on_duty.facing, on_duty.frame, on_duty.duty), (444.0, -1, "idle", "duty")
        )

        mid = cl._guard_states(2.4)
        self.assertAlmostEqual(mid[0].x, 380.0)
        self.assertTrue(mid[0].frame.startswith("walk"))

        for t in (4.8, 5.0, 6.5, 8.39):
            states = cl._guard_states(t)
            self.assertEqual(len(states), 2)
            self.assertEqual(states[0].x, 420.0)
            self.assertEqual(states[1].x, 444.0)
            self.assertEqual(states[0].facing, 1)
            self.assertEqual(states[1].facing, -1)
            self.assertEqual([g.frame for g in states], ["salute", "salute"])
            self.assertEqual([g.duty for g in states], ["handover", "handover"])

        leave = cl._guard_states(9.6)
        self.assertEqual(len(leave), 2)
        self.assertTrue(leave[0].facing == 1 and leave[1].facing == 1)
        self.assertEqual((leave[0].duty, leave[1].duty), ("take_post", "leave"))
        self.assertLess(leave[0].x, leave[1].x)
        self.assertAlmostEqual(leave[0].x, 432.0)
        self.assertAlmostEqual(leave[1].x, 466.0)

        arrived = cl._guard_states(10.8)
        self.assertEqual(
            (arrived[0].x, arrived[0].facing, arrived[0].frame, arrived[0].duty),
            (444.0, -1, "idle", "duty"),
        )
        self.assertEqual((arrived[1].facing, arrived[1].duty), (1, "leave"))

        for t in (13.2, 15.0, 19.99):
            states = cl._guard_states(t)
            self.assertEqual(len(states), 1)
            self.assertEqual(
                (states[0].x, states[0].facing, states[0].frame, states[0].duty),
                (444.0, -1, "idle", "duty"),
            )

    def test_guard_always_present_and_inside_safe_lane(self):
        for k in range(2000):
            t = k * 0.01
            states = cl._guard_states(t)
            self.assertIn(len(states), (1, 2))
            for g in states:
                self.assertGreaterEqual(g.x, 340.0)
                self.assertLessEqual(g.x, 532.0)
                self.assertIn(g.frame, ("idle", "walk0", "walk1", "salute"))
                self.assertIn(g.facing, (-1, 1))

    def test_walk_frames_alternate_and_wrap_is_seamless(self):
        frames = {cl._guard_states(t)[0].frame for t in (0.1, 0.35, 0.6, 0.85, 1.1)}
        self.assertEqual(frames, {"walk0", "walk1"})
        self.assertEqual(cl._guard_states(20.0), cl._guard_states(0.0))
        self.assertEqual(cl._guard_states(5.0), cl._guard_states(25.0))
        before = cl._guard_states(19.999)
        after = cl._guard_states(20.001)
        self.assertEqual((before[0].x, before[0].facing, before[0].frame), (444.0, -1, "idle"))
        self.assertEqual((after[1].x, after[1].facing, after[1].frame), (444.0, -1, "idle"))

    def test_handover_glint_only_during_salute(self):
        for t in (0.0, 2.0, 4.79, 8.4, 9.0, 15.0):
            self.assertFalse(cl._handover_glint_visible(t))
        visible_times = [k * 0.05 for k in range(400) if cl._handover_glint_visible(k * 0.05)]
        self.assertGreater(len(visible_times), 3)
        for t in visible_times:
            self.assertTrue(cl._GUARD_IN_END <= t % cl._GUARD_PERIOD < cl._GUARD_SALUTE_END)

    def test_guard_and_flag_draw_calls(self):
        fake, _ = record(5.0, 0.0)  # 敬礼中且星芒可见
        guards = [(s, d) for s, d in fake.blits if s.get_size() == (14, 18)]
        self.assertEqual(sorted(d for _s, d in guards), [(413, 594), (437, 594)])
        self.assertIn(((428, 586), cl._post_sprite(1, False)), [(d, s) for s, d in fake.blits])
        glints = [(s, d) for s, d in fake.blits if s.get_size() == (9, 9)]
        self.assertEqual([d for _s, d in glints], [(428, 580)])

        fake2, _ = record(6.0, 0.0)  # 敬礼中但星芒隐藏
        self.assertEqual(len([1 for s, _ in fake2.blits if s.get_size() == (9, 9)]), 0)
        self.assertEqual(len([1 for s, _ in fake2.blits if s.get_size() == (14, 18)]), 2)

        fake3, _ = record(16.0, 0.0)  # 只剩一人值守
        guards3 = [d for s, d in fake3.blits if s.get_size() == (14, 18)]
        self.assertEqual(guards3, [(437, 594)])
        self.assertIn((cl._post_sprite(1, True), (428, 586)), fake3.blits)

        fake4, _ = record(5.0, 6.0)  # 视差 -6：站位与岗旗一起平移
        guards4 = sorted(d for s, d in fake4.blits if s.get_size() == (14, 18))
        self.assertEqual(guards4, [(407, 594), (431, 594)])
        self.assertIn((cl._post_sprite(1, False), (422, 586)), fake4.blits)


class TestPixelCart(unittest.TestCase):
    def test_cart_drive_and_pause_cycle(self):
        first = cl._cart_state(0.0)
        self.assertEqual((first.x, first.facing, first.moving), (146.0, 1, True))
        self.assertAlmostEqual(cl._cart_state(4.5).x, 184.0)
        self.assertAlmostEqual(cl._cart_state(8.999).x, 222.0, delta=0.02)
        for t in (9.0, 10.5, 11.99):
            st = cl._cart_state(t)
            self.assertEqual((st.x, st.facing, st.moving), (222.0, 1, False))
        self.assertEqual(cl._cart_state(12.0).facing, -1)
        self.assertTrue(cl._cart_state(12.0).moving)
        self.assertAlmostEqual(cl._cart_state(16.5).x, 184.0)
        self.assertAlmostEqual(cl._cart_state(20.999).x, 146.0, delta=0.02)
        for t in (21.0, 22.5, 23.99):
            st = cl._cart_state(t)
            self.assertEqual((st.x, st.facing, st.moving), (146.0, -1, False))
        self.assertEqual(cl._cart_state(24.0), cl._cart_state(0.0))

    def test_cart_frames_animate_only_while_moving(self):
        wheels = set()
        walks = set()
        for k in range(240):
            st = cl._cart_state(k * 0.1)
            self.assertGreaterEqual(st.x, 146.0)
            self.assertLessEqual(st.x, 222.0)
            if st.moving:
                wheels.add(st.wheel_frame)
                walks.add(st.walk_frame)
            else:
                self.assertEqual((st.wheel_frame, st.walk_frame), (0, 2))
        self.assertEqual(wheels, {0, 1})
        self.assertEqual(walks, {0, 1})

    def test_cart_footprint_avoids_brazier_and_banner(self):
        for facing in (1, -1):
            for wheel in (0, 1):
                for walk in (0, 1, 2):
                    surf = cl._cart_sprite(1, facing, wheel, walk)
                    b = opaque_bounds(surf)
                    self.assertIsNotNone(b)
                    for k in range(241):
                        st = cl._cart_state(k * 0.1)
                        if st.facing != facing:
                            continue
                        left = round(st.x) - 18 + b[0]
                        right = round(st.x) - 18 + b[2]
                        self.assertGreaterEqual(left, 128, "推车不得压到火盆")
                        self.assertLessEqual(right, 247, "推车不得压到旗帜")

    def test_cart_draw_call_and_sprite_art(self):
        fake, _ = record(6.5, 0.0)
        carts = [(s, d) for s, d in fake.blits if s.get_size() == (36, 20)]
        self.assertEqual(len(carts), 1)
        st = cl._cart_state(6.5)
        self.assertEqual(carts[0][1], (round(st.x) - 18, 611 - 19))
        self.assertEqual(carts[0][1][1] + opaque_bounds(carts[0][0])[3], GROUND_Y)

        right = cl._cart_sprite(1, 1, 0, 0)
        self.assertEqual(right.get_size(), (36, 20))
        b = opaque_bounds(right)
        self.assertLessEqual(b[1], 6, "推车货物顶端")
        self.assertGreaterEqual(b[3], 19, "车轮触地")
        self.assertNotEqual(
            pg.image.tobytes(right, "RGBA"), pg.image.tobytes(cl._cart_sprite(1, 1, 1, 0), "RGBA")
        )
        self.assertEqual(
            pg.image.tobytes(cl._cart_sprite(1, -1, 0, 0), "RGBA"),
            pg.image.tobytes(pg.transform.flip(right, True, False), "RGBA"),
        )
        # 底部两处车轮（x 17..21 与 26..30）与暖木色货物
        bottom = [x for x in range(36) if right.get_at((x, 19))[3] > 0]
        self.assertTrue(any(17 <= x <= 21 for x in bottom))
        self.assertTrue(any(26 <= x <= 30 for x in bottom))
        warm = sum(
            1
            for y in range(20)
            for x in range(36)
            if (c := right.get_at((x, y)))[3] > 0 and c.r > c.g > c.b and c.r > 120
        )
        self.assertGreater(warm, 25)


class TestStreetLamps(unittest.TestCase):
    def test_lamp_positions_clear_of_props_and_menu(self):
        self.assertEqual(len(cl._LAMPS), 4)
        for lamp_x, arm in cl._LAMPS:
            self.assertIn(arm, (-1, 1))
            bounds = opaque_bounds(cl._lamp_sprite(1, arm, 1))
            left = round(lamp_x) - 13 + bounds[0]
            right = round(lamp_x) - 13 + bounds[2]
            if lamp_x < 800:
                for start, end in WALL_PROPS_X:
                    self.assertTrue(
                        right < start or left > end, f"路灯 {lamp_x} 压到城墙道具 {start}..{end}"
                    )
                glow_left = round(lamp_x) + 7 * arm - 20
                self.assertGreaterEqual(glow_left, 0, "灯晕不得伸出画面左缘")
            else:
                for parallax in (-12, 0, 12):
                    dx = -round(parallax)
                    self.assertGreaterEqual(left + dx, 1225, "右缘路灯须在菜单右边界 1224 之外")
                    self.assertLessEqual(right + dx, 1283)
                for parallax in (-12.0, 12.0):
                    fake, _ = record(16.0, parallax)
                    for _surf, (bx, by) in fake.blits:
                        if by >= 570 and bx > 1100:
                            self.assertGreaterEqual(
                                bx, 1225, "最右缘路灯的灯晕/光池/灯柱都不得进入菜单右边界 1224"
                            )

    def test_lamp_levels_glow_alpha_and_variants(self):
        levels = set()
        for k in range(960):
            for i in range(len(cl._LAMPS)):
                arm, level = cl._lamp_state(k * 0.25, i)
                self.assertEqual(arm, cl._LAMPS[i][1])
                self.assertIn(level, (0, 1, 2))
                levels.add(level)
        self.assertEqual(levels, {0, 1, 2})
        alphas = cl._LAMP_GLOW_ALPHA
        self.assertEqual(list(alphas), sorted(alphas))
        self.assertLessEqual(max(alphas), 80)

        def glass_energy(surf):
            return sum(
                c.r + c.g + c.b
                for y in range(12, 21)
                for x in range(17, 23)
                if (c := surf.get_at((x, y)))[3] > 0
            )

        energies = [glass_energy(cl._lamp_sprite(1, 1, lvl)) for lvl in (0, 1, 2)]
        self.assertLess(energies[0], energies[2])
        self.assertLess(energies[1], energies[2])
        self.assertNotEqual(
            pg.image.tobytes(cl._lamp_sprite(1, 1, 0), "RGBA"),
            pg.image.tobytes(cl._lamp_sprite(1, 1, 2), "RGBA"),
        )
        self.assertEqual(
            pg.image.tobytes(cl._lamp_sprite(1, -1, 2), "RGBA"),
            pg.image.tobytes(pg.transform.flip(cl._lamp_sprite(1, 1, 2), True, False), "RGBA"),
        )

        glow = cl._glow(20, (255, 168, 96), 64)
        center = glow.get_at((20, 20))
        self.assertGreater(center.r, center.g)
        self.assertGreater(center.g, center.b)
        self.assertGreater(center.a, 32)
        self.assertLessEqual(center.a, 64)
        self.assertEqual(glow.get_at((0, 0)).a, 0)
        self.assertLess(glow.get_at((0, 0)).a, center.a)

    def test_lamp_draw_calls_pool_glow_and_sprite(self):
        fake, _ = record(16.0, 0.0)
        pools = [(s, d) for s, d in fake.blits if s.get_size() == (46, 11)]
        glows = [(s, d) for s, d in fake.blits if s.get_size() == (40, 40)]
        sprites = [(s, d) for s, d in fake.blits if s.get_size() == (26, 36)]
        self.assertEqual(len(pools), 4)
        self.assertEqual(len(glows), 4)
        self.assertEqual(len(sprites), 4)
        for i, (lamp_x, _cfg_arm) in enumerate(cl._LAMPS):
            arm, level = cl._lamp_state(16.0, i)
            lx = round(lamp_x)
            self.assertEqual(pools[i][1], (lx - 23, 611 - 4))
            self.assertEqual(glows[i][1], (lx + 7 * arm - 20, 611 - 19 - 20))
            self.assertEqual(sprites[i][1], (lx - 13, 611 - 35))
            self.assertIs(sprites[i][0], cl._lamp_sprite(1, arm, level))
            self.assertEqual(opaque_bounds(sprites[i][0])[3] + sprites[i][1][1], GROUND_Y)
            self.assertIs(glows[i][0], cl._glow(20, (255, 168, 96), cl._LAMP_GLOW_ALPHA[level]))

        moved, _ = record(16.0, 8.0)
        self.assertIn((cl._lamp_pool(1), (cl._LAMPS[0][0] - 23 - 8, 607)), moved.blits)


class TestWindowsAndWallLights(unittest.TestCase):
    def test_window_levels_flicker_across_cycle(self):
        per_window = [set() for _ in cl._WINDOWS]
        transitions = 0
        prev = cl._window_levels(0.0)
        for k in range(4800):
            levels = cl._window_levels(k * 0.05)
            for i, lvl in enumerate(levels):
                self.assertIn(lvl, (0, 1, 2, 3))
                per_window[i].add(lvl)
            if levels != prev:
                transitions += 1
            prev = levels
        for levels in per_window:
            self.assertEqual(levels, {0, 1, 2, 3})
        self.assertGreater(transitions, 400)

    def test_window_positions_safe_on_castle_facade(self):
        self.assertEqual(len(cl._WINDOWS), 4)
        for x, y, w, h in cl._WINDOWS:
            self.assertTrue(100 <= x <= 280)
            self.assertTrue(450 <= y <= 530)
            self.assertTrue(3 <= w <= 5 and 6 <= h <= 9)
            rect = pg.Rect(x, y, w, h)
            self.assertFalse(rect.colliderect(TEXT_RECT))
            self.assertFalse(rect.colliderect(MENU_RECT))
            self.assertLess(x + w + 12, 788)

    def test_window_sprite_brightness_increases_with_level(self):
        energies = []
        for level in (0, 1, 2, 3):
            surf = cl._window_sprite(4, 8, level, 1)
            self.assertEqual(surf.get_size(), (4, 8))
            pixels = [surf.get_at((x, y)) for y in range(8) for x in range(4)]
            self.assertTrue(all(p.a == 255 for p in pixels))
            energies.append(sum(p.r + p.g + p.b for p in pixels))
        self.assertEqual(energies, sorted(energies))
        self.assertLess(energies[0], energies[1])
        self.assertLess(energies[1], energies[2])
        self.assertLess(energies[2], energies[3])
        self.assertEqual(cl._window_sprite(3, 6, 3, 1).get_size(), (3, 6))

    def test_window_draw_calls_and_halos_follow_levels(self):
        for t in (2.0, 6.5, 12.0, 36.0):
            fake, _ = record(t, 0.0)
            levels = cl._window_levels(t)
            for (x, y, w, h), level in zip(cl._WINDOWS, levels):
                self.assertIn((cl._window_sprite(w, h, level, 1), (x, y)), fake.blits)
            halos = [(s, d) for s, d in fake.blits if s.get_size() == (22, 22)]
            lit = [i for i, lvl in enumerate(levels) if lvl >= 2]
            self.assertEqual(len(halos), len(lit))
            for idx, (_s, dest) in zip(lit, halos):
                x, y, w, h = cl._WINDOWS[idx]
                level = levels[idx]
                self.assertEqual(dest, (x + (w * 1) // 2 - 11, y + (h * 1) // 2 - 11))
                self.assertIs(_s, cl._glow(11, (255, 166, 92), cl._WINDOW_HALO_ALPHA[level]))

    def test_arch_halos_breathe_on_wall_face(self):
        self.assertEqual(len(cl._ARCH_XS), 6)
        self.assertEqual(cl._ARCH_XS, (90, 194, 298, 402, 506, 610))
        per_arch = [set() for _ in cl._ARCH_XS]
        for k in range(1200):
            levels = cl._arch_levels(k * 0.2)
            for i, lvl in enumerate(levels):
                self.assertIn(lvl, (0, 1, 2))
                per_arch[i].add(lvl)
        for levels in per_arch:
            self.assertEqual(levels, {0, 1, 2})
        self.assertEqual(cl._ARCH_HALO_ALPHA, (0, 14, 26))
        for i, arch_x in enumerate(cl._ARCH_XS):
            level = cl._arch_levels(6.5)[i]
            fake, _ = record(6.5, 0.0)
            halos = [d for s, d in fake.blits if s.get_size() == (36, 36)]
            expected = [
                (x - 18, 677 - 18) for x, lvl in zip(cl._ARCH_XS, cl._arch_levels(6.5)) if lvl > 0
            ]
            self.assertEqual(halos, expected)
            if level > 0:
                self.assertIn((arch_x - 18, 677 - 18), halos)


class TestBlacksmithSparks(unittest.TestCase):
    def test_sparks_are_occasional_bursts(self):
        step = 0.02
        samples = int(round(240.0 / step))
        active = [bool(cl._spark_particles(k * step)) for k in range(samples)]
        duty = sum(active) / samples
        self.assertGreater(duty, 0.08)
        self.assertLess(duty, 0.25)
        bursts = 0
        run = 0
        max_run = 0
        quiet = 0
        max_quiet = 0
        for flag in active + [False]:
            if flag:
                if run == 0:
                    bursts += 1
                run += 1
                max_run = max(max_run, run)
                quiet = 0
            else:
                if run:
                    run = 0
                quiet += 1
                max_quiet = max(max_quiet, quiet)
        self.assertEqual(bursts, 40)
        self.assertLessEqual(max_run * step, 1.05)
        self.assertGreaterEqual(max_quiet * step, 4.0)

    def test_spark_particles_bounds_and_rise(self):
        self.assertFalse(cl._spark_particles(6.5))
        early = cl._spark_particles(4.70)
        mid = cl._spark_particles(4.85)
        self.assertGreaterEqual(len(early), 1)
        self.assertGreaterEqual(len(mid), 4)
        for particle in early + mid:
            self.assertTrue(360 <= particle.x <= 418)
            self.assertTrue(488 <= particle.y <= 550)
            self.assertIn(particle.size, (1, 2))
            self.assertIn(particle.color, cl._SPARK_COLORS)
        # 零延迟的首颗火星随时间上升
        self.assertLess(mid[0].y, early[0].y)
        all_sparks = []
        for k in range(100):
            all_sparks.extend(cl._spark_particles(4.65 + k * 0.01))
        self.assertLessEqual(min(p.y for p in all_sparks), 505.0)
        self.assertGreaterEqual(min(p.y for p in all_sparks), 488.0)

    def test_sparks_draw_only_during_burst(self):
        quiet, _ = record(2.0, 0.0)  # 无火花且未入夜（无星点）
        self.assertEqual([c for c, _ in quiet.fills], [])
        self.assertEqual([1 for s, _ in quiet.blits if s.get_size() == (30, 30)], [])

        active, _ = record(4.9, 0.0)
        self.assertGreater(len(active.fills), 0)
        for color, (x, y, w, h) in active.fills:
            self.assertTrue(360 <= x <= 418 and 488 <= y <= 550)
            self.assertIn(w * h, (1, 2, 4))
            self.assertGreater(color[0], color[1])
            self.assertGreater(color[1], color[2])
        glow_blits = [(s, d) for s, d in active.blits if s.get_size() == (30, 30)]
        self.assertEqual([d for _s, d in glow_blits], [(388 - 15, 545 - 4 - 15)])
        self.assertIs(glow_blits[0][0], cl._glow(15, (255, 152, 72), 40))


class TestDayNightSky(unittest.TestCase):
    def test_daynight_tint_keys_and_cycle(self):
        period = cl._DAYNIGHT_PERIOD
        self.assertEqual(period, 48.0)
        self.assertAlmostEqual(cl._daynight_phase(12.0), 0.25)
        self.assertAlmostEqual(cl._daynight_phase(24.0), 0.5)
        self.assertAlmostEqual(cl._daynight_phase(36.0), 0.75)
        self.assertAlmostEqual(cl._daynight_phase(0.0), 0.0)
        tint_dusk = cl._daynight_tint(0.0)
        tint_night = cl._daynight_tint(0.25)
        tint_dawn = cl._daynight_tint(0.5)
        tint_day = cl._daynight_tint(0.75)
        self.assertEqual(len({tint_dusk[0], tint_night[0], tint_dawn[0], tint_day[0]}), 4)
        self.assertGreater(tint_night[1], tint_day[1])
        self.assertEqual(tint_dusk[0][0], 255)
        self.assertGreater(tint_night[0][2], tint_night[0][0])
        self.assertGreater(tint_night[0][2], tint_night[0][1])
        self.assertEqual(cl._daynight_tint(1.0), tint_dusk)
        wrap = cl._daynight_tint(0.999)
        for a, b in zip(wrap[0], tint_dusk[0]):
            self.assertLessEqual(abs(a - b), 3)
        self.assertLessEqual(abs(wrap[1] - tint_dusk[1]), 1.0)
        for k in range(200):
            rgb, alpha = cl._daynight_tint(k / 200)
            self.assertTrue(all(0 <= c <= 255 for c in rgb))
            self.assertLessEqual(alpha, 64.0, "色雾峰值 alpha 必须保持淡淡")
            self.assertGreater(alpha, 0.0)

    def test_night_strength_peaks_at_midnight(self):
        self.assertAlmostEqual(cl._night_strength(0.25), 1.0)
        self.assertAlmostEqual(cl._night_strength(0.75), 0.0)
        self.assertAlmostEqual(cl._night_strength(0.0), 0.0)
        self.assertAlmostEqual(cl._night_strength(0.5), 0.0)
        self.assertGreater(cl._night_strength(0.20), 0.3)
        self.assertEqual(cl._night_strength(0.25), cl._night_strength(1.25))

    def test_sky_overlay_fades_to_zero_at_edges_and_is_faint(self):
        for idx in range(cl._DAYNIGHT_STEPS):
            ov = cl._sky_overlay(BASE_W, BASE_H, idx)
            self.assertEqual(ov.get_size(), SKY_SIZE)
            w, h = ov.get_size()
            border = [ov.get_at((x, 0))[3] for x in range(w)]
            border += [ov.get_at((x, h - 1))[3] for x in range(w)]
            border += [ov.get_at((0, y))[3] for y in range(h)]
            border += [ov.get_at((w - 1, y))[3] for y in range(h)]
            self.assertEqual(max(border), 0, f"phase {idx} 色雾边界必须完全透明")
            peak = max(ov.get_at((x, y))[3] for y in range(h) for x in range(w))
            rgb, alpha = cl._daynight_tint(idx / cl._DAYNIGHT_STEPS)
            self.assertLessEqual(peak, 64)
            self.assertGreaterEqual(peak, int(alpha) - 1)
            self.assertLessEqual(peak, int(alpha) + 1)

    def test_sky_overlay_avoids_text_menu_and_buildings(self):
        x0, y0 = SKY_DEST
        x1, y1 = x0 + SKY_SIZE[0], y0 + SKY_SIZE[1]
        self.assertEqual((x0, y0, x1, y1), (558, 140, 784, 444))
        for idx in (0, 3, 6, 9, 11):
            ov = cl._sky_overlay(BASE_W, BASE_H, idx)
            rgb, _alpha = cl._daynight_tint(idx / cl._DAYNIGHT_STEPS)
            for ly in range(0, SKY_SIZE[1], 2):
                for lx in range(0, SKY_SIZE[0], 2):
                    pixel = ov.get_at((lx, ly))
                    if pixel.a == 0:
                        continue
                    bx, by = x0 + lx, y0 + ly
                    self.assertEqual(pixel[:3], rgb)
                    # 左缘绝不进入标题/饰线区域（实测排版最右 x≈571，最底 y≈227）
                    self.assertFalse(bx <= 575 and by <= 235, "色雾压到标题/黄铜饰线")
                    self.assertFalse(by >= 0 and bx >= 788, "色雾压到菜单导轨")
                    self.assertGreaterEqual(bx, 560, "色雾只允许落在椭圆口袋内")
                    self.assertLessEqual(bx, 784)
                    self.assertLessEqual(by, 441, "色雾不得下探到右侧塔尖 y≈444")

    def test_star_pool_safe_and_stars_only_at_night(self):
        self.assertEqual(len(cl._STAR_POOL), 12)
        sun_x, sun_y = 642.0, 322.0
        for x, y, size, _phase, cycles, color in cl._STAR_POOL:
            self.assertIn(size, (1, 2))
            self.assertIn(cycles, range(5, 17))
            self.assertIn(color, cl._STAR_COLORS)
            self.assertGreaterEqual(cl._sky_mask_factor(x / BASE_W, y / BASE_H), 0.25)
            self.assertTrue(575 <= x <= 778 and 150 <= y <= 356)
            self.assertGreater(math.hypot(x - sun_x, y - sun_y), 86.0, "星点不得落在太阳圆盘上")
            self.assertLess(x, 788)

        night, _ = record(12.0, 0.0)  # phase=0.25 夜最深
        day, _ = record(36.0, 0.0)  # phase=0.75 昼
        dawn, _ = record(24.0, 0.0)  # phase=0.5 晨（无星）
        self.assertEqual(day.fills, [])
        self.assertEqual(dawn.fills, [])
        self.assertGreater(len(night.fills), 0)
        for color, rect in night.fills:
            x, y, w, h = rect
            self.assertIn(color, cl._STAR_COLORS)
            self.assertIn(w, (1, 2))
            self.assertEqual(w, h)
            self.assertTrue(575 <= x <= 785 and 150 <= y <= 356)

        shifted, _ = record(12.0, 9.0)
        self.assertEqual(len(shifted.fills), len(night.fills))
        for (_c0, r0), (_c1, r1) in zip(night.fills, shifted.fills):
            self.assertEqual(r1[0] - r0[0], -round(9.0 * 0.1))
            self.assertEqual(r1[1:], r0[1:])

    def test_sky_overlay_blit_and_real_surface_day_night_shift(self):
        fake, _ = record(12.0, 0.0)
        surf, dest = fake.blits[0]
        self.assertEqual((surf.get_size(), dest), (SKY_SIZE, SKY_DEST))
        self.assertLessEqual(
            max(
                c.a
                for c in [surf.get_at((x, y)) for y in range(0, 304, 7) for x in range(0, 226, 7)]
            ),
            64,
        )

        night = pg.Surface((BASE_W, BASE_H))
        night.fill((60, 60, 60))
        cl.draw_city(night, 12.0, 0.0)
        day = pg.Surface((BASE_W, BASE_H))
        day.fill((60, 60, 60))
        cl.draw_city(day, 36.0, 0.0)
        n = night.get_at((672, 292))
        d = day.get_at((672, 292))
        self.assertGreater(n.b, n.r, "夜间色雾应偏靛蓝")
        self.assertGreater(d.r, d.b, "白昼色雾应偏暖金")
        diff = abs(n.r - d.r) + abs(n.g - d.g) + abs(n.b - d.b)
        self.assertGreaterEqual(diff, 12, "昼夜切换应可辨识")
        self.assertLessEqual(max(abs(n[i] - d[i]) for i in range(3)), 64, "昼夜色雾应保持淡淡")
        for pixel in (n, d):
            for channel in range(3):
                self.assertLessEqual(abs(pixel[channel] - 60), 40, "色雾不得明显压暗/染色背景")


class TestSafetyAndOverhead(unittest.TestCase):
    def _assert_in_envelope(self, surf, dest, min_alpha=1):
        bounds = opaque_bounds(surf, min_alpha=min_alpha)
        if bounds is None:
            return
        left = dest[0] + bounds[0]
        top = dest[1] + bounds[1]
        right = dest[0] + bounds[2]
        bottom = dest[1] + bounds[3]
        rect = pg.Rect(left, top, right - left + 1, bottom - top + 1)
        self.assertFalse(rect.colliderect(TEXT_RECT), f"{rect} 遮挡标题/文案区")
        self.assertFalse(rect.colliderect(MENU_RECT), f"{rect} 遮挡右侧菜单区")
        self.assertLess(bottom, 740, "城墙上物件不得压到底部快捷键提示")
        # 允许区域：落日天空口袋 / 城堡立面灯窗 / 铁匠铺炉口 / 步道与墙面暖光带
        pockets = (
            pg.Rect(558, 140, 226, 304),  # 昼夜色雾画布
            pg.Rect(110, 440, 180, 96),  # 4 扇城堡灯窗与暖晕
            pg.Rect(355, 485, 70, 70),  # 铁匠火花与炉口亮光
            pg.Rect(0, 570, 790, 50),  # 左侧步道（路灯/巡兵/推车/光池）
            pg.Rect(1200, 570, 80, 50),  # 最右缘路灯（菜单右侧）
            pg.Rect(60, 640, 580, 70),  # 左侧 6 处城墙拱窗暖光
        )
        self.assertTrue(
            any(rect.colliderect(p) or p.contains(rect) for p in pockets), f"{rect} 超出安全区域"
        )

    def test_every_draw_call_stays_in_safe_envelopes(self):
        for parallax in (-12.0, -6.0, 0.0, 6.0, 12.0):
            for seconds in (0.0, 2.0, 4.8, 5.0, 6.5, 9.5, 11.2, 12.0, 16.0, 24.0, 36.0):
                fake, _ = record(seconds, parallax)
                for surf, dest in fake.blits:
                    if (dest == SKY_DEST and surf.get_size() == SKY_SIZE) or (
                        dest[1] == SKY_DEST[1] and surf.get_size() == SKY_SIZE
                    ):
                        self.assertLessEqual(dest[0] + SKY_SIZE[0], 790)
                        continue
                    self._assert_in_envelope(surf, dest)
                for _color, rect in fake.fills:
                    r = pg.Rect(*rect)
                    self.assertFalse(r.colliderect(TEXT_RECT), f"fill {rect} 遮挡文案")
                    self.assertFalse(r.colliderect(MENU_RECT), f"fill {rect} 遮挡菜单")
                    self.assertLess(r.bottom, 740)

    def test_wall_walkway_entities_avoid_props_and_menu(self):
        dx_range = (-12, -6, 0, 6, 12)
        for seconds in (0.0, 2.0, 4.8, 6.5, 9.5, 11.2, 16.0):
            for parallax in dx_range:
                fake, _ = record(seconds, parallax)
                dx = -round(parallax)
                for surf, (x, y) in fake.blits:
                    if surf.get_size() not in GROUND_SPRITE_SIZES:
                        continue
                    b = opaque_bounds(surf)
                    left = x + b[0]
                    right = x + b[2]
                    self.assertEqual(y + b[3], GROUND_Y)
                    # 步道上物件相对城墙的位置固定；仅右侧路灯在菜单右侧窄带
                    if surf.get_size() == (26, 36) and left > 1000:
                        self.assertGreaterEqual(left, 1225, "右缘路灯不得进入菜单右边界")
                        self.assertLessEqual(right, 1283)
                    else:
                        self.assertLessEqual(right, 786, "左侧步道物件不得越过菜单导轨")
                        self.assertGreaterEqual(left, 0)
                    # 除右缘路灯外，与火盆/旗帜/牌匾（随视差一起移动）的占位不重叠
                    if not (surf.get_size() == (26, 36) and left > 1000):
                        base_left, base_right = left - dx, right - dx
                        for start, end in WALL_PROPS_X:
                            self.assertTrue(
                                base_right < start or base_left > end,
                                f"t={seconds} {surf.get_size()} 压到道具 {start}..{end}",
                            )

    def test_draw_call_budget_and_cache_bounded(self):
        counts = []
        for k in range(61):
            fake, _ = record(k * 4.0, (k % 5 - 2) * 3.0)
            counts.append(len(fake.blits) + len(fake.fills))
        self.assertLessEqual(max(counts), 60, f"单帧绘制调用过多: {max(counts)}")
        self.assertLessEqual(sum(counts) / len(counts), 40.0)
        for k in range(0, 49 * 4):
            record(k * 0.25, 0.0)
        self.assertLessEqual(cl._sky_overlay.cache_info().currsize, 16)
        self.assertLessEqual(cl._glow.cache_info().currsize, 32)
        self.assertLessEqual(cl._lamp_pool.cache_info().currsize, 4)
        self.assertLessEqual(cl._guard_sprite.cache_info().currsize, 32)
        self.assertLessEqual(cl._lamp_sprite.cache_info().currsize, 24)
        self.assertLessEqual(cl._cart_sprite.cache_info().currsize, 32)
        self.assertLessEqual(cl._window_sprite.cache_info().currsize, 64)

    def test_real_surface_render_is_fast_enough(self):
        surf = pg.Surface((BASE_W, BASE_H))
        for k in range(30):
            cl.draw_city(surf, k * 0.2, (k % 5 - 2) * 3.0)
        t0 = time.perf_counter()
        frames = 120
        for k in range(frames):
            cl.draw_city(surf, k / 30.0, (k % 5 - 2) * 3.0)
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 2.5, f"120 帧耗时 {elapsed:.2f}s，单帧开销过高")

    def test_real_black_surface_protects_text_and_menu(self):
        for seconds in (6.5, 12.0, 36.0):
            surf = pg.Surface((BASE_W, BASE_H))
            surf.fill((0, 0, 0))
            self.assertIsNone(cl.draw_city(surf, seconds, 0.0))
            # 标题/文案安全框与右侧菜单安全框内必须保持纯黑（完全未被绘制）
            for y in range(TEXT_RECT.top, TEXT_RECT.bottom):
                for x in range(TEXT_RECT.left, TEXT_RECT.right):
                    self.assertEqual(
                        surf.get_at((x, y))[:3], (0, 0, 0), f"t={seconds} ({x},{y}) 文案区被绘制"
                    )
            for y in range(MENU_RECT.top, MENU_RECT.bottom):
                for x in range(MENU_RECT.left, MENU_RECT.right):
                    self.assertEqual(
                        surf.get_at((x, y))[:3], (0, 0, 0), f"t={seconds} ({x},{y}) 菜单区被绘制"
                    )
            # 城墙地面带、落日天空口袋确实有内容
            wall_pixels = sum(
                1
                for y in range(590, 618)
                for x in range(0, 700)
                if surf.get_at((x, y))[:3] != (0, 0, 0)
            )
            self.assertGreater(wall_pixels, 200, "城墙步道应绘制出巡兵/推车/路灯等像素")
            sky_pixels = sum(
                1
                for y in range(142, 442, 2)
                for x in range(560, 784, 2)
                if surf.get_at((x, y))[:3] != (0, 0, 0)
            )
            self.assertGreater(sky_pixels, 200, "落日天空口袋应有昼夜色雾")


if __name__ == "__main__":
    unittest.main()
