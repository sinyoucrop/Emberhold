"""地图与图标的绘制函数。坐标均基于 1280×800 的逻辑画布与统一 32px 格网，窗口缩放由入口处理。"""

import math
import os
import random
from collections import deque
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import pygame as pg

from . import sprites
from .config import CLASSIC_SPEC, Cell, MapSpec, N
from .layout import (
    CANVAS_H,
    CANVAS_W,
    CELL_SIZE,
    MAP_PANEL,
    MAP_SLOT_X,
    MAP_SLOT_Y,
    MAP_SPAN,
)
from .terrain import CLASSIC_MAP, MapLayout

# 三轨昼灰余烬 × 熔金炉火主题色板（保留全部既有常量名供界面与测试兼容）。
BG = "#141821"
PANEL = "#1d222d"
EDGE = "#464f62"
INK = "#f2ede4"
MUTED = "#bdc7d5"
TEAL = "#5cd6c0"
CYAN = "#6ed6ff"
GOLD = "#ffb347"
ORANGE = "#ff855c"
RED = "#e8545f"
VIOLET = "#b49bff"
COLORS = ["#e6b35a", CYAN, GOLD, "#9ca8ba"]
ENEMY = ["#ff6b4a", "#e04856", VIOLET]
HEAT_COLORS = ("#3e495c", TEAL, GOLD, ORANGE, "#e8545f")
W, H = CANVAS_W, CANVAS_H
# 棋盘槽固定 672×672（21×32）：余烬中庭满铺零留白，灰壁关隘 16×16 四周留 80px 城垛护城河。
X, Y, S = MAP_SLOT_X, MAP_SLOT_Y, CELL_SIZE


class GridMetrics(NamedTuple):
    """按地图边长自适应计算的棋盘像素几何参数。"""

    size: int
    x: int
    y: int
    cell: int

    @property
    def half(self) -> int:
        """单格半边长（用于从格心推导矩形左上角）。"""
        return self.cell // 2

    @property
    def scale(self) -> float:
        """相对统一 32px 标准单格的等比缩放系数（16×16 与 21×21 均为 1.0）。"""
        return self.cell / S


@lru_cache(16)
def grid_metrics(size: int = N) -> GridMetrics:
    """16×16 与 21×21 统一采用 32px 整倍格长并居中放入 672×672 槽位，避免混杂像素缩放。"""
    cell = CELL_SIZE if size <= MAP_SPAN // CELL_SIZE else max(1, MAP_SPAN // size)
    span = cell * size
    margin = (MAP_SPAN - span) // 2
    return GridMetrics(size=size, x=X + margin, y=Y + margin, cell=cell)


def center(p: Cell, metrics: GridMetrics | None = None) -> tuple[int, int]:
    """把逻辑格坐标转换为格子中心的像素坐标，供图标与弹道共用。"""
    if metrics is None:
        return X + S * p[0] + S // 2, Y + S * p[1] + S // 2
    return (
        metrics.x + metrics.cell * p[0] + metrics.cell // 2,
        metrics.y + metrics.cell * p[1] + metrics.cell // 2,
    )


def gate_direction(gate: Cell, spec: MapSpec = CLASSIC_SPEC) -> str:
    """根据入口所在棋盘边界确定传送门箭头朝向（指向战场内侧）。"""
    gx, gy = gate
    if gx == 0:
        return "right"
    if gx == spec.size - 1:
        return "left"
    if gy == 0:
        return "down"
    if gy == spec.size - 1:
        return "up"
    dx, dy = spec.core[0] - gx, spec.core[1] - gy
    if abs(dx) >= abs(dy):
        return "right" if dx >= 0 else "left"
    return "down" if dy >= 0 else "up"


def rect(s, c, r, rad=0, b=0):
    """绘制圆角矩形。b 为边框宽度，取 0 时填充内部。"""
    pg.draw.rect(s, c, r, b, border_radius=rad)


def poly(s, c, pts, b=0):
    """按顶点顺序绘制多边形，主要用于图标分面。"""
    pg.draw.polygon(s, c, pts, b)


def ln(s, c, a, b, w=1):
    """画一条指定线宽的线段。"""
    pg.draw.line(s, c, a, b, w)


def dot(s, c, p, r, b=0):
    """绘制圆形或圆环，位置使用逻辑像素。"""
    pg.draw.circle(s, c, p, r, b)


@lru_cache(None)
def font(size, bold):
    """按字号与字重缓存字体；macOS 粗体优先使用原生 STHeiti Medium，避免 PingFang 伪粗发虚。"""
    win = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts"
    mac = Path("/System/Library/Fonts")
    mac_candidates = (
        (
            mac / "STHeiti Medium.ttc",
            mac / "PingFang.ttc",
            mac / "Hiragino Sans GB.ttc",
        )
        if bold
        else (
            mac / "Hiragino Sans GB.ttc",
            mac / "PingFang.ttc",
            mac / "STHeiti Light.ttc",
            mac / "STHeiti Medium.ttc",
        )
    )
    candidates = (
        win / ("msyhbd.ttc" if bold else "msyh.ttc"),
        win / "simhei.ttf",
        win / "simsun.ttc",
        *mac_candidates,
    )
    for path in candidates:
        if path.exists():
            return pg.font.Font(path, size)
    return pg.font.SysFont("microsoftyahei,notosanscjk,wenquanyizenhei,hiraginosansgb", size, bold)


@lru_cache(650)
def label(a, n, c, b):
    """缓存重复出现的文字表面，避免每帧重新栅格化标题与按钮。"""
    return font(n, b).render(a, True, c)


def truncate_text(text: str, size: int, bold: bool = False, maxw: int = 0) -> str:
    """按实际字形像素宽度执行中英文省略号截断，避免横向压扁模糊。"""
    s = str(text)
    if not maxw or maxw <= 0:
        return s
    face = font(size, bold)
    if face.size(s)[0] <= maxw:
        return s
    ell = "…"
    ell_w = face.size(ell)[0]
    if ell_w >= maxw:
        return ""
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if face.size(s[:mid])[0] + ell_w <= maxw:
            lo = mid
        else:
            hi = mid - 1
    return s[:lo].rstrip() + ell


def txt(s, a, x, y, n=16, c=INK, b=False, anchor="left", maxw=None, ellipsis=True):
    """纵向居中绘制文字。超出可用宽度时默认使用省略号截断，避免横向压扁模糊。"""
    text = truncate_text(str(a), n, b, maxw) if (ellipsis and maxw) else str(a)
    m = label(text, n, c, b)
    if not ellipsis and maxw and m.get_width() > maxw:
        m = pg.transform.smoothscale(m, (maxw, m.get_height()))
    s.blit(m, m.get_rect(**{"mid" + anchor if anchor != "center" else "center": (x, y)}))


@lru_cache(160)
def haze(r, c, alpha):
    """由外向内增加透明度，生成可重复使用的柔光贴图。"""
    f = pg.Surface((2 * r, 2 * r), pg.SRCALPHA)
    for i in range(r, 0, -1):
        dot(f, (*pg.Color(c)[:3], int(alpha * (1 - i / r) ** 1.7)), (r, r), i)
    return f


def glow(s, x, y, r, c, alpha=110):
    """以坐标为中心叠加已缓存的光晕。"""
    s.blit(haze(r, c, alpha), (x - r, y - r))


@lru_cache(48)
def heat_tile(level, show_blindspot=True, cell_size=S):
    """轻量石缝描边/斜纹火力热力单格贴图（填充 α ≤ 25%），确保岩石与虚线路径锐利清晰。"""
    size = max(4, cell_size - 1)
    tile = pg.Surface((size, size), pg.SRCALPHA)
    rad = max(2, round(3 * cell_size / S))
    if level == 0:
        if show_blindspot:
            rect(tile, (232, 84, 95, 14), (0, 0, size, size), rad)
            p1 = round(7 * cell_size / S)
            p2 = round(23 * cell_size / S)
            p3 = round(14 * cell_size / S)
            p4 = round(26 * cell_size / S)
            ln(tile, (167, 177, 194, 34), (p1, p2), (p2, p1), 1)
            ln(tile, (167, 177, 194, 24), (p3, p4), (p4, p3), 1)
        return tile
    alphas = (0, 24, 36, 48, 62)
    borders = (0, 74, 94, 118, 144)
    rgb = pg.Color(HEAT_COLORS[level])[:3]
    rect(tile, (*rgb, alphas[level]), (1, 1, size - 2, size - 2), rad)
    rect(tile, (*rgb, borders[level]), (0, 0, size, size), rad, 1)
    # 等高角标 + 高火力石缝斜纹，提升色盲辨识与战术可读性。
    arm = max(3, round(5 * cell_size / S))
    corner_a = min(190, borders[level] + 30)
    ln(tile, (*rgb, corner_a), (0, 0), (arm, 0), 1)
    ln(tile, (*rgb, corner_a), (0, 0), (0, arm), 1)
    ln(tile, (*rgb, corner_a), (size - 1, 0), (size - 1 - arm, 0), 1)
    ln(tile, (*rgb, corner_a), (size - 1, 0), (size - 1, arm), 1)
    ln(tile, (*rgb, corner_a), (0, size - 1), (arm, size - 1), 1)
    ln(tile, (*rgb, corner_a), (0, size - 1), (0, size - 1 - arm), 1)
    ln(tile, (*rgb, corner_a), (size - 1, size - 1), (size - 1 - arm, size - 1), 1)
    ln(tile, (*rgb, corner_a), (size - 1, size - 1), (size - 1, size - 1 - arm), 1)
    if level >= 3:
        step = max(7, round(10 * cell_size / S))
        hatch_a = 42 if level == 3 else 62
        for off in range(-size, size * 2, step):
            ln(tile, (*rgb, hatch_a), (off, size - 2), (off + size - 4, 2), 1)
    return tile


def dashed_route(s, path, color, highlight=False, metrics: GridMetrics | None = None):
    """用虚线段和轻量方向箭头绘制布防阶段的避火预览路线，与战报实线区分。"""
    if len(path) < 2:
        return
    step_px = metrics.cell if metrics is not None else S
    points = [center(p, metrics) for p in path]
    width = 3 if highlight else 2
    for idx, (a, b) in enumerate(zip(points, points[1:])):
        ax, ay = a
        bx, by = b
        dx, dy = bx - ax, by - ay
        # 每格拆成两段短虚线，保持视觉通透且不遮挡热力底色。
        for start, end in ((0.14, 0.44), (0.58, 0.88)):
            p1 = (round(ax + dx * start), round(ay + dy * start))
            p2 = (round(ax + dx * end), round(ay + dy * end))
            ln(s, BG, p1, p2, width + 2)
            ln(s, color, p1, p2, width)
        if idx % 3 == 1:
            ux, uy = dx // step_px, dy // step_px
            mx, my = (ax + bx) // 2, (ay + by) // 2
            size = max(4, round((6 if highlight else 5) * step_px / S))
            wing = max(3, round(4 * step_px / S))
            tail = max(2, round(3 * step_px / S))
            poly(
                s,
                color,
                [
                    (mx + ux * size, my + uy * size),
                    (mx - ux * tail + uy * wing, my - uy * tail + ux * wing),
                    (mx - ux * tail - uy * wing, my - uy * tail - ux * wing),
                ],
            )


def art(s, x, y, r):
    """以半径 20 为图标基准。返回的形状函数可在任意位置按相同比例绘制。"""

    def point(a, b):
        """将图标局部坐标换算成画布上的整数像素。"""
        return round(x + a * r / 20), round(y + b * r / 20)

    def shape(c, *pts):
        """按比例缩放所有顶点并填色。"""
        poly(s, c, [point(*p) for p in pts])

    def circle(c, a, b, h):
        """同步缩放圆心与半径，缩小时仍保留至少一个像素。"""
        dot(s, c, point(a, b), max(1, round(h * r / 20)))

    return shape, circle


def emblem(s, x, y, r):
    """分层绘制盾牌与火焰，窗口图标也复用这一图案。"""
    a, o = art(s, x, y, r)
    a("#bd6835", (-17, -12), (0, -18), (17, -12), (14, 7), (0, 20), (-14, 7))
    a(GOLD, (-17, -12), (0, -18), (17, -12), (14, 4), (0, 17), (-14, 4))
    a("#172336", (-14, -10), (0, -15), (14, -10), (11, 3), (0, 14), (-11, 3))
    a(ORANGE, (-9, 2), (-5, -8), (-3, -2), (3, -13), (9, 0), (7, 6), (0, 11), (-6, 7))
    a("#ffdf87", (-5, 5), (2, -4), (5, 5), (0, 11))


def gem(s, x, y):
    """绘制金币标记，用明暗两层表达厚度。"""
    a, o = art(s, x, y, 11)
    o("#9b5825", 0, 1, 17)
    o(GOLD, 0, -1, 16)
    o("#bb742c", 0, -1, 12)
    a("#ffe59c", (0, -11), (7, -1), (0, 9), (-7, -1))


def rock(s, x, y, rand, scale=1.0):
    """组合石块切面和矿脉，随机变化只影响外观。"""
    a, o = art(s, x, y, max(10, round(rand.randint(17, 21) * scale)))
    a("#0d1720", (-19, 9), (-10, -7), (10, -8), (19, 9), (11, 16), (-9, 16))
    a("#526070", (-17, 7), (-13, -8), (-3, -15), (9, -11), (16, 5), (6, 12), (-8, 12))
    a("#70808b", (-13, -8), (-3, -15), (9, -11), (-2, -5))
    a("#394656", (-2, -5), (9, -11), (16, 5), (6, 12), (-6, 9))
    a("#2e3b4b", (-2, -5), (6, 12), (-8, 12))
    a("#596b7b", (0, 9), (5, 1), (13, -1), (18, 8), (11, 13))
    a("#82909a", (0, 9), (5, 1), (13, -1), (10, 4))
    if rand.random() < 0.55:
        a("#c48757", (-13, -7), (-7, -9), (-9, -4), (-6, -1), (-11, -4))


def _orient(pts, direction: str):
    """将默认朝右的局部坐标按传送门方向旋转至四面边界。"""
    if direction == "left":
        return tuple((-px, py) for px, py in pts)
    if direction == "down":
        return tuple((-py, px) for px, py in pts)
    if direction == "up":
        return tuple((py, -px) for px, py in pts)
    return pts


def _scale_pixel_surf(surf: pg.Surface, scale: float) -> pg.Surface:
    """对像素贴图执行最近邻缩放，保持 1.0× 原生锐度与整数像素边缘。"""
    if abs(scale - 1.0) <= 0.03:
        return surf
    tw = max(1, round(surf.get_width() * scale))
    th = max(1, round(surf.get_height() * scale))
    return pg.transform.scale(surf, (tw, th))


def portal(s, x, y, n, *, direction: str = "right", r: int = 20):
    """绘制指向战场内侧的入口门限与流火箭头；可用 Forge 瓦片时融合石雕法阵底座。"""
    if sprites.forge_available() and r >= 13:
        pad = sprites.tile("portal_floor")
        if pad is not None:
            px_scale = max(0.5, (r * 1.6) / max(1, pad.get_width()))
            tile_surf = _scale_pixel_surf(pad, px_scale)
            s.blit(tile_surf, tile_surf.get_rect(center=(round(x), round(y))))
    a, _ = art(s, x, y, r)
    a("#4d2a26", *_orient(((-17, -16), (4, -16), (17, 0), (4, 16), (-17, 16)), direction))
    a("#26161f", *_orient(((-14, -13), (3, -13), (14, 0), (3, 13), (-14, 13)), direction))
    a(ORANGE, *_orient(((-15, -15), (-11, -15), (-11, 15), (-15, 15)), direction))
    a(
        GOLD,
        *_orient(((-5, -9), (1, -9), (10, 0), (1, 9), (-5, 9), (4, 0)), direction),
    )
    a(
        "#fff0c8",
        *_orient(((-10, -5), (-6, -5), (-1, 0), (-6, 5), (-10, 5), (-5, 0)), direction),
    )


def core(s, x, y, r: int = 20, *, hp_ratio: float = 1.0, pulse: float = 0.0):
    """绘制锻造炉心祭坛、动态炉火与单一青白核心眼；低血量时平滑转入琥珀/猩红警戒态。"""
    ratio = max(0.0, min(1.0, float(hp_ratio)))
    if ratio <= 0.34:
        outer, mid, bright, hi = "#5c1b29", RED, "#ff9ea6", "#fff0f2"
        plate_hi, plate_lo = "#d96b76", "#8c2b3a"
    elif ratio <= 0.58:
        outer, mid, bright, hi = "#4f3418", GOLD, "#ffe4a8", "#fff8e3"
        plate_hi, plate_lo = "#d9a45b", "#8a5a26"
    else:
        outer, mid, bright, hi = "#164557", TEAL, "#b6fff0", "#ecfffa"
        plate_hi, plate_lo = "#72d1c4", "#2e7f88"

    if ratio <= 0.45:
        ring_r = max(10, round(r * (1.16 + 0.14 * math.sin(pulse * math.tau))))
        dot(s, mid, (round(x), round(y)), ring_r, 2)

    if r >= 14:
        from .scenery import furnace

        glow(s, x, y - 6, round(1.9 * r), GOLD if ratio > 0.5 else RED, 78 if ratio else 0)
        furnace(s, x, y, r, ratio, pulse)
        return

    a, o = art(s, x, y, r)
    a(
        outer,
        (-18, -14),
        (-10, -14),
        (0, -20),
        (10, -14),
        (18, -14),
        (18, 10),
        (0, 20),
        (-18, 10),
    )
    for k in (-1, 1):
        a(plate_hi, (k * 18, -14), (k * 12, -10), (k * 12, 6), (k * 18, 10))
        a(plate_lo, (k * 18, 10), (k * 12, 6), (0, 14), (0, 20))
    a(bright, (0, -16), (10, -3), (0, 12), (-10, -3))
    a(mid, (0, -12), (7, -3), (0, 9), (-7, -3))
    a(outer, (0, -12), (7, -3), (0, 9))
    a(hi, (0, -12), (0, 0), (-7, -3))
    o(hi, -1, -4, 3)


def _rot_pts(pts, angle: float, shift_x: float = 0.0):
    """围绕塔心旋转局部坐标，可选沿炮管反方向做后坐力位移。"""
    ca, sa = math.cos(angle), math.sin(angle)
    out = []
    for px, py in pts:
        qx = px + shift_x
        out.append((qx * ca - py * sa, qx * sa + py * ca))
    return tuple(out)


def tower(
    s,
    x,
    y,
    k,
    r=20,
    *,
    aim_angle: float | None = None,
    recoil: float = 0.0,
    flash: float = 0.0,
    tier: int = 1,
    phase: float = 0.0,
    links: int = 0,
):
    """四类锻造防御塔：优先使用 Foozle 分层底座与旋转武器，缺失资产时平滑回退矢量剪影。"""
    kick = -max(0.0, min(1.0, float(recoil))) * 4.2
    fl = max(0.0, min(1.0, float(flash)))
    eff_tier = max(1, min(3, int(tier)))

    if sprites.forge_available():
        from .gunworks import machinery

        muzzle = machinery(s, x, y, k, r, aim_angle, recoil, fl, eff_tier, phase, links)
        if muzzle:
            glow(s, *map(round, muzzle), max(6, round(r * 0.68)), COLORS[k], int(128 * fl))
        return

    a, o = art(s, x, y, r)
    c = COLORS[k]

    # 矢量回退造型：深色重铁底座 + 鲜明炮塔剪影
    a("#0d1017", (-18, -6), (-8, -15), (8, -15), (18, -6), (18, 10), (8, 17), (-8, 17), (-18, 10))
    a("#444d61", (-15, -5), (-6, -12), (7, -12), (15, -5), (15, 7), (6, 14), (-6, 14), (-15, 7))
    a("#6d778e", (-14, -5), (-6, -12), (7, -12), (14, -5), (6, -9), (-6, -9))
    a("#1c202a", (-13, -4), (0, -11), (13, -4), (13, 4), (0, 10), (-13, 4))

    if k == 3:
        for i in (-10, 0, 10):
            a("#576178", (i - 4, -8), (i + 4, -12), (i + 4, 8), (i - 4, 12))
            a("#d8dde6", (i - 4, -8), (i + 4, -12), (i + 4, -7), (i - 4, -3))
            a(GOLD, (i - 4, 3), (i + 4, -1), (i + 4, 4), (i - 4, 8))
        return

    o(c, 0, 0, 10)
    o("#141821", 0, 0, 7)

    default_angles = {0: -2.45, 1: -2.35, 2: -2.2}
    ang = default_angles.get(k, -2.4) if aim_angle is None else float(aim_angle)

    if k == 0:
        for dy in (-4.2, 4.2):
            barrel = _rot_pts(((2, dy - 2), (18, dy - 1.6), (18, dy + 1.6), (2, dy + 2)), ang, kick)
            edge = _rot_pts(
                ((4, dy - 1.4), (17, dy - 1.1), (17, dy - 0.1), (4, dy - 0.2)), ang, kick
            )
            a(c, *barrel)
            a("#fff0cc", *edge)
        o(c, 0, 0, 5)
        o("#fff3d4", 0, 0, 3)
        if fl > 0.05:
            mx, my = _rot_pts(((20, 0),), ang, kick)[0]
            o("#fff3c4", mx, my, 4 + fl * 4)
    elif k == 1:
        rail = _rot_pts(((-6, -3.4), (21, -2.0), (21, 2.0), (-6, 3.4)), ang, kick)
        core_line = _rot_pts(((0, -1.0), (20, -0.7), (20, 0.7), (0, 1.0)), ang, kick)
        breech = _rot_pts(((-8, -5), (3, -5), (5, 0), (3, 5), (-8, 5)), ang, kick)
        a("#2d77b5", *breech)
        a(c, *rail)
        a("#e6fbff", *core_line)
        o("#e8fcff", 0, 0, 3)
        if fl > 0.05:
            mx, my = _rot_pts(((22, 0),), ang, kick)[0]
            o("#e8fcff", mx, my, 4 + fl * 5)
    elif k == 2:
        tube = _rot_pts(((-7, -7), (12, -5.5), (12, 5.5), (-7, 7)), ang, kick * 0.85)
        trim = _rot_pts(((4, -6), (11, -5.2), (11, 5.2), (4, 6)), ang, kick * 0.85)
        a("#b86836", *tube)
        a(GOLD, *trim)
        mx, my = _rot_pts(((9, 0),), ang, kick * 0.85)[0]
        o(GOLD, mx, my, 7)
        o("#3d282b", mx, my, 5)
        o("#ff9357", mx, my, 3.2)
        o("#fff0ba", mx, my, 1.8 + fl * 2.5)


def enemy(
    s,
    x,
    y,
    k,
    r=15,
    *,
    hit_flash: float = 0.0,
    phase: float = 0.0,
    hop: float = 0.0,
    facing: float = 1.0,
    ground_shadow: bool = False,
    elite: bool = False,
    variant: int = 0,
    health_ratio: float = 1.0,
    phasing: bool = False,
):
    """分层像素小队。保留兵种剪影，先锋以冠饰区分，受创重甲显示盾面裂纹。"""
    fl = max(0.0, min(1.0, float(hit_flash)))
    hop_px = max(0.0, float(hop))
    flip_x = facing < 0.0
    draw_y = y - hop_px

    if ground_shadow:
        sh_scale = max(0.62, 1.0 - hop_px / max(10.0, r * 1.35))
        sw = max(8, round(r * (1.72 if elite else 1.48) * sh_scale))
        sh_h = max(4, round(r * 0.56 * sh_scale))
        sh_alpha = int(118 * sh_scale)
        sh_surf = sprites.ground_shadow(sw, sh_h, sh_alpha)
        s.blit(sh_surf, sh_surf.get_rect(center=(round(x), round(y + r * 0.44))))

    if elite:
        aura_r = max(12, round(r * (1.42 + 0.08 * math.sin(phase * math.tau))))
        glow(s, round(x), round(y + r * 0.16), aura_r, GOLD, 92)
    elif k == 2:
        aura_r = max(10, round(r * (1.28 + 0.1 * math.sin(phase * math.tau))))
        glow(s, round(x), round(draw_y), aura_r, VIOLET, 82 if fl < 0.1 else 148)

    from .regiments import fighter

    # 脚的位置不随受击抖动或装饰变体改变。拥堵时只缩小剪影，不叠画虚假兵种。
    speed = 9 if hop_px > 0.6 else 4
    gait = (int(phase * speed) + variant) % 4
    args = (k, gait, int(hop_px > 0.6), variant % 4, health_ratio < 0.46, elite, flip_x)
    px_scale = max(0.43, r / (23 if k == 0 else 21))
    foot = round(draw_y + r * 0.62)
    if k == 2:
        foot -= round(1 + 1.6 * math.sin(phase * 4.2 + variant))
    image = _scale_pixel_surf(fighter(*args, False), px_scale)
    dest = image.get_rect(midbottom=(round(x), foot))
    if phasing and k == 2:
        image = image.copy()
        image.set_alpha(96)
        s.blit(image, dest.move(-round(facing * 5), -2))
        image.set_alpha(165)
        glow(s, round(x), foot - 4, round(1.25 * r), VIOLET, 110)
    s.blit(image, dest)
    if fl > 0.08:
        impact = _scale_pixel_surf(fighter(*args, True), px_scale).copy()
        impact.set_alpha(round(fl * 206))
        s.blit(impact, dest)


class HordeSprite(NamedTuple):
    """单个敌军单位在连续冲锋纵队中的纯视觉渲染参数。"""

    uid: int
    kind: int
    x: float
    y: float
    hop: float
    radius: int
    facing: float
    hp: int
    waiting: bool
    show_bar: bool
    bar_w: int
    bar_y_off: int
    cell: Cell


class HordeOverflow(NamedTuple):
    """超过单格同屏上限（10人）时在纵队尾角绘制的轻量人数徽标。"""

    x: int
    y: int
    count: int
    kind: int


_LANE_PATTERN: tuple[float, ...] = (0.0, -0.82, 0.82, -0.38, 0.38, -1.0, 1.0, -0.60, 0.60, -0.18)
MAX_HORDE_VISIBLE_PER_CELL = 10


def eval_path_pos(
    path: tuple[Cell, ...], step_f: float, metrics: GridMetrics
) -> tuple[float, float, float, float]:
    """沿敌军真实路径连续插值像素位置与单位朝向向量，支持起终点轻量外推并限制在棋盘内。"""
    if not path:
        return (float(metrics.x), float(metrics.y), 1.0, 0.0)
    if len(path) == 1:
        cx, cy = center(path[0], metrics)
        return (float(cx), float(cy), 1.0, 0.0)
    last_idx = len(path) - 1
    clamped = max(-0.22, min(float(last_idx) + 0.06, float(step_f)))
    if clamped < 0.0:
        x0, y0 = center(path[0], metrics)
        x1, y1 = center(path[1], metrics)
        dx, dy = float(x1 - x0), float(y1 - y0)
        px, py = x0 + dx * clamped, y0 + dy * clamped
    elif clamped >= last_idx:
        x0, y0 = center(path[-2], metrics)
        x1, y1 = center(path[-1], metrics)
        dx, dy = float(x1 - x0), float(y1 - y0)
        extra = clamped - last_idx
        px, py = x1 + dx * extra, y1 + dy * extra
    else:
        j = int(clamped)
        frac = clamped - j
        x0, y0 = center(path[j], metrics)
        x1, y1 = center(path[j + 1], metrics)
        dx, dy = float(x1 - x0), float(y1 - y0)
        px, py = x0 + dx * frac, y0 + dy * frac
    seg_len = math.hypot(dx, dy)
    tx, ty = (dx / seg_len, dy / seg_len) if seg_len > 1e-6 else (1.0, 0.0)
    return (px, py, tx, ty)


def layout_horde_frame(
    before,
    after,
    events,
    waiting_ids,
    before_steps: dict[int, int],
    team,
    metrics: GridMetrics,
    tick: int,
    frac: float,
    anim_phase: float,
    max_hp_fn,
    *,
    base_enemy_r: int | None = None,
) -> tuple[list[HordeSprite], list[HordeOverflow], list[tuple[int, int]]]:
    """保卫萝卜式沿路径纵队拉丝排布 + 王国保卫战重甲领衔蜂群 + 全拍连续冲锋与 2.5D Y 排序。

    纯渲染辅助函数，零模拟逻辑副作用。返回 (按脚底 Y 排序的单位列表, 超 10 人队尾徽标, 集结格中心)。
    """
    scale = metrics.scale
    base_r = max(11, round(17 * scale)) if base_enemy_r is None else base_enemy_r
    base_bar_w = max(18, round(28 * scale))
    base_bar_y = max(13, round(18 * scale))
    event_ids = {j for j, _ in events}
    f = max(0.0, min(0.999, float(frac)))
    min_bx = metrics.x + max(6, round(8 * scale))
    max_bx = metrics.x + metrics.cell * metrics.size - max(6, round(8 * scale))
    min_by = metrics.y + max(6, round(8 * scale))
    max_by = metrics.y + metrics.cell * metrics.size - max(6, round(8 * scale))

    # 1. 全拍连续冲锋插值（消除前 24% 站桩停顿），按逻辑起始格归组
    groups: dict[Cell, list[tuple[int, int, tuple[Cell, ...], float, int, bool, bool]]] = {}
    for uid, k, p, hp_before in before:
        path = team[uid][1]
        idx = before_steps.get(uid, path.index(p))
        if uid in after:
            end = len(path) - 1 - after[uid][2]
            base_step = idx + (end - idx) * f
            hp_now = after[uid][1] if f > 0.22 else hp_before
            is_moving = (uid not in waiting_ids) and (end > idx)
        elif uid in event_ids:
            end = len(path) - 1
            base_step = idx + (end - idx) * min(1.0, f / 0.85)
            hp_now = hp_before
            is_moving = True
        else:
            # 阵亡单位继续冲锋至各自交错命中时刻，再在爆裂瞬间退场
            death_f = 0.26 + (uid % 4) * 0.035
            if f >= death_f:
                continue
            stride = 2 if k == 2 else (0 if (k == 1 and tick % 2) else 1)
            proj_end = min(len(path) - 1, idx + stride)
            base_step = idx + (proj_end - idx) * f
            hp_now = hp_before if f < death_f * 0.55 else max(1, hp_before // 3)
            is_moving = proj_end > idx
        groups.setdefault(p, []).append(
            (uid, k, path, base_step, hp_now, uid in waiting_ids, is_moving)
        )

    sprites: list[HordeSprite] = []
    overflows: list[HordeOverflow] = []
    waiting_centers: list[tuple[int, int]] = []

    for cell, grp in groups.items():
        # 重甲优先排在纵队最前居中充当盾墙，其次按稳定编号排序防止帧间抖动换位
        grp.sort(key=lambda item: (0 if item[1] == 1 else (1 if item[1] == 2 else 2), item[0]))
        total_n = len(grp)
        visible = grp[:MAX_HORDE_VISIBLE_PER_CELL]
        vis_n = len(visible)

        if vis_n == 1:
            unit_scale = 1.0
        elif vis_n == 2:
            unit_scale = 0.90
        elif vis_n <= 4:
            unit_scale = 0.85
        elif vis_n <= 7:
            unit_scale = 0.80
        else:
            unit_scale = 0.76

        # 反血条糊屏策略：<=3 人全显；>3 人显示重甲、先锋及最多 3 名受损最重单位的血条
        bar_uids: set[int] = set()
        if vis_n <= 3:
            bar_uids = {item[0] for item in visible}
        else:
            bar_uids.add(visible[0][0])
            wounded_candidates: list[tuple[float, int]] = []
            for item in visible:
                uid_v, k_v, _, _, hp_v, _, _ = item
                max_hp_v = max(1, max_hp_fn(k_v))
                if k_v == 1:
                    bar_uids.add(uid_v)
                elif hp_v < max_hp_v:
                    wounded_candidates.append((hp_v / max_hp_v, uid_v))
            wounded_candidates.sort()
            for _, uid_w in wounded_candidates[:3]:
                bar_uids.add(uid_w)

        any_waiting = any(item[5] for item in visible)
        if any_waiting:
            # 集结环绘于队伍先锋位置中心
            lead = visible[0]
            lx, ly, _, _ = eval_path_pos(lead[2], lead[3], metrics)
            waiting_centers.append((round(lx), round(ly)))

        heavy_count = sum(1 for item in visible if item[1] == 1)
        heavy_seen = 0
        tail_pos: tuple[float, float] | None = None

        for rank, (uid, k, path, base_step, hp_now, is_wait, is_moving) in enumerate(visible):
            if vis_n == 1:
                long_off = 0.0
                lat_off = 0.0
            else:
                frac_rank = rank / (vis_n - 1)
                if is_wait:
                    # 集结待命方阵：纵向适度铺开 + 更宽横向错位，呈现清晰列阵
                    half_span = min(0.42, 0.16 + 0.032 * vis_n)
                    long_off = half_span * (1.0 - 2.0 * frac_rank)
                    if base_step - half_span < 0.0:
                        long_off += min(0.24, (half_span - base_step) * 0.45)
                else:
                    # 保卫萝卜式不对称拖尾纵队：先锋略前 (+0.24)，后排沿已走路径自然拉丝展开
                    front_off = 0.34 if (base_step < 1.0 and vis_n >= 4) else 0.24
                    target_back = (
                        min(1.45, 0.28 + 0.14 * vis_n)
                        if vis_n >= 4
                        else (0.24 + 0.12 * (vis_n - 1))
                    )
                    # 避免在入口首格因负外推截断导致后排挤成一团
                    avail_back = max(0.36, min(target_back, base_step + 0.20))
                    long_off = front_off - (front_off + avail_back) * frac_rank
                if k == 1:
                    # 重甲盾墙居中偏前
                    if heavy_count <= 1:
                        lat_slot = 0.0
                    else:
                        lat_slot = -0.58 if heavy_seen % 2 == 0 else 0.58
                    heavy_seen += 1
                    lat_amp = (5.0 if is_wait else 4.4) * scale
                else:
                    lat_slot = _LANE_PATTERN[rank % len(_LANE_PATTERN)]
                    lat_amp = (
                        min(13.0, 6.8 + 0.72 * vis_n) if is_wait else min(11.2, 6.2 + 0.55 * vis_n)
                    ) * scale
                lat_off = lat_slot * lat_amp

            px, py, tx, ty = eval_path_pos(path, base_step + long_off, metrics)
            ux = max(min_bx, min(max_bx, px - ty * lat_off))
            uy = max(min_by, min(max_by, py + tx * lat_off))
            tail_pos = (ux, uy)

            if is_moving:
                freq = 11.2 if k == 2 else (5.2 if k == 1 else 8.8)
                amp = (4.2 if k == 2 else (2.4 if k == 1 else 3.6)) * scale
                hop = abs(math.sin(anim_phase * freq + uid * 1.37)) * amp
            else:
                hop = abs(math.sin(anim_phase * 2.4 + uid * 1.13)) * 0.55 * scale

            facing = -1.0 if tx < -0.25 else 1.0
            eff_scale = min(0.98, unit_scale + (0.06 if (k == 1 and vis_n > 1) else 0.0))
            u_r = max(9, round(base_r * eff_scale))
            u_bar_w = max(14, round(base_bar_w * eff_scale))
            u_bar_y = max(10, round(base_bar_y * eff_scale))
            sprites.append(
                HordeSprite(
                    uid=uid,
                    kind=k,
                    x=ux,
                    y=uy,
                    hop=hop,
                    radius=u_r,
                    facing=facing,
                    hp=hp_now,
                    waiting=is_wait,
                    show_bar=(uid in bar_uids),
                    bar_w=u_bar_w,
                    bar_y_off=u_bar_y,
                    cell=cell,
                )
            )

        if total_n > MAX_HORDE_VISIBLE_PER_CELL and tail_pos is not None:
            bx = max(min_bx + 12, min(max_bx - 12, round(tail_pos[0] + 10 * scale)))
            by = max(min_by + 8, min(max_by - 8, round(tail_pos[1] + 8 * scale)))
            overflows.append(HordeOverflow(x=bx, y=by, count=total_n, kind=visible[0][1]))

    # 严格按脚底 Y 坐标升序排序，实现 2.5D 纵深前后遮挡
    sprites.sort(key=lambda sp: (sp.y, sp.x, sp.uid))
    return sprites, overflows, waiting_centers


def jammed_badge(s, x, y, scale: float = 1.0):
    """绘制电磁干扰（EMP）标记，提示该防塔本波开火间隔 +1。"""
    dx = round(12 * scale)
    dy = round(12 * scale)
    rad = max(5, round(8 * scale))
    dot(s, "#120c22", (x + dx, y - dy), rad)
    dot(s, VIOLET, (x + dx, y - dy), rad, 2)
    poly(
        s,
        GOLD,
        [
            (x + round(13 * scale), y - round(17 * scale)),
            (x + round(9 * scale), y - round(12 * scale)),
            (x + round(12 * scale), y - round(12 * scale)),
            (x + round(11 * scale), y - round(7 * scale)),
            (x + round(15 * scale), y - round(13 * scale)),
            (x + round(12 * scale), y - round(13 * scale)),
        ],
    )


def blast_ring(s, x, y, progress, scale: float = 1.0):
    """绘制迫击炮命中后的多层次范围溅射冲击波与炽热火球核心。"""
    if progress >= 0.78:
        return
    p = max(0.0, float(progress))
    if p < 0.28:
        core_r = max(6, round((16 * (1.0 - p / 0.28) + 6) * scale))
        glow(s, round(x), round(y), round(core_r * 1.8), ORANGE, round(155 * (1.0 - p / 0.28)))
        dot(s, "#fff0bd", (round(x), round(y)), max(3, core_r // 2))
    radius = max(5, round((10 + 42 * p) * scale))
    dot(s, GOLD, (round(x), round(y)), radius, 3 if p < 0.35 else 2)
    if radius > 12:
        dot(s, ORANGE, (round(x), round(y)), radius - 5, 2 if p < 0.4 else 1)
    if radius > 20:
        dot(s, "#ffe7a8", (round(x), round(y)), radius - 11, 1)


def rally_ring(s, x, y, phase: float, scale: float = 1.0, *, elite: bool = False):
    """绘制射程外集结等待光环与菱形旗标，提示该单位正在等待队友同步强冲。"""
    pulse = 1.0 + 0.18 * math.sin(phase * math.tau)
    rad = max(9, round(15 * scale * pulse))
    dot(s, CYAN, (x, y), rad, 2)
    if elite:
        outer_r = rad + max(3, round(4 * scale))
        rot = phase * math.tau * 0.65
        tick_len = max(3, round(4 * scale))
        for k in range(4):
            ang = rot + k * (math.pi * 0.5)
            ca, sa = math.cos(ang), math.sin(ang)
            p1 = (round(x + ca * (outer_r - 1)), round(y + sa * (outer_r - 1)))
            p2 = (round(x + ca * (outer_r + tick_len)), round(y + sa * (outer_r + tick_len)))
            ln(s, GOLD, p1, p2, 2)
    flag_y = y - max(10, round(15 * scale))
    size = max(3, round(4 * scale))
    poly(
        s,
        GOLD,
        [
            (x, flag_y - size),
            (x + size, flag_y),
            (x, flag_y + size),
            (x - size, flag_y),
        ],
    )


def pending_badge(
    s,
    x,
    y,
    scale: float = 1.0,
    phase: float = 0.0,
    ticks_left: int | None = None,
    count: int = 0,
    accent: str | None = None,
):
    """在仍有延迟增援待入场的入口旁绘制倒计时胶囊与脉冲雷达环（兼容旧签名）。"""
    dx = max(7, round(11 * scale))
    dy = max(7, round(11 * scale))
    rad = max(4, round(6 * scale))
    imminent = ticks_left is not None and ticks_left <= 1
    ring_col = accent or (ORANGE if imminent else GOLD)
    rgb = pg.Color(ring_col)[:3]

    if phase > 0.0 or ticks_left is not None:
        speed = 2.0 if imminent else 1.4
        ring_p = (phase * speed) % 1.0
        # 入口中心扩散脉冲雷达环
        gate_r = max(10, round((12.0 + 18.0 * ring_p) * scale))
        gate_a = int((205 if imminent else 165) * (1.0 - ring_p))
        if gate_a > 6:
            glayer = pg.Surface((gate_r * 2 + 6, gate_r * 2 + 6), pg.SRCALPHA)
            pg.draw.circle(
                glayer, (*rgb, gate_a), (gate_r + 3, gate_r + 3), gate_r, 2 if imminent else 1
            )
            s.blit(glayer, (round(x) - gate_r - 3, round(y) - gate_r - 3))
        # 角标处小脉冲圈
        ring_r = max(rad + 2, round((rad + 14.0 * ring_p) * scale))
        ring_a = int(175 * (1.0 - ring_p))
        if ring_a > 6:
            layer = pg.Surface((ring_r * 2 + 4, ring_r * 2 + 4), pg.SRCALPHA)
            pg.draw.circle(layer, (*rgb, ring_a), (ring_r + 2, ring_r + 2), ring_r, 2)
            s.blit(layer, (x + dx - ring_r - 2, y - dy - ring_r - 2))

    dot(s, "#121a26", (x + dx, y - dy), rad + 1)
    dot(s, ring_col, (x + dx, y - dy), rad, 2)
    dot(s, RED if imminent else ORANGE, (x + dx, y - dy), max(2, rad - 3))

    if ticks_left is not None and ticks_left > 0:
        pill_txt = f"{count}兵·{ticks_left}拍" if count > 1 else f"{ticks_left}拍"
        font_sz = max(10, round(11 * max(0.85, scale)))
        tw = label(pill_txt, font_sz, ring_col, True).get_width()
        pill_w = tw + 12
        pill_h = max(17, round(19 * max(0.85, scale)))
        # 智能避开地图四边框，避免东/北/南边界入口的胶囊出界
        right_edge = MAP_PANEL[0] + MAP_PANEL[2] - 12
        bottom_edge = MAP_PANEL[1] + MAP_PANEL[3] - 14
        px = round(x + dx + 4) if x < MAP_SLOT_X + MAP_SPAN - 100 else round(x - dx - pill_w - 4)
        py = round(y - dy - pill_h + 2) if y > MAP_SLOT_Y + 40 else round(y + dy + 4)
        px = max(MAP_PANEL[0] + 12, min(right_edge - pill_w, px))
        py = max(MAP_PANEL[1] + 12, min(bottom_edge - pill_h, py))
        pill = pg.Surface((pill_w, pill_h), pg.SRCALPHA)
        pg.draw.rect(pill, (20, 24, 33, 232), (0, 0, pill_w, pill_h), border_radius=8)
        pg.draw.rect(pill, (*rgb, 235), (0, 0, pill_w, pill_h), 1, border_radius=8)
        s.blit(pill, (px, py))
        txt(s, pill_txt, px + pill_w // 2, py + pill_h // 2, font_sz, ring_col, True, "center")


def intent_chevrons(
    s,
    cells_px: list[tuple[int, int]] | tuple[tuple[int, int], ...],
    color: str,
    phase: float = 0.0,
    scale: float = 1.0,
    *,
    accent_glow: bool = False,
):
    """Into the Breach 风格前瞻战术箭头：以轻量虚线与流动折线箭头预告敌军下 1–2 步意图。"""
    if len(cells_px) < 2:
        return
    rgb = pg.Color(color)[:3]
    xs = [pt[0] for pt in cells_px]
    ys = [pt[1] for pt in cells_px]
    pad = max(12, round(16 * scale))
    min_x = max(0, min(xs) - pad)
    min_y = max(0, min(ys) - pad)
    max_x = min(s.get_width(), max(xs) + pad)
    max_y = min(s.get_height(), max(ys) + pad)
    w, h = max_x - min_x, max_y - min_y
    if w <= 2 or h <= 2:
        return

    layer = pg.Surface((w, h), pg.SRCALPHA)
    line_w = max(2, round((3 if accent_glow else 2) * scale))
    chev_len = max(4.0, (6.5 if accent_glow else 5.5) * scale)
    chev_wing = max(3.5, (5.5 if accent_glow else 4.5) * scale)
    scroll = (phase * 1.65) % 1.0

    for seg_i, ((ax, ay), (bx, by)) in enumerate(zip(cells_px, cells_px[1:])):
        dx, dy = bx - ax, by - ay
        seg_len = math.hypot(dx, dy)
        if seg_len < 4.0:
            continue
        ux, uy = dx / seg_len, dy / seg_len
        px_v, py_v = -uy, ux
        # 轻量双段虚线底轨（越靠后的预测步越柔和）
        fade = 1.0 if seg_i == 0 else 0.72
        dash_a = int((168 if accent_glow else 132) * fade)
        for st, ed in ((0.16, 0.44), (0.58, 0.86)):
            p1 = (round(ax + dx * st - min_x), round(ay + dy * st - min_y))
            p2 = (round(ax + dx * ed - min_x), round(ay + dy * ed - min_y))
            if accent_glow:
                pg.draw.line(layer, (*rgb, max(30, dash_a // 2)), p1, p2, line_w + 2)
            pg.draw.line(layer, (*rgb, dash_a), p1, p2, line_w)

        # 沿行进方向流动的前瞻折线箭头（chevron）
        for offset in (0.0, 0.5):
            t_pos = (scroll + offset) % 1.0
            if t_pos < 0.14 or t_pos > 0.92:
                continue
            cx = ax + dx * t_pos - min_x
            cy = ay + dy * t_pos - min_y
            edge_fade = min(1.0, (t_pos - 0.14) / 0.18, (0.92 - t_pos) / 0.18)
            chev_a = int((235 if accent_glow else 198) * fade * edge_fade)
            if chev_a <= 10:
                continue
            tip = (round(cx + ux * chev_len * 0.55), round(cy + uy * chev_len * 0.55))
            left_pt = (
                round(cx - ux * chev_len * 0.55 + px_v * chev_wing),
                round(cy - uy * chev_len * 0.55 + py_v * chev_wing),
            )
            right_pt = (
                round(cx - ux * chev_len * 0.55 - px_v * chev_wing),
                round(cy - uy * chev_len * 0.55 - py_v * chev_wing),
            )
            pg.draw.lines(layer, (10, 18, 28, chev_a), False, (left_pt, tip, right_pt), line_w + 2)
            pg.draw.lines(layer, (*rgb, chev_a), False, (left_pt, tip, right_pt), line_w)

    # 终点微型菱形落点标记
    ex, ey = cells_px[-1][0] - min_x, cells_px[-1][1] - min_y
    dr = max(3, round((4.5 if accent_glow else 3.5) * scale))
    end_a = 205 if accent_glow else 150
    diamond = [(ex, ey - dr), (ex + dr, ey), (ex, ey + dr), (ex - dr, ey)]
    pg.draw.polygon(layer, (*rgb, end_a), diamond, 1)
    if accent_glow:
        pg.draw.circle(layer, (*rgb, 95), (round(ex), round(ey)), dr + 2, 1)

    s.blit(layer, (min_x, min_y))


def _primary_corridors(terrain: MapLayout) -> set[Cell]:
    """用只读 BFS 求出各入口到炉心的最短主干道，用于灰壁关隘的暖砂岩行军视引导。"""
    spec = terrain.spec
    corridor: set[Cell] = set()
    for gate in spec.gates:
        if gate not in terrain.ground or spec.core not in terrain.ground:
            continue
        todo = deque([gate])
        prev: dict[Cell, Cell | None] = {gate: None}
        while todo:
            cur = todo.popleft()
            if cur == spec.core:
                break
            for nxt in terrain.adj.get(cur, ()):
                if nxt not in prev:
                    prev[nxt] = cur
                    todo.append(nxt)
        if spec.core in prev:
            node: Cell | None = spec.core
            while node is not None:
                corridor.add(node)
                node = prev[node]
    return corridor


def _blit_axis_labels(s: pg.Surface, metrics: GridMetrics, spec: MapSpec, dark_plate: bool) -> None:
    """绘制清晰带阴影的棋盘行列坐标轴数字。"""
    axis_size = 11 if spec.size <= 16 else 10
    cell = metrics.cell
    half = metrics.half
    for idx in range(spec.size):
        cx = metrics.x + half + cell * idx
        top_y = metrics.y - 11
        if dark_plate:
            pill = pg.Rect(cx - 10, top_y - 7, 20, 14)
            rect(s, "#151922", pill, 3)
        txt(s, str(idx), cx + 1, top_y + 1, axis_size, "#0d1016", False, "center")
        txt(s, str(idx), cx, top_y, axis_size, MUTED, False, "center")

        cy = metrics.y + half + cell * idx
        left_x = metrics.x - 14
        if dark_plate:
            pill = pg.Rect(left_x - 10, cy - 7, 20, 14)
            rect(s, "#151922", pill, 3)
        txt(s, str(idx), left_x + 1, cy + 1, axis_size, "#0d1016", False, "center")
        txt(s, str(idx), left_x, cy, axis_size, MUTED, False, "center")


def _bake_pass_fortress_margin(
    s: pg.Surface,
    terrain: MapLayout,
    metrics: GridMetrics,
    rng: random.Random,
    light_points: list[tuple[int, int, int, str, int]],
) -> None:
    """为 16×16 霜灰古隘烘焙四周 80px 护城河、城垛、南向崖壁阴影、门楼吊桥与角楼火盆。"""
    spec = terrain.spec
    bx, by = metrics.x, metrics.y
    cell = metrics.cell
    span = cell * spec.size
    slot_rect = pg.Rect(MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN, MAP_SPAN)

    moat_tiles = [sprites.tile("moat_0"), sprites.tile("moat_1")]
    moat_tiles = [t for t in moat_tiles if t is not None]
    bat_h = sprites.tile("battlement_h")
    bat_v = sprites.tile("battlement_v")
    bat_c = sprites.tile("battlement_corner")
    wall_face = sprites.tile("pass_wall_face")
    path_tiles = [t for t in (sprites.tile("pass_path_0"), sprites.tile("pass_path_1")) if t]
    brazier = sprites.tile("brazier_0")
    banner = sprites.tile("banner_0")

    # 1. 外围 672×672 护城河底纹
    if moat_tiles:
        for my in range(slot_rect.top, slot_rect.bottom, cell):
            for mx in range(slot_rect.left, slot_rect.right, cell):
                s.blit(rng.choice(moat_tiles), (mx, my))
    else:
        rect(s, "#1b2636", slot_rect, 6)

    # 2. 护城河外岸暗框与内岸浅波高光（南向延伸包覆崖壁裙边）
    rect(s, "#10141c", slot_rect, 6, 3)
    shore_rect = pg.Rect(bx - cell - 6, by - cell - 6, span + cell * 2 + 12, span + cell * 2 + 26)
    ao_surf = pg.Surface((shore_rect.width + 18, shore_rect.height + 24), pg.SRCALPHA)
    rect(ao_surf, (6, 9, 14, 140), (6, 12, shore_rect.width + 6, shore_rect.height + 6), 8)
    s.blit(ao_surf, (shore_rect.x - 6, shore_rect.y - 4))
    rect(s, (88, 114, 142), shore_rect, 6, 1)

    # 3. 南向崖壁垂面（2.5D 高台落差感）
    if wall_face is not None:
        skirt_y = by + span + cell
        skirt_strip = wall_face.subsurface((0, 0, cell, 16))
        for i in range(-1, spec.size + 1):
            s.blit(skirt_strip, (bx + i * cell, skirt_y))
    else:
        rect(s, "#222938", (bx - cell, by + span + cell, span + cell * 2, 16))

    # 4. 城垛围墙（门洞所在行/列留白并铺设暖砂岩桥道）
    gate_north = {g[0] for g in spec.gates if g[1] == 0}
    gate_south = {g[0] for g in spec.gates if g[1] == spec.size - 1}
    gate_west = {g[1] for g in spec.gates if g[0] == 0}
    gate_east = {g[1] for g in spec.gates if g[0] == spec.size - 1}

    if bat_h is not None:
        bat_h_south = pg.transform.flip(bat_h, False, True)
        for i in range(spec.size):
            if i not in gate_north:
                s.blit(bat_h, (bx + i * cell, by - cell))
            if i not in gate_south:
                s.blit(bat_h_south, (bx + i * cell, by + span))
    if bat_v is not None:
        bat_v_east = pg.transform.flip(bat_v, True, False)
        for j in range(spec.size):
            if j not in gate_west:
                s.blit(bat_v, (bx - cell, by + j * cell))
            if j not in gate_east:
                s.blit(bat_v_east, (bx + span, by + j * cell))
    if bat_c is not None:
        corners = (
            (bx - cell, by - cell),
            (bx + span, by - cell),
            (bx - cell, by + span),
            (bx + span, by + span),
        )
        for cx, cy in corners:
            s.blit(bat_c, (cx, cy))
            if brazier is not None:
                s.blit(brazier, (cx, cy - 4))
            light_points.append((cx + 16, cy + 10, 56, GOLD, 54))

    # 5. 城门引桥 + 外侧桥墩旗帜与火盆（避开内侧城垛坐标轴刻度 0..15，确保零遮挡）
    for gx, gy in spec.gates:
        direction = gate_direction((gx, gy), spec)
        cx, cy = center((gx, gy), metrics)
        if direction == "right":
            bridge_rect = pg.Rect(slot_rect.left, cy - cell // 2, bx - slot_rect.left, cell)
            for tx in range(bridge_rect.left, bridge_rect.right, cell):
                tile_p = rng.choice(path_tiles) if path_tiles else None
                if tile_p is not None:
                    s.blit(tile_p, (tx, bridge_rect.top))
                else:
                    rect(s, "#5e5147", (tx, bridge_rect.top, cell, cell))
            rect(s, "#251f1e", bridge_rect, 0, 2)
            for off_y in (-cell, cell):
                py_top = cy + off_y - cell // 2
                if brazier is not None:
                    s.blit(brazier, (bx - cell * 2, py_top - 4))
                    light_points.append((bx - cell * 2 + 16, py_top + 10, 48, ORANGE, 58))
                if banner is not None:
                    s.blit(banner, (slot_rect.left + 2, py_top))
        elif direction == "left":
            bridge_rect = pg.Rect(bx + span, cy - cell // 2, slot_rect.right - (bx + span), cell)
            for tx in range(bridge_rect.left, bridge_rect.right, cell):
                tile_p = rng.choice(path_tiles) if path_tiles else None
                if tile_p is not None:
                    s.blit(tile_p, (tx, bridge_rect.top))
                else:
                    rect(s, "#5e5147", (tx, bridge_rect.top, cell, cell))
            rect(s, "#251f1e", bridge_rect, 0, 2)
            for off_y in (-cell, cell):
                py_top = cy + off_y - cell // 2
                if brazier is not None:
                    s.blit(brazier, (bx + span + cell, py_top - 4))
                    light_points.append((bx + span + cell + 16, py_top + 10, 48, ORANGE, 58))
                if banner is not None:
                    s.blit(banner, (slot_rect.right - cell - 2, py_top))
        elif direction == "down":
            bridge_rect = pg.Rect(cx - cell // 2, slot_rect.top, cell, by - slot_rect.top)
            for ty in range(bridge_rect.top, bridge_rect.bottom, cell):
                tile_p = rng.choice(path_tiles) if path_tiles else None
                if tile_p is not None:
                    s.blit(tile_p, (bridge_rect.left, ty))
                else:
                    rect(s, "#5e5147", (bridge_rect.left, ty, cell, cell))
            rect(s, "#251f1e", bridge_rect, 0, 2)
            for off_x in (-cell, cell):
                px_left = cx + off_x - cell // 2
                if brazier is not None:
                    s.blit(brazier, (px_left, by - cell * 2 - 4))
                    light_points.append((px_left + 16, by - cell * 2 + 10, 48, ORANGE, 58))
        elif direction == "up":
            bridge_rect = pg.Rect(cx - cell // 2, by + span, cell, slot_rect.bottom - (by + span))
            for ty in range(bridge_rect.top, bridge_rect.bottom, cell):
                tile_p = rng.choice(path_tiles) if path_tiles else None
                if tile_p is not None:
                    s.blit(tile_p, (bridge_rect.left, ty))
                else:
                    rect(s, "#5e5147", (bridge_rect.left, ty, cell, cell))
            rect(s, "#251f1e", bridge_rect, 0, 2)
            for off_x in (-cell, cell):
                px_left = cx + off_x - cell // 2
                if brazier is not None:
                    s.blit(brazier, (px_left, by + span + cell - 4))
                    light_points.append((px_left + 16, by + span + cell + 10, 48, ORANGE, 58))


def _bake_rock_autotile(
    s: pg.Surface,
    terrain: MapLayout,
    metrics: GridMetrics,
    biome: str,
    rng: random.Random,
) -> None:
    """4-bit 邻格位掩码自动拼接岩崖：相邻岩石融合成连续 2.5D 高台并向南投射接触 AO 阴影。"""
    cell = metrics.cell
    half = metrics.half
    rocks = terrain.rocks
    from .scenery import cliff_tile

    # 先绘接触 AO 阴影，确保不会压暗相邻岩石顶面。
    ao_strip = pg.Surface((cell, 8), pg.SRCALPHA)
    for row in range(8):
        a = int(92 * (1.0 - row / 8.0))
        ln(ao_strip, (8, 10, 16, a), (0, row), (cell - 1, row))
    for rx, ry in rocks:
        if (rx, ry + 1) not in rocks and ry + 1 < terrain.spec.size:
            cx, cy = center((rx, ry + 1), metrics)
            s.blit(ao_strip, (cx - half, cy - half))

    for rx, ry in sorted(rocks, key=lambda p: (p[1], p[0])):
        cx, cy = center((rx, ry), metrics)
        left, top = cx - half, cy - half
        has_n = (rx, ry - 1) in rocks
        has_e = (rx + 1, ry) in rocks
        has_s = (rx, ry + 1) in rocks
        has_w = (rx - 1, ry) in rocks
        mask = (1 if has_n else 0) | (2 if has_e else 0) | (4 if has_s else 0) | (8 if has_w else 0)

        variant = rng.randrange(8)
        s.blit(cliff_tile(mask, biome == "citadel", variant, cell), (left, top))


def _bake_lightmap(s: pg.Surface, light_points: list[tuple[int, int, int, str, int]]) -> None:
    """在 1/4 分辨率画布预烘焙柔光图（α ≤ 26%），一次性平滑放大叠加（零运行时开销）。"""
    if not light_points:
        return
    lw, lh = max(1, W // 4), max(1, H // 4)
    lm = pg.Surface((lw, lh), pg.SRCALPHA)
    for lx, ly, rad, col, alpha in light_points:
        capped_a = min(66, max(4, int(alpha)))
        sr = max(4, round(rad / 4.0))
        rgb = pg.Color(col)[:3]
        for step in range(sr, 0, -1):
            a = int(capped_a * (1.0 - step / sr) ** 1.65)
            if a > 0:
                dot(lm, (*rgb, a), (round(lx / 4.0), round(ly / 4.0)), step)
    upscaled = pg.transform.smoothscale(lm, (W, H))
    s.blit(upscaled, (0, 0))


def background(terrain: MapLayout = CLASSIC_MAP):
    """一次性烘焙静态双生态地形、城垛护城河、岩崖自动拼接与柔光图（运行时零额外耗时）。"""
    spec = terrain.spec
    biome = "citadel" if spec.key == "citadel" else "pass"
    metrics = grid_metrics(spec.size)
    cell = metrics.cell
    half = metrics.half
    scale = metrics.scale
    tile_rad = max(2, round(3 * scale))
    icon_r = max(12, round(20 * scale))
    span = cell * spec.size

    s = pg.Surface((W, H))
    s.fill(BG)
    rng = random.Random(26 if terrain.seed is None else terrain.seed)

    # 左侧锻造石板面板外框
    panel_rect = pg.Rect(*MAP_PANEL)
    rect(s, PANEL, panel_rect, 12)
    rect(s, "#2c3445", panel_rect.inflate(-2, -2), 11, 1)
    rect(s, EDGE, panel_rect, 12, 1)

    light_points: list[tuple[int, int, int, str, int]] = []
    use_forge = sprites.forge_available()

    if biome == "pass" and metrics.x > MAP_SLOT_X:
        _bake_pass_fortress_margin(s, terrain, metrics, rng, light_points)
    else:
        # 余烬中庭集成锻造铁框与四角小型炉火盆
        frame_rect = pg.Rect(metrics.x - 4, metrics.y - 4, span + 8, span + 8)
        rect(s, "#10141c", frame_rect, 6)
        rect(s, EDGE, frame_rect, 6, 1)
        for rx, ry in (
            (panel_rect.left + 8, panel_rect.top + 8),
            (panel_rect.right - 8, panel_rect.top + 8),
            (panel_rect.left + 8, panel_rect.bottom - 8),
            (panel_rect.right - 8, panel_rect.bottom - 8),
        ):
            dot(s, "#6a748a", (rx, ry), 3)
            dot(s, "#1a1f2b", (rx, ry), 1)

    # 棋盘底板暗边
    rect(s, "#10141d", (metrics.x - 2, metrics.y - 2, span + 4, span + 4), 4)

    floor_tiles = (
        [t for i in range(4) if (t := sprites.tile(f"{biome}_floor_{i}")) is not None]
        if use_forge
        else []
    )
    path_tiles = (
        [t for i in range(2) if (t := sprites.tile(f"pass_path_{i}")) is not None]
        if (use_forge and biome == "pass")
        else []
    )
    vein_tiles = (
        [t for i in range(3) if (t := sprites.tile(f"citadel_vein_{i}")) is not None]
        if (use_forge and biome == "citadel")
        else []
    )
    corridors = _primary_corridors(terrain) if biome == "pass" else set()
    altar_tile = sprites.tile("citadel_altar") if (use_forge and biome == "citadel") else None
    core_floor_tile = sprites.tile("core_floor") if (use_forge and biome == "pass") else None

    zone_tile = pg.Surface((cell, cell), pg.SRCALPHA)
    if biome == "citadel":
        rect(zone_tile, (255, 179, 71, 18), (1, 1, cell - 2, cell - 2), tile_rad)
        rect(zone_tile, (255, 179, 71, 68), (0, 0, cell, cell), tile_rad, 1)
    else:
        rect(zone_tile, (92, 214, 192, 18), (1, 1, cell - 2, cell - 2), tile_rad)
        rect(zone_tile, (92, 214, 192, 64), (0, 0, cell, cell), tile_rad, 1)
    ln(
        zone_tile,
        (255, 179, 71, 40),
        (round(6 * scale), round(24 * scale)),
        (round(24 * scale), round(6 * scale)),
        1,
    )

    # 1. 地砖铺设（霜灰古隘：灰石 + 暖砂岩走廊；地脉赤庭：黑曜石 + 低透明赤脉）
    for gx in range(spec.size):
        for gy in range(spec.size):
            p = (gx, gy)
            a, b = center(p, metrics)
            left, top = a - half, b - half
            if p in corridors and path_tiles:
                if floor_tiles:
                    s.blit(_scale_pixel_surf(rng.choice(floor_tiles), scale), (left, top))
                path = _scale_pixel_surf(rng.choice(path_tiles), scale).copy()
                path.set_alpha(88 if floor_tiles else 255)
                s.blit(path, (left, top))
            elif floor_tiles:
                surf = rng.choice(floor_tiles)
                s.blit(_scale_pixel_surf(surf, scale), (left, top))
            else:
                pal = (
                    ["#363e4f", "#363e4f", "#3c4558", "#414b5f"]
                    if biome == "pass"
                    else ["#222732", "#262c39", "#2b3240"]
                )
                rect(s, rng.choice(pal), (left, top, cell - 1, cell - 1), tile_rad)

            if biome == "citadel" and vein_tiles and p not in terrain.rocks and p != spec.core:
                near_center = abs(gx - spec.core[0]) + abs(gy - spec.core[1]) <= 6
                if rng.random() < (0.28 if near_center else 0.12):
                    vein = _scale_pixel_surf(rng.choice(vein_tiles), scale).copy()
                    vein.set_alpha(130)
                    s.blit(vein, (left, top))

            if biome == "pass" and p in corridors:
                s.fill((8, 5, 1), (left, top, cell, cell), special_flags=pg.BLEND_RGB_ADD)
            if biome == "pass":
                s.fill((4, 10, 11), (left, top, cell, cell), special_flags=pg.BLEND_RGB_ADD)
            else:
                s.fill((14, 4, 4), (left, top, cell, cell), special_flags=pg.BLEND_RGB_ADD)
            # 轻量战术格缝，保证落塔格界一目了然又不喧宾夺主。
            seam = (43, 51, 66) if biome == "pass" else (32, 28, 40)
            ln(s, seam, (left, top + cell - 1), (left + cell - 1, top + cell - 1), 1)
            ln(s, seam, (left + cell - 1, top), (left + cell - 1, top + cell - 1), 1)

            if p in terrain.core_zone:
                s.blit(zone_tile, (left, top))

    # 2. 祭坛 / 炉心石台
    core_cx, core_cy = center(spec.core, metrics)
    if altar_tile is not None:
        altar_draw = _scale_pixel_surf(altar_tile, scale)
        s.blit(altar_draw, altar_draw.get_rect(center=(core_cx, core_cy)))
    elif core_floor_tile is not None:
        cf_draw = _scale_pixel_surf(core_floor_tile, scale)
        s.blit(cf_draw, cf_draw.get_rect(center=(core_cx, core_cy)))

    # 3. 4-bit 自动拼接岩崖（或矢量回退岩石）
    if use_forge and (
        sprites.tile(f"{biome}_wall_top") is not None or sprites.tile(f"{biome}_rock_0") is not None
    ):
        _bake_rock_autotile(s, terrain, metrics, biome, rng)
    else:
        for p in sorted(terrain.rocks, key=lambda q: (q[1], q[0])):
            rock(s, *center(p, metrics), rng, scale=scale)

    # 4. 坐标轴刻度
    _blit_axis_labels(s, metrics, spec, dark_plate=(biome == "pass"))

    # 5. 收集柔光点并一次性 1/4 分辨率烘焙
    for g in spec.gates:
        gx, gy = center(g, metrics)
        light_points.append((gx, gy, round(68 * scale), ORANGE, 62))
    light_points.append((core_cx, core_cy, round(86 * scale), TEAL, 66))
    _bake_lightmap(s, light_points)

    # 6. 静态传送门与炉心基座
    for i, g in enumerate(spec.gates):
        gx, gy = center(g, metrics)
        portal(s, gx, gy, i, direction=gate_direction(g, spec), r=icon_r)
    core(s, core_cx, core_cy, r=icon_r)
    return s


@lru_cache(32)
def _cached_damage_overlay(
    stage: int,
    biome: str,
    size: int,
    mx: int,
    my: int,
    cell: int,
    core_cell: Cell,
    gates_key: tuple[Cell, ...],
) -> pg.Surface:
    """按 4 档血量阶段缓存静态战损裂缝与暗熄火盆覆层（运行时 0 ms 合成）。"""
    overlay = pg.Surface((W, H), pg.SRCALPHA)
    if stage <= 0:
        return overlay
    rng = random.Random(hash((stage, biome, size, core_cell)) & 0xFFFFFFFF)
    metrics = GridMetrics(size=size, x=mx, y=my, cell=cell)
    core_x, core_y = center(core_cell, metrics)
    span = cell * size

    # 阶段 1–3 逐渐加深的炉心放射石缝
    crack_count = (0, 5, 10, 16)[stage]
    crack_alpha = (0, 105, 150, 195)[stage]
    for i in range(crack_count):
        ang = (i / crack_count) * math.tau + rng.uniform(-0.28, 0.28)
        seg_len = rng.uniform(22, 34 + stage * 18)
        px, py = float(core_x), float(core_y)
        for step in range(rng.randint(2, 4)):
            nx = px + math.cos(ang) * (seg_len / 3.0)
            ny = py + math.sin(ang) * (seg_len / 3.0)
            width = max(1, 3 - step if stage >= 2 else 1)
            ln(
                overlay,
                (10, 8, 12, crack_alpha),
                (round(px), round(py)),
                (round(nx), round(ny)),
                width,
            )
            if stage >= 2 and step == 0:
                ln(
                    overlay,
                    (232, 84, 95, 58 if stage == 2 else 96),
                    (round(px), round(py)),
                    (round(nx), round(ny)),
                    1,
                )
            ang += rng.uniform(-0.45, 0.45)
            px, py = nx, ny

    # 城门处焦痕烟迹
    if stage >= 2:
        soot_r = 26 if stage == 2 else 36
        soot_a = 42 if stage == 2 else 62
        for g in gates_key:
            gx, gy = center(g, metrics)
            overlay.blit(haze(soot_r, "#0d090e", soot_a), (gx - soot_r, gy - soot_r))

    # 严重破损时灰壁关隘四角火盆熄灭蒙灰
    if stage >= 3 and biome == "pass" and mx > MAP_SLOT_X:
        for cx, cy in (
            (mx - cell + 16, my - cell + 10),
            (mx + span + 16, my - cell + 10),
            (mx - cell + 16, my + span + 10),
            (mx + span + 16, my + span + 10),
        ):
            dot(overlay, (18, 18, 24, 185), (cx, cy), 14)
            dot(overlay, (46, 44, 52, 130), (cx, cy), 9)

    # 边缘危急红烬暗角（严控 α ≤ 64，不遮挡操作视界）
    rim_alpha = (0, 18, 36, 60)[stage]
    rim_col = (232, 84, 95, rim_alpha) if stage >= 2 else (14, 16, 24, rim_alpha)
    rect(overlay, rim_col, pg.Rect(*MAP_PANEL), 12, 8 if stage >= 2 else 5)
    if stage >= 2:
        rect(overlay, (16, 12, 18, 28 if stage == 2 else 46), pg.Rect(mx, my, span, span), 4, 4)
    return overlay


def background_damage_overlay(hp_ratio: float, terrain: MapLayout = CLASSIC_MAP) -> pg.Surface:
    """按 4 档城防血量（>0.7 / 0.4–0.7 / 0.15–0.4 / ≤0.15）返回缓存的静态战损覆层。"""
    ratio = max(0.0, min(1.0, float(hp_ratio)))
    if ratio > 0.70:
        stage = 0
    elif ratio > 0.40:
        stage = 1
    elif ratio > 0.15:
        stage = 2
    else:
        stage = 3
    spec = terrain.spec
    biome = "citadel" if spec.key == "citadel" else "pass"
    metrics = grid_metrics(spec.size)
    return _cached_damage_overlay(
        stage, biome, spec.size, metrics.x, metrics.y, metrics.cell, spec.core, spec.gates
    )
