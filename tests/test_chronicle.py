"""chronicle 模块的无窗口针对性单元测试。

仅用 SimpleNamespace 鸭子类型夹具，不依赖 game.py、模拟器或 AI 模块，也不读取用户数据。
"""

import copy
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from emberhold.chronicle import events, honors
from emberhold.config import SNIPER_CORE_SAVE_STEPS

ROOT = Path(__file__).resolve().parents[1]


def make_frame(
    *,
    before=(),
    shots=(),
    after=None,
    leaks=(),
    waiting=frozenset(),
    before_steps=None,
):
    return SimpleNamespace(
        before=list(before),
        shots=list(shots),
        after=dict(after or {}),
        events=list(leaks),
        waiting=frozenset(waiting),
        before_steps=dict(before_steps) if before_steps is not None else None,
    )


def make_battle(*, frames=(), board=None, team=(), hp=20, damage=0, leaks=0):
    return SimpleNamespace(
        board=dict(board or {}),
        decision=SimpleNamespace(team=tuple(team)),
        result=SimpleNamespace(frames=list(frames), damage=damage, leaks=leaks),
        hp=hp,
    )


def order(kind, path, delay=0, rally=0):
    return (kind, tuple(path), delay, rally)


class ChronicleTestCase(unittest.TestCase):
    def assert_valid_events(self, result):
        self.assertIsInstance(result, dict)
        self.assertEqual(list(result), sorted(result))
        for tick, labels in result.items():
            self.assertIsInstance(tick, int)
            self.assertIsInstance(labels, tuple)
            self.assertEqual(len(labels), len(set(labels)))
            for label in labels:
                self.assertIsInstance(label, str)
                self.assertTrue(1 <= len(label) <= 6, label)
                self.assertTrue(all("\u4e00" <= ch <= "\u9fff" for ch in label), label)


class EventsTests(ChronicleTestCase):
    def test_first_fire_and_first_kill_only_once(self):
        path = ((0, 0), (1, 0), (2, 0), (3, 0))
        team = (order(0, path), order(0, path, delay=3))
        frames = [
            make_frame(
                before=[(0, 0, path[0], 18)],
                after={0: (path[1], 18, 2)},
                before_steps={0: 0},
            ),
            make_frame(
                before=[(0, 0, path[1], 18)],
                shots=[((0, 0), 0, 12, False)],
                after={0: (path[2], 6, 1)},
                before_steps={0: 1},
            ),
            make_frame(
                before=[(0, 0, path[2], 6)],
                shots=[((0, 0), 0, 12, True)],
                after={},
                before_steps={0: 2},
            ),
            make_frame(
                before=[(1, 0, path[0], 18)],
                shots=[((0, 0), 1, 12, True)],
                after={},
                before_steps={1: 0},
            ),
        ]
        battle = make_battle(frames=frames, board={(0, 0): 0}, team=team)
        result = events(battle)
        self.assertNotIn(0, result)
        self.assertEqual(result[1], ("首次开火",))
        self.assertEqual(result[2], ("首杀",))
        self.assertNotIn(3, result)
        self.assert_valid_events(result)
        self.assertEqual(events(make_battle(frames=[])), {})

    def test_real_waiting_and_release_only_once(self):
        path = ((0, 0), (1, 0), (2, 0), (3, 0), (4, 0))
        team = (order(0, path, 0, 1), order(0, path, 0, 1))
        frames = [
            make_frame(
                before=[(0, 0, path[0], 18), (1, 0, path[0], 18)],
                after={0: (path[1], 18, 3), 1: (path[1], 18, 3)},
                waiting={0, 1},
                before_steps={0: 0, 1: 0},
            ),
            make_frame(
                before=[(0, 0, path[1], 18), (1, 0, path[1], 18)],
                after={0: (path[1], 18, 3), 1: (path[1], 18, 3)},
                waiting={0, 1},
                before_steps={0: 1, 1: 1},
            ),
            make_frame(
                before=[(0, 0, path[1], 18), (1, 0, path[1], 18)],
                after={0: (path[2], 18, 2), 1: (path[2], 18, 2)},
                before_steps={0: 1, 1: 1},
            ),
            make_frame(
                before=[(0, 0, path[2], 18), (1, 0, path[2], 18)],
                after={0: (path[3], 18, 1), 1: (path[3], 18, 1)},
                before_steps={0: 2, 1: 2},
            ),
        ]
        result = events(make_battle(frames=frames, team=team))
        self.assertEqual(result[0], ("集结等待",))
        self.assertNotIn(1, result)
        self.assertEqual(result[2], ("集结释放",))
        self.assertNotIn(3, result)
        self.assert_valid_events(result)

    def test_rally_order_without_real_waiting_gets_no_rally_label(self):
        path = ((0, 0), (1, 0), (2, 0))
        team = (order(0, path, 0, 1), order(0, path, 0, 1))
        frame = make_frame(
            before=[(0, 0, path[0], 18), (1, 0, path[0], 18)],
            after={0: (path[1], 18, 1), 1: (path[1], 18, 1)},
            before_steps={0: 0, 1: 0},
        )
        result = events(make_battle(frames=[frame], team=team))
        self.assertEqual(result, {})

    def test_heavy_parity_pause_does_not_fake_release(self):
        path = ((0, 0), (1, 0), (2, 0))
        team = (order(1, path, 0, 1), order(1, path, 0, 1))
        frames = [
            make_frame(
                before=[(0, 1, path[0], 110), (1, 1, path[0], 110)],
                after={0: (path[1], 110, 1), 1: (path[1], 110, 1)},
                waiting={0, 1},
                before_steps={0: 0, 1: 0},
            ),
            make_frame(
                before=[(0, 1, path[1], 110), (1, 1, path[1], 110)],
                after={0: (path[1], 110, 1), 1: (path[1], 110, 1)},
                before_steps={0: 1, 1: 1},
            ),
            make_frame(
                before=[(0, 1, path[1], 110), (1, 1, path[1], 110)],
                after={0: (path[2], 110, 0), 1: (path[2], 110, 0)},
                before_steps={0: 1, 1: 1},
            ),
        ]
        result = events(make_battle(frames=frames, team=team))
        self.assertEqual(result, {0: ("集结等待",), 2: ("集结释放",)})

    def test_wraith_jumps_two_cells_over_barricade(self):
        path = ((0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0), (6, 0))
        barricade = path[2]
        team = (order(2, path),)
        frames = [
            make_frame(
                before=[(0, 2, path[1], 26)],
                after={0: (path[3], 26, 3)},
                before_steps={0: 1},
            ),
            make_frame(
                before=[(0, 2, path[3], 26)],
                after={0: (path[5], 26, 1)},
                before_steps={0: 3},
            ),
        ]
        battle = make_battle(frames=frames, board={barricade: 3}, team=team)
        result = events(battle)
        self.assertEqual(result, {0: ("幽影穿障",)})
        self.assert_valid_events(result)

    def test_wraith_crossing_without_before_steps_uses_before_position(self):
        path = ((0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0), (6, 0))
        frame = make_frame(
            before=[(0, 2, path[1], 26)],
            after={0: (path[3], 26, 3)},
        )
        battle = make_battle(frames=[frame], board={path[2]: 3}, team=(order(2, path),))
        self.assertEqual(events(battle), {0: ("幽影穿障",)})

    def test_wraith_no_false_pass(self):
        path = ((0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0), (6, 0))
        barricade = path[2]
        scout_frame = make_frame(
            before=[(0, 0, path[1], 18)],
            after={0: (path[3], 18, 3)},
            before_steps={0: 1},
        )
        scout_battle = make_battle(
            frames=[scout_frame],
            board={barricade: 3},
            team=(order(0, path),),
        )
        self.assertEqual(events(scout_battle), {})
        killed_wraith = make_frame(
            before=[(0, 2, path[1], 26)],
            after={},
            before_steps={0: 1},
        )
        killed_battle = make_battle(
            frames=[killed_wraith],
            board={barricade: 3},
            team=(order(2, path),),
        )
        self.assertEqual(events(killed_battle), {})
        before_reach = make_frame(
            before=[(0, 2, path[0], 26)],
            after={0: (path[1], 26, 5)},
            before_steps={0: 0},
        )
        early_battle = make_battle(
            frames=[before_reach],
            board={barricade: 3},
            team=(order(2, path),),
        )
        self.assertEqual(events(early_battle), {})
        jump_frame = make_frame(
            before=[(0, 2, path[1], 26)],
            after={0: (path[3], 26, 3)},
            before_steps={0: 1},
        )
        no_barricade = make_battle(
            frames=[jump_frame],
            board={},
            team=(order(2, path),),
        )
        self.assertEqual(events(no_barricade), {})

    def test_mortar_multi_target_and_multi_kill(self):
        mortar_a = (5, 5)
        mortar_b = (6, 6)
        frames = [
            make_frame(shots=[(mortar_a, 0, 28, True), (mortar_a, 1, 19, True)]),
            make_frame(shots=[(mortar_a, 2, 28, False), (mortar_a, 0, 19, False)]),
            make_frame(shots=[(mortar_a, 2, 28, True)]),
            make_frame(shots=[(mortar_a, 0, 28, True), (mortar_b, 1, 28, True)]),
            make_frame(shots=[(mortar_a, 0, 28, False), (mortar_a, 0, 19, False)]),
        ]
        battle = make_battle(frames=frames, board={mortar_a: 2, mortar_b: 2})
        result = events(battle)
        self.assertEqual(result[0], ("首次开火", "首杀", "迫击炮多目标", "迫击炮多杀"))
        self.assertEqual(result[1], ("迫击炮多目标",))
        self.assertNotIn(2, result)
        self.assertNotIn(3, result)
        self.assertNotIn(4, result)
        self.assert_valid_events(result)

    def test_sniper_rescue_kill_at_range_boundary(self):
        path = ((0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0))
        sniper = (5, 5)
        in_range_step = len(path) - 1 - SNIPER_CORE_SAVE_STEPS
        out_range_step = in_range_step - 1
        frames = [
            make_frame(
                before=[(0, 0, path[in_range_step], 18)],
                shots=[(sniper, 0, 22, True)],
                after={},
                before_steps={0: in_range_step},
            ),
            make_frame(
                before=[(1, 0, path[out_range_step], 18)],
                shots=[(sniper, 1, 22, True)],
                before_steps={1: out_range_step},
            ),
        ]
        battle = make_battle(frames=frames, board={sniper: 1}, team=(order(0, path),))
        result = events(battle)
        self.assertEqual(result[0], ("首次开火", "首杀", "救核击杀"))
        self.assertNotIn(1, result)
        self.assert_valid_events(result)

    def test_rescue_kill_falls_back_to_before_position_and_needs_facts(self):
        path = ((0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 0))
        sniper = (5, 5)
        in_range_step = len(path) - 1 - SNIPER_CORE_SAVE_STEPS
        fallback_frame = make_frame(
            before=[(0, 0, path[in_range_step], 18)],
            shots=[(sniper, 0, 22, True)],
            after={},
        )
        fallback_battle = make_battle(
            frames=[fallback_frame],
            board={sniper: 1},
            team=(order(0, path),),
        )
        self.assertIn("救核击杀", events(fallback_battle)[0])
        mg_battle = make_battle(
            frames=[fallback_frame],
            board={sniper: 0},
            team=(order(0, path),),
        )
        self.assertNotIn("救核击杀", events(mg_battle).get(0, ()))
        nonkill_frame = make_frame(
            before=[(0, 0, path[in_range_step], 18)],
            shots=[(sniper, 0, 22, False)],
            after={0: (path[in_range_step], 18, 3)},
            before_steps={0: in_range_step},
        )
        nonkill_battle = make_battle(
            frames=[nonkill_frame],
            board={sniper: 1},
            team=(order(0, path),),
        )
        self.assertNotIn("救核击杀", events(nonkill_battle).get(0, ()))

    def test_breach_and_multi_gate_entry_same_tick(self):
        gate_a, gate_b = (0, 0), (0, 8)
        path_a = (gate_a, (1, 0), (2, 0))
        path_b = (gate_b, (1, 8), (2, 8))
        team = (
            order(0, path_a, delay=1),
            order(0, path_b, delay=1),
            order(0, path_a, delay=2),
            order(0, path_a, delay=1),
        )
        frames = [
            make_frame(),
            make_frame(
                before=[
                    (0, 0, gate_a, 18),
                    (1, 0, gate_b, 18),
                    (3, 0, gate_a, 18),
                ],
                leaks=[(0, 2), (1, 2), (3, 2)],
            ),
            make_frame(before=[(2, 0, gate_a, 18)]),
        ]
        result = events(make_battle(frames=frames, team=team))
        self.assertEqual(result, {1: ("突破", "多门入场")})
        self.assert_valid_events(result)

    def test_same_gate_entry_is_not_multi_gate(self):
        gate = (0, 0)
        path = (gate, (1, 0), (2, 0))
        team = (order(0, path, 0), order(0, path, 0))
        frame = make_frame(before=[(0, 0, gate, 18), (1, 0, gate, 18)])
        self.assertEqual(events(make_battle(frames=[frame], team=team)), {})


class HonorsTests(ChronicleTestCase):
    def test_zero_loss_and_intercept_from_result_facts(self):
        zero = make_battle(hp=20, damage=0, leaks=0)
        self.assertEqual(honors([zero], 0), ("零损", "拦截"))
        hit = make_battle(hp=20, damage=3, leaks=1)
        self.assertEqual(honors([hit], 0), ())

    def test_single_hp_honor(self):
        self.assertEqual(honors([make_battle(hp=20, damage=19, leaks=1)], 0), ("单血",))
        self.assertEqual(honors([make_battle(hp=20, damage=18, leaks=1)], 0), ())
        self.assertEqual(honors([make_battle(hp=20, damage=20, leaks=2)], 0), ())
        edge = make_battle(hp=1, damage=0, leaks=0)
        self.assertEqual(honors([edge], 0), ("零损", "单血", "拦截"))

    def test_six_wave_zero_loss_only_on_sixth_wave(self):
        history = [make_battle(hp=20, damage=0, leaks=0) for _ in range(6)]
        self.assertEqual(honors(history, 5), ("零损", "六波无损", "拦截"))
        self.assertEqual(honors(history, 4), ("零损", "拦截"))
        self.assertNotIn("六波无损", honors(history, 0))
        self.assertNotIn("六波无损", honors(history[:5], 4))
        damaged = list(history)
        damaged[2] = make_battle(hp=20, damage=1, leaks=1)
        self.assertNotIn("六波无损", honors(damaged, 5))
        self.assertIn("六波无损", honors(tuple(history), 5))

    def test_machine_gun_kills_wraith_honor(self):
        mg = (5, 5)
        path = ((0, 0), (1, 0))
        wraith = (order(2, path),)
        kill_frame = make_frame(shots=[(mg, 0, 17, True)])
        battle = make_battle(frames=[kill_frame], board={mg: 0}, team=wraith, damage=1, leaks=1)
        self.assertEqual(honors([battle], 0), ("机枪杀幽影",))
        scout = make_battle(
            frames=[make_frame(shots=[(mg, 0, 12, True)])],
            board={mg: 0},
            team=(order(0, path),),
            damage=1,
            leaks=1,
        )
        self.assertEqual(honors([scout], 0), ())
        nonkill = make_battle(
            frames=[make_frame(shots=[(mg, 0, 17, False)])],
            board={mg: 0},
            team=wraith,
            damage=1,
            leaks=1,
        )
        self.assertEqual(honors([nonkill], 0), ())
        sniper = make_battle(
            frames=[make_frame(shots=[(mg, 0, 22, True)])],
            board={mg: 1},
            team=wraith,
            damage=1,
            leaks=1,
        )
        self.assertEqual(honors([sniper], 0), ())
        no_frames = make_battle(board={mg: 0}, team=wraith, damage=1, leaks=1)
        self.assertEqual(honors([no_frames], 0), ())

    def test_sniper_kills_heavy_honor(self):
        sniper = (5, 5)
        path = ((0, 0), (1, 0))
        heavy = (order(1, path),)
        kill_frame = make_frame(shots=[(sniper, 0, 31, True)])
        battle = make_battle(
            frames=[kill_frame],
            board={sniper: 1},
            team=heavy,
            damage=1,
            leaks=1,
        )
        self.assertEqual(honors([battle], 0), ("狙击杀重甲",))
        mg = make_battle(
            frames=[make_frame(shots=[(sniper, 0, 7, True)])],
            board={sniper: 0},
            team=heavy,
            damage=1,
            leaks=1,
        )
        self.assertEqual(honors([mg], 0), ())
        scout = make_battle(
            frames=[make_frame(shots=[(sniper, 0, 22, True)])],
            board={sniper: 1},
            team=(order(0, path),),
            damage=1,
            leaks=1,
        )
        self.assertEqual(honors([scout], 0), ())
        nonkill = make_battle(
            frames=[make_frame(shots=[(sniper, 0, 31, False)])],
            board={sniper: 1},
            team=heavy,
            damage=1,
            leaks=1,
        )
        self.assertEqual(honors([nonkill], 0), ())

    def test_multikill_honor_and_no_duplicates(self):
        mg = (5, 5)
        path = ((0, 0), (1, 0))
        team = tuple(order(0, path) for _ in range(5))
        frames = [
            make_frame(shots=[(mg, 0, 12, True), (mg, 1, 12, True)]),
            make_frame(shots=[(mg, 2, 12, True)]),
            make_frame(shots=[(mg, 3, 12, True), (mg, 4, 12, True)]),
        ]
        battle = make_battle(frames=frames, board={mg: 0}, team=team, damage=1, leaks=1)
        result = honors([battle], 0)
        self.assertEqual(result, ("多杀",))
        self.assertEqual(result.count("多杀"), 1)
        single_frames = [make_frame(shots=[(mg, i, 12, True)]) for i in range(2)]
        single = make_battle(frames=single_frames, board={mg: 0}, team=team, damage=1, leaks=1)
        self.assertNotIn("多杀", honors([single], 0))
        sniper = (6, 6)
        mixed = make_battle(
            frames=[make_frame(shots=[(mg, 0, 17, True), (sniper, 1, 31, True)])],
            board={mg: 0, sniper: 1},
            team=(order(2, path), order(1, path)),
            damage=1,
            leaks=1,
        )
        self.assertEqual(honors([mixed], 0), ("机枪杀幽影", "狙击杀重甲", "多杀"))

    def test_all_earned_honors_unique_in_fixed_order(self):
        mg, sniper = (5, 5), (6, 6)
        path = ((0, 0), (1, 0))
        team = (order(2, path), order(2, path), order(1, path), order(1, path))
        frames = [
            make_frame(shots=[(mg, 0, 17, True), (mg, 1, 17, True)]),
            make_frame(shots=[(sniper, 2, 31, True), (sniper, 3, 31, True)]),
        ]
        last = make_battle(
            frames=frames,
            board={mg: 0, sniper: 1},
            team=team,
            damage=0,
            leaks=0,
        )
        history = [make_battle(hp=20, damage=0, leaks=0) for _ in range(5)] + [last]
        result = honors(history, 5)
        self.assertEqual(
            result,
            ("零损", "六波无损", "拦截", "机枪杀幽影", "狙击杀重甲", "多杀"),
        )
        self.assertEqual(len(result), len(set(result)))
        self.assertNotIn("单血", result)

    def test_invalid_index_raises_value_error(self):
        battle = make_battle()
        cases = [([], 0), ([battle], -1), ([battle], 1), ([battle], "0"), ([battle], True)]
        for history, index in cases:
            with self.subTest(index=index):
                with self.assertRaises(ValueError):
                    honors(history, index)

    def test_events_and_honors_do_not_mutate_inputs(self):
        mg = (5, 5)
        path = ((0, 0), (1, 0), (2, 0))
        frame = make_frame(
            before=[(0, 2, path[0], 26)],
            shots=[(mg, 0, 17, True)],
            after={},
            before_steps={0: 0},
            waiting={0},
        )
        battle = make_battle(
            frames=[frame], board={mg: 0}, team=(order(2, path, 0, 1),), damage=0, leaks=0
        )
        snapshot = copy.deepcopy(battle)
        events(battle)
        history = [battle]
        honors(history, 0)
        self.assertEqual(battle, snapshot)
        self.assertEqual(history, [snapshot])

    def test_module_does_not_import_game_simulation_ai_or_pygame(self):
        script = "; ".join(
            [
                "import sys",
                "from types import SimpleNamespace as NS",
                "from emberhold.chronicle import events, honors",
                "assert 'emberhold.game' not in sys.modules",
                "assert 'emberhold.simulation' not in sys.modules",
                "assert 'emberhold.agent' not in sys.modules",
                "assert 'pygame' not in sys.modules",
                "b = NS(board={}, decision=NS(team=()), "
                "result=NS(frames=[], damage=0, leaks=0), hp=20)",
                "assert events(b) == {}",
                "assert honors([b], 0) == ('零损', '拦截')",
            ]
        )
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
