"""游戏状态与交互。准备、战斗播放、战报三种阶段共用同一套输入分发。"""

import math
import random
import time

import pygame as pg

from .advisor import preview_purchase
from .advisor_panel import AdvisorPanel
from .agent import (
    AI_MODE_DESCRIPTIONS,
    AI_MODE_LABELS,
    AI_MODES,
    DEFAULT_AI_MODE,
    describe,
    gates,
    tactics_tags,
    validate_ai_mode,
)
from .analytics import build_wave_analytics, seek_tick_from_x
from .art import (
    COLORS,
    CYAN,
    EDGE,
    ENEMY,
    GOLD,
    HEAT_COLORS,
    INK,
    MUTED,
    ORANGE,
    PANEL,
    RED,
    TEAL,
    VIOLET,
    H,
    W,
    background,
    blast_ring,
    center,
    core,
    dashed_route,
    dot,
    emblem,
    enemy,
    gate_direction,
    gem,
    glow,
    grid_metrics,
    heat_tile,
    jammed_badge,
    ln,
    pending_badge,
    poly,
    portal,
    rally_ring,
    rect,
    tower,
    txt,
)
from .audio import SoundBank
from .config import (
    ALL_MAP_SPECS,
    CLASSIC_SPEC,
    DEFAULT_DIFFICULTY,
    DIFFICULTIES,
    DIFFICULTY_DESCRIPTIONS,
    DIFFICULTY_LABELS,
    HEAVY_ARMOR,
    HP,
    MORTAR_SPLASH_RATIO,
    TOWERS,
    UNITS,
    dist,
    get_map_spec,
    validate_difficulty,
)
from .defense_review import plan_wave
from .modifiers import NONE_MODIFIER, WaveModifier, get_modifier, roll_modifiers
from .reports import Battle, save
from .review_panel import ReviewPanel
from .rules import build_error, has_adjacent_attack_tower, price
from .simulation import Field
from .tactics import analyze_defense, preview_placement, risk_level
from .terrain import CLASSIC_MAP, MapLayout, default_map, generate_map


class Game:
    """维护一局对战。history 保存已经结算的波次，index 指向正在浏览的波次。"""

    def __init__(
        self,
        *,
        classic: bool = False,
        seed: int | None = None,
        map_key: str = CLASSIC_SPEC.key,
        ai_mode: str = DEFAULT_AI_MODE,
        difficulty: str = DEFAULT_DIFFICULTY,
        muted: bool = False,
    ):
        """创建逻辑画布并初始化对局；默认进入随机模式、标准攻势与完全体协同 AI。"""
        self.s = pg.Surface((W, H))
        self.mouse = (-1, -1)
        self.buttons = []
        self.speed = 1
        self.audio = SoundBank(muted=muted)
        self._last_sound_tick: int | None = None
        self.classic = classic
        self.difficulty = validate_difficulty(difficulty)
        self._modal_difficulty = self.difficulty
        self.map_key = get_map_spec(map_key, self.difficulty).key
        self._modal_map_key = self.map_key
        self.ai_mode = validate_ai_mode(ai_mode)
        self._modal_ai_mode = self.ai_mode
        self._fixed_seed = seed
        self._seed_rng = random.SystemRandom()
        self.terrain: MapLayout = CLASSIC_MAP
        self.metrics = grid_metrics(self.terrain.spec.size)
        self.modifiers: tuple[WaveModifier, ...] = (NONE_MODIFIER,) * len(CLASSIC_SPEC.budget)
        self.seed: int | None = None
        self.bg = None
        self.reset(
            classic=classic,
            seed=seed,
            map_key=self.map_key,
            ai_mode=self.ai_mode,
            difficulty=self.difficulty,
        )

    @property
    def spec(self):
        """当前对局使用的地图规格。"""
        return self.terrain.spec

    def reset(
        self,
        *,
        classic: bool | None = None,
        seed: int | None = None,
        map_key: str | None = None,
        ai_mode: str | None = None,
        difficulty: str | None = None,
    ):
        """清空资源和对局历史，按地图、难度、模式与 AI 档位初始化，默认进入布防并选中狙击塔。"""
        if difficulty is not None:
            self.difficulty = validate_difficulty(difficulty)
        self._modal_difficulty = self.difficulty
        if map_key is not None:
            self.map_key = get_map_spec(map_key, self.difficulty).key
        spec = get_map_spec(self.map_key, self.difficulty)
        self._modal_map_key = spec.key
        if ai_mode is not None:
            self.ai_mode = validate_ai_mode(ai_mode)
        self._modal_ai_mode = self.ai_mode
        if classic is not None:
            self.classic = classic
        if self.classic:
            self.seed = None
            self.terrain = default_map(spec)
            self.modifiers = (NONE_MODIFIER,) * len(spec.budget)
        else:
            if seed is not None:
                self.seed = seed
            elif self._fixed_seed is not None:
                self.seed = self._fixed_seed
            else:
                self.seed = self._seed_rng.randrange(1000, 100000)
            self.terrain = generate_map(self.seed, spec=spec)
            self.modifiers = roll_modifiers(self.seed, waves=len(spec.budget))
        self.metrics = grid_metrics(spec.size)
        self.bg = background(self.terrain)
        self.board = {}
        self.cash = spec.start_cash
        self.hp = HP
        self.history = []
        self.undo = []
        self.mode = "prep"
        self.index = 0
        self.tool = 1
        self.modal = ""
        self.advisor: AdvisorPanel | ReviewPanel | None = None
        self.message = ""
        self.alternate = False
        self.frame = 0
        self.paused = False
        self.failed = False
        self.pending = False
        self.overlay_mode = 0
        self._defense_key = None
        self._defense_cache = None
        self._preview_key = None
        self._preview_cache = None
        self.timeline_rect = None
        self._last_sound_tick = None

    @property
    def current_modifier(self) -> WaveModifier:
        """返回当前浏览波次对应的战场词条（布防读即将开打波次，复盘读历史锁定词条）。"""
        if self.prep:
            return self.modifiers[self.w]
        return get_modifier(self.battle.modifier)

    def defense_map(self):
        """按当前布防棋盘、地形与词条缓存态势分析结果，避免 60 FPS 重绘时重复寻路。"""
        mod = self.current_modifier
        key = (
            tuple(sorted(self.board.items())),
            self.spec.key,
            self.spec.difficulty,
            self.terrain.seed,
            mod.key,
        )
        if key != self._defense_key:
            self._defense_key = key
            self._defense_cache = analyze_defense(self.board, terrain=self.terrain, modifier=mod)
            self._preview_key = None
            self._preview_cache = None
        return self._defense_cache

    def placement_preview(self, p, k):
        """按 (棋盘, 地形, 词条, 悬停格, 建筑类型) 缓存试放预估。"""
        defense = self.defense_map()
        key = (self._defense_key, p, k)
        if key != self._preview_key:
            self._preview_key = key
            self._preview_cache = preview_placement(
                self.board,
                p,
                k,
                base=defense,
                terrain=self.terrain,
                modifier=self.current_modifier,
            )
        return self._preview_cache

    def toast(self, m):
        """短时提示使用单调时钟，不影响任何战斗计时。"""
        self.message = m
        self.until = time.monotonic() + 2.6

    @property
    def prep(self):
        """是否允许编辑防线。"""
        return self.mode == "prep"

    @property
    def end(self):
        """炉心耗尽或最后一波已结算时结束对局。"""
        return self.hp <= 0 or len(self.history) >= len(self.spec.budget)

    @property
    def battle(self):
        """获取当前播放或查看的历史波次。"""
        return self.history[self.index]

    @property
    def shown(self):
        """布防时读取实时棋盘，回放时读取当时锁定的棋盘。"""
        return self.board if self.prep else self.battle.board

    @property
    def w(self):
        """返回界面对应的零基波次，避免回看旧战报时读到下一波预算。"""
        return len(self.history) if self.prep else self.index

    @property
    def cell(self):
        """从画布坐标反算格坐标。调用方负责检查是否位于地图内。"""
        x, y = self.mouse
        m = self.metrics
        return ((x - m.x) // m.cell, (y - m.y) // m.cell)

    def edit(self, p):
        """执行一次建造或出售。先校验位置、资金与通路，再原子地更新余额和建筑。"""
        if not self.prep or self.pending or self.modal:
            return
        if self.tool == 4:
            if p not in self.board:
                return self.toast("请选择要出售的建筑")
            value = TOWERS[self.board[p]].cost * 3 // 5
        elif self.tool is not None:
            error = build_error(self.board, self.cash, p, self.tool, terrain=self.terrain)
            if error:
                return self.toast(error)
        else:
            return self.toast("请先选择右侧建筑，或按 1–4")
        # 仅在操作合法后保存副本。撤销恢复整个棋盘和余额，不按出售比例退款。
        self.undo.append((dict(self.board), self.cash))
        if self.tool == 4:
            self.cash += value
            self.toast(f"已出售 {TOWERS[self.board.pop(p)].name}，返还 {value} 金币")
            self.audio.play("sell")
        else:
            self.board[p] = self.tool
            self.cash -= TOWERS[self.tool].cost
            self.message = ""
            self.audio.play("build")

    def launch(self):
        """锁定防线，让智能体选兵和选路，再记录一份可回放的正式结算。"""
        w = len(self.history)
        mod = self.modifiers[w]
        d = plan_wave(
            self.board,
            self.hp,
            self.history,
            self.terrain,
            mod,
            self.seed,
            ai_mode=self.ai_mode,
        )
        result = Field(self.board, terrain=self.terrain, modifier=mod).simulate(
            d.team, True, self.hp
        )
        if result.damage != d.forecast:
            raise RuntimeError("Simulation mismatch")
        # 最早的快照对应本波最初的布防。玩家没有编辑时，仍需复制字典以隔离后续操作。
        opening = self.undo[0] if self.undo else (dict(self.board), self.cash)
        saved_rocks = None if self.terrain.is_classic else tuple(sorted(self.terrain.rocks))
        self.history.append(
            Battle(
                dict(self.board),
                self.hp,
                self.cash,
                d,
                result,
                opening,
                rocks=saved_rocks,
                modifier=mod.key,
                seed=self.seed,
                map_key=self.spec.key,
                difficulty=self.difficulty,
            )
        )
        self.index = w
        # 这里是唯一扣血与发钱的位置。跳过、倍速和回看只能移动播放指针。
        self.hp -= result.damage
        if not self.end:
            self.cash += self.spec.income + mod.effective_bonus_income(self.spec)
        self.undo.clear()
        self.pending = False
        self.message = ""
        self.start_play()
        if self.end:
            try:
                save(self.history)
            except OSError:
                self.failed = True

    def start_play(self):
        """重置播放指针。正式战斗与历史回放共用这个入口。"""
        self.frame = 0.0
        self.paused = False
        self.mode = "play"
        self.alternate = False
        self._last_sound_tick = None
        self.audio.reset_playback()

    def _play_tick_sounds(self, tick: int) -> None:
        """按当前逻辑拍的新增事件播放一次性开火与突破音效。"""
        frame = self.battle.result.frames[tick]
        board = self.battle.board
        if frame.events:
            self.audio.play("leak", tick=tick)
        shot_map = {0: "shot_mg", 1: "shot_sniper", 2: "shot_mortar"}
        for pos, _, _, _ in frame.shots:
            event = shot_map.get(board.get(pos))
            if event:
                self.audio.play(event, tick=tick)

    def _play_wave_end_sound(self) -> None:
        """根据本波结束时炉心是否存活播放守波成功或失守音效。"""
        hp_after = self.battle.hp - self.battle.result.damage
        self.audio.play("defeat" if hp_after <= 0 else "victory")

    def report(self, i):
        """切换到指定波次的战报，默认显示真实进攻路线。"""
        self.index = i
        self.mode = "report"
        self.alternate = False

    def update(self, dt):
        """按实际帧间隔推进动画，一倍速时每个逻辑拍播放 0.385 秒。"""
        if self.advisor:
            self.advisor.advance()
            return
        if self.mode == "play" and not self.modal and not self.paused:
            self.frame += dt * self.speed / 0.385
            frames = self.battle.result.frames
            if self.frame >= len(frames):
                self._play_wave_end_sound()
                self.report(self.index)
            else:
                cur_tick = int(self.frame)
                if cur_tick != self._last_sound_tick:
                    self._last_sound_tick = cur_tick
                    self._play_tick_sounds(cur_tick)

    def advisor_action(self, key):
        """只在当前快照有效时购买。双塔共用一次撤销，任何失败都不扣钱。"""
        panel = self.advisor
        if key == "buy" and isinstance(panel, AdvisorPanel):
            choice = panel.choice
            if panel.busy or not choice or not choice.useful:
                return
            if not panel.matches(self):
                self.toast("防线已变化，请重新打开布防参谋")
            else:
                try:
                    board, cash = preview_purchase(
                        self.board, self.cash, choice.builds, self.terrain
                    )
                except ValueError as exc:
                    self.toast(str(exc))
                else:
                    self.undo.append((dict(self.board), self.cash))
                    self.board, self.cash = board, cash
                    self.toast(f"已建造 {len(choice.builds)} 座，花费 {choice.cost} 金币    Z 撤销")
                    self.audio.play("build")
        elif key != "close":
            if isinstance(key, str):
                panel.action(key)
            return
        self.advisor = None
        self.modal = ""
        self.buttons = []

    def action(self, a):
        """统一处理按钮与键盘事件。工具编号、界面操作名共用一个入口。"""
        if self.pending:
            return
        if self.advisor:
            self.advisor_action(a)
            return
        if a == "quitmodal":
            self.modal = ""
        elif a == "mute":
            muted = self.audio.toggle_mute()
            if not muted:
                self.audio.play("click")
            self.toast("音效已静音 [M]" if muted else "音效已开启 [M]")
        elif a == "reset":
            self.reset()
        elif a == "reset_random":
            self._fixed_seed = None
            self.reset(
                classic=False,
                map_key=self._modal_map_key,
                ai_mode=self._modal_ai_mode,
                difficulty=self._modal_difficulty,
            )
            diff_suffix = (
                f" · {DIFFICULTY_LABELS[self.difficulty]}"
                if self.difficulty != DEFAULT_DIFFICULTY
                else ""
            )
            ai_suffix = (
                f" · AI：{AI_MODE_LABELS[self.ai_mode]}" if self.ai_mode != DEFAULT_AI_MODE else ""
            )
            self.toast(f"已切换 {self.spec.name} 随机图  #{self.seed}{diff_suffix}{ai_suffix}")
        elif a == "reset_classic":
            self.reset(
                classic=True,
                map_key=self._modal_map_key,
                ai_mode=self._modal_ai_mode,
                difficulty=self._modal_difficulty,
            )
            diff_suffix = (
                f" · {DIFFICULTY_LABELS[self.difficulty]}"
                if self.difficulty != DEFAULT_DIFFICULTY
                else ""
            )
            ai_suffix = (
                f" · AI：{AI_MODE_LABELS[self.ai_mode]}" if self.ai_mode != DEFAULT_AI_MODE else ""
            )
            self.toast(f"已切换 {self.spec.name} 经典固定图（无波次词条）{diff_suffix}{ai_suffix}")
        elif isinstance(a, str) and a.startswith("choose_map:"):
            chosen_key = a.split(":", 1)[1]
            self._modal_map_key = get_map_spec(chosen_key).key
        elif isinstance(a, str) and a.startswith("choose_difficulty:"):
            chosen_diff = a.split(":", 1)[1]
            self._modal_difficulty = validate_difficulty(chosen_diff)
        elif isinstance(a, str) and a.startswith("choose_ai:"):
            chosen_ai = a.split(":", 1)[1]
            self._modal_ai_mode = validate_ai_mode(chosen_ai)
        elif self.modal == "stats" and a in ("stats", "prev", "next"):
            if a == "stats":
                self.modal = ""
            elif a == "prev":
                self.index = max(0, self.index - 1)
                self.alternate = False
            elif a == "next":
                self.index = min(len(self.history) - 1, self.index + 1)
                self.alternate = False
        elif self.modal:
            return
        elif a == "help":
            self.modal = "help"
        elif a == "advisor" and ((self.prep and not self.end) or self.mode == "report"):
            self.advisor = AdvisorPanel(self) if self.prep else ReviewPanel(self)
            self.modal = "advisor"
            self.buttons = []
        elif a == "mode_switch":
            if self.prep and not self.history and not self.board:
                if self.classic:
                    self._fixed_seed = None
                    self.reset(classic=False)
                    self.toast(f"已切换 {self.spec.name} 随机图  #{self.seed}")
                else:
                    self.reset(classic=True)
                    self.toast(f"已切换 {self.spec.name} 经典固定图（无波次词条）")
            else:
                self._modal_map_key = self.spec.key
                self._modal_difficulty = self.difficulty
                self._modal_ai_mode = self.ai_mode
                self.modal = "new"
        elif a == "new":
            self._modal_map_key = self.spec.key
            self._modal_difficulty = self.difficulty
            self._modal_ai_mode = self.ai_mode
            self.modal = "new"
        elif a == "stats" and self.mode == "report" and self.history:
            self.modal = "stats"
        elif a == "start" and self.prep:
            self.pending = True
        elif a == "undo" and self.prep and self.undo:
            self.board, self.cash = self.undo.pop()
            self.message = ""
        elif a == "overlay" and self.prep:
            self.overlay_mode = (self.overlay_mode + 1) % 3
        elif a == "routes_preview" and self.prep:
            self.overlay_mode = 0 if self.overlay_mode == 2 else 2
        elif isinstance(a, int) and self.prep:
            self.tool = a
            self.message = ""
        elif a == "history" and self.history:
            self.report(len(self.history) - 1)
        elif a == "return":
            if self.end:
                self.report(len(self.history) - 1)
            else:
                self.mode = "prep"
                self.tool = 1
                self.message = ""
        elif a == "prev":
            self.report(max(0, self.index - 1))
        elif a == "next":
            self.report(min(len(self.history) - 1, self.index + 1))
        elif a == "compare":
            self.alternate = not self.alternate
        elif a == "retry" and self.index == len(self.history) - 1:
            # 只允许重试最近一波，避免旧快照和新历史混用。
            b = self.history.pop()
            self.board, self.cash = b.opening
            self.hp = b.hp
            self.undo.clear()
            self.failed = False
            self.tool = 1
            self.mode = "prep"
            self.toast(
                f"第 {len(self.history) + 1} 波已还原    上次从{gates(b.decision.team, self.spec)}进攻，损失 {b.result.damage} 点生命"
            )
        elif a == "replay":
            self.start_play()
        elif a == "pause":
            self.paused = not self.paused
        elif a == "speed":
            self.speed = {1: 2, 2: 4, 4: 1}[self.speed]
        elif a == "skip":
            self.report(self.index)
        elif a in ("left", "right"):
            self.paused = True
            self.frame = (
                max(
                    0,
                    min(
                        len(self.battle.result.frames) - 1,
                        int(self.frame) + (1 if a == "right" else -1),
                    ),
                )
                + 0.32
            )
            self._last_sound_tick = int(self.frame)

    def click(self, button):
        """先响应上层按钮，再处理棋盘点选；右键取消工具或关闭弹窗。"""
        if self.pending:
            return
        if button == 3:
            if self.advisor:
                self.action("close")
            elif self.modal:
                self.modal = ""
            elif self.prep:
                self.tool = None
        if button != 1:
            return
        for r, k in reversed(self.buttons):
            if r.collidepoint(self.mouse):
                self.action(k)
                return
        if self.advisor:
            if self.cell in self.terrain.ground or self.cell in self.terrain.rocks:
                self.advisor.pick(self.cell)
            return
        if (
            not self.modal
            and self.mode == "play"
            and self.timeline_rect is not None
            and self.timeline_rect.collidepoint(self.mouse)
        ):
            frames = self.battle.result.frames
            if frames:
                tick = seek_tick_from_x(
                    self.mouse[0],
                    self.timeline_rect.x,
                    self.timeline_rect.width,
                    len(frames),
                )
                self.paused = True
                self.frame = tick + 0.32
                self._last_sound_tick = tick
            return
        if not self.modal and self.cell in self.terrain.ground | self.terrain.rocks:
            self.edit(self.cell)

    def key(self, k):
        """同一按键按当前阶段分派，避免回放时误触发下一波。"""
        if self.advisor:
            if k in (pg.K_ESCAPE, pg.K_b):
                self.action("close")
            else:
                self.advisor.key(k)
            return
        if self.modal:
            if k in (pg.K_ESCAPE, pg.K_F1):
                self.modal = ""
            elif self.modal == "stats":
                if k == pg.K_TAB:
                    self.modal = ""
                elif k == pg.K_LEFT:
                    self.action("prev")
                elif k == pg.K_RIGHT:
                    self.action("next")
            return
        if k == pg.K_F1:
            self.action("help")
        if k == pg.K_m:
            self.action("mute")
        if k == pg.K_ESCAPE:
            if self.prep:
                self.tool = None
            elif self.mode == "play":
                self.paused = True
            elif not self.end:
                self.action("return")
        if self.prep:
            if pg.K_1 <= k <= pg.K_5:
                self.action(k - pg.K_1)
            if k == pg.K_z:
                self.action("undo")
            if k == pg.K_h:
                self.action("overlay")
            if k == pg.K_b:
                self.action("advisor")
            if k == pg.K_r:
                self.action("routes_preview")
            if k in (pg.K_SPACE, pg.K_RETURN):
                self.action("start")
        elif self.mode == "play":
            if k == pg.K_SPACE:
                self.action("pause")
            if k == pg.K_RIGHT:
                self.action("right")
            if k == pg.K_LEFT:
                self.action("left")
        else:
            if k == pg.K_b:
                self.action("advisor")
            if k == pg.K_TAB:
                self.action("stats")
            if k == pg.K_SPACE and not self.end:
                self.action("return")

    def btn(self, x, y, w, h, title, key, style="normal", n=16, enabled=True):
        """绘制按钮并登记可点击区域；禁用项不参与命中测试。"""
        r = pg.Rect(x, y, w, h)
        hover = r.collidepoint(self.mouse) and enabled
        if enabled:
            self.buttons.append((r, key))
        if style == "main":
            fill, c = ("#8df4d9" if hover else TEAL), "#0c2828"
        elif style == "gold":
            fill, c = ("#ffdc99" if hover else GOLD), "#36271b"
        else:
            fill, c = ("#2b4054" if hover else "#202f40"), INK
        if not enabled:
            fill, c = "#192433", "#52677a"
        rect(self.s, fill, r, 9)
        if style == "normal":
            rect(self.s, "#476477" if hover else EDGE, r, 9, 1)
        txt(self.s, title, *r.center, n, c, True, "center", w - 10)

    def header(self):
        """根据当前视图选择波次、金钱与生命值，回放期间不显示未来数据。"""
        s = self.s
        rect(s, "#111c28", (0, 0, W, 72))
        ln(s, EDGE, (0, 71), (W, 71))
        emblem(s, 48, 35, 27)
        txt(s, "余烬要塞", 88, 25, 24, INK, True)
        txt(s, "E M B E R H O L D", 90, 52, 12, GOLD, True, maxw=95)
        for x in (263, 487, 695):
            ln(s, EDGE, (x, 17), (x, 56))
        hp = self.hp
        if self.mode == "play":
            frames = self.battle.result.frames
            t = int(self.frame)
            # 顶栏按当前播放进度显示历史生命，不能提前泄露后续几拍的伤害。
            hp = self.battle.hp - (
                frames[t].damage if self.frame - t > 0.91 else frames[t - 1].damage if t else 0
            )
        elif not self.prep:
            hp = self.battle.hp - self.battle.result.damage
        txt(s, "炉心", 289, 26, 16, MUTED, True)
        txt(s, f"{hp} / {HP}", 457, 26, 21, RED if hp <= 10 else TEAL, True, "right")
        for i in range(15):
            rect(
                s, (RED if hp <= 10 else TEAL) if i * 2 < hp else EDGE, (290 + i * 11, 47, 9, 6), 2
            )
        gem(s, 521, 36)
        txt(s, "金币", 540, 36, 16, MUTED, True)
        txt(s, self.cash if self.prep else self.battle.cash, 662, 35, 26, GOLD, True, "right")
        txt(s, "波次", 718, 36, 16, MUTED, True)
        txt(s, f"0{self.w + 1} / 0{len(self.spec.budget)}", 764, 35, 22, INK, True)
        short_map = "灰壁" if self.spec.key == CLASSIC_SPEC.key else "中庭"
        mode_title = f"{short_map}·经典" if self.classic else f"{short_map} #{self.seed}"
        self.btn(
            856,
            16,
            102,
            40,
            mode_title,
            "mode_switch",
            "normal" if self.classic else "gold",
            n=13,
        )
        self.btn(967, 16, 100, 40, "玩法  F1", "help", n=15)
        self.btn(1079, 16, 97, 40, "地图/重开", "new", n=15)

    def routes(self, team, color):
        """去除多名单位共用的重复路线，用方向箭头显示每条完整计划。"""
        s = self.s
        m = self.metrics
        icon_r = max(12, round(20 * m.scale))
        arrow_shift = round(21 * m.scale)
        tip_len = max(5, round(7 * m.scale))
        back_len = max(3, round(4 * m.scale))
        wing_len = max(4, round(6 * m.scale))
        for path in sorted(set(item[1] for item in team)):
            points = [center(p, m) for p in path]
            pg.draw.lines(s, "#11222b", False, points, max(5, round(7 * m.scale)))
            pg.draw.lines(s, color, False, points, max(2, round(3 * m.scale)))
            for j, ((x, y), (z, t)) in enumerate(zip(points, points[1:])):
                if j % 2:
                    continue
                a, b = (z - x) // m.cell, (t - y) // m.cell
                x += a * arrow_shift
                y += b * arrow_shift
                poly(
                    s,
                    color,
                    [
                        (x + a * tip_len, y + b * tip_len),
                        (x - a * back_len + b * wing_len, y - b * back_len + a * wing_len),
                        (x - a * back_len - b * wing_len, y - b * back_len - a * wing_len),
                    ],
                )
        for i, g in enumerate(self.spec.gates):
            portal(s, *center(g, m), i, direction=gate_direction(g, self.spec), r=icon_r)
        core(s, *center(self.spec.core, m), r=icon_r)

    def _hover_enemy_tip(self, p) -> str:
        """返回战斗播放或暂停阶段悬停格 p 的敌军与待入场城门详情。"""
        if self.mode != "play" or not self.history:
            return ""
        b = self.battle
        frames = b.result.frames
        if not frames:
            return ""
        t = max(0, min(int(self.frame), len(frames) - 1))
        f = self.frame - t
        frame = frames[t]
        mod = get_modifier(b.modifier)
        before_steps = frame.before_steps or {}

        occupants: list[tuple[int, int, int, bool]] = []
        for i, k, before_cell, hp_before in frame.before:
            if f <= 0.24:
                cell_now, hp_now = before_cell, hp_before
            else:
                if i not in frame.after:
                    continue
                path = b.decision.team[i][1]
                idx = before_steps.get(i, path.index(before_cell))
                end = len(path) - 1 - frame.after[i][2]
                m_idx = idx + (end - idx) * min(1.0, (f - 0.24) / 0.67)
                cell_now = path[min(end, round(m_idx))]
                hp_now = frame.after[i][1]
            if cell_now == p:
                occupants.append((i, k, hp_now, i in frame.waiting))

        parts: list[str] = []
        if occupants:
            if len(occupants) == 1:
                _, k, hp_now, waiting = occupants[0]
                max_hp = mod.unit_health(k)
                parts.append(f"{UNITS[k].name}  血量 {hp_now}/{max_hp}")
            else:
                by_kind: dict[int, int] = {}
                total_hp = 0
                total_max = 0
                min_hp: int | None = None
                for _, k, hp_now, _ in occupants:
                    by_kind[k] = by_kind.get(k, 0) + 1
                    total_hp += hp_now
                    total_max += mod.unit_health(k)
                    min_hp = hp_now if min_hp is None else min(min_hp, hp_now)
                roster = "、".join(f"{UNITS[k].name}×{cnt}" for k, cnt in sorted(by_kind.items()))
                parts.append(
                    f"{len(occupants)} 名（{roster}）  残血 {min_hp}  总血 {total_hp}/{total_max}"
                )
            if any(w_flag for _, _, _, w_flag in occupants):
                parts.append("[射程外集结]")
        if p in frame.pending_gates:
            parts.append("[分批待入场]")
        return "  ".join(parts)

    def grid(self):
        """叠加射程预览、火力热力图、建筑、干扰标记、回放与底部提示，不修改实际棋盘。"""
        s = self.s
        m = self.metrics
        spec = self.spec
        half = m.half
        tile_size = m.cell - 1
        tile_rad = max(2, round(4 * m.scale))
        icon_r = max(12, round(20 * m.scale))
        p = self.cell
        board = self.shown
        if isinstance(self.advisor, ReviewPanel) and self.advisor.alternate:
            # 重算路线下要同步更新电磁干扰标记，不能只抹去建筑图标。
            board = board.copy()
            del board[self.advisor.choice.cell]
        mod = self.current_modifier
        tip = ""
        defense = (
            self.defense_map()
            if self.prep and self.overlay_mode >= 1 and not self.advisor
            else None
        )
        jammed = (
            defense.jammed_towers
            if defense is not None
            else (
                Field(board, terrain=self.terrain, modifier=mod).jammed_towers
                if mod.effective_emp_count(spec) > 0 and board
                else frozenset()
            )
        )
        if defense is not None:
            has_fire = defense.covered_cells > 0
            for q, val in defense.risk.items():
                u, v = center(q, m)
                s.blit(heat_tile(risk_level(val), has_fire, m.cell), (u - half + 1, v - half + 1))
            if self.overlay_mode == 2:
                weak_idx = defense.weakest_gate.gate_index if defense.weakest_gate else -1
                for route in defense.safest_routes:
                    if route.gate_index != weak_idx:
                        dashed_route(s, route.path, CYAN, False, m)
                if defense.weakest_gate is not None:
                    dashed_route(s, defense.weakest_gate.path, GOLD, True, m)
            for i, g in enumerate(spec.gates):
                portal(s, *center(g, m), i, direction=gate_direction(g, spec), r=icon_r)
            core(s, *center(spec.core, m), r=icon_r)
        if self.mode == "report" and not self.advisor:
            d = self.battle.decision
            self.routes(d.rival if self.alternate else d.team, CYAN if self.alternate else ORANGE)
        if p in self.terrain.ground | self.terrain.rocks and not self.modal:
            a, b = center(p, m)
            enemy_tip = self._hover_enemy_tip(p) if not self.advisor else ""
            k = board.get(p, self.tool if self.prep else None)
            spacing_blocked = (
                self.prep
                and p not in board
                and k is not None
                and k < 3
                and has_adjacent_attack_tower(board, p)
            )
            valid = p in self.terrain.buildable and p not in board and not spacing_blocked
            if k is not None and k < 3 and (valid or p in board):
                r = mod.effective_radius(TOWERS[k].radius)
                cover = pg.Surface((tile_size, tile_size), pg.SRCALPHA)
                rect(cover, (*pg.Color(COLORS[k])[:3], 41), (0, 0, tile_size, tile_size), tile_rad)
                rect(
                    cover, (*pg.Color(COLORS[k])[:3], 62), (0, 0, tile_size, tile_size), tile_rad, 1
                )
                for q in self.terrain.ground:
                    if dist(p, q) <= r:
                        u, v = center(q, m)
                        s.blit(cover, (u - half + 1, v - half + 1))
            if p in board:
                name, price_, r, hit, delay = TOWERS[k]
                eff_r = mod.effective_radius(r)
                eff_delay = delay + (1 if p in jammed else 0)
                tip = f"{name}    售价 {price_ * 3 // 5}" if self.prep else name
                if self.mode == "report":
                    shots = [
                        shot
                        for frame in self.battle.result.frames
                        for shot in frame.shots
                        if shot[0] == p
                    ]
                    tip += f"    实战命中 {len(shots)} 次    击杀 {sum(q[-1] for q in shots)}"
                elif k != 3:
                    tip += f"    射程 {eff_r}    伤害 {hit}    每 {eff_delay} 拍开火"
                    if k == 1:
                        tip += "    破甲"
                    elif k == 2:
                        tip += f"    1格{round(MORTAR_SPLASH_RATIO * 100)}%溅射"
                else:
                    tip += "    可贴塔导流（幽影可穿行）"
                if p in jammed:
                    tip += "    [电磁干扰]"
                if enemy_tip:
                    tip += f"  |  {enemy_tip}"
            elif enemy_tip:
                if p in spec.gates:
                    tip = f"{spec.gate_names[spec.gates.index(p)]}  {enemy_tip}"
                else:
                    tip = enemy_tip
            elif p in spec.gates:
                tip = spec.gate_names[spec.gates.index(p)] + "    敌军入口，不可建造"
            elif p == spec.core:
                tip = f"炉心（{spec.name}）    守住六波，生命值不能归零"
            elif p in self.terrain.core_zone:
                tip = f"炉心护域（{spec.core_buffer} 格）    禁建防塔与路障，防止贴核围堵"
            elif p in self.terrain.rocks:
                tip = "岩石    阻挡通行，不阻挡射击"
            elif self.prep and k is not None and k < 4:
                if spacing_blocked:
                    tip = f"{TOWERS[k].name}    攻击塔不能紧贴相邻（含斜邻），请保留间距或改用路障"
                elif defense is not None:
                    cur_risk = defense.risk.get(p, 0.0)
                    cur_cov = defense.coverage.get(p, 0)
                    preview = self.placement_preview(p, k)
                    if preview is None:
                        err = build_error(board, 9999, p, k, terrain=self.terrain)
                        tip = f"{TOWERS[k].name}    {err or '此处无法建造'}"
                    elif k == 3:
                        tip = (
                            f"路障  {TOWERS[k].cost}金   |   "
                            f"各门避火步数 {preview.route_step_delta:+d}   "
                            f"最弱门暴露 {preview.weakest_exposure_before:.0f}"
                            f"→{preview.weakest_exposure_after:.0f}"
                        )
                    else:
                        tip = (
                            f"{TOWERS[k].name}  {TOWERS[k].cost}金   |   "
                            f"此格 {cur_risk:.0f}/拍({cur_cov}塔)   "
                            f"新覆盖 +{preview.new_covered} 格"
                        )
                    tower(s, a, b, k, max(10, round(15 * m.scale)))
                else:
                    tip = f"{TOWERS[k].name}    花费 {TOWERS[k].cost} 金币    左键放置    右键取消"
                    tower(s, a, b, k, max(10, round(15 * m.scale)))
            elif defense is not None and p in defense.risk:
                cur_risk = defense.risk[p]
                cur_cov = defense.coverage[p]
                tip = (
                    f"火力覆盖 {cur_risk:.1f}/拍（{cur_cov} 塔覆盖）"
                    if cur_cov > 0
                    else "火力盲区（0 塔覆盖）"
                )
            outline = (
                CYAN if (enemy_tip and p not in board) else (TEAL if valid or p in board else RED)
            )
            rect(s, outline, (a - half + 1, b - half + 1, tile_size, tile_size), tile_rad + 1, 2)
        for q, k in board.items():
            cx, cy = center(q, m)
            tower(s, cx, cy, k, icon_r)
            if q in jammed:
                jammed_badge(s, cx, cy, scale=m.scale)
        if self.advisor:
            return
        if self.mode == "play":
            self.animate()
        if self.message and time.monotonic() < self.until:
            tip = self.message
            txt(s, tip, 324, 784, 15, GOLD, True, "center", 580)
        elif tip:
            txt(s, f"({p[0]}, {p[1]})", 30, 784, 15, TEAL, True)
            txt(s, tip, 114, 784, 15, INK, False, "left", 506)
        elif defense is not None:
            for x, level, label_text in [
                (34, 0, "盲区"),
                (98, 1, "低火"),
                (162, 2, "中火"),
                (226, 3, "高火"),
                (290, 4, "集火"),
            ]:
                dot(s, HEAT_COLORS[level], (x, 784), 5)
                txt(s, label_text, x + 11, 784, 14, MUTED)
            weak = defense.weakest_gate
            ratio = round(defense.coverage_ratio * 100)
            summary = f"覆盖 {ratio}%"
            if weak is not None:
                summary += f"   最弱入口：{weak.gate_name}（暴露 {weak.exposure:.0f}）"
            txt(
                s,
                summary,
                622,
                784,
                14,
                GOLD if self.overlay_mode == 2 else TEAL,
                True,
                "right",
                282,
            )
        else:
            for x, c, m_text in [
                (32, ORANGE, "敌军入口"),
                (118, TEAL, f"炉心·{spec.name}"),
                (250, GOLD, "炉心护域"),
                (338, "#8596a6", "岩石"),
                (396, CYAN, "悬停查射程与敌军详情"),
            ]:
                dot(s, c, (x, 784), 5)
                txt(s, m_text, x + 11, 784, 14, MUTED)
        self.btn(
            634,
            770,
            90,
            28,
            "静音 M" if self.audio.muted else "音效 M",
            "mute",
            "gold" if self.audio.muted else "normal",
            n=13,
        )

    def animate(self):
        """根据整数拍取快照，再用小数部分绘制开火、等待、移动、击杀和扣血。"""
        s = self.s
        m = self.metrics
        scale = m.scale
        b = self.battle
        mod = get_modifier(b.modifier)
        t = int(self.frame)
        f = self.frame - t
        frame = b.result.frames[t]
        before = frame.before
        shots = frame.shots
        after = frame.after
        events = frame.events
        before_steps = frame.before_steps or {}
        waiting_ids = frame.waiting
        pending_gates = frame.pending_gates

        for gate in pending_gates:
            gx, gy = center(gate, m)
            pending_badge(s, gx, gy, scale=scale)

        # 多名敌军可能经过相同路段，用身后的渐短线段指示前进方向。
        for i, k, p, _ in before:
            path = b.decision.team[i][1]
            j = before_steps.get(i, path.index(p))
            for n in range(1, min(4, j) + 1):
                a, c = center(path[j - n], m)
                u, v = center(path[j - n + 1], m)
                ln(
                    s,
                    ENEMY[k],
                    ((a + u) // 2, (c + v) // 2),
                    ((a + u) // 2 + (u - a) // 4, (c + v) // 2 + (v - c) // 4),
                    max(1, round((5 - n) * scale)),
                )
        positions = {i: center(p, m) for i, k, p, hp in before}
        mortar_blasted = set()
        for pos, i, hit, dead in shots:
            x, y = positions[i]
            if f < 0.39:
                c = COLORS[b.board[pos]]
                ln(s, c, center(pos, m), (x, y), max(2, round(4 * scale)))
                ln(s, INK, center(pos, m), (x, y), 1)
                glow(s, x, y, max(14, round(22 * scale)), c, 175)
            if b.board[pos] == 2 and pos not in mortar_blasted:
                mortar_blasted.add(pos)
                blast_ring(s, x, y, f, scale=scale)
            if dead and f < 0.72:
                dot(s, GOLD, (x, y), max(3, int((5 + 19 * f) * scale)), 2)
                for n in range(6):
                    dot(
                        s,
                        ORANGE,
                        (x + math.cos(n) * f * 35 * scale, y + math.sin(n) * f * 35 * scale),
                        2,
                    )
        # 前 24% 时间表现塔开火，其余时间沿显式步数插值，支持原地集结等待且无 path.index 偏差。
        stacks: dict[tuple[int, int], list[tuple[int, int, int, bool]]] = {}
        for i, k, p, hp in before:
            if f > 0.24:
                if i not in after and not any(j == i for j, v in events):
                    continue
                path = b.decision.team[i][1]
                idx = before_steps.get(i, path.index(p))
                end = len(path) - 1 - (after[i][2] if i in after else 0)
                m_idx = idx + (end - idx) * min(1, (f - 0.24) / 0.67)
                j = min(int(m_idx), end)
                x, y = center(path[j], m)
                if j < end:
                    u, v = center(path[j + 1], m)
                    x += (u - x) * (m_idx - j)
                    y += (v - y) * (m_idx - j)
                if i in after:
                    hp = after[i][1]
            else:
                x, y = center(p, m)
            stacks.setdefault((round(x), round(y)), []).append((i, k, hp, i in waiting_ids))

        # 同格有多名单位时在格内做轻量视觉散开；超过 4 名时用角标显示总人数。
        enemy_r = max(11, round(17 * scale))
        bar_w = max(20, round(28 * scale))
        bar_y_off = max(13, round(18 * scale))
        badge_x = max(8, round(12 * scale))
        badge_y = max(6, round(8 * scale))
        badge_r = max(7, round(9 * scale))
        spread = max(4, round(6 * scale))
        spread_offsets = {
            2: ((-spread, -spread // 2), (spread, spread // 2)),
            3: ((0, -spread), (-spread, spread // 2), (spread, spread // 2)),
            4: ((-spread, -spread), (spread, -spread), (-spread, spread), (spread, spread)),
        }
        for (x, y), units in stacks.items():
            any_waiting = any(w_flag for _, _, _, w_flag in units)
            if any_waiting:
                rally_ring(s, x, y, f, scale=scale)
            if len(units) in spread_offsets:
                sub_r = max(9, round(enemy_r * 0.78))
                sub_bar_w = max(14, round(bar_w * 0.72))
                sub_bar_y = max(10, round(bar_y_off * 0.76))
                for (dx, dy), (_, k, hp, _) in zip(spread_offsets[len(units)], units):
                    ux, uy = x + dx, y + dy
                    enemy(s, ux, uy, k, sub_r)
                    ratio = min(1.0, max(0.0, hp / mod.unit_health(k)))
                    rect(s, "#0a121b", (ux - sub_bar_w // 2, uy - sub_bar_y, sub_bar_w, 3), 1)
                    rect(
                        s,
                        ENEMY[k],
                        (
                            ux - sub_bar_w // 2,
                            uy - sub_bar_y,
                            max(1, int(sub_bar_w * ratio)),
                            3,
                        ),
                        1,
                    )
                continue
            _, k, hp, _ = min(units, key=lambda u: u[2])
            enemy(s, x, y, k, enemy_r)
            if len(units) > 1:
                dot(s, "#111b29", (x + badge_x, y + badge_y), badge_r)
                txt(
                    s,
                    len(units),
                    x + badge_x,
                    y + badge_y,
                    max(10, round(12 * scale)),
                    INK,
                    True,
                    "center",
                )
            ratio = min(1.0, max(0.0, hp / mod.unit_health(k)))
            rect(s, "#0a121b", (x - bar_w // 2, y - bar_y_off, bar_w, 4), 1)
            rect(
                s,
                ENEMY[k],
                (x - bar_w // 2, y - bar_y_off, max(1, int(bar_w * ratio)), 4),
                1,
            )
        if events and f > 0.74:
            x, y = center(self.spec.core, m)
            glow(s, x, y, max(32, round(48 * scale)), RED, 210)
            txt(s, "−" + str(sum(v for _, v in events)), x - 5, y - 30, 21, RED, True, "right")

    def prep_panel(self):
        """显示建筑卡片、出售按钮和本波已解锁的兵种，不提前展示进攻计划。"""
        s = self.s
        rect(s, PANEL, (744, 86, 432, 462), 16)
        txt(s, "布防工坊", 766, 120, 22, INK, True)
        overlay_label, overlay_style = (
            ("态势  H", "normal"),
            ("热力  H", "main"),
            ("热力+路 H", "gold"),
        )[self.overlay_mode]
        self.btn(866, 102, 94, 35, "参谋  B", "advisor", "gold", 14, enabled=not self.pending)
        self.btn(968, 102, 99, 35, overlay_label, "overlay", overlay_style, n=14)
        self.btn(1075, 102, 81, 35, "撤销  Z", "undo", n=14, enabled=bool(self.undo))
        barricades_used = sum(1 for kind in self.board.values() if kind == 3)
        mod = self.current_modifier
        spec = self.spec
        for k, (name, cost, r, hit, delay) in enumerate(TOWERS):
            y = 155 + k * 78
            box = pg.Rect(762, y, 396, 68)
            self.buttons.append((box, k))
            active = k == self.tool
            hover = box.collidepoint(self.mouse)
            c = COLORS[k]
            rect(s, "#243c4b" if active else "#233545" if hover else "#1a2939", box, 11)
            rect(s, c if active else "#41576a" if hover else EDGE, box, 11, 2 if active else 1)
            tower(s, 795, y + 34, k, 25)
            txt(s, name, 833, y + 21, 18, c, True)
            txt(s, f"[ {k + 1} ]", 913, y + 21, 13, MUTED)
            if k == 3:
                info = f"限 {barricades_used}/{spec.max_barricades} 座 · 可贴塔导流（幽影可穿）"
            elif k == 2:
                info = f"射程 {mod.effective_radius(r)}   伤害 {hit}   {round(MORTAR_SPLASH_RATIO * 100)}%溅射 · {delay}拍"
            elif k == 1:
                info = f"射程 {mod.effective_radius(r)}   伤害 {hit}   破甲 · {delay}拍"
            else:
                info = f"射程 {mod.effective_radius(r)}   伤害 {hit}   每 {delay} 拍开火"
            txt(s, info, 833, y + 47, 14, MUTED, maxw=310)
            gem(s, 1091, y + 22)
            can_buy = self.cash >= cost and (k != 3 or barricades_used < spec.max_barricades)
            txt(s, cost, 1139, y + 21, 18, GOLD if can_buy else RED, True, "right")
        self.btn(
            762,
            472,
            186,
            54,
            "出售  [5]   返还 60% ",
            4,
            "gold" if self.tool == 4 else "normal",
            15,
        )
        self.btn(958, 472, 200, 54, "查看往期战报", "history", n=15, enabled=bool(self.history))
        rect(s, PANEL, (744, 562, 432, 142), 16)
        txt(s, "敌军情报", 765, 585, 18, INK, True)
        badges: list[str] = []
        if self.difficulty != DEFAULT_DIFFICULTY:
            badges.append(DIFFICULTY_LABELS[self.difficulty])
        if self.ai_mode != DEFAULT_AI_MODE:
            badges.append(f"AI·{AI_MODE_LABELS[self.ai_mode]}")
        if badges:
            badge_col = (
                RED
                if self.difficulty != DEFAULT_DIFFICULTY
                else ORANGE
                if self.ai_mode == "basic"
                else CYAN
            )
            txt(
                s,
                " · ".join(badges),
                856,
                585,
                13,
                badge_col,
                True,
                maxw=185,
            )
        budget_now = mod.effective_budget(self.w, spec.budget)
        txt(
            s,
            f"兵力预算   {budget_now}",
            1155,
            585,
            16,
            GOLD if budget_now > spec.budget[self.w] else ORANGE,
            True,
            "right",
        )
        mod_bg = "#173234" if mod.is_positive else ("#261c36" if not mod.is_none else "#1a2736")
        mod_edge = TEAL if mod.is_positive else (VIOLET if not mod.is_none else EDGE)
        mod_col = TEAL if mod.is_positive else (GOLD if not mod.is_none else MUTED)
        rect(s, mod_bg, (762, 603, 396, 26), 7)
        rect(s, mod_edge, (762, 603, 396, 26), 7, 1)
        mod_text = (
            f"本波词条：{mod.name} · {mod.summary_for(spec)}"
            if not mod.is_none
            else (
                f"{spec.name}固定地形 · 无战场词条"
                if self.classic
                else "本波词条：常规攻势 · 无特殊变化"
            )
        )
        txt(s, mod_text, 774, 616, 13, mod_col, not mod.is_none, maxw=372)
        for i, (name, _, _, damage) in enumerate(UNITS):
            x = 782 + 127 * i
            locked = i == 2 and self.w < 2
            enemy(s, x, 650, i, 15)
            txt(s, name, x + 23, 649, 15, MUTED if locked else INK, True)
            if locked:
                sub = "第 3 波解锁"
            elif i == 1:
                sub = f"-{damage}生命 · {HEAVY_ARMOR}护甲"
            elif i == 2:
                sub = f"-{damage}生命 · 穿路障"
            else:
                sub = f"突破 -{damage} 生命"
            txt(s, sub, x - 13, 681, 13, MUTED, maxw=118)
        self.btn(
            744,
            718,
            432,
            66,
            "智能体正在推演…" if self.pending else f"开始第 {self.w + 1} 波      [ 空格 ]",
            "start",
            "main",
            20,
        )

    def action_panel(self):
        """播放时展示逐拍事件，结束后展示预测与实战对照及重试入口。"""
        s = self.s
        b = self.battle
        d = b.decision
        analytics = build_wave_analytics(self.history, self.index)
        play = self.mode == "play"
        last = self.end and self.index == len(self.history) - 1
        win = last and self.hp > 0
        title = "交战中" if play else ("守城成功" if win else "炉心失守") if last else "波次战报"
        rect(s, PANEL, (744, 86, 432, 618), 16)
        txt(s, title, 765, 124, 24, TEAL if win else RED if last and not play else INK, True)
        if play:
            txt(
                s,
                f"{self.speed}×   /   " + ("已暂停" if self.paused else "实时播放"),
                1154,
                124,
                16,
                GOLD,
                True,
                "right",
            )
        else:
            self.timeline_rect = None
            self.btn(888, 105, 104, 38, "统计  Tab", "stats", n=14)
            self.btn(1000, 105, 72, 38, "上一波", "prev", n=14, enabled=self.index > 0)
            self.btn(
                1080,
                105,
                76,
                38,
                "下一波",
                "next",
                n=14,
                enabled=self.index < len(self.history) - 1,
            )
        mod = get_modifier(b.modifier)
        spec = self.spec
        ln(s, EDGE, (764, 157), (1156, 157))
        txt(s, "攻城编队", 766, 184, 17, MUTED, True)
        txt(
            s,
            f"花费  {price(d.team, mod)} / {mod.effective_budget(self.index, spec.budget)}",
            1154,
            184,
            16,
            GOLD,
            True,
            "right",
        )
        txt(s, describe(d.team), 766, 220, 20, ORANGE, True, maxw=384)
        gate_line = "进攻入口    " + gates(d.team, spec)
        if not mod.is_none:
            gate_line += f"    ·    {mod.name}"
        txt(s, gate_line, 766, 257, 15, INK, False, "left", 388)
        if play:
            tick = int(self.frame)
            frames = b.result.frames
            bar_x, bar_y, bar_w, bar_h = 766, 344, 388, 9
            self.timeline_rect = pg.Rect(bar_x, bar_y - 12, bar_w, 34)
            hover_bar = not self.modal and self.timeline_rect.collidepoint(self.mouse)
            txt(s, f"第 {tick} 拍", 766, 314, 18, INK, True)
            if hover_bar and frames:
                preview_tick = seek_tick_from_x(self.mouse[0], bar_x, bar_w, len(frames))
                txt(s, f"点击跳转  第 {preview_tick} 拍", 1154, 314, 14, CYAN, True, "right")
            else:
                txt(s, f"{tick + 1} / {len(frames)}", 1154, 314, 16, MUTED, False, "right")
            rect(s, EDGE, (bar_x, bar_y, bar_w, bar_h), 4)
            fill_w = max(4, round(bar_w * self.frame / len(frames))) if frames else 0
            rect(s, TEAL, (bar_x, bar_y, min(bar_w, fill_w), bar_h), 4)
            span = max(1, len(frames) - 1)
            for marker in analytics.timeline_markers:
                mx = bar_x + round(bar_w * marker.tick / span)
                marker_color = RED if marker.leak_damage > 0 else CYAN
                dot(s, marker_color, (mx, bar_y + bar_h // 2), 4 if marker.leak_damage else 3)
            thumb_x = bar_x + round(bar_w * min(tick, span) / span)
            dot(s, "#0c141e", (thumb_x, bar_y + bar_h // 2), 7)
            dot(s, INK, (thumb_x, bar_y + bar_h // 2), 5)
            dot(s, CYAN, (771, 370), 3)
            txt(s, "击杀拍", 780, 370, 12, MUTED)
            dot(s, RED, (838, 370), 3)
            txt(s, "突破拍", 847, 370, 12, MUTED)
            txt(s, "点击进度条可定位任意拍", 1154, 370, 12, MUTED, False, "right")
            text = []
            for pos, i, hit, dead in frames[tick].shots:
                text.append(
                    f"{TOWERS[b.board[pos]].name} {pos}   命中 {UNITS[d.team[i][0]].name}   −{hit}"
                    + ("   击杀" if dead else "")
                )
            for i, value in frames[tick].events:
                text.insert(0, f"{UNITS[d.team[i][0]].name}突破   炉心 −{value}")
            idle_msg = (
                "敌军正在射程外集结待命…"
                if frames[tick].waiting
                else (
                    "敌军分批入场中…"
                    if frames[tick].pending_gates and not frames[tick].before
                    else "敌军行进中…"
                )
            )
            for j, line in enumerate(text[:5] or [idle_msg]):
                txt(s, line, 766, 404 + 29 * j, 15, MUTED if not text else INK, maxw=388)
            self.btn(764, 563, 185, 47, "上一拍    ←", "left")
            self.btn(961, 563, 195, 47, "下一拍    →", "right")
            self.btn(
                764,
                625,
                185,
                52,
                "继续   [空格]" if self.paused else "暂停   [空格]",
                "pause",
                "main",
            )
            self.btn(961, 625, 195, 52, f"播放速度   {self.speed}×", "speed")
            self.btn(744, 718, 432, 66, "跳至本波战报", "skip", n=18)
            return
        kills = analytics.wave_summary.kills
        for j, (key, val) in enumerate(
            [
                ("击杀", kills),
                ("突破", b.result.leaks),
                ("预计伤害", d.forecast),
                ("实际伤害", b.result.damage),
            ]
        ):
            x = 812 + 99 * j
            txt(s, key, x, 307, 15, MUTED, False, "center")
            txt(s, val, x, 342, 23, TEAL if j == 0 else ORANGE if j == 3 else INK, True, "center")
        ln(s, EDGE, (764, 371), (1156, 371))
        txt(s, "智能体复盘", 766, 403, 18, INK, True)
        txt(
            s,
            f"{d.paths} 条路线   {d.count} 次推演   {d.ms} ms",
            1154,
            403,
            14,
            MUTED,
            False,
            "right",
        )
        # 展示实际运行的算法与本波采用的协同战术标签。
        if self.ai_mode == "basic":
            strategy = "仅最短路   ·   基础直攻"
        else:
            strategy = "A* 寻路   /   束搜索"
            if d.genetic_count:
                strategy += f"   /   遗传 +{d.genetic_count}"
            if self.ai_mode == "standard":
                strategy += "   ·   标准混合"
            else:
                tags = tactics_tags(d.team, spec)
                if tags:
                    strategy += "   ·   " + "、".join(tags)
        txt(s, strategy, 766, 429, 14, TEAL, maxw=386)
        team = d.rival if self.alternate else d.team
        txt(
            s,
            ("备选  /  " if self.alternate else "实战  /  ")
            + gates(team, spec)
            + "   "
            + describe(team),
            766,
            458,
            16,
            CYAN if self.alternate else ORANGE,
            True,
            maxw=380,
        )
        txt(s, f"实战伤害 {d.forecast}     备选伤害 {d.alternative}", 766, 485, 16)
        diff = d.forecast - d.alternative
        why = "两案伤害相同，切换路线可比较进攻路径。"
        if diff:
            same_order = tuple(item[0] for item in d.team) == tuple(item[0] for item in d.rival)
            reason = "改换路线" if same_order else "调整进攻方案"
            why = f"{reason}后，多打掉 {diff} 点炉心生命。"
        if d.forecast == 0:
            why = "所有试算方案都被拦截，本波未能破防。"
        txt(s, why, 766, 516, 15, MUTED, maxw=385)
        self.btn(
            764, 553, 137, 47, "显示实际路线" if self.alternate else "对比备选路线", "compare", n=15
        )
        self.btn(910, 553, 112, 47, "回放本波", "replay", n=15)
        self.btn(1031, 553, 125, 47, "布防复盘  B", "advisor", "gold", n=15)
        bonus_income = mod.effective_bonus_income(spec)
        income_text = f"+{spec.income}" + (f" (+{bonus_income} 悬赏)" if bonus_income else "")
        summary = f"炉心 {b.hp} → {b.hp - b.result.damage}     守城收入 {income_text} 金币"
        if last:
            summary = f"共守住 {len(self.history) - (not win)} 波    " + (
                "战报写入失败" if self.failed else "本局战报已保存"
            )
        txt(s, summary, 960, 652, 16, TEAL if not last or win else GOLD, True, "center")
        if self.index == len(self.history) - 1:
            self.btn(744, 718, 158, 66, "重试本波", "retry", n=17)
            self.btn(
                914,
                718,
                262,
                66,
                "再来一局" if last else f"进入第 {len(self.history) + 1} 波布防",
                "reset" if last else "return",
                "main",
                18,
            )
        else:
            self.btn(
                744,
                718,
                432,
                66,
                "返回终局" if self.end else f"返回第 {len(self.history) + 1} 波布防",
                "return",
                "main",
                20,
            )

    def stats_modal(self):
        """绘制基于 stats.py 的复盘统计弹窗：左侧本波单塔排行，右侧整局逐波趋势。"""
        s = self.s
        analytics = build_wave_analytics(self.history, self.index)
        ws = analytics.wave_summary
        ms = analytics.match_summary

        rect(s, PANEL, (132, 54, 936, 700), 19)
        rect(s, EDGE, (132, 54, 936, 700), 19, 1)
        emblem(s, 174, 98, 22)
        txt(s, f"复盘统计  ·  第 {ws.wave} 波", 210, 98, 23, INK, True)
        self.btn(746, 79, 82, 38, "上一波", "prev", n=14, enabled=self.index > 0)
        self.btn(
            836,
            79,
            82,
            38,
            "下一波",
            "next",
            n=14,
            enabled=self.index < len(self.history) - 1,
        )
        self.btn(930, 79, 108, 38, "关闭  Esc", "quitmodal", n=14)
        ln(s, EDGE, (160, 134), (1040, 134))

        status = "六波通关" if ms.won else ("炉心失守" if ms.complete else "对局进行中")
        status_color = TEAL if ms.won else (RED if ms.complete else GOLD)
        cards = [
            ("整局状态", f"{status} ({ms.waves_cleared}/{ms.waves_played})", status_color),
            ("累计战果", f"损血 {ms.total_damage}  ·  击杀 {ms.total_kills}", ORANGE),
            ("敌军投入", f"{ms.total_enemy_cost} / {ms.total_budget} 预算", GOLD),
            ("智能体耗时", f"均值 {ms.mean_ms:.1f} ms  ·  峰值 {ms.max_ms} ms", CYAN),
        ]
        for idx, (head, val, col) in enumerate(cards):
            cx = 160 + idx * 224
            rect(s, "#192636", (cx, 150, 210, 72), 11)
            rect(s, EDGE, (cx, 150, 210, 72), 11, 1)
            txt(s, head, cx + 14, 171, 13, MUTED, True)
            txt(s, val, cx + 14, 200, 16, col, True, maxw=184)

        # 左栏：本波单塔输出排行（按标称伤害降序）。
        rect(s, "#111b27", (160, 240, 448, 492), 13)
        rect(s, EDGE, (160, 240, 448, 492), 13, 1)
        txt(s, f"第 {ws.wave} 波单塔输出排行", 180, 268, 17, INK, True)
        txt(
            s,
            f"总开火 {analytics.total_shots}  ·  标称伤害 {analytics.total_tower_damage}",
            588,
            268,
            13,
            MUTED,
            False,
            "right",
        )
        ln(s, EDGE, (178, 290), (590, 290))
        if not analytics.ranked_towers:
            txt(s, "本波无已建造防塔", 384, 460, 16, MUTED, False, "center")
        else:
            shown = analytics.ranked_towers[:7]
            for row_i, row in enumerate(shown):
                ry = 304 + row_i * 54
                st = row.stat
                rect(s, "#182636", (176, ry, 416, 46), 9)
                tower(s, 200, ry + 23, st.tower_id, 14)
                txt(
                    s,
                    f"{st.name} {st.cell}",
                    224,
                    ry + 15,
                    14,
                    COLORS[st.tower_id],
                    True,
                )
                txt(
                    s,
                    f"开火 {st.shots}   伤害 {st.damage}   击杀 {st.kills}",
                    578,
                    ry + 15,
                    13,
                    INK if st.shots else MUTED,
                    False,
                    "right",
                )
                rect(s, "#0e1722", (224, ry + 31, 354, 7), 3)
                if row.bar_ratio > 0:
                    bw = max(6, round(354 * row.bar_ratio))
                    rect(s, COLORS[st.tower_id], (224, ry + 31, bw, 7), 3)
            if len(analytics.ranked_towers) > len(shown):
                extra = len(analytics.ranked_towers) - len(shown)
                txt(
                    s,
                    f"另有 {extra} 座较低输出/路障建筑未展开",
                    384,
                    690,
                    12,
                    MUTED,
                    False,
                    "center",
                )
        txt(
            s,
            "注：标称伤害按命中累加（含过杀）；路障与未开火塔计 0",
            384,
            715,
            12,
            MUTED,
            False,
            "center",
        )

        # 右栏：整局逐波炉心生命与损血趋势。
        rect(s, "#111b27", (624, 240, 416, 492), 13)
        rect(s, EDGE, (624, 240, 416, 492), 13, 1)
        txt(s, "整局逐波趋势（炉心 / 损血）", 644, 268, 17, INK, True)
        txt(s, f"当前剩余 {ms.final_hp} / {HP}", 1020, 268, 13, TEAL, True, "right")
        ln(s, EDGE, (642, 290), (1022, 290))
        for w_i in range(len(self.spec.budget)):
            wy = 304 + w_i * 68
            played = w_i < len(ms.waves)
            selected = w_i == self.index
            rect(s, "#1b2e3d" if selected else "#162230", (640, wy, 384, 58), 9)
            if selected:
                rect(s, TEAL, (640, wy, 384, 58), 9, 2)
            if not played:
                txt(s, f"第 {w_i + 1} 波   ·   尚未开战", 656, wy + 29, 14, MUTED)
                continue
            wv = ms.waves[w_i]
            gate_text = "、".join(wv.gates)
            txt(s, f"第 {wv.wave} 波", 656, wy + 18, 15, TEAL if selected else INK, True)
            txt(s, f"{gate_text}   ·   {wv.ticks} 拍", 726, wy + 18, 13, MUTED, maxw=138)
            txt(
                s,
                f"损血 {wv.damage}（备选 {wv.alternative}）",
                1008,
                wy + 18,
                13,
                ORANGE if wv.damage else TEAL,
                True,
                "right",
            )
            rect(s, "#0e1722", (656, wy + 38, 250, 9), 4)
            hp_col = RED if wv.hp_after <= 10 else TEAL
            if wv.hp_after > 0:
                rect(s, hp_col, (656, wy + 38, max(5, round(250 * wv.hp_after / HP)), 9), 4)
            txt(
                s,
                f"{wv.hp_before} → {wv.hp_after}",
                1008,
                wy + 42,
                13,
                hp_col,
                True,
                "right",
            )

    def overlay(self):
        """绘制帮助、复盘统计与重开确认弹窗，阻止操作底层棋盘。"""
        s = self.s
        # 弹窗覆盖底层控件时清除旧热区，防止点击穿透。
        self.buttons = []
        shade = pg.Surface((W, H), pg.SRCALPHA)
        shade.fill((4, 10, 17, 200))
        s.blit(shade, (0, 0))
        if self.modal == "new":
            rect(s, PANEL, (278, 108, 644, 584), 18)
            rect(s, EDGE, (278, 108, 644, 584), 18, 1)
            txt(s, "重新开始 / 选择地图与难度", 600, 144, 23, INK, True, "center")
            cur_diff = (
                f" · {DIFFICULTY_LABELS[self.difficulty]}"
                if self.difficulty != DEFAULT_DIFFICULTY
                else ""
            )
            cur_ai = (
                f" · AI：{AI_MODE_LABELS[self.ai_mode]}" if self.ai_mode != DEFAULT_AI_MODE else ""
            )
            cur_desc = (
                f"当前：{self.spec.name} · 固定地形（无词条）{cur_diff}{cur_ai}"
                if self.classic
                else f"当前：{self.spec.name} · 随机地形 #{self.seed}{cur_diff}{cur_ai}"
            )
            txt(s, cur_desc, 600, 176, 14, GOLD, True, "center", 584)
            for idx, m_spec in enumerate(ALL_MAP_SPECS):
                mx = 308 + idx * 298
                box = pg.Rect(mx, 200, 286, 114)
                selected = self._modal_map_key == m_spec.key
                hover = box.collidepoint(self.mouse)
                self.buttons.append((box, f"choose_map:{m_spec.key}"))
                rect(
                    s,
                    "#213847" if selected else "#1d2f3f" if hover else "#172534",
                    box,
                    12,
                )
                rect(
                    s,
                    TEAL if selected else "#476477" if hover else EDGE,
                    box,
                    12,
                    2 if selected else 1,
                )
                txt(s, m_spec.name, mx + 16, 224, 19, TEAL if selected else INK, True)
                txt(
                    s,
                    f"{m_spec.size}×{m_spec.size}",
                    mx + 270,
                    224,
                    14,
                    GOLD if selected else MUTED,
                    True,
                    "right",
                )
                layout_desc = (
                    "西侧三门 · 东端炉心"
                    if m_spec.key == CLASSIC_SPEC.key
                    else "四面四门 · 中心炉心"
                )
                txt(s, layout_desc, mx + 16, 256, 14, INK)
                txt(
                    s,
                    f"初始 {m_spec.start_cash}金 · 每波 +{m_spec.income} · 路障限 {m_spec.max_barricades}",
                    mx + 16,
                    284,
                    13,
                    MUTED,
                    maxw=254,
                )
            txt(s, "攻城难度", 308, 338, 14, INK, True)
            txt(s, "高压攻势显著提升每波预算", 892, 338, 12, MUTED, False, "right")
            diff_accents = {"standard": TEAL, "hard": RED}
            for idx, diff_key in enumerate(DIFFICULTIES):
                bx = 308 + idx * 298
                box = pg.Rect(bx, 356, 286, 44)
                selected = self._modal_difficulty == diff_key
                hover = box.collidepoint(self.mouse)
                accent = diff_accents[diff_key]
                self.buttons.append((box, f"choose_difficulty:{diff_key}"))
                rect(
                    s,
                    "#213847" if selected else "#1d2f3f" if hover else "#172534",
                    box,
                    10,
                )
                rect(
                    s,
                    accent if selected else "#476477" if hover else EDGE,
                    box,
                    10,
                    2 if selected else 1,
                )
                label = (
                    f"{DIFFICULTY_LABELS[diff_key]}（默认）"
                    if diff_key == DEFAULT_DIFFICULTY
                    else DIFFICULTY_LABELS[diff_key]
                )
                txt(
                    s,
                    label,
                    *box.center,
                    15,
                    accent if selected else INK,
                    selected,
                    "center",
                    260,
                )
            txt(
                s,
                DIFFICULTY_DESCRIPTIONS[self._modal_difficulty],
                600,
                420,
                13,
                diff_accents[self._modal_difficulty],
                False,
                "center",
                584,
            )
            txt(s, "攻城 AI 策略", 308, 446, 14, INK, True)
            txt(s, "选择后开新局生效", 892, 446, 12, MUTED, False, "right")
            mode_accents = {"basic": ORANGE, "standard": CYAN, "tactical": TEAL}
            for idx, mode_key in enumerate(AI_MODES):
                bx = 308 + idx * 199
                box = pg.Rect(bx, 464, 186, 44)
                selected = self._modal_ai_mode == mode_key
                hover = box.collidepoint(self.mouse)
                accent = mode_accents[mode_key]
                self.buttons.append((box, f"choose_ai:{mode_key}"))
                rect(
                    s,
                    "#213847" if selected else "#1d2f3f" if hover else "#172534",
                    box,
                    10,
                )
                rect(
                    s,
                    accent if selected else "#476477" if hover else EDGE,
                    box,
                    10,
                    2 if selected else 1,
                )
                txt(
                    s,
                    AI_MODE_LABELS[mode_key],
                    *box.center,
                    15,
                    accent if selected else INK,
                    selected,
                    "center",
                    168,
                )
            txt(
                s,
                AI_MODE_DESCRIPTIONS[self._modal_ai_mode],
                600,
                528,
                13,
                mode_accents[self._modal_ai_mode],
                False,
                "center",
                584,
            )
            ln(s, EDGE, (308, 550), (892, 550))
            chosen_spec = get_map_spec(self._modal_map_key, self._modal_difficulty)
            txt(
                s,
                f"将以「{chosen_spec.name} · {DIFFICULTY_LABELS[self._modal_difficulty]} · {AI_MODE_LABELS[self._modal_ai_mode]}」开新局，当前进度会被清除。",
                600,
                576,
                13,
                MUTED,
                False,
                "center",
                584,
            )
            self.btn(308, 602, 174, 52, "继续对局", "quitmodal", n=15)
            self.btn(498, 602, 200, 52, "随机新图", "reset_random", "main", n=15)
            self.btn(714, 602, 178, 52, "经典固定图", "reset_classic", "gold", n=15)
        elif self.modal == "stats":
            self.stats_modal()
        else:
            spec = self.spec
            rect(s, PANEL, (218, 73, 764, 662), 19)
            emblem(s, 264, 119, 24)
            txt(s, f"守住炉心  ·  {spec.name}", 302, 118, 24, INK, True)
            self.btn(843, 99, 105, 42, "关闭  Esc", "quitmodal")
            lines = [
                (
                    "胜负条件",
                    f"守住 {len(spec.budget)} 波且炉心存活即胜。前 {len(spec.budget) - 1} 波守住各得 {spec.income} 金币，炉心不回血。",
                ),
                (
                    "防堵规则",
                    f"炉心 {spec.core_buffer} 格护域禁建；留 {spec.min_disjoint_paths} 条不共格通路；攻击塔 8 邻禁贴（路障除外）。",
                ),
                (
                    "双地图",
                    "点「地图/重开」可在灰壁关隘(16×16)与余烬中庭(21×21 中心炉心)间切换。",
                ),
                (
                    "建筑与溅射",
                    f"1–4 建塔，5 出售，Z 撤销，B 参谋，H/R 态势；狙击破甲，炮 {round(MORTAR_SPLASH_RATIO * 100)}% 溅射。",
                ),
                (
                    "攻城决策",
                    "A* 寻路、束搜索与遗传协同，支持分兵错峰防溅射与射程外等慢兵集结强冲。",
                ),
                (
                    "回放与复盘",
                    "空格暂停，方向键/进度条跳转；战报 Tab 统计、B 逐塔复盘、F11 全屏。",
                ),
                (
                    "战报档案",
                    "按 F2 打开战报档案，支持本地只读回放、按种子开局与同图挑战。",
                ),
            ]
            for j, (key, val) in enumerate(lines):
                txt(s, key, 251, 173 + j * 42, 16, TEAL, True)
                txt(s, val, 352, 173 + j * 42, 16, INK, maxw=594)
            ln(s, EDGE, (250, 457), (950, 457))
            for j, (name, cost, hp, dmg) in enumerate(UNITS):
                y = 491 + j * 43
                enemy(s, 269, y, j, 18)
                txt(s, f"{name}      造价 {cost}      生命 {hp}      突破伤害 {dmg}", 306, y, 16)
                txt(
                    s,
                    [
                        "每拍 1 格",
                        f"偶数拍走 1 格 · {HEAVY_ARMOR} 点护甲",
                        "每拍 2 格 · 第 3 波解锁 · 可穿路障",
                    ][j],
                    708,
                    y,
                    15,
                    MUTED,
                    maxw=246,
                )
            rect(s, "#1c3340", (248, 618, 704, 82), 10)
            txt(s, "实战提示", 266, 640, 16, GOLD, True)
            txt(
                s,
                "留意本波词条提前调防：机枪清脆皮，狙击破重甲，迫击炮压集群，路障衔接导流。",
                266,
                672,
                15,
                maxw=668,
            )

    def draw(self):
        """重建本帧的按钮热区，按底图、面板、弹窗的顺序合成画面。"""
        self.buttons = []
        self.s.blit(self.bg, (0, 0))
        self.header()
        self.grid()
        if self.advisor:
            self.advisor.draw(self)
            return self.s
        if self.prep:
            self.prep_panel()
        else:
            self.action_panel()
        if self.modal:
            self.overlay()
        return self.s
