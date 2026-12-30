"""植物大战僵尸风格动态战术图鉴：以 60 FPS 循环小战场动画直观演示防御塔与敌军特性。"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pygame as pg

from .art import (
    BG,
    COLORS,
    CYAN,
    EDGE,
    ENEMY,
    GOLD,
    INK,
    MUTED,
    ORANGE,
    TEAL,
    VIOLET,
    H,
    W,
    blast_ring,
    dot,
    enemy,
    glow,
    ln,
    rect,
    tower,
    txt,
)
from .config import (
    CITADEL_SPEC,
    CLASSIC_SPEC,
    HEAVY_ARMOR,
    MG_SHADOW_BONUS,
    MORTAR_SPLASH_RADIUS,
    MORTAR_SPLASH_RATIO,
    SHADOW_MORTAR_RESIST,
    SNIPER_HEAVY_BONUS,
    TOWERS,
    UNITS,
)
from .ui_skin import (
    TYPO,
    draw_badge,
    draw_button,
    draw_callout,
    draw_card,
    draw_icon,
    draw_panel,
    draw_screen_header,
    draw_stat_bar,
    draw_tabs,
    draw_tooltip,
)

if TYPE_CHECKING:
    from .audio import SoundBank

CYCLE_SEC = 3.6
STAGE_COLS = 12
STAGE_ROWS = 5
STAGE_CELL = 52
STAGE_X = 508
STAGE_Y = 194


@dataclass(frozen=True)
class AlmanacEntry:
    """图鉴单条展示配置（数值均动态取自 config.py，避免说明与实战脱节）。"""

    tab: str  # "towers" | "enemies"
    kind: int
    slug: str
    name: str
    role_tag: str
    accent: str
    cost_text: str
    stats: tuple[tuple[str, str, str, float], ...]  # (icon, label, value_text, norm_ratio 0..1)
    good_title: str
    good_text: str
    good_icons: tuple[tuple[str, int], ...]  # ("tower"|"enemy", kind)
    warn_title: str
    warn_text: str
    warn_icons: tuple[tuple[str, int], ...]
    tip: str


def _build_entries() -> tuple[tuple[AlmanacEntry, ...], tuple[AlmanacEntry, ...]]:
    """按最新 config 数值构建 4 座防御建筑与 3 种敌方兵种的图鉴条目（含归一化属性条与差异化机制）。"""
    mg, sn, mo, br = TOWERS
    sc, hv, sh = UNITS
    splash_dmg = int(mo.damage * MORTAR_SPLASH_RATIO)
    mg_vs_hv = max(1, mg.damage - HEAVY_ARMOR)
    mg_vs_sh = mg.damage + MG_SHADOW_BONUS
    sn_vs_hv = sn.damage + SNIPER_HEAVY_BONUS
    resist_pct = round(SHADOW_MORTAR_RESIST * 100)

    max_t_cost = max(t.cost for t in TOWERS)
    max_t_rad = max(t.radius for t in TOWERS)
    max_t_dmg = max(t.damage for t in TOWERS)
    max_u_cost = max(u.cost for u in UNITS)
    max_u_hp = max(u.health for u in UNITS)
    max_u_dmg = max(u.damage for u in UNITS)

    def _rate_ratio(interval: int) -> float:
        return min(1.0, 1.0 / max(1, interval))

    tower_entries = (
        AlmanacEntry(
            tab="towers",
            kind=0,
            slug="mg",
            name=mg.name,
            role_tag="高频锁影",
            accent=COLORS[0],
            cost_text=f"{mg.cost} 金",
            stats=(
                ("coin", "造价", f"{mg.cost} 金", mg.cost / max_t_cost),
                ("heatmap", "射程", f"{mg.radius} 格", mg.radius / max_t_rad),
                ("sword", "伤害", f"{mg.damage} / 影{mg_vs_sh}", mg.damage / max_t_dmg),
                ("speed", "攻速", f"每 {mg.interval} 拍", _rate_ratio(mg.interval)),
            ),
            good_title="擅长克制",
            good_text=f"对幽影+{MG_SHADOW_BONUS}伤({mg_vs_sh})一发秒 · 扫清斥候",
            good_icons=(("enemy", 2), ("enemy", 0)),
            warn_title="注意弱点",
            warn_text=f"打重甲受 {HEAVY_ARMOR} 甲减伤仅 {mg_vs_hv} 伤",
            warn_icons=(("enemy", 1),),
            tip="架在主通道扫清斥候潮并一发锁杀穿障幽影，别用来硬打重甲",
        ),
        AlmanacEntry(
            tab="towers",
            kind=1,
            slug="sniper",
            name=sn.name,
            role_tag="破甲重创",
            accent=COLORS[1],
            cost_text=f"{sn.cost} 金",
            stats=(
                ("coin", "造价", f"{sn.cost} 金", sn.cost / max_t_cost),
                ("heatmap", "射程", f"{sn.radius} 格", sn.radius / max_t_rad),
                ("sword", "伤害", f"{sn.damage} / 甲{sn_vs_hv}", sn.damage / max_t_dmg),
                ("speed", "攻速", f"每 {sn.interval} 拍", _rate_ratio(sn.interval)),
            ),
            good_title="擅长克制",
            good_text=f"无视{HEAVY_ARMOR}甲+对重甲+{SNIPER_HEAVY_BONUS}伤 · 优先瞄重甲",
            good_icons=(("enemy", 1), ("enemy", 2)),
            warn_title="注意弱点",
            warn_text="射速较慢，单塔难应付成群斥候潮",
            warn_icons=(("enemy", 0),),
            tip="放后排覆盖全路，两枪蒸发重甲也能一发点杀高速幽影",
        ),
        AlmanacEntry(
            tab="towers",
            kind=2,
            slug="mortar",
            name=mo.name,
            role_tag="大范围轰炸",
            accent=COLORS[2],
            cost_text=f"{mo.cost} 金",
            stats=(
                ("coin", "造价", f"{mo.cost} 金", mo.cost / max_t_cost),
                ("heatmap", "射程", f"{mo.radius} 格", mo.radius / max_t_rad),
                ("sword", "伤害", f"{mo.damage} / 溅{splash_dmg}", mo.damage / max_t_dmg),
                ("speed", "攻速", f"每 {mo.interval} 拍", _rate_ratio(mo.interval)),
            ),
            good_title="擅长克制",
            good_text=f"{MORTAR_SPLASH_RADIUS} 格大范围溅射 {splash_dmg} 伤清斥候群",
            good_icons=(("enemy", 0),),
            warn_title="注意弱点",
            warn_text=f"幽影闪避 {resist_pct}% 炮火 · 重甲有 {HEAVY_ARMOR} 护甲",
            warn_icons=(("enemy", 2), ("enemy", 1)),
            tip=f"配合路障把斥候聚进 {MORTAR_SPLASH_RADIUS} 格溅射圈，一发清屏最爽快",
        ),
        AlmanacEntry(
            tab="towers",
            kind=3,
            slug="barricade",
            name=br.name,
            role_tag="聚怪导流",
            accent=COLORS[3],
            cost_text=f"{br.cost} 金",
            stats=(
                ("coin", "造价", f"{br.cost} 金", br.cost / max_t_cost),
                ("shield", "贴邻", "可贴攻击塔", 1.0),
                (
                    "flag",
                    "上限",
                    f"{CLASSIC_SPEC.max_barricades} / {CITADEL_SPEC.max_barricades} 座",
                    0.75,
                ),
                ("map", "规则", "禁封死入口", 0.5),
            ),
            good_title="擅长作用",
            good_text="拉长路线聚怪，喂给迫击炮与机枪网",
            good_icons=(("enemy", 0), ("enemy", 1)),
            warn_title="注意弱点",
            warn_text="第 3 波幽影直接穿障，须补机枪防线",
            warn_icons=(("enemy", 2),),
            tip="低价贴塔延长火力路径，第 3 波前在直通线布好机枪塔锁影",
        ),
    )

    enemy_entries = (
        AlmanacEntry(
            tab="enemies",
            kind=0,
            slug="scout",
            name=sc.name,
            role_tag="脆皮潮水",
            accent=ENEMY[0],
            cost_text=f"{sc.cost} 预算",
            stats=(
                ("coin", "造价", f"{sc.cost} 预算", sc.cost / max_u_cost),
                ("heart", "生命", f"{sc.health} HP", sc.health / max_u_hp),
                ("flag", "突破", f"-{sc.damage} 炉心", sc.damage / max_u_dmg),
                ("speed", "移速", "1 格 / 拍", 0.55),
            ),
            good_title="敌方特点",
            good_text=f"极便宜成群冲锋，漏一只扣 {sc.damage} 炉心",
            good_icons=(("enemy", 0),),
            warn_title="克制解法",
            warn_text=f"血脆 {sc.health} 点，迫击炮 {MORTAR_SPLASH_RADIUS} 格溅射 / 机枪一发秒",
            warn_icons=(("tower", 2), ("tower", 0)),
            tip="斥候数量多但一碰就碎，迫击炮大溅射或机枪扫射轻松割草",
        ),
        AlmanacEntry(
            tab="enemies",
            kind=1,
            slug="heavy",
            name=hv.name,
            role_tag="铁罐重锤",
            accent=ENEMY[1],
            cost_text=f"{hv.cost} 预算",
            stats=(
                ("coin", "造价", f"{hv.cost} 预算", hv.cost / max_u_cost),
                ("heart", "生命", f"{hv.health} HP", hv.health / max_u_hp),
                ("flag", "突破", f"-{hv.damage} 炉心", hv.damage / max_u_dmg),
                ("shield", "护甲", f"减伤 {HEAVY_ARMOR} · 偶拍走", 0.3),
            ),
            good_title="敌方特点",
            good_text=f"{HEAVY_ARMOR} 点高护甲抗机枪，突破重创 -{hv.damage} 炉心",
            good_icons=(("enemy", 1),),
            warn_title="克制解法",
            warn_text=f"狙击塔无视护甲打 {sn_vs_hv} 伤，两枪蒸发",
            warn_icons=(("tower", 1), ("tower", 3)),
            tip=f"机枪打重甲仅刮 {mg_vs_hv} 伤，务必配狙击塔优先破甲点杀",
        ),
        AlmanacEntry(
            tab="enemies",
            kind=2,
            slug="shadow",
            name=sh.name,
            role_tag="闪炮穿障",
            accent=ENEMY[2],
            cost_text=f"{sh.cost} 预算",
            stats=(
                ("coin", "造价", f"{sh.cost} 预算", sh.cost / max_u_cost),
                ("heart", "生命", f"{sh.health} HP", sh.health / max_u_hp),
                ("flag", "突破", f"-{sh.damage} 炉心", sh.damage / max_u_dmg),
                ("speed", "移速", f"2 格/拍 · 闪炮{resist_pct}%", 1.0),
            ),
            good_title="敌方特点",
            good_text=f"第 3 波解锁，穿路障且闪避 {resist_pct}% 迫击炮",
            good_icons=(("tower", 3), ("tower", 2)),
            warn_title="克制解法",
            warn_text=f"仅 {sh.health} 血，机枪锁影 {mg_vs_sh} 伤 / 狙击 {sn.damage} 伤一发秒",
            warn_icons=(("tower", 0), ("tower", 1)),
            tip="别指望路障和迫击炮防幽影，直通线架机枪塔或狙击塔一发秒杀",
        ),
    )
    return tower_entries, enemy_entries


TOWER_ENTRIES, ENEMY_ENTRIES = _build_entries()
_ENTRY_ALIASES: dict[tuple[str, str], int] = {
    ("towers", "0"): 0,
    ("towers", "mg"): 0,
    ("towers", "machinegun"): 0,
    ("towers", "机枪塔"): 0,
    ("towers", "1"): 1,
    ("towers", "sniper"): 1,
    ("towers", "狙击塔"): 1,
    ("towers", "2"): 2,
    ("towers", "mortar"): 2,
    ("towers", "迫击炮"): 2,
    ("towers", "3"): 3,
    ("towers", "barricade"): 3,
    ("towers", "路障"): 3,
    ("enemies", "0"): 0,
    ("enemies", "scout"): 0,
    ("enemies", "斥候"): 0,
    ("enemies", "1"): 1,
    ("enemies", "heavy"): 1,
    ("enemies", "重甲"): 1,
    ("enemies", "2"): 2,
    ("enemies", "shadow"): 2,
    ("enemies", "幽影"): 2,
}


def _cell_center(col: float, row: float) -> tuple[int, int]:
    return (
        round(STAGE_X + (col + 0.5) * STAGE_CELL),
        round(STAGE_Y + (row + 0.5) * STAGE_CELL),
    )


def _draw_hp_bar(
    s: pg.Surface, cx: int, cy: int, hp: float, max_hp: float, color: str, width: int = 32
) -> None:
    ratio = max(0.0, min(1.0, hp / max(1.0, max_hp)))
    bx = cx - width // 2
    by = cy - 24
    rect(s, "#0a121b", (bx, by, width, 5), 2)
    if ratio > 0:
        rect(s, color, (bx, by, max(2, round(width * ratio)), 5), 2)


def _draw_stage_pill(
    s: pg.Surface, text: str, cx: int, cy: int, color: str, *, font_size: int = 12
) -> None:
    from .art import label as render_label

    surf = render_label(text, font_size, color, True)
    pw = surf.get_width() + 18
    ph = surf.get_height() + 8
    box = pg.Rect(0, 0, pw, ph)
    box.center = (cx, cy)
    rect(s, "#0d1a26", box, 9)
    rect(s, color, box, 9, 1)
    txt(s, text, *box.center, font_size, color, True, "center")


def _draw_float_dmg(
    s: pg.Surface, text: str, cx: int, cy: int, progress: float, color: str
) -> None:
    """绘制短促上浮的伤害/特性跳字，带深色描边并避开血条区域。"""
    if not (0.0 <= progress <= 1.0):
        return
    y = round(cy - 36 - progress * 20)
    txt(s, text, cx + 1, y + 1, 13, "#081018", True, "center")
    txt(s, text, cx, y, 13, color, True, "center")


def _draw_armor_shield(s: pg.Surface, cx: int, cy: int, flash: bool = False) -> None:
    badge_x, badge_y = cx + 16, cy - 13
    col = GOLD if not flash else "#fff3c4"
    dot(s, "#121a24", (badge_x, badge_y), 11)
    dot(s, col, (badge_x, badge_y), 10, 2)
    txt(s, str(HEAVY_ARMOR), badge_x, badge_y, 11, col, True, "center")


def _draw_beam(
    s: pg.Surface,
    p1: tuple[int, int],
    p2: tuple[int, int],
    color: str,
    *,
    width: int = 4,
    hit_glow: bool = True,
) -> None:
    ln(s, color, p1, p2, width)
    ln(s, INK, p1, p2, 1)
    if hit_glow:
        glow(s, p2[0], p2[1], 22, color, 170)


def _draw_kill_burst(s: pg.Surface, cx: int, cy: int, progress: float) -> None:
    if not (0.0 <= progress <= 1.0):
        return
    dot(s, GOLD, (cx, cy), max(4, round(6 + 22 * progress)), 2)
    for idx in range(6):
        ang = idx * math.tau / 6
        px = round(cx + math.cos(ang) * progress * 28)
        py = round(cy + math.sin(ang) * progress * 28)
        dot(s, ORANGE, (px, py), 2)


def _draw_mini_dashed_path(s: pg.Surface, cells: tuple[tuple[int, int], ...], color: str) -> None:
    pts = [_cell_center(c, r) for c, r in cells]
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        dx, dy = bx - ax, by - ay
        for start, end in ((0.14, 0.44), (0.58, 0.88)):
            p1 = (round(ax + dx * start), round(ay + dy * start))
            p2 = (round(ax + dx * end), round(ay + dy * end))
            ln(s, "#0b141e", p1, p2, 5)
            ln(s, color, p1, p2, 3)


def _draw_stage_grid(s: pg.Surface, accent: str) -> None:
    stage_box = pg.Rect(484, 154, 672, 316)
    draw_panel(s, stage_box, style="card", border_color=EDGE, radius=12)
    grid_bg = pg.Rect(
        STAGE_X - 4,
        STAGE_Y - 4,
        STAGE_COLS * STAGE_CELL + 8,
        STAGE_ROWS * STAGE_CELL + 8,
    )
    rect(s, "#0c1620", grid_bg, 8)
    for col in range(STAGE_COLS):
        for row in range(STAGE_ROWS):
            tx = STAGE_X + col * STAGE_CELL + 1
            ty = STAGE_Y + row * STAGE_CELL + 1
            fill = "#1f323d" if (col + row) % 2 == 0 else "#213641"
            rect(s, fill, (tx, ty, STAGE_CELL - 2, STAGE_CELL - 2), 5)
            ln(s, "#2c434e", (tx + 5, ty + 1), (tx + STAGE_CELL - 7, ty + 1), 1)
    # 右缘微型箭头示意进攻方向
    txt(s, "实机演示", 500, 173, TYPO["caption"], accent, True)


def _draw_range_tiles(
    s: pg.Surface, origin: tuple[int, int], radius: int, color: str, alpha: int = 34
) -> None:
    rgb = pg.Color(color)[:3]
    tile = pg.Surface((STAGE_CELL - 2, STAGE_CELL - 2), pg.SRCALPHA)
    rect(tile, (*rgb, alpha), tile.get_rect(), 5)
    rect(tile, (*rgb, min(140, alpha * 2)), tile.get_rect(), 5, 1)
    oc, orow = origin
    for col in range(STAGE_COLS):
        for row in range(STAGE_ROWS):
            if abs(col - oc) + abs(row - orow) <= radius:
                s.blit(tile, (STAGE_X + col * STAGE_CELL + 1, STAGE_Y + row * STAGE_CELL + 1))


class AlmanacView:
    """独立 1200×808 植物大战僵尸风格动态战术图鉴界面。"""

    def __init__(
        self,
        on_close: Callable[[], None] | None = None,
        audio: SoundBank | None = None,
        initial_tab: str = "towers",
        initial_index: int = 0,
    ):
        self.on_close = on_close
        self.audio = audio
        self.s = pg.Surface((W, H))
        self.mouse: tuple[int, int] = (-1, -1)
        self.buttons: list[tuple[pg.Rect, str]] = []
        self.pending: bool = False

        self.tab = initial_tab if initial_tab in ("towers", "enemies") else "towers"
        self._tab_indices: dict[str, int] = {"towers": 0, "enemies": 0}
        entries = self.entries
        self.index = max(0, min(int(initial_index), len(entries) - 1))
        self._tab_indices[self.tab] = self.index
        self._t: float = 0.0

    @property
    def entries(self) -> tuple[AlmanacEntry, ...]:
        return TOWER_ENTRIES if self.tab == "towers" else ENEMY_ENTRIES

    @property
    def current(self) -> AlmanacEntry:
        return self.entries[self.index]

    def _play_click(self) -> None:
        if self.audio is not None:
            self.audio.play("click")

    def set_tab(self, tab: str, *, index: int | None = None) -> None:
        if tab not in ("towers", "enemies"):
            return
        self._tab_indices[self.tab] = self.index
        self.tab = tab
        target_idx = self._tab_indices.get(tab, 0) if index is None else int(index)
        self.index = max(0, min(target_idx, len(self.entries) - 1))
        self._tab_indices[self.tab] = self.index
        self._t = 0.0
        self._play_click()

    def select(self, index: int) -> None:
        self.index = index % len(self.entries)
        self._tab_indices[self.tab] = self.index
        self._t = 0.0
        self._play_click()

    def select_entry(self, tab: str, key: str | int) -> bool:
        """按页签与编号/英文标识/中文名称直接定位指定图鉴条目。"""
        if tab not in ("towers", "enemies"):
            return False
        if isinstance(key, int):
            idx: int | None = key
        else:
            norm = str(key).strip().lower()
            idx = _ENTRY_ALIASES.get((tab, norm))
            if idx is None:
                idx = _ENTRY_ALIASES.get((tab, str(key).strip()))
        entries = TOWER_ENTRIES if tab == "towers" else ENEMY_ENTRIES
        if idx is None or not (0 <= idx < len(entries)):
            return False
        self.set_tab(tab, index=idx)
        return True

    def wheel(self, delta: int) -> None:
        """响应鼠标滚轮切换当前页签内的上一项/下一项。"""
        if delta > 0:
            self.select(self.index - 1)
        elif delta < 0:
            self.select(self.index + 1)

    def update(self, dt: float) -> None:
        """按帧推进 60 FPS 小战场循环演示动画。"""
        self._t = (self._t + max(0.0, dt)) % CYCLE_SEC

    def action(self, key: str) -> None:
        if key == "close":
            self._play_click()
            if self.on_close is not None:
                self.on_close()
        elif key == "tab:towers":
            self.set_tab("towers")
        elif key == "tab:enemies":
            self.set_tab("enemies")
        elif key.startswith("pick:"):
            self.select(int(key.split(":", 1)[1]))
        elif key.startswith("jump:"):
            _, target_tab, target_idx = key.split(":", 2)
            self.select_entry(target_tab, int(target_idx))
        elif key == "prev":
            self.select(self.index - 1)
        elif key == "next":
            self.select(self.index + 1)
        elif key == "replay_anim":
            self._t = 0.0
            self._play_click()

    def click(self, button: int) -> None:
        if button == 3:
            self.action("close")
            return
        if button in (4, 5):
            self.wheel(1 if button == 4 else -1)
            return
        if button != 1:
            return
        for area, act in reversed(self.buttons):
            if area.collidepoint(self.mouse):
                self.action(act)
                return

    def key(self, k: int) -> None:
        if k == pg.K_ESCAPE:
            self.action("close")
        elif k == pg.K_TAB:
            self.set_tab("enemies" if self.tab == "towers" else "towers")
        elif k in (pg.K_UP, pg.K_LEFT):
            self.select(self.index - 1)
        elif k in (pg.K_DOWN, pg.K_RIGHT):
            self.select(self.index + 1)
        elif k == pg.K_SPACE:
            self.action("replay_anim")
        elif pg.K_1 <= k <= pg.K_4:
            idx = k - pg.K_1
            if idx < len(self.entries):
                self.select(idx)

    # ------------------------------------------------------------------
    # 7 段核心机制循环演示动画（所有数值均同步自 config.py）
    # ------------------------------------------------------------------

    def _animate_stage(self, entry: AlmanacEntry) -> None:
        s = self.s
        p = (self._t % CYCLE_SEC) / CYCLE_SEC
        _draw_stage_grid(s, entry.accent)

        if entry.tab == "towers":
            if entry.kind == 0:
                self._anim_tower_mg(p)
            elif entry.kind == 1:
                self._anim_tower_sniper(p)
            elif entry.kind == 2:
                self._anim_tower_mortar(p)
            else:
                self._anim_tower_barricade(p)
        else:
            if entry.kind == 0:
                self._anim_enemy_scout(p)
            elif entry.kind == 1:
                self._anim_enemy_heavy(p)
            else:
                self._anim_enemy_shadow(p)

    def _anim_tower_mg(self, p: float) -> None:
        """机枪塔：每拍一发秒斥候与锁影秒幽影，随后打高甲重甲演示仅刮痧 -4。"""
        s = self.s
        mg_cell = (5, 1)
        _draw_range_tiles(s, mg_cell, TOWERS[0].radius, TEAL, alpha=26)
        mg_pos = _cell_center(*mg_cell)
        tower(s, *mg_pos, 0, 22)

        mg_dmg = TOWERS[0].damage
        mg_vs_sh = mg_dmg + MG_SHADOW_BONUS
        scout_hp = UNITS[0].health
        shadow_hp = UNITS[2].health
        heavy_hp = UNITS[1].health
        mg_vs_hv = max(1, mg_dmg - HEAVY_ARMOR)

        if p < 0.62:
            # 2 只斥候 + 1 只高速幽影冲入射程，机枪一发一个痛快收割
            sub = p / 0.62
            _draw_stage_pill(
                s, f"连射秒斥候(-{mg_dmg}) · 锁影一发秒幽影(-{mg_vs_sh})", 820, 173, TEAL
            )
            targets = (
                (0, 0.30, scout_hp, f"-{mg_dmg} 击杀", TEAL),
                (0, 0.52, scout_hp, f"-{mg_dmg} 击杀", TEAL),
                (2, 0.74, shadow_hp, f"-{mg_vs_sh} 锁影!", VIOLET),
            )
            for idx, (ekind, kill_t, max_hp, tag, tag_col) in enumerate(targets):
                speed = 9.2 if ekind == 2 else 7.4
                col = max(0.3, min(9.8, 0.8 - idx * 1.1 + sub * speed))
                ex, ey = _cell_center(col, 3)
                if sub < kill_t:
                    enemy(s, ex, ey, ekind, 17)
                    _draw_hp_bar(s, ex, ey, max_hp, max_hp, ENEMY[ekind])
                else:
                    since_dead = (sub - kill_t) / 0.18
                    if since_dead <= 1.0:
                        if since_dead < 0.38:
                            _draw_beam(s, mg_pos, (ex, ey), TEAL, width=4)
                        _draw_kill_burst(s, ex, ey, since_dead)
                        _draw_float_dmg(s, tag, ex, ey, since_dead, tag_col)
        else:
            # 演示遇到重甲时被高护甲减免仅刮痧
            sub = (p - 0.62) / 0.38
            _draw_stage_pill(
                s, f"遇重甲受 {HEAVY_ARMOR} 护甲减免 · 仅刮痧 -{mg_vs_hv}", 820, 173, ORANGE
            )
            col = 3.0 + sub * 3.0
            hx, hy = _cell_center(col, 3)
            hits = (1 if sub >= 0.25 else 0) + (1 if sub >= 0.62 else 0)
            cur_hp = max(1, heavy_hp - hits * mg_vs_hv)
            enemy(s, hx, hy, 1, 19)
            _draw_hp_bar(s, hx, hy, cur_hp, heavy_hp, ENEMY[1], width=40)
            flashing = (0.25 <= sub < 0.42) or (0.62 <= sub < 0.80)
            _draw_armor_shield(s, hx, hy, flash=flashing)
            for shot_t in (0.25, 0.62):
                if shot_t <= sub < shot_t + 0.22:
                    prog = (sub - shot_t) / 0.22
                    if prog < 0.45:
                        _draw_beam(s, mg_pos, (hx, hy), TEAL, width=3)
                    _draw_float_dmg(s, f"-{mg_vs_hv} (甲-{HEAVY_ARMOR})", hx, hy, prog, ORANGE)

    def _anim_tower_sniper(self, p: float) -> None:
        """狙击塔：超远射程优先瞄准重甲，无视护甲+穿甲重创两枪蒸发重甲。"""
        s = self.s
        sn_cell = (1, 2)
        _draw_range_tiles(s, sn_cell, TOWERS[1].radius, CYAN, alpha=24)
        sn_pos = _cell_center(*sn_cell)
        tower(s, *sn_pos, 1, 23)

        sn_vs_hv = TOWERS[1].damage + SNIPER_HEAVY_BONUS
        heavy_hp = UNITS[1].health
        _draw_stage_pill(
            s,
            f"{TOWERS[1].radius} 格超远射程 · 对重甲破甲 -{sn_vs_hv} 两枪蒸发",
            820,
            173,
            CYAN,
        )

        # 重甲沿右半场推进，两发远程破甲狙击直接蒸发
        shots = (0.28, 0.72)
        col = 9.2 - min(p, shots[1]) * 3.0
        hx, hy = _cell_center(col, 2)
        hits = sum(1 for t0 in shots if p >= t0)
        cur_hp = max(0, heavy_hp - hits * sn_vs_hv)
        if cur_hp > 0:
            enemy(s, hx, hy, 1, 20)
            _draw_hp_bar(s, hx, hy, cur_hp, heavy_hp, ENEMY[1], width=42)
            _draw_armor_shield(s, hx, hy, flash=False)
        else:
            kp = min(1.0, (p - shots[1]) / 0.24)
            _draw_kill_burst(s, hx, hy, kp)

        # 瞄准准星 + 破甲光束
        for idx, t0 in enumerate(shots):
            if t0 - 0.14 <= p < t0:
                dot(s, CYAN, (hx, hy), 22, 2)
                ln(s, CYAN, (hx - 26, hy), (hx - 14, hy), 2)
                ln(s, CYAN, (hx + 14, hy), (hx + 26, hy), 2)
            elif t0 <= p < t0 + 0.24:
                prog = (p - t0) / 0.24
                if prog < 0.45:
                    _draw_beam(s, sn_pos, (hx, hy), CYAN, width=5)
                tag = f"-{sn_vs_hv} 击杀!" if idx == 1 and cur_hp <= 0 else f"-{sn_vs_hv} 破甲!"
                _draw_float_dmg(s, tag, hx, hy, prog, CYAN if idx == 0 else GOLD)

    def _anim_tower_mortar(self, p: float) -> None:
        """迫击炮：炮弹抛射命中聚集斥候群，中心 -30 + 2 格大范围 -21 溅射一炮全清。"""
        s = self.s
        mo_cell = (2, 2)
        _draw_range_tiles(s, mo_cell, TOWERS[2].radius, GOLD, alpha=22)
        mo_pos = _cell_center(*mo_cell)
        tower(s, *mo_pos, 2, 23)

        mo_dmg = TOWERS[2].damage
        sp_dmg = int(mo_dmg * MORTAR_SPLASH_RATIO)
        scout_hp = UNITS[0].health
        _draw_stage_pill(
            s,
            f"中心 -{mo_dmg} · {MORTAR_SPLASH_RADIUS} 格大范围溅射 -{sp_dmg} 清潮",
            820,
            173,
            GOLD,
        )

        impact_t = 0.46
        approach = min(1.0, p / impact_t)
        shift = (1.0 - approach) * 1.4
        cluster = (
            (7.0 + shift, 2.0, f"-{mo_dmg} 直击", GOLD, -34, -8),
            (7.0 + shift, 3.0, f"-{sp_dmg} 溅射", ORANGE, 0, 36),
            (8.0 + shift, 2.0, f"-{sp_dmg} 溅射", ORANGE, 44, -8),
            (9.0 + shift, 2.0, f"-{sp_dmg} 溅射", ORANGE, 38, 34),
        )
        target_xy = _cell_center(7, 2)

        # 标出 MORTAR_SPLASH_RADIUS 曼哈顿菱形溅射预览区
        if p >= 0.26:
            r_sp = MORTAR_SPLASH_RADIUS
            for dc in range(-r_sp, r_sp + 1):
                for dr in range(-r_sp, r_sp + 1):
                    if abs(dc) + abs(dr) > r_sp:
                        continue
                    tc, tr = 7 + dc, 2 + dr
                    if not (0 <= tc < STAGE_COLS and 0 <= tr < STAGE_ROWS):
                        continue
                    rx, ry = _cell_center(tc, tr)
                    rect(
                        s,
                        ORANGE if p >= impact_t else GOLD,
                        (
                            rx - STAGE_CELL // 2 + 2,
                            ry - STAGE_CELL // 2 + 2,
                            STAGE_CELL - 4,
                            STAGE_CELL - 4,
                        ),
                        5,
                        2 if (dc, dr) == (0, 0) else 1,
                    )

        # 抛物线炮弹飞行
        if 0.14 <= p < impact_t:
            u = (p - 0.14) / (impact_t - 0.14)
            sx = round(mo_pos[0] + (target_xy[0] - mo_pos[0]) * u)
            sy = round(mo_pos[1] + (target_xy[1] - mo_pos[1]) * u - math.sin(u * math.pi) * 92)
            glow(s, sx, sy, 18, ORANGE, 180)
            dot(s, GOLD, (sx, sy), 7)
            dot(s, "#fff4cf", (sx, sy), 3)

        # 敌军绘制或爆炸清场
        if p < impact_t:
            for col, row, _, _, _, _ in cluster:
                ex, ey = _cell_center(col, row)
                enemy(s, ex, ey, 0, 17)
                _draw_hp_bar(s, ex, ey, scout_hp, scout_hp, ENEMY[0])
        else:
            blast_p = (p - impact_t) / (1.0 - impact_t)
            blast_ring(s, target_xy[0], target_xy[1], min(0.70, blast_p * 1.15), scale=1.45)
            for col, row, label_text, col_txt, x_off, y_off in cluster:
                ex, ey = _cell_center(col, row)
                if blast_p < 0.72:
                    _draw_kill_burst(s, ex, ey, blast_p / 0.72)
                    _draw_float_dmg(s, label_text, ex + x_off, ey + y_off, blast_p / 0.72, col_txt)

    def _anim_tower_barricade(self, p: float) -> None:
        """路障：紧贴攻击塔可建，迫使地面斥候绕路受火，但幽影可直接穿障而过。"""
        s = self.s
        _draw_stage_pill(s, "可紧贴攻击塔 · 步兵被迫绕路 · 幽影可穿障", 820, 173, TEAL)

        # 攻击塔在 (6, 2)，路障紧贴其左 (5, 2) 与左上 (5, 1)
        tower_xy = _cell_center(6, 2)
        bar_cells = ((5, 1), (5, 2))
        detour = (
            (1, 2),
            (2, 2),
            (3, 2),
            (4, 2),
            (4, 3),
            (5, 3),
            (6, 3),
            (7, 3),
            (7, 2),
            (9, 2),
            (10, 2),
        )
        _draw_mini_dashed_path(s, detour, GOLD)
        _draw_mini_dashed_path(s, ((1, 1), (5, 1), (10, 1)), VIOLET)

        for bc in bar_cells:
            tower(s, *_cell_center(*bc), 3, 21)
        tower(s, *tower_xy, 1, 21)

        # 绿色「可贴塔!」连接标记
        link_x = (_cell_center(5, 2)[0] + tower_xy[0]) // 2
        link_y = tower_xy[1] + 24
        _draw_stage_pill(s, "可贴塔!", link_x, link_y, TEAL, font_size=11)

        # 斥候沿弯折绕路线前进
        seg_f = p * (len(detour) - 1)
        idx = min(len(detour) - 2, int(seg_f))
        frac = seg_f - idx
        c0, r0 = detour[idx]
        c1, r1 = detour[idx + 1]
        sx, sy = _cell_center(c0 + (c1 - c0) * frac, r0 + (r1 - r0) * frac)
        enemy(s, sx, sy, 0, 16)
        txt(s, "被迫绕路", sx, sy + 24, 11, GOLD, True, "center")

        # 幽影沿第 1 行高速直穿路障 (5, 1)
        sh_col = 1.0 + p * 9.0
        for ghost_i in (3, 2, 1):
            gc = sh_col - ghost_i * 0.45
            if gc >= 1.0:
                gx, gy = _cell_center(gc, 1)
                dot(s, "#5c3d8a", (gx, gy), 11 - ghost_i * 2)
        shx, shy = _cell_center(sh_col, 1)
        enemy(s, shx, shy, 2, 17)
        if 4.0 <= sh_col <= 6.8:
            _draw_stage_pill(s, "幽影直接穿障!", shx, shy - 26, VIOLET, font_size=11)

    def _anim_enemy_scout(self, p: float) -> None:
        """斥候：1 格/拍低造价群冲，演示被迫击炮溅射克制。"""
        s = self.s
        sc = UNITS[0]
        _draw_stage_pill(s, f"{sc.cost} 预算 · 1 格/拍群冲 · 怕范围溅射", 820, 173, ENEMY[0])
        mortar_pos = _cell_center(6, 0)
        tower(s, *mortar_pos, 2, 19)

        impact_t = 0.64
        offsets = ((0.0, 2.0), (-0.7, 2.0), (-0.35, 3.0), (-1.1, 3.0))
        lead_col = 1.4 + min(p, impact_t) * 9.4
        target_xy = _cell_center(lead_col - 0.3, 2.5)

        if 0.38 <= p < impact_t:
            u = (p - 0.38) / (impact_t - 0.38)
            bx = round(mortar_pos[0] + (target_xy[0] - mortar_pos[0]) * u)
            by = round(
                mortar_pos[1] + (target_xy[1] - mortar_pos[1]) * u - math.sin(u * math.pi) * 65
            )
            dot(s, GOLD, (bx, by), 6)

        if p < impact_t:
            for dc, row in offsets:
                ex, ey = _cell_center(max(0.6, lead_col + dc), row)
                enemy(s, ex, ey, 0, 16)
                _draw_hp_bar(s, ex, ey, sc.health, sc.health, ENEMY[0], width=26)
        else:
            bp = (p - impact_t) / (1.0 - impact_t)
            blast_ring(s, target_xy[0], target_xy[1], min(0.7, bp * 1.2), scale=1.4)
            for dc, row in offsets:
                ex, ey = _cell_center(max(0.6, lead_col + dc), row)
                if bp < 0.78:
                    _draw_kill_burst(s, ex, ey, bp / 0.78)
            _draw_float_dmg(
                s, "怕溅射群灭!", target_xy[0], target_xy[1] - 6, min(1.0, bp * 1.2), GOLD
            )

    def _anim_enemy_heavy(self, p: float) -> None:
        """重甲：偶数拍走 1 格 + 3 点护甲减免机枪伤，被狙击塔破甲克制。"""
        s = self.s
        hv = UNITS[1]
        mg_pos = _cell_center(4, 0)
        sn_pos = _cell_center(8, 4)
        tower(s, *mg_pos, 0, 20)
        tower(s, *sn_pos, 1, 20)

        mg_vs_hv = max(1, TOWERS[0].damage - HEAVY_ARMOR)
        sn_vs_hv = TOWERS[1].damage + SNIPER_HEAVY_BONUS
        _draw_stage_pill(
            s,
            f"{hv.health} 血 + {HEAVY_ARMOR} 高甲 · 机枪仅伤 -{mg_vs_hv} · 狙击 -{sn_vs_hv} 破甲",
            820,
            173,
            ENEMY[1],
        )

        # 模拟偶数拍走、奇数拍停的节奏（共 6 拍）
        tick_f = p * 6.0
        tick_i = int(tick_f)
        sub = tick_f - tick_i
        completed_steps = (tick_i + 1) // 2
        if tick_i % 2 == 0:
            col = 2.0 + (tick_i // 2) + min(1.0, sub * 1.4)
            step_label = "偶数拍 · 前进 1 格"
            step_col = GOLD
        else:
            col = 2.0 + completed_steps
            step_label = "奇数拍 · 停步蓄力"
            step_col = MUTED

        hx, hy = _cell_center(col, 2)
        mg_hit = p >= 0.28
        sn_hit = p >= 0.64
        cur_hp = max(1, hv.health - (mg_vs_hv if mg_hit else 0) - (sn_vs_hv if sn_hit else 0))
        enemy(s, hx, hy, 1, 21)
        _draw_hp_bar(s, hx, hy, cur_hp, hv.health, ENEMY[1], width=46)
        _draw_armor_shield(s, hx, hy, flash=(0.28 <= p < 0.48))
        txt(s, step_label, hx, hy + 28, 12, step_col, True, "center")

        if 0.28 <= p < 0.52:
            prog = (p - 0.28) / 0.24
            if prog < 0.45:
                _draw_beam(s, mg_pos, (hx, hy), TEAL, width=3)
            _draw_float_dmg(s, f"-{mg_vs_hv} (甲-{HEAVY_ARMOR})", hx, hy, prog, ORANGE)
        if 0.64 <= p < 0.90:
            prog = (p - 0.64) / 0.26
            if prog < 0.45:
                _draw_beam(s, sn_pos, (hx, hy), CYAN, width=5)
            _draw_float_dmg(s, f"-{sn_vs_hv} 破甲!", hx, hy, prog, CYAN)

    def _anim_enemy_shadow(self, p: float) -> None:
        """幽影：2 格/拍穿路障 + 闪避 50% 重炮，随后被机枪高频锁影一发秒杀。"""
        s = self.s
        sh = UNITS[2]
        mg_vs_sh = TOWERS[0].damage + MG_SHADOW_BONUS
        resist_pct = round(SHADOW_MORTAR_RESIST * 100)
        _draw_stage_pill(
            s,
            f"穿障 + 闪避 {resist_pct}% 迫击炮 · 机枪锁影 -{mg_vs_sh} 一发秒杀",
            820,
            173,
            VIOLET,
        )

        # 中场路障防线 + 后排机枪塔
        for r in (1, 2, 3):
            tower(s, *_cell_center(4, r), 3, 20)
        mg_pos = _cell_center(8, 1)
        _draw_range_tiles(s, (8, 1), 3, TEAL, alpha=22)
        tower(s, *mg_pos, 0, 21)

        kill_t = 0.72
        col = 0.8 + min(p, kill_t) * 10.6
        sx, sy = _cell_center(col, 2)

        if p < kill_t:
            # 紫色高速残影
            for ghost_i in (3, 2, 1):
                gc = col - ghost_i * 0.55
                if gc >= 0.6:
                    gx, gy = _cell_center(gc, 2)
                    dot(s, "#5e3d8f", (gx, gy), 13 - ghost_i * 2)
            enemy(s, sx, sy, 2, 18)
            _draw_hp_bar(s, sx, sy, sh.health, sh.health, VIOLET, width=32)
            if 3.2 <= col <= 5.4:
                _draw_stage_pill(s, "穿透路障!", sx, sy - 28, VIOLET, font_size=12)
        else:
            kp = (p - kill_t) / (1.0 - kill_t)
            if kp < 0.35:
                _draw_beam(s, mg_pos, (sx, sy), TEAL, width=4)
            _draw_kill_burst(s, sx, sy, kp)
            _draw_float_dmg(s, f"-{mg_vs_sh} 锁影秒杀!", sx, sy, kp, GOLD)

    # ------------------------------------------------------------------
    # 主绘制：顶栏 + 左列种子卡/克制速览 + 右列动态展示台/参数/摆法提示
    # ------------------------------------------------------------------

    def draw(self) -> pg.Surface:
        s = self.s
        self.buttons = []
        hover_tip: tuple[str, tuple[int, int], str] | None = None
        s.fill(BG)

        # 统一 72px 顶栏 + 一体化连接式页签
        hdr_btns = draw_screen_header(
            s,
            "战术图鉴",
            actions=[("replay_anim", "retry", "normal")],
            mouse=self.mouse,
            height=72,
            back_action="close",
            back_label="返回",
            back_badge="Esc",
        )
        self.buttons.extend(hdr_btns)
        for rect_h, act_h in hdr_btns:
            if act_h == "replay_anim" and rect_h.collidepoint(self.mouse):
                hover_tip = ("重播演示动画 [Space]", self.mouse, CYAN)

        tab_btns = draw_tabs(
            s,
            (226, 15, 332, 42),
            (
                ("tab:towers", "防御建筑", "shield", str(len(TOWER_ENTRIES))),
                ("tab:enemies", "敌方兵种", "sword", str(len(ENEMY_ENTRIES))),
            ),
            f"tab:{self.tab}",
            mouse=self.mouse,
            accent=TEAL if self.tab == "towers" else GOLD,
            font_size=TYPO["body"],
        )
        self.buttons.extend(tab_btns)

        # 左列上：PvZ 风格统一等高种子卡片列表 (24, 88, 420, 496)
        draw_panel(
            s, (24, 88, 420, 496), style="panel", accent=TEAL if self.tab == "towers" else ORANGE
        )
        draw_icon(
            s,
            "shield" if self.tab == "towers" else "sword",
            48,
            116,
            19,
            TEAL if self.tab == "towers" else ORANGE,
        )
        txt(s, "防御建筑" if self.tab == "towers" else "敌方兵种", 68, 116, TYPO["h2"], INK, True)
        txt(
            s,
            f"{self.index + 1} / {len(self.entries)}",
            424,
            116,
            TYPO["caption"],
            MUTED,
            True,
            "right",
        )
        ln(s, EDGE, (40, 138), (428, 138))

        entries = self.entries
        card_h = 98
        card_gap = 10
        for idx, item in enumerate(entries):
            cy = 152 + idx * (card_h + card_gap)
            cbox = pg.Rect(40, cy, 388, card_h)
            self.buttons.append((cbox, f"pick:{idx}"))
            active = idx == self.index
            hov = cbox.collidepoint(self.mouse)
            draw_card(s, cbox, selected=active, hover=hov, accent=item.accent, stripe=True)

            # 左侧图标框
            icon_box = pg.Rect(cbox.x + 14, cbox.centery - 30, 60, 60)
            rect(s, "#101b27", icon_box, 10)
            rect(s, item.accent if active else EDGE, icon_box, 10, 1)
            if active:
                glow(s, icon_box.centerx, icon_box.centery, 26, item.accent, 90)
            if item.tab == "towers":
                tower(s, icon_box.centerx, icon_box.centery, item.kind, 22)
            else:
                enemy(s, icon_box.centerx, icon_box.centery, item.kind, 20)

            # 中部名称 + 角色胶囊
            txt(
                s,
                item.name,
                cbox.x + 88,
                cbox.centery - 14,
                TYPO["h2"],
                INK if not active else item.accent,
                True,
            )
            draw_badge(
                s,
                cbox.x + 88,
                cbox.centery + 8,
                item.role_tag,
                color=item.accent,
                bg="#101f2b",
                font_size=12,
                height=22,
            )

            # 右侧费用胶囊 + 快捷键角标
            cost_pill = pg.Rect(cbox.right - 104, cbox.centery - 15, 92, 30)
            rect(s, "#121f2b", cost_pill, 8)
            rect(s, EDGE, cost_pill, 8, 1)
            draw_icon(s, "coin", cost_pill.x + 16, cost_pill.centery, 14, GOLD)
            txt(s, item.cost_text, cost_pill.x + 30, cost_pill.centery, TYPO["caption"], GOLD, True)
            txt(
                s,
                f"[{idx + 1}]",
                cbox.right - 22,
                cbox.y + 15,
                TYPO["micro"],
                MUTED,
                True,
                "center",
            )

        # 左列下：可点击跳转的克制速览 (24, 598, 420, 188)
        draw_panel(s, (24, 598, 420, 188), style="panel", accent=GOLD)
        draw_icon(s, "stats", 48, 624, 18, GOLD)
        txt(s, "克制速览", 68, 624, TYPO["h2"] - 1, INK, True)
        txt(s, "点击直达", 424, 624, TYPO["caption"] - 1, MUTED, False, "right")
        ln(s, EDGE, (40, 644), (428, 644))
        matchups = (
            (0, (2, 0), f"连射清潮 · +{MG_SHADOW_BONUS} 锁影", TEAL),
            (1, (1,), f"无视{HEAVY_ARMOR}甲 · 两枪秒重甲", CYAN),
            (2, (0,), f"{MORTAR_SPLASH_RADIUS} 格大范围清群", GOLD),
            (3, (0, 1), "聚怪导流 · 幽影可穿", ORANGE),
        )
        for m_idx, (t_kind, e_kinds, m_note, m_col) in enumerate(matchups):
            my = 666 + m_idx * 30
            mrow = pg.Rect(38, my - 13, 392, 26)
            m_hov = mrow.collidepoint(self.mouse)
            # 若当前已在对应防塔页则点击跳至克制敌军，否则跳至该防塔
            if self.tab == "towers" and self.index == t_kind:
                jump_act = f"jump:enemies:{e_kinds[0]}"
            else:
                jump_act = f"jump:towers:{t_kind}"
            self.buttons.append((mrow, jump_act))
            if m_hov:
                rect(s, "#1f3244", mrow, 6)
                rect(s, m_col, mrow, 6, 1)
            tower(s, 58, my, t_kind, 12)
            draw_icon(s, "arrow_right", 86, my, 13, m_col)
            for j, ek in enumerate(e_kinds):
                enemy(s, 112 + j * 28, my, ek, 11)
            txt(s, m_note, 420, my, TYPO["caption"], m_col, True, "right")

        # 右列：动态演示展示台 + 属性条 + 克制芯片 + 一句话摆法提示 (464, 88, 712, 698)
        cur = self.current
        draw_panel(s, (464, 88, 712, 698), style="panel", accent=cur.accent)

        # 标题行
        if cur.tab == "towers":
            tower(s, 508, 122, cur.kind, 20)
        else:
            enemy(s, 508, 122, cur.kind, 19)
        txt(s, cur.name, 540, 122, TYPO["h1"] - 1, INK, True)
        draw_badge(
            s,
            646,
            110,
            cur.role_tag,
            color=cur.accent,
            bg="#10212e",
            font_size=TYPO["caption"],
            height=24,
        )

        # 动画循环进度条
        prog_bar = pg.Rect(986, 118, 168, 8)
        rect(s, "#0e1925", prog_bar, 4)
        fill_w = max(6, round(prog_bar.width * ((self._t % CYCLE_SEC) / CYCLE_SEC)))
        rect(s, cur.accent, (prog_bar.x, prog_bar.y, fill_w, prog_bar.height), 4)

        # 核心动画演示舞台 (484, 154, 672, 316)
        self._animate_stage(cur)

        # 下方 Row A: 4 张带视觉对比条的属性卡片 (y=482..552)
        stat_w = 160
        stat_gap = 10
        for idx, (s_icon, s_label, s_val, s_ratio) in enumerate(cur.stats):
            sx = 484 + idx * (stat_w + stat_gap)
            sbox = pg.Rect(sx, 482, stat_w, 70)
            draw_panel(s, sbox, style="card", radius=10)
            draw_icon(s, s_icon, sx + 22, sbox.y + 24, 18, cur.accent)
            txt(s, s_label, sx + 38, sbox.y + 18, TYPO["caption"] - 1, MUTED, True)
            txt(
                s,
                s_val,
                sx + 38,
                sbox.y + 38,
                TYPO["body"] - 1,
                INK,
                True,
                maxw=114,
                ellipsis=True,
            )
            draw_stat_bar(
                s,
                (sx + 14, sbox.bottom - 13, stat_w - 28, 6),
                s_ratio,
                1.0,
                color=cur.accent,
                radius=3,
            )

        # 下方 Row B: 擅长/克制 & 注意/弱点 视觉芯片 (y=564..646)
        for col_idx, (title, body, icons, accent_c) in enumerate(
            (
                (cur.good_title, cur.good_text, cur.good_icons, TEAL),
                (cur.warn_title, cur.warn_text, cur.warn_icons, ORANGE),
            )
        ):
            bx = 484 + col_idx * 342
            mbox = pg.Rect(bx, 564, 330, 82)
            draw_panel(s, mbox, style="card", border_color=accent_c, radius=10)
            txt(s, title, bx + 16, mbox.y + 22, TYPO["caption"], accent_c, True)
            ix = bx + mbox.width - 24
            for kind_type, kind_id in reversed(icons):
                if kind_type == "tower":
                    tower(s, ix, mbox.y + 22, kind_id, 13)
                else:
                    enemy(s, ix, mbox.y + 22, kind_id, 12)
                ix -= 30
            txt(s, body, bx + 16, mbox.y + 54, TYPO["body"], INK, True, maxw=298, ellipsis=True)

        # 下方 Row C: 一句话针对性摆法提示气泡 (y=660..714)
        draw_callout(
            s,
            cur.tip,
            (484, 660, 672, 54),
            step_badge="摆法",
            accent=GOLD,
            icon="advisor",
        )

        # 下方 Row D: 上一项 / 下一项 翻页栏 (y=728..768)
        prev_btn = pg.Rect(484, 728, 126, 40)
        next_btn = pg.Rect(1030, 728, 126, 40)
        self.buttons.append((prev_btn, "prev"))
        self.buttons.append((next_btn, "next"))
        draw_button(
            s,
            prev_btn,
            "上一项",
            hover=prev_btn.collidepoint(self.mouse),
            icon="arrow_left",
            font_size=TYPO["body"] - 1,
        )
        txt(
            s,
            "方向键 / 滚轮切换  ·  Tab 切页  ·  Space 重播",
            820,
            748,
            TYPO["caption"],
            MUTED,
            False,
            "center",
        )
        draw_button(
            s,
            next_btn,
            "下一项",
            hover=next_btn.collidepoint(self.mouse),
            icon="arrow_right",
            font_size=TYPO["body"] - 1,
        )

        if hover_tip is not None:
            draw_tooltip(s, hover_tip[0], hover_tip[1], accent=hover_tip[2])
        return s
