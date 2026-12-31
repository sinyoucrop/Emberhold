"""攻防沙盒与三档 AI 同盘对决。数据对比层零 pygame 依赖，交互视图使用 Kenney CC0 皮肤。"""

import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .agent import (
    AI_MODE_LABELS,
    AI_MODES,
    Decision,
    describe,
    gates,
    plan,
    tactics_tags,
)
from .analytics import seek_tick_from_x
from .config import (
    CLASSIC_SPEC,
    DEFAULT_DIFFICULTY,
    DIFFICULTIES,
    DIFFICULTY_LABELS,
    DIFFICULTY_SHORT_LABELS,
    HP,
    TOWERS,
    Board,
    Cell,
    dist,
    get_map_spec,
    normalize_order,
    validate_difficulty,
)
from .modifiers import ALL_MODIFIERS, NONE_MODIFIER, WaveModifier
from .rules import build_error
from .simulation import Field, Result
from .tactics import analyze_defense, risk_level
from .terrain import CLASSIC_MAP, MapLayout, default_map, generate_map
from .vfx import CombatVFX, compute_detour_steps

if TYPE_CHECKING:
    import pygame as pg

SANDBOX_RICH_CASH = 999
AI_ACCENT_COLORS = ("#e86452", "#6ed6ff", "#ffb347")  # basic / standard / tactical
_SANDBOX_SPEED_CYCLE: dict[float, float] = {0.5: 1.0, 1.0: 2.0, 2.0: 4.0, 4.0: 0.5}


def _short_sandbox_error(err: str) -> str:
    """将建造报错压缩为格上简短原因标签。"""
    if "护域" in err:
        return "护域禁建"
    if "紧贴" in err:
        return "攻击塔禁贴"
    if "路障已达上限" in err:
        return "路障已满"
    if "金币不足" in err:
        return "金币不足"
    if "封死" in err:
        return "不可封口"
    if "互不重合" in err:
        return "通路不足"
    return "不可建造"


@dataclass(frozen=True)
class ComparisonEntry:
    """单个 AI 档位在同一防线与波次下的规划决策与回放结算。"""

    ai_mode: str
    label: str
    decision: Decision
    result: Result


def compare_ai_modes(
    board: Board,
    wave: int,
    hp: int = HP,
    *,
    terrain: MapLayout = CLASSIC_MAP,
    modifier: WaveModifier = NONE_MODIFIER,
    seed: int | None = None,
) -> tuple[ComparisonEntry, ...]:
    """在完全相同的防线、波次、地形与词条上顺序运行三档 AI 并返回对照结果。"""
    field = Field(board, terrain=terrain, modifier=modifier)
    entries: list[ComparisonEntry] = []
    for mode in AI_MODES:
        decision = plan(
            board,
            wave,
            hp,
            terrain=terrain,
            modifier=modifier,
            seed=seed,
            ai_mode=mode,
        )
        result = field.simulate(decision.team, record=True, hp=hp)
        if result.damage != decision.forecast:
            raise RuntimeError(
                f"AI 档位 {mode} 预演损血 {decision.forecast} 与模拟结果 {result.damage} 不一致"
            )
        entries.append(
            ComparisonEntry(
                ai_mode=mode,
                label=AI_MODE_LABELS[mode],
                decision=decision,
                result=result,
            )
        )
    return tuple(entries)


class SandboxView:
    """独立极简交互式攻防沙盒（动态适配 W×H），支持自由布防、三档 AI 对决与逐拍回放。"""

    def __init__(
        self,
        *,
        map_key: str = CLASSIC_SPEC.key,
        difficulty: str = DEFAULT_DIFFICULTY,
        wave: int = 2,
        on_close: Callable[[], None] | None = None,
        muted: bool = True,
    ):
        import pygame as pg

        from .art import H, W
        from .audio import SoundBank

        self.on_close = on_close
        self.s = pg.Surface((W, H))
        self.mouse: tuple[int, int] = (-1, -1)
        self.buttons: list[tuple[pg.Rect, str]] = []
        self.audio = SoundBank(muted=muted)
        self._rng = random.Random(2026)

        self.difficulty = validate_difficulty(difficulty)
        spec = get_map_spec(map_key, self.difficulty)
        self.map_key = spec.key
        self.wave = max(0, min(wave, len(spec.budget) - 1))
        self.modifier_idx = 0
        self.classic_terrain = True
        self.seed: int | None = None
        self.rich_budget = True

        self.terrain: MapLayout = default_map(spec)
        self.metrics = None
        self.bg = None
        self.board: Board = {}
        self.undo: list[Board] = []
        self.cash: int = SANDBOX_RICH_CASH
        self.hp: int = HP
        self.tool: int | None = 1  # 0..3 建筑, 4 出售, None 未选中
        self.overlay_mode: int = 0
        self._defense_key = None
        self._defense_cache = None
        self._hover_err_key = None
        self._hover_err_val: str = ""

        self.entries: tuple[ComparisonEntry, ...] | None = None
        self.selected_idx: int = 2
        self.playing: bool = False
        self.paused: bool = False
        self.frame: float = 0.0
        self.speed: float = 1.0
        self.timeline_rect: pg.Rect | None = None
        self._dragging_timeline: bool = False
        self._last_vfx_tick: int | None = None
        self._detour_steps: dict[int, int] = {}
        self._play_field: Field | None = None
        self._wave_smart_tags: tuple[str, ...] = ()
        self._weak_gate_name: str | None = None
        self._anim_phase: float = 0.0
        self.sync = False
        self.sync_time = 0.0
        self.sync_paused = False
        self._dust_timer: float = 0.0
        self.vfx = CombatVFX()
        self.message: str = ""

        self._rebuild_terrain(keep_board=False)

    def _speed_text(self) -> str:
        return "0.5×" if self.speed == 0.5 else f"{int(self.speed)}×"

    def _push_undo(self) -> None:
        self.undo.append(dict(self.board))
        if len(self.undo) > 64:
            self.undo.pop(0)

    def defense_map(self):
        """按当前沙盒棋盘、地形与词条缓存态势分析结果。"""
        mod = self.modifier
        include_shadow = self.wave >= 2
        key = (
            tuple(sorted(self.board.items())),
            self.spec.key,
            self.spec.difficulty,
            self.terrain.seed,
            mod.key,
            include_shadow,
        )
        if key != self._defense_key:
            self._defense_key = key
            self._defense_cache = analyze_defense(
                self.board,
                terrain=self.terrain,
                modifier=mod,
                include_shadow=include_shadow,
            )
        return self._defense_cache

    def _hover_build_error(self, p: Cell, k: int) -> str:
        key = (
            tuple(sorted(self.board.items())),
            self.cash,
            p,
            k,
            self.spec.key,
            self.terrain.seed,
        )
        if key != self._hover_err_key:
            self._hover_err_key = key
            self._hover_err_val = build_error(self.board, self.cash, p, k, terrain=self.terrain)
        return self._hover_err_val

    @property
    def spec(self):
        return self.terrain.spec

    @property
    def modifier(self) -> WaveModifier:
        return ALL_MODIFIERS[self.modifier_idx]

    @property
    def selected_entry(self) -> ComparisonEntry | None:
        if not self.entries:
            return None
        return self.entries[self.selected_idx]

    @property
    def cell(self) -> Cell:
        x, y = self.mouse
        m = self.metrics
        return ((x - m.x) // m.cell, (y - m.y) // m.cell)

    def _base_budget(self) -> int:
        if self.rich_budget:
            return SANDBOX_RICH_CASH
        return self.spec.start_cash + self.wave * self.spec.income

    def _spent_cash(self) -> int:
        return sum(TOWERS[k].cost for k in self.board.values())

    def _recalc_cash(self) -> None:
        self.cash = max(0, self._base_budget() - self._spent_cash())

    def _invalidate_results(self) -> None:
        self.entries = None
        self.playing = False
        self.paused = False
        self.frame = 0.0
        self._last_vfx_tick = None
        self._detour_steps = {}
        self._play_field = None
        self._wave_smart_tags = ()
        self._weak_gate_name = None
        self._dust_timer = 0.0
        self.vfx.reset()

    def _prepare_playback_context(self, entry: ComparisonEntry) -> None:
        """为沙盒回放缓存风险场、绕路拐点与实况战术标签（纯视觉，不改规则）。"""
        field = Field(self.board, terrain=self.terrain, modifier=self.modifier)
        self._play_field = field
        self._detour_steps = compute_detour_steps(
            entry.decision.team, self.board, self.terrain, self.modifier
        )
        team = entry.decision.team
        tags = list(tactics_tags(team, self.spec))
        weak_gate_name: str | None = None
        if team:
            gate_exps: dict[Cell, float] = {}
            for g in self.spec.gates:
                rt = field.find_route(g, 1.0)
                if rt:
                    gate_exps[g] = sum(field.risk.get(c, 0.0) for c in rt)
            used_gates = {
                order.path[0] for raw in team for order in (normalize_order(raw),) if order.path
            }
            if gate_exps and used_gates:
                max_exp = max(gate_exps.values())
                chosen_exps = [gate_exps.get(g, 0.0) for g in used_gates]
                if max_exp - max(chosen_exps) >= 0.8:
                    best_g = min(used_gates, key=lambda g: gate_exps.get(g, 0.0))
                    if best_g in self.spec.gates:
                        weak_gate_name = self.spec.gate_names[self.spec.gates.index(best_g)]
                    weak_tag = f"绕{weak_gate_name}弱口" if weak_gate_name else "绕弱口"
                    if weak_tag not in tags:
                        tags.insert(0, weak_tag)
            if self._detour_steps and "主动绕火" not in tags:
                tags.append("主动绕火")
            has_phase = any(
                order.kind == 2 and any(self.board.get(c) == 3 for c in order.path)
                for raw in team
                for order in (normalize_order(raw),)
            )
            if has_phase and "穿障奇袭" not in tags:
                tags.append("穿障奇袭")
            if not tags:
                has_heavy = any(normalize_order(raw).kind == 1 for raw in team)
                tags.append("重甲突进" if has_heavy else "正面强攻")
        deduped: list[str] = []
        for tag in tags:
            if tag not in deduped:
                deduped.append(tag)
        self._weak_gate_name = weak_gate_name
        self._wave_smart_tags = tuple(deduped[:4])

    def _rebuild_terrain(self, *, keep_board: bool = False) -> None:
        from .art import background, grid_metrics

        spec = get_map_spec(self.map_key, self.difficulty)
        if self.classic_terrain:
            self.seed = None
            self.terrain = default_map(spec)
        else:
            if self.seed is None:
                self.seed = self._rng.randrange(1000, 100000)
            self.terrain = generate_map(self.seed, spec=spec)
        self.metrics = grid_metrics(spec.size)
        self.bg = background(self.terrain)
        if not keep_board:
            self.board = {}
            self.undo.clear()
        self._defense_key = None
        self._hover_err_key = None
        self._recalc_cash()
        self._invalidate_results()

    def load_sample_board(self) -> None:
        """一键载入当前地图的内置示范防线，便于立即体验三档 AI 对决。"""
        from .blueprints import load_blueprints

        bps = [bp for bp in load_blueprints(map_key=self.map_key) if bp.builtin]
        self._push_undo()
        self.board = {}
        self._recalc_cash()
        if bps:
            for cell, kind in bps[0].towers:
                if not build_error(self.board, self.cash, cell, kind, terrain=self.terrain):
                    self.board[cell] = kind
                    self.cash -= TOWERS[kind].cost
        self._invalidate_results()
        self.audio.play("build")
        self.message = f"已载入示范防线（{len(self.board)} 座，Z 可撤销）"

    def run_comparison(self) -> tuple[ComparisonEntry, ...]:
        """在当前沙盒棋盘上执行三档 AI 同盘对决。"""
        self.playing = False
        self.paused = False
        self.frame = 0.0
        self.entries = compare_ai_modes(
            self.board,
            self.wave,
            self.hp,
            terrain=self.terrain,
            modifier=self.modifier,
            seed=self.seed,
        )
        self.selected_idx = len(self.entries) - 1
        self.message = ""
        return self.entries

    def edit_cell(self, p: Cell) -> None:
        """在沙盒棋盘建造或出售建筑，严格遵循 rules.build_error 规则校验。"""
        if self.playing:
            self.playing = False
        if self.tool is None:
            self.audio.play("error")
            self.message = "请先选择右侧建筑，或按 1–5"
            return
        if self.tool == 4:
            if p not in self.board:
                self.audio.play("error")
                self.message = "此处无建筑"
                return
            self._push_undo()
            kind = self.board.pop(p)
            self._recalc_cash()
            self._invalidate_results()
            self.audio.play("sell")
            self.message = f"已移除 {TOWERS[kind].name}"
            return
        err = build_error(self.board, self.cash, p, self.tool, terrain=self.terrain)
        if err:
            self.audio.play("error")
            self.message = err
            return
        self._push_undo()
        self.board[p] = self.tool
        self.cash -= TOWERS[self.tool].cost
        self._invalidate_results()
        self.audio.play("build")
        self.message = ""

    def action(self, key: str) -> None:
        """统一处理沙盒按钮动作。"""
        if key == "sync" and self.entries and not self.playing:
            self.sync = True
            self.sync_time = 0.0
            self.sync_paused = False
            return
        if key == "close":
            if self.on_close is not None:
                self.on_close()
            return
        if key == "toggle_map":
            self.map_key = "citadel" if self.map_key == "pass" else "pass"
            self.seed = None
            self._rebuild_terrain(keep_board=False)
            self.message = f"切换至 {self.spec.name}"
        elif key == "toggle_diff":
            idx = DIFFICULTIES.index(self.difficulty)
            self.difficulty = DIFFICULTIES[(idx + 1) % len(DIFFICULTIES)]
            self._rebuild_terrain(keep_board=True)
            self.message = DIFFICULTY_LABELS[self.difficulty]
        elif key == "toggle_terrain":
            if self.classic_terrain:
                self.classic_terrain = False
                self.seed = self._rng.randrange(1000, 100000)
            else:
                self.classic_terrain = True
                self.seed = None
            self._rebuild_terrain(keep_board=False)
            self.message = "经典地形" if self.classic_terrain else f"随机地形 #{self.seed}"
        elif key == "toggle_budget":
            self.rich_budget = not self.rich_budget
            if not self.rich_budget and self._spent_cash() > self._base_budget():
                self._push_undo()
                self.board = {}
            self._recalc_cash()
            self._invalidate_results()
            self.message = "无限资金 999" if self.rich_budget else f"标准预算 {self._base_budget()}"
        elif key == "wave_prev":
            self.wave = (self.wave - 1) % len(self.spec.budget)
            self._recalc_cash()
            self._invalidate_results()
        elif key == "wave_next":
            self.wave = (self.wave + 1) % len(self.spec.budget)
            self._recalc_cash()
            self._invalidate_results()
        elif key == "mod_prev":
            self.modifier_idx = (self.modifier_idx - 1) % len(ALL_MODIFIERS)
            self._invalidate_results()
        elif key == "mod_next":
            self.modifier_idx = (self.modifier_idx + 1) % len(ALL_MODIFIERS)
            self._invalidate_results()
        elif key == "overlay":
            self.overlay_mode = (self.overlay_mode + 1) % 3
            self.audio.play("click")
        elif key == "mute":
            muted = self.audio.toggle_mute()
            if not muted:
                self.audio.play("click")
            self.message = "音效已静音 [M]" if muted else "音效已开启 [M]"
        elif key == "undo":
            if not self.undo:
                self.audio.play("error")
                self.message = "无可撤销步骤"
                return
            self.board = self.undo.pop()
            self._recalc_cash()
            self._invalidate_results()
            self.audio.play("undo")
            self.message = "已撤销上一步布防"
        elif key.startswith("tool:"):
            self.tool = int(key.split(":", 1)[1])
            self.audio.play("select")
            self.message = ""
        elif key == "clear":
            if self.board:
                self._push_undo()
            self.board = {}
            self._recalc_cash()
            self._invalidate_results()
            self.audio.play("undo")
            self.message = "已清空（Z 可撤销）"
        elif key == "sample":
            self.load_sample_board()
        elif key == "compare":
            self.run_comparison()
            self.audio.play("wave_start")
        elif key.startswith("ai:"):
            idx = int(key.split(":", 1)[1])
            if self.entries and 0 <= idx < len(self.entries):
                self.selected_idx = idx
                if self.playing:
                    self.frame = 0.0
                    self.paused = False
                    self._last_vfx_tick = None
                    self._dust_timer = 0.0
                    self._prepare_playback_context(self.entries[idx])
                    self.vfx.reset()
        elif key == "play":
            if self.entries and self.selected_entry and self.selected_entry.result.frames:
                self.playing = True
                self.paused = False
                self.frame = 0.0
                self._last_vfx_tick = None
                self._dust_timer = 0.0
                self._prepare_playback_context(self.selected_entry)
                self.vfx.reset()
        elif key == "stop":
            self.playing = False
            self.paused = False
            self.frame = 0.0
            self._last_vfx_tick = None
            self._dust_timer = 0.0
            self._detour_steps = {}
            self._play_field = None
            self._wave_smart_tags = ()
            self._weak_gate_name = None
            self.vfx.reset()
        elif key == "pause":
            if self.playing:
                self.paused = not self.paused
        elif key == "speed":
            self.speed = _SANDBOX_SPEED_CYCLE.get(self.speed, 1.0)
            self.audio.play("click")
        elif key in ("step_back", "step_fwd"):
            entry = self.selected_entry
            if self.playing and entry and entry.result.frames:
                self.paused = True
                delta = 1 if key == "step_fwd" else -1
                max_idx = len(entry.result.frames) - 1
                self.frame = max(0, min(max_idx, int(self.frame) + delta)) + 0.32

    def _seek_timeline(self, mx: int) -> None:
        entry = self.selected_entry
        if not self.playing or self.timeline_rect is None or entry is None:
            return
        frames = entry.result.frames
        if not frames:
            return
        tick = seek_tick_from_x(mx, self.timeline_rect.x, self.timeline_rect.width, len(frames))
        self.paused = True
        self.frame = tick + 0.32

    def drag(self, pos: tuple[int, int], buttons: tuple[int, ...]) -> None:
        if self._dragging_timeline and buttons[0]:
            self._seek_timeline(pos[0])

    def mouse_up(self, button: int) -> None:
        if button == 1:
            self._dragging_timeline = False

    def wheel(self, dy: int) -> None:
        if self.playing:
            return
        cur = 0 if self.tool is None else self.tool
        self.tool = (cur - (1 if dy > 0 else -1)) % 5
        self.audio.play("select")

    def click(self, button: int) -> None:
        """处理按钮点击、时间轴跳转、右键取消/快捷移除与棋盘建造。"""
        if self.sync:
            self.sync = False
            return
        if button == 3:
            if self.playing:
                self.action("stop")
            elif self.tool is not None:
                self.tool = None
                self.audio.play("select")
                self.message = "已取消建筑选择"
            elif self.cell in self.board:
                self._push_undo()
                kind = self.board.pop(self.cell)
                self._recalc_cash()
                self._invalidate_results()
                self.audio.play("sell")
                self.message = f"已快捷移除 {TOWERS[kind].name}（Z 可撤销）"
            return
        if button != 1:
            return
        for area, act in reversed(self.buttons):
            if area.collidepoint(self.mouse):
                self.action(act)
                return
        if (
            self.playing
            and self.timeline_rect is not None
            and self.timeline_rect.collidepoint(self.mouse)
        ):
            self._dragging_timeline = True
            self._seek_timeline(self.mouse[0])
            return
        if self.cell in self.terrain.ground | self.terrain.rocks:
            self.edit_cell(self.cell)

    def key(self, k: int) -> None:
        """快捷键：空格对决/暂停、回车回放、1-5 切工具、Z 撤销、H 态势、S 倍速、M 静音、Esc 退出。"""
        import pygame as pg

        if self.sync:
            if k in (pg.K_v, pg.K_ESCAPE):
                self.sync = False
            elif k == pg.K_SPACE:
                self.sync_paused = not self.sync_paused
            elif k in (pg.K_LEFT, pg.K_RIGHT):
                self.sync_paused = True
                self.sync_time = max(
                    0,
                    min(
                        max(len(e.result.frames) for e in self.entries) - 1,
                        int(self.sync_time) + (1 if k == pg.K_RIGHT else -1),
                    ),
                )
            return
        if k == pg.K_v and self.entries:
            self.action("sync")
            return
        if k == pg.K_ESCAPE:
            if self.playing:
                self.action("stop")
            elif self.on_close is not None:
                self.on_close()
            return
        if k == pg.K_SPACE:
            if self.playing:
                self.action("pause")
            else:
                self.action("compare")
            return
        if k in (pg.K_RETURN, pg.K_KP_ENTER):
            if self.playing:
                self.action("stop")
            elif self.entries:
                self.action("play")
            else:
                self.action("compare")
            return
        if pg.K_1 <= k <= pg.K_5:
            self.action(f"tool:{k - pg.K_1}")
        elif k == pg.K_z:
            self.action("undo")
        elif k == pg.K_h:
            self.action("overlay")
        elif k == pg.K_s:
            self.action("speed")
        elif k == pg.K_m:
            self.action("mute")
        elif k == pg.K_UP and self.entries:
            self.action(f"ai:{(self.selected_idx - 1) % len(self.entries)}")
        elif k == pg.K_DOWN and self.entries:
            self.action(f"ai:{(self.selected_idx + 1) % len(self.entries)}")
        elif k == pg.K_LEFT and self.playing:
            self.action("step_back")
        elif k == pg.K_RIGHT and self.playing:
            self.action("step_fwd")

    def update(self, dt: float) -> None:
        """推进沙盒回放帧与战场打击特效，播放完毕后自动停留在末帧并暂停。"""
        step_dt = max(0.0, float(dt))
        self._anim_phase += step_dt
        if self.sync and self.entries:
            if not self.sync_paused:
                self.sync_time = (self.sync_time + step_dt * self.speed / 0.385) % (
                    max(len(e.result.frames) for e in self.entries) + 3
                )
            return
        if not self.playing or self.paused:
            return
        self.vfx.update(step_dt)
        entry = self.selected_entry
        if entry is None or not entry.result.frames:
            self.playing = False
            return
        self.frame += step_dt * self.speed / 0.385
        total = len(entry.result.frames)
        if self.frame >= total:
            self.frame = total - 0.05
            self.paused = True
        else:
            cur_t = int(self.frame)
            if cur_t != self._last_vfx_tick:
                self._last_vfx_tick = cur_t
                self.vfx.on_tick(
                    entry.result.frames[cur_t],
                    self.board,
                    entry.decision.team,
                    self.metrics,
                    self.spec.core,
                    detour_steps=self._detour_steps,
                    is_final_wave_tick=(cur_t == total - 1),
                    wave_survived=(self.hp - entry.result.damage > 0),
                    tick=cur_t,
                    field=self._play_field,
                    gates=self.spec.gates,
                    gate_names=self.spec.gate_names,
                    difficulty=self.difficulty,
                    ai_mode=entry.ai_mode,
                )
            self._emit_march_dust(step_dt, entry)

    def _emit_march_dust(self, step_dt: float, entry: ComparisonEntry) -> None:
        """为沙盒回放中高速行军的敌群生成轻量地尘。"""
        emit_fn = getattr(self.vfx, "emit_march_dust", None)
        if not callable(emit_fn):
            return
        self._dust_timer += step_dt * max(0.5, min(2.0, self.speed))
        if self._dust_timer < 0.11:
            return
        self._dust_timer = 0.0
        frames = entry.result.frames
        if not frames:
            return
        from .art import eval_path_pos

        t = max(0, min(int(self.frame), len(frames) - 1))
        f = max(0.0, min(0.999, self.frame - t))
        frame = frames[t]
        before_steps = frame.before_steps or {}
        clusters: dict[Cell, list[tuple[tuple[Cell, ...], float]]] = {}
        for uid, _, p, _ in frame.before:
            if uid in frame.waiting or uid not in frame.after:
                continue
            path = entry.decision.team[uid][1]
            idx = before_steps.get(uid, path.index(p))
            end = len(path) - 1 - frame.after[uid][2]
            if end <= idx:
                continue
            clusters.setdefault(p, []).append((path, idx + (end - idx) * f))
        m = self.metrics
        for members in sorted(clusters.values(), key=len, reverse=True)[:3]:
            path, step_f = members[0]
            px, py, tx, _ = eval_path_pos(path, step_f, m)
            density = 3 if len(members) >= 8 else (2 if len(members) >= 4 else 1)
            emit_fn(px - tx * 6.0 * m.scale, py + 8.0 * m.scale, scale=m.scale, density=density)

    def _draw_routes(self, entry: ComparisonEntry, color: str) -> None:
        import pygame as pg

        from .art import center, core, gate_direction, poly, portal

        s = self.s
        m = self.metrics
        icon_r = max(12, round(20 * m.scale))
        arrow_shift = round(21 * m.scale)
        tip_len = max(5, round(7 * m.scale))
        back_len = max(3, round(4 * m.scale))
        wing_len = max(4, round(6 * m.scale))
        for path in sorted({item[1] for item in entry.decision.team}):
            points = [center(p, m) for p in path]
            pg.draw.lines(s, "#15121d", False, points, max(5, round(7 * m.scale)))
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

    def _draw_playback(self, entry: ComparisonEntry) -> None:
        import pygame as pg

        from .art import (
            COLORS,
            CYAN,
            ENEMY,
            GOLD,
            INK,
            ORANGE,
            RED,
            VIOLET,
            blast_ring,
            center,
            dot,
            enemy,
            glow,
            intent_chevrons,
            label,
            layout_horde_frame,
            ln,
            pending_badge,
            rally_ring,
            rect,
            txt,
        )

        frames = entry.result.frames
        if not frames:
            return
        s, m = self.s, self.metrics
        scale = m.scale
        mod = self.modifier
        t = max(0, min(int(self.frame), len(frames) - 1))
        f = max(0.0, min(0.999, self.frame - t))
        frame = frames[t]
        before_steps = frame.before_steps or {}

        for gate in frame.pending_gates:
            pending_delays = [
                order.delay - t
                for raw in entry.decision.team
                for order in (normalize_order(raw),)
                if order.path and order.path[0] == gate and order.delay > t
            ]
            ticks_left = min(pending_delays) if pending_delays else None
            pending_badge(
                s,
                *center(gate, m),
                scale=scale,
                phase=self._anim_phase,
                ticks_left=ticks_left,
                count=len(pending_delays),
            )

        # Into the Breach 风格前瞻战术箭头
        intent_candidates: list[tuple[int, tuple[Cell, ...], str, bool]] = []
        seen_intent: set[tuple[Cell, ...]] = set()
        for i, k, p, _ in frame.before:
            path = entry.decision.team[i][1]
            j = before_steps.get(i, path.index(p))
            if j + 1 >= len(path):
                continue
            seg = path[j : min(len(path), j + 3)]
            if len(seg) < 2:
                continue
            left_steps = len(path) - 1 - j
            det_step = self._detour_steps.get(i)
            if k == 2 and any(self.board.get(cell_n) == 3 for cell_n in seg[1:]):
                intent_candidates.append((0, seg, VIOLET, True))
            elif det_step is not None and det_step - 1 <= j <= det_step + 2:
                intent_candidates.append((1, seg, CYAN, True))
            elif left_steps <= 4:
                intent_candidates.append((2, seg, RED if left_steps <= 2 else ORANGE, True))
            elif i in frame.waiting:
                intent_candidates.append((3, seg, GOLD, True))
            elif k == 2 or (self._weak_gate_name and j <= 2):
                intent_candidates.append((4, seg, VIOLET if k == 2 else CYAN, False))
        intent_candidates.sort(key=lambda item: item[0])
        drawn_intents = 0
        for _, seg, col, glow_flag in intent_candidates:
            if drawn_intents >= 5:
                break
            if seg in seen_intent:
                continue
            seen_intent.add(seg)
            intent_chevrons(
                s,
                [center(cell_c, m) for cell_c in seg],
                col,
                phase=self._anim_phase,
                scale=scale,
                accent_glow=glow_flag,
            )
            drawn_intents += 1

        positions = {i: center(p, m) for i, _, p, _ in frame.before}
        self.vfx.draw_under_units(s)
        hit_ids_now = {target_id for _, target_id, _, _ in frame.shots}
        mortar_blasted: set[Cell] = set()
        for pos, target_id, _, dead in frame.shots:
            if target_id not in positions or pos not in self.board:
                continue
            tx, ty = positions[target_id]
            if f < 0.39 and not self.vfx.beams:
                col = COLORS[self.board[pos]]
                ln(s, col, center(pos, m), (tx, ty), max(2, round(4 * scale)))
                ln(s, INK, center(pos, m), (tx, ty), 1)
                glow(s, tx, ty, max(12, round(20 * scale)), col, 165)
            if self.board[pos] == 2 and pos not in mortar_blasted:
                mortar_blasted.add(pos)
                blast_ring(s, tx, ty, f, scale=scale)
            if dead and f < 0.72 and not self.vfx.sparks:
                dot(s, GOLD, (tx, ty), max(3, int((5 + 18 * f) * scale)), 2)
                for n in range(6):
                    dot(
                        s,
                        ORANGE,
                        (tx + math.cos(n) * f * 30 * scale, ty + math.sin(n) * f * 30 * scale),
                        2,
                    )

        enemy_r = max(11, round(16 * scale))
        horde_sprites, horde_overflows, waiting_centers = layout_horde_frame(
            frame.before,
            frame.after,
            frame.events,
            frame.waiting,
            before_steps,
            entry.decision.team,
            m,
            t,
            f,
            self._anim_phase,
            mod.unit_health,
            base_enemy_r=enemy_r,
        )
        for wx, wy in waiting_centers:
            rally_ring(s, wx, wy, f, scale=scale, elite=True)

        hit_offset_fn = getattr(self.vfx, "unit_hit_offset", None)
        for sp in horde_sprites:
            hx, hy = hit_offset_fn(sp.uid) if callable(hit_offset_fn) else (0, 0)
            rx = round(sp.x + hx)
            ry = round(sp.y + hy)
            hf = self.vfx.unit_flash_strength(sp.uid)
            if hf <= 0.0 and sp.uid in hit_ids_now and f < 0.28:
                hf = max(0.0, 1.0 - f / 0.28)
            enemy(
                s,
                rx,
                ry,
                sp.kind,
                sp.radius,
                hit_flash=hf,
                phase=self._anim_phase,
                hop=sp.hop,
                facing=sp.facing,
                ground_shadow=True,
            )
            if sp.show_bar:
                ratio = min(1.0, max(0.0, sp.hp / mod.unit_health(sp.kind)))
                by = ry - round(sp.hop) - sp.bar_y_off
                bar_h = 4 if sp.kind == 1 else 3
                rect(s, "#12151d", (rx - sp.bar_w // 2, by, sp.bar_w, bar_h), 1)
                rect(
                    s,
                    ENEMY[sp.kind],
                    (rx - sp.bar_w // 2, by, max(1, int(sp.bar_w * ratio)), bar_h),
                    1,
                )

        for ov in horde_overflows:
            ov_txt = f"×{ov.count}"
            ov_sz = max(10, round(11 * scale))
            ov_w = label(ov_txt, ov_sz, INK, True).get_width() + 10
            ov_h = max(15, round(17 * scale))
            ov_r = pg.Rect(ov.x - ov_w // 2, ov.y - ov_h // 2, ov_w, ov_h)
            rect(s, "#1b202b", ov_r, 6)
            rect(s, ENEMY[ov.kind], ov_r, 6, 1)
            txt(s, ov_txt, *ov_r.center, ov_sz, INK, True, "center")

        self.vfx.draw_over_units(s)
        if frame.events and f > 0.74:
            cx, cy = center(self.spec.core, m)
            glow(s, cx, cy, max(28, round(44 * scale)), RED, 200)
            if not self.vfx.popups:
                txt(
                    s,
                    f"-{sum(v for _, v in frame.events)}",
                    cx - 6,
                    cy - 28,
                    20,
                    RED,
                    True,
                    "right",
                )

        # 沙盒棋盘顶边战术实况胶囊：Citadel 等含北门地图靠左上空位避让北门图标
        feed_items = tuple(getattr(self.vfx, "tactical_feed", ()))
        if feed_items:
            ev_tick, ev_msg, ev_col = feed_items[-1]
            pill_msg = f"AI 实况 [T{ev_tick}]：{ev_msg}"
            pill_col = ev_col or GOLD
        else:
            tags = self._wave_smart_tags or tuple(tactics_tags(entry.decision.team, self.spec))
            pill_msg = ("AI 战术：" + " · ".join(tags)) if tags else ""
            pill_col = GOLD
        if pill_msg:
            tw = label(pill_msg, 12, pill_col, True).get_width()
            north_gates = [g for g in self.spec.gates if g[1] == 0]
            if north_gates:
                pill_x = m.x + 8
                north_left = min(center(g, m)[0] for g in north_gates) - m.half - 8
                max_pill_w = max(180, min(610, north_left - pill_x))
                pill_w = min(max_pill_w, tw + 26)
            else:
                pill_w = min(610, tw + 30)
                pill_x = m.x + (m.cell * self.spec.size - pill_w) // 2
            pill_h = 26
            pill_y = max(92, m.y + 6)
            pill = pg.Surface((pill_w, pill_h), pg.SRCALPHA)
            pg.draw.rect(pill, (20, 24, 34, 218), (0, 0, pill_w, pill_h), border_radius=13)
            pg.draw.rect(
                pill,
                (*pg.Color(CYAN)[:3], 215),
                (0, 0, pill_w, pill_h),
                1,
                border_radius=13,
            )
            s.blit(pill, (pill_x, pill_y))
            txt(
                s,
                pill_msg,
                pill_x + pill_w // 2,
                pill_y + pill_h // 2,
                12,
                pill_col,
                True,
                "center",
                pill_w - 18,
            )

    def draw(self) -> "pg.Surface":
        """渲染锻铁黄铜风格的极简沙盒：图标顶栏、左侧交互棋盘、右侧三档 AI 对决与图标播放栏。"""
        import pygame as pg

        from .art import (
            BG,
            COLORS,
            CYAN,
            GOLD,
            INK,
            MUTED,
            ORANGE,
            RED,
            TEAL,
            VIOLET,
            H,
            W,
            center,
            core,
            dashed_route,
            emblem,
            gate_direction,
            heat_tile,
            jammed_badge,
            ln,
            portal,
            rect,
            tower,
            txt,
        )
        from .ui_skin import (
            draw_button,
            draw_icon,
            draw_icon_button,
            draw_panel,
            draw_tooltip,
        )

        s = self.s
        m = self.metrics
        self.buttons = []
        hover_tip: tuple[str, tuple[int, int], str] | None = None
        s.blit(self.bg, (0, 0))

        def _pill(
            x: int,
            y: int,
            w: int,
            h: int,
            title: str,
            act: str,
            *,
            icon: str | None = None,
            style: str = "normal",
            selected: bool = False,
            badge: str | None = None,
            badge_color: str | None = None,
            font_size: int = 14,
            tip: str = "",
            tip_color: str = GOLD,
        ) -> None:
            nonlocal hover_tip
            area = pg.Rect(x, y, w, h)
            self.buttons.append((area, act))
            hov = area.collidepoint(self.mouse)
            draw_button(
                s,
                area,
                title,
                style=style,
                hover=hov,
                selected=selected,
                icon=icon,
                badge=badge,
                badge_color=badge_color,
                font_size=font_size,
            )
            if hov and tip:
                hover_tip = (tip, self.mouse, tip_color)

        def _ibtn(
            x: int,
            y: int,
            w: int,
            h: int,
            icon: str,
            act: str,
            *,
            style: str = "normal",
            selected: bool = False,
            icon_size: int = 18,
            tip: str = "",
            tip_color: str = GOLD,
        ) -> None:
            nonlocal hover_tip
            area = pg.Rect(x, y, w, h)
            self.buttons.append((area, act))
            hov = area.collidepoint(self.mouse)
            draw_icon_button(
                s,
                area,
                icon,
                style=style,
                hover=hov,
                selected=selected,
                icon_size=icon_size,
            )
            if hov and tip:
                hover_tip = (tip, self.mouse, tip_color)

        # 顶栏（64px）：精简标题 + 紧凑图标胶囊
        topbar_h = 64
        btn_y = 12
        rect(s, "#191e28", (0, 0, W, topbar_h))
        ln(s, "#464f62", (0, topbar_h - 1), (W, topbar_h - 1))
        emblem(s, 38, topbar_h // 2, 23)
        txt(s, "攻防沙盒", 72, topbar_h // 2, 22, INK, True)

        _pill(
            184,
            btn_y,
            104,
            40,
            self.spec.name[:2],
            "toggle_map",
            icon="map",
            tip=f"切换地图（当前：{self.spec.name}）",
            tip_color=CYAN,
        )
        diff_styles = {
            "novice": "normal",
            "standard": "selected",
            "hard": "gold",
            "extreme": "danger",
        }
        _pill(
            296,
            btn_y,
            98,
            40,
            DIFFICULTY_SHORT_LABELS[self.difficulty],
            "toggle_diff",
            icon="sword",
            style=diff_styles.get(self.difficulty, "normal"),
            tip=f"切换攻势预算难度（当前：{DIFFICULTY_LABELS[self.difficulty]}）",
        )
        _pill(
            402,
            btn_y,
            116,
            40,
            "经典" if self.classic_terrain else f"#{self.seed}",
            "toggle_terrain",
            icon="flag",
            style="gold" if not self.classic_terrain else "normal",
            tip="切换经典固定地形 / 随机种子地形",
        )
        _pill(
            526,
            btn_y,
            108,
            40,
            f"{self.cash}",
            "toggle_budget",
            icon="coin",
            selected=self.rich_budget,
            tip=(
                "沙盒无限资金 999（点击切换标准波次预算）"
                if self.rich_budget
                else f"标准波次预算 {self._base_budget()}（点击切换无限资金）"
            ),
            tip_color=GOLD,
        )
        ov_label, ov_style = (
            ("态势", "normal"),
            ("热力", "selected"),
            ("热力+路", "gold"),
        )[self.overlay_mode]
        _pill(
            646,
            btn_y,
            112,
            40,
            ov_label,
            "overlay",
            icon="heatmap",
            style=ov_style,
            font_size=13,
            tip="切换火力热力图与预估路线 [H]",
            tip_color=GOLD,
        )
        _ibtn(
            770,
            btn_y,
            44,
            40,
            "undo",
            "undo",
            style="normal" if self.undo else "disabled",
            tip="撤销上一步布防 [Z]" if self.undo else "暂无可撤销步骤",
            tip_color=GOLD,
        )
        _ibtn(
            822,
            btn_y,
            44,
            40,
            "audio_off" if self.audio.muted else "audio_on",
            "mute",
            style="gold" if self.audio.muted else "normal",
            tip="音效已静音 · 点击开启 [M]" if self.audio.muted else "静音 [M]",
        )
        _ibtn(
            874,
            btn_y,
            44,
            40,
            "blueprint",
            "sample",
            tip="一键载入当前地图示范防线",
            tip_color=GOLD,
        )
        _ibtn(
            926,
            btn_y,
            44,
            40,
            "clear",
            "clear",
            style="danger",
            tip="清空当前棋盘防线（Z 可撤销）",
            tip_color=RED,
        )
        _pill(
            W - 16 - 140,
            btn_y,
            140,
            40,
            "返回",
            "close",
            icon="arrow_left",
            style="main",
            badge="Esc",
            tip="返回主界面 [Esc]",
            tip_color=GOLD,
        )

        # 左侧地图叠层（热力图/路线 + 三档对比路线）
        icon_r = max(12, round(20 * m.scale))
        if not self.playing and self.overlay_mode >= 1:
            defense = self.defense_map()
            has_fire = defense.covered_cells > 0
            for q, val in defense.risk.items():
                u, v = center(q, m)
                s.blit(
                    heat_tile(risk_level(val), has_fire, m.cell), (u - m.half + 1, v - m.half + 1)
                )
            if self.overlay_mode == 2:
                weak_idx = defense.weakest_gate.gate_index if defense.weakest_gate else -1
                for route in defense.safest_routes:
                    if route.gate_index != weak_idx:
                        dashed_route(s, route.path, CYAN, False, m)
                if defense.weakest_gate is not None:
                    dashed_route(s, defense.weakest_gate.path, GOLD, True, m)
                shadow_weak = defense.shadow_weakest_gate
                ground_paths = {route.path for route in defense.safest_routes}
                if shadow_weak is not None and shadow_weak.path not in ground_paths:
                    dashed_route(s, shadow_weak.path, VIOLET, True, m)
            for i, g in enumerate(self.spec.gates):
                portal(s, *center(g, m), i, direction=gate_direction(g, self.spec), r=icon_r)
            core(s, *center(self.spec.core, m), r=icon_r)

        entry = self.selected_entry
        if entry is not None and not self.playing:
            self._draw_routes(entry, AI_ACCENT_COLORS[self.selected_idx])

        mod = self.modifier
        jammed = (
            Field(self.board, terrain=self.terrain, modifier=mod).jammed_towers
            if mod.effective_emp_count(self.spec) > 0 and self.board
            else frozenset()
        )
        p = self.cell
        near_tile_tag: tuple[int, int, str, str] | None = None
        if not self.playing and p in self.terrain.ground | self.terrain.rocks:
            cx, cy = center(p, m)
            half = m.half
            tile_size = m.cell - 1
            if self.tool == 4:
                if p in self.board:
                    k_exist = self.board[p]
                    tint = pg.Surface((tile_size, tile_size), pg.SRCALPHA)
                    rect(tint, (*pg.Color(RED)[:3], 64), (0, 0, tile_size, tile_size), 5)
                    s.blit(tint, (cx - half + 1, cy - half + 1))
                    rect(s, ORANGE, (cx - half + 1, cy - half + 1, tile_size, tile_size), 5, 2)
                    near_tile_tag = (cx, cy - half - 14, f"移除 {TOWERS[k_exist].name}", ORANGE)
                else:
                    rect(s, MUTED, (cx - half + 1, cy - half + 1, tile_size, tile_size), 5, 1)
            else:
                k = self.board.get(
                    p, self.tool if (self.tool is not None and self.tool < 4) else None
                )
                err = ""
                if p not in self.board and k is not None:
                    err = self._hover_build_error(p, k)
                valid = p not in self.board and k is not None and err == ""
                if k is not None and k < 3 and (valid or p in self.board):
                    eff_r = mod.effective_radius(TOWERS[k].radius)
                    cover = pg.Surface((tile_size, tile_size), pg.SRCALPHA)
                    rect(cover, (*pg.Color(COLORS[k])[:3], 38), (0, 0, tile_size, tile_size), 4)
                    for q in self.terrain.ground:
                        if dist(p, q) <= eff_r:
                            qx, qy = center(q, m)
                            s.blit(cover, (qx - half + 1, qy - half + 1))
                if valid and k is not None:
                    tower(s, cx, cy, k, max(10, round(15 * m.scale)))
                    outline = TEAL
                elif p in self.board:
                    outline = TEAL
                elif k is not None and err:
                    tint = pg.Surface((tile_size, tile_size), pg.SRCALPHA)
                    rect(tint, (*pg.Color(RED)[:3], 56), (0, 0, tile_size, tile_size), 5)
                    s.blit(tint, (cx - half + 1, cy - half + 1))
                    outline = RED
                    near_tile_tag = (cx, cy - half - 14, _short_sandbox_error(err), RED)
                else:
                    outline = TEAL if p in self.terrain.buildable else RED
                rect(s, outline, (cx - half + 1, cy - half + 1, tile_size, tile_size), 5, 2)

        for q, kind in self.board.items():
            cx, cy = center(q, m)
            if self.playing:
                ox, oy = self.vfx.tower_offset(q)
                tower(
                    s,
                    cx + ox,
                    cy + oy,
                    kind,
                    icon_r,
                    aim_angle=self.vfx.tower_aim(q),
                    recoil=self.vfx.tower_recoil(q),
                    flash=self.vfx.tower_flash(q),
                )
            else:
                tower(s, cx, cy, kind, icon_r)
            if q in jammed:
                jammed_badge(s, cx, cy, scale=m.scale)

        if near_tile_tag is not None:
            tx_c, ty_c, tag_txt, tag_col = near_tile_tag
            tw = max(72, len(tag_txt) * 12 + 16)
            trect = pg.Rect(0, 0, tw, 22)
            trect.center = (
                max(m.x + tw // 2, min(m.x + m.cell * self.spec.size - tw // 2, tx_c)),
                max(m.y + 12, ty_c),
            )
            rect(s, "#1a1f29", trect, 6)
            rect(s, tag_col, trect, 6, 1)
            txt(s, tag_txt, *trect.center, 11, tag_col, True, "center", tw - 8)

        if self.playing and entry is not None:
            self._draw_playback(entry)

        # 地图底栏：极简实时状态（居中于 16..732，底边 <= 792）
        legend_y = H - 16
        if self.playing and entry is not None:
            frames = entry.result.frames
            cur_t = min(len(frames), int(self.frame) + 1)
            cur_dmg = frames[min(int(self.frame), len(frames) - 1)].damage if frames else 0
            txt(
                s,
                f"{entry.label}   ·   第 {cur_t}/{len(frames)} 拍   ·   损血 {cur_dmg}",
                24,
                legend_y,
                14,
                AI_ACCENT_COLORS[self.selected_idx],
                True,
                maxw=340,
                ellipsis=True,
            )
            txt(
                s,
                "空格 暂停 · ←/→ 步进 · S 倍速 · Esc 停止",
                724,
                legend_y,
                13,
                MUTED,
                False,
                "right",
                maxw=350,
                ellipsis=True,
            )
        elif self.message:
            txt(s, self.message, 374, legend_y, 14, GOLD, True, "center", 696, ellipsis=True)
        else:
            eff_budget = mod.effective_budget(self.wave, self.spec.budget)
            txt(
                s,
                f"第 {self.wave + 1} 波 · 攻城预算 {eff_budget} · 建筑 {len(self.board)} 座",
                374,
                legend_y,
                14,
                MUTED,
                True,
                "center",
                696,
                ellipsis=True,
            )

        # 右侧控制与三档 AI 对比面板（动态适配 W×H，对齐锁定 748/516 契约）
        panel_x = 748
        panel_w = W - panel_x - 16
        panel_y = 70
        cta_h = 60
        cta_y = H - 30 - cta_h
        panel_h = cta_y - 10 - panel_y
        inner_x = panel_x + 18
        inner_w = panel_w - 36
        panel_cx = panel_x + panel_w // 2

        draw_panel(s, (panel_x, panel_y, panel_w, panel_h), style="panel", accent="#8c724b")

        # 波次 & 词条选择栏（悬停词条看详情）
        row_ctl_y = panel_y + 16
        _ibtn(inner_x, row_ctl_y, 34, 34, "arrow_left", "wave_prev", icon_size=14, tip="上一波次")
        wave_box = pg.Rect(inner_x + 38, row_ctl_y, 94, 34)
        rect(s, "#161a24", wave_box, 7)
        rect(s, "#464f62", wave_box, 7, 1)
        txt(
            s,
            f"W{self.wave + 1} / {len(self.spec.budget)}",
            *wave_box.center,
            14,
            INK,
            True,
            "center",
        )
        _ibtn(
            inner_x + 136,
            row_ctl_y,
            34,
            34,
            "arrow_right",
            "wave_next",
            icon_size=14,
            tip="下一波次",
        )

        mod_x0 = inner_x + 188
        mod_w = inner_x + inner_w - mod_x0 - 76
        _ibtn(mod_x0, row_ctl_y, 34, 34, "arrow_left", "mod_prev", icon_size=14, tip="切换上一词条")
        mod_box = pg.Rect(mod_x0 + 38, row_ctl_y, mod_w, 34)
        rect(s, "#161a24", mod_box, 7)
        rect(s, GOLD if not mod.is_none else "#464f62", mod_box, 7, 1)
        txt(
            s,
            mod.name,
            *mod_box.center,
            14,
            GOLD if not mod.is_none else INK,
            True,
            "center",
            mod_w - 14,
            ellipsis=True,
        )
        if mod_box.collidepoint(self.mouse):
            hover_tip = (f"{mod.name}：{mod.summary_for(self.spec)}", self.mouse, GOLD)
        _ibtn(
            mod_box.right + 4,
            row_ctl_y,
            34,
            34,
            "arrow_right",
            "mod_next",
            icon_size=14,
            tip="切换下一词条",
        )

        ln(s, "#464f62", (inner_x, row_ctl_y + 46), (inner_x + inner_w, row_ctl_y + 46))

        # 紧凑防塔种子条 (4 塔 + 1 移除)，不可负担/上限灰暗提示
        barricades_used = sum(1 for kind in self.board.values() if kind == 3)
        tgap = 8
        tw = (inner_w - 4 * tgap) // 5
        ty_strip = row_ctl_y + 56
        for idx in range(5):
            tx = inner_x + idx * (tw + tgap)
            tbox = pg.Rect(tx, ty_strip, tw, 56)
            self.buttons.append((tbox, f"tool:{idx}"))
            active = self.tool == idx
            hov = tbox.collidepoint(self.mouse)
            affordable = True
            if idx < 4:
                affordable = self.cash >= TOWERS[idx].cost and (
                    idx != 3 or barricades_used < self.spec.max_barricades
                )
            draw_button(
                s,
                tbox,
                "",
                style=(
                    "danger"
                    if (idx == 4 and active)
                    else ("ghost" if not affordable and not active else "normal")
                ),
                hover=hov,
                selected=active,
            )
            if idx < 4:
                tower(s, tx + tw // 2, ty_strip + 20, idx, 14)
                if not affordable:
                    veil = pg.Surface((tbox.width - 4, tbox.height - 4), pg.SRCALPHA)
                    rect(veil, (16, 20, 28, 145), (0, 0, tbox.width - 4, tbox.height - 4), 7)
                    s.blit(veil, (tbox.x + 2, tbox.y + 2))
                cost_col = RED if not affordable else (GOLD if active else INK)
                txt(
                    s,
                    f"{TOWERS[idx].cost}",
                    tx + tw // 2,
                    ty_strip + 43,
                    12,
                    cost_col,
                    True,
                    "center",
                )
                txt(s, f"{idx + 1}", tx + 10, ty_strip + 11, 10, MUTED, True, "center")
                if hov:
                    tcfg = TOWERS[idx]
                    info = (
                        f"{tcfg.name} [{idx + 1}] · {tcfg.cost}金 · 射{tcfg.radius} 伤{tcfg.damage}"
                        if idx != 3
                        else f"{tcfg.name} [{idx + 1}] · {tcfg.cost}金 · 限 {barricades_used}/{self.spec.max_barricades}"
                    )
                    if not affordable:
                        info += "（金币不足或达上限）"
                    hover_tip = (info, self.mouse, COLORS[idx] if affordable else RED)
            else:
                draw_icon(s, "shovel", tx + tw // 2, ty_strip + 20, 18, RED if active else INK)
                txt(s, "移除", tx + tw // 2, ty_strip + 43, 11, INK, True, "center")
                txt(s, "5", tx + 10, ty_strip + 11, 10, MUTED, True, "center")
                if hov:
                    hover_tip = ("移除棋盘上的建筑 [5]（右键也可取消/移除）", self.mouse, RED)

        ln(s, "#464f62", (inner_x, ty_strip + 68), (inner_x + inner_w, ty_strip + 68))

        # 三档 AI 对决区
        ai_y0 = ty_strip + 80
        if self.entries is None:
            empty_box = pg.Rect(inner_x, ai_y0 + 2, inner_w, panel_y + panel_h - ai_y0 - 18)
            draw_panel(s, empty_box, style="card", radius=12)
            # 相同防线下的三种进攻计划。未推演时只画实际布防，不伪造路径。
            from .atlas import draw_map_emblem

            draw_map_emblem(
                s,
                (panel_cx - 56, empty_box.centery - 146, 112, 112),
                self.spec.key,
                rocks=self.terrain.rocks,
                towers=self.board.items(),
            )
            for i, mode in enumerate(AI_MODES):
                tx = panel_cx + (i - 1) * 134
                txt(
                    s,
                    AI_MODE_LABELS[mode],
                    tx,
                    empty_box.centery + 135,
                    14,
                    AI_ACCENT_COLORS[i],
                    True,
                    "center",
                )
                txt(
                    s,
                    ("最短路", "避火与穿障", "分兵与集结")[i],
                    tx,
                    empty_box.centery + 159,
                    12,
                    MUTED,
                    False,
                    "center",
                )
            txt(
                s,
                "摆好防线，开启三档 AI 同盘对决",
                panel_cx,
                empty_box.centery - 2,
                16,
                INK,
                True,
                "center",
                inner_w - 32,
                ellipsis=True,
            )
            _pill(
                panel_cx - 98,
                empty_box.centery + 40,
                196,
                44,
                "载入示范防线",
                "sample",
                icon="blueprint",
                style="gold",
                font_size=14,
            )
        else:
            card_h = 114
            card_gap = 10
            for idx, item in enumerate(self.entries):
                cy = ai_y0 + idx * (card_h + card_gap)
                area = pg.Rect(inner_x, cy, inner_w, card_h)
                self.buttons.append((area, f"ai:{idx}"))
                active = idx == self.selected_idx
                hover = area.collidepoint(self.mouse)
                accent = AI_ACCENT_COLORS[idx]
                fill = "#322c23" if active else "#2a3140" if hover else "#222836"
                rect(s, fill, area, 11)
                rect(
                    s,
                    accent if active else ("#5a657d" if hover else "#464f62"),
                    area,
                    11,
                    2 if active else 1,
                )

                from .atlas import draw_map_emblem

                # 同一比例保留三条计划，切换主地图时仍能同时观察差异。
                draw_map_emblem(
                    s,
                    (inner_x + 12, cy + 13, 88, 88),
                    self.spec.key,
                    rocks=self.terrain.rocks,
                    towers=self.board.items(),
                    team=item.decision.team,
                    accent=accent,
                )
                # 第一行：档位名 + 损血胶囊 + 突破胶囊
                txt(s, item.label, inner_x + 114, cy + 25, 16, accent if active else INK, True)

                leak_pill = pg.Rect(inner_x + inner_w - 88, cy + 12, 76, 26)
                dmg_pill = pg.Rect(leak_pill.x - 94, cy + 12, 86, 26)

                dmg_col = RED if item.result.damage > 0 else TEAL
                rect(s, "#161a24", dmg_pill, 7)
                rect(s, dmg_col, dmg_pill, 7, 1)
                draw_icon(s, "heart", dmg_pill.x + 15, dmg_pill.centery, 13, dmg_col)
                txt(
                    s,
                    f"-{item.result.damage}" if item.result.damage else "0",
                    dmg_pill.x + 30,
                    dmg_pill.centery,
                    14,
                    dmg_col,
                    True,
                )

                leak_col = ORANGE if item.result.leaks else MUTED
                rect(s, "#161a24", leak_pill, 7)
                rect(s, leak_col if item.result.leaks else "#464f62", leak_pill, 7, 1)
                draw_icon(s, "flag", leak_pill.x + 15, leak_pill.centery, 13, leak_col)
                txt(
                    s,
                    f"{item.result.leaks}漏",
                    leak_pill.x + 30,
                    leak_pill.centery,
                    13,
                    leak_col,
                    True,
                )

                # 第二行：入口 + 编队
                gate_str = gates(item.decision.team, self.spec)
                form_str = describe(item.decision.team)
                txt(
                    s,
                    f"{gate_str}  ·  {form_str}",
                    inner_x + 114,
                    cy + 58,
                    14,
                    INK,
                    False,
                    maxw=inner_w - 128,
                    ellipsis=True,
                )

                # 第三行：精简计算指标 + 战术胶囊
                tags = tactics_tags(item.decision.team, self.spec)
                meta = f"{item.decision.count}案 · {item.decision.paths}路 · {item.decision.ms}ms"
                txt(
                    s,
                    meta,
                    inner_x + 114,
                    cy + 90,
                    12,
                    MUTED,
                    False,
                    maxw=inner_w - 310,
                    ellipsis=True,
                )
                if tags:
                    tag_str = " / ".join(tags)
                    tag_box = pg.Rect(inner_x + inner_w - 188, cy + 78, 176, 24)
                    rect(s, "#161a24", tag_box, 7)
                    rect(s, accent, tag_box, 7, 1)
                    txt(s, tag_str, *tag_box.center, 11, accent, True, "center", 164, ellipsis=True)

            # 紧凑图标回放栏
            div_y = ai_y0 + 3 * (card_h + card_gap) + 4
            ln(s, "#464f62", (inner_x, div_y), (inner_x + inner_w, div_y))
            pb_y = div_y + 14
            if not self.playing:
                self.timeline_rect = None
                _pill(
                    inner_x,
                    pb_y + 4,
                    inner_w - 158,
                    50,
                    f"回放 · {self.entries[self.selected_idx].label}",
                    "play",
                    icon="play",
                    style="gold",
                    badge="回车",
                    badge_color=GOLD,
                    font_size=15,
                    tip="逐拍回放所选 AI 的真实攻城过程 [回车]",
                )
                _pill(
                    inner_x + inner_w - 150,
                    pb_y + 4,
                    150,
                    50,
                    "同步对照",
                    "sync",
                    badge="V",
                    font_size=14,
                    tip="三档 AI 同拍播放",
                )
            else:
                pb_gap = 8
                w_pause, w_back, w_fwd, w_spd = 84, 82, 82, 114
                w_stop = inner_w - (w_pause + w_back + w_fwd + w_spd + 4 * pb_gap)
                bx = inner_x
                _ibtn(
                    bx,
                    pb_y,
                    w_pause,
                    40,
                    "play" if self.paused else "pause",
                    "pause",
                    style="gold" if self.paused else "normal",
                    tip="继续 / 暂停 [空格]",
                )
                bx += w_pause + pb_gap
                _ibtn(bx, pb_y, w_back, 40, "prev", "step_back", tip="上一拍 [←]")
                bx += w_back + pb_gap
                _ibtn(bx, pb_y, w_fwd, 40, "step", "step_fwd", tip="下一拍 [→]")
                bx += w_fwd + pb_gap
                _pill(
                    bx,
                    pb_y,
                    w_spd,
                    40,
                    self._speed_text(),
                    "speed",
                    icon="speed",
                    font_size=14,
                    tip="切换回放倍速 (0.5× / 1× / 2× / 4×) [S]",
                    tip_color=CYAN,
                )
                bx += w_spd + pb_gap
                _ibtn(
                    bx,
                    pb_y,
                    w_stop,
                    40,
                    "close",
                    "stop",
                    style="danger",
                    tip="停止回放 [Esc]",
                    tip_color=RED,
                )

                frames = self.entries[self.selected_idx].result.frames
                ratio = min(1.0, (int(self.frame) + 1) / len(frames)) if frames else 0.0
                tl_y = pb_y + 48
                self.timeline_rect = pg.Rect(inner_x, tl_y, inner_w, 26)
                rect(s, "#10141c", (inner_x, tl_y + 8, inner_w, 10), 5)
                if ratio > 0:
                    rect(
                        s,
                        AI_ACCENT_COLORS[self.selected_idx],
                        (inner_x, tl_y + 8, max(8, round(inner_w * ratio)), 10),
                        5,
                    )
                if self.timeline_rect.collidepoint(self.mouse) and frames:
                    pt = seek_tick_from_x(self.mouse[0], inner_x, inner_w, len(frames))
                    hover_tip = (f"点击或拖动跳转第 {pt} 拍", self.mouse, CYAN)

        # 底部主按钮（与地图面板底边 y=770 齐平）
        _pill(
            panel_x,
            cta_y,
            panel_w,
            cta_h,
            "三档对决",
            "compare",
            icon="play",
            style="main",
            badge="空格",
            font_size=18,
            tip="在当前棋盘上同时运行基础/标准/完全体三档 AI [空格]",
            tip_color=GOLD,
        )

        if self.playing:
            self.vfx.draw_screen_overlay(s)
        if hover_tip is not None:
            draw_tooltip(s, hover_tip[0], hover_tip[1], accent=hover_tip[2])
        if self.playing and not self.paused:
            dx, dy = self.vfx.shake_offset()
            if dx or dy:
                shifted = s.copy()
                s.fill(BG)
                s.blit(shifted, (dx, dy))
        if self.sync and self.entries:
            from .parallel_view import draw_parallel

            draw_parallel(self)
        return s
