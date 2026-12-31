"""游戏状态与交互。准备、战斗播放、战报三种阶段共用同一套输入分发。"""

import math
import random
import time
from collections.abc import Callable
from pathlib import Path

import pygame as pg

from .advisor import preview_purchase
from .advisor_panel import AdvisorPanel
from .agent import (
    AI_MODE_LABELS,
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
    eval_path_pos,
    gate_direction,
    gem,
    glow,
    grid_metrics,
    heat_tile,
    intent_chevrons,
    jammed_badge,
    label,
    layout_horde_frame,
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
from .blueprints import BlueprintPanel
from .config import (
    ALL_MAP_SPECS,
    CLASSIC_SPEC,
    DEFAULT_DIFFICULTY,
    DIFFICULTIES,
    DIFFICULTY_DESCRIPTIONS,
    DIFFICULTY_LABELS,
    DIFFICULTY_PROFILES,
    HEAVY_ARMOR,
    HP,
    MG_MAGAZINE,
    MG_RELOAD,
    MG_SHADOW_BONUS,
    MORTAR_SPLASH_RADIUS,
    MORTAR_SPLASH_RATIO,
    SHADOW_MORTAR_RESIST,
    SNIPER_HEAVY_BONUS,
    TOWERS,
    UNITS,
    dist,
    get_difficulty_profile,
    get_map_spec,
    normalize_order,
    validate_difficulty,
)
from .defense_review import plan_wave
from .menus import SaveLoadModal, SettingsModal
from .modifiers import NONE_MODIFIER, WaveModifier, get_modifier, roll_modifiers
from .reports import Battle, fire_summary, save
from .review_panel import ReviewPanel
from .rules import build_error, inventory, price
from .saves import apply_save, delete_save, list_saves, load_match, save_match
from .settings import UserSettings
from .simulation import Field
from .tactics import analyze_defense, preview_placement, risk_level
from .terrain import CLASSIC_MAP, MapLayout, default_map, generate_map
from .tutorial import TutorialGuide
from .ui_skin import (
    draw_badge,
    draw_button,
    draw_icon,
    draw_icon_button,
    draw_panel,
    draw_progress_bar,
    draw_rich_tooltip,
    draw_toast,
    draw_tooltip,
    ease_out_cubic,
    wrap_text,
)
from .vfx import CombatVFX, compute_detour_steps

_DIFF_ACCENT_COLORS: dict[str, str] = {
    "teal": TEAL,
    "cyan": CYAN,
    "orange": ORANGE,
    "red": RED,
}

_SPEED_CYCLE: dict[float, float] = {0.5: 1.0, 1.0: 2.0, 2.0: 4.0, 4.0: 0.5}
_SPEED_KEYS: dict[int, float] = {pg.K_1: 0.5, pg.K_2: 1.0, pg.K_3: 2.0, pg.K_4: 4.0}
_ENEMY_KEYS: tuple[str, ...] = ("scout", "heavy", "shadow")
_TOWER_KEYS: tuple[str, ...] = ("mg", "sniper", "mortar", "barricade")
_TOWER_CHIPS: tuple[str, ...] = (
    "射{r}  伤{hit}{cadence} · 三发换弹",
    "射{r}  伤{hit}{cadence} · 破甲",
    "射{r}  伤{hit}{cadence} · 溅射",
    "",
)
_TOWER_ROLES: tuple[str, ...] = (
    f"锁影 +{MG_SHADOW_BONUS} 伤 · 每 {MG_MAGAZINE} 发换弹",
    f"克制：重甲（锁最近目标，破甲 +{SNIPER_HEAVY_BONUS}）",
    f"克制：集群敌军（{MORTAR_SPLASH_RADIUS}格范围溅射）",
    "用途：导流聚怪，拉长受击路程",
)
_ENEMY_ROLES: tuple[str, ...] = (
    "每拍 1 格 · 怕炮击溅射，可分兵诱炮",
    f"偶数拍 1 格 · {HEAVY_ARMOR} 护甲（狙击破甲克制）",
    f"怕机枪 · 穿障 · 减免 {round((1 - SHADOW_MORTAR_RESIST) * 100)}% 迫击炮",
)


def _mix_hex(base_hex: str, accent_hex: str, ratio: float) -> tuple[int, int, int]:
    """将强调色按 ratio 混入深色基底，用于四档难度条的柔和选中底色与渐变轨道。"""
    b = pg.Color(base_hex)
    a = pg.Color(accent_hex)
    t = max(0.0, min(1.0, ratio))
    return (
        round(b.r + (a.r - b.r) * t),
        round(b.g + (a.g - b.g) * t),
        round(b.b + (a.b - b.b) * t),
    )


def _short_error_tag(err: str) -> str:
    """将建造错误压缩为格上 2–4 字短标签（Into the Breach 风格）。"""
    if "护域" in err:
        return "护域禁建"
    if "紧贴" in err:
        return "禁贴"
    if "路障已达上限" in err:
        return "已满"
    if "金币不足" in err:
        return "金币不足"
    if "封死" in err:
        return "封路"
    if "互不重合" in err:
        return "通路不足"
    return "不可建"


class Game:
    """维护一局对战。history 保存已经结算的波次，index 指向正在浏览的波次。"""

    def __init__(
        self,
        *,
        classic: bool = False,
        seed: int | None = None,
        map_key: str = CLASSIC_SPEC.key,
        ai_mode: str | None = None,
        difficulty: str = DEFAULT_DIFFICULTY,
        muted: bool = False,
        settings: UserSettings | None = None,
        saves_folder: Path | None = None,
        blueprints_folder: Path | None = None,
    ):
        """创建逻辑画布并初始化对局；默认进入随机模式与标准难度（自动跟随对应 AI 策略）。"""
        self.s = pg.Surface((W, H))
        self.mouse = (-1, -1)
        self.mouse_down: bool = False
        self.buttons = []
        self.settings: UserSettings = UserSettings(muted=muted) if settings is None else settings
        effective_muted = bool(muted or self.settings.muted)
        self.speed: float = self.settings.default_speed
        self.audio = SoundBank(muted=effective_muted, volume=self.settings.volume)
        self.audio.set_volume(self.settings.volume)
        self._last_sound_tick: int | None = None
        self._detour_steps: dict[int, int] = {}
        self._saves_folder: Path | None = saves_folder
        self._blueprints_folder: Path | None = blueprints_folder
        self._on_settings_change: Callable[[UserSettings], None] | None = None
        self._settings_modal: SettingsModal | None = None
        self._saves_modal: SaveLoadModal | None = None
        self._hover_tooltip: tuple[str, tuple[int, int]] | None = None
        self._rich_tooltip: tuple[str, tuple[str, ...], tuple[int, int], str] | None = None
        self.tutorial: TutorialGuide | None = None
        self.has_title: bool = False
        self.classic = classic
        self.difficulty = validate_difficulty(difficulty)
        self._modal_difficulty = self.difficulty
        self.map_key = get_map_spec(map_key, self.difficulty).key
        self._modal_map_key = self.map_key
        self.ai_mode = (
            get_difficulty_profile(self.difficulty).ai_mode
            if ai_mode is None
            else validate_ai_mode(ai_mode)
        )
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

    def _speed_text(self) -> str:
        """格式化当前倍速文案：0.5× 保留小数，整数倍速保持 1×/2×/4×。"""
        return "0.5×" if self.speed == 0.5 else f"{int(self.speed)}×"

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
        elif difficulty is not None:
            self.ai_mode = get_difficulty_profile(self.difficulty).ai_mode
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
        self.wave_opening = ({}, self.cash)
        self.hp = HP
        self.history = []
        self.undo = []
        self.redo: list[tuple[dict, int]] = []
        self.mode = "prep"
        self.index = 0
        self.tool = 1
        self.modal = ""
        self._settings_modal = None
        self._saves_modal = None
        self.advisor: AdvisorPanel | ReviewPanel | BlueprintPanel | None = None
        self.message = ""
        self._toast_kind = "info"
        self.until = 0.0
        self.alternate = False
        self.frame = 0
        self.paused = False
        self.failed = False
        self.pending = False
        self.overlay_mode = self.settings.default_overlay_mode
        self._defense_key = None
        self._defense_cache = None
        self._preview_key = None
        self._preview_cache = None
        self._hover_err_key = None
        self._hover_err_val = ""
        self._empty_start_until = 0.0
        self._modal_card_rect: pg.Rect | None = None
        self._dragging_timeline = False
        self._pause_was_paused = False
        self.inspected_tile: tuple[int, int] | None = None
        self._inspect_card_rect: pg.Rect | None = None
        self._banner: tuple[str, str, str, float, float] | None = None
        self._floaters: list[list] = []
        self._pulses: list[list] = []
        self._shake_t: float = 0.0
        self._anim_phase: float = 0.0
        self._dust_timer: float = 0.0
        self.vfx = CombatVFX()
        self.timeline_rect = None
        self._last_sound_tick = None
        self._detour_steps = {}
        self._play_field: Field | None = None
        self._wave_smart_tags: tuple[str, ...] = ()
        self._weak_gate_name: str | None = None

    def _hover_build_error(self, p, k: int) -> str:
        """按当前棋盘、金币与悬停格缓存 build_error，确保任意态势模式下都所见即所得。"""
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
    def current_modifier(self) -> WaveModifier:
        """返回当前浏览波次对应的战场词条（布防读即将开打波次，复盘读历史锁定词条）。"""
        if self.prep:
            return self.modifiers[self.w]
        return get_modifier(self.battle.modifier)

    def defense_map(self):
        """按当前布防棋盘、地形与词条缓存态势分析结果，避免 60 FPS 重绘时重复寻路。"""
        mod = self.current_modifier
        include_shadow = self.w >= 2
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

    def toast(self, m, kind: str | None = None):
        """短时语义提示使用单调时钟，不影响任何战斗计时。"""
        self.message = m
        self.until = time.monotonic() + 2.6
        if kind is not None:
            self._toast_kind = kind
        elif any(w in m for w in ("不足", "无法", "禁建", "禁贴", "上限", "封死", "通路", "失败")):
            self._toast_kind = "error"
        elif any(w in m for w in ("尚未布防", "静音", "确认")):
            self._toast_kind = "warning"
        elif any(w in m for w in ("已出售", "已快捷出售", "已套用", "已建造", "完成")):
            self._toast_kind = "success"
        else:
            self._toast_kind = "info"

    def _spawn_floater(self, x: float, y: float, text: str, color: str, duration: float = 0.85):
        """生成克制的局部世界浮字（-50金 / +30金 / +44金），纯视觉无逻辑副作用。"""
        if len(self._floaters) >= 6:
            self._floaters.pop(0)
        self._floaters.append([float(x), float(y), text, color, 0.0, duration])

    def _spawn_pulse(self, x: float, y: float, color: str, duration: float = 0.32):
        """在建造/出售格子处生成单圈柔和涟漪。"""
        if len(self._pulses) >= 4:
            self._pulses.pop(0)
        self._pulses.append([float(x), float(y), color, 0.0, duration])

    def _show_banner(self, title: str, sub: str, accent: str, duration: float = 1.25):
        """展示 1.2s 非阻塞独立游戏风格波次横幅。"""
        self._banner = (title, sub, accent, 0.0, duration)

    def _open_almanac_entry(self, tab: str, idx: int) -> None:
        """防御性跳转到动态图鉴指定条目（兼容 select_entry 与 initial_tab/initial_index）。"""
        open_fn = getattr(self, "open_almanac", None)
        if not callable(open_fn):
            self.action("almanac")
            return
        view = open_fn(return_to_title=False, initial_tab=tab, initial_index=idx)
        select_fn = getattr(view, "select_entry", None)
        if callable(select_fn):
            keys = _ENEMY_KEYS if tab == "enemies" else _TOWER_KEYS
            if 0 <= idx < len(keys):
                select_fn(tab, keys[idx])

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
                self.audio.play("error")
                return self.toast("请点击已有建筑出售")
            value = TOWERS[self.board[p]].cost * 3 // 5
        elif self.tool is not None:
            error = build_error(self.board, self.cash, p, self.tool, terrain=self.terrain)
            if error:
                self.audio.play("error")
                return self.toast(error)
        else:
            self.audio.play("error")
            return self.toast("请先选择右侧建筑，或按 1–4")
        # 仅在操作合法后保存副本。撤销恢复整个棋盘和余额，不按出售比例退款。
        self.undo.append((dict(self.board), self.cash))
        self.redo.clear()
        self._hover_err_key = None
        self.inspected_tile = None
        cx, cy = center(p, self.metrics)
        if self.tool == 4:
            self.cash += value
            sold_name = TOWERS[self.board.pop(p)].name
            self.toast(f"已出售 {sold_name}，返还 +{value} 金", kind="success")
            self._spawn_floater(cx, cy - 10, f"+{value}金", TEAL)
            self._spawn_pulse(cx, cy, GOLD)
            self.audio.play("sell")
        else:
            cost = TOWERS[self.tool].cost
            self.board[p] = self.tool
            self.cash -= cost
            self._empty_start_until = 0.0
            self.message = ""
            self._spawn_floater(cx, cy - 10, f"-{cost}金", GOLD)
            self._spawn_pulse(cx, cy, COLORS[self.tool])
            self.audio.play("build")

    def _sell_cell_direct(self, p, *, quick: bool = False) -> bool:
        """在指定格子执行出售（用于就地浮卡一键出售或空闲右键快捷出售），完整支持 Z 撤销。"""
        if not self.prep or self.pending or self.modal or p not in self.board:
            return False
        kind = self.board[p]
        value = TOWERS[kind].cost * 3 // 5
        self.undo.append((dict(self.board), self.cash))
        self.redo.clear()
        self._hover_err_key = None
        self.inspected_tile = None
        self.board.pop(p)
        self.cash += value
        cx, cy = center(p, self.metrics)
        self._spawn_floater(cx, cy - 10, f"+{value}金", TEAL)
        self._spawn_pulse(cx, cy, GOLD)
        self.audio.play("sell")
        prefix = "已快捷出售" if quick else "已出售"
        self.toast(f"{prefix} {TOWERS[kind].name}，返还 +{value} 金（Z 撤销）", kind="success")
        return True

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
        opening = self.wave_opening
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
                ai_mode=self.ai_mode,
            )
        )
        self.index = w
        # 这里是唯一扣血与发钱的位置。跳过、倍速和回看只能移动播放指针。
        self.hp -= result.damage
        if not self.end:
            self.cash += self.spec.income + mod.effective_bonus_income(self.spec)
            self.wave_opening = (dict(self.board), self.cash)
        self.undo.clear()
        self.redo.clear()
        self._empty_start_until = 0.0
        self.inspected_tile = None
        self.pending = False
        self.message = ""
        self.audio.play("wave_start")
        banner_sub = (
            "幽影解锁！"
            if w == 2
            else (
                "最终波"
                if w == len(self.spec.budget) - 1
                else (mod.name if not mod.is_none else "")
            )
        )
        banner_accent = VIOLET if w == 2 else (ORANGE if w == len(self.spec.budget) - 1 else GOLD)
        self._show_banner(f"第 {w + 1} 波来袭", banner_sub, banner_accent)
        self.start_play()
        if self.end:
            try:
                save(self.history)
            except OSError:
                self.failed = True

    def _prepare_play_context(self) -> None:
        """为当前战斗回放缓存风险场、绕路拐点与实况战术标签（纯视觉，不改规则）。"""
        if not self.history:
            self._play_field = None
            self._detour_steps = {}
            self._wave_smart_tags = ()
            self._weak_gate_name = None
            return
        b = self.battle
        mod = get_modifier(b.modifier)
        field = Field(b.board, terrain=self.terrain, modifier=mod)
        self._play_field = field
        self._detour_steps = compute_detour_steps(b.decision.team, b.board, self.terrain, mod)

        team = b.decision.team
        tags = list(tactics_tags(team, self.spec))
        weak_gate_name: str | None = None
        if team:
            gate_exps: dict[tuple[int, int], float] = {}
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
                order.kind == 2 and any(b.board.get(c) == 3 for c in order.path)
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

    def start_play(self):
        """重置播放指针与战场特效。正式战斗与历史回放共用这个入口。"""
        self.frame = 0.0
        self.paused = False
        self.mode = "play"
        self.alternate = False
        self._last_sound_tick = None
        self._dust_timer = 0.0
        self._prepare_play_context()
        self.vfx.reset()
        self.audio.reset_playback()

    def _play_tick_sounds(self, tick: int) -> None:
        """按当前逻辑拍的新增事件播放开火/命中/击杀/突破音效，并驱动战场视觉冲击特效。"""
        frame = self.battle.result.frames[tick]
        board = self.battle.board
        total_frames = len(self.battle.result.frames)
        self.vfx.on_tick(
            frame,
            board,
            self.battle.decision.team,
            self.metrics,
            self.spec.core,
            detour_steps=self._detour_steps,
            is_final_wave_tick=(tick == total_frames - 1),
            wave_survived=(self.battle.hp - self.battle.result.damage > 0),
            tick=tick,
            field=self._play_field,
            gates=self.spec.gates,
            gate_names=self.spec.gate_names,
            difficulty=self.battle.difficulty,
            ai_mode=self.battle.ai_mode,
        )
        if frame.events:
            self.audio.play("leak", tick=tick)
            self._shake_t = 0.22
        shot_map = {0: "shot_mg", 1: "shot_sniper", 2: "shot_mortar"}
        unit_kinds = {uid: uk for uid, uk, _, _ in frame.before}
        killed_shadow = False
        kill_count = 0
        pierce_heavy = False
        armor_heavy = False
        for pos, uid, _, dead in frame.shots:
            tkind = board.get(pos)
            event = shot_map.get(tkind)
            if event:
                self.audio.play(event, tick=tick)
            uk = unit_kinds.get(uid, 0)
            if dead:
                kill_count += 1
                if uk == 2:
                    killed_shadow = True
            elif uk == 1:
                if tkind == 1:
                    pierce_heavy = True
                elif tkind in (0, 2):
                    armor_heavy = True
        if killed_shadow:
            self.audio.play("kill_shadow")
        elif kill_count >= 2:
            self.audio.play("kill_multi")
        elif kill_count == 1:
            self.audio.play("kill")
        if pierce_heavy:
            self.audio.play("pierce_hit")
        elif armor_heavy:
            self.audio.play("armor_hit")

    def _play_wave_end_sound(self) -> None:
        """根据本波结束时炉心是否存活播放守波成功或失守音效，并触发克制奖励横幅。"""
        hp_after = self.battle.hp - self.battle.result.damage
        if hp_after <= 0:
            self.audio.play("defeat")
            return
        self.audio.play("victory")
        if self.index == len(self.history) - 1 and not self.end:
            mod = get_modifier(self.battle.modifier)
            earned = self.spec.income + mod.effective_bonus_income(self.spec)
            self._show_banner(f"第 {self.index + 1} 波守住", f"+{earned} 金", TEAL, duration=1.15)
            self._spawn_floater(488, 54, f"+{earned}金", GOLD, duration=1.0)

    def report(self, i):
        """切换到指定波次的战报，默认显示真实进攻路线。"""
        self.index = i
        self.mode = "report"
        self.alternate = False
        self.vfx.reset()

    def update(self, dt):
        """按实际帧间隔推进动画、战场冲击特效与微动效，一倍速时每个逻辑拍播放 0.385 秒。"""
        step_dt = max(0.0, float(dt))
        self._anim_phase += step_dt
        if self._shake_t > 0.0:
            self._shake_t = max(0.0, self._shake_t - step_dt)
        if not self.paused or self.mode != "play":
            self.vfx.update(step_dt)
        if self._banner is not None:
            b_title, b_sub, b_acc, b_age, b_dur = self._banner
            b_age += step_dt
            self._banner = None if b_age >= b_dur else (b_title, b_sub, b_acc, b_age, b_dur)
        if self._floaters:
            for fl in self._floaters:
                fl[4] += step_dt
            self._floaters = [fl for fl in self._floaters if fl[4] < fl[5]]
        if self._pulses:
            for pu in self._pulses:
                pu[3] += step_dt
            self._pulses = [pu for pu in self._pulses if pu[3] < pu[4]]
        if self.tutorial is not None and self.tutorial.active:
            self.tutorial.update(step_dt)
        if self.advisor:
            self.advisor.advance()
            return
        if self.mode == "play" and not self.modal and not self.paused:
            self.frame += step_dt * self.speed / 0.385
            frames = self.battle.result.frames
            if self.frame >= len(frames):
                self._play_wave_end_sound()
                self.report(self.index)
            else:
                cur_tick = int(self.frame)
                if cur_tick != self._last_sound_tick:
                    self._last_sound_tick = cur_tick
                    self._play_tick_sounds(cur_tick)
                self._emit_march_dust(step_dt)

    def _emit_march_dust(self, step_dt: float) -> None:
        """冲锋行军扬尘：按时间节流为正在高速推进的敌群脚下生成轻量地尘。"""
        emit_fn = getattr(self.vfx, "emit_march_dust", None)
        if not callable(emit_fn):
            return
        self._dust_timer += step_dt * max(0.5, min(2.0, self.speed))
        if self._dust_timer < 0.11:
            return
        self._dust_timer = 0.0
        frames = self.battle.result.frames
        if not frames:
            return
        t = max(0, min(int(self.frame), len(frames) - 1))
        f = max(0.0, min(0.999, self.frame - t))
        frame = frames[t]
        before_steps = frame.before_steps or {}
        clusters: dict[tuple[int, int], list[tuple[int, tuple[tuple[int, int], ...], float]]] = {}
        for uid, k, p, _ in frame.before:
            if uid in frame.waiting or uid not in frame.after:
                continue
            path = self.battle.decision.team[uid][1]
            idx = before_steps.get(uid, path.index(p))
            end = len(path) - 1 - frame.after[uid][2]
            if end <= idx:
                continue
            clusters.setdefault(p, []).append((k, path, idx + (end - idx) * f))
        m = self.metrics
        ranked = sorted(clusters.values(), key=len, reverse=True)[:3]
        for members in ranked:
            _, path, step_f = members[0]
            px, py, tx, ty = eval_path_pos(path, step_f, m)
            density = 3 if len(members) >= 8 else (2 if len(members) >= 4 else 1)
            emit_fn(px - tx * 6.0 * m.scale, py + 8.0 * m.scale, scale=m.scale, density=density)

    def _apply_settings(self, new_settings: UserSettings) -> None:
        """同步用户设置到当前音频、倍速与态势叠加，并通知外层持久化回调。"""
        self.settings = new_settings
        self.audio.set_volume(new_settings.volume)
        self.audio.muted = bool(new_settings.muted)
        self.speed = new_settings.default_speed
        self.overlay_mode = new_settings.default_overlay_mode
        if self._on_settings_change is not None:
            self._on_settings_change(new_settings)

    def _open_settings_modal(self) -> None:
        self._settings_modal = SettingsModal(
            self.settings,
            on_change=self._apply_settings,
            on_close=self._close_settings_modal,
        )
        self.modal = "settings"

    def _close_settings_modal(self) -> None:
        self.modal = ""
        self._settings_modal = None

    def _open_saves_modal(self) -> None:
        self._saves_modal = SaveLoadModal(
            list_saves(self._saves_folder),
            allow_save=not self.end,
            on_save=self._handle_save_slot,
            on_load=self._handle_load_slot,
            on_delete=self._handle_delete_slot,
            on_close=self._close_saves_modal,
        )
        self.modal = "saves"

    def _close_saves_modal(self) -> None:
        self.modal = ""
        self._saves_modal = None

    def _handle_save_slot(self, slot: str) -> None:
        try:
            save_match(self, slot=slot, folder=self._saves_folder)
        except (OSError, ValueError) as exc:
            if self._saves_modal is not None:
                self._saves_modal.status_message = f"保存失败：{exc}"
        if self._saves_modal is not None:
            self._saves_modal.set_saves(list_saves(self._saves_folder))

    def _handle_load_slot(self, slot: str) -> None:
        try:
            state = load_match(slot=slot, folder=self._saves_folder)
        except (OSError, ValueError, FileNotFoundError) as exc:
            if self._saves_modal is not None:
                self._saves_modal.status_message = f"读档失败：{exc}"
                self._saves_modal.set_saves(list_saves(self._saves_folder))
            return
        apply_save(self, state)
        self._saves_modal = None
        self.modal = ""
        self.tutorial = None
        self.toast(f"已读取存档（{self.spec.name} · 第 {self.w + 1} 波）")

    def _handle_delete_slot(self, slot: str) -> None:
        try:
            delete_save(slot, folder=self._saves_folder)
        except OSError as exc:
            if self._saves_modal is not None:
                self._saves_modal.status_message = f"删除失败：{exc}"
        if self._saves_modal is not None:
            self._saves_modal.set_saves(list_saves(self._saves_folder))

    def _open_pause_modal(self) -> None:
        if self.mode == "play":
            self._pause_was_paused = self.paused
            self.paused = True
        self.modal = "pause"

    def _close_pause_modal(self) -> None:
        self.modal = ""
        if self.mode == "play":
            self.paused = self._pause_was_paused

    def _request_start(self) -> None:
        """交互触发开波时的空防防误触保护；3 秒内二次确认即可空防开战。"""
        if not self.prep or self.pending or self.modal or self.advisor:
            return
        if not self.board:
            now = time.monotonic()
            if now >= self._empty_start_until:
                self._empty_start_until = now + 3.0
                self.audio.play("error")
                self.toast("当前尚未布防！3秒内再按空格或点击开波确认直接出兵")
                return
        self._empty_start_until = 0.0
        self.action("start")

    def _seek_timeline(self, mx: int) -> None:
        if self.mode != "play" or self.timeline_rect is None:
            return
        frames = self.battle.result.frames
        if not frames:
            return
        tick = seek_tick_from_x(mx, self.timeline_rect.x, self.timeline_rect.width, len(frames))
        self.paused = True
        self.frame = tick + 0.32
        self._last_sound_tick = tick
        self.vfx.reset()

    def advisor_action(self, key):
        """只在当前快照有效时购买；同时兼容布防参谋、战后复盘与防线蓝图面板。"""
        panel = self.advisor
        if isinstance(panel, BlueprintPanel):
            norm_key = key[3:] if isinstance(key, str) and key.startswith("bp:") else key
            if norm_key == "close":
                self.advisor = None
                self.modal = ""
                self.buttons = []
                return
            if norm_key == "apply":
                _, _, built = panel.apply_to(self)
                if built > 0:
                    self.redo.clear()
                    self._empty_start_until = 0.0
                    self._hover_err_key = None
                    if key == "apply":
                        self.toast(f"{panel.notice}（Z 撤销）")
                        self.advisor = None
                        self.modal = ""
                        self.buttons = []
                    else:
                        self.toast(panel.notice)
                return
            if isinstance(norm_key, str):
                panel.action(norm_key)
            return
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
                    self.redo.clear()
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
        if self.modal == "settings":
            if self._settings_modal is None:
                self._open_settings_modal()
            if a == "quitmodal":
                self._close_settings_modal()
            elif isinstance(a, str) and self._settings_modal is not None:
                self._settings_modal.action(a)
            return
        if self.modal == "saves":
            if self._saves_modal is None:
                self._open_saves_modal()
            if a == "quitmodal":
                self._close_saves_modal()
            elif isinstance(a, str) and self._saves_modal is not None:
                self._saves_modal.action(a)
            return
        if self.modal == "pause":
            if a in ("quitmodal", "resume_pause"):
                self._close_pause_modal()
            elif a == "pause_speed":
                self.speed = _SPEED_CYCLE.get(self.speed, 1.0)
                self.audio.play("click")
            elif a == "pause_saves":
                self._open_saves_modal()
            elif a == "pause_settings":
                self._open_settings_modal()
            elif a == "pause_help":
                self.modal = "help"
            elif a == "pause_new":
                self._modal_map_key = self.spec.key
                self._modal_difficulty = self.difficulty
                self._modal_ai_mode = self.ai_mode
                self.modal = "new"
            elif a == "pause_title":
                self.modal = ""
                self.action("title")
            return
        if (
            not self.modal
            and self.tutorial is not None
            and self.tutorial.active
            and self.tutorial.handle_action(a, self)
        ):
            return
        if a == "quitmodal":
            self.modal = ""
        elif a == "mute":
            muted = self.audio.toggle_mute()
            self.settings.muted = muted
            if self._on_settings_change is not None:
                self._on_settings_change(self.settings)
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
                ai_mode=None,
                difficulty=self._modal_difficulty,
            )
            expected_ai = get_difficulty_profile(self.difficulty).ai_mode
            diff_suffix = (
                f" · {DIFFICULTY_LABELS[self.difficulty]}"
                if self.difficulty != DEFAULT_DIFFICULTY
                else ""
            )
            ai_suffix = (
                f" · AI：{AI_MODE_LABELS[self.ai_mode]}" if self.ai_mode != expected_ai else ""
            )
            self.toast(f"已切换 {self.spec.name} 随机图  #{self.seed}{diff_suffix}{ai_suffix}")
        elif a == "reset_classic":
            self.reset(
                classic=True,
                map_key=self._modal_map_key,
                ai_mode=None,
                difficulty=self._modal_difficulty,
            )
            expected_ai = get_difficulty_profile(self.difficulty).ai_mode
            diff_suffix = (
                f" · {DIFFICULTY_LABELS[self.difficulty]}"
                if self.difficulty != DEFAULT_DIFFICULTY
                else ""
            )
            ai_suffix = (
                f" · AI：{AI_MODE_LABELS[self.ai_mode]}" if self.ai_mode != expected_ai else ""
            )
            self.toast(f"已切换 {self.spec.name} 经典固定图（无波次词条）{diff_suffix}{ai_suffix}")
        elif isinstance(a, str) and a.startswith("choose_map:"):
            chosen_key = a.split(":", 1)[1]
            self._modal_map_key = get_map_spec(chosen_key).key
        elif isinstance(a, str) and a.startswith("choose_difficulty:"):
            chosen_diff = a.split(":", 1)[1]
            self._modal_difficulty = validate_difficulty(chosen_diff)
            self._modal_ai_mode = get_difficulty_profile(self._modal_difficulty).ai_mode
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
        elif a == "open_pause":
            self._open_pause_modal()
        elif a == "almanac":
            return
        elif isinstance(a, str) and a.startswith("almanac_enemy:"):
            idx = int(a.split(":", 1)[1])
            self._open_almanac_entry("enemies", idx)
        elif a == "inspect_sell":
            if self.inspected_tile is not None:
                self._sell_cell_direct(self.inspected_tile, quick=False)
        elif a == "inspect_almanac":
            if self.inspected_tile is not None and self.inspected_tile in self.board:
                kind = self.board[self.inspected_tile]
                self.inspected_tile = None
                self._open_almanac_entry("towers", kind)
        elif a == "inspect_close":
            self.inspected_tile = None
        elif a == "settings":
            self._open_settings_modal()
        elif a == "saves":
            self._open_saves_modal()
        elif a == "blueprint" and self.prep and not self.end:
            self.advisor = BlueprintPanel(self, folder=self._blueprints_folder)
            self.modal = "blueprint"
            self.buttons = []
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
            self.redo.append((dict(self.board), self.cash))
            self.board, self.cash = self.undo.pop()
            self._hover_err_key = None
            self.inspected_tile = None
            self.audio.play("undo")
            self.toast("已撤销")
        elif a == "redo" and self.prep and self.redo:
            self.undo.append((dict(self.board), self.cash))
            self.board, self.cash = self.redo.pop()
            self._hover_err_key = None
            self.inspected_tile = None
            self.audio.play("undo")
            self.toast("已重做")
        elif a == "clear_wave" and self.prep and self.undo:
            opening_board, opening_cash = self.undo[0]
            if opening_board == self.board and opening_cash == self.cash:
                self.toast("当前已是本波初始防线")
            else:
                self.undo.append((dict(self.board), self.cash))
                self.redo.clear()
                self.board, self.cash = dict(opening_board), opening_cash
                self._hover_err_key = None
                self.inspected_tile = None
                self.audio.play("undo")
                self.toast("已清空本波建造（Z 可撤销）")
        elif a == "overlay" and self.prep:
            self.overlay_mode = (self.overlay_mode + 1) % 3
            self.audio.play("click")
        elif a == "routes_preview" and self.prep:
            self.overlay_mode = 0 if self.overlay_mode == 2 else 2
            self.audio.play("click")
        elif isinstance(a, int) and self.prep:
            self.tool = a
            self.inspected_tile = None
            self.message = ""
            if 0 <= a < 4:
                cost = TOWERS[a].cost
                barricades_used = sum(1 for kind in self.board.values() if kind == 3)
                if a == 3 and barricades_used >= self.spec.max_barricades:
                    self.audio.play("error")
                    self.toast(f"路障已达上限（{self.spec.max_barricades} 座）")
                elif self.cash < cost:
                    self.audio.play("error")
                    self.toast(f"{TOWERS[a].name}金币不足（差 {cost - self.cash} 金）")
                else:
                    self.audio.play("select")
            else:
                self.audio.play("select")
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
            self.audio.play("click")
        elif a == "retry" and self.index == len(self.history) - 1:
            # 只允许重试最近一波，避免旧快照和新历史混用。
            b = self.history.pop()
            self.wave_opening = b.opening
            self.board, self.cash = dict(b.opening[0]), b.opening[1]
            self.hp = b.hp
            self.undo.clear()
            self.redo.clear()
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
            self.speed = _SPEED_CYCLE.get(self.speed, 1.0)
            self.audio.play("click")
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

    def drag(self, pos: tuple[int, int], buttons: tuple[int, ...]) -> None:
        """处理左键拖动：支持战斗时间轴连续拖动与设置音量条拖动。"""
        if not buttons[0]:
            return
        if self.modal == "settings" and self._settings_modal is not None:
            drag_fn = getattr(self._settings_modal, "drag", None)
            if callable(drag_fn):
                drag_fn(pos)
            else:
                bar = getattr(self._settings_modal, "volume_bar_rect", None)
                if bar is not None and bar.inflate(16, 16).collidepoint(pos):
                    self._settings_modal.click(1, pos)
            return
        if self._dragging_timeline and not self.modal and self.mode == "play":
            self._seek_timeline(pos[0])

    def mouse_up(self, button: int) -> None:
        """释放鼠标左键时结束时间轴/滑条拖动。"""
        if button == 1:
            self._dragging_timeline = False
        if self.modal == "settings" and self._settings_modal is not None:
            release_fn = getattr(self._settings_modal, "release", None)
            if callable(release_fn):
                release_fn()
            else:
                up_fn = getattr(self._settings_modal, "mouse_up", None)
                if callable(up_fn):
                    up_fn(button)

    def wheel(self, dy: int) -> None:
        """滚轮交互：面板开启时透传给面板，布防态滚轮切换工具 1–5。"""
        if self.pending:
            return
        if self.advisor is not None:
            wheel_fn = getattr(self.advisor, "wheel", None)
            if callable(wheel_fn):
                wheel_fn(dy)
            return
        if self.modal:
            return
        if self.prep and dy:
            cur = 0 if self.tool is None else self.tool
            self.tool = (cur - (1 if dy > 0 else -1)) % 5
            self.audio.play("select")

    def is_text_editing(self) -> bool:
        """判断当前是否处于文本输入框焦点态（如蓝图改名）。"""
        return isinstance(self.advisor, BlueprintPanel) and self.advisor.editing_name

    def text_input(self, text: str) -> None:
        """透传 UTF-8 / IME 文本输入至当前活动输入框。"""
        if isinstance(self.advisor, BlueprintPanel) and self.advisor.editing_name:
            self.advisor.text_input(text)

    def click(self, button):
        """先响应上层按钮，再处理弹窗遮罩关闭、教程防穿透与棋盘点选；右键取消工具或关闭弹窗。"""
        if self.pending:
            return
        if self.modal == "settings":
            if self._settings_modal is None:
                self._open_settings_modal()
            if self._settings_modal is not None:
                self._settings_modal.click(button, self.mouse)
            return
        if self.modal == "saves":
            if self._saves_modal is None:
                self._open_saves_modal()
            if self._saves_modal is not None:
                self._saves_modal.click(button, self.mouse)
            return
        if button == 3:
            if self.advisor:
                self.action("close")
            elif self.modal == "pause":
                self._close_pause_modal()
            elif self.modal:
                self.action("quitmodal")
            elif self.prep:
                if self.inspected_tile is not None:
                    self.inspected_tile = None
                    self.audio.play("select")
                elif self.tool is not None:
                    self.tool = None
                    self.audio.play("select")
                elif self.cell in self.board:
                    self._sell_cell_direct(self.cell, quick=True)
        if button != 1:
            return
        for r, k in reversed(self.buttons):
            if r.collidepoint(self.mouse):
                if k == "start" and not self.modal and not self.advisor:
                    self._request_start()
                else:
                    self.action(k)
                return
        if self.modal in ("help", "new", "stats", "pause"):
            if self._modal_card_rect is not None and not self._modal_card_rect.collidepoint(
                self.mouse
            ):
                self.action("quitmodal")
            return
        if self.advisor:
            if self.cell in self.terrain.ground or self.cell in self.terrain.rocks:
                self.advisor.pick(self.cell)
            return
        if (
            not self.modal
            and self.tutorial is not None
            and self.tutorial.active
            and self.tutorial.consumes_point(self.mouse)
        ):
            return
        if (
            not self.modal
            and self.prep
            and self.inspected_tile is not None
            and self._inspect_card_rect is not None
            and self._inspect_card_rect.collidepoint(self.mouse)
        ):
            return
        if (
            not self.modal
            and self.mode == "play"
            and self.timeline_rect is not None
            and self.timeline_rect.collidepoint(self.mouse)
        ):
            self._dragging_timeline = True
            self._seek_timeline(self.mouse[0])
            return
        if not self.modal and self.cell in self.terrain.ground | self.terrain.rocks:
            if self.prep and self.tool is None:
                if self.cell in self.board:
                    self.inspected_tile = None if self.inspected_tile == self.cell else self.cell
                    self.audio.play("select")
                else:
                    self.inspected_tile = None
                return
            self.edit(self.cell)
        elif not self.modal and self.inspected_tile is not None:
            self.inspected_tile = None

    def key(self, k):
        """同一按键按当前阶段分派，避免回放时误触发下一波。"""
        if self.advisor:
            if isinstance(self.advisor, BlueprintPanel):
                if self.advisor.editing_name:
                    if k == pg.K_ESCAPE:
                        self.advisor.editing_name = False
                    else:
                        self.advisor.key(k)
                    return
                if k in (pg.K_ESCAPE, pg.K_l):
                    self.action("close")
                elif k in (pg.K_RETURN, pg.K_KP_ENTER):
                    self.action("apply")
                else:
                    self.advisor.key(k)
                return
            if k in (pg.K_ESCAPE, pg.K_b):
                self.action("close")
            else:
                self.advisor.key(k)
            return
        if self.modal:
            if self.modal == "settings":
                if self._settings_modal is None:
                    self._open_settings_modal()
                if self._settings_modal is not None:
                    self._settings_modal.key(k)
                return
            if self.modal == "saves":
                if self._saves_modal is None:
                    self._open_saves_modal()
                if self._saves_modal is not None:
                    self._saves_modal.key(k)
                return
            if self.modal == "pause":
                if k == pg.K_ESCAPE:
                    self._close_pause_modal()
                elif k == pg.K_s and self.mode == "play":
                    self.action("pause_speed")
                return
            if k == pg.K_ESCAPE:
                self.action("quitmodal")
            elif self.modal == "help":
                if k == pg.K_F1:
                    self.action("quitmodal")
                elif k == pg.K_g:
                    self.action("almanac")
            elif self.modal == "stats":
                if k == pg.K_TAB:
                    self.action("quitmodal")
                elif k == pg.K_LEFT:
                    self.action("prev")
                elif k == pg.K_RIGHT:
                    self.action("next")
            return
        if self.tutorial is not None and self.tutorial.active and self.tutorial.handle_key(k, self):
            return
        if k == pg.K_F1:
            self.action("help")
            return
        if k == pg.K_g:
            self.action("almanac")
            return
        if k == pg.K_m:
            self.action("mute")
            return
        if k == pg.K_ESCAPE:
            if self.prep and self.inspected_tile is not None:
                self.inspected_tile = None
                self.audio.play("select")
            elif self.prep and self.tool is not None:
                self.tool = None
                self.audio.play("select")
            else:
                self._open_pause_modal()
            return
        if self.prep:
            if pg.K_1 <= k <= pg.K_5:
                self.action(k - pg.K_1)
            elif k == pg.K_z:
                self.action("undo")
            elif k == pg.K_y:
                self.action("redo")
            elif k == pg.K_h:
                self.action("overlay")
            elif k == pg.K_b:
                self.action("advisor")
            elif k == pg.K_l:
                self.action("blueprint")
            elif k == pg.K_r:
                self.action("routes_preview")
            elif k in (pg.K_SPACE, pg.K_RETURN, pg.K_KP_ENTER):
                self._request_start()
        elif self.mode == "play":
            if k == pg.K_SPACE:
                self.action("pause")
            elif k == pg.K_RIGHT:
                self.action("right")
            elif k == pg.K_LEFT:
                self.action("left")
            elif k in (pg.K_s, pg.K_f):
                self.action("speed")
            elif k in _SPEED_KEYS:
                self.speed = _SPEED_KEYS[k]
                self.audio.play("click")
                self.toast(f"倍速 {self._speed_text()}")
            elif k in (pg.K_RETURN, pg.K_KP_ENTER):
                self.action("skip")
        else:
            if k == pg.K_LEFT:
                self.action("prev")
            elif k == pg.K_RIGHT:
                self.action("next")
            elif k == pg.K_c:
                self.action("compare")
            elif k == pg.K_r:
                self.action("replay")
            elif k == pg.K_t:
                self.action("retry")
            elif k == pg.K_b:
                self.action("advisor")
            elif k == pg.K_TAB:
                self.action("stats")
            elif k in (pg.K_SPACE, pg.K_RETURN, pg.K_KP_ENTER) and not self.end:
                self.action("return")

    def _set_tooltip(self, text: str, anchor: tuple[int, int]) -> None:
        if text:
            self._hover_tooltip = (text, anchor)
            self._rich_tooltip = None

    def _set_rich_tooltip(
        self, title: str, lines: tuple[str, ...], anchor: tuple[int, int], accent: str = GOLD
    ) -> None:
        self._rich_tooltip = (title, lines, anchor, accent)
        self._hover_tooltip = (title, anchor)

    def btn(
        self,
        x,
        y,
        w,
        h,
        title,
        key,
        style="normal",
        n=16,
        enabled=True,
        *,
        icon=None,
        badge=None,
        badge_color=None,
        selected=False,
        tooltip="",
    ):
        """使用 9-slice 触感皮肤绘制按钮并登记可点击区域；禁用项不参与命中测试。"""
        r = pg.Rect(x, y, w, h)
        in_rect = r.collidepoint(self.mouse)
        hover = in_rect and enabled
        if enabled:
            self.buttons.append((r, key))
        draw_button(
            self.s,
            r,
            title,
            style=style,
            hover=hover,
            pressed=hover and self.mouse_down,
            enabled=enabled,
            selected=selected,
            icon=icon,
            font_size=n,
            badge=badge,
            badge_color=badge_color
            if badge_color is not None
            else (GOLD if style == "gold" else None),
        )
        if tooltip and in_rect:
            anchor_y = max(r.top, r.bottom - 10) if r.top < 64 else r.top
            self._set_tooltip(tooltip, (r.centerx, anchor_y))

    def icon_btn(
        self,
        x,
        y,
        w,
        h,
        icon,
        key,
        *,
        style="normal",
        enabled=True,
        selected=False,
        badge=None,
        icon_size=None,
        tooltip="",
    ):
        """绘制紧凑型纯图标 9-slice 按钮，悬停时展示工具提示。"""
        r = pg.Rect(x, y, w, h)
        in_rect = r.collidepoint(self.mouse)
        hover = in_rect and enabled
        if enabled:
            self.buttons.append((r, key))
        draw_icon_button(
            self.s,
            r,
            icon,
            style=style,
            hover=hover,
            pressed=hover and self.mouse_down,
            enabled=enabled,
            selected=selected,
            badge=badge,
            icon_size=icon_size,
        )
        if tooltip and in_rect:
            anchor_y = max(r.top, r.bottom - 10) if r.top < 64 else r.top
            self._set_tooltip(tooltip, (r.centerx, anchor_y))

    def header(self):
        """精炼顶栏：左标题(+档案槽)，中生命/金币/6波旗标进度，右统一地图种子与系统图标簇。"""
        s = self.s
        rect(s, "#111c28", (0, 0, W, 72))
        ln(s, EDGE, (0, 71), (W, 71))
        emblem(s, 36, 36, 24)
        txt(s, "余烬要塞", 68, 36, 21, INK, True)
        for x in (248, 420, 530, 732):
            ln(s, EDGE, (x, 18), (x, 54))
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
        hp_col = RED if hp * 3 <= HP else (GOLD if hp * 3 <= HP * 2 else TEAL)
        draw_icon(s, "heart", 264, 25, 16, hp_col)
        txt(s, f"{hp} / {HP}", 410, 25, 19, hp_col, True, "right")
        filled_pips = round(15 * max(0, hp) / max(1, HP))
        for i in range(15):
            rect(s, hp_col if i < filled_pips else EDGE, (256 + i * 10, 47, 8, 6), 2)
        gem(s, 444, 36)
        txt(s, self.cash if self.prep else self.battle.cash, 518, 36, 22, GOLD, True, "right")

        # PvZ 风格 6 波旗标里程碑进度条
        total_waves = len(self.spec.budget)
        cur_w = self.w
        mod = self.current_modifier
        draw_icon(s, "flag", 548, 22, 14, GOLD)
        txt(s, f"第 {cur_w + 1}/{total_waves} 波", 562, 22, 14, INK, True)
        if not mod.is_none:
            mod_col = TEAL if mod.is_positive else GOLD
            txt(s, mod.name, 722, 22, 12, mod_col, True, "right", maxw=86)
        milestones = []
        span = max(1, total_waves - 1)
        for idx in range(total_waves):
            m_ratio = idx / span
            if idx < len(self.history):
                m_col = TEAL
            elif idx == cur_w:
                m_col = GOLD
            elif idx == 2:
                m_col = VIOLET
            elif idx == total_waves - 1:
                m_col = ORANGE
            else:
                m_col = MUTED
            milestones.append((m_ratio, m_col))
        prog_ratio = cur_w / span if total_waves > 1 else 1.0
        wave_bar = pg.Rect(540, 44, 182, 10)
        draw_progress_bar(
            s,
            wave_bar,
            prog_ratio,
            fill_color=TEAL,
            milestones=milestones,
            current_idx=cur_w,
        )
        wave_hit = pg.Rect(536, 10, 192, 52)
        if wave_hit.collidepoint(self.mouse) and not self.modal and not self.advisor:
            budget_now = mod.effective_budget(cur_w, self.spec.budget)
            w_lines = [
                f"当前攻城预算：{budget_now}  ·  每波收入 +{self.spec.income} 金",
                "里程碑：W3 幽影解锁（紫标） · W6 最终波（橙标）",
            ]
            if not mod.is_none:
                w_lines.append(f"本波词条：{mod.name}（{mod.summary_for(self.spec)}）")
            self._set_rich_tooltip(
                f"波次进度 · 第 {cur_w + 1} / {total_waves} 波",
                tuple(w_lines),
                (wave_hit.centerx, wave_hit.bottom + 4),
                GOLD,
            )

        # 右侧统一收口（与侧栏 744..1176 齐平）：静音 + 完整地图/种子按钮 + 5枚对称系统图标
        self.icon_btn(
            744,
            16,
            40,
            40,
            "audio_off" if self.audio.muted else "audio_on",
            "mute",
            style="gold" if self.audio.muted else "normal",
            icon_size=19,
            tooltip="音效已静音 · 点击开启 [M]" if self.audio.muted else "静音 [M]",
        )
        short_map = "灰壁" if self.spec.key == CLASSIC_SPEC.key else "中庭"
        mode_title = f"{short_map}·经典" if self.classic else f"{short_map} #{self.seed}"
        self.btn(
            792,
            16,
            144,
            40,
            mode_title,
            "mode_switch",
            "normal" if self.classic else "gold",
            n=13,
            icon="map",
            tooltip="切换随机/经典地形或配置新局重开",
        )
        self.icon_btn(
            944,
            16,
            40,
            40,
            "book",
            "almanac",
            enabled=not self.pending,
            icon_size=19,
            tooltip="动态图鉴 [G]",
        )
        self.icon_btn(
            992,
            16,
            40,
            40,
            "save",
            "saves",
            enabled=not self.pending,
            icon_size=19,
            tooltip="存档与读档",
        )
        self.icon_btn(
            1040,
            16,
            40,
            40,
            "settings",
            "settings",
            enabled=not self.pending,
            icon_size=19,
            tooltip="系统设置",
        )
        self.icon_btn(
            1088,
            16,
            40,
            40,
            "help",
            "help",
            enabled=not self.pending,
            icon_size=19,
            tooltip="玩法速查 [F1]",
        )
        if self.has_title:
            self.icon_btn(
                1136,
                16,
                40,
                40,
                "home",
                "title",
                enabled=not self.pending,
                icon_size=19,
                tooltip="返回主界面（自动暂存）",
            )
        else:
            self.icon_btn(
                1136,
                16,
                40,
                40,
                "pause",
                "open_pause",
                enabled=not self.pending,
                icon_size=19,
                tooltip="系统菜单 [Esc]",
            )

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
            if self.settings.high_contrast:
                pg.draw.lines(s, "#ffffff", False, points, max(7, round(9 * m.scale)))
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
            if any(
                waiting and normalize_order(b.decision.team[i]).gate
                for i, _, _, waiting in occupants
            ):
                parts.append("[等待火力间隙]")
            elif any(w_flag for _, _, _, w_flag in occupants):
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
        if self.settings.show_coords:
            ruler_size = 11 if spec.size <= 16 else 10
            hover_valid = p in self.terrain.ground | self.terrain.rocks and not self.modal
            for idx in range(spec.size):
                col_x = m.x + half + m.cell * idx
                row_y = m.y + half + m.cell * idx
                col_hi = hover_valid and p[0] == idx
                row_hi = hover_valid and p[1] == idx
                rect(
                    s,
                    "#1d3848" if col_hi else "#142230",
                    (col_x - 10, m.y - 19, 20, 15),
                    4,
                )
                txt(
                    s,
                    idx,
                    col_x,
                    m.y - 11,
                    ruler_size,
                    GOLD if col_hi else TEAL,
                    True,
                    "center",
                )
                rect(
                    s,
                    "#1d3848" if row_hi else "#142230",
                    (m.x - 31, row_y - 8, 22, 16),
                    4,
                )
                txt(
                    s,
                    idx,
                    m.x - 20,
                    row_y,
                    ruler_size + 1,
                    GOLD if row_hi else TEAL,
                    True,
                    "center",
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
                shadow_weak = defense.shadow_weakest_gate
                ground_paths = {route.path for route in defense.safest_routes}
                if shadow_weak is not None and shadow_weak.path not in ground_paths:
                    dashed_route(s, shadow_weak.path, VIOLET, True, m)
            for i, g in enumerate(spec.gates):
                portal(s, *center(g, m), i, direction=gate_direction(g, spec), r=icon_r)
            core(s, *center(spec.core, m), r=icon_r)
        if self.mode == "report" and not self.advisor:
            d = self.battle.decision
            self.routes(d.rival if self.alternate else d.team, CYAN if self.alternate else ORANGE)
        # 若有就地检视中的已建塔，始终显示其实际射程覆盖与高亮边框
        if (
            self.prep
            and not self.modal
            and not self.advisor
            and self.inspected_tile is not None
            and self.inspected_tile in board
        ):
            ip = self.inspected_tile
            ik = board[ip]
            if ik < 3:
                ir = mod.effective_radius(TOWERS[ik].radius)
                icover = pg.Surface((tile_size, tile_size), pg.SRCALPHA)
                rect(
                    icover,
                    (*pg.Color(COLORS[ik])[:3], 44),
                    (0, 0, tile_size, tile_size),
                    tile_rad,
                )
                for q in self.terrain.ground:
                    if dist(ip, q) <= ir:
                        u, v = center(q, m)
                        s.blit(icover, (u - half + 1, v - half + 1))
            ia, ib = center(ip, m)
            rect(s, GOLD, (ia - half, ib - half, m.cell + 1, m.cell + 1), tile_rad + 2, 2)
        near_tile_tag: tuple[int, int, str, str] | None = None
        if p in self.terrain.ground | self.terrain.rocks and not self.modal:
            a, b = center(p, m)
            enemy_tip = self._hover_enemy_tip(p) if not self.advisor else ""
            is_sell_mode = self.prep and self.tool == 4
            k = board.get(
                p, self.tool if (self.prep and self.tool is not None and self.tool < 4) else None
            )
            hover_err = ""
            if self.prep and not is_sell_mode and p not in board and k is not None:
                hover_err = self._hover_build_error(p, k)
            valid = (
                self.prep
                and not is_sell_mode
                and p not in board
                and k is not None
                and hover_err == ""
            )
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
                refund = price_ * 3 // 5
                tip = f"{name}    出售 +{refund} 金" if self.prep else name
                if is_sell_mode:
                    sell_tint = pg.Surface((tile_size, tile_size), pg.SRCALPHA)
                    rect(
                        sell_tint, (*pg.Color(RED)[:3], 68), (0, 0, tile_size, tile_size), tile_rad
                    )
                    s.blit(sell_tint, (a - half + 1, b - half + 1))
                    near_tile_tag = (a, b - half - 14, f"出售 +{refund}金", GOLD)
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
                    if k == 0:
                        tip += f"    锁影 +{MG_SHADOW_BONUS}"
                    elif k == 1:
                        tip += f"    破甲（锁最近目标 +{SNIPER_HEAVY_BONUS}）"
                    elif k == 2:
                        tip += (
                            f"    {MORTAR_SPLASH_RADIUS}格{round(MORTAR_SPLASH_RATIO * 100)}%溅射"
                        )
                else:
                    tip += "    可贴塔导流（幽影可穿行）"
                if p in jammed:
                    tip += "    [电磁干扰]"
                if enemy_tip:
                    tip += f"  |  {enemy_tip}"
            elif is_sell_mode:
                tip = "出售模式：点击已有建筑返还 60% 金币（右键取消）"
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
                tip = f"炉心护域（{spec.core_buffer} 格）    禁建防塔与路障"
                if self.prep and k is not None:
                    near_tile_tag = (a, b - half - 14, "护域禁建", RED)
            elif p in self.terrain.rocks:
                tip = "岩石    阻挡通行，不阻挡射击"
            elif self.prep and k is not None and k < 4:
                if hover_err:
                    bad_tint = pg.Surface((tile_size, tile_size), pg.SRCALPHA)
                    rect(bad_tint, (*pg.Color(RED)[:3], 54), (0, 0, tile_size, tile_size), tile_rad)
                    s.blit(bad_tint, (a - half + 1, b - half + 1))
                    tip = f"{TOWERS[k].name}    {hover_err}"
                    near_tile_tag = (a, b - half - 14, _short_error_tag(hover_err), RED)
                elif defense is not None:
                    cur_risk = defense.risk.get(p, 0.0)
                    cur_cov = defense.coverage.get(p, 0)
                    preview = self.placement_preview(p, k)
                    if preview is None:
                        tip = f"{TOWERS[k].name}    此处无法建造"
                        near_tile_tag = (a, b - half - 14, "不可建", RED)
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
                    tip = f"{TOWERS[k].name}    -{TOWERS[k].cost} 金    左键放置    右键取消"
                    tower(s, a, b, k, max(10, round(15 * m.scale)))
            elif defense is not None and p in defense.risk:
                cur_risk = defense.risk[p]
                cur_cov = defense.coverage[p]
                tip = (
                    f"火力覆盖 {cur_risk:.1f}/拍（{cur_cov} 塔覆盖）"
                    if cur_cov > 0
                    else "火力盲区（0 塔覆盖）"
                )
            if is_sell_mode:
                outline = ORANGE if p in board else MUTED
                outline_w = 2 if p in board else 1
            else:
                outline = (
                    CYAN
                    if (enemy_tip and p not in board)
                    else (
                        TEAL
                        if (valid or p in board or (not self.prep and p in self.terrain.buildable))
                        else (
                            MUTED
                            if (self.prep and k is None and p in self.terrain.buildable)
                            else RED
                        )
                    )
                )
                outline_w = 2
            rect(
                s,
                outline,
                (a - half + 1, b - half + 1, tile_size, tile_size),
                tile_rad + 1,
                outline_w,
            )
        # 实时绘制炉心动态脉动状态（随当前生命比例从青色过渡至金黄/猩红告警）
        live_hp = self.hp
        if self.mode == "play" and self.history:
            frames_now = self.battle.result.frames
            t_now = min(len(frames_now) - 1, int(self.frame))
            live_hp = self.battle.hp - (
                frames_now[t_now].damage
                if self.frame - t_now > 0.91
                else (frames_now[t_now - 1].damage if t_now else 0)
            )
        elif not self.prep and self.history:
            live_hp = self.battle.hp - self.battle.result.damage
        core(
            s,
            *center(spec.core, m),
            r=icon_r,
            hp_ratio=max(0.0, min(1.0, live_hp / max(1, HP))),
            pulse=self._anim_phase,
        )
        for q, k in board.items():
            cx, cy = center(q, m)
            if self.mode == "play":
                ox, oy = self.vfx.tower_offset(q)
                tower(
                    s,
                    cx + ox,
                    cy + oy,
                    k,
                    icon_r,
                    aim_angle=self.vfx.tower_aim(q),
                    recoil=self.vfx.tower_recoil(q),
                    flash=self.vfx.tower_flash(q),
                )
            else:
                tower(s, cx, cy, k, icon_r)
            if self.settings.high_contrast:
                rect(
                    s,
                    "#ffffff",
                    (cx - half + 1, cy - half + 1, tile_size, tile_size),
                    tile_rad + 1,
                    2,
                )
            if q in jammed:
                jammed_badge(s, cx, cy, scale=m.scale)
        if near_tile_tag is not None and not self.advisor:
            tx_c, ty_c, tag_txt, tag_col = near_tile_tag
            tw = max(64, len(tag_txt) * 12 + 16)
            trect = pg.Rect(0, 0, tw, 22)
            trect.center = (
                max(m.x + tw // 2, min(m.x + m.cell * spec.size - tw // 2, tx_c)),
                max(m.y + 12, ty_c),
            )
            rect(s, "#101b27", trect, 6)
            rect(s, tag_col, trect, 6, 1)
            txt(s, tag_txt, *trect.center, 11, tag_col, True, "center", tw - 8)
        if self.advisor:
            return
        if self.mode == "play":
            self.animate()
        # 绘制柔和的单圈建塔/出售涟漪与短时浮字（-50金 / +30金）
        for px, py, pcol, page, pdur in self._pulses:
            prog = ease_out_cubic(page / max(1e-6, pdur))
            rad = max(8, round((12 + 20 * prog) * m.scale))
            alpha_p = max(0, min(255, int(190 * (1.0 - prog))))
            ring_s = pg.Surface((rad * 2 + 6, rad * 2 + 6), pg.SRCALPHA)
            pg.draw.circle(ring_s, (*pg.Color(pcol)[:3], alpha_p), (rad + 3, rad + 3), rad, 2)
            s.blit(ring_s, (round(px) - rad - 3, round(py) - rad - 3))
        if self.tutorial is not None and self.tutorial.active:
            return
        if tip:
            txt(s, f"({p[0]}, {p[1]})", 30, 784, 15, TEAL, True)
            txt(s, tip, 114, 784, 15, INK, False, "left", 594)
        elif defense is not None:
            for x, level, label_text in [
                (34, 0, "盲区"),
                (94, 1, "低"),
                (136, 2, "中"),
                (178, 3, "高"),
                (220, 4, "集火"),
            ]:
                dot(s, HEAT_COLORS[level], (x, 784), 5)
                txt(s, label_text, x + 10, 784, 13, MUTED)
            weak = defense.weakest_gate
            ratio = round(defense.coverage_ratio * 100)
            summary = f"覆盖 {ratio}%"
            if weak is not None:
                summary += f"  ·  弱口 {weak.gate_name}({weak.exposure:.0f})"
            txt(
                s,
                summary,
                708,
                784,
                14,
                GOLD if self.overlay_mode == 2 else TEAL,
                True,
                "right",
                400,
            )
        else:
            for x, c, m_text in [
                (36, ORANGE, "入口"),
                (108, TEAL, "炉心"),
                (180, GOLD, "护域"),
                (252, "#8596a6", "岩石"),
            ]:
                dot(s, c, (x, 784), 5)
                txt(s, m_text, x + 11, 784, 14, MUTED)
            if self.prep and self.tool is None:
                txt(
                    s,
                    "点已建塔检视 · 右键快捷出售",
                    708,
                    784,
                    13,
                    MUTED,
                    False,
                    "right",
                    320,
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

        # 显示本帧结算后的装填状态，暂停或拖动进度条时也能直接读取。
        jammed = self._play_field.jammed_towers if self._play_field else ()
        watched = {
            pos
            for uid, _ in frame.signals
            for pos in normalize_order(b.decision.team[uid]).gate.towers
        }
        for pos, remaining, ammo in frame.reloads:
            x, y = center(pos, m)
            kind = b.board[pos]
            if pos in watched:
                pg.draw.circle(s, GOLD, (x, y), m.half, 2)
            width = m.cell - 8
            by = y + m.half - 5
            rect(s, "#071522", (x - width // 2 - 1, by - 1, width + 2, 6), 3)
            if ammo >= 0 and ammo:
                for n in range(MG_MAGAZINE):
                    dot(s, CYAN if n < ammo else EDGE, (x + (n - 1) * 7, by + 2), 2)
            else:
                period = (MG_RELOAD if kind == 0 else TOWERS[kind].interval) + int(pos in jammed)
                filled = max(1, round(width * (1 - max(0, remaining - 1) / period)))
                rect(s, CYAN if remaining <= 1 else ORANGE, (x - width // 2, by, filled, 4), 2)
        for gate in pending_gates:
            gx, gy = center(gate, m)
            pending_delays = [
                order.delay - t
                for raw in b.decision.team
                for order in (normalize_order(raw),)
                if order.path and order.path[0] == gate and order.delay > t
            ]
            ticks_left = min(pending_delays) if pending_delays else None
            pending_badge(
                s,
                gx,
                gy,
                scale=scale,
                phase=self._anim_phase,
                ticks_left=ticks_left,
                count=len(pending_delays),
            )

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

        # Into the Breach 风格前瞻战术箭头：预告绕火、穿障、集结冲锋与压核敌军的下 2 步走向
        intent_candidates: list[tuple[int, tuple[tuple[int, int], ...], str, bool]] = []
        seen_intent: set[tuple[tuple[int, int], ...]] = set()
        for i, k, p, _ in before:
            path = b.decision.team[i][1]
            j = before_steps.get(i, path.index(p))
            if j + 1 >= len(path):
                continue
            seg = path[j : min(len(path), j + 3)]
            if len(seg) < 2:
                continue
            left_steps = len(path) - 1 - j
            det_step = self._detour_steps.get(i)
            if k == 2 and any(b.board.get(cell_n) == 3 for cell_n in seg[1:]):
                intent_candidates.append((0, seg, VIOLET, True))
            elif det_step is not None and det_step - 1 <= j <= det_step + 2:
                intent_candidates.append((1, seg, CYAN, True))
            elif left_steps <= 4:
                intent_candidates.append((2, seg, RED if left_steps <= 2 else ORANGE, True))
            elif i in waiting_ids:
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
        positions = {i: center(p, m) for i, k, p, hp in before}
        self.vfx.draw_under_units(s)
        hit_ids_now = {i for _, i, _, _ in shots}
        mortar_blasted = set()
        for pos, i, hit, dead in shots:
            x, y = positions[i]
            # 若玩家手动步进/拖动时间轴停在某拍（未走 update 触发粒子），仍保留清晰即刻弹道与爆破环
            if f < 0.39 and not self.vfx.beams:
                c = COLORS[b.board[pos]]
                ln(s, c, center(pos, m), (x, y), max(2, round(4 * scale)))
                ln(s, INK, center(pos, m), (x, y), 1)
                glow(s, x, y, max(14, round(22 * scale)), c, 175)
            if b.board[pos] == 2 and pos not in mortar_blasted:
                mortar_blasted.add(pos)
                blast_ring(s, x, y, f, scale=scale)
            if dead and f < 0.72 and not self.vfx.sparks:
                dot(s, GOLD, (x, y), max(3, int((5 + 19 * f) * scale)), 2)
                for n in range(6):
                    dot(
                        s,
                        ORANGE,
                        (x + math.cos(n) * f * 35 * scale, y + math.sin(n) * f * 35 * scale),
                        2,
                    )
        # 全拍丝滑连续冲锋 + 保卫萝卜式路径纵队拉丝排布 + 重甲领衔蜂群 + 2.5D 脚底 Y 排序
        enemy_r = max(11, round(17 * scale))
        horde_sprites, horde_overflows, waiting_centers = layout_horde_frame(
            before,
            after,
            events,
            waiting_ids,
            before_steps,
            b.decision.team,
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
        live_positions: dict[int, tuple[int, int]] = {}
        for sp in horde_sprites:
            hx, hy = hit_offset_fn(sp.uid) if callable(hit_offset_fn) else (0, 0)
            rx = round(sp.x + hx)
            ry = round(sp.y + hy)
            live_positions[sp.uid] = (rx, ry - round(sp.hop))
            if self.settings.high_contrast:
                dot(s, "#ffffff", (rx, ry - round(sp.hop)), sp.radius + 1, 2)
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
                rect(s, "#0a121b", (rx - sp.bar_w // 2, by, sp.bar_w, bar_h), 1)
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
            rect(s, "#0e1724", ov_r, 6)
            rect(s, ENEMY[ov.kind], ov_r, 6, 1)
            txt(s, ov_txt, *ov_r.center, ov_sz, INK, True, "center")

        self.vfx.draw_over_units(s)
        # 直接读取帧内命令，拖动回放时不依赖粒子系统的时钟。
        for uid, reason in frame.signals:
            if uid not in live_positions:
                continue
            tx, ty = live_positions[uid]
            tx = max(m.x + 48, min(tx, m.x + m.cell * self.spec.size - 48))
            ty = max(m.y + 12, ty - enemy_r - 20)
            color = GOLD if uid in frame.waiting else CYAN
            rect(s, "#0a1725", (tx - 46, ty - 10, 92, 20), 6)
            txt(s, reason, tx, ty, 13, color, True, "center")
            break
        if self.settings.show_damage_numbers and f < 0.72:
            hit_counts: dict[tuple[int, int], int] = {}
            fan_x = (0, -16, 16, -26, 26)
            dmg_size = max(12, round(14 * scale))
            for _, i, hit, dead in shots:
                x, y = live_positions.get(i, positions[i])
                cell_key = (round(x), round(y))
                idx = hit_counts.get(cell_key, 0)
                hit_counts[cell_key] = idx + 1
                off_x = round(fan_x[idx % len(fan_x)] * scale)
                rise = round((25 + 22 * f + (idx // 2) * 14) * scale)
                dx_pos = x + off_x
                dy = max(m.y + 8, y - rise)
                sz = dmg_size + (2 if dead else 0)
                txt(s, f"-{hit}", dx_pos + 1, dy + 1, sz, "#091018", True, "center")
                txt(s, f"-{hit}", dx_pos, dy, sz, GOLD if dead else INK, True, "center")
        if events and f > 0.74:
            x, y = center(self.spec.core, m)
            glow(s, x, y, max(36, round(54 * scale)), RED, 220)
            if not self.vfx.popups:
                txt(s, "-" + str(sum(v for _, v in events)), x - 5, y - 30, 21, RED, True, "right")
        # 全程常驻棋盘顶边战术胶囊：Citadel 等含北门地图靠左上空位避让北门图标
        intent_tags = self._wave_smart_tags or tuple(tactics_tags(b.decision.team, self.spec))
        if intent_tags:
            alpha = 232 if self.frame < 8.0 else 192
            msg = "AI 战术：" + " · ".join(intent_tags)
            tw = label(msg, 12, GOLD, True).get_width()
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
            pill_y = 164 if self._banner is not None else max(112, m.y + 6)
            pill = pg.Surface((pill_w, pill_h), pg.SRCALPHA)
            pg.draw.rect(pill, (12, 22, 34, alpha), (0, 0, pill_w, pill_h), border_radius=13)
            pg.draw.rect(
                pill,
                (*pg.Color(CYAN)[:3], alpha),
                (0, 0, pill_w, pill_h),
                1,
                border_radius=13,
            )
            s.blit(pill, (pill_x, pill_y))
            txt(
                s,
                msg,
                pill_x + pill_w // 2,
                pill_y + pill_h // 2,
                12,
                GOLD,
                True,
                "center",
                pill_w - 18,
            )

    def prep_panel(self):
        """PvZ 风格种子卡布防栏 + 紧凑图标工具条 + 极简敌情卡片。"""
        s = self.s
        draw_panel(s, (744, 86, 432, 424), style="panel", accent=TEAL)
        overlay_label, overlay_style = (
            ("态势", "normal"),
            ("热力", "selected"),
            ("热力+路", "gold"),
        )[self.overlay_mode]
        self.btn(
            762,
            100,
            126,
            36,
            "参谋",
            "advisor",
            "gold",
            14,
            enabled=not self.pending,
            icon="advisor",
            badge="B",
            tooltip="布防参谋：推荐最佳塔位与双塔组合 [B]",
        )
        self.btn(
            896,
            100,
            128,
            36,
            overlay_label,
            "overlay",
            overlay_style,
            14,
            icon="heatmap",
            badge="H",
            tooltip="切换火力热力图与避火路线 [H]",
        )
        self.btn(
            1032,
            100,
            126,
            36,
            "蓝图",
            "blueprint",
            "normal",
            14,
            enabled=not self.pending,
            icon="blueprint",
            badge="L",
            tooltip="防线蓝图：内置预设与一键套用 [L]",
        )
        barricades_used = sum(1 for kind in self.board.values() if kind == 3)
        mod = self.current_modifier
        spec = self.spec
        for k, (name, cost, r, hit, delay) in enumerate(TOWERS):
            y = 148 + k * 72
            box = pg.Rect(762, y, 396, 64)
            self.buttons.append((box, k))
            active = k == self.tool
            hover = box.collidepoint(self.mouse)
            c = COLORS[k]
            barricade_full = k == 3 and barricades_used >= spec.max_barricades
            can_buy = self.cash >= cost and not barricade_full
            draw_panel(
                s,
                box,
                style="card",
                border_color=(
                    (c if can_buy else RED)
                    if active
                    else ("#4a6880" if (hover and can_buy) else EDGE)
                ),
                radius=11,
            )
            if active:
                rect(s, c if can_buy else RED, (box.x + 2, box.y + 8, 4, box.height - 16), 2)
                rect(s, c if can_buy else RED, box, 11, 2)
            # 键位小胶囊 + 防塔图标
            rect(s, "#121f2d", (774, y + 8, 22, 18), 5)
            txt(
                s,
                k + 1,
                785,
                y + 17,
                11,
                (c if can_buy else RED) if active else MUTED,
                True,
                "center",
            )
            tower(s, 816, y + 32, k, 23)
            if not can_buy:
                veil = pg.Surface((box.width - 4, box.height - 4), pg.SRCALPHA)
                rect(veil, (9, 15, 24, 132), (0, 0, box.width - 4, box.height - 4), 10)
                s.blit(veil, (box.x + 2, box.y + 2))
            name_col = (c if active else INK) if can_buy else MUTED
            txt(s, name, 852, y + 21, 17, name_col, True)
            eff_r = mod.effective_radius(r)
            if k == 3:
                chip = f"限 {barricades_used}/{spec.max_barricades}"
                rich_lines = (
                    f"费用：{cost} 金 · 上限 {barricades_used}/{spec.max_barricades}",
                    _TOWER_ROLES[k],
                    "限制：可贴塔，但幽影可直接穿行",
                )
            else:
                cadence = "/拍" if delay == 1 else f"/{delay}拍"
                chip = _TOWER_CHIPS[k].format(r=eff_r, hit=hit, cadence=cadence)
                dps = hit / delay
                dps_str = f"{int(dps)}" if dps.is_integer() else f"{dps:.1f}"
                stat_line = f"射程 {eff_r} · 伤 {hit} · 每{delay}拍 ({dps_str}/拍)"
                lines_list = [stat_line]
                if k == 0:
                    lines_list.append(f"特性：高频锁影，对幽影 +{MG_SHADOW_BONUS} 伤")
                elif k == 1:
                    lines_list.append(f"特性：锁最近目标，破甲 +{SNIPER_HEAVY_BONUS} 伤")
                elif k == 2:
                    lines_list.append(
                        f"特性：{MORTAR_SPLASH_RADIUS}格 {round(MORTAR_SPLASH_RATIO * 100)}% 范围轰炸"
                    )
                lines_list.append(_TOWER_ROLES[k])
                lines_list.append("规则：攻击塔 8 邻禁贴，不可封路")
                rich_lines = tuple(lines_list)
            txt(s, chip, 852, y + 45, 13, MUTED, maxw=194)
            if not can_buy:
                lack_text = "已满" if barricade_full else f"差{cost - self.cash}金"
                lack_rect = pg.Rect(1024, y + 38, 52, 18)
                rect(s, "#2a161d", lack_rect, 5)
                rect(s, RED, lack_rect, 5, 1)
                txt(s, lack_text, *lack_rect.center, 11, RED, True, "center")
            gem(s, 1094, y + 32)
            txt(s, cost, 1144, y + 32, 19, GOLD if can_buy else RED, True, "right")
            if hover:
                self._set_rich_tooltip(
                    f"{name} [{k + 1}]  ·  {cost} 金",
                    rich_lines,
                    (box.centerx, box.top),
                    c if can_buy else RED,
                )

        # 清晰分组的布防战术条（出售铲子 [5] / 撤销 [Z] / 重做 / 清空 / 往期战报）
        self.btn(
            762,
            448,
            118,
            44,
            "出售",
            4,
            "danger" if self.tool == 4 else "normal",
            14,
            icon="shovel",
            badge="5",
            selected=(self.tool == 4),
            tooltip="出售建筑 [5] · 返还 60% 金币（空闲右键也可快捷出售）",
        )
        self.btn(
            886,
            448,
            114,
            44,
            "撤销",
            "undo",
            n=14,
            enabled=bool(self.undo),
            icon="undo",
            badge="Z",
            tooltip="撤销上一步 [Z]",
        )
        self.icon_btn(
            1006,
            448,
            46,
            44,
            "redo",
            "redo",
            enabled=bool(self.redo),
            icon_size=19,
            tooltip="重做 [Y]",
        )
        self.icon_btn(
            1058,
            448,
            46,
            44,
            "clear",
            "clear_wave",
            enabled=bool(self.undo),
            icon_size=19,
            tooltip="清空本波建造（Z 可撤销）",
        )
        self.icon_btn(
            1110,
            448,
            48,
            44,
            "stats",
            "history",
            enabled=bool(self.history),
            icon_size=19,
            tooltip="查看往期波次战报",
        )

        # 精简敌情卡
        draw_panel(s, (744, 524, 432, 178), style="panel", accent=ORANGE)
        draw_icon(s, "sword", 772, 550, 18, ORANGE)
        txt(s, "敌情", 788, 550, 18, INK, True)
        diff_profile = get_difficulty_profile(self.difficulty)
        badge_x = 838
        if self.difficulty != DEFAULT_DIFFICULTY:
            badge_r = draw_badge(
                s,
                badge_x,
                539,
                diff_profile.short_label,
                color=_DIFF_ACCENT_COLORS[diff_profile.accent],
                font_size=12,
                height=22,
            )
            badge_x = badge_r.right + 6
        if self.ai_mode != diff_profile.ai_mode:
            draw_badge(
                s,
                badge_x,
                539,
                f"AI:{AI_MODE_LABELS[self.ai_mode][:2]}",
                color=ORANGE if self.ai_mode == "basic" else CYAN,
                font_size=12,
                height=22,
            )
        budget_now = mod.effective_budget(self.w, spec.budget)
        txt(
            s,
            f"共用预算 {budget_now}",
            1156,
            550,
            16,
            GOLD if budget_now > spec.budget[self.w] else ORANGE,
            True,
            "right",
        )
        mod_bg = "#173234" if mod.is_positive else ("#261c36" if not mod.is_none else "#1a2736")
        mod_edge = TEAL if mod.is_positive else (VIOLET if not mod.is_none else EDGE)
        mod_col = TEAL if mod.is_positive else (GOLD if not mod.is_none else MUTED)
        mod_rect = pg.Rect(762, 572, 396, 26)
        rect(s, mod_bg, mod_rect, 7)
        rect(s, mod_edge, mod_rect, 7, 1)
        mod_text = (
            f"{mod.name} · {mod.summary_for(spec)}"
            if not mod.is_none
            else ("经典固定地形" if self.classic else "常规攻势")
        )
        txt(s, mod_text, 774, 585, 13, mod_col, not mod.is_none, maxw=372)
        limits = inventory(self.w, budget_now, mod)
        for i, (name, ucost, uhp, damage) in enumerate(UNITS):
            cx = 762 + i * 135
            card = pg.Rect(cx, 610, 126, 76)
            locked = i == 2 and self.w < 2
            hov_enemy = card.collidepoint(self.mouse) and not self.modal and not self.advisor
            if not self.pending:
                self.buttons.append((card, f"almanac_enemy:{i}"))
            rect(s, "#1c2d3e" if hov_enemy else ("#152231" if not locked else "#111a26"), card, 9)
            rect(s, ENEMY[i] if hov_enemy else EDGE, card, 9, 1)
            enemy(s, cx + 26, 634, i, 14)
            txt(s, name, cx + 48, 634, 15, MUTED if locked else INK, True)
            sub = "W3 解锁" if locked else f"最多 {limits[i]} 名 · -{damage} 血"
            txt(s, sub, cx + 63, 667, 13, MUTED, False, "center", 114)
            if hov_enemy:
                eff_hp = mod.unit_health(i)
                eff_cost = mod.unit_cost(i)
                self._set_rich_tooltip(
                    f"{name}  ·  预算 {eff_cost}  ·  {eff_hp} 血",
                    (
                        f"突破炉心伤害：-{damage} 生命",
                        _ENEMY_ROLES[i],
                        "点击直达动态图鉴查看演示",
                    ),
                    (card.centerx, card.top),
                    ENEMY[i],
                )
        self.btn(
            744,
            716,
            432,
            68,
            "智能体推演中…" if self.pending else f"开始第 {self.w + 1} 波",
            "start",
            "main",
            21,
            icon="play",
            badge="空格" if not self.pending else None,
        )

    def action_panel(self):
        """播放时展示精简时间轴与图标控制栏，结束后展示实战/备选对照及重试入口。"""
        s = self.s
        b = self.battle
        d = b.decision
        analytics = build_wave_analytics(self.history, self.index)
        play = self.mode == "play"
        last = self.end and self.index == len(self.history) - 1
        win = last and self.hp > 0
        title = "交战中" if play else ("守城成功" if win else "炉心失守") if last else "波次战报"
        accent = TEAL if win else (RED if last and not play else (GOLD if play else CYAN))
        draw_panel(s, (744, 86, 432, 616), style="panel", accent=accent)
        txt(s, title, 765, 122, 24, TEAL if win else RED if last and not play else INK, True)
        if play:
            txt(
                s,
                f"{self._speed_text()} · " + ("已暂停" if self.paused else "播放中"),
                1154,
                122,
                15,
                GOLD,
                True,
                "right",
            )
        else:
            self.timeline_rect = None
            self.icon_btn(
                908,
                104,
                44,
                36,
                "stats",
                "stats",
                icon_size=18,
                tooltip="单塔输出与整局统计 [Tab]",
            )
            self.btn(
                960,
                104,
                94,
                36,
                "上波",
                "prev",
                n=14,
                icon="arrow_left",
                enabled=self.index > 0,
            )
            self.btn(
                1062,
                104,
                94,
                36,
                "下波",
                "next",
                n=14,
                icon="arrow_right",
                enabled=self.index < len(self.history) - 1,
            )
        mod = get_modifier(b.modifier)
        spec = self.spec
        ln(s, EDGE, (764, 154), (1156, 154))
        txt(s, "攻城编队", 766, 180, 15, MUTED, True)
        txt(
            s,
            f"{price(d.team, mod)} / {mod.effective_budget(self.index, spec.budget)}",
            1154,
            180,
            16,
            GOLD,
            True,
            "right",
        )
        txt(s, describe(d.team), 766, 214, 20, ORANGE, True, maxw=384)
        gate_line = gates(d.team, spec) + (f"  ·  {mod.name}" if not mod.is_none else "")
        txt(s, gate_line, 766, 248, 15, INK, False, "left", 388)
        if play:
            tick = int(self.frame)
            frames = b.result.frames
            bar_x, bar_y, bar_w, bar_h = 766, 326, 388, 10
            self.timeline_rect = pg.Rect(bar_x, bar_y - 12, bar_w, 34)
            hover_bar = not self.modal and self.timeline_rect.collidepoint(self.mouse)
            txt(s, f"第 {tick} 拍", 766, 296, 18, INK, True)
            if hover_bar and frames:
                preview_tick = seek_tick_from_x(self.mouse[0], bar_x, bar_w, len(frames))
                txt(s, f"跳转第 {preview_tick} 拍", 1154, 296, 14, CYAN, True, "right")
            else:
                txt(s, f"{tick + 1} / {len(frames)}", 1154, 296, 15, MUTED, False, "right")
            rect(s, EDGE, (bar_x, bar_y, bar_w, bar_h), 5)
            fill_w = max(4, round(bar_w * self.frame / len(frames))) if frames else 0
            rect(s, TEAL, (bar_x, bar_y, min(bar_w, fill_w), bar_h), 5)
            span = max(1, len(frames) - 1)
            for marker in analytics.timeline_markers:
                mx = bar_x + round(bar_w * marker.tick / span)
                marker_color = RED if marker.leak_damage > 0 else CYAN
                dot(s, marker_color, (mx, bar_y + bar_h // 2), 4 if marker.leak_damage else 3)
            thumb_x = bar_x + round(bar_w * min(tick, span) / span)
            dot(s, "#0c141e", (thumb_x, bar_y + bar_h // 2), 7)
            dot(s, INK, (thumb_x, bar_y + bar_h // 2), 5)
            dot(s, CYAN, (771, 352), 3)
            txt(s, "击杀", 780, 352, 12, MUTED)
            dot(s, RED, (824, 352), 3)
            txt(s, "突破", 833, 352, 12, MUTED)
            text = []
            for pos, i, hit, dead in frames[tick].shots:
                text.append(
                    f"{TOWERS[b.board[pos]].name} {pos} → {UNITS[d.team[i][0]].name}  -{hit}"
                    + (" 击杀" if dead else "")
                )
            for i, value in frames[tick].events:
                text.insert(0, f"{UNITS[d.team[i][0]].name}突破  炉心 -{value}")
            idle_msg = (
                "射程外集结中…"
                if frames[tick].waiting
                else (
                    "分批入场中…"
                    if frames[tick].pending_gates and not frames[tick].before
                    else "敌军行进中…"
                )
            )
            if frames[tick].signals:
                idle_msg = frames[tick].signals[0][1]
            # AI 战术实况微卡片（实时播报智能体绕火/集结/错峰/穿障/护航/压核动态）
            tac_card = pg.Rect(764, 368, 392, 68)
            draw_panel(s, tac_card, style="card", border_color="#29485c", radius=9)
            rect(s, CYAN, (tac_card.x + 2, tac_card.y + 8, 3, tac_card.height - 16), 2)
            dot(s, CYAN, (tac_card.x + 16, tac_card.y + 14), 3)
            txt(s, "AI 战术实况", tac_card.x + 25, tac_card.y + 14, 12, CYAN, True)
            feed_items = tuple(getattr(self.vfx, "tactical_feed", ()))[-2:]
            if frames[tick].signals:
                actions = dict.fromkeys(reason for _, reason in frames[tick].signals)
                feed_items = tuple(
                    (
                        tick,
                        f"{reason} · {sum(r == reason for _, r in frames[tick].signals)} 名",
                        CYAN,
                    )
                    for reason in actions
                )[:2]
                if len(feed_items) == 1:
                    uid = frames[tick].signals[0][0]
                    watch = normalize_order(d.team[uid]).gate.towers
                    details = []
                    for pos, remaining, ammo in frames[tick].reloads:
                        if pos in watch:
                            state = (
                                f"余弹 {ammo}"
                                if ammo > 0
                                else (f"{remaining} 拍后可射" if remaining else "已就绪")
                            )
                            details.append(f"{TOWERS[b.board[pos]].name}{pos} {state}")
                    feed_items += ((tick, " · ".join(details), GOLD),)
            header_tag = (
                self._wave_smart_tags[0]
                if self._wave_smart_tags
                else ("实时追踪" if not feed_items else f"第 {feed_items[-1][0]} 拍")
            )
            txt(
                s,
                header_tag,
                tac_card.right - 12,
                tac_card.y + 14,
                11,
                GOLD,
                True,
                "right",
                148,
            )
            if feed_items:
                for idx_f, (ev_tick, ev_msg, ev_col) in enumerate(feed_items):
                    ry = tac_card.y + 34 + idx_f * 21
                    chip_r = pg.Rect(tac_card.x + 12, ry - 8, 38, 16)
                    rect(s, "#101b27", chip_r, 4)
                    rect(s, EDGE, chip_r, 4, 1)
                    txt(s, f"T{ev_tick}", *chip_r.center, 10, MUTED, True, "center")
                    txt(
                        s,
                        ev_msg,
                        tac_card.x + 56,
                        ry,
                        12,
                        ev_col or INK,
                        idx_f == len(feed_items) - 1,
                        "left",
                        tac_card.width - 66,
                    )
            else:
                summary_line = (
                    " · ".join(self._wave_smart_tags) if self._wave_smart_tags else "常规编队推进"
                )
                txt(
                    s,
                    summary_line,
                    tac_card.x + 14,
                    tac_card.y + 35,
                    12,
                    GOLD,
                    True,
                    "left",
                    tac_card.width - 26,
                )
                txt(
                    s,
                    idle_msg,
                    tac_card.x + 14,
                    tac_card.y + 55,
                    12,
                    MUTED,
                    False,
                    "left",
                    tac_card.width - 26,
                )
            for j, line in enumerate(text[:2] or [idle_msg]):
                txt(s, line, 766, 452 + 22 * j, 13, MUTED if not text else INK, maxw=388)
            # 本波战况摘要卡（填充下栏留白，直观呈现剩余敌军与进度）
            total_units = len(d.team)
            kills_so_far = sum(1 for fr in frames[: tick + 1] for _, _, _, dead in fr.shots if dead)
            leaks_so_far = sum(len(fr.events) for fr in frames[: tick + 1])
            remaining_units = max(0, total_units - kills_so_far - leaks_so_far)
            stat_card = pg.Rect(764, 496, 392, 82)
            draw_panel(s, stat_card, style="card", border_color=EDGE, radius=10)
            txt(s, "本波战况", stat_card.x + 14, stat_card.y + 20, 13, MUTED, True)
            txt(
                s,
                f"剩余 {remaining_units} / {total_units} 敌军",
                stat_card.right - 14,
                stat_card.y + 20,
                14,
                TEAL if remaining_units == 0 else INK,
                True,
                "right",
            )
            done_ratio = (total_units - remaining_units) / max(1, total_units)
            draw_progress_bar(
                s,
                (stat_card.x + 14, stat_card.y + 38, stat_card.width - 28, 10),
                done_ratio,
                fill_color=TEAL if leaks_so_far == 0 else ORANGE,
            )
            dmg_now = frames[tick].damage if frames else 0
            txt(
                s,
                f"已击杀 {kills_so_far}  ·  突破 {leaks_so_far}  ·  累计损血 {dmg_now}",
                stat_card.x + 14,
                stat_card.y + 64,
                13,
                RED if dmg_now > 0 else MUTED,
                dmg_now > 0,
                "left",
                stat_card.width - 28,
            )
            # PvZ 图标播控条（上一拍 / 暂停播放 / 下一拍 / 倍速）
            self.icon_btn(764, 594, 92, 54, "prev", "left", icon_size=22, tooltip="上一拍 [←]")
            self.icon_btn(
                864,
                594,
                92,
                54,
                "play" if self.paused else "pause",
                "pause",
                style="main",
                icon_size=22,
                tooltip="继续播放 [空格]" if self.paused else "暂停 [空格]",
            )
            self.icon_btn(964, 594, 92, 54, "step", "right", icon_size=22, tooltip="下一拍 [→]")
            self.btn(
                1064,
                594,
                92,
                54,
                self._speed_text(),
                "speed",
                n=15,
                icon="speed",
                tooltip="切换播放倍速 [S / 1-4] (0.5× / 1× / 2× / 4×)",
            )
            self.btn(744, 716, 432, 68, "跳至战报", "skip", n=18, icon="skip", badge="回车")
            return
        kills = analytics.wave_summary.kills
        for j, (key, val) in enumerate(
            [
                ("击杀", kills),
                ("突破", b.result.leaks),
                ("预计", d.forecast),
                ("实伤", b.result.damage),
            ]
        ):
            cx = 762 + 101 * j
            rect(s, "#162434", (cx, 280, 93, 68), 9)
            rect(s, EDGE, (cx, 280, 93, 68), 9, 1)
            txt(s, key, cx + 46, 298, 13, MUTED, False, "center")
            txt(
                s,
                val,
                cx + 46,
                326,
                22,
                TEAL if (j == 0 or (j == 3 and val == 0)) else ORANGE if j == 3 else INK,
                True,
                "center",
            )
        ln(s, EDGE, (764, 364), (1156, 364))
        txt(s, "AI 复盘", 766, 392, 17, INK, True)
        txt(
            s,
            f"{d.paths}路 · {d.count}次 · {d.ms}ms",
            1154,
            392,
            13,
            MUTED,
            False,
            "right",
        )
        # 展示实际运行的算法与本波采用的协同战术标签。
        if self.ai_mode == "basic":
            strategy = "最短路 · 基础直攻"
        else:
            strategy = "A* / 束搜索"
            if d.genetic_count:
                strategy += f" / 遗传+{d.genetic_count}"
            if self.ai_mode == "standard":
                strategy += " · 标准"
            else:
                tags = tactics_tags(d.team, spec)
                if tags:
                    strategy += " · " + "、".join(tags)
        txt(s, strategy, 766, 420, 14, TEAL, maxw=386)
        team = d.rival if self.alternate else d.team
        txt(
            s,
            ("备选 · " if self.alternate else "实战 · ")
            + gates(team, spec)
            + "  "
            + describe(team),
            766,
            452,
            16,
            CYAN if self.alternate else ORANGE,
            True,
            maxw=384,
        )
        diff = d.forecast - d.alternative
        if d.forecast == 0:
            why = "全案被拦截 · 零损血"
        elif diff:
            why = f"实战 -{d.forecast}  vs  备选 -{d.alternative}（多打 {diff} 点）"
        else:
            why = f"实战 -{d.forecast}  vs  备选 -{d.alternative}（伤害相同）"
        if recap := fire_summary(b):
            why = f"实战 {d.forecast} 伤 · 同路取消等待 {d.alternative} 伤 · 差 {diff:+d}"
            txt(s, recap, 766, 513, 14, GOLD, maxw=386)
        txt(s, why, 766, 486, 15, INK if diff else MUTED, False, maxw=386)
        self.btn(
            762,
            546,
            138,
            48,
            "实际路线" if self.alternate else "备选路线",
            "compare",
            "selected" if self.alternate else "normal",
            14,
            icon="heatmap",
            tooltip="切换对比实战与备选方案 [C]",
        )
        self.btn(
            908,
            546,
            112,
            48,
            "回放",
            "replay",
            n=14,
            icon="play",
            tooltip="重新播放本波战斗 [R]",
        )
        self.btn(
            1028,
            546,
            128,
            48,
            "复盘",
            "advisor",
            "gold",
            14,
            icon="advisor",
            badge="B",
            tooltip="逐塔移除复盘 [B]",
        )
        bonus_income = mod.effective_bonus_income(spec)
        income_text = f"+{spec.income}" + (f"(+{bonus_income})" if bonus_income else "")
        summary = f"炉心 {b.hp} → {b.hp - b.result.damage}   ·   收入 {income_text} 金"
        if last:
            summary = f"守住 {len(self.history) - (not win)} 波  ·  " + (
                "战报写入失败" if self.failed else "已保存战报"
            )
        txt(s, summary, 960, 646, 16, TEAL if not last or win else GOLD, True, "center")
        if self.index == len(self.history) - 1:
            self.btn(
                744,
                716,
                158,
                68,
                "重试",
                "retry",
                n=17,
                icon="retry",
                tooltip="还原至本波开战前重新布防 [T]",
            )
            self.btn(
                914,
                716,
                262,
                68,
                "再来一局" if last else f"第 {len(self.history) + 1} 波",
                "reset" if last else "return",
                "main",
                19,
                icon="play",
                badge=None if last else "空格",
            )
        else:
            self.btn(
                744,
                716,
                432,
                68,
                "返回终局" if self.end else f"返回第 {len(self.history) + 1} 波",
                "return",
                "main",
                20,
                icon="play",
                badge=None if self.end else "空格",
            )

    def stats_modal(self):
        """绘制基于 stats.py 的复盘统计弹窗：左侧本波单塔排行，右侧整局逐波趋势。"""
        s = self.s
        analytics = build_wave_analytics(self.history, self.index)
        ws = analytics.wave_summary
        ms = analytics.match_summary

        draw_panel(s, (132, 54, 936, 700), style="modal", accent=CYAN)
        emblem(s, 174, 98, 22)
        txt(s, f"复盘统计  ·  第 {ws.wave} 波", 210, 98, 23, INK, True)
        self.btn(734, 79, 92, 38, "上波", "prev", n=14, icon="arrow_left", enabled=self.index > 0)
        self.btn(
            834,
            79,
            92,
            38,
            "下波",
            "next",
            n=14,
            icon="arrow_right",
            enabled=self.index < len(self.history) - 1,
        )
        self.btn(934, 79, 104, 38, "关闭", "quitmodal", n=14, icon="close")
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
            hp_col = RED if wv.hp_after * 3 <= HP else TEAL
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
        """绘制设置、存档、帮助、复盘统计与重开确认弹窗，阻止操作底层棋盘。"""
        s = self.s
        # 弹窗覆盖底层控件时清除旧热区与底层提示，防止点击或悬浮穿透。
        self.buttons = []
        self._hover_tooltip = None
        self._rich_tooltip = None
        if self.modal == "settings":
            if self._settings_modal is None:
                self._open_settings_modal()
            if self._settings_modal is not None:
                self._settings_modal.draw(s, self.mouse)
                self.buttons = list(self._settings_modal.buttons)
            return
        if self.modal == "saves":
            if self._saves_modal is None:
                self._open_saves_modal()
            if self._saves_modal is not None:
                self._saves_modal.draw(s, self.mouse)
                self.buttons = list(self._saves_modal.buttons)
            return
        shade = pg.Surface((W, H), pg.SRCALPHA)
        shade.fill((4, 10, 17, 200))
        s.blit(shade, (0, 0))
        if self.modal == "pause":
            is_play = self.mode == "play"
            items: list[tuple[str, str, str, str, str | None]] = [
                (
                    "继续战斗" if is_play else ("继续布防" if self.prep else "继续查看"),
                    "resume_pause",
                    "main",
                    "play",
                    "Esc",
                ),
            ]
            if is_play:
                items.append(
                    (f"倍速 · {self._speed_text()}", "pause_speed", "normal", "speed", "S")
                )
            else:
                items.append(("存档管理", "pause_saves", "normal", "save", None))
            items.extend(
                [
                    ("系统设置", "pause_settings", "normal", "settings", None),
                    ("玩法帮助", "pause_help", "normal", "help", "F1"),
                    ("新局 / 重开", "pause_new", "normal", "retry", None),
                ]
            )
            if self.has_title:
                items.append(("返回主界面", "pause_title", "danger", "home", None))
            card_h = 98 + len(items) * 56
            card_y = (H - card_h) // 2
            card_rect = pg.Rect(408, card_y, 384, card_h)
            self._modal_card_rect = card_rect
            draw_panel(s, card_rect, style="modal", accent=GOLD if is_play else TEAL)
            txt(
                s,
                "暂停菜单" if is_play else "系统菜单",
                card_rect.centerx,
                card_rect.y + 38,
                22,
                INK,
                True,
                "center",
            )
            ln(
                s,
                EDGE,
                (card_rect.x + 24, card_rect.y + 66),
                (card_rect.right - 24, card_rect.y + 66),
            )
            for idx, (label_t, act_k, sty, ico, bdg) in enumerate(items):
                by = card_rect.y + 82 + idx * 56
                self.btn(
                    card_rect.x + 28,
                    by,
                    card_rect.width - 56,
                    46,
                    label_t,
                    act_k,
                    sty,
                    16,
                    icon=ico,
                    badge=bdg,
                )
        elif self.modal == "new":
            self._modal_card_rect = pg.Rect(278, 128, 644, 540)
            draw_panel(s, self._modal_card_rect, style="modal", accent=TEAL)
            txt(s, "新局设置", 600, 162, 23, INK, True, "center")
            for idx, m_spec in enumerate(ALL_MAP_SPECS):
                mx = 308 + idx * 298
                box = pg.Rect(mx, 194, 286, 98)
                selected = self._modal_map_key == m_spec.key
                hover = box.collidepoint(self.mouse)
                self.buttons.append((box, f"choose_map:{m_spec.key}"))
                draw_panel(
                    s,
                    box,
                    style="card",
                    border_color=TEAL if selected else ("#4c6c84" if hover else EDGE),
                    radius=12,
                )
                if selected:
                    rect(s, TEAL, box, 12, 2)
                draw_icon(s, "map", mx + 26, 224, 20, TEAL if selected else MUTED)
                txt(s, m_spec.name, mx + 44, 224, 19, TEAL if selected else INK, True)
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
                    "西3门 · 东炉心" if m_spec.key == CLASSIC_SPEC.key else "四面4门 · 中心炉心"
                )
                txt(
                    s,
                    f"{layout_desc}  ·  初始 {m_spec.start_cash}金",
                    mx + 18,
                    264,
                    13,
                    MUTED,
                    maxw=252,
                )
                if hover:
                    self._set_tooltip(
                        f"每波 +{m_spec.income} 金 · 路障上限 {m_spec.max_barricades}",
                        (box.centerx, box.top),
                    )
            chosen_profile = get_difficulty_profile(self._modal_difficulty)
            chosen_accent = _DIFF_ACCENT_COLORS[chosen_profile.accent]
            chosen_spec = get_map_spec(self._modal_map_key, self._modal_difficulty)
            active_idx = DIFFICULTIES.index(self._modal_difficulty)

            # 难度条标题行：左侧“难度”，右侧实时展示当前档位及绑定 AI
            txt(s, "难度", 308, 316, 14, MUTED, True)
            txt(
                s,
                f"{chosen_profile.label} · {AI_MODE_LABELS[chosen_profile.ai_mode]}",
                892,
                316,
                14,
                chosen_accent,
                True,
                "right",
                360,
                ellipsis=True,
            )

            # 4 档分段难度条（y=334..382）：上部 4 个紧邻分段按钮 + 底部连通渐变进度轨道
            bar_x, bar_w = 308, 584
            seg_gap = 4
            seg_w = (bar_w - seg_gap * (len(DIFFICULTIES) - 1)) // len(DIFFICULTIES)
            seg_y, seg_h = 334, 36
            for idx, diff_key in enumerate(DIFFICULTIES):
                profile = DIFFICULTY_PROFILES[diff_key]
                accent = _DIFF_ACCENT_COLORS[profile.accent]
                bx = bar_x + idx * (seg_w + seg_gap)
                seg_rect = pg.Rect(bx, seg_y, seg_w, seg_h)
                selected = idx == active_idx
                hover = seg_rect.collidepoint(self.mouse)
                self.buttons.append((seg_rect, f"choose_difficulty:{diff_key}"))

                r_left = 9 if idx == 0 else 4
                r_right = 9 if idx == len(DIFFICULTIES) - 1 else 4
                fill_col = (
                    _mix_hex("#0f1924", accent, 0.28 if not hover else 0.36)
                    if selected
                    else ("#213447" if hover else "#162434")
                )
                border_col = (
                    accent if selected else (_mix_hex("#2a3d4d", accent, 0.55) if hover else EDGE)
                )
                pg.draw.rect(
                    s,
                    fill_col,
                    seg_rect,
                    border_top_left_radius=r_left,
                    border_bottom_left_radius=r_left,
                    border_top_right_radius=r_right,
                    border_bottom_right_radius=r_right,
                )
                if selected:
                    hi_rect = pg.Rect(seg_rect.x + 8, seg_rect.y + 2, seg_rect.width - 16, 2)
                    rect(s, _mix_hex(accent, "#ffffff", 0.35), hi_rect, 1)
                pg.draw.rect(
                    s,
                    border_col,
                    seg_rect,
                    width=2 if selected else 1,
                    border_top_left_radius=r_left,
                    border_bottom_left_radius=r_left,
                    border_top_right_radius=r_right,
                    border_bottom_right_radius=r_right,
                )
                dot_x = seg_rect.centerx - 24
                dot(
                    s,
                    accent if (selected or hover) else _mix_hex("#2a3d4d", accent, 0.65),
                    (dot_x, seg_rect.centery),
                    4 if selected else 3,
                )
                txt(
                    s,
                    DIFFICULTY_LABELS[diff_key],
                    seg_rect.centerx + 7,
                    seg_rect.centery,
                    15,
                    INK if selected else ("#dce7ee" if hover else MUTED),
                    True,
                    "center",
                )
                if hover:
                    self._set_tooltip(
                        DIFFICULTY_DESCRIPTIONS[diff_key], (seg_rect.centerx, seg_rect.top)
                    )

            # 底部连通进度轨道（y=376..382）：暗槽 + 从左至当前档位右端的分段强调色渐变条
            track_rect = pg.Rect(bar_x, 376, bar_w, 6)
            rect(s, "#0d1621", track_rect, 3)
            rect(s, "#223447", track_rect, 3, 1)
            fill_w = min(bar_w, (active_idx + 1) * seg_w + active_idx * seg_gap)
            stops = [_DIFF_ACCENT_COLORS[DIFFICULTY_PROFILES[k].accent] for k in DIFFICULTIES]
            grad_surf = pg.Surface((fill_w, 6), pg.SRCALPHA)
            for gx in range(fill_w):
                pos = (gx / max(1, bar_w - 1)) * (len(stops) - 1)
                left_i = min(len(stops) - 2, int(pos))
                frac = pos - left_i
                col = _mix_hex(stops[left_i], stops[left_i + 1], frac)
                pg.draw.line(grad_surf, (*col, 255), (gx, 0), (gx, 5))
            mask_surf = pg.Surface((fill_w, 6), pg.SRCALPHA)
            rect(mask_surf, (255, 255, 255, 255), (0, 0, fill_w, 6), 3)
            grad_surf.blit(mask_surf, (0, 0), special_flags=pg.BLEND_RGBA_MULT)
            s.blit(grad_surf, track_rect.topleft)

            # 实时档位详情卡（y=396..478）
            detail_rect = pg.Rect(308, 396, 584, 82)
            draw_panel(s, detail_rect, style="card", border_color=EDGE, radius=11)
            rect(
                s,
                chosen_accent,
                (detail_rect.x + 2, detail_rect.y + 9, 4, detail_rect.height - 18),
                2,
            )
            budget_text = (
                f"6波预算 {chosen_spec.budget[0]}→{chosen_spec.budget[-1]}"
                f"（共 {sum(chosen_spec.budget)}）"
            )
            b_surf = label(budget_text, 12, GOLD, True)
            chip_w = b_surf.get_width() + 18
            chip_rect = pg.Rect(detail_rect.right - 14 - chip_w, 405, chip_w, 22)
            rect(s, "#111d2a", chip_rect, 11)
            rect(s, chosen_accent, chip_rect, 11, 1)
            txt(s, budget_text, *chip_rect.center, 12, GOLD, True, "center")
            txt(
                s,
                chosen_profile.tagline,
                326,
                416,
                14,
                chosen_accent,
                True,
                "left",
                max(100, chip_rect.left - 336),
                ellipsis=True,
            )
            ln(s, "#243648", (326, 434), (878, 434))
            desc_lines = wrap_text(chosen_profile.description, 12, False, 552, max_lines=2)
            if len(desc_lines) == 1:
                txt(
                    s,
                    chosen_profile.description,
                    326,
                    448,
                    12,
                    INK,
                    False,
                    "left",
                    552,
                    ellipsis=True,
                )
                txt(
                    s,
                    "注：标准 / 困难 / 极难共享同一完整协同 AI，仅兵力预算递进",
                    326,
                    466,
                    11,
                    MUTED,
                    False,
                    "left",
                    552,
                    ellipsis=True,
                )
            else:
                txt(s, desc_lines[0], 326, 447, 12, INK, False, "left", 552, ellipsis=True)
                txt(s, desc_lines[1], 326, 464, 12, MUTED, False, "left", 552, ellipsis=True)

            ln(s, EDGE, (308, 494), (892, 494))
            summary_line = (
                f"{chosen_spec.name} · {chosen_profile.label}"
                f"（{AI_MODE_LABELS[chosen_profile.ai_mode]}）"
            )
            txt(s, summary_line, 600, 524, 15, GOLD, True, "center", 560)
            self.btn(308, 560, 174, 54, "取消", "quitmodal", n=15, icon="close")
            self.btn(
                498,
                560,
                200,
                54,
                "随机新图",
                "reset_random",
                "main",
                16,
                icon="play",
                tooltip="含随机岩石与第 2–6 波词条",
            )
            self.btn(
                714,
                560,
                178,
                54,
                "经典图",
                "reset_classic",
                "gold",
                16,
                icon="map",
                tooltip="经典固定地形（无波次词条）",
            )
        elif self.modal == "stats":
            self._modal_card_rect = pg.Rect(132, 54, 936, 700)
            self.stats_modal()
        else:
            spec = self.spec
            self._modal_card_rect = pg.Rect(218, 86, 764, 626)
            draw_panel(s, self._modal_card_rect, style="modal", accent=GOLD)
            emblem(s, 264, 130, 22)
            txt(s, f"玩法速查  ·  {spec.name}", 302, 130, 22, INK, True)
            self.btn(
                674,
                111,
                148,
                38,
                "动态图鉴",
                "almanac",
                "gold",
                14,
                icon="book",
                badge="G",
                tooltip="动画演示全防塔与敌军特性 [G]",
            )
            self.btn(832, 111, 118, 38, "关闭", "quitmodal", n=14, icon="close", badge="Esc")
            lines = [
                ("目标", f"守住 {len(spec.budget)} 波且炉心不归零（每波 +{spec.income} 金）。"),
                (
                    "建塔",
                    f"护域 {spec.core_buffer} 格禁建；攻击塔 8 邻禁贴；留 {spec.min_disjoint_paths} 条通路。",
                ),
                ("布防", "1–4 建塔，5 出售，Z/Y 撤销，H/R 态势，L 蓝图，空格开波。"),
                ("战斗", "空格暂停，S/1–4 倍速，←/→ 步进，回车跳战报，Esc 菜单。"),
                ("复盘", "B 参谋/逐塔复盘，C 对比，R 回放，Tab 统计，F2 战报档案。"),
            ]
            for j, (key, val) in enumerate(lines):
                y_row = 186 + j * 44
                rect(s, "#182838", (250, y_row - 14, 84, 28), 7)
                txt(s, key, 292, y_row, 14, TEAL, True, "center")
                txt(s, val, 352, y_row, 15, INK, maxw=594)
            ln(s, EDGE, (250, 424), (950, 424))
            for j, (name, cost, hp, dmg) in enumerate(UNITS):
                y = 466 + j * 56
                rect(s, "#162434", (250, y - 22, 700, 44), 9)
                enemy(s, 276, y, j, 16)
                txt(s, name, 306, y, 16, INK, True)
                txt(s, f"{cost}金 · {hp}血 · 伤{dmg}", 396, y, 15, GOLD)
                txt(
                    s,
                    [
                        "每拍 1 格 · 集群潮水",
                        f"偶数拍 1 格 · {HEAVY_ARMOR} 护甲",
                        f"每拍 2 格 · W3 · 穿障 · 闪炮{round((1 - SHADOW_MORTAR_RESIST) * 100)}%",
                    ][j],
                    934,
                    y,
                    14,
                    MUTED,
                    False,
                    "right",
                    340,
                )
            txt(
                s,
                "提示：悬停任意按钮或格子可查看详细属性与快捷键",
                600,
                676,
                14,
                MUTED,
                False,
                "center",
            )

    def _draw_inspect_popover(self) -> None:
        """Kingdom Rush 风格就地建塔检视浮卡：核心属性 + 一键出售 + 图鉴入口。"""
        self._inspect_card_rect = None
        if not (self.prep and not self.modal and not self.advisor):
            return
        p = self.inspected_tile
        if p is None or p not in self.board:
            self.inspected_tile = None
            return
        s = self.s
        m = self.metrics
        kind = self.board[p]
        name, cost, r, hit, delay = TOWERS[kind]
        mod = self.current_modifier
        eff_r = mod.effective_radius(r)
        refund = cost * 3 // 5
        cx, cy = center(p, m)

        pw, ph = 250, 116
        # 优先放在塔右侧，空间不足放左侧，且严格限制在棋盘区域内绝不遮挡侧栏。
        px = cx + m.half + 12
        if px + pw > 728:
            px = cx - m.half - 12 - pw
        px = max(22, min(728 - pw, px))
        py = max(84, min(736 - ph, cy - ph // 2))
        box = pg.Rect(px, py, pw, ph)
        self._inspect_card_rect = box

        accent = COLORS[kind]
        draw_panel(
            s, box, style="callout", accent=accent, alpha=248, border_color=accent, radius=11
        )
        tower(s, box.x + 24, box.y + 24, kind, 14)
        txt(s, name, box.x + 44, box.y + 24, 15, accent, True, maxw=154)
        self.icon_btn(
            box.right - 34,
            box.y + 8,
            26,
            26,
            "close",
            "inspect_close",
            style="ghost",
            icon_size=13,
            tooltip="关闭 [Esc]",
        )
        stat_line = (
            "可贴塔导流 · 幽影可穿行"
            if kind == 3
            else f"射程 {eff_r} · 伤 {hit} · 每{delay}拍"
            + (
                f" · 锁影+{MG_SHADOW_BONUS}"
                if kind == 0
                else (
                    f" · 破甲+{SNIPER_HEAVY_BONUS}"
                    if kind == 1
                    else f" · {MORTAR_SPLASH_RADIUS}格溅射"
                )
            )
        )
        txt(s, stat_line, box.x + 12, box.y + 54, 12, INK, False, "left", pw - 24)
        self.btn(
            box.x + 10,
            box.y + 72,
            140,
            34,
            f"出售 +{refund}金",
            "inspect_sell",
            "danger",
            13,
            icon="shovel",
            tooltip="出售此塔返还 60% 金币（Z 可撤销）",
        )
        self.btn(
            box.x + 156,
            box.y + 72,
            84,
            34,
            "图鉴",
            "inspect_almanac",
            "normal",
            13,
            icon="book",
            tooltip="在动态图鉴查看该塔演示",
        )

    def _draw_micro_vfx(self) -> None:
        """绘制克制的波次横幅、世界浮字与语义化 Toast 胶囊。"""
        s = self.s
        # 1. 上升淡出世界浮字（-50金 / +30金 / +44金）
        for fx, fy, ftxt, fcol, fage, fdur in self._floaters:
            prog = ease_out_cubic(fage / max(1e-6, fdur))
            ry = round(fy - 26 * prog)
            txt(s, ftxt, round(fx) + 1, ry + 1, 14, "#081019", True, "center")
            txt(s, ftxt, round(fx), ry, 14, fcol, True, "center")

        # 2. 非阻塞 1.2s 波次横幅（仅棋盘顶部中央轻滑入）
        if self._banner is not None and not self.modal and not self.advisor:
            b_title, b_sub, b_acc, b_age, b_dur = self._banner
            in_t = ease_out_cubic(min(1.0, b_age / 0.22))
            out_t = max(0.0, min(1.0, (b_dur - b_age) / 0.28))
            alpha = int(242 * min(in_t, out_t))
            if alpha > 8:
                bw = 300 if b_sub else 210
                bh = 42
                bx = 384 - bw // 2
                by = round(102 + 12 * in_t)
                b_rect = pg.Rect(bx, by, bw, bh)
                draw_panel(
                    s,
                    b_rect,
                    style="callout",
                    accent=b_acc,
                    alpha=alpha,
                    border_color=b_acc,
                    radius=12,
                )
                if b_sub:
                    txt(
                        s,
                        f"{b_title}  ·  {b_sub}",
                        *b_rect.center,
                        15,
                        b_acc,
                        True,
                        "center",
                        bw - 20,
                    )
                else:
                    txt(s, b_title, *b_rect.center, 16, b_acc, True, "center", bw - 20)

        # 3. 语义化 Toast 胶囊（浮于棋盘底缘上方，不遮挡底部坐标/图例或教程条）
        if self.message and time.monotonic() < self.until and not self.modal and not self.advisor:
            rem = self.until - time.monotonic()
            t_alpha = int(244 * min(1.0, max(0.0, rem / 0.35)))
            if t_alpha > 12:
                draw_toast(
                    s,
                    self.message,
                    (384, 722),
                    kind=self._toast_kind,
                    alpha=t_alpha,
                    max_width=600,
                )

    def draw(self):
        """重建本帧的按钮热区，按底图、面板、就地浮卡、微动效、弹窗/教程、悬停提示的顺序合成画面。"""
        self.buttons = []
        self._hover_tooltip = None
        self._rich_tooltip = None
        self._rich_tooltip = None
        self.s.blit(self.bg, (0, 0))
        self.header()
        self.grid()
        if self.advisor:
            self._hover_tooltip = None
            self._rich_tooltip = None
            self.advisor.draw(self)
            return self.s
        if self.prep:
            self.prep_panel()
            self._draw_inspect_popover()
        else:
            self.action_panel()
        self._draw_micro_vfx()
        if self.modal:
            self.overlay()
        else:
            self._modal_card_rect = None
            if self.tutorial is not None and self.tutorial.active:
                self.tutorial.draw(self)
        if self.mode == "play" and not self.modal and not self.advisor:
            self.vfx.draw_screen_overlay(self.s)
        if self._rich_tooltip is not None:
            rt_title, rt_lines, rt_anchor, rt_accent = self._rich_tooltip
            draw_rich_tooltip(self.s, rt_title, rt_lines, rt_anchor, accent=rt_accent)
        elif self._hover_tooltip is not None:
            tip_text, tip_anchor = self._hover_tooltip
            draw_tooltip(self.s, tip_text, tip_anchor)
        # 战场冲击阻尼震屏（迫击炮群炸微震 / 炉心突破重震，纯画面偏移，零逻辑影响）
        if self.mode == "play" and not self.paused and not self.modal:
            dx, dy = self.vfx.shake_offset()
            if not (dx or dy) and self._shake_t > 0.0:
                amp = max(1, round(3 * (self._shake_t / 0.22)))
                dx = round(math.sin(self._shake_t * 95.0) * amp)
                dy = round(math.cos(self._shake_t * 70.0) * amp * 0.6)
            if dx or dy:
                shifted = self.s.copy()
                self.s.fill("#0c141e")
                self.s.blit(shifted, (dx, dy))
        return self.s
