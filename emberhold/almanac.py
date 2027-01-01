"""「战地锻炉手抄本」动态战术图鉴：昼灰余烬 × 熔金炉火风格（自适应 W×H，默认 1280×800）。"""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pygame as pg

from .art import (
    H,
    W,
    blast_ring,
    dot,
    enemy,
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
from .simulation import effective_damage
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

# Bundle C 昼灰余烬 × 熔金炉火语义色板（零 mint-green UI 高亮，保证 WCAG AA 对比度）
_BG = "#141821"
_PANEL_BG = "#1a1f29"
_CARD_BG = "#212734"
_STAGE_FRAME = "#151922"
_EDGE = "#464f62"
_BRASS = "#b89052"
_BRASS_DIM = "#6e5637"
_OUTLINE = "#15121d"
_BONE = "#f2ede4"
_MUTED = "#a7b1c2"
_FORGE_GOLD = "#ffb347"
_MG_BRASS = "#e6b35a"
_SNIPER_BLUE = "#6ed6ff"
_MORTAR_ORANGE = "#ff923c"
_BARRICADE_STONE = "#9ca8ba"
_SCOUT_SCARLET = "#ff6b4a"
_HEAVY_CRIMSON = "#e04856"
_SHADOW_VIOLET = "#b49bff"
_GOOD_ACCENT = "#ffb347"
_WARN_ACCENT = "#e8545f"

_TOWER_ACCENTS: dict[int, str] = {
    0: _MG_BRASS,
    1: _SNIPER_BLUE,
    2: _FORGE_GOLD,
    3: _BARRICADE_STONE,
}
_ENEMY_ACCENTS: dict[int, str] = {
    0: _SCOUT_SCARLET,
    1: _HEAVY_CRIMSON,
    2: _SHADOW_VIOLET,
}


# ---------------------------------------------------------------------------
# 自包含 forge 精灵加载与缓存（支持 PyInstaller _MEIPASS，缺失时无缝降级 art.*）
# ---------------------------------------------------------------------------


def _forge_root() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "assets" / "forge"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parents[1] / "assets" / "forge"


def _to_rgba(surf: pg.Surface) -> pg.Surface:
    if pg.display.get_surface() is not None:
        return surf.convert_alpha()
    out = pg.Surface(surf.get_size(), pg.SRCALPHA)
    out.blit(surf, (0, 0))
    return out


@lru_cache(maxsize=1)
def _load_manifest() -> dict[str, Any]:
    path = _forge_root() / "manifest.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {}


@lru_cache(maxsize=128)
def _load_png(rel_path: str) -> pg.Surface | None:
    if not rel_path:
        return None
    path = _forge_root() / rel_path
    if not path.is_file():
        return None
    try:
        return _to_rgba(pg.image.load(str(path)))
    except (pg.error, OSError):
        return None


@lru_cache(maxsize=64)
def _load_sheet_frames(rel_path: str, fw: int, fh: int, count: int) -> tuple[pg.Surface, ...]:
    sheet = _load_png(rel_path)
    if sheet is None or fw <= 0 or fh <= 0:
        return ()
    frames: list[pg.Surface] = []
    sw, sh = sheet.get_size()
    actual = max(1, min(count, sw // fw)) if count > 0 else max(1, sw // fw)
    for i in range(actual):
        rect_sub = pg.Rect(i * fw, 0, fw, min(fh, sh))
        if rect_sub.right <= sw:
            sub = pg.Surface((rect_sub.width, rect_sub.height), pg.SRCALPHA)
            sub.blit(sheet, (0, 0), rect_sub)
            frames.append(sub)
    return tuple(frames)


@lru_cache(maxsize=64)
def _scaled_cached(surf: pg.Surface, width: int, height: int) -> pg.Surface:
    return pg.transform.scale(surf, (max(1, width), max(1, height)))


@lru_cache(maxsize=16)
def _quarter_glow(radius: int, color_hex: str, alpha: int) -> pg.Surface:
    r = max(6, radius // 4)
    small = pg.Surface((r * 2, r * 2), pg.SRCALPHA)
    rgb = pg.Color(color_hex)[:3]
    for i in range(r, 0, -1):
        a = max(0, min(255, int(alpha * (1.0 - i / r) ** 1.8)))
        if a > 0:
            pg.draw.circle(small, (*rgb, a), (r, r), i)
    return pg.transform.smoothscale(small, (radius * 2, radius * 2))


@lru_cache(maxsize=16)
def _ground_shadow(w: int, h: int, alpha: int = 105) -> pg.Surface:
    surf = pg.Surface((w, h), pg.SRCALPHA)
    pg.draw.ellipse(surf, (10, 9, 16, alpha), surf.get_rect())
    return surf


@lru_cache(maxsize=128)
def _tower_weapon_rotated(
    kind: int, tier: int, frame_idx: int, angle_bucket: int, scale: float
) -> pg.Surface | None:
    manifest = _load_manifest()
    t_info = manifest.get("towers", {}).get(f"tower_{kind}", {})
    lvl_info = t_info.get("levels", {}).get(f"lvl{max(1, min(3, tier))}")
    if not lvl_info:
        return None
    fw, fh = lvl_info.get("weapon_frame_size", [32, 32])
    count = int(lvl_info.get("weapon_frames", 1))
    frames = _load_sheet_frames(lvl_info.get("weapon", ""), fw, fh, count)
    if not frames:
        return None
    src = frames[frame_idx % len(frames)]
    scaled = _scaled_cached(src, round(src.get_width() * scale), round(src.get_height() * scale))
    if angle_bucket % 360 == 0:
        return scaled
    return pg.transform.rotate(scaled, angle_bucket)


def _draw_forged_tower(
    s: pg.Surface,
    cx: int,
    cy: int,
    kind: int,
    *,
    scale: float = 1.0,
    tier: int = 2,
    aim_target: tuple[int, int] | None = None,
    weapon_frame: int = 0,
    fallback_r: int = 21,
) -> tuple[int, int]:
    """绘制锻造 Foozle 塔底座 + 旋转炮头；缺失素材时降级 art.tower()。返回炮口中心。"""
    manifest = _load_manifest()
    t_info = manifest.get("towers", {}).get(f"tower_{kind}", {})
    if kind == 3:
        path = t_info.get("path", "towers/tower_3_barricade.png")
        raw = _load_png(path)
        if raw is not None:
            sc = _scaled_cached(
                raw, round(raw.get_width() * scale), round(raw.get_height() * scale)
            )
            sh = _ground_shadow(round(sc.get_width() * 0.96), max(8, round(10 * scale)), 110)
            s.blit(sh, sh.get_rect(center=(cx, cy + round(10 * scale))).topleft)
            s.blit(sc, sc.get_rect(midbottom=(cx, cy + round(14 * scale))).topleft)
            return (cx, cy)
        tower(s, cx, cy, kind, fallback_r)
        return (cx, cy)

    lvl_info = t_info.get("levels", {}).get(f"lvl{max(1, min(3, tier))}")
    if not lvl_info:
        tower(s, cx, cy, kind, fallback_r)
        return (cx, cy)
    base_raw = _load_png(lvl_info.get("base", ""))
    if base_raw is None:
        tower(s, cx, cy, kind, fallback_r)
        return (cx, cy)

    bw = round(base_raw.get_width() * scale)
    bh = round(base_raw.get_height() * scale)
    base_img = _scaled_cached(base_raw, bw, bh)
    anchor_x, anchor_y = lvl_info.get(
        "anchor_foot", [base_raw.get_width() // 2, base_raw.get_height() - 2]
    )
    mount_x, mount_y = lvl_info.get(
        "base_mount", [base_raw.get_width() / 2, base_raw.get_height() * 0.3]
    )

    foot_y = cy + round(15 * scale)
    bx = cx - round(anchor_x * scale)
    by = foot_y - round(anchor_y * scale)

    sh = _ground_shadow(round(34 * scale), max(8, round(12 * scale)), 115)
    s.blit(sh, sh.get_rect(center=(cx, foot_y - round(1 * scale))).topleft)
    s.blit(base_img, (bx, by))

    pivot_xy = (bx + round(mount_x * scale), by + round(mount_y * scale))
    base_angle_deg = float(lvl_info.get("base_angle_deg", t_info.get("base_angle_deg", -90)))
    if aim_target is not None:
        dx = aim_target[0] - pivot_xy[0]
        dy = aim_target[1] - pivot_xy[1]
        ccw_deg = base_angle_deg - math.degrees(math.atan2(dy, dx))
    else:
        ccw_deg = -45.0 if kind == 1 else 0.0
    angle_bucket = int(round(ccw_deg / 5.0) * 5) % 360

    weapon_img = _tower_weapon_rotated(kind, tier, weapon_frame, angle_bucket, scale)
    if weapon_img is not None:
        s.blit(weapon_img, weapon_img.get_rect(center=pivot_xy).topleft)
    return pivot_xy


def _draw_forged_enemy(
    s: pg.Surface,
    cx: int,
    cy: int,
    kind: int,
    *,
    scale: float = 1.45,
    state: str = "run",
    frame_idx: int = 0,
    flip_x: bool = False,
    hit_flash: bool = False,
    float_px: int = 0,
    phasing: bool = False,
    fallback_r: int = 17,
) -> None:
    """与主战场共用敌军剪影、步态与受击表现。"""
    running = state == "run" and kind != 2
    enemy(
        s,
        cx,
        cy + float_px,
        kind,
        round(18 * scale),
        phase=(frame_idx + 0.1) / (9 if running else 4),
        hop=(1, 2, 1, 3)[frame_idx % 4] if running else 0,
        ground_shadow=True,
        facing=-1 if flip_x else 1,
        hit_flash=float(hit_flash),
        phasing=phasing,
    )


def _draw_vfx_frame(
    s: pg.Surface, name: str, cx: int, cy: int, progress: float, scale: float = 1.6
) -> bool:
    """播放 assets/forge/vfx/ 下的 spritefx 序列帧（NEAREST 放大）。"""
    if not (0.0 <= progress <= 1.0):
        return False
    manifest = _load_manifest()
    meta = manifest.get("vfx", {}).get(name)
    if not meta:
        return False
    fw, fh = meta.get("frame_size", [32, 32])
    count = int(meta.get("frames", 1))
    frames = _load_sheet_frames(meta.get("path", ""), fw, fh, count)
    if not frames:
        return False
    idx = min(len(frames) - 1, max(0, int(progress * len(frames))))
    img = frames[idx]
    scaled = _scaled_cached(img, round(img.get_width() * scale), round(img.get_height() * scale))
    s.blit(scaled, scaled.get_rect(center=(cx, cy)).topleft)
    return True


@lru_cache(maxsize=8)
def _build_stage_backdrop(biome: str, cell_size: int) -> pg.Surface:
    """预烘焙手抄本演示竞技场石砖底板（pass / citadel 双主题 + 路径槽 + 墙垛边框）。"""
    bw = STAGE_COLS * cell_size
    bh = STAGE_ROWS * cell_size
    surf = pg.Surface((bw, bh))
    surf.fill((28, 33, 44))

    prefix = "citadel" if biome == "citadel" else "pass"
    floors = [
        img for i in range(4) if (img := _load_png(f"tiles/{prefix}_floor_{i}.png")) is not None
    ]
    paths = (
        [img for i in range(2) if (img := _load_png(f"tiles/pass_path_{i}.png")) is not None]
        if prefix == "pass"
        else []
    )
    veins = (
        [img for i in range(3) if (img := _load_png(f"tiles/citadel_vein_{i}.png")) is not None]
        if prefix == "citadel"
        else []
    )
    wall_top = _load_png(f"tiles/{prefix}_wall_top.png")
    b_tile = _load_png("tiles/battlement_h.png")

    for row in range(STAGE_ROWS):
        for col in range(STAGE_COLS):
            tx, ty = col * cell_size, row * cell_size
            idx = (col * 7 + row * 13) % max(1, len(floors))
            if row == 2 and paths:
                tile_img = paths[(col + row) % len(paths)]
            elif floors:
                tile_img = floors[idx]
            else:
                tile_img = None
            if tile_img is not None:
                surf.blit(_scaled_cached(tile_img, cell_size, cell_size), (tx, ty))
            else:
                fill = "#2d3444" if (col + row) % 2 == 0 else "#272d3c"
                rect(surf, fill, (tx + 1, ty + 1, cell_size - 2, cell_size - 2), 3)
            # 极轻微石缝网格保持战术可读性
            ln(surf, "#1b202b", (tx, ty), (tx + cell_size, ty), 1)
            ln(surf, "#1b202b", (tx, ty), (tx, ty + cell_size), 1)
            if prefix == "citadel" and veins and (col * 5 + row * 3) % 7 == 0:
                v_img = _scaled_cached(veins[(col + row) % len(veins)], cell_size, cell_size).copy()
                v_img.set_alpha(90)
                surf.blit(v_img, (tx, ty))

    # 上下石墙边沿压条
    if wall_top is not None:
        strip = _scaled_cached(wall_top, cell_size, max(8, cell_size // 5))
        for col in range(STAGE_COLS):
            surf.blit(strip, (col * cell_size, 0))
    if b_tile is not None:
        edge_h = max(8, cell_size // 5)
        strip_b = _scaled_cached(b_tile, cell_size, edge_h)
        for col in range(STAGE_COLS):
            surf.blit(strip_b, (col * cell_size, bh - edge_h))

    # 四角预焙低 α 暖色火盆环境光（α≤26%）
    halo = _quarter_glow(round(cell_size * 1.9), "#ff9438" if prefix == "pass" else "#b868ff", 58)
    for hx, hy in ((18, 18), (bw - 18, 18), (18, bh - 18), (bw - 18, bh - 18)):
        surf.blit(halo, (hx - halo.get_width() // 2, hy - halo.get_height() // 2))
    return surf


def _draw_ornate_divider(s: pg.Surface, x: int, y: int, width: int, ornate: bool = False) -> None:
    rel = "ui/divider_ornate.png" if ornate else "ui/divider_h.png"
    img = _load_png(rel)
    if img is not None:
        dh = 10 if ornate else 6
        if ornate:
            hw = max(24, width // 2)
            seg = pg.transform.scale(img, (hw, dh))
            s.blit(seg, (x, y - dh // 2))
            s.blit(pg.transform.flip(seg, True, False), (x + width - hw, y - dh // 2))
        else:
            s.blit(pg.transform.scale(img, (width, dh)), (x, y - dh // 2))
        return
    ln(s, _BRASS_DIM, (x, y), (x + width, y), 1)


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
    """按最新 config 数值与 effective_damage() 动态构建 4 座防御建筑与 3 种敌军的图鉴条目。"""
    mg, sn, mo, br = TOWERS
    sc, hv, sh = UNITS
    raw_splash = int(mo.damage * MORTAR_SPLASH_RATIO)
    splash_pct = round(MORTAR_SPLASH_RATIO * 100)
    mg_vs_sc = effective_damage(mg.damage, 0, 0)
    mg_vs_hv = effective_damage(mg.damage, 0, 1)
    mg_vs_sh = effective_damage(mg.damage, 0, 2)
    sn_vs_hv = effective_damage(sn.damage, 1, 1)
    sn_vs_sh = effective_damage(sn.damage, 1, 2)
    mo_vs_sh_direct = effective_damage(mo.damage, 2, 2)
    mo_vs_sh_splash = effective_damage(raw_splash, 2, 2)
    mg_shots_sc = math.ceil(sc.health / mg_vs_sc)
    mg_shots_sh = math.ceil(sh.health / mg_vs_sh)
    sn_shots_hv = math.ceil(hv.health / sn_vs_hv)
    sh_left_after_sn = max(0, sh.health - sn_vs_sh)
    mortar_take_pct = round(SHADOW_MORTAR_RESIST * 100)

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
            accent=_TOWER_ACCENTS[0],
            cost_text=f"{mg.cost} 金",
            stats=(
                ("coin", "造价", f"{mg.cost} 金", mg.cost / max_t_cost),
                ("heatmap", "射程", f"{mg.radius} 格", mg.radius / max_t_rad),
                ("sword", "伤害", f"{mg.damage} / 影{mg_vs_sh}", mg.damage / max_t_dmg),
                ("speed", "攻速", "3 发换弹", 3 / 5),
            ),
            good_title="擅长克制",
            good_text=f"对幽影+{MG_SHADOW_BONUS}({mg_vs_sh}) {mg_shots_sh}拍击杀 · 压制斥候",
            good_icons=(("enemy", 2), ("enemy", 0)),
            warn_title="注意弱点",
            warn_text=f"打重甲受 {HEAVY_ARMOR} 甲减伤仅 {mg_vs_hv} 伤",
            warn_icons=(("enemy", 1),),
            tip=(f"每拍一发，三发后停两拍；打重甲仅 {mg_vs_hv} 伤，需配狙击塔补破甲"),
        ),
        AlmanacEntry(
            tab="towers",
            kind=1,
            slug="sniper",
            name=sn.name,
            role_tag="破甲重创",
            accent=_TOWER_ACCENTS[1],
            cost_text=f"{sn.cost} 金",
            stats=(
                ("coin", "造价", f"{sn.cost} 金", sn.cost / max_t_cost),
                ("heatmap", "射程", f"{sn.radius} 格", sn.radius / max_t_rad),
                ("sword", "伤害", f"{sn.damage} / 甲{sn_vs_hv}", sn.damage / max_t_dmg),
                ("speed", "攻速", f"每 {sn.interval} 拍", _rate_ratio(sn.interval)),
            ),
            good_title="擅长克制",
            good_text=f"无视{HEAVY_ARMOR}甲+{SNIPER_HEAVY_BONUS}破甲({sn_vs_hv}) · {sn_shots_hv}枪杀重甲",
            good_icons=(("enemy", 1),),
            warn_title="注意弱点",
            warn_text=f"攻速较慢 · 对幽影单发 {sn_vs_sh} 留 {sh_left_after_sn} 血",
            warn_icons=(("enemy", 2), ("enemy", 0)),
            tip=(
                f"后排超远点杀重甲（{sn_shots_hv} 枪击杀 {hv.health} 血）；"
                f"对 {sh.health} 血幽影留残血，需交叉火力收割"
            ),
        ),
        AlmanacEntry(
            tab="towers",
            kind=2,
            slug="mortar",
            name=mo.name,
            role_tag="范围轰炸",
            accent=_TOWER_ACCENTS[2],
            cost_text=f"{mo.cost} 金",
            stats=(
                ("coin", "造价", f"{mo.cost} 金", mo.cost / max_t_cost),
                ("heatmap", "射程", f"{mo.radius} 格", mo.radius / max_t_rad),
                ("sword", "伤害", f"{mo.damage} / 溅{raw_splash}", mo.damage / max_t_dmg),
                ("speed", "攻速", f"每 {mo.interval} 拍", _rate_ratio(mo.interval)),
            ),
            good_title="擅长克制",
            good_text=f"{MORTAR_SPLASH_RADIUS} 格 {splash_pct}%({raw_splash}伤)溅射清扎堆斥候",
            good_icons=(("enemy", 0),),
            warn_title="注意弱点",
            warn_text=f"幽影炮伤×{SHADOW_MORTAR_RESIST:.2f}(直{mo_vs_sh_direct}/溅{mo_vs_sh_splash})",
            warn_icons=(("enemy", 2), ("enemy", 1)),
            tip=(
                f"配路障聚怪清 {sc.health} 血扎堆斥候；"
                "但 AI 会错峰或分兵规避溅射，且幽影大幅减免炮伤"
            ),
        ),
        AlmanacEntry(
            tab="towers",
            kind=3,
            slug="barricade",
            name=br.name,
            role_tag="聚怪导流",
            accent=_TOWER_ACCENTS[3],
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
            good_text="紧贴攻击塔延长地面路线并引导聚怪",
            good_icons=(("enemy", 0), ("enemy", 1)),
            warn_title="注意弱点",
            warn_text="第 3 波幽影可穿障突防，须补交叉火力",
            warn_icons=(("enemy", 2),),
            tip="紧贴攻击塔拉长地面路线并引导聚怪；第 3 波幽影穿障前在直通线布置交叉火力",
        ),
    )

    enemy_entries = (
        AlmanacEntry(
            tab="enemies",
            kind=0,
            slug="scout",
            name=sc.name,
            role_tag="快兵渗透",
            accent=_ENEMY_ACCENTS[0],
            cost_text=f"{sc.cost} 预算",
            stats=(
                ("coin", "造价", f"{sc.cost} 预算", sc.cost / max_u_cost),
                ("heart", "生命", f"{sc.health} HP", sc.health / max_u_hp),
                ("flag", "突破", f"-{sc.damage} 炉心", sc.damage / max_u_dmg),
                ("speed", "移速", "1 格 / 拍", 0.55),
            ),
            good_title="敌方特点",
            good_text=f"中低造价推进，漏一只扣 {sc.damage} 炉心",
            good_icons=(("enemy", 0),),
            warn_title="克制解法",
            warn_text=f"怕 {MORTAR_SPLASH_RADIUS} 格溅射；单机枪需 {mg_shots_sc} 拍击杀",
            warn_icons=(("tower", 2), ("tower", 0)),
            tip=(f"1 格/拍推进，单座机枪需 {mg_shots_sc} 拍击杀；AI 会用错峰或分兵规避迫击炮溅射"),
        ),
        AlmanacEntry(
            tab="enemies",
            kind=1,
            slug="heavy",
            name=hv.name,
            role_tag="铁罐重锤",
            accent=_ENEMY_ACCENTS[1],
            cost_text=f"{hv.cost} 预算",
            stats=(
                ("coin", "造价", f"{hv.cost} 预算", hv.cost / max_u_cost),
                ("heart", "生命", f"{hv.health} HP", hv.health / max_u_hp),
                ("flag", "突破", f"-{hv.damage} 炉心", hv.damage / max_u_dmg),
                ("shield", "护甲", f"减伤 {HEAVY_ARMOR} · 偶拍走", 0.3),
            ),
            good_title="敌方特点",
            good_text=f"高血高甲扛线掩护集结强冲，突破 -{hv.damage}",
            good_icons=(("enemy", 1),),
            warn_title="克制解法",
            warn_text=f"狙击无视护甲打 {sn_vs_hv} 伤（{sn_shots_hv} 枪击杀）",
            warn_icons=(("tower", 1), ("tower", 3)),
            tip=f"机枪打重甲仅伤 {mg_vs_hv}；务必配狙击塔优先破甲点杀，防快兵借掩护强冲",
        ),
        AlmanacEntry(
            tab="enemies",
            kind=2,
            slug="shadow",
            name=sh.name,
            role_tag="闪炮穿障",
            accent=_ENEMY_ACCENTS[2],
            cost_text=f"{sh.cost} 预算",
            stats=(
                ("coin", "造价", f"{sh.cost} 预算", sh.cost / max_u_cost),
                ("heart", "生命", f"{sh.health} HP", sh.health / max_u_hp),
                ("flag", "突破", f"-{sh.damage} 炉心", sh.damage / max_u_dmg),
                ("speed", "移速", f"2格/拍 炮{mortar_take_pct}%", 1.0),
            ),
            good_title="敌方特点",
            good_text=f"第 3 波解锁，穿障且炮伤仅直{mo_vs_sh_direct}/溅{mo_vs_sh_splash}",
            good_icons=(("tower", 3), ("tower", 2)),
            warn_title="克制解法",
            warn_text=f"机枪锁影 {mg_vs_sh}({mg_shots_sh}拍) · 狙击 {sn_vs_sh} 留残血",
            warn_icons=(("tower", 0), ("tower", 1)),
            tip="机枪能一击拦截幽影，注意用交叉火力覆盖换弹间隙",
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


@dataclass(frozen=True)
class _LayoutMetrics:
    pad: int
    top: int
    body_h: int
    left_x: int
    left_w: int
    left_top_h: int
    left_bot_y: int
    left_bot_h: int
    right_x: int
    right_w: int
    stage_box: pg.Rect
    stage_x: int
    stage_y: int
    stage_cell: int
    stage_cx: int


def _compute_layout() -> _LayoutMetrics:
    pad = 24
    gap = 20
    top = 86
    body_h = H - top - 16
    left_x = pad
    left_w = min(432, max(408, W // 3))
    left_bot_h = 188
    left_top_h = body_h - left_bot_h - 14
    left_bot_y = top + left_top_h + 14
    right_x = left_x + left_w + gap
    right_w = W - right_x - pad

    stage_box = pg.Rect(right_x + 20, top + 66, right_w - 40, min(322, max(296, body_h - 374)))
    avail_w = stage_box.width - 76
    avail_h = stage_box.height - 54
    stage_cell = max(44, min(52, avail_w // STAGE_COLS, avail_h // STAGE_ROWS))
    grid_w = stage_cell * STAGE_COLS
    grid_h = stage_cell * STAGE_ROWS
    stage_x = stage_box.x + (stage_box.width - grid_w) // 2
    stage_y = stage_box.y + 42 + (avail_h - grid_h) // 2
    return _LayoutMetrics(
        pad=pad,
        top=top,
        body_h=body_h,
        left_x=left_x,
        left_w=left_w,
        left_top_h=left_top_h,
        left_bot_y=left_bot_y,
        left_bot_h=left_bot_h,
        right_x=right_x,
        right_w=right_w,
        stage_box=stage_box,
        stage_x=stage_x,
        stage_y=stage_y,
        stage_cell=stage_cell,
        stage_cx=stage_box.centerx,
    )


def _draw_hp_bar(
    s: pg.Surface, cx: int, cy: int, hp: float, max_hp: float, color: str, width: int = 34
) -> None:
    ratio = max(0.0, min(1.0, hp / max(1.0, max_hp)))
    bx = cx - width // 2
    by = cy - 28
    rect(s, "#0e1018", (bx - 1, by - 1, width + 2, 7), 2)
    rect(s, "#252936", (bx, by, width, 5), 2)
    if ratio > 0:
        rect(s, color, (bx, by, max(2, round(width * ratio)), 5), 2)


def _draw_stage_pill(
    s: pg.Surface, text: str, cx: int, cy: int, color: str, *, font_size: int = 12
) -> None:
    from .art import label as render_label

    surf = render_label(text, font_size, color, True)
    pw = surf.get_width() + 18
    ph = surf.get_height() + 7
    box = pg.Rect(0, 0, pw, ph)
    box.center = (cx, cy)
    rect(s, "#12151e", box, 8)
    rect(s, color, box, 8, 1)
    txt(s, text, *box.center, font_size, color, True, "center")


def _draw_float_dmg(
    s: pg.Surface, text: str, cx: int, cy: int, progress: float, color: str
) -> None:
    if not (0.0 <= progress <= 1.0):
        return
    y = round(cy - 40 - progress * 20)
    txt(s, text, cx + 1, y + 1, 13, _OUTLINE, True, "center")
    txt(s, text, cx, y, 13, color, True, "center")


def _draw_armor_shield(s: pg.Surface, cx: int, cy: int, flash: bool = False) -> None:
    badge_x, badge_y = cx + 18, cy - 16
    col = _FORGE_GOLD if not flash else "#fff3d0"
    dot(s, _OUTLINE, (badge_x, badge_y), 11)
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
    ln(s, _OUTLINE, p1, p2, width + 2)
    ln(s, color, p1, p2, width)
    ln(s, _BONE, p1, p2, 1)
    if hit_glow:
        halo = _quarter_glow(26, color, 155)
        s.blit(halo, (p2[0] - halo.get_width() // 2, p2[1] - halo.get_height() // 2))


def _draw_kill_burst(s: pg.Surface, cx: int, cy: int, progress: float) -> None:
    if not (0.0 <= progress <= 1.0):
        return
    if _draw_vfx_frame(s, "hit_spark", cx, cy, progress, scale=1.45):
        return
    dot(s, _FORGE_GOLD, (cx, cy), max(4, round(6 + 22 * progress)), 2)
    for idx in range(6):
        ang = idx * math.tau / 6
        px = round(cx + math.cos(ang) * progress * 28)
        py = round(cy + math.sin(ang) * progress * 28)
        s.fill(_MORTAR_ORANGE, (px - 1, py - 1, 3, 3))


class AlmanacView:
    """独立动态战术图鉴「战地锻炉手抄本」：锻造石砖竞技场 + 实时 Foozle/0x72/spritefx 演示。"""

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
        self._anim_clock: float = 0.0
        self.practice = -1
        self.demo_speed = 1.0
        self._lm: _LayoutMetrics = _compute_layout()

    @property
    def entries(self) -> tuple[AlmanacEntry, ...]:
        return TOWER_ENTRIES if self.tab == "towers" else ENEMY_ENTRIES

    @property
    def current(self) -> AlmanacEntry:
        return self.entries[self.index]

    def _cell_center(self, col: float, row: float) -> tuple[int, int]:
        lm = self._lm
        return (
            round(lm.stage_x + (col + 0.5) * lm.stage_cell),
            round(lm.stage_y + (row + 0.5) * lm.stage_cell),
        )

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
        step = max(0.0, float(dt)) * self.demo_speed
        self._t = (self._t + step) % CYCLE_SEC
        self._anim_clock += step

    def action(self, key: str) -> None:
        if key == "practice":
            self.practice = (self.practice + 2) % 4 - 1
            self._t = 0
            self._play_click()
        elif key == "close":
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
        elif key == "speed":
            self.demo_speed = 0.5 if self.demo_speed == 1.0 else 1.0
            self._play_click()
        elif key == "seek":
            self._t = CYCLE_SEC * min(
                0.999, max(0.0, (self.mouse[0] - self.seek_rect.x) / self.seek_rect.width)
            )
            self._anim_clock = self._t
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
        elif k == pg.K_t and self.tab == "towers" and self.index < 3:
            self.action("practice")
        elif k == pg.K_s:
            self.action("speed")
        elif k == pg.K_SPACE:
            self.action("replay_anim")
        elif pg.K_1 <= k <= pg.K_4:
            idx = k - pg.K_1
            if idx < len(self.entries):
                self.select(idx)

    # ------------------------------------------------------------------
    # 锻造竞技场底座 + 7 段实时动画演示
    # ------------------------------------------------------------------

    def _draw_stage_grid(self, s: pg.Surface, accent: str, biome: str = "pass") -> None:
        lm = self._lm
        draw_panel(s, lm.stage_box, style="card", border_color=_BRASS_DIM, radius=10)
        rect(s, _STAGE_FRAME, lm.stage_box.inflate(-6, -6), 8)

        gw = STAGE_COLS * lm.stage_cell
        gh = STAGE_ROWS * lm.stage_cell
        grid_rect = pg.Rect(lm.stage_x - 3, lm.stage_y - 3, gw + 6, gh + 6)
        rect(s, _OUTLINE, grid_rect, 6)
        s.blit(_build_stage_backdrop(biome, lm.stage_cell), (lm.stage_x, lm.stage_y))
        rect(s, _BRASS_DIM, grid_rect, 6, 1)

        # 两侧独立石座上的动态微型火盆（居中落在左右留白槽，绝不压 border）
        b_idx = int(self._anim_clock * 9.0) % 4
        b_name = f"tiles/{'citadel_' if biome == 'citadel' else ''}brazier_{b_idx}.png"
        b_img = _load_png(b_name)
        if b_img is not None:
            left_gutter = (lm.stage_box.x + lm.stage_x) // 2
            right_gutter = (lm.stage_x + gw + lm.stage_box.right) // 2
            for bx in (left_gutter, right_gutter):
                by = lm.stage_y + gh // 2
                halo = _quarter_glow(34, "#ff9840" if biome == "pass" else "#b868ff", 58)
                s.blit(halo, (bx - halo.get_width() // 2, by - halo.get_height() // 2))
                rect(s, "#252b38", (bx - 12, by + 6, 24, 10), 3)
                rect(s, _BRASS_DIM, (bx - 12, by + 6, 24, 10), 3, 1)
                s.blit(b_img, b_img.get_rect(midbottom=(bx, by + 10)).topleft)

        txt(s, "实机演练", lm.stage_box.x + 14, lm.stage_box.y + 20, TYPO["caption"], accent, True)

    def _draw_range_tiles(
        self, s: pg.Surface, origin: tuple[int, int], radius: int, color: str, alpha: int = 34
    ) -> None:
        lm = self._lm
        rgb = pg.Color(color)[:3]
        tile = pg.Surface((lm.stage_cell - 2, lm.stage_cell - 2), pg.SRCALPHA)
        rect(tile, (*rgb, alpha), tile.get_rect(), 4)
        rect(tile, (*rgb, min(145, alpha * 2 + 12)), tile.get_rect(), 4, 1)
        oc, orow = origin
        for col in range(STAGE_COLS):
            for row in range(STAGE_ROWS):
                if abs(col - oc) + abs(row - orow) <= radius:
                    s.blit(
                        tile,
                        (
                            lm.stage_x + col * lm.stage_cell + 1,
                            lm.stage_y + row * lm.stage_cell + 1,
                        ),
                    )

    def _draw_mini_dashed_path(
        self, s: pg.Surface, cells: tuple[tuple[int, int], ...], color: str
    ) -> None:
        pts = [self._cell_center(c, r) for c, r in cells]
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            dx, dy = bx - ax, by - ay
            for start, end in ((0.14, 0.44), (0.58, 0.88)):
                p1 = (round(ax + dx * start), round(ay + dy * start))
                p2 = (round(ax + dx * end), round(ay + dy * end))
                ln(s, _OUTLINE, p1, p2, 5)
                ln(s, color, p1, p2, 3)

    def _animate_stage(self, entry: AlmanacEntry) -> None:
        s = self.s
        p = (self._t % CYCLE_SEC) / CYCLE_SEC
        biome = (
            "citadel"
            if (entry.tab == "enemies" and entry.kind == 2)
            or (entry.tab == "towers" and entry.kind == 2)
            else "pass"
        )
        self._draw_stage_grid(s, entry.accent, biome=biome)

        if entry.tab == "towers" and entry.kind < 3:
            box = self._lm.stage_box
            button = pg.Rect(box.right - 154, box.y + 5, 144, 29)
            self.buttons.append((button, "practice"))
            label = "切换靶标" if self.practice == -1 else "靶标 · " + UNITS[self.practice].name
            draw_button(
                s, button, label, badge="T", hover=button.collidepoint(self.mouse), font_size=13
            )
            if self.practice != -1:
                from .simulation import effective_damage

                k, u = entry.kind, self.practice
                damage = effective_damage(TOWERS[k].damage, k, u)
                progress = (self._t % 2.2) / 2.2
                a = self._cell_center(2, 2)
                b = self._cell_center(8, 2)
                col = entry.accent
                _draw_stage_pill(
                    s,
                    f"单次直击 {damage} 点   ·   不含溅射",
                    box.centerx,
                    box.y + 19,
                    col,
                    font_size=13,
                )
                tower(
                    s,
                    *a,
                    k,
                    32,
                    aim_angle=0,
                    flash=float(0.28 <= progress < 0.38),
                    phase=self._anim_clock,
                )
                enemy(
                    s, *b, u, 27, hit_flash=float(0.56 <= progress < 0.65), phase=self._anim_clock
                )
                if 0.28 <= progress < 0.56:
                    t = (progress - 0.28) / 0.28
                    x = a[0] + round((b[0] - a[0]) * t)
                    y = a[1] - round(65 * math.sin(t * math.pi)) if k == 2 else a[1]
                    if k == 1:
                        ln(s, col, a, (x, y), 3)
                    dot(s, col, (x, y), 6)
                if 0.56 <= progress < 0.9:
                    txt(
                        s,
                        f"−{damage}",
                        b[0],
                        b[1] - 42 - round(65 * (progress - 0.56)),
                        20,
                        col,
                        True,
                        "center",
                    )
                    pg.draw.circle(s, col, b, round(13 + 85 * (progress - 0.56)), 2)
                txt(
                    s,
                    "基础属性训练   ·   按 T 循环切换目标，最后返回原演示",
                    box.centerx,
                    box.bottom - 28,
                    14,
                    _BONE,
                    True,
                    "center",
                )
                return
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
        """机枪塔：高频压制斥候与锁杀穿障幽影，遇重甲受护甲减伤。"""
        s = self.s
        lm = self._lm
        mg_cell = (5, 1)
        self._draw_range_tiles(s, mg_cell, TOWERS[0].radius, _MG_BRASS, alpha=26)
        mg_pos = self._cell_center(*mg_cell)

        mg_dmg = TOWERS[0].damage
        mg_vs_sc = effective_damage(mg_dmg, 0, 0)
        mg_vs_sh = effective_damage(mg_dmg, 0, 2)
        mg_vs_hv = effective_damage(mg_dmg, 0, 1)
        scout_hp = UNITS[0].health
        shadow_hp = UNITS[2].health
        heavy_hp = UNITS[1].health
        mg_shots_sc = math.ceil(scout_hp / mg_vs_sc)
        mg_shots_sh = math.ceil(shadow_hp / mg_vs_sh)

        aim_pt: tuple[int, int] | None = None
        w_frame = 0
        run_f = int(self._anim_clock * 10.0) % 4

        if p < 0.62:
            # 1 只斥候 + 1 只幽影先后入场，按伤害阈值决定首枪能否击杀。
            sub = p / 0.62
            _draw_stage_pill(
                s,
                f"斥候 -{mg_vs_sc}({mg_shots_sc}拍杀) · 锁影 -{mg_vs_sh}({mg_shots_sh}拍杀)",
                lm.stage_cx,
                lm.stage_box.y + 18,
                _MG_BRASS,
            )
            targets = (
                (
                    0,
                    0.24,
                    0.44,
                    scout_hp,
                    mg_vs_sc,
                    f"-{mg_vs_sc}",
                    f"-{mg_vs_sc} 击杀",
                    _FORGE_GOLD,
                    2,
                ),
                (
                    2,
                    0.54,
                    0.78,
                    shadow_hp,
                    mg_vs_sh,
                    f"-{mg_vs_sh} 锁影",
                    f"-{mg_vs_sh} 击杀",
                    _SHADOW_VIOLET,
                    3,
                ),
            )
            for idx, (ekind, t1, t2, max_hp, hit_dmg, tag1, tag2, tag_col, row_i) in enumerate(
                targets
            ):
                speed = 7.2 if ekind == 2 else 6.0
                col = max(0.5, min(9.8, 1.4 - idx * 1.1 + sub * speed))
                ex, ey = self._cell_center(col, row_i)
                if hit_dmg >= max_hp:
                    t2 = t1
                if sub < t2:
                    aim_pt = (ex, ey)
                    cur_hp = max_hp - (hit_dmg if sub >= t1 else 0)
                    flashing = t1 <= sub < t1 + 0.08
                    bob = round(math.sin(self._anim_clock * 5.0) * 3) if ekind == 2 else 0
                    _draw_forged_enemy(
                        s,
                        ex,
                        ey,
                        ekind,
                        scale=1.35,
                        state="hit" if flashing else ("idle" if ekind == 2 else "run"),
                        frame_idx=run_f,
                        hit_flash=flashing,
                        float_px=bob,
                        fallback_r=17,
                    )
                    _draw_hp_bar(s, ex, ey, cur_hp, max_hp, _ENEMY_ACCENTS[ekind])
                    if t1 <= sub < t1 + 0.16:
                        prog = (sub - t1) / 0.16
                        w_frame = int(prog * 6) % 6
                        if prog < 0.45:
                            _draw_beam(s, mg_pos, (ex, ey), _MG_BRASS, width=4)
                        _draw_float_dmg(s, tag1, ex, ey, prog, tag_col)
                else:
                    since_dead = (sub - t2) / 0.20
                    if since_dead <= 1.0:
                        if since_dead < 0.38:
                            _draw_beam(s, mg_pos, (ex, ey), _MG_BRASS, width=4)
                            w_frame = int(since_dead * 10) % 6
                        _draw_kill_burst(s, ex, ey, since_dead)
                        _draw_float_dmg(s, tag2, ex, ey, since_dead, tag_col)
        else:
            sub = (p - 0.62) / 0.38
            _draw_stage_pill(
                s,
                f"遇重甲受 {HEAVY_ARMOR} 护甲减免 · 仅伤 -{mg_vs_hv}",
                lm.stage_cx,
                lm.stage_box.y + 18,
                _SCOUT_SCARLET,
            )
            col = 3.0 + sub * 3.0
            hx, hy = self._cell_center(col, 3)
            aim_pt = (hx, hy)
            hits = (1 if sub >= 0.25 else 0) + (1 if sub >= 0.62 else 0)
            cur_hp = max(1, heavy_hp - hits * mg_vs_hv)
            flashing = (0.25 <= sub < 0.35) or (0.62 <= sub < 0.72)
            _draw_forged_enemy(
                s,
                hx,
                hy,
                1,
                scale=1.25,
                state="hit" if flashing else "run",
                frame_idx=run_f,
                hit_flash=flashing,
                fallback_r=19,
            )
            _draw_hp_bar(s, hx, hy, cur_hp, heavy_hp, _ENEMY_ACCENTS[1], width=42)
            _draw_armor_shield(s, hx, hy, flash=flashing)
            for shot_t in (0.25, 0.62):
                if shot_t <= sub < shot_t + 0.22:
                    prog = (sub - shot_t) / 0.22
                    w_frame = int(prog * 6) % 6
                    if prog < 0.45:
                        _draw_beam(s, mg_pos, (hx, hy), _MG_BRASS, width=3)
                    _draw_float_dmg(
                        s, f"-{mg_vs_hv} (甲-{HEAVY_ARMOR})", hx, hy, prog, _MORTAR_ORANGE
                    )

        _draw_forged_tower(
            s,
            *mg_pos,
            0,
            scale=1.18,
            tier=2,
            aim_target=aim_pt,
            weapon_frame=w_frame,
            fallback_r=22,
        )

    def _anim_tower_sniper(self, p: float) -> None:
        """狙击塔：超远射程锁定最近目标，无视护甲+穿甲重创重甲。"""
        s = self.s
        lm = self._lm
        sn_cell = (1, 2)
        self._draw_range_tiles(s, sn_cell, TOWERS[1].radius, _SNIPER_BLUE, alpha=22)
        sn_pos = self._cell_center(*sn_cell)

        sn_vs_hv = effective_damage(TOWERS[1].damage, 1, 1)
        heavy_hp = UNITS[1].health
        sn_shots_hv = math.ceil(heavy_hp / sn_vs_hv)
        _draw_stage_pill(
            s,
            f"{TOWERS[1].radius} 格超远射程 · 破甲 -{sn_vs_hv} · {sn_shots_hv} 枪击杀重甲",
            lm.stage_cx,
            lm.stage_box.y + 18,
            _SNIPER_BLUE,
        )

        # 重甲沿右半场推进，连续 3 发破甲狙击击杀
        shots = tuple(0.18 + i * 0.20 for i in range(sn_shots_hv))
        last_shot = shots[-1]
        col = 9.0 - min(p, last_shot) * 4.2
        hx, hy = self._cell_center(col, 2)
        hits = sum(1 for t0 in shots if p >= t0)
        cur_hp = max(0, heavy_hp - hits * sn_vs_hv)
        flashing = any(t0 <= p < t0 + 0.08 for t0 in shots)
        w_frame = 0
        for t0 in shots:
            if t0 <= p < t0 + 0.16:
                w_frame = int(((p - t0) / 0.16) * 6) % 6
                break

        _draw_forged_tower(
            s,
            *sn_pos,
            1,
            scale=1.22,
            tier=2,
            aim_target=(hx, hy),
            weapon_frame=w_frame,
            fallback_r=23,
        )

        if cur_hp > 0:
            _draw_forged_enemy(
                s,
                hx,
                hy,
                1,
                scale=1.28,
                state="hit" if flashing else "run",
                frame_idx=int(self._anim_clock * 7.0) % 4,
                flip_x=True,
                hit_flash=flashing,
                fallback_r=20,
            )
            _draw_hp_bar(s, hx, hy, cur_hp, heavy_hp, _ENEMY_ACCENTS[1], width=44)
            _draw_armor_shield(s, hx, hy, flash=False)
        else:
            kp = min(1.0, (p - last_shot) / 0.24)
            if not _draw_vfx_frame(s, "demon_burst", hx, hy, kp, scale=1.15):
                _draw_kill_burst(s, hx, hy, kp)

        for idx, t0 in enumerate(shots):
            if t0 - 0.10 <= p < t0:
                dot(s, _SNIPER_BLUE, (hx, hy), 22, 2)
                ln(s, _SNIPER_BLUE, (hx - 28, hy), (hx - 14, hy), 2)
                ln(s, _SNIPER_BLUE, (hx + 14, hy), (hx + 28, hy), 2)
            elif t0 <= p < t0 + 0.19:
                prog = (p - t0) / 0.19
                if prog < 0.45:
                    _draw_beam(s, sn_pos, (hx, hy), _SNIPER_BLUE, width=5)
                    _draw_vfx_frame(s, "hit_spark", hx, hy, prog / 0.45, scale=1.35)
                tag = (
                    f"-{sn_vs_hv} 击杀!"
                    if idx == len(shots) - 1 and cur_hp <= 0
                    else f"-{sn_vs_hv} 破甲"
                )
                _draw_float_dmg(s, tag, hx, hy, prog, _FORGE_GOLD if cur_hp <= 0 else _SNIPER_BLUE)

    def _anim_tower_mortar(self, p: float) -> None:
        """迫击炮：炮弹命中聚集斥候群，中心直击与 2 格 65% 溅射清剿扎堆斥候。"""
        s = self.s
        lm = self._lm
        mo_cell = (2, 2)
        self._draw_range_tiles(s, mo_cell, TOWERS[2].radius, _FORGE_GOLD, alpha=20)
        mo_pos = self._cell_center(*mo_cell)

        mo_dmg = TOWERS[2].damage
        sp_dmg = int(mo_dmg * MORTAR_SPLASH_RATIO)
        splash_pct = round(MORTAR_SPLASH_RATIO * 100)
        scout_hp = UNITS[0].health
        _draw_stage_pill(
            s,
            f"中心 -{mo_dmg} · {MORTAR_SPLASH_RADIUS} 格溅射({splash_pct}%) -{sp_dmg} 清斥候",
            lm.stage_cx,
            lm.stage_box.y + 18,
            _FORGE_GOLD,
        )

        impact_t = 0.46
        approach = min(1.0, p / impact_t)
        shift = (1.0 - approach) * 1.2
        # 全部 4 个目标严格位于 (7, 2) 的曼哈顿半径 <= MORTAR_SPLASH_RADIUS 格以内
        cluster = (
            (7.0 + shift, 2.0, f"-{mo_dmg} 直击", _FORGE_GOLD, 0, -24),
            (7.0 + shift, 3.0, f"-{sp_dmg} 溅射", _MORTAR_ORANGE, 0, 82),
            (8.0 + shift, 2.0, f"-{sp_dmg} 溅射", _MORTAR_ORANGE, 44, 0),
            (6.0 + shift, 2.0, f"-{sp_dmg} 溅射", _MORTAR_ORANGE, -44, 0),
        )
        target_xy = self._cell_center(7, 2)

        w_frame = int(((p - 0.08) / 0.14) * 6) % 6 if 0.08 <= p < 0.22 else 0
        _draw_forged_tower(
            s,
            *mo_pos,
            2,
            scale=1.22,
            tier=2,
            aim_target=target_xy,
            weapon_frame=w_frame,
            fallback_r=23,
        )

        if p >= 0.26:
            r_sp = MORTAR_SPLASH_RADIUS
            half_c = lm.stage_cell // 2
            for dc in range(-r_sp, r_sp + 1):
                for dr in range(-r_sp, r_sp + 1):
                    if abs(dc) + abs(dr) > r_sp:
                        continue
                    tc, tr = 7 + dc, 2 + dr
                    if not (0 <= tc < STAGE_COLS and 0 <= tr < STAGE_ROWS):
                        continue
                    rx, ry = self._cell_center(tc, tr)
                    rect(
                        s,
                        _MORTAR_ORANGE if p >= impact_t else _FORGE_GOLD,
                        (rx - half_c + 2, ry - half_c + 2, lm.stage_cell - 4, lm.stage_cell - 4),
                        4,
                        2 if (dc, dr) == (0, 0) else 1,
                    )

        if 0.14 <= p < impact_t:
            u = (p - 0.14) / (impact_t - 0.14)
            sx = round(mo_pos[0] + (target_xy[0] - mo_pos[0]) * u)
            sy = round(mo_pos[1] + (target_xy[1] - mo_pos[1]) * u - math.sin(u * math.pi) * 90)
            halo = _quarter_glow(24, _MORTAR_ORANGE, 175)
            s.blit(halo, (sx - halo.get_width() // 2, sy - halo.get_height() // 2))
            proj = _load_png("towers/tower_2_proj.png")
            if proj is not None:
                sc_p = _scaled_cached(proj, proj.get_width() * 2, proj.get_height() * 2)
                s.blit(sc_p, sc_p.get_rect(center=(sx, sy)).topleft)
            else:
                dot(s, _FORGE_GOLD, (sx, sy), 7)

        run_f = int(self._anim_clock * 10.0) % 4
        if p < impact_t:
            for col, row, _, _, _, _ in cluster:
                ex, ey = self._cell_center(col, row)
                _draw_forged_enemy(
                    s,
                    ex,
                    ey,
                    0,
                    scale=1.35,
                    state="run",
                    frame_idx=run_f,
                    flip_x=True,
                    fallback_r=17,
                )
                _draw_hp_bar(s, ex, ey, scout_hp, scout_hp, _ENEMY_ACCENTS[0])
        else:
            blast_p = (p - impact_t) / (1.0 - impact_t)
            if not _draw_vfx_frame(
                s, "explosion", target_xy[0], target_xy[1], min(1.0, blast_p * 1.25), scale=1.85
            ):
                blast_ring(s, target_xy[0], target_xy[1], min(0.68, blast_p * 1.15), scale=1.25)
            for col, row, label_text, col_txt, x_off, y_off in cluster:
                ex, ey = self._cell_center(col, row)
                if blast_p < 0.72:
                    _draw_kill_burst(s, ex, ey, blast_p / 0.72)
                    _draw_float_dmg(s, label_text, ex + x_off, ey + y_off, blast_p / 0.72, col_txt)

    def _anim_tower_barricade(self, p: float) -> None:
        """路障：紧贴攻击塔可建，迫使地面斥候绕路受火，但幽影可直接穿障而过。"""
        s = self.s
        lm = self._lm
        _draw_stage_pill(
            s,
            "可紧贴攻击塔 · 步兵被迫绕路 · 幽影可穿障",
            lm.stage_cx,
            lm.stage_box.y + 18,
            _FORGE_GOLD,
        )

        tower_xy = self._cell_center(6, 2)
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
        self._draw_mini_dashed_path(s, detour, _FORGE_GOLD)
        self._draw_mini_dashed_path(s, ((1, 1), (5, 1), (10, 1)), _SHADOW_VIOLET)

        for bc in bar_cells:
            _draw_forged_tower(s, *self._cell_center(*bc), 3, scale=1.32, fallback_r=21)
        _draw_forged_tower(
            s, *tower_xy, 1, scale=1.18, tier=2, aim_target=self._cell_center(4, 3), fallback_r=21
        )

        link_x = (self._cell_center(5, 2)[0] + tower_xy[0]) // 2
        link_y = tower_xy[1] + 28
        _draw_stage_pill(s, "可贴塔!", link_x, link_y, _FORGE_GOLD, font_size=11)

        seg_f = p * (len(detour) - 1)
        idx = min(len(detour) - 2, int(seg_f))
        frac = seg_f - idx
        c0, r0 = detour[idx]
        c1, r1 = detour[idx + 1]
        sx, sy = self._cell_center(c0 + (c1 - c0) * frac, r0 + (r1 - r0) * frac)
        _draw_forged_enemy(
            s,
            sx,
            sy,
            0,
            scale=1.3,
            state="run",
            frame_idx=int(self._anim_clock * 9) % 4,
            fallback_r=16,
        )
        txt(s, "被迫绕路", sx, sy + 26, 11, _FORGE_GOLD, True, "center")

        sh_col = 1.0 + p * 9.0
        for ghost_i in (3, 2, 1):
            gc = sh_col - ghost_i * 0.45
            if gc >= 1.0:
                gx, gy = self._cell_center(gc, 1)
                dot(s, "#563b84", (gx, gy), 10 - ghost_i * 2)
        shx, shy = self._cell_center(sh_col, 1)
        bob = round(math.sin(self._anim_clock * 5.0) * 3)
        _draw_forged_enemy(
            s,
            shx,
            shy,
            2,
            scale=1.22,
            state="idle",
            frame_idx=int(self._anim_clock * 7) % 4,
            float_px=bob,
            phasing=4.0 <= sh_col <= 6.8,
            fallback_r=17,
        )
        if 4.0 <= sh_col <= 6.8:
            _draw_stage_pill(s, "幽影直接穿障!", shx, shy - 32, _SHADOW_VIOLET, font_size=11)

    def _anim_enemy_scout(self, p: float) -> None:
        """斥候：1 格/拍低造价潮水推进，扎堆时怕迫击炮 2 格溅射。"""
        s = self.s
        lm = self._lm
        sc = UNITS[0]
        _draw_stage_pill(
            s,
            f"{sc.cost} 预算 · {sc.health} 血 · 1 格/拍 · 扎堆怕溅射",
            lm.stage_cx,
            lm.stage_box.y + 18,
            _SCOUT_SCARLET,
        )
        mortar_pos = self._cell_center(6, 0)
        impact_t = 0.64
        offsets = ((0.0, 2.0), (-0.65, 2.0), (-0.30, 3.0), (-0.80, 2.8))
        lead_col = 1.4 + min(p, impact_t) * 9.4
        target_xy = self._cell_center(lead_col - 0.35, 2.45)

        _draw_forged_tower(
            s, *mortar_pos, 2, scale=1.1, tier=2, aim_target=target_xy, fallback_r=19
        )

        if 0.38 <= p < impact_t:
            u = (p - 0.38) / (impact_t - 0.38)
            bx = round(mortar_pos[0] + (target_xy[0] - mortar_pos[0]) * u)
            by = round(
                mortar_pos[1] + (target_xy[1] - mortar_pos[1]) * u - math.sin(u * math.pi) * 65
            )
            dot(s, _FORGE_GOLD, (bx, by), 6)

        run_f = int(self._anim_clock * 11) % 4
        if p < impact_t:
            for dc, row in offsets:
                ex, ey = self._cell_center(max(0.6, lead_col + dc), row)
                _draw_forged_enemy(
                    s, ex, ey, 0, scale=1.35, state="run", frame_idx=run_f, fallback_r=16
                )
                _draw_hp_bar(s, ex, ey, sc.health, sc.health, _SCOUT_SCARLET, width=28)
        else:
            bp = (p - impact_t) / (1.0 - impact_t)
            if not _draw_vfx_frame(
                s, "explosion", target_xy[0], target_xy[1], min(1.0, bp * 1.3), scale=1.8
            ):
                blast_ring(s, target_xy[0], target_xy[1], min(0.7, bp * 1.2), scale=1.25)
            for dc, row in offsets:
                ex, ey = self._cell_center(max(0.6, lead_col + dc), row)
                if bp < 0.78:
                    _draw_kill_burst(s, ex, ey, bp / 0.78)
            _draw_float_dmg(
                s,
                f"{MORTAR_SPLASH_RADIUS}格溅射清群!",
                target_xy[0],
                target_xy[1] - 6,
                min(1.0, bp * 1.2),
                _FORGE_GOLD,
            )

    def _anim_enemy_heavy(self, p: float) -> None:
        """重甲：偶数拍走 1 格 + 高护甲减免非破甲伤害，需狙击塔破甲多枪击杀。"""
        s = self.s
        lm = self._lm
        hv = UNITS[1]
        mg_pos = self._cell_center(4, 0)
        sn_pos = self._cell_center(8, 4)

        mg_vs_hv = effective_damage(TOWERS[0].damage, 0, 1)
        sn_vs_hv = effective_damage(TOWERS[1].damage, 1, 1)
        sn_shots_hv = math.ceil(hv.health / sn_vs_hv)
        _draw_stage_pill(
            s,
            f"{hv.health} 血 + {HEAVY_ARMOR} 甲 · 机枪 -{mg_vs_hv} · 狙击 -{sn_vs_hv}({sn_shots_hv}枪杀)",
            lm.stage_cx,
            lm.stage_box.y + 18,
            _HEAVY_CRIMSON,
        )

        tick_f = p * 6.0
        tick_i = int(tick_f)
        sub = tick_f - tick_i
        completed_steps = (tick_i + 1) // 2
        if tick_i % 2 == 0:
            col = 2.0 + (tick_i // 2) + min(1.0, sub * 1.4)
            step_label = "偶数拍 · 前进 1 格"
            step_col = _FORGE_GOLD
            moving = True
        else:
            col = 2.0 + completed_steps
            step_label = "奇数拍 · 停步蓄力"
            step_col = _MUTED
            moving = False

        hx, hy = self._cell_center(col, 2)
        _draw_forged_tower(s, *mg_pos, 0, scale=1.1, tier=2, aim_target=(hx, hy), fallback_r=20)
        _draw_forged_tower(s, *sn_pos, 1, scale=1.1, tier=2, aim_target=(hx, hy), fallback_r=20)

        mg_hit = p >= 0.28
        sn_hit = p >= 0.64
        flashing = (0.28 <= p < 0.36) or (0.64 <= p < 0.72)
        cur_hp = max(1, hv.health - (mg_vs_hv if mg_hit else 0) - (sn_vs_hv if sn_hit else 0))
        _draw_forged_enemy(
            s,
            hx,
            hy,
            1,
            scale=1.32,
            state="hit" if flashing else ("run" if moving else "idle"),
            frame_idx=int(self._anim_clock * 7) % 4,
            hit_flash=flashing,
            fallback_r=21,
        )
        _draw_hp_bar(s, hx, hy, cur_hp, hv.health, _HEAVY_CRIMSON, width=46)
        _draw_armor_shield(s, hx, hy, flash=(0.28 <= p < 0.48))
        txt(s, step_label, hx, hy + 30, 12, step_col, True, "center")

        if 0.28 <= p < 0.52:
            prog = (p - 0.28) / 0.24
            if prog < 0.45:
                _draw_beam(s, mg_pos, (hx, hy), _MG_BRASS, width=3)
            _draw_float_dmg(s, f"-{mg_vs_hv} (甲-{HEAVY_ARMOR})", hx, hy, prog, _MORTAR_ORANGE)
        if 0.64 <= p < 0.90:
            prog = (p - 0.64) / 0.26
            if prog < 0.45:
                _draw_beam(s, sn_pos, (hx, hy), _SNIPER_BLUE, width=5)
                _draw_vfx_frame(s, "hit_spark", hx, hy, prog / 0.45, scale=1.35)
            _draw_float_dmg(s, f"-{sn_vs_hv} 破甲", hx, hy, prog, _SNIPER_BLUE)

    def _anim_enemy_shadow(self, p: float) -> None:
        """幽影：2 格/拍穿障且迫击炮伤按 0.20 倍结算，被机枪锁影 1 拍击杀。"""
        s = self.s
        lm = self._lm
        sh = UNITS[2]
        mg_vs_sh = effective_damage(TOWERS[0].damage, 0, 2)
        mo_vs_sh_direct = effective_damage(TOWERS[2].damage, 2, 2)
        mo_vs_sh_splash = effective_damage(int(TOWERS[2].damage * MORTAR_SPLASH_RATIO), 2, 2)
        mg_shots_sh = math.ceil(sh.health / mg_vs_sh)
        _draw_stage_pill(
            s,
            f"穿障 · 炮直{mo_vs_sh_direct}/溅{mo_vs_sh_splash} · 机枪锁影 -{mg_vs_sh}({mg_shots_sh}拍杀)",
            lm.stage_cx,
            lm.stage_box.y + 18,
            _SHADOW_VIOLET,
        )

        for r in (1, 2, 3):
            _draw_forged_tower(s, *self._cell_center(4, r), 3, scale=1.28, fallback_r=20)
        mg_pos = self._cell_center(9, 1)
        self._draw_range_tiles(s, (9, 1), TOWERS[0].radius, _MG_BRASS, alpha=22)

        hit1_t = 0.56
        kill_t = 0.78
        col = 0.8 + min(p, kill_t) * 9.8
        sx, sy = self._cell_center(col, 2)
        _draw_forged_tower(s, *mg_pos, 0, scale=1.16, tier=2, aim_target=(sx, sy), fallback_r=21)

        if p < kill_t:
            for ghost_i in (3, 2, 1):
                gc = col - ghost_i * 0.55
                if gc >= 0.6:
                    gx, gy = self._cell_center(gc, 2)
                    dot(s, "#5c3d8f", (gx, gy), 11 - ghost_i * 2)
            cur_hp = sh.health - (mg_vs_sh if p >= hit1_t else 0)
            flashing = hit1_t <= p < hit1_t + 0.08
            bob = round(math.sin(self._anim_clock * 5.2) * 3)
            _draw_forged_enemy(
                s,
                sx,
                sy,
                2,
                scale=1.28,
                state="hit" if flashing else "idle",
                frame_idx=int(self._anim_clock * 7) % 4,
                hit_flash=flashing,
                float_px=bob,
                phasing=3.2 <= col <= 5.4,
                fallback_r=18,
            )
            _draw_hp_bar(s, sx, sy, cur_hp, sh.health, _SHADOW_VIOLET, width=34)
            if 3.2 <= col <= 5.4:
                _draw_stage_pill(s, "穿透路障!", sx, sy - 34, _SHADOW_VIOLET, font_size=12)
            if hit1_t <= p < kill_t:
                prog = (p - hit1_t) / (kill_t - hit1_t)
                if prog < 0.40:
                    _draw_beam(s, mg_pos, (sx, sy), _MG_BRASS, width=4)
                _draw_float_dmg(s, f"-{mg_vs_sh} 锁影", sx - 6, sy + 4, prog, _SHADOW_VIOLET)
        else:
            kp = (p - kill_t) / (1.0 - kill_t)
            if kp < 0.35:
                _draw_beam(s, mg_pos, (sx, sy), _MG_BRASS, width=4)
            if not _draw_vfx_frame(s, "demon_burst", sx, sy, kp, scale=1.05):
                _draw_kill_burst(s, sx, sy, kp)
            _draw_float_dmg(s, f"-{mg_vs_sh} 击杀!", sx, sy, kp, _FORGE_GOLD)

    # ------------------------------------------------------------------
    # 主绘制：手抄本顶栏 + 左列锻造卡片/克制速览 + 右列竞技场演练/参数/摆法
    # ------------------------------------------------------------------

    def draw(self) -> pg.Surface:
        s = self.s
        self._lm = lm = _compute_layout()
        self.buttons = []
        hover_tip: tuple[str, tuple[int, int], str] | None = None
        s.fill(_BG)

        # 细微暗金/板岩背景纹理条纹
        for gy in range(88, H, 48):
            ln(s, "#191e29", (0, gy), (W, gy), 1)

        # 统一 72px 顶栏（标题「战地锻炉手抄本」）
        hdr_btns = draw_screen_header(
            s,
            "战地锻炉手抄本",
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
                hover_tip = ("重播演示动画 [Space]", self.mouse, _FORGE_GOLD)

        tab_x = max(296, 86 + 7 * 24 + 26)
        tab_btns = draw_tabs(
            s,
            (tab_x, 15, 344, 42),
            (
                ("tab:towers", "防御建筑", "shield", str(len(TOWER_ENTRIES))),
                ("tab:enemies", "敌方兵种", "sword", str(len(ENEMY_ENTRIES))),
            ),
            f"tab:{self.tab}",
            mouse=self.mouse,
            accent=_FORGE_GOLD if self.tab == "towers" else _MORTAR_ORANGE,
            font_size=TYPO["body"],
        )
        self.buttons.extend(tab_btns)

        # 左列上：条目卡片列表
        list_accent = _FORGE_GOLD if self.tab == "towers" else _MORTAR_ORANGE
        draw_panel(
            s, (lm.left_x, lm.top, lm.left_w, lm.left_top_h), style="panel", accent=list_accent
        )
        draw_icon(
            s,
            "shield" if self.tab == "towers" else "sword",
            lm.left_x + 24,
            lm.top + 28,
            19,
            list_accent,
        )
        txt(
            s,
            "防御建筑" if self.tab == "towers" else "敌方兵种",
            lm.left_x + 44,
            lm.top + 28,
            TYPO["h2"],
            _BONE,
            True,
        )
        txt(
            s,
            f"{self.index + 1} / {len(self.entries)}",
            lm.left_x + lm.left_w - 20,
            lm.top + 28,
            TYPO["caption"],
            _MUTED,
            True,
            "right",
        )
        _draw_ornate_divider(s, lm.left_x + 16, lm.top + 50, lm.left_w - 32, ornate=False)

        entries = self.entries
        card_h = 98
        card_gap = 10
        idle_f = int(self._anim_clock * 6.0) % 4
        for idx, item in enumerate(entries):
            cy = lm.top + 64 + idx * (card_h + card_gap)
            cbox = pg.Rect(lm.left_x + 16, cy, lm.left_w - 32, card_h)
            self.buttons.append((cbox, f"pick:{idx}"))
            active = idx == self.index
            hov = cbox.collidepoint(self.mouse)
            draw_card(s, cbox, selected=active, hover=hov, accent=item.accent, stripe=True)

            icon_box = pg.Rect(cbox.x + 14, cbox.centery - 30, 60, 60)
            rect(s, "#141821", icon_box, 8)
            rect(s, item.accent if active else _EDGE, icon_box, 8, 1)
            if active:
                halo = _quarter_glow(32, item.accent, 68)
                s.blit(
                    halo,
                    (
                        icon_box.centerx - halo.get_width() // 2,
                        icon_box.centery - halo.get_height() // 2,
                    ),
                )
            if item.tab == "towers":
                _draw_forged_tower(
                    s,
                    icon_box.centerx,
                    icon_box.centery + 2,
                    item.kind,
                    scale=0.92,
                    tier=2,
                    fallback_r=22,
                )
            else:
                _draw_forged_enemy(
                    s,
                    icon_box.centerx,
                    icon_box.centery + 4,
                    item.kind,
                    scale=1.18 if item.kind == 0 else 1.02,
                    state="idle",
                    frame_idx=idle_f,
                    fallback_r=20,
                )

            txt(
                s,
                item.name,
                cbox.x + 88,
                cbox.centery - 14,
                TYPO["h2"],
                item.accent if active else _BONE,
                True,
            )
            draw_badge(
                s,
                cbox.x + 88,
                cbox.centery + 8,
                item.role_tag,
                color=item.accent,
                bg="#151923",
                font_size=12,
                height=22,
            )

            cost_pill = pg.Rect(cbox.right - 106, cbox.centery - 15, 94, 30)
            rect(s, "#151923", cost_pill, 7)
            rect(s, _BRASS_DIM if not active else _BRASS, cost_pill, 7, 1)
            draw_icon(s, "coin", cost_pill.x + 17, cost_pill.centery, 14, _FORGE_GOLD)
            txt(
                s,
                item.cost_text,
                cost_pill.x + 31,
                cost_pill.centery,
                TYPO["caption"],
                _FORGE_GOLD,
                True,
            )
            txt(
                s,
                f"[{idx + 1}]",
                cbox.right - 22,
                cbox.y + 15,
                TYPO["micro"],
                _MUTED,
                True,
                "center",
            )

        # 左列下：可点击跳转克制速览
        draw_panel(
            s,
            (lm.left_x, lm.left_bot_y, lm.left_w, lm.left_bot_h),
            style="panel",
            accent=_FORGE_GOLD,
        )
        draw_icon(s, "stats", lm.left_x + 24, lm.left_bot_y + 26, 18, _FORGE_GOLD)
        txt(s, "克制速览", lm.left_x + 44, lm.left_bot_y + 26, TYPO["h2"] - 1, _BONE, True)
        txt(
            s,
            "点击直达",
            lm.left_x + lm.left_w - 20,
            lm.left_bot_y + 26,
            TYPO["caption"] - 1,
            _MUTED,
            False,
            "right",
        )
        _draw_ornate_divider(s, lm.left_x + 16, lm.left_bot_y + 46, lm.left_w - 32, ornate=False)

        mg_shots_sh = math.ceil(UNITS[2].health / effective_damage(TOWERS[0].damage, 0, 2))
        sn_shots_hv = math.ceil(UNITS[1].health / effective_damage(TOWERS[1].damage, 1, 1))
        matchups = (
            (0, (2, 0), f"+{MG_SHADOW_BONUS}锁影 · {mg_shots_sh}拍杀幽影", _MG_BRASS),
            (1, (1,), f"无视{HEAVY_ARMOR}甲 · {sn_shots_hv}枪杀重甲", _SNIPER_BLUE),
            (2, (0,), f"{MORTAR_SPLASH_RADIUS} 格溅射清扎堆斥候", _FORGE_GOLD),
            (3, (0, 1), "贴塔导流 · 幽影可穿", _MORTAR_ORANGE),
        )
        for m_idx, (t_kind, e_kinds, m_note, m_col) in enumerate(matchups):
            my = lm.left_bot_y + 68 + m_idx * 30
            mrow = pg.Rect(lm.left_x + 14, my - 13, lm.left_w - 28, 26)
            m_hov = mrow.collidepoint(self.mouse)
            jump_act = (
                f"jump:enemies:{e_kinds[0]}"
                if (self.tab == "towers" and self.index == t_kind)
                else f"jump:towers:{t_kind}"
            )
            self.buttons.append((mrow, jump_act))
            if m_hov:
                rect(s, "#252c3b", mrow, 5)
                rect(s, m_col, mrow, 5, 1)
            _draw_forged_tower(s, lm.left_x + 34, my + 2, t_kind, scale=0.45, tier=2, fallback_r=11)
            draw_icon(s, "arrow_right", lm.left_x + 62, my, 12, m_col)
            for j, ek in enumerate(e_kinds):
                _draw_forged_enemy(
                    s,
                    lm.left_x + 88 + j * 28,
                    my + 2,
                    ek,
                    scale=0.58 if ek == 0 else 0.48,
                    state="idle",
                    frame_idx=0,
                    fallback_r=10,
                )
            txt(s, m_note, lm.left_x + lm.left_w - 20, my, TYPO["caption"], m_col, True, "right")

        # 右列：动态演示展示台 + 参数 + 克制芯片 + 一句话摆法提示
        cur = self.current
        draw_panel(s, (lm.right_x, lm.top, lm.right_w, lm.body_h), style="panel", accent=cur.accent)

        if cur.tab == "towers":
            _draw_forged_tower(
                s, lm.right_x + 42, lm.top + 36, cur.kind, scale=0.72, tier=2, fallback_r=19
            )
        else:
            _draw_forged_enemy(
                s,
                lm.right_x + 42,
                lm.top + 36,
                cur.kind,
                scale=0.95 if cur.kind == 0 else 0.80,
                state="idle",
                frame_idx=idle_f,
                fallback_r=18,
            )
        txt(s, cur.name, lm.right_x + 76, lm.top + 34, TYPO["h1"] - 1, _BONE, True)
        draw_badge(
            s,
            lm.right_x + 186,
            lm.top + 22,
            cur.role_tag,
            color=cur.accent,
            bg="#151923",
            font_size=TYPO["caption"],
            height=24,
        )

        # 黄铜边循环进度条
        prog_bar = pg.Rect(lm.right_x + lm.right_w - 190, lm.top + 30, 168, 8)
        self.seek_rect = prog_bar.inflate(0, 24)
        self.buttons.append((self.seek_rect, "seek"))
        speed_rect = pg.Rect(prog_bar.x - 98, prog_bar.centery - 15, 86, 30)
        self.buttons.append((speed_rect, "speed"))
        draw_button(
            s,
            speed_rect,
            "慢放 ½×" if self.demo_speed < 1 else "演示 1×",
            style="selected" if self.demo_speed < 1 else "normal",
            hover=speed_rect.collidepoint(self.mouse),
            font_size=13,
        )
        rect(s, "#12151e", prog_bar, 4)
        fill_w = max(6, round(prog_bar.width * ((self._t % CYCLE_SEC) / CYCLE_SEC)))
        rect(s, cur.accent, (prog_bar.x, prog_bar.y, fill_w, prog_bar.height), 4)
        rect(s, _BRASS_DIM, prog_bar, 4, 1)
        dot(s, _BONE, (prog_bar.x + fill_w - 3, prog_bar.centery), 4)
        if self.seek_rect.collidepoint(self.mouse):
            marker_x = self.mouse[0]
            s.fill(_BONE, (marker_x, prog_bar.y - 3, 1, 14))

        # 核心锻造竞技场舞台
        self._animate_stage(cur)

        # Row A: 4 张带视觉对比条的属性卡片
        row_a_y = lm.stage_box.bottom + 12
        inner_w = lm.right_w - 40
        stat_gap = 10
        stat_w = (inner_w - stat_gap * 3) // 4
        for idx, (s_icon, s_label, s_val, s_ratio) in enumerate(cur.stats):
            sx = lm.right_x + 20 + idx * (stat_w + stat_gap)
            sw = (lm.right_x + 20 + inner_w - sx) if idx == 3 else stat_w
            sbox = pg.Rect(sx, row_a_y, sw, 72)
            draw_panel(s, sbox, style="card", radius=8)
            draw_icon(s, s_icon, sx + 22, sbox.y + 24, 18, cur.accent)
            txt(s, s_label, sx + 38, sbox.y + 18, TYPO["caption"] - 1, _MUTED, True)
            txt(
                s,
                s_val,
                sx + 38,
                sbox.y + 39,
                TYPO["body"] - 1,
                _BONE,
                True,
                maxw=sw - 48,
                ellipsis=True,
            )
            draw_stat_bar(
                s, (sx + 14, sbox.bottom - 13, sw - 28, 6), s_ratio, 1.0, color=cur.accent, radius=3
            )

        # Row B: 克制关系芯片（锻金 / 熔红，绝非薄荷绿！）
        row_b_y = row_a_y + 84
        chip_gap = 12
        chip_w = (inner_w - chip_gap) // 2
        for col_idx, (title, body, icons, accent_c) in enumerate(
            (
                (cur.good_title, cur.good_text, cur.good_icons, _GOOD_ACCENT),
                (cur.warn_title, cur.warn_text, cur.warn_icons, _WARN_ACCENT),
            )
        ):
            bx = lm.right_x + 20 + col_idx * (chip_w + chip_gap)
            bw = (lm.right_x + 20 + inner_w - bx) if col_idx == 1 else chip_w
            mbox = pg.Rect(bx, row_b_y, bw, 82)
            draw_panel(s, mbox, style="card", border_color=accent_c, radius=8)
            rect(s, accent_c, (mbox.x + 1, mbox.y + 10, 3, mbox.height - 20), 2)
            txt(s, title, bx + 16, mbox.y + 22, TYPO["caption"], accent_c, True)
            ix = bx + bw - 24
            for kind_type, kind_id in reversed(icons):
                if kind_type == "tower":
                    _draw_forged_tower(
                        s, ix, mbox.y + 24, kind_id, scale=0.45, tier=2, fallback_r=12
                    )
                else:
                    _draw_forged_enemy(
                        s,
                        ix,
                        mbox.y + 24,
                        kind_id,
                        scale=0.58 if kind_id == 0 else 0.48,
                        state="idle",
                        frame_idx=0,
                        fallback_r=11,
                    )
                ix -= 30
            txt(
                s,
                body,
                bx + 16,
                mbox.y + 54,
                TYPO["body"],
                _BONE,
                True,
                maxw=bw - 32,
                ellipsis=True,
            )

        # Row C: 一句话摆法提示气泡
        row_c_y = row_b_y + 94
        draw_callout(
            s,
            cur.tip,
            (lm.right_x + 20, row_c_y, inner_w, 54),
            step_badge="摆法",
            accent=_FORGE_GOLD,
            icon="advisor",
        )

        # Row D: 上一项 / 快捷键 / 下一项
        row_d_y = lm.top + lm.body_h - 54
        prev_btn = pg.Rect(lm.right_x + 20, row_d_y, 126, 40)
        next_btn = pg.Rect(lm.right_x + lm.right_w - 146, row_d_y, 126, 40)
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
            lm.stage_cx,
            row_d_y + 20,
            TYPO["caption"],
            _MUTED,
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
