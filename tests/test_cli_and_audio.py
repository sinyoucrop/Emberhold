"""桌面 CLI 参数、程序化音效降级/节流与战斗敌军悬停详情的无窗口测试。"""

import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

import main as app_main
from emberhold.agent import Decision
from emberhold.archive import Archive, DesktopGame
from emberhold.art import center, font, label
from emberhold.audio import SOUND_EVENTS, SoundBank, synthesize_pcm
from emberhold.config import HP, START, Order
from emberhold.game import Game
from emberhold.modifiers import get_modifier
from emberhold.reports import Battle, save
from emberhold.runner import run_match
from emberhold.simulation import Field


class CliAndAudioTests(unittest.TestCase):
    """覆盖 CLI 解析与直达复盘、音效静默降级与节流、静音交互和战斗悬停详情。"""

    def setUp(self):
        pg.font.init()
        font.cache_clear()
        label.cache_clear()
        self.addCleanup(label.cache_clear)
        self.addCleanup(font.cache_clear)
        self.addCleanup(pg.font.quit)

    def test_parse_args_valid_and_invalid(self):
        """检查默认值、合法参数组合及非法参数退出码。"""
        defaults = app_main.parse_args([])
        self.assertEqual(defaults.map, "pass")
        self.assertIsNone(defaults.seed)
        self.assertFalse(defaults.classic)
        self.assertIsNone(defaults.replay)
        self.assertFalse(defaults.mute)

        custom = app_main.parse_args(["--map", "citadel", "--seed", "0", "--mute"])
        self.assertEqual(
            (custom.map, custom.seed, custom.classic, custom.mute), ("citadel", 0, False, True)
        )

        classic = app_main.parse_args(["--map", "citadel", "--classic"])
        self.assertEqual((classic.map, classic.classic, classic.seed), ("citadel", True, None))

        replay = app_main.parse_args(["--replay", "demo.json", "--mute"])
        self.assertEqual((replay.replay, replay.mute), ("demo.json", True))

        for bad_argv in (
            ["--seed", "-1"],
            ["--seed", "abc"],
            ["--seed", "42", "--classic"],
            ["--map", "unknown"],
        ):
            with self.subTest(argv=bad_argv), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    app_main.parse_args(bad_argv)
                self.assertEqual(ctx.exception.code, 2)

    def test_build_desktop_game_modes_and_replay(self):
        """验证直达地图、种子、经典图及合法/缺失/损坏战报启动行为。"""
        default_game = app_main.build_desktop_game(app_main.parse_args([]))
        self.assertEqual(default_game.map_key, "pass")
        self.assertFalse(default_game.classic)
        self.assertIsNotNone(default_game.seed)
        self.assertFalse(default_game.audio.muted)
        self.assertIsNone(default_game.archive)

        citadel = app_main.build_desktop_game(
            app_main.parse_args(["--map", "citadel", "--seed", "42", "--mute"])
        )
        self.assertEqual((citadel.map_key, citadel.seed, citadel.classic), ("citadel", 42, False))
        self.assertTrue(citadel.audio.muted)

        classic = app_main.build_desktop_game(app_main.parse_args(["--map", "pass", "--classic"]))
        self.assertTrue(classic.classic)
        self.assertIsNone(classic.seed)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            history = run_match([], limit=10)
            valid_path = save(history, root)
            replayed = app_main.build_desktop_game(
                app_main.parse_args(["--replay", str(valid_path), "--mute"])
            )
            self.assertIsInstance(replayed, DesktopGame)
            self.assertIsInstance(replayed.active, Archive)
            self.assertEqual(replayed.active.mode, "report")
            self.assertEqual(len(replayed.active.history), len(history))
            self.assertTrue(replayed.audio.muted)
            self.assertIs(replayed.active.audio, replayed.audio)
            replayed.active.draw()

            missing_path = root / "missing.json"
            with self.assertRaisesRegex(ValueError, "不存在"):
                app_main.build_desktop_game(app_main.parse_args(["--replay", str(missing_path)]))

            bad_path = root / "bad.json"
            bad_path.write_text("{not-json", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "读取或校验失败"):
                app_main.build_desktop_game(app_main.parse_args(["--replay", str(bad_path)]))

            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                code = app_main.main(["--replay", str(missing_path)])
            self.assertEqual(code, 1)
            self.assertIn("错误：", err_buf.getvalue())
            self.assertIn("不存在", err_buf.getvalue())

    def test_synthesize_pcm_and_dummy_degradation(self):
        """验证全部程序化波形非空合法，且 dummy / pg.error 环境下静默降级。"""
        for event in SOUND_EVENTS:
            mono = synthesize_pcm(event, sample_rate=22050, channels=1)
            stereo = synthesize_pcm(event, sample_rate=22050, channels=2)
            self.assertGreater(len(mono), 0)
            self.assertEqual(len(mono) % 2, 0)
            self.assertEqual(len(stereo), len(mono) * 2)
        with self.assertRaises(ValueError):
            synthesize_pcm("unknown_event")
        with self.assertRaises(ValueError):
            synthesize_pcm("click", channels=3)

        # 当前环境 SDL_VIDEODRIVER=dummy，须自动静默降级。
        bank = SoundBank()
        self.assertFalse(bank.enabled)
        self.assertFalse(bank.muted)
        self.assertFalse(bank.play("build"))
        self.assertTrue(bank.toggle_mute())
        self.assertTrue(bank.muted)
        self.assertFalse(bank.toggle_mute())
        self.assertFalse(bank.muted)

        # 显式 SDL_AUDIODRIVER=dummy 时同样不调用 mixer.init。
        with patch.dict(os.environ, {"SDL_VIDEODRIVER": "cocoa", "SDL_AUDIODRIVER": "dummy"}):
            with patch("emberhold.audio.pg.mixer.init") as init_mock:
                audio_dummy = SoundBank()
                self.assertFalse(audio_dummy.enabled)
                init_mock.assert_not_called()

        # mixer.init 抛 pg.error 时不得向外冒泡。
        with patch.dict(os.environ, {"SDL_VIDEODRIVER": "cocoa", "SDL_AUDIODRIVER": "coreaudio"}):
            with patch("emberhold.audio.pg.mixer.get_init", return_value=None):
                with patch("emberhold.audio.pg.mixer.init", side_effect=pg.error("no device")):
                    failing = SoundBank()
                    self.assertFalse(failing.enabled)
                    self.assertFalse(failing.play("victory"))

    def test_soundbank_per_tick_throttling(self):
        """验证同拍多塔齐射按塔型与总量限流防爆音，换拍与重置后恢复。"""
        fake_sound = MagicMock()
        with patch.dict(os.environ, {"SDL_VIDEODRIVER": "cocoa", "SDL_AUDIODRIVER": "coreaudio"}):
            with patch("emberhold.audio.pg.mixer.get_init", return_value=(22050, -16, 1)):
                with patch("emberhold.audio.pg.mixer.Sound", return_value=fake_sound):
                    bank = SoundBank()
                    self.assertTrue(bank.enabled)
                    self.assertTrue(bank.play("shot_mg", tick=1))
                    self.assertFalse(bank.play("shot_mg", tick=1))
                    self.assertTrue(bank.play("shot_sniper", tick=1))
                    # 达到单拍最多 2 声射击上限。
                    self.assertFalse(bank.play("shot_mortar", tick=1))
                    # 进入新拍后解除节流。
                    self.assertTrue(bank.play("shot_mortar", tick=2))
                    # 重置回放计数后同拍可再次发声。
                    bank.reset_playback()
                    self.assertTrue(bank.play("shot_mortar", tick=2))
                    # 静音时立即拦停。
                    self.assertTrue(bank.toggle_mute())
                    self.assertFalse(bank.play("victory"))
                    self.assertEqual(fake_sound.play.call_count, 4)

    def test_game_audio_triggers_and_mute_controls(self):
        """验证建造/出售/静音键与按钮以及播放阶段每拍仅触发一次音效。"""
        g = Game(classic=True)
        with patch.object(g.audio, "play", return_value=True) as play_mock:
            g.tool = 1
            g.edit((4, 6))
            play_mock.assert_called_with("build")
            play_mock.reset_mock()

            g.tool = 4
            g.edit((4, 6))
            play_mock.assert_called_with("sell")
            play_mock.reset_mock()

            # 按 M 静音与开启。
            g.key(pg.K_m)
            self.assertTrue(g.audio.muted)
            self.assertIn("静音", g.message)
            g.draw()
            mute_btns = [rect for rect, key in g.buttons if key == "mute"]
            self.assertEqual(len(mute_btns), 1)
            g.mouse = mute_btns[0].center
            g.click(1)
            self.assertFalse(g.audio.muted)
            self.assertIn("开启", g.message)
            play_mock.assert_called_with("click")

            # 开战播放：同一逻辑拍内多次小步 update(dt) 不重复发声。
            play_mock.reset_mock()
            g.tool = 0
            g.edit((13, 6))
            g.edit((13, 10))
            self.assertIn((13, 6), g.board)
            self.assertIn((13, 10), g.board)
            g.launch()
            shot_tick = next(t for t, frame in enumerate(g.battle.result.frames) if frame.shots)
            play_mock.reset_mock()
            g.frame = float(shot_tick)
            g._last_sound_tick = None
            g.update(0.05)
            g.update(0.05)
            g.update(0.05)
            tick_shots = [c for c in play_mock.call_args_list if c.kwargs.get("tick") == shot_tick]
            tick_events = [c.args[0] for c in tick_shots]
            self.assertEqual(len(tick_events), len(set(tick_events)))
            self.assertEqual(tick_events.count("shot_mg"), 1)

            # 推进至波次结束触发对应的 victory 或 defeat。
            play_mock.reset_mock()
            g.update(100)
            self.assertEqual(g.mode, "report")
            expected_end = "defeat" if g.battle.hp - g.battle.result.damage <= 0 else "victory"
            self.assertIn(expected_end, [c.args[0] for c in play_mock.call_args_list])

    def test_play_hover_enemy_states_and_barricade_merge(self):
        """覆盖单兵词条血量、同格多人、射程外集结、待入场城门与路障幽影合并展示。"""
        # 构造含重甲强化词条、集结等待、同格多人、延迟待发城门及幽影穿路障的对局。
        base_shadow_path = Field({}).find_route((0, 8), weight=0.0, pass_barricades=True)
        assert base_shadow_path is not None
        barricade_pos = base_shadow_path[2]
        board = {(12, 6): 0, barricade_pos: 3}
        mod = get_modifier("armored")
        field = Field(board, modifier=mod)
        shadow_path = base_shadow_path
        north_path = field.find_route((0, 2), weight=0.0)
        assert north_path is not None
        team = (
            Order(1, north_path, delay=0, rally=1),  # 0: 北门重甲（先到等集结）
            Order(0, north_path, delay=0, rally=1),  # 1: 北门斥候（与重甲同格/集结）
            Order(2, shadow_path, delay=0, rally=0),  # 2: 中门幽影（穿路障）
            Order(0, north_path, delay=5, rally=0),  # 3: 北门延迟待入场斥候
        )
        result = field.simulate(team, record=True, hp=HP)
        decision = Decision(team, result.damage, team, result.damage, 1, 2, 1)
        battle = Battle(
            board,
            HP,
            START,
            decision,
            result,
            (dict(board), START),
            modifier=mod.key,
        )

        g = Game(classic=True)
        g.history = [battle]
        g.start_play()
        g.paused = True

        # 第 0 拍：北门 (0, 2) 同时有重甲+斥候，且有 delay=5 待发单位。
        g.frame = 0.05
        gate_tip = g._hover_enemy_tip((0, 2))
        self.assertIn("2 名", gate_tip)
        self.assertIn("重甲×1", gate_tip)
        self.assertIn("斥候×1", gate_tip)
        self.assertIn(
            str(mod.unit_health(0) + mod.unit_health(1)), gate_tip
        )  # 词条后总满血：36 + 132 = 168
        self.assertIn("[分批待入场]", gate_tip)

        # 找到幽影踏上路障格的拍，确认合并建筑与敌军文案。
        barricade_tick = next(
            t
            for t, fr in enumerate(result.frames)
            if any(cell == barricade_pos for _, _, cell, _ in fr.before)
        )
        g.frame = barricade_tick + 0.05
        merged_tip = g._hover_enemy_tip(barricade_pos)
        self.assertIn("幽影", merged_tip)
        self.assertIn("/22", merged_tip)  # 18 * 1.2 四舍五入为 22
        g.mouse = center(barricade_pos, g.metrics)
        g.draw()

        # 找到存在 waiting 单位的拍，验证 [射程外集结] 标记。
        wait_tick = next(t for t, fr in enumerate(result.frames) if fr.waiting)
        g.frame = wait_tick + 0.05
        wait_id = next(iter(result.frames[wait_tick].waiting))
        wait_cell = next(
            cell for uid, _, cell, _ in result.frames[wait_tick].before if uid == wait_id
        )
        wait_tip = g._hover_enemy_tip(wait_cell)
        self.assertIn("[射程外集结]", wait_tip)

        # 弹窗打开时悬停绘制不得崩溃。
        g.mouse = center(wait_cell, g.metrics)
        g.draw()
        g.modal = "help"
        g.draw()
        g.modal = ""

        # 如环境提供可选预览输出路径，则顺带保存无窗口渲染截图供人工目检。
        preview_out = os.environ.get("EMBERHOLD_PREVIEW_PATH")
        if preview_out:
            g.frame = wait_tick + 0.05
            g.mouse = center(wait_cell, g.metrics)
            pg.image.save(g.draw(), preview_out)


if __name__ == "__main__":
    unittest.main()
