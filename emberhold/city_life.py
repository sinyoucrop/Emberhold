"""余烬要塞主菜单 · 城墙上的人间烟火（自包含只读叠加层，低开销）。

对外入口只有一个函数 :func:`draw_city`：

    draw_city(s, seconds, parallax=0.0)

调用时机：`title_screen.py` 绘制完要塞层之后、绘制菜单与文案之前。仅使用
`s.get_width() / s.get_height() / s.blit() / s.fill()` 四个接口，不依赖 game.py，
也不读写存档。所有像素素材与光晕均为模块级缓存，每帧只做少量整数 blit / fill。

叠加内容（均以 1280×800 为基准等比缩放，城墙足底精确对齐步道 y=611）：
- 城墙上微小巡兵交接岗：一人值守，接岗者自左侧入列，两人在岗旗前敬礼交班，
  下岗者向右离开，接岗者留任，周期无缝衔接。
- 像素推车：推车工推着载有木桶、木箱、麻袋的推车，在左侧安全步道来回运货。
- 带暖光的路灯：四盏铁艺灯柱，灯芯闪烁，配柔和暖色灯晕与地面光池。
- 灯窗闪烁：城堡立面新增 4 扇小灯窗，分 4 档明暗呼吸；6 处城墙拱窗透出暖光脉动。
- 偶尔铁匠火花：铁匠铺炉口每 6 秒喷发一次短暂火星，其余时间保持安静。
- 淡淡远景昼夜循环：只在落日与右侧天空的椭圆安全口袋（避开全部文案、菜单与
  建筑）叠加极轻的暮→夜→晨→昼渐变色雾，夜间在同一口袋点亮稀疏星点。

刻意不画飞鸟（title_screen 已有归鸦）；所有城墙物件均位于左侧非菜单区或最右缘
灯柱（x≥1239），不遮挡右侧菜单、左侧标题文案与建筑主体。
"""

from __future__ import annotations

import math
import random
from functools import lru_cache
from typing import NamedTuple

import pygame as pg

# 基准分辨率与整体循环（20s 交接岗、24s 推车、48s 昼夜、6s 火花均整除 240s）
_BASE_W = 1280.0
_BASE_H = 800.0
_LOOP_SECONDS = 240.0
_TAU = math.tau

# 城墙步道基准高度：title_screen 中墙顶亮线 y=610，步道石面 600..615，取 611 为足底
_WALL_GROUND_Y = 611.0
# 昼夜色雾的椭圆安全口袋（1280×800 基准）：左缘避开标题饰线、右缘避开菜单导轨
# x=800、底缘止于右侧塔尖 y≈444 之上，完整落在落日与中右天空内。
_SKY_CX = 672.0
_SKY_CY = 292.0
_SKY_RX = 112.0
_SKY_RY = 150.0
_SKY_RECT = (558.0, 140.0, 784.0, 444.0)  # 色雾画布覆盖的基准矩形 (x0, y0, x1, y1)

# 颜色
_OUTLINE = (23, 18, 29)
_SHADOW = (8, 10, 16)
_TUNIC = (58, 74, 104)
_TUNIC_HI = (92, 114, 152)
_CRIMSON = (176, 62, 56)
_CRIMSON_HI = (226, 96, 74)
_CRIMSON_DK = (118, 38, 44)
_GOLD = (242, 186, 100)
_GOLD_HI = (255, 228, 156)
_SKIN = (232, 180, 140)
_BOOT = (28, 23, 36)
_PANTS = (46, 52, 72)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _safe_number(value: object, default: float = 0.0) -> float:
    """把外部传入的时间/视差安全转为有限浮点数。"""
    try:
        out = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _osc(t: float, cycles: int, phase: float = 0.0) -> float:
    """以 240 秒为总循环的周期正弦，保证整幕在 t 与 t+240 时完全一致。"""
    return math.sin(_TAU * cycles * t / _LOOP_SECONDS + phase)


def _smooth(x: float) -> float:
    x = 0.0 if x < 0.0 else 1.0 if x > 1.0 else x
    return x * x * (3.0 - 2.0 * x)


def _lerp(a: float, b: float, u: float) -> float:
    return a + (b - a) * u


def _px_scale(sx: float, sy: float) -> int:
    return max(1, round(min(sx, sy)))


# ---------------------------------------------------------------------------
# 缓存光效（1/4 分辨率预焙后放大，柔化且省 CPU）
# ---------------------------------------------------------------------------


@lru_cache(maxsize=32)
def _glow(radius: int, rgb: tuple[int, int, int], alpha: int) -> pg.Surface:
    """圆形径向暖光，alpha 控制在 0..255，尺寸 (2r, 2r)。"""
    radius = max(2, radius)
    small_r = max(2, radius // 4)
    small = pg.Surface((small_r * 2, small_r * 2), pg.SRCALPHA)
    r, g, b = rgb
    for i in range(small_r, 0, -1):
        falloff = (1.0 - i / small_r) ** 1.85
        a = max(0, min(255, round(alpha * falloff)))
        if a > 0:
            pg.draw.circle(small, (r, g, b, a), (small_r, small_r), i)
    return pg.transform.smoothscale(small, (radius * 2, radius * 2))


@lru_cache(maxsize=4)
def _lamp_pool(ps: int) -> pg.Surface:
    """路灯在步道上的椭圆暖光池。"""
    small_w, small_h = 23, 6
    small = pg.Surface((small_w, small_h), pg.SRCALPHA)
    for yy in range(small_h):
        dy = (yy + 0.5 - small_h / 2.0) / (small_h / 2.0)
        for xx in range(small_w):
            dx = (xx + 0.5 - small_w / 2.0) / (small_w / 2.0)
            d = dx * dx + dy * dy
            if d < 1.0:
                a = round(58.0 * (1.0 - d) ** 1.35)
                if a > 0:
                    small.fill((255, 158, 88, a), (xx, yy, 1, 1))
    return pg.transform.smoothscale(small, (46 * ps, 11 * ps))


# ---------------------------------------------------------------------------
# 像素素材：巡兵、岗旗、路灯、推车、灯窗、交接星芒
# ---------------------------------------------------------------------------


@lru_cache(maxsize=32)
def _guard_sprite(ps: int, facing: int, frame: str) -> pg.Surface:
    """14×18 巡兵像素图（足底行=17，中心 x=7）。frame: idle/walk0/walk1/salute。"""
    surf = pg.Surface((14, 18), pg.SRCALPHA)
    # 足底阴影（留在第 17 行，保证不越过步道地面）
    surf.fill((*_SHADOW, 92), (3, 17, 8, 1))
    surf.fill((*_SHADOW, 42), (4, 16, 6, 1))

    # 双腿：walk0 右腿抬起，walk1 左腿抬起，idle 双脚落地
    if frame == "walk0":
        left_rows, right_rows = 3, 2
    elif frame == "walk1":
        left_rows, right_rows = 2, 3
    else:
        left_rows, right_rows = 3, 3
    for leg_x in (5, 8):
        rows = left_rows if leg_x == 5 else right_rows
        top = 17 - rows + 1  # 以第 17 行为足底向上取行数（靴占底行）
        if rows == 3:
            surf.fill(_PANTS, (leg_x, 14, 2, 2))
            surf.fill(_BOOT, (leg_x, 16, 2, 2))
        else:
            surf.fill(_PANTS, (leg_x, 14, 2, 1))
            surf.fill(_BOOT, (leg_x, 15, 2, 2))
        _ = top

    # 躯干：肩甲 + 锁子甲 + 猩红战袍 + 金扣腰带
    surf.fill(_TUNIC, (5, 10, 5, 4))
    surf.fill(_TUNIC_HI, (5, 10, 1, 3))
    surf.fill((100, 120, 156), (4, 10, 1, 2))
    surf.fill((100, 120, 156), (10, 10, 1, 2))
    surf.fill(_CRIMSON, (7, 11, 1, 3))
    surf.fill((196, 78, 64), (7, 11, 1, 1))
    surf.fill(_GOLD, (5, 12, 5, 1))
    surf.fill(_GOLD_HI, (7, 12, 1, 1))

    # 头部：钢盔金缨 + 面部 + 猩红围巾
    surf.fill((92, 108, 140), (6, 5, 3, 1))
    surf.fill((126, 144, 178), (5, 6, 5, 2))
    surf.fill((174, 190, 218), (6, 6, 3, 1))
    surf.fill(_GOLD, (7, 4, 1, 1))
    surf.fill(_SKIN, (6, 8, 3, 1))
    surf.fill((198, 144, 114), (6, 9, 3, 1))
    surf.fill((36, 26, 36), (8, 8, 1, 1))
    surf.fill(_CRIMSON_DK, (5, 9, 5, 1))
    surf.fill(_TUNIC, (7, 9, 1, 1))

    # 长矛（右侧）：木杆 + 钢尖
    surf.fill((106, 82, 56), (11, 3, 1, 15))
    surf.fill((74, 56, 40), (11, 3, 1, 1))
    surf.fill((222, 232, 246), (11, 1, 1, 1))
    surf.fill((168, 182, 206), (11, 2, 1, 1))
    surf.fill((170, 134, 86), (10, 4, 3, 1))

    # 持矛手 / 敬礼臂
    if frame == "salute":
        surf.fill(_TUNIC_HI, (9, 8, 1, 2))
        surf.fill(_TUNIC_HI, (10, 7, 1, 1))
        surf.fill(_SKIN, (10, 6, 1, 1))
    else:
        surf.fill(_TUNIC_HI, (10, 10, 1, 1))
        surf.fill(_SKIN, (10, 11, 1, 1))

    if facing < 0:
        surf = pg.transform.flip(surf, True, False)
    if ps > 1:
        surf = pg.transform.scale(surf, (14 * ps, 18 * ps))
    return surf


@lru_cache(maxsize=8)
def _post_sprite(ps: int, raised: bool) -> pg.Surface:
    """12×26 岗旗（足底行=25，旗杆 x=4）；交接时旗帜微降并亮起金饰。"""
    surf = pg.Surface((12, 26), pg.SRCALPHA)
    surf.fill((*_SHADOW, 86), (2, 25, 7, 1))
    surf.fill((*_SHADOW, 40), (3, 24, 5, 1))
    # 石铁基座
    surf.fill((74, 82, 104), (4, 22, 1, 1))
    surf.fill((40, 44, 60), (3, 23, 3, 3))
    surf.fill((86, 96, 120), (3, 23, 1, 2))
    # 旗杆与金顶
    surf.fill((108, 82, 54), (4, 3, 1, 20))
    surf.fill((156, 120, 80), (4, 4, 1, 8))
    surf.fill(_GOLD_HI, (4, 1, 1, 1))
    surf.fill(_GOLD, (4, 2, 1, 1))
    # 三角岗旗
    top = 4 if raised else 5
    hi = _CRIMSON_HI if raised else _GOLD_HI
    mid = _CRIMSON if raised else (214, 86, 66)
    for k, (length, col) in enumerate(((5, hi), (4, mid), (3, mid), (2, _CRIMSON_DK))):
        surf.fill(col, (5, top + k, length, 1))
    surf.fill(_GOLD_HI if not raised else _GOLD, (7, top + 1, 1, 1))
    if ps > 1:
        surf = pg.transform.scale(surf, (12 * ps, 26 * ps))
    return surf


@lru_cache(maxsize=8)
def _glint_sprite(ps: int) -> pg.Surface:
    """交接时的 9×9 十字星芒（中心 (4,4)）。"""
    surf = pg.Surface((9, 9), pg.SRCALPHA)
    surf.fill((*_GOLD, 210), (4, 1, 1, 7))
    surf.fill((*_GOLD, 210), (1, 4, 7, 1))
    surf.fill((*_GOLD_HI, 235), (4, 3, 1, 3))
    surf.fill((*_GOLD_HI, 235), (3, 4, 3, 1))
    surf.fill((255, 252, 232, 255), (4, 4, 1, 1))
    surf.fill((*_GOLD, 110), (2, 2, 1, 1))
    surf.fill((*_GOLD, 110), (6, 2, 1, 1))
    surf.fill((*_GOLD, 110), (2, 6, 1, 1))
    surf.fill((*_GOLD, 110), (6, 6, 1, 1))
    if ps > 1:
        surf = pg.transform.scale(surf, (9 * ps, 9 * ps))
    return surf


@lru_cache(maxsize=24)
def _lamp_sprite(ps: int, arm: int, level: int) -> pg.Surface:
    """26×36 铁艺路灯（足底行=35，灯柱中心 x=13，灯臂朝 arm 方向）。level 0暗/1中/2亮。"""
    surf = pg.Surface((26, 36), pg.SRCALPHA)
    # 足底椭圆投影
    surf.fill((*_SHADOW, 96), (5, 35, 16, 1))
    surf.fill((*_SHADOW, 44), (7, 34, 12, 1))
    # 基座与石墩
    surf.fill((40, 44, 60), (9, 33, 9, 3))
    surf.fill((88, 98, 124), (10, 33, 2, 2))
    surf.fill((58, 64, 84), (10, 31, 7, 2))
    surf.fill((30, 34, 46), (11, 30, 5, 1))
    # 灯柱与铜箍
    surf.fill((38, 44, 58), (12, 12, 2, 19))
    surf.fill((74, 84, 108), (13, 13, 1, 16))
    surf.fill((150, 118, 68), (11, 28, 4, 1))
    surf.fill((214, 170, 100), (11, 28, 1, 1))
    surf.fill((150, 118, 68), (11, 19, 4, 1))
    # 柱顶金饰
    surf.fill(_GOLD_HI, (12, 7, 1, 1))
    surf.fill(_GOLD, (12, 8, 2, 2))
    # 横臂与卷草
    surf.fill((38, 44, 58), (13, 10, 7, 1))
    surf.fill((86, 96, 122), (14, 9, 5, 1))
    surf.fill((52, 58, 76), (16, 11, 1, 1))
    # 吊链与灯帽
    surf.fill((138, 110, 68), (19, 11, 1, 1))
    surf.fill((38, 44, 58), (18, 12, 5, 1))
    surf.fill((74, 84, 108), (17, 13, 1, 2))
    surf.fill((74, 84, 108), (22, 13, 1, 2))
    # 灯罩与暖色灯芯（3 档明暗）
    glass_edge = ((196, 108, 54), (222, 132, 62), (240, 152, 72))[level]
    glass_mid = ((232, 150, 72), (250, 178, 90), (255, 194, 104))[level]
    glass_hi = ((250, 196, 112), (255, 220, 146), (255, 230, 164))[level]
    glass_core = ((255, 220, 148), (255, 240, 190), (255, 250, 226))[level]
    surf.fill(glass_edge, (19, 14, 3, 6))
    surf.fill(glass_mid, (19, 15, 3, 4))
    surf.fill(glass_hi, (20, 14, 1, 5))
    surf.fill(glass_core, (20, 16, 1, 2))
    if level == 2:
        surf.fill(glass_core, (20, 15, 1, 1))
        surf.fill(glass_hi, (19, 14, 1, 1))
    # 灯罩底座与垂饰
    surf.fill((38, 44, 58), (18, 20, 5, 1))
    surf.fill(_GOLD, (20, 21, 1, 1))
    if arm < 0:
        surf = pg.transform.flip(surf, True, False)
    if ps > 1:
        surf = pg.transform.scale(surf, (26 * ps, 36 * ps))
    return surf


def _wheel_pixels(surf: pg.Surface, cx: int, cy: int, frame: int) -> None:
    """在推车画布上画一个 5×5 木辐铁轮，两帧交替表现转动。"""
    rim = (38, 32, 44)
    rim_hi = (96, 84, 110)
    wood = (196, 138, 82)
    # 5×5 圆形轮缘
    surf.fill(rim, (cx - 1, cy - 2, 3, 1))
    surf.fill(rim, (cx - 1, cy + 2, 3, 1))
    surf.fill(rim, (cx - 2, cy - 1, 5, 3))
    surf.fill(rim_hi, (cx - 1, cy - 2, 2, 1))
    surf.fill(rim_hi, (cx - 2, cy - 1, 1, 2))
    # 辐条
    if frame == 0:
        surf.fill(wood, (cx - 1, cy, 1, 1))
        surf.fill(wood, (cx + 1, cy, 1, 1))
        surf.fill(wood, (cx, cy - 1, 1, 1))
        surf.fill(wood, (cx, cy + 1, 1, 1))
    else:
        surf.fill(wood, (cx - 1, cy - 1, 1, 1))
        surf.fill(wood, (cx + 1, cy - 1, 1, 1))
        surf.fill(wood, (cx - 1, cy + 1, 1, 1))
        surf.fill(wood, (cx + 1, cy + 1, 1, 1))
    # 轮毂
    surf.fill((250, 206, 120), (cx, cy, 1, 1))


@lru_cache(maxsize=32)
def _cart_sprite(ps: int, facing: int, wheel_frame: int, walk_frame: int) -> pg.Surface:
    """36×20 推车工+货车（足底行=19，锚点中心 x=18），朝右则工人在左推车。"""
    surf = pg.Surface((36, 20), pg.SRCALPHA)
    # 地面投影（留在第 19 行）
    surf.fill((*_SHADOW, 72), (3, 19, 31, 1))
    surf.fill((*_SHADOW, 36), (7, 18, 24, 1))
    # 车轮
    _wheel_pixels(surf, 19, 17, wheel_frame)
    _wheel_pixels(surf, 28, 17, wheel_frame)
    # 车把
    surf.fill((128, 84, 52), (12, 12, 4, 1))
    # 车斗
    surf.fill((134, 84, 50), (15, 10, 18, 5))
    surf.fill((188, 126, 74), (15, 10, 18, 1))
    surf.fill((82, 50, 34), (15, 14, 18, 1))
    for seam_x in (20, 25, 30):
        surf.fill((102, 62, 40), (seam_x, 11, 1, 3))
    # 车角铁包边
    surf.fill((64, 58, 76), (15, 10, 1, 5))
    surf.fill((64, 58, 76), (32, 10, 1, 5))
    surf.fill((128, 124, 150), (15, 10, 1, 1))
    # 货物：木桶 + 木箱 + 麻袋（顶行 6，总高约 14px）
    surf.fill((204, 148, 90), (16, 6, 5, 1))
    surf.fill((158, 102, 60), (16, 7, 5, 3))
    surf.fill((222, 178, 106), (16, 7, 5, 1))
    surf.fill((222, 178, 106), (16, 9, 5, 1))
    surf.fill((176, 124, 76), (21, 6, 6, 4))
    surf.fill((208, 158, 100), (21, 6, 6, 1))
    surf.fill((108, 70, 42), (21, 7, 1, 3))
    surf.fill((108, 70, 42), (26, 7, 1, 3))
    surf.fill((112, 74, 44), (23, 8, 1, 1))
    surf.fill((112, 74, 44), (24, 7, 1, 1))
    surf.fill((214, 178, 116), (28, 6, 3, 1))
    surf.fill((198, 158, 98), (27, 7, 5, 3))
    surf.fill((230, 198, 136), (28, 7, 1, 2))
    surf.fill((150, 110, 70), (29, 6, 1, 1))
    # 推车工（左侧，面朝右）
    if walk_frame == 0:
        back_rows, front_rows = 2, 3
    elif walk_frame == 1:
        back_rows, front_rows = 3, 2
    else:
        back_rows, front_rows = 3, 3
    for leg_x, rows in ((6, back_rows), (9, front_rows)):
        if rows == 3:
            surf.fill(_PANTS, (leg_x, 16, 2, 2))
            surf.fill(_BOOT, (leg_x, 18, 2, 2))
        else:
            surf.fill(_PANTS, (leg_x, 16, 2, 1))
            surf.fill(_BOOT, (leg_x, 17, 2, 2))
    # 皮围裙与衣身
    surf.fill((133, 84, 58), (6, 11, 5, 5))
    surf.fill((170, 112, 76), (6, 11, 1, 4))
    surf.fill((86, 62, 52), (6, 14, 5, 1))
    surf.fill(_GOLD_HI, (8, 14, 1, 1))
    # 头与软帽
    surf.fill((132, 88, 54), (7, 8, 3, 2))
    surf.fill((92, 62, 40), (6, 9, 2, 2))
    surf.fill(_SKIN, (8, 9, 2, 2))
    surf.fill((36, 26, 36), (9, 9, 1, 1))
    surf.fill((154, 62, 54), (6, 10, 5, 1))
    # 前伸推车的手臂
    surf.fill((170, 112, 76), (11, 11, 1, 2))
    surf.fill(_SKIN, (12, 12, 1, 1))

    if facing < 0:
        surf = pg.transform.flip(surf, True, False)
    if ps > 1:
        surf = pg.transform.scale(surf, (36 * ps, 20 * ps))
    return surf


@lru_cache(maxsize=64)
def _window_sprite(w: int, h: int, level: int, ps: int) -> pg.Surface:
    """w×h 小灯窗（含 1px 暗框与窗台），level 0 熄 / 1 暗红 / 2 暖亮 / 3 亮闪。"""
    surf = pg.Surface((w, h), pg.SRCALPHA)
    frame = (46, 38, 56)
    surf.fill(frame, (0, 0, w, h))
    surf.fill((88, 76, 98), (0, 0, w, 1))
    surf.fill((116, 100, 124), (0, h - 1, w, 1))
    gw, gh = max(1, w - 2), max(1, h - 2)
    if level <= 0:
        surf.fill((26, 30, 48), (1, 1, gw, gh))
        surf.fill((124, 72, 54), (1, max(1, h - 3), gw, 1))
    elif level == 1:
        surf.fill((98, 58, 46), (1, 1, gw, gh))
        surf.fill((158, 88, 50), (1, 1, gw, max(1, gh - 2)))
    elif level == 2:
        surf.fill((206, 114, 56), (1, 1, gw, gh))
        surf.fill((255, 184, 92), (1, 1, gw, max(1, gh - 2)))
        surf.fill((255, 226, 152), (1, 2, gw, max(1, gh - 4)))
    else:
        surf.fill((255, 198, 106), (1, 1, gw, gh))
        surf.fill((255, 246, 210), (1, 1, gw, max(1, gh - 2)))
        if gw >= 2:
            surf.fill((255, 255, 240), (1, 2, 1, max(1, gh - 3)))
    if ps > 1:
        surf = pg.transform.scale(surf, (w * ps, h * ps))
    return surf


# ---------------------------------------------------------------------------
# 场景数据与纯逻辑（可单测，不依赖 pygame Surface）
# ---------------------------------------------------------------------------

# 四盏路灯：(x, 灯臂方向 ±1)
_LAMPS: tuple[tuple[float, int], ...] = ((20.0, 1), (282.0, 1), (678.0, -1), (1264.0, -1))
_LAMP_GLOW_ALPHA = (52, 64, 76)

# 交接岗（步道安全段 327..543 之间；入列 340，交接 420/444，下岗 532，岗旗 432）
_GUARD_PERIOD = 20.0
_GUARD_IN_END = 4.8
_GUARD_SALUTE_END = 8.4
_GUARD_LEAVE_END = 13.2
_GUARD_ENTRY_X = 340.0
_GUARD_HANDOVER_X = 420.0
_GUARD_POST_X = 444.0
_GUARD_EXIT_X = 532.0
_POST_X = 432.0

# 推车（左侧安全段 132..240；车身朝右占 cx-13..cx+14，朝左对称）
_CART_PERIOD = 24.0
_CART_DRIVE = 9.0
_CART_LEFT_X = 146.0
_CART_RIGHT_X = 222.0

# 灯窗安全候选位（城堡立面现有墙面上，1280×800 基准坐标，不压菜单与文案）
_WINDOWS: tuple[tuple[int, int, int, int], ...] = (
    (128, 482, 4, 7),
    (182, 464, 4, 8),
    (215, 464, 4, 8),
    (264, 512, 3, 6),
)
_WINDOW_HALO_ALPHA = (0, 0, 26, 42)

# 城墙拱窗暖光（title_screen 墙面拱券中心 x=90+104k，y=677）
_ARCH_XS: tuple[int, ...] = tuple(90 + 104 * i for i in range(6))
_ARCH_Y = 677.0
_ARCH_HALO_ALPHA = (0, 14, 26)

# 铁匠火花：炉口 (388, 545)，6 秒一次、每次约 0.95 秒
_SPARK_PERIOD = 6.0
_SPARK_BURST = 0.95
_SPARK_OFFSET = 1.35
_SPARK_ORIGIN = (388.0, 545.0)
_SPARK_VELS: tuple[tuple[float, float, float], ...] = (
    (-26.0, 96.0, 0.00),
    (14.0, 118.0, 0.03),
    (-8.0, 104.0, 0.06),
    (30.0, 86.0, 0.09),
    (-34.0, 82.0, 0.12),
    (6.0, 122.0, 0.15),
    (24.0, 100.0, 0.18),
    (-18.0, 112.0, 0.21),
    (34.0, 90.0, 0.24),
    (-4.0, 106.0, 0.27),
    (-22.0, 88.0, 0.30),
    (18.0, 114.0, 0.33),
)
_SPARK_COLORS = ((255, 246, 196), (255, 209, 102), (255, 143, 63), (194, 76, 48))

# 昼夜循环（48 秒）：(相位, 色雾 RGB, 峰值 alpha)；12 档量化缓存
_DAYNIGHT_PERIOD = 48.0
_DAYNIGHT_STEPS = 12
_DAYNIGHT_KEYS: tuple[tuple[float, tuple[int, int, int], float], ...] = (
    (0.00, (255, 140, 92), 26.0),
    (0.25, (28, 40, 104), 62.0),
    (0.50, (255, 172, 118), 46.0),
    (0.75, (255, 224, 170), 30.0),
    (1.00, (255, 140, 92), 26.0),
)
_STAR_COLORS = ((200, 210, 238), (169, 181, 218), (239, 226, 198))


class _Guard(NamedTuple):
    x: float
    facing: int
    frame: str
    duty: str


def _guard_states(t: float) -> tuple[_Guard, ...]:
    """巡兵交接岗的纯逻辑：t→当前所有在岗/走动巡兵（1~2 人）。"""
    u = t % _GUARD_PERIOD
    out: list[_Guard] = []
    # 接岗者：左侧入列 → 交接敬礼 → 上前接班 → 面向左侧值守
    if u < _GUARD_IN_END:
        frac = u / _GUARD_IN_END
        x = _lerp(_GUARD_ENTRY_X, _GUARD_HANDOVER_X, frac)
        out.append(_Guard(x, 1, "walk0" if int(u / 0.23) % 2 == 0 else "walk1", "approach"))
    elif u < _GUARD_SALUTE_END:
        out.append(_Guard(_GUARD_HANDOVER_X, 1, "salute", "handover"))
    elif u < _GUARD_LEAVE_END:
        local = u - _GUARD_SALUTE_END
        span = _GUARD_LEAVE_END - _GUARD_SALUTE_END
        if local < span * 0.5:
            x = _lerp(_GUARD_HANDOVER_X, _GUARD_POST_X, local / (span * 0.5))
            out.append(
                _Guard(x, 1, "walk0" if int(local / 0.23) % 2 == 0 else "walk1", "take_post")
            )
        else:
            out.append(_Guard(_GUARD_POST_X, -1, "idle", "duty"))
    else:
        out.append(_Guard(_GUARD_POST_X, -1, "idle", "duty"))

    # 下岗者：在岗 → 交接敬礼 → 向右离开
    if u < _GUARD_SALUTE_END:
        frame = "salute" if u >= _GUARD_IN_END else "idle"
        duty = "handover" if u >= _GUARD_IN_END else "duty"
        out.append(_Guard(_GUARD_POST_X, -1, frame, duty))
    elif u < _GUARD_LEAVE_END:
        local = u - _GUARD_SALUTE_END
        span = _GUARD_LEAVE_END - _GUARD_SALUTE_END
        x = _lerp(_GUARD_POST_X, _GUARD_EXIT_X, local / span)
        out.append(_Guard(x, 1, "walk0" if int(local / 0.23) % 2 == 0 else "walk1", "leave"))
    return tuple(out)


def _handover_glint_visible(t: float) -> bool:
    """交接敬礼期间，岗旗上方间歇闪出星芒。"""
    u = t % _GUARD_PERIOD
    if not (_GUARD_IN_END <= u < _GUARD_SALUTE_END):
        return False
    return ((u - _GUARD_IN_END) % 0.72) < 0.34


class _Cart(NamedTuple):
    x: float
    facing: int
    wheel_frame: int
    walk_frame: int
    moving: bool


def _cart_state(t: float) -> _Cart:
    """推车往返的纯逻辑：右行 9s → 右端歇 3s → 左行 9s → 左端歇 3s。"""
    u = t % _CART_PERIOD
    if u < _CART_DRIVE:
        prog = u / _CART_DRIVE
        x = _lerp(_CART_LEFT_X, _CART_RIGHT_X, prog)
        return _Cart(x, 1, int(u / 0.18) % 2, int(u / 0.21) % 2, True)
    if u < _CART_PERIOD * 0.5:
        return _Cart(_CART_RIGHT_X, 1, 0, 2, False)
    u2 = u - _CART_PERIOD * 0.5
    if u2 < _CART_DRIVE:
        prog = u2 / _CART_DRIVE
        x = _lerp(_CART_RIGHT_X, _CART_LEFT_X, prog)
        return _Cart(x, -1, int(u2 / 0.18) % 2, int(u2 / 0.21) % 2, True)
    return _Cart(_CART_LEFT_X, -1, 0, 2, False)


def _lamp_state(t: float, idx: int) -> tuple[int, int]:
    """第 idx 盏路灯：(灯臂方向, 亮度档 0..2)，暖光轻微呼吸闪烁。"""
    arm = _LAMPS[idx][1]
    v = 0.52 + 0.34 * _osc(t, 37, idx * 1.9) + 0.22 * _osc(t, 91, idx * 0.7 + 0.4)
    if v < 0.30:
        return arm, 0
    if v < 0.72:
        return arm, 1
    return arm, 2


def _window_levels(t: float) -> tuple[int, ...]:
    """4 扇小灯窗的亮度档（0 熄 / 1 暗红 / 2 暖亮 / 3 亮闪）。"""
    out: list[int] = []
    for i in range(len(_WINDOWS)):
        v = 0.60 + 0.36 * _osc(t, 58, i * 2.1) + 0.22 * _osc(t, 173, i * 1.3 + 0.5)
        if v < 0.16:
            out.append(0)
        elif v < 0.44:
            out.append(1)
        elif v < 0.86:
            out.append(2)
        else:
            out.append(3)
    return tuple(out)


def _arch_levels(t: float) -> tuple[int, ...]:
    """6 处城墙拱窗的暖光档位（0 静 / 1 微亮 / 2 明亮）。"""
    out: list[int] = []
    for i in range(len(_ARCH_XS)):
        v = 0.52 + 0.34 * _osc(t, 72, i * 1.9) + 0.26 * _osc(t, 181, i * 0.7)
        if v > 0.82:
            out.append(2)
        elif v > 0.42:
            out.append(1)
        else:
            out.append(0)
    return tuple(out)


class _Spark(NamedTuple):
    x: float
    y: float
    size: int
    color: tuple[int, int, int]


def _spark_particles(t: float) -> tuple[_Spark, ...]:
    """铁匠铺炉口偶尔喷出的火星（多数时间为空）。"""
    u = (t + _SPARK_OFFSET) % _SPARK_PERIOD
    if u >= _SPARK_BURST:
        return ()
    out: list[_Spark] = []
    ox, oy = _SPARK_ORIGIN
    for i, (vx, vy, delay) in enumerate(_SPARK_VELS):
        life = 0.50 + (i % 3) * 0.05
        age = u - delay
        if age < 0.0 or age > life:
            continue
        k = age / life
        x = ox + vx * age
        y = oy - vy * age + 60.0 * age * age
        color = _SPARK_COLORS[0 if k < 0.22 else 1 if k < 0.5 else 2 if k < 0.78 else 3]
        size = 2 if k < 0.5 else 1
        out.append(_Spark(x, y, size, color))
    return tuple(out)


def _daynight_phase(t: float) -> float:
    return (t % _DAYNIGHT_PERIOD) / _DAYNIGHT_PERIOD


def _daynight_tint(phase: float) -> tuple[tuple[int, int, int], float]:
    """相位 → (色雾 RGB, 峰值 alpha)，在暮/夜/晨/昼关键帧间线性插值。"""
    p = phase % 1.0
    keys = _DAYNIGHT_KEYS
    for i in range(len(keys) - 1):
        p0, c0, a0 = keys[i]
        p1, c1, a1 = keys[i + 1]
        if p0 <= p <= p1:
            u = (p - p0) / max(1e-9, p1 - p0)
            rgb = (
                round(c0[0] + (c1[0] - c0[0]) * u),
                round(c0[1] + (c1[1] - c0[1]) * u),
                round(c0[2] + (c1[2] - c0[2]) * u),
            )
            return rgb, a0 + (a1 - a0) * u
    return keys[-1][1], keys[-1][2]


def _night_strength(phase: float) -> float:
    """夜色权重：0.25 夜最深为 1，约 0.08 与 0.42 之外为 0。"""
    p = phase % 1.0
    d = abs(((p - 0.25 + 0.5) % 1.0) - 0.5)
    return _smooth(1.0 - d / 0.17)


def _sky_mask_factor(xn: float, yn: float) -> float:
    """落日天空口袋的椭圆柔边遮罩（归一化坐标），中心为 1、边缘平滑归零。

    1280×800 基准：中心 (672, 292)、半轴 (112, 150)，覆盖 x∈[560, 784]、
    y∈[142, 442]。左缘避开标题与黄铜饰线（y=198 处左缘 x≈588 > 575），
    右缘在菜单导轨 x=800 之前归零，底缘止于右侧塔尖 y≈444 之上。
    """
    if xn < _SKY_RECT[0] / _BASE_W or xn > _SKY_RECT[2] / _BASE_W:
        return 0.0
    if yn < _SKY_RECT[1] / _BASE_H or yn > _SKY_RECT[3] / _BASE_H:
        return 0.0
    dx = (xn * _BASE_W - _SKY_CX) / _SKY_RX
    dy = (yn * _BASE_H - _SKY_CY) / _SKY_RY
    d = math.sqrt(dx * dx + dy * dy)
    if d >= 1.0:
        return 0.0
    return (1.0 - d) ** 1.6


@lru_cache(maxsize=16)
def _sky_overlay(w: int, h: int, phase_idx: int) -> pg.Surface:
    """预焙 1/3 分辨率 RGBA 昼夜色雾（12 档相位，画布仅约 226×304 基准像素）。"""
    sx = w / _BASE_W
    sy = h / _BASE_H
    x0, y0, x1, y1 = _SKY_RECT
    ow = max(1, round((x1 - x0) * sx))
    oh = max(1, round((y1 - y0) * sy))
    qw = max(1, min(ow, round((x1 - x0) * sx / 3.0)))
    qh = max(1, min(oh, round((y1 - y0) * sy / 3.0)))
    rgb, alpha = _daynight_tint(phase_idx / _DAYNIGHT_STEPS)
    r, g, b = rgb
    buf = bytearray(qw * qh * 4)
    pos = 0
    for qy in range(qh):
        yb = y0 + (qy + 0.5) / qh * (y1 - y0)
        yn = yb / _BASE_H
        for qx in range(qw):
            xb = x0 + (qx + 0.5) / qw * (x1 - x0)
            a = round(alpha * _sky_mask_factor(xb / _BASE_W, yn))
            buf[pos] = r
            buf[pos + 1] = g
            buf[pos + 2] = b
            buf[pos + 3] = a
            pos += 4
    small = pg.image.frombytes(bytes(buf), (qw, qh), "RGBA")
    if (qw, qh) == (ow, oh):
        return small
    return pg.transform.smoothscale(small, (ow, oh))


def _make_star_pool() -> tuple[tuple[int, int, int, float, int, tuple[int, int, int]], ...]:
    """固定种子在落日天空口袋内生成 12 颗远景星点（避开太阳圆盘）。"""
    rng = random.Random(20261231)
    pool: list[tuple[int, int, int, float, int, tuple[int, int, int]]] = []
    attempts = 0
    sun_x, sun_y, sun_r = 642.0, 322.0, 86.0
    while len(pool) < 12 and attempts < 1200:
        attempts += 1
        x = rng.randrange(575, 779)
        y = rng.randrange(150, 357)
        if _sky_mask_factor(x / _BASE_W, y / _BASE_H) < 0.30:
            continue
        if math.hypot(x - sun_x, y - sun_y) < sun_r + 2.0:
            continue
        if any(abs(x - px) < 16 and abs(y - py) < 9 for px, py, *_ in pool):
            continue
        size = 2 if rng.random() < 0.22 else 1
        phase = rng.uniform(0.0, 6.0)
        cycles = rng.randrange(5, 17)
        color = _STAR_COLORS[rng.randrange(len(_STAR_COLORS))]
        pool.append((x, y, size, phase, cycles, color))
    return tuple(pool)


_STAR_POOL = _make_star_pool()


# ---------------------------------------------------------------------------
# 绘制
# ---------------------------------------------------------------------------


def _draw_sky(s: pg.Surface, w: int, h: int, t: float, parallax: float) -> None:
    """淡淡远景昼夜循环：一张柔和椭圆色雾 + 夜间稀疏星点。"""
    phase = _daynight_phase(t)
    idx = int(phase * _DAYNIGHT_STEPS + 0.5) % _DAYNIGHT_STEPS
    sx = w / _BASE_W
    sy = h / _BASE_H
    s.blit(
        _sky_overlay(w, h, idx),
        (round(_SKY_RECT[0] * sx), round(_SKY_RECT[1] * sy)),
    )

    night = _night_strength(phase)
    if night <= 0.12:
        return
    ps = _px_scale(sx, sy)
    star_dx = -round(parallax * 0.1)
    threshold = 0.62 - 0.85 * night
    for x, y, size, phase0, cycles, color in _STAR_POOL:
        if _osc(t, cycles, phase0) <= threshold:
            continue
        px = max(0, min(w - size * ps, round(x * sx) + star_dx))
        py = round(y * sy)
        s.fill(color, (px, py, size * ps, size * ps))


def _draw_wall_face_lights(s: pg.Surface, t: float, dx: int, ps: int) -> None:
    """城墙拱窗暖光呼吸（仅 6 处左侧拱窗，低 alpha 不喧宾夺主）。"""
    for i, arch_x in enumerate(_ARCH_XS):
        level = _arch_levels(t)[i]
        if level <= 0:
            continue
        radius = 18 * ps
        halo = _glow(radius, (255, 150, 74), _ARCH_HALO_ALPHA[level])
        s.blit(halo, (arch_x + dx - radius, round(_ARCH_Y) - radius))


def _draw_windows(s: pg.Surface, sx: float, sy: float, t: float, dx: int, ps: int) -> None:
    """城堡立面的 4 扇小灯窗：暗→暖亮→亮闪呼吸，亮时带极小暖晕。"""
    levels = _window_levels(t)
    for (x, y, w, h), level in zip(_WINDOWS, levels):
        wxp = round(x * sx) + dx
        wyp = round(y * sy)
        if level >= 2:
            radius = 11 * ps
            halo = _glow(radius, (255, 166, 92), _WINDOW_HALO_ALPHA[level])
            s.blit(
                halo,
                (wxp + (w * ps) // 2 - radius, wyp + (h * ps) // 2 - radius),
            )
        s.blit(_window_sprite(w, h, level, ps), (wxp, wyp))


def _draw_lamps(s: pg.Surface, ground_y: int, t: float, dx: int, ps: int) -> None:
    """四盏带暖光的路灯：地面光池 → 灯晕 → 铁艺灯柱。"""
    pool = _lamp_pool(ps)
    for i, (lamp_x, _arm) in enumerate(_LAMPS):
        arm, level = _lamp_state(t, i)
        lx = round(lamp_x) + dx
        s.blit(pool, (lx - 23 * ps, ground_y - 4 * ps))
        lantern_cx = lx + 7 * arm * ps
        lantern_cy = ground_y - 19 * ps
        radius = 20 * ps
        glow = _glow(radius, (255, 168, 96), _LAMP_GLOW_ALPHA[level])
        s.blit(glow, (lantern_cx - radius, lantern_cy - radius))
        # 放大后的像素素材底行 = (基准高度 * ps - 1)，据此让足底精确落在 ground_y
        s.blit(_lamp_sprite(ps, arm, level), (lx - 13 * ps, ground_y - (36 * ps - 1)))


def _draw_guards(s: pg.Surface, ground_y: int, t: float, dx: int, ps: int) -> None:
    """岗旗 + 巡兵交接岗（入列、敬礼交班、下岗、接班）。"""
    u = t % _GUARD_PERIOD
    in_handover = _GUARD_IN_END <= u < _GUARD_SALUTE_END
    post_left = round(_POST_X) + dx - 4 * ps
    s.blit(_post_sprite(ps, not in_handover), (post_left, ground_y - (26 * ps - 1)))
    for guard in _guard_states(t):
        gx = round(guard.x) + dx
        s.blit(
            _guard_sprite(ps, guard.facing, guard.frame),
            (gx - 7 * ps, ground_y - (18 * ps - 1)),
        )
    if _handover_glint_visible(t):
        glint = _glint_sprite(ps)
        s.blit(
            glint,
            (round(_POST_X) + dx - 4 * ps, ground_y - 27 * ps - 4 * ps),
        )


def _draw_cart(s: pg.Surface, ground_y: int, t: float, dx: int, ps: int) -> None:
    """左侧步道上的像素推车（推车工 + 木桶/木箱/麻袋）。"""
    cart = _cart_state(t)
    s.blit(
        _cart_sprite(ps, cart.facing, cart.wheel_frame, cart.walk_frame),
        (round(cart.x) + dx - 18 * ps, ground_y - (20 * ps - 1)),
    )


def _draw_sparks(s: pg.Surface, sx: float, sy: float, t: float, dx: int, ps: int) -> None:
    """铁匠铺炉口偶尔喷出的火星与极短炉口亮光。"""
    sparks = _spark_particles(t)
    if not sparks:
        return
    ox = round(_SPARK_ORIGIN[0] * sx) + dx
    oy = round(_SPARK_ORIGIN[1] * sy)
    radius = 15 * ps
    s.blit(_glow(radius, (255, 152, 72), 40), (ox - radius, oy - 4 * ps - radius))
    for spark in sparks:
        size = spark.size * ps
        s.fill(
            spark.color,
            (
                round(spark.x * sx) + dx,
                round(spark.y * sy),
                size,
                size,
            ),
        )


def draw_city(s: object, seconds: float, parallax: float = 0.0) -> None:
    """在 title_screen 的要塞层之上、菜单与文案之前叠加城墙烟火气。

    参数
    ----
    s:
        pygame.Surface（或实现 get_width/get_height/blit/fill 的假对象）。
    seconds:
        主菜单累计秒数（TitleScreen._elapsed），驱动所有动画。
    parallax:
        与要塞层相同的水平视差像素（TitleScreen._parallax_x），城墙物件随之平移。
    """
    if s is None:
        return
    try:
        w = int(s.get_width())  # type: ignore[attr-defined]
        h = int(s.get_height())  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return
    if w <= 0 or h <= 0:
        return
    # 所有动画均以 240 秒为总循环，先取模既保证逐帧衔接也避免大数值精度漂移
    t = round(_safe_number(seconds) % _LOOP_SECONDS, 4)
    px = _safe_number(parallax)
    sx = w / _BASE_W
    sy = h / _BASE_H
    ps = _px_scale(sx, sy)
    dx = -round(px)
    ground_y = round(_WALL_GROUND_Y * sy)

    # 1) 远景昼夜色雾与夜间星点（仅天空安全区）
    _draw_sky(s, w, h, t, px)
    # 2) 城墙立面暖光：拱窗呼吸 + 城堡灯窗闪烁
    _draw_wall_face_lights(s, t, dx, ps)
    _draw_windows(s, sx, sy, t, dx, ps)
    # 3) 步道上的路灯、交接岗、推车与炉口火花（足底统一对齐 ground_y）
    _draw_lamps(s, ground_y, t, dx, ps)
    _draw_sparks(s, sx, sy, t, dx, ps)
    _draw_guards(s, ground_y, t, dx, ps)
    _draw_cart(s, ground_y, t, dx, ps)
