"""ordnance.py 的无头单元测试：仅用简易假对象验证机械细节与边界约束。"""

import copy
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame as pg  # noqa: E402

from emberhold import art  # noqa: E402
from emberhold.ordnance import (  # noqa: E402
    CASINGS_PER_MG,
    CHIPS_PER_MORTAR,
    MAX_DETAIL_PARTICLES,
    MAX_TOWERS_PER_FRAME,
    MOTES_PER_SHADOW,
    SPARKS_PER_RICOCHET,
    _ParticleBudget,
    _select_shots,
    draw_ordnance,
)

BLANK = (0, 0, 0)
BRASS = (222, 170, 72)
BRASS_LIGHT = (255, 231, 162)
CYAN = (110, 218, 255)
GOLD = (255, 191, 92)
GOLD_LIGHT = (255, 244, 196)
STEEL = (214, 228, 240)
VIOLET = (180, 153, 255)
ROCK = (137, 120, 108)
ROCK_LIGHT = (190, 166, 142)
ROCK_DARK = (88, 77, 76)


def _metrics(scale: float = 1.0):
    cell = max(1, round(32 * scale))
    return SimpleNamespace(x=24, y=22, cell=cell, scale=scale, size=14, half=cell // 2)


def _frame(before=(), shots=()):
    return SimpleNamespace(before=list(before), shots=list(shots))


def _game(
    shots=(), board=None, before=None, frame=0.35, metrics=None, frames=None, size=(560, 430)
):
    metrics = metrics or _metrics()
    board = {} if board is None else board
    before = (0, 0, (8, 4), 18) if before is None else before
    frame_obj = _frame(before, shots)
    frame_list = [frame_obj] if frames is None else frames
    surface = pg.Surface(size)
    battle = SimpleNamespace(board=board, result=SimpleNamespace(frames=frame_list))
    return SimpleNamespace(s=surface, metrics=metrics, frame=frame, battle=battle)


def _pixels(surface, rect=None):
    clip = (rect or surface.get_rect()).clip(surface.get_rect())
    found = []
    for y in range(clip.top, clip.bottom):
        for x in range(clip.left, clip.right):
            pixel = surface.get_at((x, y))
            rgb = (pixel[0], pixel[1], pixel[2])
            if rgb != BLANK:
                found.append((x, y, rgb))
    return found


def _snapshot(surface):
    return pg.image.tobytes(surface, "RGB")


def _box(center, radius):
    return pg.Rect(center[0] - radius, center[1] - radius, radius * 2 + 1, radius * 2 + 1)


def _bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _has_color(pixels, rgb):
    return any(pixel[2] == rgb for pixel in pixels)


def _scene(tower_cell, tower_kind, target_cell, target_kind, phase, uid=0):
    metrics = _metrics()
    game = _game(
        shots=[(tower_cell, uid, 20, False)],
        board={tower_cell: tower_kind},
        before=[(uid, target_kind, target_cell, 40)],
        frame=phase,
        metrics=metrics,
    )
    draw_ordnance(game)
    return game, metrics


def _corridor_is_blank(surface, start, end, *, low=0.30, high=0.70, band=7):
    for step in range(41):
        ratio = low + (high - low) * step / 40.0
        px = round(start[0] + (end[0] - start[0]) * ratio)
        py = round(start[1] + (end[1] - start[1]) * ratio)
        if _pixels(surface, _box((px, py), band)):
            return False
    return True


class OrdnanceTests(unittest.TestCase):
    def test_noop_for_missing_or_out_of_range_battle_frames(self):
        metrics = _metrics()
        surface = pg.Surface((240, 180))
        empty = _snapshot(surface)
        frame = _frame()
        cases = [
            SimpleNamespace(s=surface, metrics=metrics, frame=0.5),
            SimpleNamespace(
                s=surface,
                metrics=metrics,
                frame=0.5,
                battle=SimpleNamespace(board={(2, 2): 0}, result=SimpleNamespace(frames=[])),
            ),
            SimpleNamespace(
                s=surface,
                metrics=metrics,
                frame=0.5,
                battle=SimpleNamespace(
                    board={(2, 2): 0},
                    result=SimpleNamespace(frames=[frame]),
                ),
            ),
            SimpleNamespace(
                s=surface,
                metrics=metrics,
                frame=1.5,
                battle=SimpleNamespace(
                    board={(2, 2): 0},
                    result=SimpleNamespace(frames=[frame]),
                ),
            ),
            SimpleNamespace(
                s=surface,
                metrics=metrics,
                frame=-0.5,
                battle=SimpleNamespace(
                    board={(2, 2): 0},
                    result=SimpleNamespace(frames=[frame]),
                ),
            ),
            SimpleNamespace(
                s=surface,
                metrics=metrics,
                frame="not-a-frame",
                battle=SimpleNamespace(
                    board={(2, 2): 0},
                    result=SimpleNamespace(frames=[frame]),
                ),
            ),
            SimpleNamespace(s=None, metrics=metrics, frame=0.5),
            SimpleNamespace(s=surface, metrics=None, frame=0.5),
        ]
        for case in cases:
            draw_ordnance(case)
        self.assertEqual(_snapshot(surface), empty)

    def test_invalid_shots_and_barricades_are_ignored(self):
        game = _game(
            shots=[
                ((2, 2), 999, 12, False),
                ((3, 3), 0, 12, False),
                ((9, 9), 0, 12, False),
                ((), 0, 12, False),
                (("x",), 1, 1, False),
            ],
            board={(2, 2): 0, (3, 3): 3, (5, 5): 2},
            before=[(0, 0, (7, 5), 18)],
            frame=0.4,
        )
        before_bytes = _snapshot(game.s)
        draw_ordnance(game)
        self.assertEqual(_snapshot(game.s), before_bytes)

    def test_negative_fractional_frame_never_falls_back_to_frame_zero(self):
        frame = _frame([(0, 0, (8, 4), 18)], [((2, 2), 0, 12, False)])
        for value in (-0.01, -0.5, -1.9):
            with self.subTest(frame=value):
                game = _game(board={(2, 2): 0}, frames=[frame], frame=value)
                before_bytes = _snapshot(game.s)
                draw_ordnance(game)
                self.assertEqual(_snapshot(game.s), before_bytes)

    def test_only_current_frame_real_shots_are_used(self):
        target_a, target_b = (7, 4), (10, 7)
        metrics = _metrics()
        frame_a = _frame([(0, 0, target_a, 18)], [((2, 2), 0, 22, False)])
        frame_b = _frame([(1, 0, target_b, 18)], [((2, 2), 1, 22, False)])
        game = _game(
            board={(2, 2): 1},
            metrics=metrics,
            frames=[frame_a, frame_b],
            frame=1.25,
        )
        draw_ordnance(game)
        xy_a = art.center(target_a, metrics)
        xy_b = art.center(target_b, metrics)
        self.assertFalse(_pixels(game.s, _box(xy_a, 34)))
        self.assertTrue(_pixels(game.s, _box(xy_b, 34)))

        game2 = _game(
            board={(2, 2): 1},
            metrics=metrics,
            frames=[frame_a, frame_b],
            frame=0.25,
        )
        draw_ordnance(game2)
        self.assertTrue(_pixels(game2.s, _box(xy_a, 34)))
        self.assertFalse(_pixels(game2.s, _box(xy_b, 34)))

    def test_each_tower_uses_only_its_first_target(self):
        metrics = _metrics()
        target_a, target_b = (7, 4), (10, 8)
        before = [(0, 0, target_a, 18), (1, 1, target_b, 100)]
        # 狙击的重复记录：第二目标不得获得准星。
        sniper_game = _game(
            shots=[((2, 2), 0, 22, False), ((2, 2), 1, 22, False)],
            board={(2, 2): 1},
            before=before,
            frame=0.28,
            metrics=metrics,
        )
        draw_ordnance(sniper_game)
        self.assertTrue(_pixels(sniper_game.s, _box(art.center(target_a, metrics), 34)))
        self.assertFalse(_pixels(sniper_game.s, _box(art.center(target_b, metrics), 42)))

        # 迫击炮的溅射记录也共用塔格：第二目标不得获得碎石/重甲跳弹。
        mortar_game = _game(
            shots=[((3, 3), 0, 28, False), ((3, 3), 1, 19, False)],
            board={(3, 3): 2},
            before=before,
            frame=0.46,
            metrics=metrics,
        )
        draw_ordnance(mortar_game)
        self.assertTrue(_pixels(mortar_game.s, _box(art.center(target_a, metrics), 42)))
        self.assertFalse(_pixels(mortar_game.s, _box(art.center(target_b, metrics), 42)))

    def test_mg_ejects_brass_casings_outward_with_phase(self):
        tower_cell, target_cell = (2, 2), (8, 4)
        early, metrics = _scene(tower_cell, 0, target_cell, 0, 0.05)
        late, _ = _scene(tower_cell, 0, target_cell, 0, 0.85)
        tower_xy = art.center(tower_cell, metrics)
        target_xy = art.center(target_cell, metrics)
        early_pixels = _pixels(early.s)
        late_pixels = _pixels(late.s)
        self.assertTrue(early_pixels)
        self.assertTrue(_has_color(early_pixels, BRASS) or _has_color(early_pixels, BRASS_LIGHT))
        self.assertTrue(_has_color(late_pixels, BRASS))
        self.assertTrue(_has_color(late_pixels, BRASS_LIGHT))
        early_reach = max(
            ((x - tower_xy[0]) ** 2 + (y - tower_xy[1]) ** 2) ** 0.5 for x, y, _ in early_pixels
        )
        late_reach = max(
            ((x - tower_xy[0]) ** 2 + (y - tower_xy[1]) ** 2) ** 0.5 for x, y, _ in late_pixels
        )
        self.assertGreater(late_reach, early_reach + 10.0)
        self.assertFalse(_pixels(late.s, _box(target_xy, 34)))
        self.assertTrue(_corridor_is_blank(late.s, tower_xy, target_xy))

    def test_sniper_reticle_shrinks_monotonically_with_frame_fraction(self):
        tower_cell, target_cell = (2, 5), (8, 5)
        widths = []
        for phase in (0.05, 0.40, 0.95):
            game, metrics = _scene(tower_cell, 1, target_cell, 0, phase)
            target_xy = art.center(target_cell, metrics)
            pixels = _pixels(game.s, _box(target_xy, 42))
            self.assertTrue(pixels)
            self.assertTrue(_has_color(pixels, CYAN))
            x0, y0, x1, y1 = _bbox(pixels)
            widths.append(x1 - x0 + 1)
        self.assertGreater(widths[0], widths[1])
        self.assertGreater(widths[1], widths[2])
        self.assertGreaterEqual(widths[0] - widths[2], 12)

    def test_mortar_impact_scatters_rocks_only_at_target(self):
        tower_cell, target_cell, phase = (2, 2), (8, 5), 0.55
        game, metrics = _scene(tower_cell, 2, target_cell, 0, phase)
        tower_xy = art.center(tower_cell, metrics)
        target_xy = art.center(target_cell, metrics)
        pixels = _pixels(game.s, _box(target_xy, 48))
        self.assertGreater(len(pixels), 20)
        self.assertTrue(_has_color(pixels, ROCK))
        self.assertTrue(_has_color(pixels, ROCK_LIGHT) or _has_color(pixels, ROCK_DARK))
        far = max(((x - target_xy[0]) ** 2 + (y - target_xy[1]) ** 2) ** 0.5 for x, y, _ in pixels)
        self.assertLessEqual(far, 46.0)
        self.assertTrue(_corridor_is_blank(game.s, tower_xy, target_xy))

        other, _ = _scene(tower_cell, 2, target_cell, 0, 0.18)
        self.assertNotEqual(_snapshot(game.s), _snapshot(other.s))

    def test_heavy_target_gets_local_ricochet_for_all_tower_kinds(self):
        tower_cell, target_cell, phase = (2, 2), (8, 6), 0.42
        metrics = _metrics()
        target_xy = art.center(target_cell, metrics)
        tower_xy = art.center(tower_cell, metrics)
        for tower_kind in (0, 1, 2):
            with self.subTest(tower_kind=tower_kind):
                game, _ = _scene(tower_cell, tower_kind, target_cell, 1, phase)
                pixels = _pixels(game.s, _box(target_xy, 44))
                self.assertTrue(pixels)
                self.assertTrue(_has_color(pixels, STEEL))
                self.assertTrue(_has_color(pixels, GOLD) or _has_color(pixels, GOLD_LIGHT))
                far = max(
                    ((x - target_xy[0]) ** 2 + (y - target_xy[1]) ** 2) ** 0.5 for x, y, _ in pixels
                )
                self.assertLessEqual(far, 46.0)
                self.assertTrue(_corridor_is_blank(game.s, tower_xy, target_xy))

        scout, _ = _scene(tower_cell, 0, target_cell, 0, phase)
        self.assertFalse(_pixels(scout.s, _box(target_xy, 44)))

    def test_shadow_target_gets_phase_particles_driven_by_fraction(self):
        tower_cell, target_cell = (2, 2), (8, 6)
        metrics = _metrics()
        target_xy = art.center(target_cell, metrics)
        tower_xy = art.center(tower_cell, metrics)
        first, _ = _scene(tower_cell, 0, target_cell, 2, 0.22)
        second, _ = _scene(tower_cell, 0, target_cell, 2, 0.72)
        for game in (first, second):
            pixels = _pixels(game.s, _box(target_xy, 44))
            self.assertTrue(pixels)
            self.assertTrue(_has_color(pixels, VIOLET))
            self.assertTrue(_has_color(pixels, CYAN))
            self.assertTrue(_corridor_is_blank(game.s, tower_xy, target_xy))
        self.assertNotEqual(_snapshot(first.s), _snapshot(second.s))

        scout, _ = _scene(tower_cell, 0, target_cell, 0, 0.22)
        self.assertFalse(_pixels(scout.s, _box(target_xy, 44)))

    def test_no_second_trajectory_between_tower_and_target(self):
        metrics = _metrics()
        tower_cell, target_cell = (2, 2), (10, 8)
        tower_xy = art.center(tower_cell, metrics)
        target_xy = art.center(target_cell, metrics)
        for tower_kind in (0, 1, 2):
            for target_kind in (0, 1, 2):
                with self.subTest(tower=tower_kind, target=target_kind):
                    game, _ = _scene(tower_cell, tower_kind, target_cell, target_kind, 0.5)
                    self.assertTrue(_corridor_is_blank(game.s, tower_xy, target_xy))
                    has_detail = bool(_pixels(game.s, _box(tower_xy, 48))) or bool(
                        _pixels(game.s, _box(target_xy, 44))
                    )
                    self.assertTrue(has_detail)

    def test_all_positions_are_derived_from_art_center(self):
        metrics = _metrics()
        board = {(2, 2): 0, (3, 4): 1, (2, 7): 2}
        before = [(0, 0, (8, 3), 18), (1, 1, (9, 5), 100), (2, 2, (8, 8), 26)]
        shots = [((2, 2), 0, 12, False), ((3, 4), 1, 31, False), ((2, 7), 2, 28, False)]
        game = _game(shots=shots, board=board, before=before, frame=0.45, metrics=metrics)
        with patch("emberhold.ordnance.art.center", wraps=art.center) as mocked:
            draw_ordnance(game)
        called = [(call.args[0], call.args[1]) for call in mocked.call_args_list]
        expected = list(board) + [entry[2] for entry in before]
        self.assertEqual({cell for cell, _ in called}, set(expected))
        self.assertTrue(all(given_metrics is metrics for _, given_metrics in called))

    def test_frame_fraction_only_and_backward_scrub_has_no_accumulation(self):
        metrics = _metrics()
        board = {(2, 2): 0, (3, 4): 1, (2, 7): 2}
        before = (
            (0, 0, (8, 3), 18),
            (1, 1, (9, 5), 100),
            (2, 2, (8, 8), 26),
            (3, 1, (7, 9), 80),
        )
        shots = (
            ((2, 2), 0, 12, False),
            ((3, 4), 1, 31, False),
            ((2, 7), 2, 17, False),
            ((3, 4), 3, 31, False),
        )
        shared_frame = SimpleNamespace(before=before, shots=shots)
        frames = [shared_frame] * 10
        battle = SimpleNamespace(board=dict(board), result=SimpleNamespace(frames=frames))
        game = SimpleNamespace(s=pg.Surface((560, 430)), metrics=metrics, frame=4.35, battle=battle)
        board_snapshot = copy.deepcopy(battle.board)
        before_repr = repr(shared_frame.before)
        shots_repr = repr(shared_frame.shots)
        attrs = set(vars(game))
        metrics_vars = dict(vars(metrics))

        draw_ordnance(game)
        first = _snapshot(game.s)
        game.s = pg.Surface((560, 430))
        game.frame = 7.35  # 相同小数相位但不同整数拍，结果必须完全一致。
        draw_ordnance(game)
        self.assertEqual(_snapshot(game.s), first)

        game.s = pg.Surface((560, 430))
        game.frame = 4.80
        draw_ordnance(game)
        forward = _snapshot(game.s)
        self.assertNotEqual(forward, first)

        # 前放 -> 倒回 -> 再前放，每一步都只由当前小数相位决定，不残留旧轨迹。
        game.s = pg.Surface((560, 430))
        game.frame = 4.80
        draw_ordnance(game)
        game.s.fill(BLANK)
        game.frame = 4.20
        draw_ordnance(game)
        backward = _snapshot(game.s)
        game.s.fill(BLANK)
        game.frame = 4.80
        draw_ordnance(game)
        self.assertEqual(_snapshot(game.s), forward)
        self.assertNotEqual(backward, forward)

        self.assertEqual(game.frame, 4.80)
        self.assertEqual(battle.board, board_snapshot)
        self.assertEqual(repr(shared_frame.before), before_repr)
        self.assertEqual(repr(shared_frame.shots), shots_repr)
        self.assertEqual(len(battle.result.frames), 10)
        self.assertIs(battle.result.frames[0], shared_frame)
        self.assertEqual(set(vars(game)), attrs)
        self.assertEqual(vars(metrics), metrics_vars)

    def test_particle_and_tower_limits_are_bounded(self):
        budget = _ParticleBudget(3)
        self.assertEqual([budget.take() for _ in range(5)], [True, True, True, False, False])
        self.assertEqual(MAX_DETAIL_PARTICLES, 96)
        self.assertGreaterEqual(CASINGS_PER_MG, 1)
        self.assertGreaterEqual(CHIPS_PER_MORTAR, 1)
        self.assertGreaterEqual(SPARKS_PER_RICOCHET, 1)
        self.assertGreaterEqual(MOTES_PER_SHADOW, 1)

        positions = [(1 + index % 10, 1 + index // 10) for index in range(50)]
        board = {pos: 0 for pos in positions}
        frame = _frame([(0, 0, (12, 10), 18)], [(pos, 0, 12, False) for pos in positions])
        selected = _select_shots(frame, board)
        self.assertLessEqual(len(selected), MAX_TOWERS_PER_FRAME)
        self.assertEqual(len({shot.tower_cell for shot in selected}), len(selected))

        # 50 座机枪同拍开火时，全帧粒子预算仍把实际像素规模压在低上限内。
        metrics = SimpleNamespace(x=10, y=10, cell=20, scale=20 / 32, size=12, half=10)
        big = _game(
            shots=[(pos, 0, 12, False) for pos in positions],
            board=board,
            before=[(0, 0, (12, 10), 18)],
            frame=0.85,
            metrics=metrics,
            size=(300, 220),
        )
        draw_ordnance(big)
        drawn = _pixels(big.s)
        self.assertTrue(drawn)
        self.assertLess(len(drawn), 15000)


if __name__ == "__main__":
    unittest.main()
