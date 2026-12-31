"""无窗口针对性测试：棋盘仪式粒子（胜利金色烟花 / 失败炉心坍缩 / 普通波粒子）。

全部用轻量替身驱动 ``draw_ceremony``，不导入、不实例化正在并发开发的 ``game.py``。
"""

import copy
import inspect
import math
import os
import random
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame as pg

from emberhold import ceremony
from emberhold.layout import MAP_PANEL, MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN

W, H = 1280, 800
BOARD = pg.Rect(*MAP_PANEL)  # (16, 70, 716, 700)
BG = (5, 7, 11)
_BG_ROW = bytes(BG) * W
_MAP_RECT_21 = pg.Rect(MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN, MAP_SPAN)  # 21×21 满铺
_GRID_16 = pg.Rect(128, 170, 512, 512)  # 16×16 居中槽位
_CORE_21 = (48 + (10 + 0.5) * 32, 90 + (10 + 0.5) * 32)  # 炉心格 (10,10) 像素中心
_CORE_16 = (128 + (8 + 0.5) * 32, 170 + (7 + 0.5) * 32)  # 炉心格 (8,7) 像素中心


def blank():
    surf = pg.Surface((W, H))
    surf.fill(BG)
    return surf


def make_game(
    kind="wave",
    *,
    size=21,
    core=(10, 10),
    metrics=True,
    surface=None,
    history=None,
    **overrides,
):
    """只带公开字段的 Game 替身；history 长度驱动终局推断。"""
    cell = 32 if size <= 21 else max(1, MAP_SPAN // size)
    span = cell * size
    margin = (MAP_SPAN - span) // 2
    spec = SimpleNamespace(size=size, core=core, budget=(8, 10, 12))
    data = {
        "s": blank() if surface is None else surface,
        "hp": 14,
        "end": False,
        "mode": "report",
        "spec": spec,
        "metrics": (
            SimpleNamespace(size=size, x=MAP_SLOT_X + margin, y=MAP_SLOT_Y + margin, cell=cell)
            if metrics
            else None
        ),
        "terrain": SimpleNamespace(seed=7, spec=spec),
        "history": [1] if history is None else history,
    }
    if kind == "victory":
        data.update(hp=7, end=True, history=[1, 2, 3])
    elif kind == "defeat":
        data.update(hp=0, end=True, history=[1, 2, 3])
    data.update(overrides)
    return SimpleNamespace(**data)


def analyze(surface):
    """统计棋盘面板内的变化像素、包围盒、质心及色相分类（纯 Python，无 numpy）。"""
    raw = pg.image.tobytes(surface, "RGB")
    stride = W * 3
    n = warm = cool = gold = bright = red = 0
    sum_x = sum_y = 0
    min_x = min_y = 10**9
    max_x = max_y = -1
    for y in range(BOARD.top, BOARD.bottom):
        row = raw[y * stride : (y + 1) * stride]
        for x in range(BOARD.left, BOARD.right):
            i = x * 3
            r, g, b = row[i], row[i + 1], row[i + 2]
            if r == BG[0] and g == BG[1] and b == BG[2]:
                continue
            n += 1
            sum_x += x
            sum_y += y
            if x < min_x:
                min_x = x
            if x > max_x:
                max_x = x
            if y < min_y:
                min_y = y
            if y > max_y:
                max_y = y
            total = r + g + b
            if total >= 330:
                bright += 1
                if r > b + 25:
                    warm += 1
                    if g > b + 10 and r >= g:
                        gold += 1
                elif b > r + 20 and b >= 150:
                    cool += 1
            if r > b + 40 and r >= 150:
                red += 1
    return {
        "count": n,
        "warm": warm,
        "cool": cool,
        "gold": gold,
        "bright": bright,
        "red": red,
        "cx": (sum_x / n) if n else None,
        "cy": (sum_y / n) if n else None,
        "bbox": (min_x, min_y, max_x, max_y) if n else None,
        "outside_clean": outside_clean(surface),
    }


def outside_clean(surface):
    """棋盘面板 (16,70,716,700) 之外的任何像素都必须保持底色。"""
    raw = pg.image.tobytes(surface, "RGB")
    stride = W * 3
    for y in range(H):
        row = raw[y * stride : (y + 1) * stride]
        if not (BOARD.top <= y < BOARD.bottom):
            if row != _BG_ROW:
                return False
            continue
        if row[: BOARD.left * 3] != bytes(BG) * BOARD.left:
            return False
        if row[BOARD.right * 3 :] != bytes(BG) * (W - BOARD.right):
            return False
    return True


def changed_only_within(surface, rect):
    """所有被改动的像素都必须落在 rect 内。"""
    raw = pg.image.tobytes(surface, "RGB")
    stride = W * 3
    for y in range(H):
        row = raw[y * stride : (y + 1) * stride]
        if not (rect.top <= y < rect.bottom):
            if row != _BG_ROW:
                return False
            continue
        if row[: rect.left * 3] != bytes(BG) * rect.left:
            return False
        if row[rect.right * 3 :] != bytes(BG) * (W - rect.right):
            return False
    return True


def render(game, t):
    ceremony.draw_ceremony(game, t)
    return game.s


class CeremonyApiTests(unittest.TestCase):
    """接口、时长常量与只读契约。"""

    def test_signature_is_game_and_elapsed(self):
        params = list(inspect.signature(ceremony.draw_ceremony).parameters)
        self.assertEqual(params, ["game", "elapsed"])

    def test_duration_is_exactly_two_point_six_seconds(self):
        self.assertAlmostEqual(ceremony.DURATION, 2.6, places=9)
        self.assertEqual(
            {ceremony.VICTORY, ceremony.DEFEAT, ceremony.WAVE}, {"victory", "defeat", "wave"}
        )

    def test_kind_classification_matrix(self):
        cases = [
            (make_game("victory"), ceremony.VICTORY),
            (make_game("defeat"), ceremony.DEFEAT),
            (make_game("wave"), ceremony.WAVE),
            (make_game("victory", hp=0, end=True), ceremony.DEFEAT),
            (make_game("wave", hp=-3, end=False), ceremony.DEFEAT),
            (make_game("wave", hp=3, end=True), ceremony.VICTORY),
            (SimpleNamespace(victory=True), ceremony.VICTORY),
            (SimpleNamespace(defeat=True, hp=10), ceremony.DEFEAT),
            (None, ceremony.WAVE),
        ]
        for game, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(ceremony.ceremony_kind(game), expected)

    def test_kind_falls_back_to_battle_damage_and_history(self):
        # 缺少 hp/end 字段时，用 battle.hp - result.damage 判定失败。
        lost = make_game("wave")
        del lost.hp, lost.end
        lost.battle = SimpleNamespace(hp=5, result=SimpleNamespace(damage=5))
        self.assertEqual(ceremony.ceremony_kind(lost), ceremony.DEFEAT)

        survived = make_game("wave")
        del survived.hp, survived.end
        survived.battle = SimpleNamespace(hp=5, result=SimpleNamespace(damage=2))
        self.assertEqual(ceremony.ceremony_kind(survived), ceremony.WAVE)

        finished = make_game("wave", history=[1, 2, 3])
        del finished.hp, finished.end
        finished.battle = SimpleNamespace(hp=5, result=SimpleNamespace(damage=0))
        self.assertEqual(ceremony.ceremony_kind(finished), ceremony.VICTORY)

    def test_elapsed_fallbacks_without_battle(self):
        game = make_game("wave")
        del game.hp, game.end
        game.battle = SimpleNamespace(hp=6, result=None)
        self.assertEqual(ceremony.ceremony_kind(game), ceremony.WAVE)

    def test_read_only_game_state_global_random_and_surface_identity(self):
        game = make_game("victory")
        game.board = {(1, 1): 1, (4, 5): 2, (9, 9): 3}
        game.battle = {"hp": 7, "result": {"damage": 0}, "decision": {"team": [(0, 0)]}}
        game.extra = ["不变量"]
        surface = game.s
        before = copy.deepcopy({k: v for k, v in vars(game).items() if k != "s"})
        rng_state = random.getstate()
        for kind, times in (
            ("victory", (0.0, 0.5, 1.4, 2.6)),
            ("defeat", (0.3, 0.9, 1.5)),
            ("wave", (0.4, 1.2, 2.5)),
        ):
            data = {"hp": 14, "end": False}
            if kind == "victory":
                data = {"hp": 7, "end": True}
            elif kind == "defeat":
                data = {"hp": 0, "end": True}
            game.hp, game.end = data["hp"], data["end"]
            for t in times:
                ceremony.draw_ceremony(game, t)
            after = copy.deepcopy({k: v for k, v in vars(game).items() if k != "s"})
            # 还原辅助字段后再比对，确保所有调用都未改动替身数据。
            self.assertEqual(after["board"], before["board"])
            self.assertEqual(after["battle"], before["battle"])
            self.assertEqual(after["spec"].__dict__, before["spec"].__dict__)
            self.assertEqual(after["metrics"].__dict__, before["metrics"].__dict__)
            self.assertEqual(after["history"], before["history"])
            self.assertEqual(after["extra"], before["extra"])
        self.assertIs(game.s, surface)
        self.assertEqual(random.getstate(), rng_state)

    def test_module_has_no_game_import(self):
        root = Path(__file__).resolve().parents[1]
        for source_path in (Path(ceremony.__file__), Path(__file__)):
            tree = source_path.read_text(encoding="utf-8")
            for line in tree.splitlines():
                stripped = line.strip()
                self.assertFalse(stripped.startswith(("from .game", "from emberhold.game")))
                self.assertNotEqual(stripped, "import emberhold.game")
        env = dict(os.environ)
        env.update(
            {
                "SDL_VIDEODRIVER": "dummy",
                "SDL_AUDIODRIVER": "dummy",
                "PYGAME_HIDE_SUPPORT_PROMPT": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        code = (
            "import sys; import emberhold.ceremony; "
            "assert 'emberhold.game' not in sys.modules, sorted(sys.modules)"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class CeremonyBoardBoundaryTests(unittest.TestCase):
    """棋盘矩形 (16,70,716,700) 裁剪、尺寸适配与硬化边界。"""

    def test_every_variant_stays_inside_board_panel(self):
        for kind in ("victory", "defeat", "wave"):
            for t in (0.05, 0.4, 0.9, 1.5, 2.1):
                with self.subTest(kind=kind, t=t):
                    game = make_game(kind)
                    render(game, t)
                    self.assertTrue(outside_clean(game.s))

    def test_changed_pixels_stay_inside_21_grid_and_16_grid(self):
        game21 = make_game("victory")
        render(game21, 1.2)
        self.assertTrue(changed_only_within(game21.s, _MAP_RECT_21))
        stats = analyze(game21.s)
        self.assertIsNotNone(stats["bbox"])
        self.assertGreaterEqual(stats["bbox"][0], _MAP_RECT_21.left)
        self.assertLess(stats["bbox"][2], _MAP_RECT_21.right)
        self.assertGreaterEqual(stats["bbox"][1], _MAP_RECT_21.top)
        self.assertLess(stats["bbox"][3], _MAP_RECT_21.bottom)

        for metrics in (True, False):
            with self.subTest(metrics=metrics):
                game16 = make_game("defeat", size=16, core=(8, 7), metrics=metrics)
                render(game16, 0.5)
                self.assertTrue(changed_only_within(game16.s, _GRID_16))
                self.assertTrue(outside_clean(game16.s))

    def test_fallback_without_metrics_or_spec_stays_in_map_slot(self):
        game = SimpleNamespace(s=blank(), hp=0, end=True)
        render(game, 0.5)
        self.assertTrue(changed_only_within(game.s, _MAP_RECT_21))
        self.assertTrue(outside_clean(game.s))
        self.assertGreater(analyze(game.s)["count"], 0)

    def test_16x16_collapse_is_centered_on_core(self):
        for metrics in (True, False):
            with self.subTest(metrics=metrics):
                game = make_game("defeat", size=16, core=(8, 7), metrics=metrics)
                render(game, 0.4)
                stats = analyze(game.s)
                self.assertIsNotNone(stats["cx"])
                self.assertLess(
                    math.hypot(stats["cx"] - _CORE_16[0], stats["cy"] - _CORE_16[1]), 25
                )

    def test_negative_end_and_bad_elapsed_do_not_touch_surface(self):
        game = make_game("victory")
        baseline = pg.image.tobytes(game.s, "RGB")
        for bad in (-0.01, -5.0, 2.6, 2.61, 9.0, float("nan"), float("inf"), None, "x"):
            with self.subTest(bad=bad):
                ceremony.draw_ceremony(game, bad)
                self.assertEqual(pg.image.tobytes(game.s, "RGB"), baseline)

    def test_missing_surface_or_tiny_surface_is_safe_noop(self):
        game = SimpleNamespace(hp=0, end=True)
        ceremony.draw_ceremony(game, 0.5)  # 无 s 字段不报错
        tiny = SimpleNamespace(s=pg.Surface((4, 4)), hp=0, end=True)
        before = pg.image.tobytes(tiny.s, "RGB")
        ceremony.draw_ceremony(tiny, 0.5)
        self.assertEqual(pg.image.tobytes(tiny.s, "RGB"), before)
        ceremony.draw_ceremony(None, 0.5)


class CeremonyDurationTests(unittest.TestCase):
    """整段仪式严格 2.6 秒，到点后不落笔。"""

    def test_hard_stop_at_two_point_six_seconds_for_all_variants(self):
        for kind in ("victory", "defeat", "wave"):
            game = make_game(kind)
            expected = pg.image.tobytes(game.s, "RGB")
            for t in (2.6, 2.6001, 2.7, 3.2, 10.0, 600.0):
                with self.subTest(kind=kind, t=t):
                    ceremony.draw_ceremony(game, t)
                    self.assertEqual(pg.image.tobytes(game.s, "RGB"), expected)

    def test_still_visible_just_before_deadline(self):
        for kind in ("victory", "defeat", "wave"):
            with self.subTest(kind=kind):
                game = make_game(kind)
                render(game, 2.45)
                self.assertGreater(analyze(game.s)["count"], 0)

    def test_effect_changes_over_time_and_is_deterministic(self):
        for kind in ("victory", "defeat", "wave"):
            with self.subTest(kind=kind):
                first = render(make_game(kind), 0.7)
                second = render(make_game(kind), 0.7)
                self.assertEqual(pg.image.tobytes(first, "RGB"), pg.image.tobytes(second, "RGB"))
                later = render(make_game(kind), 1.5)
                self.assertNotEqual(pg.image.tobytes(first, "RGB"), pg.image.tobytes(later, "RGB"))


class CeremonyVictoryTests(unittest.TestCase):
    """胜利：金色烟花。"""

    def test_victory_draws_only_golden_warm_pixels(self):
        for t in (0.4, 0.7, 1.0, 1.4, 1.8):
            with self.subTest(t=t):
                stats = analyze(render(make_game("victory"), t))
                self.assertGreater(stats["warm"], 40)
                self.assertEqual(stats["cool"], 0)
                self.assertEqual(stats["gold"], stats["warm"])
                self.assertGreaterEqual(stats["warm"], stats["bright"] * 0.75)

    def test_victory_fireworks_spread_across_board(self):
        stats = analyze(render(make_game("victory"), 1.4))
        min_x, min_y, max_x, max_y = stats["bbox"]
        self.assertGreater(max_x - min_x, 400)
        self.assertGreater(max_y - min_y, 300)
        self.assertGreater(stats["bright"], 500)

    def test_victory_overrides_final_hp_and_ignores_wave_particles(self):
        # 终局且炉心存活 -> 烟花；同样的 hp 但未终局 -> 普通波粒子。
        won = analyze(render(make_game("victory"), 1.0))
        self.assertEqual(won["cool"], 0)
        end_won = analyze(render(make_game("wave", hp=7, end=True), 1.0))
        self.assertEqual(end_won["cool"], 0)
        ongoing = analyze(render(make_game("wave", hp=7, end=False), 1.0))
        self.assertGreater(ongoing["cool"], 10)

    def test_victory_visible_from_launch_to_fade(self):
        for t in (0.05, 0.25, 0.6, 1.2, 1.8, 2.3, 2.45):
            with self.subTest(t=t):
                self.assertGreater(analyze(render(make_game("victory"), t))["count"], 0)


class CeremonyDefeatTests(unittest.TestCase):
    """失败：炉心坍缩（向心漩涡 -> 坍缩闪光 -> 冲击波与碎屑）。"""

    def test_implosion_phase_is_concentrated_on_core(self):
        for t in (0.3, 0.6, 0.8):
            with self.subTest(t=t):
                stats = analyze(render(make_game("defeat"), t))
                self.assertGreater(stats["count"], 1000)
                self.assertLess(
                    math.hypot(stats["cx"] - _CORE_21[0], stats["cy"] - _CORE_21[1]), 12
                )
                self.assertGreater(stats["warm"], 100)
                self.assertGreater(stats["red"], 100)
                min_x, min_y, max_x, max_y = stats["bbox"]
                self.assertLess(max(max_x - min_x, max_y - min_y), 500)

    def test_collapse_flash_and_shockwave_radiate_from_core(self):
        early = analyze(render(make_game("defeat"), 0.9))
        mid = analyze(render(make_game("defeat"), 1.25))
        late = analyze(render(make_game("defeat"), 1.6))
        self.assertGreater(early["warm"], 500)
        self.assertGreater(mid["cool"], 30)
        self.assertGreater(mid["red"], 50)
        self.assertGreater(late["count"], 1000)
        for stats in (early, mid, late):
            self.assertLess(math.hypot(stats["cx"] - _CORE_21[0], stats["cy"] - _CORE_21[1]), 30)
        # 冲击波半径随时间外扩。
        width_early = early["bbox"][2] - early["bbox"][0]
        width_mid = mid["bbox"][2] - mid["bbox"][0]
        width_late = late["bbox"][2] - late["bbox"][0]
        self.assertGreater(width_mid, width_early)
        self.assertGreater(width_late, width_mid)

    def test_defeat_is_not_golden_fireworks(self):
        collapse = analyze(render(make_game("defeat"), 1.25))
        fireworks = analyze(render(make_game("victory"), 1.25))
        self.assertGreater(collapse["cool"], 30)
        self.assertEqual(fireworks["cool"], 0)
        self.assertGreater(collapse["red"], 50)

    def test_defeat_via_battle_damage_fallback_renders_collapse(self):
        game = make_game("wave")
        del game.hp, game.end
        game.battle = SimpleNamespace(hp=5, result=SimpleNamespace(damage=5))
        stats = analyze(render(game, 0.6))
        self.assertLess(math.hypot(stats["cx"] - _CORE_21[0], stats["cy"] - _CORE_21[1]), 12)
        self.assertGreater(stats["red"], 100)


class CeremonyWaveTests(unittest.TestCase):
    """普通波：暖金与青色微粒，柔和而克制。"""

    def test_wave_particles_mix_warm_gold_and_cyan(self):
        for t in (0.4, 0.7, 1.0, 1.3):
            with self.subTest(t=t):
                stats = analyze(render(make_game("wave"), t))
                self.assertGreater(stats["warm"], 15)
                self.assertGreater(stats["cool"], 15)
                self.assertGreater(stats["count"], 1000)

    def test_wave_particles_spread_over_board_without_firework_surge(self):
        stats = analyze(render(make_game("wave"), 1.0))
        min_x, min_y, max_x, max_y = stats["bbox"]
        self.assertGreater(max_x - min_x, 350)
        self.assertGreater(max_y - min_y, 300)
        # 普通波是弥漫小微粒，不像烟花那样出现成片高亮爆发。
        self.assertLess(stats["bright"], 900)

    def test_wave_via_battle_fallback_renders_particles(self):
        game = make_game("wave")
        del game.hp, game.end
        game.battle = SimpleNamespace(hp=5, result=SimpleNamespace(damage=2))
        stats = analyze(render(game, 0.8))
        self.assertGreater(stats["warm"], 15)
        self.assertGreater(stats["cool"], 10)

    def test_unfinished_run_with_positive_hp_is_wave(self):
        stats = analyze(render(make_game("wave", hp=1, end=False), 0.8))
        self.assertGreater(stats["cool"], 10)
        self.assertGreater(stats["warm"], 10)


class CeremonyNoTextTests(unittest.TestCase):
    """不绘制任何文字：字体 API 全部禁用时三种仪式仍正常出图。"""

    def test_no_font_or_text_api_is_touched(self):
        bomb = mock.Mock(side_effect=AssertionError("draw_ceremony 不允许调用字体/文字 API"))
        patches = [
            mock.patch.object(pg.font, "Font", bomb),
            mock.patch.object(pg.font, "SysFont", bomb),
            mock.patch.object(pg.font, "match_font", bomb),
            mock.patch.object(pg.font, "get_fonts", bomb),
            mock.patch.object(pg.font, "init", bomb),
        ]
        try:
            import emberhold.art as art
        except Exception:  # pragma: no cover - 字体模块不可用时仅保留 pygame 补丁
            art = None
        if art is not None:
            patches.extend(
                [
                    mock.patch.object(art, "txt", bomb),
                    mock.patch.object(art, "label", bomb),
                    mock.patch.object(art, "font", bomb),
                    mock.patch.object(art, "truncate_text", bomb),
                ]
            )
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        for kind in ("victory", "defeat", "wave"):
            for t in (0.2, 0.9, 1.6, 2.3):
                with self.subTest(kind=kind, t=t):
                    stats = analyze(render(make_game(kind), t))
                    self.assertGreater(stats["count"], 0)
        bomb.assert_not_called()

    def test_module_source_contains_no_text_calls(self):
        source = Path(ceremony.__file__).read_text(encoding="utf-8")
        for token in ("art.txt", "art.label", "font.", "pg.font", "draw_text", "SysFont"):
            self.assertNotIn(token, source)


if __name__ == "__main__":
    unittest.main()
