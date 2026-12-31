"""战场视觉冲击特效与智能体战术可视化引擎（Kenney CC0 精灵 + 粒子/冲击波/气泡）。

完全独立于 simulation.py，仅依据回放 Frame、公开编队与渲染帧间隔 dt 驱动瞬态特效；
不修改任何战斗数值、规则或模拟结果，在 SDL_VIDEODRIVER=dummy 无头环境下安全运行。
"""

from __future__ import annotations

import math
import random
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import pygame as pg

from .art import CYAN, ENEMY, GOLD, ORANGE, RED, TEAL, VIOLET, H, W, center
from .config import MORTAR_SPLASH_RADIUS, normalize_order
from .ui_skin import clamp01, ease_out_cubic

if TYPE_CHECKING:
    from .art import GridMetrics
    from .config import Board, Cell, Team
    from .modifiers import WaveModifier
    from .simulation import Field, Frame
    from .terrain import MapLayout

MAX_SPARKS = 360
MAX_BEAMS = 64
MAX_RINGS = 48
MAX_SHELLS = 16
MAX_SCORCHES = 20
MAX_POPUPS = 16
MAX_SPRITE_BURSTS = 80
MAX_SHIELD_ARCS = 20
MAX_AFTERIMAGES = 36
MAX_EMOTES = 32
MAX_RALLY_LINKS = 22
MAX_CASINGS = 64
MAX_DUST = 80
MAX_TACTICAL_FEED = 6


def tactical_tier(difficulty: str = "standard", ai_mode: str = "tactical") -> int:
    """返回供 HUD 参考的难度/策略展示档位（0..3）；不用于削弱或屏蔽任何战场特效。"""
    base = {"novice": 0, "standard": 1, "hard": 2, "extreme": 3}.get(difficulty, 1)
    if ai_mode == "tactical" and base == 0:
        return 1
    return base


def _rgb(color: str | tuple[int, int, int]) -> tuple[int, int, int]:
    c = pg.Color(color)
    return (c.r, c.g, c.b)


def _vfx_asset_root() -> Path:
    """定位 CC0 UI/VFX 素材根目录，兼容源代码运行与 PyInstaller 单文件打包。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "assets" / "ui"
    return Path(__file__).resolve().parent.parent / "assets" / "ui"


@lru_cache(maxsize=64)
def _load_raw_sprite(subdir: str, filename: str) -> pg.Surface | None:
    """按子目录与文件名加载并缓存原始 RGBA 精灵；缺失或失败时返回 None。"""
    path = _vfx_asset_root() / subdir / filename
    if not path.is_file():
        return None
    try:
        surf = pg.image.load(str(path))
        if pg.display.get_surface() is not None:
            return surf.convert_alpha()
        return surf
    except (pg.error, OSError):
        return None


@lru_cache(maxsize=256)
def _tinted_sprite(
    subdir: str,
    filename: str,
    size: int,
    color_hex: str | None = None,
) -> pg.Surface | None:
    """缩放并按需染色精灵（保留原 alpha），结果缓存以保持 60 FPS 零抖动。"""
    raw = _load_raw_sprite(subdir, filename)
    if raw is None:
        return None
    w, h = raw.get_size()
    if w <= 0 or h <= 0:
        return None
    target_w = max(4, round(size))
    target_h = max(4, round(size * (h / w))) if subdir == "emotes" else target_w
    scaled = (
        raw
        if (w == target_w and h == target_h)
        else pg.transform.smoothscale(raw, (target_w, target_h))
    )
    if not color_hex:
        return scaled
    tinted = scaled.copy()
    tinted.fill((*_rgb(color_hex), 255), special_flags=pg.BLEND_RGBA_MULT)
    return tinted


def clear_vfx_cache() -> None:
    """清空精灵缓存（供单元测试在 display/font 重建后调用）。"""
    _load_raw_sprite.cache_clear()
    _tinted_sprite.cache_clear()


def compute_detour_steps(
    team: Team,
    board: Board,
    terrain: MapLayout,
    modifier: WaveModifier,
) -> dict[int, int]:
    """计算每位士兵首次偏离该门最短路的步数索引，用于触发“识破埋伏绕路”提示。

    仅读取当前公开地图、塔位与本波编队，不修改任何模拟状态。
    """
    if not team:
        return {}
    from .simulation import Field

    field = Field(board, terrain=terrain, modifier=modifier)
    shortest_ground: dict[Cell, tuple[Cell, ...]] = {}
    shortest_shadow: dict[Cell, tuple[Cell, ...]] = {}
    detours: dict[int, int] = {}

    for uid, raw in enumerate(team):
        order = normalize_order(raw)
        path = order.path
        if len(path) < 3:
            continue
        gate = path[0]
        if order.kind == 2:
            if gate not in shortest_shadow:
                route = field.find_route(gate, 0, pass_barricades=True)
                shortest_shadow[gate] = route if route is not None else ()
            base = shortest_shadow[gate]
        else:
            if gate not in shortest_ground:
                route = field.find_route(gate, 0, pass_barricades=False)
                shortest_ground[gate] = route if route is not None else ()
            base = shortest_ground[gate]
        if not base:
            continue
        limit = min(len(path), len(base))
        for idx in range(1, limit):
            if path[idx] != base[idx]:
                # 标记在拐点前一步（或拐点本身），让玩家恰好看到它准备绕开的瞬间。
                detours[uid] = max(0, idx - 1)
                break
    return detours


@dataclass(slots=True)
class TracerBeam:
    x0: float
    y0: float
    x1: float
    y1: float
    color: str
    core_color: str
    width: float
    age: float
    duration: float
    style: str  # "mg" | "sniper"


@dataclass(slots=True)
class MortarShell:
    x0: float
    y0: float
    x1: float
    y1: float
    arc_h: float
    age: float
    duration: float
    scale: float
    splash_count: int
    any_kill: bool
    splash_points: tuple[tuple[float, float, bool], ...] = ()
    exploded: bool = False


@dataclass(slots=True)
class ShockRing:
    x: float
    y: float
    r0: float
    r1: float
    color: str
    width: int
    age: float
    duration: float
    fill_alpha: int = 0


@dataclass(slots=True)
class Spark:
    x: float
    y: float
    vx: float
    vy: float
    color: str
    size: float
    age: float
    duration: float
    shape: str = "line"  # "line" | "shard" | "dot" | "taper" | "chunk"
    drag: float = 3.2
    gravity: float = 0.0
    bounce_y: float | None = None


@dataclass(slots=True)
class ScorchMark:
    x: float
    y: float
    radius: float
    age: float
    duration: float
    glow: bool = True


@dataclass(slots=True)
class ShellCasing:
    x: float
    y: float
    vx: float
    vy: float
    floor_y: float
    angle: float
    spin: float
    age: float
    duration: float
    scale: float
    bounced: bool = False


@dataclass(slots=True)
class DustPuff:
    x: float
    y: float
    vx: float
    vy: float
    r0: float
    r1: float
    color: str
    alpha_peak: int
    age: float
    duration: float
    layer: str = "under"  # "under" | "over"


@dataclass(slots=True)
class ImpactPopup:
    x: float
    y: float
    text: str
    color: str
    size: int
    age: float
    duration: float
    rise: float = 28.0
    is_bark: bool = False


@dataclass(slots=True)
class SpriteBurst:
    x: float
    y: float
    frames: tuple[str, ...]
    color: str | None
    size0: float
    size1: float
    age: float
    duration: float
    additive: bool = False
    rotate_deg: float = 0.0
    spin_deg: float = 0.0
    vy: float = 0.0
    alpha_peak: int = 255
    triggered: bool = True
    on_trigger_sparks: str | None = None
    on_trigger_scale: float = 1.0


@dataclass(slots=True)
class ShieldArc:
    x: float
    y: float
    angle: float
    radius: float
    color: str
    age: float
    duration: float


@dataclass(slots=True)
class Afterimage:
    x: float
    y: float
    kind: int
    radius: float
    color: str
    age: float
    duration: float


@dataclass(slots=True)
class EmoteBubble:
    x: float
    y: float
    emote_names: tuple[str, ...]
    age: float
    duration: float
    scale: float
    bob_amp: float = 3.5
    fps: float = 4.0
    unit_id: int | None = None


@dataclass(slots=True)
class RallyLink:
    x0: float
    y0: float
    x1: float
    y1: float
    color: str
    age: float
    duration: float


class CombatVFX:
    """管理一轮战斗播放内的所有瞬态战场特效、智能体战术气泡与屏幕震动/红边警报。"""

    def __init__(self, *, seed: int = 2026):
        self._rng = random.Random(seed)
        self.beams: list[TracerBeam] = []
        self.shells: list[MortarShell] = []
        self.rings: list[ShockRing] = []
        self.sparks: list[Spark] = []
        self.scorches: list[ScorchMark] = []
        self.popups: list[ImpactPopup] = []
        self.sprite_bursts: list[SpriteBurst] = []
        self.shield_arcs: list[ShieldArc] = []
        self.afterimages: list[Afterimage] = []
        self.emotes: list[EmoteBubble] = []
        self.rally_links: list[RallyLink] = []
        self.casings: list[ShellCasing] = []
        self.dust: list[DustPuff] = []
        # 实时 AI 战术实况流：(tick, 中文短播报, 主题色 hex)，供右侧 HUD 实时展示
        self.tactical_feed: list[tuple[int, str, str]] = []
        # 智能体状态追踪（仅用于视觉气泡、残影、连线与播报触发）
        self._tick_counter: int = 0
        self._seen_units: set[int] = set()
        self._wave_entry_announced: bool = False
        self._weak_gate_evaluated: bool = False
        self._weak_gate_info: tuple[Cell, str] | None = None
        self._weak_gate_announced: bool = False
        self._multi_gate_announced: bool = False
        self._pincer_converge_shown: bool = False
        self._delayed_batches_shown: set[tuple[Cell, int]] = set()
        self._prev_waiting: set[int] = set()
        self._wait_ticks: dict[int, int] = {}
        self._rally_bark_groups: set[int] = set()
        self._detour_shown: set[int] = set()
        self._detour_bark_cells: set[Cell] = set()
        self._phased_cells: set[tuple[int, Cell]] = set()
        self._escort_bark_shown: bool = False
        self._last_escort_tick: int = -10
        self._near_core_shown: set[int] = set()
        self._last_near_core_bark_tick: int = -10
        self._last_armor_bark_tick: int = -10
        self._heavy_angry_tick: dict[int, int] = {}
        self._last_pierce_bark_tick: int = -10
        self._shadow_dodge_bark_units: set[int] = set()
        self._last_dodge_bark_tick: int = -10
        self._feed_last_tick: dict[str, int] = {}
        self._tick_bark_count: int = 0
        # cell -> [dx, dy, age, duration]
        self._recoils: dict[Cell, list[float]] = {}
        # cell -> aim_angle (radians)
        self._aim_angles: dict[Cell, float] = {}
        # cell -> [age, duration] for muzzle flash
        self._muzzle_flashes: dict[Cell, list[float]] = {}
        # unit_id -> [color, age, duration]
        self._flashes: dict[int, list] = {}
        # unit_id -> [dx, dy, age, duration] for hit-flinch knockback
        self._hit_knockbacks: dict[int, list[float]] = {}
        self._shake_amp: float = 0.0
        self._shake_t: float = 0.0
        self._shake_dur: float = 0.001
        self._vignette_t: float = 0.0
        self._vignette_dur: float = 0.42
        self._vignette_peak: float = 0.0
        self._streak_count: int = 0
        self._streak_timer: float = 0.0

    def reset(self) -> None:
        """清空全部瞬态粒子、气泡与震动，供开始播放、重置或拖动时间轴时调用。"""
        self.beams.clear()
        self.shells.clear()
        self.rings.clear()
        self.sparks.clear()
        self.scorches.clear()
        self.popups.clear()
        self.sprite_bursts.clear()
        self.shield_arcs.clear()
        self.afterimages.clear()
        self.emotes.clear()
        self.rally_links.clear()
        self.casings.clear()
        self.dust.clear()
        self.tactical_feed.clear()
        self._tick_counter = 0
        self._seen_units.clear()
        self._wave_entry_announced = False
        self._weak_gate_evaluated = False
        self._weak_gate_info = None
        self._weak_gate_announced = False
        self._multi_gate_announced = False
        self._pincer_converge_shown = False
        self._delayed_batches_shown.clear()
        self._prev_waiting.clear()
        self._wait_ticks.clear()
        self._rally_bark_groups.clear()
        self._detour_shown.clear()
        self._detour_bark_cells.clear()
        self._phased_cells.clear()
        self._escort_bark_shown = False
        self._last_escort_tick = -10
        self._near_core_shown.clear()
        self._last_near_core_bark_tick = -10
        self._last_armor_bark_tick = -10
        self._heavy_angry_tick.clear()
        self._last_pierce_bark_tick = -10
        self._shadow_dodge_bark_units.clear()
        self._last_dodge_bark_tick = -10
        self._feed_last_tick.clear()
        self._tick_bark_count = 0
        self._recoils.clear()
        self._aim_angles.clear()
        self._muzzle_flashes.clear()
        self._flashes.clear()
        self._hit_knockbacks.clear()
        self._shake_amp = 0.0
        self._shake_t = 0.0
        self._vignette_t = 0.0
        self._vignette_peak = 0.0
        self._streak_count = 0
        self._streak_timer = 0.0

    def push_tactical_call(self, tick: int, text: str, color: str) -> bool:
        """向实时战术实况流追加一条中文播报（3 拍内同文自动去重，保留最近 6 条）。"""
        if not text:
            return False
        last_t = self._feed_last_tick.get(text)
        if last_t is not None and 0 <= tick - last_t < 3:
            return False
        if any(t == tick and msg == text for t, msg, _ in self.tactical_feed):
            return False
        self._feed_last_tick[text] = tick
        self.tactical_feed.append((tick, text, color))
        if len(self.tactical_feed) > MAX_TACTICAL_FEED:
            del self.tactical_feed[: len(self.tactical_feed) - MAX_TACTICAL_FEED]
        return True

    def trigger_shake(self, amplitude: float, duration: float) -> None:
        """叠加阻尼屏幕震动（高强度警报震动优先保留）。"""
        if amplitude >= self._shake_amp or self._shake_t <= 0.0:
            self._shake_amp = amplitude
            self._shake_t = duration
            self._shake_dur = max(0.01, duration)

    def trigger_vignette(self, peak_alpha: float = 115.0, duration: float = 0.44) -> None:
        """触发屏幕边缘猩红警报暗角闪烁。"""
        self._vignette_peak = max(self._vignette_peak, peak_alpha)
        self._vignette_t = duration
        self._vignette_dur = max(0.01, duration)

    def _add_beam(self, beam: TracerBeam) -> None:
        if len(self.beams) >= MAX_BEAMS:
            self.beams.pop(0)
        self.beams.append(beam)

    def _add_ring(self, ring: ShockRing) -> None:
        if len(self.rings) >= MAX_RINGS:
            self.rings.pop(0)
        self.rings.append(ring)

    def _add_spark(self, spark: Spark) -> None:
        if len(self.sparks) >= MAX_SPARKS:
            self.sparks.pop(0)
        self.sparks.append(spark)

    def _add_scorch(self, scorch: ScorchMark) -> None:
        if len(self.scorches) >= MAX_SCORCHES:
            self.scorches.pop(0)
        self.scorches.append(scorch)

    def _add_sprite_burst(self, burst: SpriteBurst) -> None:
        if len(self.sprite_bursts) >= MAX_SPRITE_BURSTS:
            self.sprite_bursts.pop(0)
        self.sprite_bursts.append(burst)

    def _add_shield_arc(self, arc: ShieldArc) -> None:
        if len(self.shield_arcs) >= MAX_SHIELD_ARCS:
            self.shield_arcs.pop(0)
        self.shield_arcs.append(arc)

    def _add_afterimage(self, ghost: Afterimage) -> None:
        if len(self.afterimages) >= MAX_AFTERIMAGES:
            self.afterimages.pop(0)
        self.afterimages.append(ghost)

    def _add_emote(self, emote: EmoteBubble) -> None:
        """添加头顶战术气泡；去重同格相同气泡，并对相邻不同气泡保持 >=26px 清晰间距。"""
        if emote.unit_id is not None:
            self.emotes = [
                e for e in self.emotes if not (e.unit_id == emote.unit_id and e.age > 0.0)
            ]
        dedup_dist = 30.0 * max(0.85, emote.scale)
        for existing in self.emotes:
            if (
                existing.emote_names == emote.emote_names
                and existing.age < 0.35
                and math.hypot(existing.x - emote.x, existing.y - emote.y) < dedup_dist
            ):
                return
        orig_x, orig_y = emote.x, emote.y
        offsets = (
            (0.0, 0.0),
            (28.0, 0.0),
            (-28.0, 0.0),
            (28.0, -28.0),
            (-28.0, -28.0),
            (0.0, -30.0),
        )
        for ox, oy in offsets:
            cx, cy = orig_x + ox, max(36.0, orig_y + oy)
            if not any(
                abs(existing.x - cx) < 26.0 and abs(existing.y - cy) < 26.0
                for existing in self.emotes
            ):
                emote.x, emote.y = cx, cy
                break
        if len(self.emotes) >= MAX_EMOTES:
            self.emotes.pop(0)
        self.emotes.append(emote)

    def _add_rally_link(self, link: RallyLink) -> None:
        if len(self.rally_links) >= MAX_RALLY_LINKS:
            self.rally_links.pop(0)
        self.rally_links.append(link)

    def _add_casing(self, casing: ShellCasing) -> None:
        if len(self.casings) >= MAX_CASINGS:
            self.casings.pop(0)
        self.casings.append(casing)

    def _add_dust(self, puff: DustPuff) -> None:
        if len(self.dust) >= MAX_DUST:
            self.dust.pop(0)
        self.dust.append(puff)

    def emit_march_dust(
        self,
        x: float,
        y: float,
        scale: float = 1.0,
        density: int = 1,
    ) -> None:
        """在冲锋士兵脚下扬起轻量行军尘土粒子（纯视觉表现，绘制于敌军下方）。"""
        count = max(1, min(3, int(density)))
        sc = max(0.5, float(scale))
        for _ in range(count):
            ox = self._rng.uniform(-6.0, 6.0) * sc
            oy = self._rng.uniform(-2.0, 4.0) * sc
            self._add_dust(
                DustPuff(
                    x=x + ox,
                    y=y + oy,
                    vx=self._rng.uniform(-18.0, 18.0) * sc,
                    vy=self._rng.uniform(-22.0, -8.0) * sc,
                    r0=2.6 * sc,
                    r1=self._rng.uniform(7.5, 11.5) * sc,
                    color="#c6bba8" if self._rng.random() < 0.6 else "#9e9689",
                    alpha_peak=self._rng.randint(68, 96),
                    age=0.0,
                    duration=self._rng.uniform(0.26, 0.38),
                    layer="under",
                )
            )

    def _add_bark(
        self,
        x: float,
        y: float,
        text: str,
        color: str,
        sc: float,
        *,
        max_per_tick: int = 2,
    ) -> bool:
        """添加智能体战术微喊话（如 绕火!/等重甲/穿障!/压核!），每拍限流防杂乱。"""
        if self._tick_bark_count >= max_per_tick:
            return False
        self._tick_bark_count += 1
        self._add_popup(
            ImpactPopup(
                x=x,
                y=y,
                text=text,
                color=color,
                size=max(11, round(12 * sc)),
                age=0.0,
                duration=0.72,
                rise=20.0,
                is_bark=True,
            )
        )
        return True

    def _add_popup(self, popup: ImpactPopup) -> None:
        """添加战斗浮字并自动避开活跃气泡与相邻浮字，杜绝文字压气泡或重叠。"""
        if len(self.popups) >= MAX_POPUPS:
            self.popups.pop(0)
        # 先避开同列活跃 EmoteBubble（气泡绘制范围约 [em.y - 38*scale .. em.y]）
        for em in self.emotes:
            if abs(em.x - popup.x) < 42.0:
                em_top = em.y - 38.0 * em.scale - 10.0
                if em_top < popup.y < em.y + 12.0:
                    popup.y = em_top
        shift_step = max(20.0, popup.size * 1.55)
        for attempt in range(5):
            collide = False
            for existing in self.popups:
                cur_y = existing.y - existing.rise * ease_out_cubic(
                    clamp01(existing.age / max(1e-6, existing.duration))
                )
                if abs(existing.x - popup.x) < 50.0 and abs(cur_y - popup.y) < 22.0:
                    collide = True
                    break
            if not collide:
                for em in self.emotes:
                    em_top = em.y - 38.0 * em.scale - 8.0
                    if abs(em.x - popup.x) < 40.0 and em_top < popup.y < em.y + 10.0:
                        collide = True
                        break
            if not collide:
                break
            popup.y -= shift_step
            if attempt in (1, 3):
                popup.x += 22.0 if attempt == 1 else -22.0
        popup.x = max(52.0, min(690.0, popup.x))
        popup.y = max(34.0, popup.y)
        self.popups.append(popup)

    def _spawn_burst(
        self,
        x: float,
        y: float,
        count: int,
        color: str,
        *,
        speed_min: float = 55.0,
        speed_max: float = 170.0,
        size_min: float = 2.0,
        size_max: float = 4.5,
        duration: float = 0.28,
        shape: str = "line",
        angle_center: float | None = None,
        spread: float = math.tau,
        drag: float = 3.5,
        gravity: float = 0.0,
        bounce_y: float | None = None,
        delay: float = 0.0,
    ) -> None:
        for _ in range(count):
            if angle_center is None:
                ang = self._rng.uniform(0.0, math.tau)
            else:
                ang = angle_center + self._rng.uniform(-spread * 0.5, spread * 0.5)
            spd = self._rng.uniform(speed_min, speed_max)
            sz = self._rng.uniform(size_min, size_max)
            dur = duration * self._rng.uniform(0.75, 1.25)
            self._add_spark(
                Spark(
                    x=x,
                    y=y,
                    vx=math.cos(ang) * spd,
                    vy=math.sin(ang) * spd,
                    color=color,
                    size=sz,
                    age=-abs(delay),
                    duration=dur,
                    shape=shape,
                    drag=drag,
                    gravity=gravity,
                    bounce_y=bounce_y,
                )
            )

    def _explode_mortar(self, shell: MortarShell) -> None:
        """迫击炮落地爆发：CC0 序列帧火球、高热闪光、浓烟、余烬焦坑、重力飞石与连锁二段溅射。"""
        tx, ty, sc = shell.x1, shell.y1, shell.scale
        blast_r = max(48.0, (22.0 + 27.0 * MORTAR_SPLASH_RADIUS) * sc)
        scorch_r = max(24.0, (17.0 + 13.0 * MORTAR_SPLASH_RADIUS) * sc)
        self._add_scorch(ScorchMark(tx, ty, scorch_r, 0.0, 0.85, glow=True))

        # CC0 Kenney 爆破层：高光辉光 -> 白热闪光 -> 6 帧火焰翻滚爆球 -> 3 股翻滚上升浓烟
        self._add_sprite_burst(
            SpriteBurst(
                tx,
                ty,
                ("light_02.png",),
                "#ffcf78",
                blast_r * 1.12,
                blast_r * 1.95,
                0.0,
                0.25,
                additive=True,
                alpha_peak=205,
            )
        )
        self._add_sprite_burst(
            SpriteBurst(
                tx,
                ty,
                ("flash_00.png",),
                "#fff1c2",
                blast_r * 1.02,
                blast_r * 1.52,
                0.0,
                0.15,
                additive=True,
                rotate_deg=self._rng.uniform(0.0, 360.0),
                alpha_peak=250,
            )
        )
        self._add_sprite_burst(
            SpriteBurst(
                tx,
                ty,
                (
                    "explosion_00.png",
                    "explosion_01.png",
                    "explosion_02.png",
                    "explosion_03.png",
                    "explosion_04.png",
                    "explosion_05.png",
                ),
                None,
                blast_r * 0.92,
                blast_r * 1.78,
                0.0,
                0.46,
                rotate_deg=self._rng.uniform(-25.0, 25.0),
                alpha_peak=250,
            )
        )
        for idx in range(3):
            off_x = self._rng.uniform(-14.0, 14.0) * sc
            off_y = self._rng.uniform(-10.0, 8.0) * sc
            self._add_sprite_burst(
                SpriteBurst(
                    tx + off_x,
                    ty + off_y,
                    ("smoke_04.png" if idx % 2 == 0 else "smoke_07.png",),
                    "#cfc4ba" if idx < 2 else "#8f8680",
                    blast_r * 0.56,
                    blast_r * 1.25,
                    -0.05 * idx,
                    0.62,
                    rotate_deg=self._rng.uniform(0.0, 360.0),
                    spin_deg=self._rng.uniform(-55.0, 55.0),
                    vy=-30.0 * sc,
                    alpha_peak=155 if idx < 2 else 125,
                    triggered=True,
                )
            )

        # 内层炽热火球 + 外层冲击波环 + 锥形飞溅火星 + 重力弧线抛飞炽热碎石/弹片
        self._add_ring(
            ShockRing(tx, ty, 6.0 * sc, blast_r * 0.66, GOLD, 4, 0.0, 0.25, fill_alpha=145)
        )
        self._add_ring(
            ShockRing(tx, ty, 10.0 * sc, blast_r * 1.15, ORANGE, 3, 0.0, 0.38, fill_alpha=54)
        )
        self._spawn_burst(
            tx,
            ty,
            20,
            ORANGE,
            speed_min=95.0 * sc,
            speed_max=275.0 * sc,
            size_min=3.0 * sc,
            size_max=6.0 * sc,
            duration=0.40,
            shape="taper",
            drag=2.8,
        )
        self._spawn_burst(
            tx,
            ty,
            10,
            GOLD,
            speed_min=55.0 * sc,
            speed_max=180.0 * sc,
            size_min=2.4 * sc,
            size_max=4.6 * sc,
            duration=0.32,
            shape="dot",
            drag=2.2,
        )
        # 重力飞石/灼热弹片（向上抛飞并在地面轻微弹跳）
        for _ in range(10):
            ang_c = self._rng.uniform(-math.pi * 0.92, -math.pi * 0.08)
            spd_c = self._rng.uniform(95.0, 220.0) * sc
            self._add_spark(
                Spark(
                    x=tx + self._rng.uniform(-6.0, 6.0) * sc,
                    y=ty + self._rng.uniform(-4.0, 4.0) * sc,
                    vx=math.cos(ang_c) * spd_c,
                    vy=math.sin(ang_c) * spd_c - 35.0 * sc,
                    color=self._rng.choice((ORANGE, GOLD, "#ff5b36", "#d8c4b0")),
                    size=self._rng.uniform(2.6, 4.8) * sc,
                    age=0.0,
                    duration=self._rng.uniform(0.46, 0.66),
                    shape="chunk",
                    drag=0.9,
                    gravity=440.0 * sc,
                    bounce_y=ty + self._rng.uniform(6.0, 22.0) * sc,
                )
            )

        # 连锁二段爆：溅射波及的次要目标各自延迟 0.04~0.13s 再炸出一朵小爆球 + 飞石环
        for idx, (sx, sy, is_dead) in enumerate(shell.splash_points[:4]):
            delay = 0.04 + 0.03 * idx
            mini_r = (36.0 if is_dead else 26.0) * sc
            self._add_sprite_burst(
                SpriteBurst(
                    sx,
                    sy,
                    (
                        "explosion_00.png",
                        "explosion_01.png",
                        "explosion_02.png",
                        "explosion_03.png",
                        "explosion_04.png",
                        "explosion_05.png",
                    ),
                    None,
                    mini_r * 0.80,
                    mini_r * 1.55,
                    -delay,
                    0.36,
                    rotate_deg=self._rng.uniform(-40.0, 40.0),
                    alpha_peak=245,
                    triggered=False,
                    on_trigger_sparks=GOLD if is_dead else ORANGE,
                    on_trigger_scale=sc * (1.15 if is_dead else 0.85),
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    sx,
                    sy,
                    ("flash_01.png",),
                    "#fff2c2",
                    mini_r * 0.75,
                    mini_r * 1.18,
                    -delay,
                    0.13,
                    additive=True,
                    rotate_deg=self._rng.uniform(0.0, 360.0),
                    alpha_peak=220,
                    triggered=True,
                )
            )
            self._add_ring(
                ShockRing(
                    sx,
                    sy,
                    4.0 * sc,
                    mini_r * 0.95,
                    GOLD if is_dead else ORANGE,
                    2,
                    -delay,
                    0.26,
                    fill_alpha=55,
                )
            )

        if shell.splash_count >= 2 or shell.any_kill:
            self.trigger_shake(4.2 if shell.splash_count >= 3 else 3.1, 0.20)
        else:
            self.trigger_shake(2.1, 0.13)

    def _process_smart_cues(
        self,
        frame: Frame,
        board: Board,
        team: Team,
        metrics: GridMetrics,
        core_cell: Cell,
        positions: dict[int, tuple[float, float]],
        cells: dict[int, Cell],
        kinds: dict[int, int],
        sc: float,
        detour_steps: dict[int, int] | None,
        *,
        cur_tick: int,
        field: Field | None,
        gates: tuple[Cell, ...] | None,
        gate_names: tuple[str, ...] | None,
    ) -> None:
        """为真实 AI 行为绘制清晰直观的战术气泡、微喊话、协同虚线连线与相位残影。"""
        active_ids = set(positions.keys())
        if not active_ids:
            self._prev_waiting.clear()
            return
        waiting_now = set(frame.waiting) & active_ids
        released_ids = (self._prev_waiting - waiting_now) & active_ids
        before_steps = frame.before_steps or {}
        orders = [normalize_order(raw) for raw in team] if team else []
        newly_arrived = active_ids - self._seen_units

        # 0. 波次入场战略解读：弱口直插 / 多门夹击 / 错峰入场 / 先锋直冲（全难度满强度）
        entry_cue_fired = False
        if orders:
            used_gates = sorted({o.path[0] for o in orders if o.path})
            lead_by_gate: dict[Cell, int] = {}
            for uid in sorted(active_ids):
                if uid < len(orders) and orders[uid].path:
                    g = orders[uid].path[0]
                    if g not in lead_by_gate:
                        lead_by_gate[g] = uid

            # 0a. 避重就轻：AI 挑了暴露值显著更低的弱防城门（每波仅算一次 A* 暴露）
            if not self._weak_gate_evaluated and field is not None:
                self._weak_gate_evaluated = True
                all_gates = gates or field.terrain.spec.gates
                g_names = gate_names or field.terrain.spec.gate_names
                if len(all_gates) >= 2 and used_gates:
                    gate_exp: dict[Cell, float] = {}
                    for g in all_gates:
                        rt = field.find_route(g, 0.0)
                        if rt is not None:
                            gate_exp[g] = sum(field.risk.get(c, 0.0) for c in rt[:-1])
                    if len(gate_exp) >= 2:
                        max_exp = max(gate_exp.values())
                        chosen_exps = [(gate_exp[g], g) for g in used_gates if g in gate_exp]
                        if chosen_exps:
                            min_chosen_exp, weak_gate = min(chosen_exps, key=lambda item: item[0])
                            if max_exp - min_chosen_exp >= 0.8:
                                g_label = ""
                                if weak_gate in all_gates:
                                    gi = all_gates.index(weak_gate)
                                    if gi < len(g_names):
                                        g_label = g_names[gi]
                                self._weak_gate_info = (weak_gate, g_label)

            if not self._weak_gate_announced and self._weak_gate_info is not None:
                weak_gate, g_label = self._weak_gate_info
                if weak_gate in lead_by_gate:
                    self._weak_gate_announced = True
                    entry_cue_fired = True
                    w_uid = lead_by_gate[weak_gate]
                    wx, wy = positions[w_uid]
                    self._add_emote(
                        EmoteBubble(
                            wx,
                            wy - 24.0 * sc,
                            ("emote_alert.png",),
                            0.0,
                            0.64,
                            sc * 1.06,
                            bob_amp=3.8,
                            unit_id=w_uid,
                        )
                    )
                    self._add_ring(
                        ShockRing(
                            wx,
                            wy,
                            5.0 * sc,
                            28.0 * sc,
                            GOLD,
                            2,
                            0.0,
                            0.32,
                            fill_alpha=55,
                        )
                    )
                    self._add_ring(
                        ShockRing(
                            wx,
                            wy,
                            4.0 * sc,
                            20.0 * sc,
                            CYAN,
                            1,
                            0.0,
                            0.24,
                            fill_alpha=0,
                        )
                    )
                    self._add_bark(wx, wy - 28.0 * sc, "绕弱口!", GOLD, sc)
                    msg = f"避开重防，直插{g_label}弱口" if g_label else "避开重防，直插薄弱城门"
                    self.push_tactical_call(cur_tick, msg, GOLD)

            # 0b. 多门分兵夹击：至少 2 扇城门均有在场先头部队时触发协同脉冲与跨门连线
            if not self._multi_gate_announced and len(used_gates) >= 2 and len(lead_by_gate) >= 2:
                self._multi_gate_announced = True
                entry_cue_fired = True
                active_leaders = [lead_by_gate[g] for g in used_gates if g in lead_by_gate]
                for idx_l, l_uid in enumerate(active_leaders[:3]):
                    lx, ly = positions[l_uid]
                    self._add_emote(
                        EmoteBubble(
                            lx,
                            ly - 24.0 * sc,
                            ("emote_bars.png",),
                            0.0,
                            0.62,
                            sc * 1.02,
                            bob_amp=3.2,
                            unit_id=l_uid,
                        )
                    )
                    self._add_ring(
                        ShockRing(
                            lx,
                            ly,
                            5.0 * sc,
                            24.0 * sc,
                            CYAN,
                            2,
                            0.0,
                            0.28,
                            fill_alpha=45,
                        )
                    )
                    if idx_l == 0:
                        self._add_bark(lx, ly - 28.0 * sc, "多门夹击!", CYAN, sc)
                for u0, u1 in zip(active_leaders, active_leaders[1:]):
                    p0, p1 = positions[u0], positions[u1]
                    if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > 14.0 * sc:
                        self._add_rally_link(RallyLink(p0[0], p0[1], p1[0], p1[1], GOLD, 0.0, 0.56))
                self.push_tactical_call(cur_tick, f"{len(used_gates)}路多门分兵夹击防线", CYAN)

            # 0c. 错峰延迟入场爆发（order.delay > 0 的单位首次现身时）
            for uid in sorted(newly_arrived):
                if uid < len(orders) and orders[uid].delay > 0 and orders[uid].path:
                    batch_key = (orders[uid].path[0], orders[uid].delay)
                    if batch_key in self._delayed_batches_shown:
                        continue
                    self._delayed_batches_shown.add(batch_key)
                    entry_cue_fired = True
                    dx_s, dy_s = positions[uid]
                    self._add_emote(
                        EmoteBubble(
                            dx_s,
                            dy_s - 24.0 * sc,
                            ("emote_exclamation.png",),
                            0.0,
                            0.58,
                            sc * 1.04,
                            bob_amp=4.0,
                            unit_id=uid,
                        )
                    )
                    self._add_ring(
                        ShockRing(
                            dx_s,
                            dy_s,
                            5.0 * sc,
                            26.0 * sc,
                            ORANGE,
                            2,
                            0.0,
                            0.30,
                            fill_alpha=60,
                        )
                    )
                    self._add_bark(dx_s, dy_s - 28.0 * sc, "错峰!", ORANGE, sc)
                    self.push_tactical_call(cur_tick, "错峰延迟入场，规避炮火溅射", ORANGE)

        # 0d. 首拍兜底先锋突击号令（确保单门直冲波次如新手第 1 波也有鲜明开场表现）
        if not self._wave_entry_announced:
            self._wave_entry_announced = True
            if not entry_cue_fired:
                lead_uid = min(active_ids)
                if lead_uid not in waiting_now:
                    lx, ly = positions[lead_uid]
                    lk = kinds.get(lead_uid, 0)
                    bark = "强突!" if lk == 1 else ("奇袭!" if lk == 2 else "直冲!")
                    self._add_emote(
                        EmoteBubble(
                            lx,
                            ly - 23.0 * sc,
                            ("emote_exclamation.png",),
                            0.0,
                            0.54,
                            sc * 1.02,
                            bob_amp=3.8,
                            unit_id=lead_uid,
                        )
                    )
                    self._add_ring(
                        ShockRing(lx, ly, 4.0 * sc, 24.0 * sc, ORANGE, 2, 0.0, 0.28, fill_alpha=50)
                    )
                    self._add_bark(lx, ly - 26.0 * sc, bark, ORANGE, sc)
                    self.push_tactical_call(cur_tick, "先头部队集结完毕，发起突击", ORANGE)

        # 收集每个集结组的全部在场队友（含同样在等待的跨门/同组队友，修复 rally_links 饥饿）
        rally_by_uid: dict[int, int] = {}
        group_all: dict[int, list[tuple[int, int, bool]]] = {}
        if orders:
            for uid in active_ids:
                if uid < len(orders):
                    r_id = orders[uid].rally
                    if r_id > 0:
                        rally_by_uid[uid] = r_id
                        group_all.setdefault(r_id, []).append(
                            (uid, kinds.get(uid, 0), uid in waiting_now)
                        )

        # 1. 射程外集结等待：首拍冒 ? ，后续冒动态 ... ，连向同组重甲或跨门等待队友
        shown_wait_cells: set[Cell] = set()
        link_count = 0
        linked_pairs: set[tuple[int, int]] = set()
        conditional = {uid for uid, _ in frame.signals}
        for uid in sorted(waiting_now - conditional):
            ticks = self._wait_ticks.get(uid, 0) + 1
            self._wait_ticks[uid] = ticks
            cell = cells[uid]
            wx, wy = positions[uid]
            if cell not in shown_wait_cells:
                shown_wait_cells.add(cell)
                if ticks == 1:
                    self._add_emote(
                        EmoteBubble(
                            wx,
                            wy - 22.0 * sc,
                            ("emote_question.png",),
                            0.0,
                            0.50,
                            sc,
                            bob_amp=3.0,
                            unit_id=uid,
                        )
                    )
                else:
                    self._add_emote(
                        EmoteBubble(
                            wx,
                            wy - 22.0 * sc,
                            ("emote_dots1.png", "emote_dots2.png", "emote_dots3.png"),
                            0.0,
                            0.48,
                            sc,
                            bob_amp=2.4,
                            fps=6.5,
                            unit_id=uid,
                        )
                    )
            r_group = rally_by_uid.get(uid, 0)
            if r_group > 0:
                mates = group_all.get(r_group, ())
                if r_group not in self._rally_bark_groups:
                    self._rally_bark_groups.add(r_group)
                    has_heavy = any(k == 1 for _, k, _ in mates)
                    self._add_bark(
                        wx,
                        wy - 28.0 * sc,
                        "等重甲" if has_heavy else "等集结",
                        CYAN,
                        sc,
                    )
                    self.push_tactical_call(
                        cur_tick,
                        "射程外集结，等待重甲同步冲锋" if has_heavy else "射程外集结，等待同步冲锋",
                        CYAN,
                    )
                if link_count < 8 and mates:
                    # 优先连向：非等待重甲 -> 非等待队友 -> 异位/跨门等待队友
                    candidates = [
                        (m_uid, m_kind, m_wait)
                        for m_uid, m_kind, m_wait in mates
                        if m_uid != uid
                        and math.hypot(positions[m_uid][0] - wx, positions[m_uid][1] - wy)
                        > 10.0 * sc
                    ]
                    candidates.sort(
                        key=lambda item: (
                            1 if item[2] else 0,
                            0 if item[1] == 1 else 1,
                            item[0],
                        )
                    )
                    if candidates:
                        target_uid = candidates[0][0]
                        pair = (min(uid, target_uid), max(uid, target_uid))
                        if pair not in linked_pairs:
                            linked_pairs.add(pair)
                            mx, my = positions[target_uid]
                            self._add_rally_link(RallyLink(wx, wy, mx, my, CYAN, 0.0, 0.46))
                            link_count += 1
                    elif ticks % 2 == 1:
                        # 同格叠站集结时脉冲集结光环，避免视觉空白
                        self._add_ring(
                            ShockRing(
                                wx, wy, 7.0 * sc, 23.0 * sc, CYAN, 2, 0.0, 0.34, fill_alpha=36
                            )
                        )

        # 清理已不再等待或离场的计数
        for uid in list(self._wait_ticks):
            if uid not in waiting_now:
                del self._wait_ticks[uid]

        # 2. 集结释放“总攻号令”：弹出动态 ! -> !! 气泡 + 冲锋光环 + 同步冲!
        released_cells: set[Cell] = set()
        release_barked = False
        for uid in sorted(released_ids - conditional):
            cell = cells[uid]
            if cell in released_cells:
                continue
            released_cells.add(cell)
            rx, ry = positions[uid]
            self._add_emote(
                EmoteBubble(
                    rx,
                    ry - 24.0 * sc,
                    ("emote_exclamation.png", "emote_exclamations.png"),
                    0.0,
                    0.58,
                    sc * 1.10,
                    bob_amp=4.5,
                    fps=7.5,
                    unit_id=uid,
                )
            )
            self._add_ring(
                ShockRing(rx, ry, 5.0 * sc, 30.0 * sc, GOLD, 2, 0.0, 0.30, fill_alpha=65)
            )
            if not release_barked:
                release_barked = True
                self._add_bark(rx, ry - 28.0 * sc, "同步冲!", GOLD, sc)
                self.push_tactical_call(cur_tick, "集结完毕，全队同步强冲!", GOLD)

        self._prev_waiting = waiting_now

        # 3. 重甲护航编队连线（无须 rally，移动中只要重甲与快兵间距 <= 4 格即显护航协同）
        if cur_tick - self._last_escort_tick >= 2:
            heavies = [u for u in sorted(active_ids) if kinds.get(u) == 1 and u not in waiting_now]
            fasts = [u for u in sorted(active_ids) if kinds.get(u) != 1 and u not in waiting_now]
            escort_links = 0
            for h_uid in heavies:
                if escort_links >= 3:
                    break
                hc = cells[h_uid]
                hx, hy = positions[h_uid]
                best_f: int | None = None
                best_d = 999
                for f_uid in fasts:
                    fc = cells[f_uid]
                    md = abs(hc[0] - fc[0]) + abs(hc[1] - fc[1])
                    if md <= 4 and md < best_d:
                        fx, fy = positions[f_uid]
                        if math.hypot(fx - hx, fy - hy) > 12.0 * sc:
                            best_d = md
                            best_f = f_uid
                if best_f is not None:
                    pair = (min(h_uid, best_f), max(h_uid, best_f))
                    if pair not in linked_pairs:
                        linked_pairs.add(pair)
                        fx, fy = positions[best_f]
                        self._add_rally_link(RallyLink(fx, fy, hx, hy, GOLD, 0.0, 0.42))
                        escort_links += 1
                        if not self._escort_bark_shown:
                            self._escort_bark_shown = True
                            self._add_emote(
                                EmoteBubble(
                                    fx,
                                    fy - 22.0 * sc,
                                    ("emote_bars.png",),
                                    0.0,
                                    0.54,
                                    sc * 0.96,
                                    bob_amp=2.6,
                                    unit_id=best_f,
                                )
                            )
                            self._add_bark(hx, hy - 26.0 * sc, "护航!", GOLD, sc)
                            self.push_tactical_call(cur_tick, "重甲前排掩护，快兵编队推进", GOLD)
            if escort_links > 0:
                self._last_escort_tick = cur_tick

        # 4. 识破埋伏主动绕路：兼容幽影 2 格步长跨步 + 同格后续士兵顺延触发不丢失
        if detour_steps:
            detour_emitted = 0
            for uid in sorted(active_ids):
                if detour_emitted >= 3:
                    break
                if uid in self._detour_shown or uid in waiting_now or uid in released_ids:
                    continue
                target_step = detour_steps.get(uid)
                if target_step is None:
                    continue
                cur_step = before_steps.get(uid)
                order = orders[uid] if uid < len(orders) else None
                if cur_step is None and order is not None:
                    try:
                        cur_step = order.path.index(cells[uid])
                    except ValueError:
                        cur_step = None
                if cur_step is None:
                    continue
                after_step: int | None = None
                if order is not None and uid in frame.after:
                    after_step = len(order.path) - 1 - frame.after[uid][2]
                hit_window = (target_step <= cur_step <= target_step + 2) or (
                    after_step is not None and cur_step < target_step <= after_step
                )
                if not hit_window:
                    continue
                self._detour_shown.add(uid)
                dx_p, dy_p = positions[uid]
                self._add_emote(
                    EmoteBubble(
                        dx_p,
                        dy_p - 24.0 * sc,
                        ("emote_idea.png",),
                        0.0,
                        0.66,
                        sc * 1.06,
                        bob_amp=4.0,
                        unit_id=uid,
                    )
                )
                self._add_ring(
                    ShockRing(dx_p, dy_p, 4.0 * sc, 25.0 * sc, CYAN, 2, 0.0, 0.28, fill_alpha=48)
                )
                cell = cells[uid]
                if cell not in self._detour_bark_cells:
                    self._detour_bark_cells.add(cell)
                    self._add_bark(dx_p, dy_p - 28.0 * sc, "绕火!", CYAN, sc)
                self.push_tactical_call(cur_tick, "识破火力网，主动绕火规避", CYAN)
                detour_emitted += 1

        # 5. 幽影穿路障奇袭（修复步长 2 跨过奇数步路障漏检）+ 2 格疾驰持续残影
        for uid in sorted(active_ids):
            if kinds.get(uid) != 2:
                continue
            order = orders[uid] if uid < len(orders) else None
            s0 = before_steps.get(uid)
            if s0 is None and order is not None:
                try:
                    s0 = order.path.index(cells[uid])
                except ValueError:
                    s0 = None
            s1: int | None = s0
            if order is not None and uid in frame.after:
                s1 = len(order.path) - 1 - frame.after[uid][2]

            # 5a. 检查本拍起止路径上的每一格是否穿越路障
            if order is not None and s0 is not None and s1 is not None and s1 >= s0:
                traversed = order.path[s0 : min(len(order.path), s1 + 1)]
            else:
                traversed = (cells[uid],)
            for c_step in traversed:
                if board.get(c_step) != 3:
                    continue
                key = (uid, c_step)
                if key in self._phased_cells:
                    continue
                self._phased_cells.add(key)
                px_i, py_i = center(c_step, metrics)
                px, py = float(px_i), float(py_i)
                self._add_afterimage(Afterimage(px, py, 2, 16.0 * sc, VIOLET, 0.0, 0.40))
                self._add_sprite_burst(
                    SpriteBurst(
                        px,
                        py,
                        ("twirl_02.png",),
                        VIOLET,
                        20.0 * sc,
                        50.0 * sc,
                        0.0,
                        0.34,
                        additive=True,
                        rotate_deg=self._rng.uniform(0.0, 360.0),
                        spin_deg=240.0,
                        alpha_peak=225,
                    )
                )
                self._add_sprite_burst(
                    SpriteBurst(
                        px,
                        py,
                        ("magic_05.png",),
                        "#d6a8ff",
                        22.0 * sc,
                        46.0 * sc,
                        0.0,
                        0.32,
                        additive=True,
                        rotate_deg=self._rng.uniform(0.0, 360.0),
                        spin_deg=-180.0,
                        alpha_peak=200,
                    )
                )
                ux_p, uy_p = positions[uid]
                if cells[uid] not in shown_wait_cells:
                    self._add_emote(
                        EmoteBubble(
                            ux_p,
                            uy_p - 23.0 * sc,
                            ("emote_swirl.png",),
                            0.0,
                            0.54,
                            sc * 0.96,
                            bob_amp=2.6,
                            unit_id=uid,
                        )
                    )
                self._add_bark(px, py - 24.0 * sc, "穿障!", "#e5c7ff", sc)
                self.push_tactical_call(cur_tick, "幽影相位穿障奇袭防线", "#d4a6ff")

            # 5b. 幽影 2 格疾驰持续速度残影（在中间过渡格留下一抹紫影）
            if (
                order is not None
                and s0 is not None
                and s1 is not None
                and s1 - s0 >= 2
                and uid not in waiting_now
                and s0 + 1 < len(order.path)
            ):
                mid_x, mid_y = center(order.path[s0 + 1], metrics)
                self._add_afterimage(
                    Afterimage(float(mid_x), float(mid_y), 2, 13.0 * sc, "#b88cff", 0.0, 0.28)
                )

        # 6. 逼近炉心全速压核警报（剩余步数 <= 4，首次逼近触发 !! / 怒颜 + 红环 + 压核!）
        converge_by_gate: dict[Cell, int] = {}
        for uid in sorted(active_ids):
            if uid in waiting_now:
                continue
            left: int | None = None
            if uid in frame.after:
                left = frame.after[uid][2]
            elif uid < len(orders) and orders[uid].path:
                cur_s = before_steps.get(uid)
                if cur_s is not None:
                    left = len(orders[uid].path) - 1 - cur_s
            if left is None:
                c = cells[uid]
                left = abs(c[0] - core_cell[0]) + abs(c[1] - core_cell[1])
            if 0 < left <= 7 and uid < len(orders) and orders[uid].path:
                g0 = orders[uid].path[0]
                if g0 not in converge_by_gate:
                    converge_by_gate[g0] = uid
            if uid in self._near_core_shown:
                continue
            if 0 < left <= 4:
                self._near_core_shown.add(uid)
                nx, ny = positions[uid]
                uk = kinds.get(uid, 0)
                em_icon = "emote_faceAngry.png" if uk == 1 else "emote_exclamations.png"
                self._add_emote(
                    EmoteBubble(
                        nx,
                        ny - 24.0 * sc,
                        (em_icon,),
                        0.0,
                        0.60,
                        sc * 1.06,
                        bob_amp=4.2,
                        unit_id=uid,
                    )
                )
                self._add_ring(
                    ShockRing(nx, ny, 5.0 * sc, 28.0 * sc, RED, 2, 0.0, 0.32, fill_alpha=60)
                )
                if cur_tick - self._last_near_core_bark_tick >= 3:
                    self._last_near_core_bark_tick = cur_tick
                    self._add_bark(nx, ny - 28.0 * sc, "压核!", RED, sc)
                    self.push_tactical_call(cur_tick, "敌军逼近炉心，全速压核!", RED)

        # 6b. 多路部队中后盘同时逼近炉心（<= 7 步）时触发“合围!”战术协同连线
        if not self._pincer_converge_shown and len(converge_by_gate) >= 2:
            self._pincer_converge_shown = True
            c_uids = list(converge_by_gate.values())
            for u0, u1 in zip(c_uids, c_uids[1:]):
                p0, p1 = positions[u0], positions[u1]
                if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > 14.0 * sc:
                    self._add_rally_link(RallyLink(p0[0], p0[1], p1[0], p1[1], GOLD, 0.0, 0.54))
            fx, fy = positions[c_uids[0]]
            self._add_bark(fx, fy - 28.0 * sc, "合围!", GOLD, sc)
            self.push_tactical_call(cur_tick, "多路部队合围逼近炉心!", GOLD)

        self._seen_units |= active_ids

    def _trigger_wave_clear_fx(self, core_cell: Cell, metrics: GridMetrics) -> None:
        """守波成功全歼敌军时，在炉心与周边释放青金胜利脉冲、星标气泡与礼花。"""
        sc = metrics.scale
        cx, cy = center(core_cell, metrics)
        self._add_ring(
            ShockRing(float(cx), float(cy), 8.0 * sc, 96.0 * sc, TEAL, 4, 0.0, 0.48, fill_alpha=80)
        )
        self._add_ring(
            ShockRing(
                float(cx), float(cy), 6.0 * sc, 68.0 * sc, GOLD, 3, -0.06, 0.42, fill_alpha=45
            )
        )
        self._add_emote(
            EmoteBubble(
                float(cx),
                float(cy) - 26.0 * sc,
                ("emote_star.png",),
                0.0,
                0.68,
                sc * 1.15,
                bob_amp=4.0,
            )
        )
        offsets = ((-58.0, -34.0, GOLD), (42.0, -48.0, CYAN), (-18.0, 38.0, TEAL))
        for idx, (ox, oy, col) in enumerate(offsets):
            delay = 0.05 + 0.09 * idx
            fx_x = max(metrics.x + 28.0, min(690.0, float(cx) + ox * sc))
            fx_y = max(metrics.y + 28.0, float(cy) + oy * sc)
            self._add_sprite_burst(
                SpriteBurst(
                    fx_x,
                    fx_y,
                    ("star_08.png",),
                    col,
                    18.0 * sc,
                    62.0 * sc,
                    -delay,
                    0.38,
                    additive=True,
                    rotate_deg=self._rng.uniform(0.0, 90.0),
                    spin_deg=120.0,
                    alpha_peak=245,
                    triggered=False,
                    on_trigger_sparks=col,
                    on_trigger_scale=sc * 0.95,
                )
            )

    def on_tick(
        self,
        frame: Frame,
        board: Board,
        team: Team,
        metrics: GridMetrics,
        core_cell: Cell,
        *,
        detour_steps: dict[int, int] | None = None,
        is_final_wave_tick: bool = False,
        wave_survived: bool = False,
        tick: int | None = None,
        field: Field | None = None,
        gates: tuple[Cell, ...] | None = None,
        gate_names: tuple[str, ...] | None = None,
        difficulty: str = "standard",
        ai_mode: str = "tactical",
    ) -> None:
        """在进入新逻辑拍时解析所有智能体战术状态、开火、受击、击杀与突破事件。"""
        _ = (difficulty, ai_mode)  # 全难度保持满强度战术特效，不因难度隐藏或削弱任何提示
        cur_tick = self._tick_counter if tick is None else tick
        self._tick_counter = cur_tick + 1
        self._tick_bark_count = 0

        sc = metrics.scale
        positions: dict[int, tuple[float, float]] = {}
        cells: dict[int, Cell] = {}
        kinds: dict[int, int] = {}
        for uid, ukind, cell, _ in frame.before:
            cx, cy = center(cell, metrics)
            positions[uid] = (float(cx), float(cy))
            cells[uid] = cell
            kinds[uid] = ukind

        # 优先触发智能体战术可视化（弱口/多门/错峰/集结/护航/绕火/穿障/压核）
        self._process_smart_cues(
            frame,
            board,
            team,
            metrics,
            core_cell,
            positions,
            cells,
            kinds,
            sc,
            detour_steps,
            cur_tick=cur_tick,
            field=field,
            gates=gates,
            gate_names=gate_names,
        )

        # 按迫击炮塔位归并本拍主命中与溅射数，每座迫击炮只飞出一枚高抛炮弹。
        mortar_groups: dict[Cell, list[tuple[int, int, bool]]] = {}
        shadow_kills: list[tuple[float, float]] = []
        firing_towers: set[Cell] = set()
        fire_points: list[tuple[float, float]] = []
        for pos, uid, hit, dead in frame.shots:
            if pos not in board or uid not in positions:
                continue
            firing_towers.add(pos)
            tkind = board[pos]
            if tkind == 2:
                mortar_groups.setdefault(pos, []).append((uid, hit, dead))
                continue

            sx, sy = center(pos, metrics)
            tx, ty = positions[uid]
            fire_points.append((tx, ty))
            ukind = kinds.get(uid, 0)
            dx, dy = tx - sx, ty - sy
            ang = math.atan2(dy, dx) if (dx or dy) else 0.0
            dist_px = max(1.0, math.hypot(dx, dy))
            ux, uy = dx / dist_px, dy / dist_px
            # 命中击退顿挫（供 art.enemy 呈现中弹抖动）
            kick = (3.8 if tkind == 0 else 7.0) * sc * (0.55 if ukind == 1 else 1.0)
            self._hit_knockbacks[uid] = [ux * kick, uy * kick, 0.0, 0.13]

            if tkind == 0:
                # B1 机枪压制连射：单拍 5 发高频错峰曳光弹幕（覆盖 0..0.30s）+ 跳动枪口焰 + 侧抛黄铜弹壳
                muzzle_x = sx + ux * 12.0 * sc
                muzzle_y = sy + uy * 12.0 * sc
                perp_x, perp_y = -uy, ux
                self._aim_angles[pos] = ang
                self._muzzle_flashes[pos] = [0.0, 0.28]
                self._recoils[pos] = [-ux * 3.8 * sc, -uy * 3.8 * sc, 0.0, 0.12]
                salvo_delays = (0.0, 0.06, 0.125, 0.19, 0.26)
                for r_idx, delay in enumerate(salvo_delays):
                    lat_m = ((r_idx % 2) * 2 - 1) * 2.1 * sc
                    lat_t = self._rng.uniform(-6.5, 6.5) * sc
                    bx0 = muzzle_x + perp_x * lat_m
                    by0 = muzzle_y + perp_y * lat_m
                    bx1 = tx + perp_x * lat_t
                    by1 = ty + perp_y * lat_t
                    col_tr = GOLD if r_idx % 2 == 0 else ORANGE
                    self._add_beam(
                        TracerBeam(
                            bx0,
                            by0,
                            bx1,
                            by1,
                            col_tr,
                            "#fff8d6",
                            (3.2 if r_idx % 2 == 0 else 2.7) * sc,
                            -delay,
                            0.11,
                            "mg",
                        )
                    )
                    if r_idx in (0, 2, 4):
                        self._add_sprite_burst(
                            SpriteBurst(
                                muzzle_x + ux * 6.0 * sc,
                                muzzle_y + uy * 6.0 * sc,
                                ("muzzle_02.png",),
                                col_tr,
                                17.0 * sc,
                                28.0 * sc,
                                -delay,
                                0.08,
                                additive=True,
                                rotate_deg=-math.degrees(ang)
                                - 90.0
                                + self._rng.uniform(-10.0, 10.0),
                                alpha_peak=235,
                            )
                        )
                    if r_idx < 4:
                        # 侧向抛出旋转黄铜弹壳（带重力抛物线与落地微弹跳）
                        eject_side = 1.0 if (pos[0] + pos[1]) % 2 == 0 else -1.0
                        ex_vx = (
                            perp_x * eject_side * self._rng.uniform(42.0, 78.0)
                            - ux * self._rng.uniform(14.0, 34.0)
                        ) * sc
                        ex_vy = (
                            perp_y * eject_side * self._rng.uniform(12.0, 28.0)
                            - self._rng.uniform(62.0, 98.0)
                        ) * sc
                        self._add_casing(
                            ShellCasing(
                                x=sx + ux * 4.0 * sc,
                                y=sy + uy * 4.0 * sc,
                                vx=ex_vx,
                                vy=ex_vy,
                                floor_y=sy + self._rng.uniform(10.0, 16.0) * sc,
                                angle=self._rng.uniform(0.0, math.tau),
                                spin=self._rng.uniform(-18.0, 18.0),
                                age=-delay,
                                duration=self._rng.uniform(0.46, 0.58),
                                scale=sc,
                            )
                        )
                    # 每发连射在受击点蹦出小簇溅射火花
                    self._spawn_burst(
                        bx1,
                        by1,
                        2,
                        col_tr,
                        speed_min=75.0 * sc,
                        speed_max=175.0 * sc,
                        size_min=2.0 * sc,
                        size_max=3.8 * sc,
                        duration=0.17,
                        shape="taper",
                        angle_center=ang + math.pi,
                        spread=1.8,
                        delay=delay + 0.03,
                    )
                self._add_ring(
                    ShockRing(
                        muzzle_x, muzzle_y, 2.0 * sc, 12.0 * sc, GOLD, 2, 0.0, 0.10, fill_alpha=145
                    )
                )
            elif tkind == 1:
                # B3 狙击塔：极短激光瞄准锁线 -> 超载白芯电青轨炮 -> 残留电离烟带 + 超长贯穿火星锥
                muzzle_x = sx + ux * 13.0 * sc
                muzzle_y = sy + uy * 13.0 * sc
                self._aim_angles[pos] = ang
                self._muzzle_flashes[pos] = [0.0, 0.18]
                self._recoils[pos] = [-ux * 6.0 * sc, -uy * 6.0 * sc, 0.0, 0.16]
                # 0.00..0.06s 激光瞄准锁敌线
                self._add_beam(
                    TracerBeam(
                        muzzle_x,
                        muzzle_y,
                        tx,
                        ty,
                        "#ff4d6d" if ukind == 1 else "#8ef7ff",
                        "#ffffff",
                        1.6 * sc,
                        0.0,
                        0.06,
                        "laser",
                    )
                )
                # 0.04s 后爆发粗壮高能电磁轨炮光束
                self._add_beam(
                    TracerBeam(
                        muzzle_x,
                        muzzle_y,
                        tx + ux * 14.0 * sc,
                        ty + uy * 14.0 * sc,
                        CYAN,
                        "#ffffff",
                        6.4 * sc,
                        -0.04,
                        0.30,
                        "sniper",
                    )
                )
                # 沿弹道残留电离等离子烟雾点阵
                plasma_steps = max(4, min(7, int(dist_px / max(18.0, 32.0 * sc))))
                for p_i in range(1, plasma_steps):
                    frac = p_i / plasma_steps
                    self._add_dust(
                        DustPuff(
                            x=muzzle_x + (tx - muzzle_x) * frac + self._rng.uniform(-2.5, 2.5) * sc,
                            y=muzzle_y + (ty - muzzle_y) * frac + self._rng.uniform(-2.5, 2.5) * sc,
                            vx=self._rng.uniform(-10.0, 10.0) * sc,
                            vy=self._rng.uniform(-20.0, -8.0) * sc,
                            r0=2.8 * sc,
                            r1=8.5 * sc,
                            color="#7de8ff",
                            alpha_peak=128,
                            age=-0.04,
                            duration=self._rng.uniform(0.36, 0.48),
                            layer="over",
                        )
                    )
                self._add_sprite_burst(
                    SpriteBurst(
                        tx,
                        ty,
                        ("crosshair_lock.png",),
                        CYAN if ukind != 1 else GOLD,
                        48.0 * sc,
                        22.0 * sc,
                        0.0,
                        0.24,
                        additive=True,
                        rotate_deg=0.0,
                        spin_deg=95.0,
                        alpha_peak=225,
                    )
                )
                if ukind == 1 or dead:
                    self._add_sprite_burst(
                        SpriteBurst(
                            tx,
                            ty,
                            ("star_07.png",),
                            "#d6fbff" if ukind != 1 else GOLD,
                            18.0 * sc,
                            52.0 * sc,
                            -0.03,
                            0.25,
                            additive=True,
                            rotate_deg=self._rng.uniform(0.0, 90.0),
                            alpha_peak=250,
                        )
                    )
                    self._add_sprite_burst(
                        SpriteBurst(
                            tx,
                            ty,
                            ("spark_06.png",),
                            CYAN,
                            18.0 * sc,
                            46.0 * sc,
                            -0.03,
                            0.21,
                            additive=True,
                            rotate_deg=math.degrees(ang),
                            alpha_peak=225,
                        )
                    )
                    self.trigger_shake(2.4, 0.12)
                self._add_sprite_burst(
                    SpriteBurst(
                        muzzle_x + ux * 8.0 * sc,
                        muzzle_y + uy * 8.0 * sc,
                        ("muzzle_02.png",),
                        CYAN,
                        24.0 * sc,
                        38.0 * sc,
                        -0.03,
                        0.13,
                        additive=True,
                        rotate_deg=-math.degrees(ang) - 90.0,
                        alpha_peak=250,
                    )
                )
                self._add_ring(
                    ShockRing(
                        muzzle_x, muzzle_y, 3.0 * sc, 18.0 * sc, CYAN, 2, -0.03, 0.15, fill_alpha=95
                    )
                )
                self._add_ring(
                    ShockRing(
                        tx, ty, 3.0 * sc, 24.0 * sc, "#d6f6ff", 2, -0.03, 0.20, fill_alpha=115
                    )
                )
                # 目标背后喷射超长贯穿火星锥
                self._spawn_burst(
                    tx,
                    ty,
                    14,
                    CYAN,
                    speed_min=150.0 * sc,
                    speed_max=320.0 * sc,
                    size_min=2.6 * sc,
                    size_max=5.0 * sc,
                    duration=0.28,
                    shape="taper",
                    angle_center=ang,
                    spread=0.62,
                    delay=0.04,
                )
                if ukind == 1:
                    # 狙击撕裂重甲：金属装甲碎片带重力四散弹飞
                    self._spawn_burst(
                        tx,
                        ty,
                        6,
                        "#d6eeff",
                        speed_min=95.0 * sc,
                        speed_max=205.0 * sc,
                        size_min=2.6 * sc,
                        size_max=4.4 * sc,
                        duration=0.45,
                        shape="chunk",
                        angle_center=ang + math.pi * 0.15,
                        spread=2.2,
                        drag=1.1,
                        gravity=380.0 * sc,
                        bounce_y=ty + 14.0 * sc,
                        delay=0.04,
                    )

            if self._apply_hit_and_death_vfx(
                uid, ukind, tkind, tx, ty, ang, dead, sc, cur_tick=cur_tick
            ):
                shadow_kills.append((tx, ty))

        # 处理迫击炮高抛炮弹与连锁二段溅射反馈
        for pos, hits in mortar_groups.items():
            sx, sy = center(pos, metrics)
            primary_uid = hits[0][0]
            tx, ty = positions[primary_uid]
            dx, dy = tx - sx, ty - sy
            ang = math.atan2(dy, dx) if (dx or dy) else 0.0
            dist_px = max(1.0, math.hypot(dx, dy))
            ux, uy = dx / dist_px, dy / dist_px
            self._aim_angles[pos] = ang
            self._muzzle_flashes[pos] = [0.0, 0.15]
            self._recoils[pos] = [-ux * 4.8 * sc, -uy * 4.8 * sc, 0.0, 0.16]
            self._add_sprite_burst(
                SpriteBurst(
                    sx + ux * 10.0 * sc,
                    sy + uy * 10.0 * sc,
                    ("muzzle_02.png",),
                    ORANGE,
                    22.0 * sc,
                    38.0 * sc,
                    0.0,
                    0.13,
                    additive=True,
                    rotate_deg=-math.degrees(ang) - 90.0,
                    alpha_peak=235,
                )
            )
            self._add_ring(
                ShockRing(sx, sy, 3.0 * sc, 15.0 * sc, ORANGE, 2, 0.0, 0.13, fill_alpha=125)
            )
            kill_cnt = sum(1 for _, _, dead in hits if dead)
            any_kill = kill_cnt > 0
            splash_pts = tuple(
                (positions[uid][0], positions[uid][1], dead)
                for uid, _, dead in hits[1:]
                if uid in positions
            )
            shell = MortarShell(
                x0=float(sx),
                y0=float(sy),
                x1=tx,
                y1=ty,
                arc_h=max(24.0, min(62.0, dist_px * 0.28)),
                age=0.0,
                duration=0.14,
                scale=sc,
                splash_count=len(hits),
                any_kill=any_kill,
                splash_points=splash_pts,
            )
            if len(self.shells) >= MAX_SHELLS:
                self.shells.pop(0)
            self.shells.append(shell)
            if kill_cnt >= 2:
                tag = (
                    "双杀!"
                    if kill_cnt == 2
                    else ("三杀!" if kill_cnt == 3 else f"轰杀×{kill_cnt}!")
                )
                self._add_popup(
                    ImpactPopup(
                        tx,
                        ty - 50.0 * sc,
                        tag,
                        GOLD,
                        max(14, round(16 * sc)),
                        0.0,
                        0.68,
                        rise=28.0,
                    )
                )
            for uid, _, dead in hits:
                if uid in positions:
                    ux_t, uy_t = positions[uid]
                    fire_points.append((ux_t, uy_t))
                    kick_m = 6.0 * sc * (0.55 if kinds.get(uid, 0) == 1 else 1.0)
                    self._hit_knockbacks[uid] = [ux * kick_m, uy * kick_m, 0.0, 0.14]
                    if self._apply_hit_and_death_vfx(
                        uid, kinds.get(uid, 0), 2, ux_t, uy_t, ang, dead, sc, cur_tick=cur_tick
                    ):
                        shadow_kills.append((ux_t, uy_t))

        # B4 战地硝烟氛围与多塔齐射微震感（有上限不晃眼）
        if len(frame.shots) >= 2 and fire_points:
            for fx, fy in fire_points[:2]:
                self._add_dust(
                    DustPuff(
                        x=fx + self._rng.uniform(-14.0, 14.0) * sc,
                        y=fy + self._rng.uniform(-10.0, 10.0) * sc,
                        vx=self._rng.uniform(6.0, 22.0) * sc,
                        vy=self._rng.uniform(-24.0, -10.0) * sc,
                        r0=11.0 * sc,
                        r1=28.0 * sc,
                        color="#a4adb8" if self._rng.random() < 0.5 else "#c8b6a4",
                        alpha_peak=54,
                        age=0.0,
                        duration=self._rng.uniform(0.52, 0.68),
                        layer="over",
                    )
                )
            hx, hy = fire_points[0]
            for _ in range(3):
                self._add_spark(
                    Spark(
                        x=hx + self._rng.uniform(-20.0, 20.0) * sc,
                        y=hy + self._rng.uniform(-14.0, 14.0) * sc,
                        vx=self._rng.uniform(-18.0, 24.0) * sc,
                        vy=self._rng.uniform(-62.0, -30.0) * sc,
                        color=GOLD if self._rng.random() < 0.5 else ORANGE,
                        size=self._rng.uniform(1.8, 3.0) * sc,
                        age=0.0,
                        duration=self._rng.uniform(0.42, 0.58),
                        shape="dot",
                        drag=1.2,
                    )
                )
        if len(firing_towers) >= 2:
            self.trigger_shake(min(2.5, 0.8 + 0.45 * len(firing_towers)), 0.11)

        # 合并本拍幽影击杀弹字，避免同格多杀重叠 N 份“影破!”并高出扣血数字
        if shadow_kills:
            avg_x = sum(p[0] for p in shadow_kills) / len(shadow_kills)
            avg_y = sum(p[1] for p in shadow_kills) / len(shadow_kills)
            tag = "影破!" if len(shadow_kills) == 1 else f"影破×{len(shadow_kills)}!"
            self._add_popup(
                ImpactPopup(
                    avg_x,
                    avg_y - 46.0 * sc,
                    tag,
                    "#e5c7ff",
                    max(13, round(15 * sc)),
                    0.0,
                    0.62,
                    rise=24.0,
                )
            )

        # 统计本拍总击杀以触发潮水清屏连杀爽感（若迫击炮或幽影已弹出多杀字样则不重复双弹）
        total_kills_tick = sum(1 for _, _, _, dead in frame.shots if dead)
        mortar_multikill = any(
            sum(1 for _, _, dead in hits if dead) >= 2 for hits in mortar_groups.values()
        )
        shadow_multikill = len(shadow_kills) >= 2
        if total_kills_tick > 0:
            self._streak_count += total_kills_tick
            self._streak_timer = 0.65
            if (
                not mortar_multikill
                and not shadow_multikill
                and (total_kills_tick >= 2 or self._streak_count >= 4)
            ):
                last_dead_pos = next(
                    (
                        positions[uid]
                        for _, uid, _, dead in reversed(frame.shots)
                        if dead and uid in positions
                    ),
                    None,
                )
                if last_dead_pos is not None:
                    kx, ky = last_dead_pos
                    tag = (
                        "双杀!"
                        if total_kills_tick == 2 and self._streak_count < 4
                        else f"连破×{max(total_kills_tick, self._streak_count)}!"
                    )
                    self._add_ring(
                        ShockRing(kx, ky, 6.0 * sc, 34.0 * sc, GOLD, 2, 0.0, 0.28, fill_alpha=70)
                    )
                    self._add_popup(
                        ImpactPopup(
                            kx,
                            ky - 48.0 * sc,
                            tag,
                            GOLD,
                            max(14, round(15 * sc)),
                            0.0,
                            0.62,
                            rise=26.0,
                        )
                    )
                    self.trigger_shake(2.4, 0.13)

        # 炉心突破警报：双层猩红冲击波 + 屏幕边缘红闪 + 重度震屏 + 扣血警示
        if frame.events:
            cx, cy = center(core_cell, metrics)
            total_dmg = sum(val for _, val in frame.events)
            self._add_ring(
                ShockRing(
                    float(cx), float(cy), 8.0 * sc, 72.0 * sc, RED, 4, 0.0, 0.42, fill_alpha=110
                )
            )
            self._add_ring(
                ShockRing(
                    float(cx),
                    float(cy),
                    14.0 * sc,
                    108.0 * sc,
                    "#ff9da5",
                    2,
                    0.0,
                    0.50,
                    fill_alpha=0,
                )
            )
            self._spawn_burst(
                float(cx),
                float(cy),
                16,
                RED,
                speed_min=90.0 * sc,
                speed_max=245.0 * sc,
                size_min=2.8 * sc,
                size_max=5.2 * sc,
                duration=0.38,
                shape="taper",
                drag=2.8,
            )
            self._add_popup(
                ImpactPopup(
                    float(cx) - 8.0 * sc,
                    float(cy) - 44.0 * sc,
                    f"-{total_dmg} 核心",
                    RED,
                    max(16, round(19 * sc)),
                    0.0,
                    0.78,
                    rise=30.0,
                )
            )
            self.trigger_shake(6.2, 0.34)
            self.trigger_vignette(120.0, 0.44)

        # 守波全歼胜利礼花与青金冲击波（本拍若发生炉心突破则不叠放庆祝星标）
        if is_final_wave_tick and wave_survived and not frame.events:
            self._trigger_wave_clear_fx(core_cell, metrics)

    def _apply_hit_and_death_vfx(
        self,
        uid: int,
        ukind: int,
        tkind: int,
        tx: float,
        ty: float,
        ang: float,
        dead: bool,
        sc: float,
        *,
        cur_tick: int = 0,
    ) -> bool:
        """按受击单位特性与击杀状态生成清晰反馈；返回本击是否击杀幽影。"""
        if ukind == 2:
            # 紫色幽影：机枪高频锁影触发炽金+品紫强爆；迫击炮触发侧向残影闪避
            self._flashes[uid] = ["#fff2c4" if tkind == 0 else "#f0d8ff", 0.0, 0.12]
            if tkind == 0:
                self._add_ring(
                    ShockRing(tx, ty, 4.0 * sc, 22.0 * sc, GOLD, 2, 0.0, 0.18, fill_alpha=95)
                )
                self._spawn_burst(
                    tx,
                    ty,
                    7,
                    GOLD,
                    speed_min=85.0 * sc,
                    speed_max=195.0 * sc,
                    size_min=2.4 * sc,
                    size_max=4.4 * sc,
                    duration=0.25,
                    shape="taper",
                )
            elif tkind == 2 and not dead:
                # 闪避迫击炮：垂直于炮弹方向的紫色残影虚晃 + 旋涡闪避特效 + 闪炮! 微喊话
                perp_ang = ang + (math.pi * 0.5 if uid % 2 == 0 else -math.pi * 0.5)
                sidestep = 13.0 * sc
                self._add_afterimage(
                    Afterimage(
                        tx + math.cos(perp_ang) * sidestep,
                        ty + math.sin(perp_ang) * sidestep,
                        2,
                        15.0 * sc,
                        VIOLET,
                        0.0,
                        0.32,
                    )
                )
                self._add_sprite_burst(
                    SpriteBurst(
                        tx,
                        ty,
                        ("twirl_02.png",),
                        VIOLET,
                        20.0 * sc,
                        46.0 * sc,
                        0.0,
                        0.28,
                        additive=True,
                        spin_deg=230.0,
                        alpha_peak=220,
                    )
                )
                self._add_sprite_burst(
                    SpriteBurst(
                        tx,
                        ty,
                        ("magic_05.png",),
                        VIOLET,
                        18.0 * sc,
                        40.0 * sc,
                        0.0,
                        0.26,
                        additive=True,
                        spin_deg=-160.0,
                        alpha_peak=195,
                    )
                )
                self._add_ring(
                    ShockRing(tx, ty, 6.0 * sc, 20.0 * sc, VIOLET, 1, 0.0, 0.20, fill_alpha=35)
                )
                if (
                    uid not in self._shadow_dodge_bark_units
                    and cur_tick - self._last_dodge_bark_tick >= 2
                ):
                    self._shadow_dodge_bark_units.add(uid)
                    self._last_dodge_bark_tick = cur_tick
                    self._add_bark(tx, ty - 24.0 * sc, "闪炮!", "#e5c7ff", sc)
                    self.push_tactical_call(cur_tick, "幽影相位闪避迫击炮轰炸", "#d4a6ff")
            self._spawn_burst(
                tx,
                ty,
                6,
                VIOLET,
                speed_min=60.0 * sc,
                speed_max=165.0 * sc,
                size_min=2.2 * sc,
                size_max=4.0 * sc,
                duration=0.24,
                shape="shard",
            )
        elif ukind == 1 and tkind != 1:
            # 重甲被非破甲命中：正面能量护盾弧光格挡 + 护盾高光 + 金属跳弹 + 硬扛!
            self._flashes[uid] = ["#cfe8ff", 0.0, 0.09]
            self._add_shield_arc(ShieldArc(tx, ty, ang + math.pi, 18.0 * sc, "#8bd6ff", 0.0, 0.26))
            self._add_sprite_burst(
                SpriteBurst(
                    tx - math.cos(ang) * 8.0 * sc,
                    ty - math.sin(ang) * 8.0 * sc,
                    ("light_02.png",),
                    "#8bd6ff",
                    18.0 * sc,
                    38.0 * sc,
                    0.0,
                    0.18,
                    additive=True,
                    alpha_peak=185,
                )
            )
            self._spawn_burst(
                tx,
                ty,
                8,
                "#b8dcff",
                speed_min=85.0 * sc,
                speed_max=180.0 * sc,
                size_min=2.0 * sc,
                size_max=3.8 * sc,
                duration=0.20,
                shape="taper",
                angle_center=ang + math.pi,
                spread=1.9,
            )
            if not dead:
                last_angry = self._heavy_angry_tick.get(uid, -10)
                if cur_tick - last_angry >= 4:
                    self._heavy_angry_tick[uid] = cur_tick
                    self._add_emote(
                        EmoteBubble(
                            tx,
                            ty - 24.0 * sc,
                            ("emote_faceAngry.png",),
                            0.0,
                            0.52,
                            sc * 0.96,
                            bob_amp=2.6,
                            unit_id=uid,
                        )
                    )
                if cur_tick - self._last_armor_bark_tick >= 3:
                    self._last_armor_bark_tick = cur_tick
                    self._add_bark(tx, ty - 26.0 * sc, "硬扛!", "#8bd6ff", sc)
                    self.push_tactical_call(cur_tick, "重甲正面硬扛，吸收防线火力", "#8bd6ff")
        elif ukind == 1 and tkind == 1:
            # 狙击破甲重创重甲：电青+金色双重破甲爆环、高光辉光与破甲! 提示
            self._flashes[uid] = ["#ffffff", 0.0, 0.13]
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("light_02.png",),
                    GOLD,
                    22.0 * sc,
                    56.0 * sc,
                    0.0,
                    0.22,
                    additive=True,
                    alpha_peak=210,
                )
            )
            self._add_ring(
                ShockRing(tx, ty, 4.0 * sc, 28.0 * sc, GOLD, 3, 0.0, 0.22, fill_alpha=120)
            )
            self._add_ring(ShockRing(tx, ty, 3.0 * sc, 22.0 * sc, CYAN, 2, 0.0, 0.18, fill_alpha=0))
            self._spawn_burst(
                tx,
                ty,
                12,
                GOLD,
                speed_min=95.0 * sc,
                speed_max=235.0 * sc,
                size_min=2.6 * sc,
                size_max=4.8 * sc,
                duration=0.28,
                shape="taper",
            )
            if cur_tick - self._last_pierce_bark_tick >= 3:
                self._last_pierce_bark_tick = cur_tick
                self._add_bark(tx, ty - 26.0 * sc, "破甲!", GOLD, sc)
        else:
            self._flashes[uid] = ["#ffffff", 0.0, 0.09]

        if not dead:
            return False

        col = ENEMY[ukind] if 0 <= ukind < len(ENEMY) else ORANGE
        # A3/B4 阵亡定向击飞残片（沿来弹方向抛出带重力微弹跳）+ 阵亡微烟云
        debris_cnt = 8 if ukind == 1 else (6 if ukind == 2 else 5)
        self._spawn_burst(
            tx,
            ty,
            debris_cnt,
            col,
            speed_min=115.0 * sc,
            speed_max=255.0 * sc,
            size_min=2.4 * sc,
            size_max=4.6 * sc,
            duration=0.46,
            shape="chunk",
            angle_center=ang,
            spread=1.15,
            drag=1.1,
            gravity=390.0 * sc,
            bounce_y=ty + 14.0 * sc,
        )
        self._add_dust(
            DustPuff(
                x=tx,
                y=ty,
                vx=math.cos(ang) * 24.0 * sc,
                vy=-16.0 * sc,
                r0=6.0 * sc,
                r1=18.0 * sc,
                color="#beb6ae" if ukind != 2 else "#a784cf",
                alpha_peak=108,
                age=0.0,
                duration=0.42,
                layer="under",
            )
        )
        if ukind == 2:
            # 幽影击杀：旋转魔环 + 星芒闪爆 + 紫白碎屑
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("magic_05.png",),
                    VIOLET,
                    22.0 * sc,
                    60.0 * sc,
                    0.0,
                    0.34,
                    additive=True,
                    spin_deg=210.0,
                    alpha_peak=235,
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("star_08.png",),
                    "#f0dbff",
                    16.0 * sc,
                    50.0 * sc,
                    0.0,
                    0.26,
                    additive=True,
                    rotate_deg=self._rng.uniform(0.0, 90.0),
                    alpha_peak=240,
                )
            )
            self._add_ring(
                ShockRing(tx, ty, 4.0 * sc, 34.0 * sc, VIOLET, 3, 0.0, 0.32, fill_alpha=120)
            )
            self._spawn_burst(
                tx,
                ty,
                14,
                VIOLET,
                speed_min=85.0 * sc,
                speed_max=230.0 * sc,
                size_min=2.8 * sc,
                size_max=5.2 * sc,
                duration=0.36,
                shape="shard",
                drag=3.0,
            )
            return True

        if ukind == 1:
            # 重甲击杀：二段装甲解体大爆炸（辉光+白热闪光 + 0.05s 延迟火球与浓烟 + 双重冲击波 + 强震屏）
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("light_02.png",),
                    "#ffcf78",
                    42.0 * sc,
                    92.0 * sc,
                    0.0,
                    0.24,
                    additive=True,
                    alpha_peak=205,
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("flash_00.png",),
                    "#fff2c4",
                    34.0 * sc,
                    66.0 * sc,
                    0.0,
                    0.16,
                    additive=True,
                    rotate_deg=self._rng.uniform(0.0, 360.0),
                    alpha_peak=250,
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("spark_04.png",),
                    GOLD,
                    22.0 * sc,
                    64.0 * sc,
                    0.0,
                    0.24,
                    additive=True,
                    rotate_deg=self._rng.uniform(0.0, 360.0),
                    alpha_peak=240,
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    (
                        "explosion_00.png",
                        "explosion_01.png",
                        "explosion_02.png",
                        "explosion_03.png",
                        "explosion_04.png",
                        "explosion_05.png",
                    ),
                    None,
                    44.0 * sc,
                    92.0 * sc,
                    -0.05,
                    0.45,
                    rotate_deg=self._rng.uniform(-25.0, 25.0),
                    alpha_peak=250,
                    triggered=False,
                    on_trigger_sparks=ORANGE,
                    on_trigger_scale=sc * 1.35,
                )
            )
            self._add_sprite_burst(
                SpriteBurst(
                    tx,
                    ty,
                    ("smoke_04.png",),
                    "#d7ccc2",
                    28.0 * sc,
                    68.0 * sc,
                    -0.05,
                    0.56,
                    vy=-28.0 * sc,
                    spin_deg=35.0,
                    alpha_peak=155,
                )
            )
            self._add_ring(
                ShockRing(tx, ty, 6.0 * sc, 52.0 * sc, ORANGE, 4, 0.0, 0.36, fill_alpha=105)
            )
            self._spawn_burst(
                tx,
                ty,
                14,
                GOLD,
                speed_min=85.0 * sc,
                speed_max=230.0 * sc,
                size_min=2.8 * sc,
                size_max=5.2 * sc,
                duration=0.34,
                shape="taper",
                drag=3.0,
            )
            self.trigger_shake(4.0, 0.22)
            return False

        # 斥候击杀：清脆爆闪火花 + 冲击环 + 碎屑
        self._add_sprite_burst(
            SpriteBurst(
                tx,
                ty,
                ("flash_01.png",),
                "#fff0bc",
                18.0 * sc,
                42.0 * sc,
                0.0,
                0.15,
                additive=True,
                rotate_deg=self._rng.uniform(0.0, 360.0),
                alpha_peak=225,
            )
        )
        self._add_sprite_burst(
            SpriteBurst(
                tx,
                ty,
                ("spark_04.png",),
                GOLD,
                14.0 * sc,
                36.0 * sc,
                0.0,
                0.18,
                additive=True,
                rotate_deg=self._rng.uniform(0.0, 360.0),
                alpha_peak=210,
            )
        )
        self._add_ring(ShockRing(tx, ty, 4.0 * sc, 28.0 * sc, GOLD, 2, 0.0, 0.26, fill_alpha=95))
        self._spawn_burst(
            tx,
            ty,
            10,
            col,
            speed_min=70.0 * sc,
            speed_max=200.0 * sc,
            size_min=2.4 * sc,
            size_max=4.8 * sc,
            duration=0.30,
            shape="taper",
            drag=3.2,
        )
        return False

    def update(self, dt: float) -> None:
        """按帧间隔推进所有粒子、精灵爆破、气泡、后坐力、受击闪白、红边暗角与相机震动。"""
        step = max(0.0, float(dt))
        if step <= 0.0:
            return

        if self._shake_t > 0.0:
            self._shake_t = max(0.0, self._shake_t - step)
            if self._shake_t <= 0.0:
                self._shake_amp = 0.0

        if self._vignette_t > 0.0:
            self._vignette_t = max(0.0, self._vignette_t - step)
            if self._vignette_t <= 0.0:
                self._vignette_peak = 0.0

        if self._streak_timer > 0.0:
            self._streak_timer = max(0.0, self._streak_timer - step)
            if self._streak_timer <= 0.0:
                self._streak_count = 0

        # 迫击炮高抛炮弹飞行与落点引爆（浓密炽热烟尾 + 火星尾迹）
        alive_shells: list[MortarShell] = []
        for sh in self.shells:
            sh.age += step
            prog = clamp01(sh.age / max(1e-6, sh.duration))
            if not sh.exploded and self._rng.random() < min(1.0, step * 62.0):
                px = sh.x0 + (sh.x1 - sh.x0) * prog
                py = sh.y0 + (sh.y1 - sh.y0) * prog - math.sin(prog * math.pi) * sh.arc_h
                self._add_dust(
                    DustPuff(
                        x=px + self._rng.uniform(-2.0, 2.0) * sh.scale,
                        y=py + self._rng.uniform(-2.0, 2.0) * sh.scale,
                        vx=self._rng.uniform(-12.0, 12.0) * sh.scale,
                        vy=self._rng.uniform(-20.0, -6.0) * sh.scale,
                        r0=3.2 * sh.scale,
                        r1=10.5 * sh.scale,
                        color="#cfc0b0",
                        alpha_peak=128,
                        age=0.0,
                        duration=0.34,
                        layer="over",
                    )
                )
                self._add_spark(
                    Spark(
                        px,
                        py,
                        self._rng.uniform(-18.0, 18.0),
                        self._rng.uniform(-22.0, 12.0),
                        GOLD if self._rng.random() < 0.55 else ORANGE,
                        2.5 * sh.scale,
                        0.0,
                        0.22,
                        "dot",
                        drag=1.8,
                    )
                )
            if sh.age >= sh.duration:
                if not sh.exploded:
                    sh.exploded = True
                    self._explode_mortar(sh)
            else:
                alive_shells.append(sh)
        self.shells = alive_shells

        # 精灵爆破（支持 delay < 0 起步的连锁二段引爆与延迟火花触发）
        alive_bursts: list[SpriteBurst] = []
        for sb in self.sprite_bursts:
            sb.age += step
            if sb.age >= 0.0:
                sb.y += sb.vy * step
                sb.rotate_deg += sb.spin_deg * step
                if not sb.triggered:
                    sb.triggered = True
                    if sb.on_trigger_sparks:
                        self._spawn_burst(
                            sb.x,
                            sb.y,
                            9,
                            sb.on_trigger_sparks,
                            speed_min=75.0 * sb.on_trigger_scale,
                            speed_max=205.0 * sb.on_trigger_scale,
                            size_min=2.4 * sb.on_trigger_scale,
                            size_max=4.8 * sb.on_trigger_scale,
                            duration=0.30,
                            shape="taper",
                            drag=3.1,
                        )
            if sb.age < sb.duration:
                alive_bursts.append(sb)
        self.sprite_bursts = alive_bursts

        for b in self.beams:
            b.age += step
        self.beams = [b for b in self.beams if b.age < b.duration]

        for r in self.rings:
            r.age += step
        self.rings = [r for r in self.rings if r.age < r.duration]

        for sc_mark in self.scorches:
            sc_mark.age += step
        self.scorches = [sc_mark for sc_mark in self.scorches if sc_mark.age < sc_mark.duration]

        for sp in self.sparks:
            sp.age += step
            if sp.age < 0.0:
                continue
            damp = max(0.0, 1.0 - sp.drag * step)
            sp.vx *= damp
            sp.vy = sp.vy * damp + sp.gravity * step
            sp.x += sp.vx * step
            sp.y += sp.vy * step
            if sp.bounce_y is not None and sp.y > sp.bounce_y and sp.vy > 0.0:
                sp.y = sp.bounce_y
                sp.vy = -sp.vy * 0.45
                sp.vx *= 0.72
        self.sparks = [sp for sp in self.sparks if sp.age < sp.duration]

        for cas in self.casings:
            cas.age += step
            if cas.age < 0.0:
                continue
            cas.vy += 680.0 * cas.scale * step
            cas.x += cas.vx * step
            cas.y += cas.vy * step
            cas.angle += cas.spin * step
            if cas.y > cas.floor_y and cas.vy > 0.0:
                cas.y = cas.floor_y
                cas.vy = -cas.vy * 0.42
                cas.vx *= 0.64
                cas.spin *= 0.52
                cas.bounced = True
        self.casings = [cas for cas in self.casings if cas.age < cas.duration]

        for df in self.dust:
            df.age += step
            if df.age < 0.0:
                continue
            df.vx *= max(0.0, 1.0 - 1.8 * step)
            df.vy *= max(0.0, 1.0 - 1.4 * step)
            df.x += df.vx * step
            df.y += df.vy * step
        self.dust = [df for df in self.dust if df.age < df.duration]

        for pop in self.popups:
            pop.age += step
        self.popups = [pop for pop in self.popups if pop.age < pop.duration]

        for arc in self.shield_arcs:
            arc.age += step
        self.shield_arcs = [arc for arc in self.shield_arcs if arc.age < arc.duration]

        for ghost in self.afterimages:
            ghost.age += step
        self.afterimages = [ghost for ghost in self.afterimages if ghost.age < ghost.duration]

        for em in self.emotes:
            em.age += step
        self.emotes = [em for em in self.emotes if em.age < em.duration]

        for lk in self.rally_links:
            lk.age += step
        self.rally_links = [lk for lk in self.rally_links if lk.age < lk.duration]

        expired_recoils = []
        for cell, data in self._recoils.items():
            data[2] += step
            if data[2] >= data[3]:
                expired_recoils.append(cell)
        for cell in expired_recoils:
            del self._recoils[cell]

        expired_muzzles = []
        for cell, data in self._muzzle_flashes.items():
            data[0] += step
            if data[0] >= data[1]:
                expired_muzzles.append(cell)
        for cell in expired_muzzles:
            del self._muzzle_flashes[cell]

        expired_flashes = []
        for uid, data in self._flashes.items():
            data[1] += step
            if data[1] >= data[2]:
                expired_flashes.append(uid)
        for uid in expired_flashes:
            del self._flashes[uid]

        expired_kbs = []
        for uid, data in self._hit_knockbacks.items():
            data[2] += step
            if data[2] >= data[3]:
                expired_kbs.append(uid)
        for uid in expired_kbs:
            del self._hit_knockbacks[uid]

    def tower_aim(self, cell: Cell) -> float | None:
        """返回该塔最近一次开火的瞄准弧度（供 art.tower 旋转炮管）。"""
        return self._aim_angles.get(cell)

    def tower_recoil(self, cell: Cell) -> float:
        """返回该塔当前的归一化后坐力强度 [0.0..1.0]（供 art.tower 炮管缩回）。"""
        data = self._recoils.get(cell)
        if data is None:
            return 0.0
        _, _, age, dur = data
        t = clamp01(age / max(1e-6, dur))
        return (1.0 - ease_out_cubic(t)) if t > 0.18 else (t / 0.18)

    def tower_flash(self, cell: Cell) -> float:
        """返回该塔当前的枪口闪光强度 [0.0..1.0]（供 art.tower 炮口火光）。"""
        data = self._muzzle_flashes.get(cell)
        if data is None:
            return 0.0
        age, dur = data
        return max(0.0, 1.0 - age / max(1e-6, dur))

    def unit_flash_strength(self, unit_id: int) -> float:
        """返回该受击单位的归一化受击闪白强度 [0.0..1.0]（供 art.enemy 渲染白闪）。"""
        data = self._flashes.get(unit_id)
        if data is None:
            return 0.0
        _, age, dur = data
        return max(0.0, 1.0 - age / max(1e-6, dur))

    def unit_hit_offset(self, unit_id: int) -> tuple[int, int]:
        """返回受击单位的瞬时击退顿挫像素偏移 (dx, dy)，迅速回弹归零。"""
        data = self._hit_knockbacks.get(unit_id)
        if data is None:
            return (0, 0)
        dx, dy, age, dur = data
        t = clamp01(age / max(1e-6, dur))
        factor = (1.0 - ease_out_cubic(t)) if t > 0.22 else (t / 0.22)
        return (round(dx * factor), round(dy * factor))

    def tower_offset(self, cell: Cell) -> tuple[int, int]:
        """返回开火塔的后坐力偏移像素 (dx, dy)，迅速回弹归零。"""
        data = self._recoils.get(cell)
        if data is None:
            return (0, 0)
        dx, dy, age, dur = data
        t = clamp01(age / max(1e-6, dur))
        factor = (1.0 - ease_out_cubic(t)) if t > 0.18 else (t / 0.18)
        return (round(dx * factor), round(dy * factor))

    def unit_flash(self, unit_id: int) -> tuple[str, float] | None:
        """返回受击单位的瞬时闪白颜色与强度 (0..1)。"""
        data = self._flashes.get(unit_id)
        if data is None:
            return None
        col, age, dur = data
        strength = max(0.0, 1.0 - age / max(1e-6, dur))
        return (col, strength)

    def shake_offset(self) -> tuple[int, int]:
        """返回当前阻尼相机震动偏移 (dx, dy)。"""
        if self._shake_t <= 0.0 or self._shake_amp <= 0.0:
            return (0, 0)
        decay = clamp01(self._shake_t / max(1e-6, self._shake_dur))
        amp = self._shake_amp * decay * decay
        dx = round(math.sin(self._shake_t * 92.0) * amp)
        dy = round(math.cos(self._shake_t * 74.0) * amp * 0.72)
        return (dx, dy)

    def draw_under_units(self, surface: pg.Surface) -> None:
        """在敌军图层之下绘制爆炸余烬焦痕、行军扬尘、战术集结虚线连线与幽影残影。"""
        # 1. 地面焦痕 + 发光余烬核心（优先使用 Kenney scorch_01.png，缺失时回退圆形）
        for sc_mark in self.scorches:
            t = clamp01(sc_mark.age / max(1e-6, sc_mark.duration))
            alpha = int(185 * (1.0 - t))
            if alpha <= 4:
                continue
            rad = max(8, round(sc_mark.radius))
            spr = _tinted_sprite("vfx", "scorch_01.png", rad * 2, "#1c1310")
            if spr is not None:
                copy = spr.copy()
                copy.set_alpha(alpha)
                surface.blit(copy, (round(sc_mark.x) - rad, round(sc_mark.y) - rad))
            else:
                layer = pg.Surface((rad * 2 + 4, rad * 2 + 4), pg.SRCALPHA)
                pg.draw.circle(layer, (18, 12, 10, min(115, alpha)), (rad + 2, rad + 2), rad)
                surface.blit(layer, (round(sc_mark.x) - rad - 2, round(sc_mark.y) - rad - 2))
            if sc_mark.glow and t < 0.72:
                glow_t = 1.0 - t / 0.72
                g_rad = max(4, round(rad * 0.56))
                g_layer = pg.Surface((g_rad * 2 + 4, g_rad * 2 + 4), pg.SRCALPHA)
                c = g_rad + 2
                pg.draw.circle(g_layer, (*_rgb(ORANGE), int(115 * glow_t * glow_t)), (c, c), g_rad)
                pg.draw.circle(
                    g_layer, (*_rgb(GOLD), int(145 * glow_t * glow_t)), (c, c), max(2, g_rad // 2)
                )
                surface.blit(g_layer, (round(sc_mark.x) - c, round(sc_mark.y) - c))

        # 1b. 行军尘土与阵亡微烟（位于敌军脚下）
        for df in self.dust:
            if df.layer != "under" or df.age < 0.0:
                continue
            t = clamp01(df.age / max(1e-6, df.duration))
            alpha = int(df.alpha_peak * (1.0 - t) * (1.0 - t * 0.4))
            if alpha <= 5:
                continue
            rad = max(2, round(df.r0 + (df.r1 - df.r0) * ease_out_cubic(t)))
            layer = pg.Surface((rad * 2 + 2, rad * 2 + 2), pg.SRCALPHA)
            pg.draw.circle(layer, (*_rgb(df.color), alpha), (rad + 1, rad + 1), rad)
            surface.blit(layer, (round(df.x) - rad - 1, round(df.y) - rad - 1))

        # 2. 射程外集结战术虚线连线（等待小兵 -> 正在赶来的同组重甲/队友）
        for lk in self.rally_links:
            t = clamp01(lk.age / max(1e-6, lk.duration))
            alpha = int(190 * (1.0 - t * 0.65))
            if alpha <= 10:
                continue
            dx, dy = lk.x1 - lk.x0, lk.y1 - lk.y0
            dist_px = math.hypot(dx, dy)
            if dist_px < 6.0:
                continue
            min_x = int(min(lk.x0, lk.x1)) - 8
            min_y = int(min(lk.y0, lk.y1)) - 8
            bw = max(16, int(abs(dx)) + 16)
            bh = max(16, int(abs(dy)) + 16)
            layer = pg.Surface((bw, bh), pg.SRCALPHA)
            ux, uy = dx / dist_px, dy / dist_px
            dash = 8.0
            gap = 6.0
            phase_off = (lk.age * 36.0) % (dash + gap)
            pos = phase_off
            rgb = _rgb(lk.color)
            while pos < dist_px:
                end_pos = min(dist_px, pos + dash)
                p0 = (round(lk.x0 + ux * pos - min_x), round(lk.y0 + uy * pos - min_y))
                p1 = (round(lk.x0 + ux * end_pos - min_x), round(lk.y0 + uy * end_pos - min_y))
                pg.draw.line(layer, (*rgb, alpha), p0, p1, 2)
                pos += dash + gap
            # 终点小菱形锚点
            ex, ey = round(lk.x1 - min_x), round(lk.y1 - min_y)
            pg.draw.circle(layer, (*_rgb(GOLD), alpha), (ex, ey), 3)
            surface.blit(layer, (min_x, min_y))

        # 3. 幽影穿障/闪避残影剪影
        for ghost in self.afterimages:
            t = clamp01(ghost.age / max(1e-6, ghost.duration))
            alpha = int(170 * (1.0 - t) * (1.0 - t))
            if alpha <= 6:
                continue
            rad = max(6, round(ghost.radius * (0.95 + 0.25 * t)))
            layer = pg.Surface((rad * 2 + 6, rad * 2 + 6), pg.SRCALPHA)
            c = rad + 3
            rgb = _rgb(ghost.color)
            pts = [(c, c - rad), (c + rad, c), (c, c + rad), (c - rad, c)]
            pg.draw.polygon(layer, (*rgb, alpha // 2), pts)
            pg.draw.polygon(layer, (*rgb, alpha), pts, 2)
            surface.blit(layer, (round(ghost.x) - c, round(ghost.y) - c))

    def draw_over_units(self, surface: pg.Surface) -> None:
        """在敌军图层之上绘制弹道、炮弹、CC0 精灵爆破、护盾弧、冲击波、火花与战术气泡。"""
        # 0. 上层漂浮战地硝烟、炮弹烟尾与狙击电离轨迹
        for df in self.dust:
            if df.layer != "over" or df.age < 0.0:
                continue
            t = clamp01(df.age / max(1e-6, df.duration))
            alpha = int(df.alpha_peak * (1.0 - t))
            if alpha <= 5:
                continue
            rad = max(2, round(df.r0 + (df.r1 - df.r0) * ease_out_cubic(t)))
            layer = pg.Surface((rad * 2 + 2, rad * 2 + 2), pg.SRCALPHA)
            pg.draw.circle(layer, (*_rgb(df.color), alpha), (rad + 1, rad + 1), rad)
            surface.blit(layer, (round(df.x) - rad - 1, round(df.y) - rad - 1))

        # 1. 弹道、激光瞄准锁线与狙击轨炮光束
        for b in self.beams:
            if b.age < 0.0:
                continue
            t = clamp01(b.age / max(1e-6, b.duration))
            fade = 1.0 - ease_out_cubic(t)
            if fade <= 0.02:
                continue
            if b.style == "mg":
                head_t = min(1.0, t * 2.15)
                tail_t = max(0.0, head_t - 0.56)
                hx = b.x0 + (b.x1 - b.x0) * head_t
                hy = b.y0 + (b.y1 - b.y0) * head_t
                tx = b.x0 + (b.x1 - b.x0) * tail_t
                ty = b.y0 + (b.y1 - b.y0) * tail_t
                w_out = max(2, round(b.width * (0.65 + 0.5 * fade)))
                pg.draw.line(
                    surface, _rgb(b.color), (round(tx), round(ty)), (round(hx), round(hy)), w_out
                )
                pg.draw.line(
                    surface, _rgb(b.core_color), (round(tx), round(ty)), (round(hx), round(hy)), 1
                )
                pg.draw.circle(surface, _rgb(b.core_color), (round(hx), round(hy)), max(2, w_out))
            elif b.style == "laser":
                min_x = int(min(b.x0, b.x1)) - 8
                min_y = int(min(b.y0, b.y1)) - 8
                bw = max(16, int(abs(b.x1 - b.x0)) + 16)
                bh = max(16, int(abs(b.y1 - b.y0)) + 16)
                layer = pg.Surface((bw, bh), pg.SRCALPHA)
                p0 = (round(b.x0 - min_x), round(b.y0 - min_y))
                p1 = (round(b.x1 - min_x), round(b.y1 - min_y))
                pg.draw.line(layer, (*_rgb(b.color), int(210 * (0.4 + 0.6 * fade))), p0, p1, 2)
                pg.draw.line(layer, (255, 255, 255, int(225 * fade)), p0, p1, 1)
                pg.draw.circle(layer, (*_rgb(b.color), 235), p1, 4)
                pg.draw.circle(layer, (255, 255, 255, 245), p1, 2)
                surface.blit(layer, (min_x, min_y))
            else:
                min_x = int(min(b.x0, b.x1)) - 14
                min_y = int(min(b.y0, b.y1)) - 14
                bw = max(28, int(abs(b.x1 - b.x0)) + 28)
                bh = max(28, int(abs(b.y1 - b.y0)) + 28)
                layer = pg.Surface((bw, bh), pg.SRCALPHA)
                p0 = (round(b.x0 - min_x), round(b.y0 - min_y))
                p1 = (round(b.x1 - min_x), round(b.y1 - min_y))
                outer_w = max(2, round((b.width + 5.0) * fade))
                mid_w = max(1, round(b.width * fade))
                pg.draw.line(layer, (*_rgb(b.color), int(135 * fade)), p0, p1, outer_w)
                pg.draw.line(layer, (*_rgb(b.color), int(235 * fade)), p0, p1, mid_w)
                if fade > 0.20:
                    pg.draw.line(
                        layer, (*_rgb(b.core_color), int(250 * fade)), p0, p1, max(1, mid_w // 2)
                    )
                surface.blit(layer, (min_x, min_y))

        # 2. 高抛迫击炮弹 + 落点收缩猩红预瞄靶心圈
        for sh in self.shells:
            prog = clamp01(sh.age / max(1e-6, sh.duration))
            # 落点收缩猩红靶心预瞄环与十字刻度
            ret_r0 = max(36.0, (18.0 + 22.0 * MORTAR_SPLASH_RADIUS) * sh.scale)
            ret_r = max(10, round(ret_r0 * (1.0 - 0.58 * prog)))
            ret_pad = 8
            ret_surf = pg.Surface((ret_r * 2 + ret_pad * 2, ret_r * 2 + ret_pad * 2), pg.SRCALPHA)
            rc = ret_r + ret_pad
            fill_a = int(34 + 42 * prog)
            ring_a = int(165 + 75 * prog)
            pg.draw.circle(ret_surf, (255, 59, 78, fill_a), (rc, rc), ret_r)
            pg.draw.circle(ret_surf, (255, 78, 92, ring_a), (rc, rc), ret_r, 2)
            tick_len = max(4, round(6 * sh.scale))
            pg.draw.line(
                ret_surf,
                (255, 220, 180, ring_a),
                (rc - ret_r - 2, rc),
                (rc - ret_r + tick_len, rc),
                2,
            )
            pg.draw.line(
                ret_surf,
                (255, 220, 180, ring_a),
                (rc + ret_r - tick_len, rc),
                (rc + ret_r + 2, rc),
                2,
            )
            pg.draw.line(
                ret_surf,
                (255, 220, 180, ring_a),
                (rc, rc - ret_r - 2),
                (rc, rc - ret_r + tick_len),
                2,
            )
            pg.draw.line(
                ret_surf,
                (255, 220, 180, ring_a),
                (rc, rc + ret_r - tick_len),
                (rc, rc + ret_r + 2),
                2,
            )
            pg.draw.circle(ret_surf, (255, 235, 190, ring_a), (rc, rc), max(2, round(3 * sh.scale)))
            surface.blit(ret_surf, (round(sh.x1) - rc, round(sh.y1) - rc))

            gx = sh.x0 + (sh.x1 - sh.x0) * prog
            gy = sh.y0 + (sh.y1 - sh.y0) * prog
            arc_y = gy - math.sin(prog * math.pi) * sh.arc_h
            sh_r = max(3, round(5 * sh.scale))
            shadow = pg.Surface((sh_r * 2 + 2, sh_r * 2 + 2), pg.SRCALPHA)
            pg.draw.circle(shadow, (8, 12, 18, 110), (sh_r + 1, sh_r + 1), sh_r)
            surface.blit(shadow, (round(gx) - sh_r - 1, round(gy) - sh_r - 1))
            rad = max(3, round((4.8 + 1.6 * math.sin(prog * math.pi)) * sh.scale))
            pg.draw.circle(surface, _rgb(ORANGE), (round(gx), round(arc_y)), rad + 2)
            pg.draw.circle(surface, _rgb(GOLD), (round(gx), round(arc_y)), rad)
            pg.draw.circle(surface, (255, 250, 232), (round(gx), round(arc_y)), max(1, rad - 2))

        # 2b. 机枪塔侧抛旋转黄铜弹壳
        for cas in self.casings:
            if cas.age < 0.0:
                continue
            t = clamp01(cas.age / max(1e-6, cas.duration))
            fade = 1.0 if t < 0.65 else max(0.0, 1.0 - (t - 0.65) / 0.35)
            if fade <= 0.05:
                continue
            half_l = max(2.0, 3.0 * cas.scale)
            ca, sa = math.cos(cas.angle), math.sin(cas.angle)
            p0 = (round(cas.x - ca * half_l), round(cas.y - sa * half_l))
            p1 = (round(cas.x + ca * half_l), round(cas.y + sa * half_l))
            w_cas = max(2, round(2.2 * cas.scale))
            pg.draw.line(surface, (238, 196, 86), p0, p1, w_cas)
            pg.draw.circle(surface, (255, 245, 196), p1, max(1, w_cas // 2))

        # 3. 冲击波环（枪口环、迫击炮爆破、击杀环、炉心猩红警报环）
        for r in self.rings:
            if r.age < 0.0:
                continue
            t = clamp01(r.age / max(1e-6, r.duration))
            prog = ease_out_cubic(t)
            fade = 1.0 - t
            rad = max(2, round(r.r0 + (r.r1 - r.r0) * prog))
            alpha = int(235 * fade)
            if alpha <= 4:
                continue
            pad = r.width + 4
            layer = pg.Surface((rad * 2 + pad * 2, rad * 2 + pad * 2), pg.SRCALPHA)
            cxy = (rad + pad, rad + pad)
            rgb = _rgb(r.color)
            if r.fill_alpha > 0:
                fa = int(r.fill_alpha * fade * fade)
                if fa > 3:
                    pg.draw.circle(layer, (*rgb, fa), cxy, rad)
            pg.draw.circle(
                layer, (*rgb, alpha), cxy, rad, max(1, round(r.width * (0.5 + 0.5 * fade)))
            )
            surface.blit(layer, (round(r.x) - rad - pad, round(r.y) - rad - pad))

        # 4. CC0 Kenney 序列帧爆炸 / 闪光 / 烟羽 / 准星 / 星芒 / 魔法环
        for sb in self.sprite_bursts:
            if sb.age < 0.0:
                continue
            t = clamp01(sb.age / max(1e-6, sb.duration))
            prog = ease_out_cubic(t)
            fade = 1.0 - t
            size = max(8, round(sb.size0 + (sb.size1 - sb.size0) * prog))
            idx = min(len(sb.frames) - 1, int(t * len(sb.frames)))
            # 量化尺寸至 4px 桶以极大提升缓存命中率
            cache_sz = max(8, ((size + 3) // 4) * 4)
            spr = _tinted_sprite("vfx", sb.frames[idx], cache_sz, sb.color)
            if spr is None:
                continue
            draw_spr = spr
            if abs(sb.rotate_deg) > 1.0:
                draw_spr = pg.transform.rotate(draw_spr, sb.rotate_deg)
            alpha = int(sb.alpha_peak * (fade**0.85))
            if alpha <= 6:
                continue
            if sb.additive:
                # 兼容 24/32-bit 目标 surface：预乘衰减强度并用 BLEND_RGB_ADD 叠加发光
                glow_spr = draw_spr.copy()
                mult = max(0, min(255, alpha))
                glow_spr.fill((mult, mult, mult, 255), special_flags=pg.BLEND_RGBA_MULT)
                surface.blit(
                    glow_spr,
                    glow_spr.get_rect(center=(round(sb.x), round(sb.y))),
                    special_flags=pg.BLEND_RGB_ADD,
                )
            else:
                alpha_spr = draw_spr.copy()
                alpha_spr.set_alpha(alpha)
                surface.blit(alpha_spr, alpha_spr.get_rect(center=(round(sb.x), round(sb.y))))

        # 5. 重甲正面能量护盾弧光
        for arc in self.shield_arcs:
            t = clamp01(arc.age / max(1e-6, arc.duration))
            alpha = int(235 * (1.0 - t))
            if alpha <= 8:
                continue
            rad = max(10, round(arc.radius + 5.0 * t))
            pad = 6
            layer = pg.Surface((rad * 2 + pad * 2, rad * 2 + pad * 2), pg.SRCALPHA)
            c = rad + pad
            rect = pg.Rect(c - rad, c - rad, rad * 2, rad * 2)
            # pygame draw.arc 为逆时针数学角（y 向上），这里取屏幕角相反数居中于来弹方向
            center_math = -arc.angle
            span = 1.65
            rgb = _rgb(arc.color)
            pg.draw.arc(
                layer, (*rgb, alpha), rect, center_math - span * 0.5, center_math + span * 0.5, 4
            )
            pg.draw.arc(
                layer,
                (235, 248, 255, alpha),
                rect.inflate(-3, -3),
                center_math - span * 0.4,
                center_math + span * 0.4,
                2,
            )
            surface.blit(layer, (round(arc.x) - c, round(arc.y) - c))

        # 6. 弹片 / 跳弹火花 / 重力飞石碎块 / DaFluffyPotato 风格锥形钻石火花
        for sp in self.sparks:
            if sp.age < 0.0:
                continue
            t = clamp01(sp.age / max(1e-6, sp.duration))
            fade = 1.0 - t
            if fade <= 0.05:
                continue
            rgb = _rgb(sp.color)
            ix, iy = round(sp.x), round(sp.y)
            sz = max(1.0, sp.size * (0.45 + 0.55 * fade))
            if sp.shape == "taper":
                spd = math.hypot(sp.vx, sp.vy)
                if spd < 1.0:
                    pg.draw.circle(surface, rgb, (ix, iy), max(1, round(sz * 0.5)))
                    continue
                ux, uy = sp.vx / spd, sp.vy / spd
                px, py = -uy, ux
                head_len = max(3.5, sz * 2.2)
                tail_len = max(5.0, sz * 3.6)
                wing = max(1.2, sz * 0.65)
                pts = [
                    (round(sp.x + ux * head_len), round(sp.y + uy * head_len)),
                    (round(sp.x + px * wing), round(sp.y + py * wing)),
                    (round(sp.x - ux * tail_len), round(sp.y - uy * tail_len)),
                    (round(sp.x - px * wing), round(sp.y - py * wing)),
                ]
                pg.draw.polygon(surface, rgb, pts)
            elif sp.shape == "chunk":
                r_i = max(2, round(sz))
                pts = [
                    (ix - r_i, iy - max(1, r_i // 2)),
                    (ix + max(1, r_i // 2), iy - r_i),
                    (ix + r_i, iy + max(1, r_i // 3)),
                    (ix - max(1, r_i // 3), iy + r_i),
                ]
                pg.draw.polygon(surface, rgb, pts)
                pg.draw.polygon(surface, (255, 240, 200), pts, 1)
            elif sp.shape == "line":
                tx = round(sp.x - sp.vx * 0.032)
                ty = round(sp.y - sp.vy * 0.032)
                pg.draw.line(surface, rgb, (tx, ty), (ix, iy), max(1, round(sz * 0.7)))
            elif sp.shape == "shard":
                r_i = max(2, round(sz))
                pts = [(ix, iy - r_i), (ix + r_i, iy), (ix, iy + r_i), (ix - r_i, iy)]
                pg.draw.polygon(surface, rgb, pts)
            else:
                pg.draw.circle(surface, rgb, (ix, iy), max(1, round(sz)))

        # 7. 智能体头顶 Kenney CC0 战术气泡（? / ... / ! / 💡 / 🌀）
        for em in self.emotes:
            t = clamp01(em.age / max(1e-6, em.duration))
            pop_in = (
                1.0 + 0.25 * math.sin(min(1.0, em.age / 0.12) * math.pi) if em.age < 0.12 else 1.0
            )
            fade = 1.0 if t < 0.72 else max(0.0, 1.0 - (t - 0.72) / 0.28)
            if fade <= 0.05:
                continue
            name_idx = int(em.age * em.fps) % len(em.emote_names)
            base_sz = max(18, round(24 * em.scale * pop_in))
            cache_sz = max(16, ((base_sz + 3) // 4) * 4)
            spr = _tinted_sprite("emotes", em.emote_names[name_idx], cache_sz, None)
            if spr is None:
                continue
            bob = math.sin(em.age * math.tau * 2.0) * em.bob_amp
            draw_spr = spr if fade >= 0.98 else spr.copy()
            if fade < 0.98:
                draw_spr.set_alpha(int(255 * fade))
            ex = round(em.x)
            ey = round(em.y - 6.0 * ease_out_cubic(min(1.0, em.age / 0.18)) + bob)
            surface.blit(draw_spr, draw_spr.get_rect(midbottom=(ex, ey)))

        # 8. 醒目战场警示浮字与带深色底衬的战术微喊话（如 -3 核心 / 双杀! / 影破×2! / 绕火!）
        from .art import label, txt

        for pop in self.popups:
            t = clamp01(pop.age / max(1e-6, pop.duration))
            ry = round(pop.y - pop.rise * ease_out_cubic(t))
            rx = round(pop.x)
            if pop.is_bark:
                fade = 1.0 if t < 0.72 else max(0.0, 1.0 - (t - 0.72) / 0.28)
                if fade <= 0.05:
                    continue
                img = label(pop.text, pop.size, pop.color, True)
                pw, ph = img.get_width() + 12, img.get_height() + 4
                pill = pg.Surface((pw, ph), pg.SRCALPHA)
                pg.draw.rect(
                    pill,
                    (10, 18, 28, int(198 * fade)),
                    (0, 0, pw, ph),
                    border_radius=max(4, ph // 2),
                )
                pg.draw.rect(
                    pill,
                    (*_rgb(pop.color), int(165 * fade)),
                    (0, 0, pw, ph),
                    1,
                    border_radius=max(4, ph // 2),
                )
                draw_img = img if fade >= 0.98 else img.copy()
                if fade < 0.98:
                    draw_img.set_alpha(int(255 * fade))
                pill.blit(draw_img, (6, 2))
                surface.blit(pill, pill.get_rect(center=(rx, ry)))
            else:
                txt(surface, pop.text, rx + 1, ry + 1, pop.size, "#090f17", True, "center")
                txt(surface, pop.text, rx, ry, pop.size, pop.color, True, "center")

    def draw_screen_overlay(self, surface: pg.Surface) -> None:
        """炉心受损时在画布四边绘制短促猩红警报暗角闪烁，不遮挡战场中央。"""
        if self._vignette_t <= 0.0 or self._vignette_peak <= 1.0:
            return
        t = clamp01(self._vignette_t / max(1e-6, self._vignette_dur))
        alpha = int(self._vignette_peak * (t * t))
        if alpha <= 4:
            return
        rgb = _rgb(RED)
        overlay = pg.Surface((W, H), pg.SRCALPHA)
        for step_i, thick in enumerate((26, 16, 9, 4)):
            a = max(2, alpha // (4 - step_i))
            pg.draw.rect(overlay, (*rgb, a), (0, 0, W, H), thick)
        surface.blit(overlay, (0, 0))


__all__ = ["CombatVFX", "clear_vfx_cache", "compute_detour_steps", "tactical_tier"]
