"""战场视觉冲击特效引擎（弹道/激光/迫击炮爆破/护甲跳弹/幽影碎裂/炉心警报震屏）。

完全独立于 simulation.py，仅依据回放 Frame 与渲染帧间隔 dt 驱动瞬态特效，
在 SDL_VIDEODRIVER=dummy 无头环境下保持确定性安全与极低开销。
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pygame as pg

from .art import CYAN, ENEMY, GOLD, ORANGE, RED, VIOLET, H, W, center
from .ui_skin import clamp01, ease_out_cubic

if TYPE_CHECKING:
    from .art import GridMetrics
    from .config import Board, Cell, Team
    from .simulation import Frame

MAX_SPARKS = 140
MAX_BEAMS = 24
MAX_RINGS = 28
MAX_SHELLS = 12
MAX_SCORCHES = 12
MAX_POPUPS = 10


def _rgb(color: str | tuple[int, int, int]) -> tuple[int, int, int]:
    c = pg.Color(color)
    return (c.r, c.g, c.b)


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
    shape: str = "line"  # "line" | "shard" | "dot"
    drag: float = 3.2


@dataclass(slots=True)
class ScorchMark:
    x: float
    y: float
    radius: float
    age: float
    duration: float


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


class CombatVFX:
    """管理一轮战斗播放内的所有瞬态战场特效与屏幕震动/红边警报。"""

    def __init__(self, *, seed: int = 2026):
        self._rng = random.Random(seed)
        self.beams: list[TracerBeam] = []
        self.shells: list[MortarShell] = []
        self.rings: list[ShockRing] = []
        self.sparks: list[Spark] = []
        self.scorches: list[ScorchMark] = []
        self.popups: list[ImpactPopup] = []
        # cell -> [dx, dy, age, duration]
        self._recoils: dict[Cell, list[float]] = {}
        # cell -> aim_angle (radians)
        self._aim_angles: dict[Cell, float] = {}
        # cell -> [age, duration] for muzzle flash
        self._muzzle_flashes: dict[Cell, list[float]] = {}
        # unit_id -> [color, age, duration]
        self._flashes: dict[int, list] = {}
        self._shake_amp: float = 0.0
        self._shake_t: float = 0.0
        self._shake_dur: float = 0.001
        self._vignette_t: float = 0.0
        self._vignette_dur: float = 0.42
        self._vignette_peak: float = 0.0
        self._streak_count: int = 0
        self._streak_timer: float = 0.0

    def reset(self) -> None:
        """清空全部瞬态粒子与震动，供开始播放、重置或拖动时间轴时调用。"""
        self.beams.clear()
        self.shells.clear()
        self.rings.clear()
        self.sparks.clear()
        self.scorches.clear()
        self.popups.clear()
        self._recoils.clear()
        self._aim_angles.clear()
        self._muzzle_flashes.clear()
        self._flashes.clear()
        self._shake_amp = 0.0
        self._shake_t = 0.0
        self._vignette_t = 0.0
        self._vignette_peak = 0.0
        self._streak_count = 0
        self._streak_timer = 0.0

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

    def _add_popup(self, popup: ImpactPopup) -> None:
        if len(self.popups) >= MAX_POPUPS:
            self.popups.pop(0)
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
                    age=0.0,
                    duration=dur,
                    shape=shape,
                    drag=drag,
                )
            )

    def _explode_mortar(self, shell: MortarShell) -> None:
        """迫击炮落地爆发：火球核心 + 双重冲击波环 + 焦痕 + 飞溅余烬 + 轻微震屏。"""
        tx, ty, sc = shell.x1, shell.y1, shell.scale
        self._add_scorch(ScorchMark(tx, ty, max(16.0, 28.0 * sc), 0.0, 0.58))
        # 内层炽热火球 + 外层冲击波环
        self._add_ring(ShockRing(tx, ty, 5.0 * sc, 26.0 * sc, GOLD, 4, 0.0, 0.22, fill_alpha=155))
        self._add_ring(ShockRing(tx, ty, 8.0 * sc, 48.0 * sc, ORANGE, 3, 0.0, 0.34, fill_alpha=52))
        self._add_ring(
            ShockRing(tx, ty, 4.0 * sc, 36.0 * sc, "#fff1c7", 2, 0.0, 0.16, fill_alpha=0)
        )
        self._spawn_burst(
            tx,
            ty,
            14,
            ORANGE,
            speed_min=70.0 * sc,
            speed_max=225.0 * sc,
            size_min=2.6 * sc,
            size_max=5.2 * sc,
            duration=0.38,
            shape="shard",
            drag=3.0,
        )
        self._spawn_burst(
            tx,
            ty,
            8,
            GOLD,
            speed_min=45.0 * sc,
            speed_max=150.0 * sc,
            size_min=2.2 * sc,
            size_max=4.2 * sc,
            duration=0.28,
            shape="dot",
            drag=2.4,
        )
        if shell.splash_count >= 2 or shell.any_kill:
            self.trigger_shake(3.4 if shell.splash_count >= 3 else 2.6, 0.16)

    def on_tick(
        self,
        frame: Frame,
        board: Board,
        team: Team,
        metrics: GridMetrics,
        core_cell: Cell,
    ) -> None:
        """在进入新逻辑拍时解析所有开火、受击、击杀与突破事件并生成对应特效。"""
        sc = metrics.scale
        positions: dict[int, tuple[float, float]] = {}
        kinds: dict[int, int] = {}
        for uid, ukind, cell, _ in frame.before:
            cx, cy = center(cell, metrics)
            positions[uid] = (float(cx), float(cy))
            kinds[uid] = ukind

        # 按迫击炮塔位归并本拍主命中与溅射数，每座迫击炮只飞出一枚高抛炮弹。
        mortar_groups: dict[Cell, list[tuple[int, int, bool]]] = {}
        for pos, uid, hit, dead in frame.shots:
            if pos not in board or uid not in positions:
                continue
            tkind = board[pos]
            if tkind == 2:
                mortar_groups.setdefault(pos, []).append((uid, hit, dead))
                continue

            sx, sy = center(pos, metrics)
            tx, ty = positions[uid]
            ukind = kinds.get(uid, 0)
            dx, dy = tx - sx, ty - sy
            ang = math.atan2(dy, dx) if (dx or dy) else 0.0
            dist_px = max(1.0, math.hypot(dx, dy))
            ux, uy = dx / dist_px, dy / dist_px

            if tkind == 0:
                # 机枪塔：连发火舌 + 双发错峰曳光弹幕 + 枪口星芒 + 轻快后坐力 + 弹片火花
                muzzle_x = sx + ux * 12.0 * sc
                muzzle_y = sy + uy * 12.0 * sc
                perp_x, perp_y = -uy * 2.2 * sc, ux * 2.2 * sc
                self._aim_angles[pos] = ang
                self._muzzle_flashes[pos] = [0.0, 0.11]
                self._recoils[pos] = [-ux * 3.5 * sc, -uy * 3.5 * sc, 0.0, 0.10]
                self._add_beam(
                    TracerBeam(
                        muzzle_x + perp_x,
                        muzzle_y + perp_y,
                        tx + perp_x * 0.5,
                        ty + perp_y * 0.5,
                        GOLD,
                        "#fff8d6",
                        3.2 * sc,
                        0.0,
                        0.12,
                        "mg",
                    )
                )
                self._add_beam(
                    TracerBeam(
                        muzzle_x - perp_x,
                        muzzle_y - perp_y,
                        tx - perp_x * 0.5,
                        ty - perp_y * 0.5,
                        ORANGE,
                        "#fff5cc",
                        2.6 * sc,
                        -0.035,
                        0.13,
                        "mg",
                    )
                )
                self._add_ring(
                    ShockRing(
                        muzzle_x, muzzle_y, 2.0 * sc, 11.5 * sc, GOLD, 2, 0.0, 0.09, fill_alpha=145
                    )
                )
                self._spawn_burst(
                    tx,
                    ty,
                    6,
                    GOLD,
                    speed_min=65.0 * sc,
                    speed_max=155.0 * sc,
                    size_min=1.9 * sc,
                    size_max=3.4 * sc,
                    duration=0.19,
                    shape="line",
                    angle_center=ang + math.pi,
                    spread=1.7,
                )
            elif tkind == 1:
                # 狙击塔：高反差电青/白芯电磁轨光束 + 枪口冲击环 + 明显后坐力 + 贯穿星芒
                muzzle_x = sx + ux * 13.0 * sc
                muzzle_y = sy + uy * 13.0 * sc
                self._aim_angles[pos] = ang
                self._muzzle_flashes[pos] = [0.0, 0.16]
                self._recoils[pos] = [-ux * 5.5 * sc, -uy * 5.5 * sc, 0.0, 0.15]
                self._add_beam(
                    TracerBeam(
                        muzzle_x,
                        muzzle_y,
                        tx + ux * 10.0 * sc,
                        ty + uy * 10.0 * sc,
                        CYAN,
                        "#ffffff",
                        5.2 * sc,
                        0.0,
                        0.28,
                        "sniper",
                    )
                )
                self._add_ring(
                    ShockRing(
                        muzzle_x, muzzle_y, 3.0 * sc, 17.0 * sc, CYAN, 2, 0.0, 0.15, fill_alpha=95
                    )
                )
                self._add_ring(
                    ShockRing(tx, ty, 3.0 * sc, 21.0 * sc, "#d6f6ff", 2, 0.0, 0.19, fill_alpha=110)
                )
                # 贯穿出射火花
                self._spawn_burst(
                    tx,
                    ty,
                    9,
                    CYAN,
                    speed_min=105.0 * sc,
                    speed_max=240.0 * sc,
                    size_min=2.3 * sc,
                    size_max=4.2 * sc,
                    duration=0.25,
                    shape="line",
                    angle_center=ang,
                    spread=0.85,
                )

            self._apply_hit_and_death_vfx(uid, ukind, tkind, tx, ty, ang, dead, sc)

        # 处理迫击炮高抛炮弹与受击/击杀反馈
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
            self._add_ring(
                ShockRing(sx, sy, 3.0 * sc, 15.0 * sc, ORANGE, 2, 0.0, 0.13, fill_alpha=125)
            )
            kill_cnt = sum(1 for _, _, dead in hits if dead)
            any_kill = kill_cnt > 0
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
                        ty - 18.0 * sc,
                        tag,
                        GOLD,
                        max(14, round(16 * sc)),
                        0.0,
                        0.68,
                        rise=30.0,
                    )
                )
            for uid, _, dead in hits:
                if uid in positions:
                    ux_t, uy_t = positions[uid]
                    self._apply_hit_and_death_vfx(
                        uid, kinds.get(uid, 0), 2, ux_t, uy_t, ang, dead, sc
                    )

        # 统计本拍总击杀以触发潮水清屏连杀爽感（若迫击炮已弹出双杀/轰杀则不重复堆叠文字）
        total_kills_tick = sum(1 for _, _, _, dead in frame.shots if dead)
        mortar_multikill = any(
            sum(1 for _, _, dead in hits if dead) >= 2 for hits in mortar_groups.values()
        )
        if total_kills_tick > 0:
            self._streak_count += total_kills_tick
            self._streak_timer = 0.65
            if not mortar_multikill and (total_kills_tick >= 2 or self._streak_count >= 4):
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
                            ky - 20.0 * sc,
                            tag,
                            GOLD,
                            max(14, round(15 * sc)),
                            0.0,
                            0.62,
                            rise=28.0,
                        )
                    )
                    self.trigger_shake(2.2, 0.12)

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
                14,
                RED,
                speed_min=85.0 * sc,
                speed_max=235.0 * sc,
                size_min=2.5 * sc,
                size_max=5.0 * sc,
                duration=0.38,
                shape="shard",
                drag=2.8,
            )
            self._add_popup(
                ImpactPopup(
                    float(cx) - 8.0 * sc,
                    float(cy) - 24.0 * sc,
                    f"-{total_dmg} 核心",
                    RED,
                    max(16, round(19 * sc)),
                    0.0,
                    0.78,
                    rise=34.0,
                )
            )
            self.trigger_shake(6.2, 0.34)
            self.trigger_vignette(120.0, 0.44)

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
    ) -> None:
        """按受击单位特性（重甲跳弹 / 狙击破甲 / 幽影受击碎裂）与击杀状态生成清晰反馈。"""
        if ukind == 2:
            # 紫色幽影：醒目品紫闪光与能量碎屑
            self._flashes[uid] = ["#f0d8ff", 0.0, 0.11]
            self._spawn_burst(
                tx,
                ty,
                5,
                VIOLET,
                speed_min=55.0 * sc,
                speed_max=150.0 * sc,
                size_min=2.0 * sc,
                size_max=3.8 * sc,
                duration=0.24,
                shape="shard",
            )
        elif ukind == 1 and tkind != 1:
            # 重甲被非破甲命中：金属冷蓝跳弹火花
            self._flashes[uid] = ["#cfe8ff", 0.0, 0.09]
            self._spawn_burst(
                tx,
                ty,
                5,
                "#b8dcff",
                speed_min=75.0 * sc,
                speed_max=165.0 * sc,
                size_min=1.8 * sc,
                size_max=3.2 * sc,
                duration=0.20,
                shape="line",
                angle_center=ang + math.pi,
                spread=1.9,
            )
        elif ukind == 1 and tkind == 1:
            # 狙击破甲命中重甲：电青+金色破甲爆发
            self._flashes[uid] = ["#ffffff", 0.0, 0.11]
            self._spawn_burst(
                tx,
                ty,
                6,
                GOLD,
                speed_min=80.0 * sc,
                speed_max=185.0 * sc,
                size_min=2.2 * sc,
                size_max=3.8 * sc,
                duration=0.24,
                shape="shard",
            )
        else:
            self._flashes[uid] = ["#ffffff", 0.0, 0.09]

        if dead:
            col = ENEMY[ukind] if 0 <= ukind < len(ENEMY) else ORANGE
            if ukind == 2:
                # 幽影击杀：醒目双层紫白碎裂
                self._add_ring(
                    ShockRing(tx, ty, 4.0 * sc, 34.0 * sc, VIOLET, 3, 0.0, 0.32, fill_alpha=120)
                )
                self._add_ring(
                    ShockRing(tx, ty, 3.0 * sc, 24.0 * sc, "#ffffff", 2, 0.0, 0.22, fill_alpha=0)
                )
                self._spawn_burst(
                    tx,
                    ty,
                    14,
                    VIOLET,
                    speed_min=75.0 * sc,
                    speed_max=220.0 * sc,
                    size_min=2.6 * sc,
                    size_max=5.0 * sc,
                    duration=0.36,
                    shape="shard",
                    drag=3.0,
                )
                self._add_popup(
                    ImpactPopup(
                        tx,
                        ty - 16.0 * sc,
                        "影破!",
                        "#e5c7ff",
                        max(13, round(15 * sc)),
                        0.0,
                        0.60,
                        rise=26.0,
                    )
                )
            else:
                self._add_ring(
                    ShockRing(tx, ty, 4.0 * sc, 26.0 * sc, GOLD, 2, 0.0, 0.26, fill_alpha=90)
                )
                self._spawn_burst(
                    tx,
                    ty,
                    10 if ukind == 1 else 7,
                    col,
                    speed_min=60.0 * sc,
                    speed_max=185.0 * sc,
                    size_min=2.2 * sc,
                    size_max=4.4 * sc,
                    duration=0.30,
                    shape="shard",
                    drag=3.3,
                )

    def update(self, dt: float) -> None:
        """按帧间隔推进所有粒子、弹道、后坐力、受击闪白、红边暗角与相机震动。"""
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

        # 迫击炮高抛炮弹飞行与落点引爆
        alive_shells: list[MortarShell] = []
        for sh in self.shells:
            sh.age += step
            prog = clamp01(sh.age / max(1e-6, sh.duration))
            # 飞行中撒落少量温暖尾迹火星
            if not sh.exploded and self._rng.random() < min(1.0, step * 48.0):
                px = sh.x0 + (sh.x1 - sh.x0) * prog
                py = sh.y0 + (sh.y1 - sh.y0) * prog - math.sin(prog * math.pi) * sh.arc_h
                self._add_spark(
                    Spark(
                        px,
                        py,
                        self._rng.uniform(-14.0, 14.0),
                        self._rng.uniform(-18.0, 10.0),
                        GOLD if self._rng.random() < 0.55 else ORANGE,
                        2.2 * sh.scale,
                        0.0,
                        0.18,
                        "dot",
                        drag=2.0,
                    )
                )
            if sh.age >= sh.duration:
                if not sh.exploded:
                    sh.exploded = True
                    self._explode_mortar(sh)
            else:
                alive_shells.append(sh)
        self.shells = alive_shells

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
            damp = max(0.0, 1.0 - sp.drag * step)
            sp.vx *= damp
            sp.vy *= damp
            sp.x += sp.vx * step
            sp.y += sp.vy * step
        self.sparks = [sp for sp in self.sparks if sp.age < sp.duration]

        for pop in self.popups:
            pop.age += step
        self.popups = [pop for pop in self.popups if pop.age < pop.duration]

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

    def tower_offset(self, cell: Cell) -> tuple[int, int]:
        """返回开火塔的后坐力偏移像素 (dx, dy)，迅速回弹归零。"""
        data = self._recoils.get(cell)
        if data is None:
            return (0, 0)
        dx, dy, age, dur = data
        t = clamp01(age / max(1e-6, dur))
        # 先瞬时后坐再平滑回弹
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
        """在敌军图层之下绘制爆炸焦痕与地面冲击波底晕。"""
        for sc_mark in self.scorches:
            t = clamp01(sc_mark.age / max(1e-6, sc_mark.duration))
            alpha = int(115 * (1.0 - t))
            if alpha <= 4:
                continue
            rad = max(6, round(sc_mark.radius))
            layer = pg.Surface((rad * 2 + 4, rad * 2 + 4), pg.SRCALPHA)
            pg.draw.circle(layer, (18, 12, 10, alpha), (rad + 2, rad + 2), rad)
            pg.draw.circle(layer, (*_rgb(ORANGE), alpha // 2), (rad + 2, rad + 2), max(3, rad // 2))
            surface.blit(layer, (round(sc_mark.x) - rad - 2, round(sc_mark.y) - rad - 2))

    def draw_over_units(self, surface: pg.Surface) -> None:
        """在敌军图层之上绘制曳光弹、狙击光束、高抛迫击炮弹、冲击波环与碎裂火花。"""
        # 1. 弹道与狙击光束
        for b in self.beams:
            if b.age < 0.0:
                continue
            t = clamp01(b.age / max(1e-6, b.duration))
            fade = 1.0 - ease_out_cubic(t)
            if fade <= 0.02:
                continue
            if b.style == "mg":
                # 机枪快速曳光弹头（前段飞向目标 + 发光尾迹）
                head_t = min(1.0, t * 2.1)
                tail_t = max(0.0, head_t - 0.52)
                hx = b.x0 + (b.x1 - b.x0) * head_t
                hy = b.y0 + (b.y1 - b.y0) * head_t
                tx = b.x0 + (b.x1 - b.x0) * tail_t
                ty = b.y0 + (b.y1 - b.y0) * tail_t
                w_out = max(2, round(b.width * (0.6 + 0.5 * fade)))
                pg.draw.line(
                    surface, _rgb(b.color), (round(tx), round(ty)), (round(hx), round(hy)), w_out
                )
                pg.draw.line(
                    surface, _rgb(b.core_color), (round(tx), round(ty)), (round(hx), round(hy)), 1
                )
                pg.draw.circle(surface, _rgb(b.core_color), (round(hx), round(hy)), max(2, w_out))
            else:
                # 狙击电青/白芯电磁轨光束（整条贯穿并平滑淡出）
                min_x = int(min(b.x0, b.x1)) - 12
                min_y = int(min(b.y0, b.y1)) - 12
                bw = max(24, int(abs(b.x1 - b.x0)) + 24)
                bh = max(24, int(abs(b.y1 - b.y0)) + 24)
                layer = pg.Surface((bw, bh), pg.SRCALPHA)
                p0 = (round(b.x0 - min_x), round(b.y0 - min_y))
                p1 = (round(b.x1 - min_x), round(b.y1 - min_y))
                outer_w = max(2, round((b.width + 4.0) * fade))
                mid_w = max(1, round(b.width * fade))
                pg.draw.line(layer, (*_rgb(b.color), int(125 * fade)), p0, p1, outer_w)
                pg.draw.line(layer, (*_rgb(b.color), int(225 * fade)), p0, p1, mid_w)
                if fade > 0.25:
                    pg.draw.line(
                        layer, (*_rgb(b.core_color), int(245 * fade)), p0, p1, max(1, mid_w // 2)
                    )
                surface.blit(layer, (min_x, min_y))

        # 2. 高抛迫击炮弹（带地面投影增强纵深感）
        for sh in self.shells:
            prog = clamp01(sh.age / max(1e-6, sh.duration))
            gx = sh.x0 + (sh.x1 - sh.x0) * prog
            gy = sh.y0 + (sh.y1 - sh.y0) * prog
            arc_y = gy - math.sin(prog * math.pi) * sh.arc_h
            # 地面微弱投影
            sh_r = max(3, round(5 * sh.scale))
            shadow = pg.Surface((sh_r * 2 + 2, sh_r * 2 + 2), pg.SRCALPHA)
            pg.draw.circle(shadow, (8, 12, 18, 110), (sh_r + 1, sh_r + 1), sh_r)
            surface.blit(shadow, (round(gx) - sh_r - 1, round(gy) - sh_r - 1))
            # 发光炮弹主体
            rad = max(3, round((4.5 + 1.5 * math.sin(prog * math.pi)) * sh.scale))
            pg.draw.circle(surface, _rgb(ORANGE), (round(gx), round(arc_y)), rad + 2)
            pg.draw.circle(surface, _rgb(GOLD), (round(gx), round(arc_y)), rad)
            pg.draw.circle(surface, (255, 250, 232), (round(gx), round(arc_y)), max(1, rad - 2))

        # 3. 冲击波环（枪口环、迫击炮爆破、击杀环、炉心猩红警报环）
        for r in self.rings:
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

        # 4. 弹片 / 跳弹火花 / 碎裂晶块
        for sp in self.sparks:
            t = clamp01(sp.age / max(1e-6, sp.duration))
            fade = 1.0 - t
            if fade <= 0.05:
                continue
            rgb = _rgb(sp.color)
            ix, iy = round(sp.x), round(sp.y)
            sz = max(1.0, sp.size * (0.45 + 0.55 * fade))
            if sp.shape == "line":
                tx = round(sp.x - sp.vx * 0.032)
                ty = round(sp.y - sp.vy * 0.032)
                pg.draw.line(surface, rgb, (tx, ty), (ix, iy), max(1, round(sz * 0.7)))
            elif sp.shape == "shard":
                r_i = max(2, round(sz))
                pts = [(ix, iy - r_i), (ix + r_i, iy), (ix, iy + r_i), (ix - r_i, iy)]
                pg.draw.polygon(surface, rgb, pts)
            else:
                pg.draw.circle(surface, rgb, (ix, iy), max(1, round(sz)))

        # 5. 醒目战场警示浮字（如 -3 核心）
        from .art import txt

        for pop in self.popups:
            t = clamp01(pop.age / max(1e-6, pop.duration))
            ry = round(pop.y - pop.rise * ease_out_cubic(t))
            rx = round(pop.x)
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
        # 4 层轻薄边框叠加模拟边缘红光暗角，比逐像素计算快两个数量级。
        overlay = pg.Surface((W, H), pg.SRCALPHA)
        for step_i, thick in enumerate((26, 16, 9, 4)):
            a = max(2, alpha // (4 - step_i))
            pg.draw.rect(overlay, (*rgb, a), (0, 0, W, H), thick)
        surface.blit(overlay, (0, 0))


__all__ = ["CombatVFX"]
