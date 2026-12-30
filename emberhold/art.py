"""地图与图标的绘制函数。坐标均基于 1200×808 的逻辑画布，窗口缩放由入口处理。"""

import math
import os
import random
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import pygame as pg

from .config import CLASSIC_SPEC, Cell, MapSpec, N
from .terrain import CLASSIC_MAP, MapLayout

# 防御建筑和敌军颜色的顺序分别对应配置表中的建筑编号与兵种编号。
BG = "#0c141e"
PANEL = "#141f2d"
EDGE = "#2a3d4d"
INK = "#edf5f6"
MUTED = "#99afc0"
TEAL = "#59e2c4"
CYAN = "#74caff"
GOLD = "#ffc677"
ORANGE = "#ff855c"
RED = "#ff707a"
VIOLET = "#b49bff"
COLORS = [TEAL, CYAN, GOLD, "#b3bfce"]
ENEMY = [ORANGE, RED, VIOLET]
HEAT_COLORS = ("#3b5368", TEAL, GOLD, ORANGE, "#ff5c72")
W, H = 1200, 808
# X、Y 是 16×16 经典地图左上角的像素偏移，S 是默认单格边长，地图槽固定为 640×640。
X, Y, S = 64, 106, 40
MAP_SPAN = S * N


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
        """相对 16×16 经典单格（40px）的等比缩放系数。"""
        return self.cell / S


@lru_cache(16)
def grid_metrics(size: int = N) -> GridMetrics:
    """将任意边长棋盘居中适配到 640×640 地图槽内，16×16 与既有坐标逐像素一致。"""
    cell = MAP_SPAN // size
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
    """按字号与字重缓存字体，依次尝试可显示中文的系统字体。"""
    win = Path(os.getenv("WINDIR", "C:/Windows")) / "Fonts"
    mac = Path("/System/Library/Fonts")
    candidates = (
        win / ("msyhbd.ttc" if bold else "msyh.ttc"),
        win / "simhei.ttf",
        win / "simsun.ttc",
        mac / "PingFang.ttc",
        mac / ("STHeiti Medium.ttc" if bold else "Hiragino Sans GB.ttc"),
        mac / "STHeiti Medium.ttc",
        mac / "Hiragino Sans GB.ttc",
    )
    for path in candidates:
        if path.exists():
            face = pg.font.Font(path, size)
            if path.parent == mac and bold and path.name != "STHeiti Medium.ttc":
                face.set_bold(True)
            return face
    return pg.font.SysFont("microsoftyahei,notosanscjk,wenquanyizenhei,pingfangsc", size, bold)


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


def txt(s, a, x, y, n=16, c=INK, b=False, anchor="left", maxw=None, ellipsis=False):
    """纵向居中绘制文字。超出可用宽度时可选省略号截断（ellipsis=True）或横向压缩。"""
    text = truncate_text(str(a), n, b, maxw) if (ellipsis and maxw) else str(a)
    m = label(text, n, c, b)
    if maxw and m.get_width() > maxw:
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
    """生成并缓存火力热力图单格贴图。level=0 为盲区提示，1–4 对应由低到高火力档位。"""
    size = cell_size - 1
    tile = pg.Surface((size, size), pg.SRCALPHA)
    rad = max(2, round(4 * cell_size / S))
    if level == 0:
        if show_blindspot:
            rect(tile, (255, 112, 122, 16), (0, 0, size, size), rad)
            p1 = round(9 * cell_size / S)
            p2 = round(29 * cell_size / S)
            p3 = round(16 * cell_size / S)
            p4 = round(32 * cell_size / S)
            ln(tile, (153, 175, 192, 42), (p1, p2), (p2, p1), 1)
            ln(tile, (153, 175, 192, 28), (p3, p4), (p4, p3), 1)
        return tile
    alphas = (0, 56, 76, 98, 126)
    borders = (0, 84, 110, 138, 170)
    rgb = pg.Color(HEAT_COLORS[level])[:3]
    rect(tile, (*rgb, alphas[level]), (0, 0, size, size), rad)
    rect(tile, (*rgb, borders[level]), (0, 0, size, size), rad, 1)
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
            ln(s, "#0c141e", p1, p2, width + 2)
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


def portal(s, x, y, n, *, direction: str = "right", r: int = 20):
    """绘制指向战场内侧的入口箭头，支持四面任意入口朝向与格长缩放。"""
    a, _ = art(s, x, y, r)
    a("#603932", *_orient(((-18, -17), (5, -17), (18, 0), (5, 17), (-18, 17)), direction))
    a("#361f28", *_orient(((-15, -14), (4, -14), (15, 0), (4, 14), (-15, 14)), direction))
    a(ORANGE, *_orient(((-16, -16), (-12, -16), (-12, 16), (-16, 16)), direction))
    a(
        ORANGE,
        *_orient(((-5, -10), (1, -10), (10, 0), (1, 10), (-5, 10), (4, 0)), direction),
    )
    a(
        "#ffca8c",
        *_orient(((-10, -6), (-6, -6), (-1, 0), (-6, 6), (-10, 6), (-5, 0)), direction),
    )


def core(s, x, y, r: int = 20, *, hp_ratio: float = 1.0, pulse: float = 0.0):
    """在炉心格绘制多面晶体与外侧护甲；低血量时平滑转入琥珀/猩红警戒色。"""
    a, o = art(s, x, y, r)
    ratio = max(0.0, min(1.0, float(hp_ratio)))
    if ratio <= 0.34:
        outer, mid, bright, hi = "#5c1b29", RED, "#ff9ea6", "#fff0f2"
        plate_hi, plate_lo = "#d96b76", "#8c2b3a"
    elif ratio <= 0.58:
        outer, mid, bright, hi = "#4f3418", GOLD, "#ffe4a8", "#fff8e3"
        plate_hi, plate_lo = "#d9a45b", "#8a5a26"
    else:
        outer, mid, bright, hi = "#164557", TEAL, "#b6fff0", "#ecfffa"
        plate_hi, plate_lo = "#67c4c6", "#2e8c94"

    if ratio <= 0.45:
        ring_r = max(10, round(r * (1.12 + 0.14 * math.sin(pulse * math.tau))))
        dot(s, mid, (round(x), round(y)), ring_r, 2)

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
):
    """四类建筑：深色高对比底座 + 鲜明炮塔剪影，支持可选瞄准朝向、后坐力与枪口闪光。"""
    a, o = art(s, x, y, r)
    c = COLORS[k]
    kick = -max(0.0, min(1.0, float(recoil))) * 4.2
    fl = max(0.0, min(1.0, float(flash)))

    # 公共重型底座 + 金属高光沿边
    a("#07101b", (-18, -6), (-8, -15), (8, -15), (18, -6), (18, 10), (8, 17), (-8, 17), (-18, 10))
    a("#466075", (-15, -5), (-6, -12), (7, -12), (15, -5), (15, 7), (6, 14), (-6, 14), (-15, 7))
    a("#6d8ba1", (-14, -5), (-6, -12), (7, -12), (14, -5), (6, -9), (-6, -9))
    a("#162735", (-13, -4), (0, -11), (13, -4), (13, 4), (0, 10), (-13, 4))

    if k == 3:
        for i in (-10, 0, 10):
            a("#556d7f", (i - 4, -8), (i + 4, -12), (i + 4, 8), (i - 4, 12))
            a("#cbe0e6", (i - 4, -8), (i + 4, -12), (i + 4, -7), (i - 4, -3))
            a("#f2b45a", (i - 4, 3), (i + 4, -1), (i + 4, 4), (i - 4, 8))
        return

    o(c, 0, 0, 10)
    o("#101d2d", 0, 0, 7)

    # 默认朝向保持经典 3/4 视角，若传入 aim_angle 则实时转向目标并附带后坐力。
    default_angles = {0: -2.45, 1: -2.35, 2: -2.2}
    ang = default_angles.get(k, -2.4) if aim_angle is None else float(aim_angle)

    if k == 0:
        # 机枪塔：紧凑双管连射炮管 + 青色能量芯
        for dy in (-4.2, 4.2):
            barrel = _rot_pts(((2, dy - 2), (18, dy - 1.6), (18, dy + 1.6), (2, dy + 2)), ang, kick)
            edge = _rot_pts(
                ((4, dy - 1.4), (17, dy - 1.1), (17, dy - 0.1), (4, dy - 0.2)), ang, kick
            )
            a(c, *barrel)
            a("#ccfff3", *edge)
        o(c, 0, 0, 5)
        o("#d9fff6", 0, 0, 3)
        if fl > 0.05:
            mx, my = _rot_pts(((20, 0),), ang, kick)[0]
            o("#fff3c4", mx, my, 4 + fl * 4)
    elif k == 1:
        # 狙击塔：超长电磁轨炮 + 冰蓝能量导管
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
        # 迫击炮：厚重金色仰角臼炮 + 炽热炮口核心
        tube = _rot_pts(((-7, -7), (12, -5.5), (12, 5.5), (-7, 7)), ang, kick * 0.85)
        trim = _rot_pts(((4, -6), (11, -5.2), (11, 5.2), (4, 6)), ang, kick * 0.85)
        a("#b86836", *tube)
        a(GOLD, *trim)
        mx, my = _rot_pts(((9, 0),), ang, kick * 0.85)[0]
        o(GOLD, mx, my, 7)
        o("#3d282b", mx, my, 5)
        o("#ff9357", mx, my, 3.2)
        o("#fff0ba", mx, my, 1.8 + fl * 2.5)


def enemy(s, x, y, k, r=15, *, hit_flash: float = 0.0, phase: float = 0.0):
    """用高对比剪影区分三类敌军（斥候镖形 / 重甲盾块 / 幽影双翼幻影），支持受击闪白。"""
    a, o = art(s, x, y, r)
    c = ENEMY[k]
    fl = max(0.0, min(1.0, float(hit_flash)))

    if k == 2:
        # 幽影专属冷紫灵能外光晕，让玩家一眼辨认穿障高速单位
        aura_r = max(10, round(r * (1.28 + 0.1 * math.sin(phase * math.tau))))
        glow(s, round(x), round(y), aura_r, VIOLET, 88 if fl < 0.1 else 160)

    o("#101521", 0, 2, 16)
    if k == 0:
        a("#a8432b", (-15, -14), (18, 0), (-15, 14), (-7, 0))
        a(c, (-13, -12), (16, 0), (-13, 12), (-6, 0))
        a("#ffe0a6", (-6, -5), (11, 0), (-6, 5), (-2, 0))
    elif k == 1:
        a("#5c1c30", (-16, -13), (8, -13), (17, -6), (17, 6), (8, 13), (-16, 13))
        a(c, (-14, -11), (7, -11), (15, -5), (15, 5), (7, 11), (-14, 11))
        a("#8b304c", (-10, -7), (6, -7), (11, 0), (6, 7), (-10, 7))
        a("#ffdcb4", (-3, -3), (17, -3), (17, 3), (-3, 3))
        a("#fff5e6", (2, -2), (15, -2), (15, 0), (2, 0))
    elif k == 2:
        # 幽影：尖锐双翼残影 + 亮紫核心眼，极具辨识度
        a("#4c2a78", (-19, -15), (4, -12), (18, 0), (4, 12), (-19, 15), (-9, 0))
        a(c, (-16, -12), (4, -9), (16, 0), (4, 9), (-16, 12), (-7, 0))
        a("#683e9e", (-12, -7), (9, 0), (-12, 7), (-5, 0))
        a("#f2e4ff", (0, -3), (13, 0), (0, 3), (3, 0))
        o("#ffffff", 5, 0, 3.2)

    if fl > 0.08:
        o("#fff9eb" if k != 2 else "#f5e6ff", 0, 0, 12 + fl * 4)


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


def rally_ring(s, x, y, phase: float, scale: float = 1.0):
    """绘制射程外集结等待光环与菱形旗标，提示该单位正在等待队友同步强冲。"""
    pulse = 1.0 + 0.18 * math.sin(phase * math.tau)
    rad = max(9, round(15 * scale * pulse))
    dot(s, CYAN, (x, y), rad, 2)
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


def pending_badge(s, x, y, scale: float = 1.0):
    """在仍有延迟增援待入场的入口旁绘制琥珀色提示徽章。"""
    dx = max(7, round(11 * scale))
    dy = max(7, round(11 * scale))
    rad = max(4, round(6 * scale))
    dot(s, "#121a26", (x + dx, y - dy), rad + 1)
    dot(s, GOLD, (x + dx, y - dy), rad, 2)
    dot(s, ORANGE, (x + dx, y - dy), max(2, rad - 3))


def background(terrain: MapLayout = CLASSIC_MAP):
    """生成静态地形、炉心护域与坐标轴。每次切换地图或地形时重建这张底图。"""
    spec = terrain.spec
    metrics = grid_metrics(spec.size)
    cell = metrics.cell
    half = metrics.half
    scale = metrics.scale
    tile_size = cell - 1
    tile_rad = max(2, round(4 * scale))
    icon_r = max(12, round(20 * scale))

    s = pg.Surface((W, H))
    s.fill(BG)
    # 地面纹理随机数与战斗逻辑隔离；经典地形沿用固定种子 26，随机地形跟随地形种子。
    rng = random.Random(26 if terrain.seed is None else terrain.seed)
    rect(s, PANEL, (24, 86, 700, 676), 16)
    rect(s, EDGE, (24, 86, 700, 676), 16, 1)
    span = cell * spec.size
    rect(s, "#0c161f", (metrics.x - 3, metrics.y - 3, span + 6, span + 6), 6)
    axis_size = 11 if spec.size <= 16 else 10
    for idx in range(spec.size):
        txt(
            s, idx, metrics.x + half + cell * idx, metrics.y - 11, axis_size, MUTED, False, "center"
        )
        txt(
            s,
            idx,
            metrics.x - 20,
            metrics.y + half + cell * idx,
            axis_size + 1,
            MUTED,
            False,
            "center",
        )

    zone_tile = pg.Surface((tile_size, tile_size), pg.SRCALPHA)
    rect(zone_tile, (89, 226, 196, 20), (0, 0, tile_size, tile_size), tile_rad)
    rect(zone_tile, (89, 226, 196, 66), (0, 0, tile_size, tile_size), tile_rad, 1)
    ln(
        zone_tile,
        (255, 198, 119, 44),
        (round(8 * scale), round(30 * scale)),
        (round(30 * scale), round(8 * scale)),
        1,
    )
    ln(
        zone_tile,
        (255, 198, 119, 32),
        (round(16 * scale), round(33 * scale)),
        (round(33 * scale), round(16 * scale)),
        1,
    )

    # 先铺地面和装饰，再绘制炉心护域、岩石、入口与炉心。动态单位由界面层每帧叠加。
    for x in range(spec.size):
        for y in range(spec.size):
            p = (x, y)
            a, b = center(p, metrics)
            left, top = a - half + 1, b - half + 1
            color = rng.choice(["#20343e", "#20343e", "#213641", "#223742", "#233945"])
            rect(s, color, (left, top, tile_size, tile_size), tile_rad)
            edge_pad = max(3, round(15 * scale))
            ln(s, "#2c424c", (a - edge_pad, top), (a + edge_pad, top))
            speck = max(6, round(15 * scale))
            for _ in range(5):
                i, j = a + rng.randrange(-speck, speck), b + rng.randrange(-speck, speck)
                ln(s, rng.choice(["#293f48", "#1a303b"]), (i, j), (i + rng.randrange(3), j))
            if rng.random() < 0.18:
                grass = max(5, round(12 * scale))
                i, j = a + rng.randrange(-grass, grass), b + rng.randrange(-grass, grass)
                for offset in [-3, 0, 3]:
                    ln(s, "#345251", (i, j), (i + offset, j - rng.randint(2, 6)))
            if p in terrain.core_zone:
                s.blit(zone_tile, (left, top))
            if p in terrain.rocks:
                rock(s, a, b, rng, scale=scale)
    for i, g in enumerate(spec.gates):
        x, y = center(g, metrics)
        glow(s, x, y, max(32, round(54 * scale)), ORANGE, 115)
        portal(s, x, y, i, direction=gate_direction(g, spec), r=icon_r)
    x, y = center(spec.core, metrics)
    glow(s, x, y, max(34, round(57 * scale)), TEAL, 130)
    core(s, x, y, r=icon_r)
    return s
