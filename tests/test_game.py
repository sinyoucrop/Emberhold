"""无窗口回归测试。在项目根目录运行 python -m unittest discover -s tests。"""

import json
import os
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.agent import plan
from emberhold.art import ENEMY, center, font, label
from emberhold.config import BUILDABLE, CORE, GATES, HP, ROCKS, START, TOWERS
from emberhold.game import Game
from emberhold.modifiers import get_modifier
from emberhold.reports import Battle, save
from emberhold.rules import build_error, connected, validate
from emberhold.simulation import Field, Frame, Result
from scripts.balance import LAYOUTS


class Tests(unittest.TestCase):
    """覆盖地图、智能体、战斗、交互和战报存储。"""

    def test_terrain(self):
        """检查单点封路、禁止建造的地形、重复占用和资金不足。"""
        self.assertTrue(connected({(15, 7)}))
        self.assertFalse(connected({(15, 7), (15, 9)}))
        for p in ROCKS | set(GATES) | {CORE}:
            self.assertTrue(build_error({}, 100, p, 0))
        self.assertTrue(build_error({}, 34, (1, 1), 0))
        self.assertTrue(build_error({(1, 1): 0}, 34, (1, 1), 3))

    def test_adaptation(self):
        """只改变一座塔的行坐标，检查电脑是否切换绕行路线，并验证相同输入可复现。"""
        for y, gate in [(6, 2), (12, 0)]:
            d = plan({(4, y): 1}, 0, HP)
            self.assertEqual(d.team[0][1][0], GATES[gate])
            expected = (8, 4 if y == 6 else 6)
            self.assertEqual((d.forecast, d.alternative), expected)
            self.assertEqual(d.team, plan({(4, y): 1}, 0, HP).team)

    def test_firing(self):
        """验证首拍开火、重甲停步、幽影解锁、超预算和生命下限。"""
        path = Field({}).routes()[0]
        team = ((0, path),)
        r = Field({(1, 1): 2}).simulate(team, True)
        self.assertEqual((len(r.frames), r.damage), (1, 0))
        r = Field({}).simulate(((1, path),), True)
        self.assertEqual(r.frames[0].after[0][0], r.frames[1].after[0][0])
        self.assertEqual(r.damage, 7)
        with self.assertRaises(ValueError):
            validate({}, 0, ((2, path),))
        with self.assertRaises(ValueError):
            validate({}, 0, team * 6)
        self.assertEqual(Field({}).simulate(((2, path),), True, 2).damage, 2)

    def test_report(self):
        """只写临时目录，核对中文兵种名、波次和预演伤害能完整读回。"""
        decision = plan({}, 0, HP)
        result = Field({}).simulate(decision.team, True, HP)
        battle = Battle({}, HP, START, decision, result, ({}, START))
        with tempfile.TemporaryDirectory() as folder:
            output = save([battle], Path(folder))
            first = json.loads(output.read_text(encoding="utf8"))[0]
            self.assertEqual(first["wave"], 1)
            self.assertEqual(first["orders"][0]["unit"], "斥候")
            self.assertEqual(first["forecast"], first["actual"])

    def test_invalid_routes(self):
        """空路径、斜走以及经过已占用格的路线都必须被拒绝。"""
        path = Field({}).routes()[0]
        with self.assertRaises(ValueError):
            validate({}, 0, ((0, ()),))
        with self.assertRaises(ValueError):
            validate({}, 0, ((0, (GATES[0], CORE)),))
        with self.assertRaises(ValueError):
            validate({path[1]: 3}, 0, ((0, path),))

    def test_matches(self):
        """模拟二十局，从布防到终局检查重试、回放和战报写入次数。"""
        pg.font.init()
        self.addCleanup(pg.font.quit)
        rng = random.Random(42)
        specs = list(LAYOUTS.values())
        # 九套固定布防之外再用固定种子生成十一局，失败时可原样复测。
        for _ in range(11):
            cells = rng.sample(sorted(BUILDABLE), 9)
            specs.append([(rng.randrange(3), *p) for p in cells])
        games = waves = won = 0
        elapsed = []
        with patch("emberhold.game.save") as save:
            for spec in specs:
                g = Game(classic=True)
                g.draw()
                g.mouse = center((4, 6), g.metrics)
                g.click(1)
                self.assertEqual(g.cash, START - TOWERS[1].cost)
                g.key(pg.K_5)
                g.click(1)
                self.assertEqual(g.cash, START - TOWERS[1].cost + TOWERS[1].cost * 3 // 5)
                g.key(pg.K_z)
                g.key(pg.K_z)
                self.assertEqual(g.cash, START)
                g.key(pg.K_F1)
                g.draw()
                g.key(pg.K_ESCAPE)
                queue = spec.copy()
                while not g.end:
                    start = (g.hp, g.cash, dict(g.board))
                    while queue and g.cash >= TOWERS[queue[0][0]].cost:
                        g.tool, x, y = queue.pop(0)
                        g.edit((x, y))
                    if not g.board:
                        g.key(pg.K_SPACE)
                        self.assertFalse(g.pending)
                    g.key(pg.K_SPACE)
                    self.assertTrue(g.pending)
                    g.launch()
                    if not g.index:
                        g.action("skip")
                        g.action("retry")
                        self.assertEqual((g.hp, g.cash, g.board), start)
                        queue = spec.copy()
                        while queue and g.cash >= TOWERS[queue[0][0]].cost:
                            g.tool, x, y = queue.pop(0)
                            g.edit((x, y))
                        if not g.board:
                            g.key(pg.K_SPACE)
                            self.assertFalse(g.pending)
                        g.key(pg.K_SPACE)
                        g.launch()
                    b = g.battle
                    d = b.decision
                    validate(g.board, g.index, d.team)
                    elapsed.append(d.ms)
                    self.assertLessEqual(d.count, 400)
                    self.assertEqual(d.forecast, b.result.damage)
                    self.assertGreaterEqual(d.forecast, d.alternative)
                    g.key(pg.K_RIGHT)
                    g.draw()
                    g.key(pg.K_LEFT)
                    g.draw()
                    g.action("pause")
                    g.action("speed")
                    g.update(100)
                    g.draw()
                    g.action("compare")
                    g.draw()
                    # 回放和切换路线都不得重复结算金币、生命值或波次。
                    locked = (g.hp, g.cash, len(g.history))
                    g.action("replay")
                    for j in range(len(b.result.frames)):
                        g.frame = j + 0.57
                        g.animate()
                    g.action("skip")
                    self.assertEqual(locked, (g.hp, g.cash, len(g.history)))
                    if not g.end:
                        g.action("return")
                    waves += 1
                self.assertEqual(save.call_count, games + 1)
                won += int(g.hp > 0)
                games += 1
                g.action("prev")
                g.draw()
                g.action("next")
                g.draw()
                g.action("reset")
                self.assertEqual((g.hp, g.cash), (HP, START))
        self.assertTrue(0 < won < games)
        print(
            f"{games} matches / {waves} waves, wins {won}, plan mean {sum(elapsed) / waves:.1f} ms, max {max(elapsed)} ms"
        )

    def test_armored_hp_bar_clamped(self):
        """重甲强化词条下单单位与散开多单位血条宽度均不得超出背景框宽度。"""
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

        armored = get_modifier("armored")
        for map_key in ("pass", "citadel"):
            for unit_count in (1, 2):
                with self.subTest(map_key=map_key, unit_count=unit_count):
                    g = Game(classic=True, map_key=map_key)
                    path = Field({}, terrain=g.terrain, modifier=armored).routes()[0]
                    team = tuple((kind % 2, path) for kind in range(unit_count))
                    # 构造满血及人为超上限血量，确认单单位与散开分支均严格钳位。
                    before = [
                        (idx, kind, path[2], armored.unit_health(kind) + (15 if idx == 0 else 0))
                        for idx, (kind, _) in enumerate(team)
                    ]
                    after = {idx: (path[2], hp, len(path) - 3) for idx, _, _, hp in before}
                    result = Result(0, 0, [Frame(before, [], after, [], 0)])
                    decision = plan({}, 1, HP, limit=10, terrain=g.terrain, modifier=armored)
                    decision = decision.__class__(
                        team, 0, decision.rival, 0, decision.count, decision.paths, decision.ms
                    )
                    g.history = [
                        Battle(
                            {},
                            HP,
                            g.cash,
                            decision,
                            result,
                            ({}, g.cash),
                            modifier="armored",
                            map_key=map_key,
                        )
                    ]
                    g.index = 0
                    g.mode = "play"
                    g.frame = 0.1

                    drawn_rects = []
                    from emberhold import game as game_mod

                    real_rect = game_mod.rect

                    def spy_rect(surf, color, r, rad=0, b=0):
                        drawn_rects.append((color, tuple(r)))
                        return real_rect(surf, color, r, rad, b)

                    with patch("emberhold.game.rect", spy_rect):
                        g.animate()

                    bg_bars = [r for color, r in drawn_rects if color == "#0a121b"]
                    fg_bars = [r for color, r in drawn_rects if color in ENEMY]
                    self.assertEqual(len(bg_bars), unit_count)
                    self.assertEqual(len(fg_bars), unit_count)
                    for bg_r, fg_r in zip(bg_bars, fg_bars):
                        self.assertEqual(fg_r[0], bg_r[0])
                        self.assertEqual(fg_r[1], bg_r[1])
                        self.assertGreaterEqual(fg_r[2], 1)
                        self.assertLessEqual(fg_r[2], bg_r[2])
                        self.assertEqual(fg_r[2], bg_r[2])

    def test_help_modal_renders_archive_and_review_copy(self):
        """F1 帮助弹窗须包含 F2 档案与 B 键逐塔复盘说明，且正文不发生横向挤压或越界。"""
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

        from emberhold import game as game_mod

        real_txt = game_mod.txt
        for map_key in ("pass", "citadel"):
            with self.subTest(map_key=map_key):
                g = Game(classic=True, map_key=map_key)
                g.key(pg.K_F1)
                self.assertEqual(g.modal, "help")

                calls = []

                def spy_txt(surf, text, x, y, n=16, c="#edf5f6", b=False, anchor="left", maxw=None):
                    calls.append((str(text), x, y, n, maxw))
                    return real_txt(surf, text, x, y, n, c, b, anchor, maxw)

                with patch("emberhold.game.txt", spy_txt):
                    g.draw()

                texts = [item[0] for item in calls]
                self.assertTrue(any("F2" in t and "战报档案" in t for t in texts))
                self.assertTrue(any("B" in t and "逐塔复盘" in t for t in texts))
                for text, x, y, size, maxw in calls:
                    if x == 352 and maxw is not None:
                        width = label(text, size, "#edf5f6", False).get_width()
                        self.assertLessEqual(width, maxw, msg=f"帮助文本过宽：{text}")
                        self.assertLess(y, 457)
                g.key(pg.K_F1)
                self.assertEqual(g.modal, "")


if __name__ == "__main__":
    unittest.main()
