"""统一画布与面板几何常量（1280×800，32px 整倍像素网格，供渲染与界面模块共用）。"""

import pygame as pg

# 逻辑画布尺寸（16:10，宽敞侧栏 + 零混杂像素缩放的 32px 格网）
CANVAS_W = 1280
CANVAS_H = 800

# 顶部紧凑 HUD 状态栏高度
TOPBAR_H = 64

# 左侧棋盘面板 (x, y, w, h)：右缘 732，底缘 770
MAP_PANEL = (16, 70, 716, 700)

# 棋盘坐标轴预留尺寸
AXIS_W = 24
AXIS_H = 20

# 棋盘槽位：严格 21 × 32 = 672（余烬中庭 21×21 零留白；灰壁关隘 16×16 四周留 80px 城垛护城河）
MAP_SLOT_X = 48
MAP_SLOT_Y = 90
MAP_SPAN = 672
CELL_SIZE = 32

# 右侧战术信息栏：右缘 1264（比旧版 432px 加宽 84px）
PANEL_X = 748
PANEL_Y = 70
PANEL_W = 516
PANEL_H = 700

# 底部精简图例/提示条起始 Y
BOTTOM_LEGEND_Y = 774


def board_panel_rect() -> pg.Rect:
    """返回左侧地图外框面板的矩形区域。"""
    return pg.Rect(*MAP_PANEL)


def side_panel_rect() -> pg.Rect:
    """返回右侧战术面板的矩形区域。"""
    return pg.Rect(PANEL_X, PANEL_Y, PANEL_W, PANEL_H)


def content_rect() -> pg.Rect:
    """返回主工作区（双栏合并范围）的矩形区域。"""
    return pg.Rect(MAP_PANEL[0], MAP_PANEL[1], PANEL_X + PANEL_W - MAP_PANEL[0], PANEL_H)


def map_slot_rect() -> pg.Rect:
    """返回固定 672×672 棋盘槽位的矩形区域。"""
    return pg.Rect(MAP_SLOT_X, MAP_SLOT_Y, MAP_SPAN, MAP_SPAN)


def bottom_legend_rect() -> pg.Rect:
    """返回底部图例条的矩形区域。"""
    return pg.Rect(
        MAP_PANEL[0],
        BOTTOM_LEGEND_Y,
        PANEL_X + PANEL_W - MAP_PANEL[0],
        CANVAS_H - BOTTOM_LEGEND_Y,
    )
