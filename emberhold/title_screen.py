"""PvZ 极简触感风格主菜单视图（1200×808 逻辑画布，基于 Kenney CC0 皮肤与图标）。"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import pygame as pg

from .art import (
    BG,
    CYAN,
    EDGE,
    GOLD,
    INK,
    MUTED,
    ORANGE,
    TEAL,
    H,
    W,
    dot,
    emblem,
    enemy,
    glow,
    ln,
    poly,
    rect,
    tower,
    txt,
)
from .config import CLASSIC_SPEC, HP, get_map_spec
from .ui_skin import TYPO, draw_badge, draw_button, draw_panel

TITLE_VERSION = "v2.1"


@dataclass(frozen=True)
class _MenuSpec:
    """主菜单动作项元数据。"""

    action: str
    title: str
    icon: str
    tooltip: str
    style: str = "normal"


_MENU_ORDER: tuple[_MenuSpec, ...] = (
    _MenuSpec("continue", "继续游戏", "retry", "读取最近存档继续征战", style="gold"),
    _MenuSpec("new_game", "开始游戏", "play", "选择地图、难度与 AI 开启新局", style="main"),
    _MenuSpec("tutorial", "教程", "tutorial", "6 步实战引导 · 手把手过第 1 波"),
    _MenuSpec("almanac", "图鉴", "book", "防御塔与敌军动态特性图鉴 [G]"),
    _MenuSpec("sandbox", "沙盒", "sandbox", "攻防沙盒 · 三档 AI 横向对决"),
    _MenuSpec("archive", "战报", "archive", "本地战报回放与种子挑战 [F2]"),
    _MenuSpec("career", "生涯", "career", "生涯战绩统计与成就徽章"),
    _MenuSpec("settings", "设置", "settings", "系统设置 · 音量 / 倍速 / 画面"),
    _MenuSpec("quit", "退出游戏", "quit", "退出余烬要塞", style="danger"),
)

_SHORT_MAP_NAMES: dict[str, str] = {
    CLASSIC_SPEC.key: "灰壁",
    "citadel": "中庭",
}


def _pick_continue_save(saves: Sequence[Any]) -> Any | None:
    """从存档摘要列表中选出最适合继续游戏的有效存档（忽略空位与损坏文件）。"""
    valid = [
        item
        for item in saves
        if getattr(item, "exists", False) and not getattr(item, "corrupted", False)
    ]
    if not valid:
        return None
    return max(
        valid,
        key=lambda item: (
            str(getattr(item, "saved_at", "") or ""),
            1 if getattr(item, "slot", "") == "autosave" else 0,
        ),
    )


def _format_save_subtitle(summary: Any) -> str:
    """将有效存档摘要压缩为紧凑 PvZ 芯片副标题，例如：灰壁 · W3 · 24HP。"""
    map_key = str(getattr(summary, "map_key", "pass") or "pass")
    short_name = _SHORT_MAP_NAMES.get(map_key)
    if short_name is None:
        try:
            short_name = get_map_spec(map_key).name
        except ValueError:
            short_name = map_key
    wave = max(1, int(getattr(summary, "wave", 1) or 1))
    hp = max(0, int(getattr(summary, "hp", HP)))
    return f"{short_name} · W{wave} · {hp}HP"


class TitleScreen:
    """全画布 1200×808 开始菜单：左侧动态战术沙盘，右侧极简立体按钮与图标栏。"""

    def __init__(
        self,
        *,
        settings: Any | None = None,
        saves: Sequence[Any] = (),
        on_action: Callable[[str], None] | None = None,
        version: str = TITLE_VERSION,
    ):
        self.s = pg.Surface((W, H))
        self.mouse: tuple[int, int] = (-1, -1)
        self._last_mouse: tuple[int, int] = (-1, -1)
        self.buttons: list[tuple[pg.Rect, str]] = []
        self.pending = False
        self.on_action = on_action
        self.version = version
        self.last_action: str | None = None
        self._elapsed = 0.0
        self.settings = settings
        self.saves: tuple[Any, ...] = tuple(saves)
        self.continue_save: Any | None = _pick_continue_save(self.saves)
        self.selected_index = 0 if self.continue_save is not None else 1

    def refresh(
        self,
        *,
        settings: Any | None = None,
        saves: Sequence[Any] | None = None,
    ) -> None:
        """更新设置与存档摘要并校正当前键盘聚焦项。"""
        if settings is not None:
            self.settings = settings
        if saves is not None:
            self.saves = tuple(saves)
            self.continue_save = _pick_continue_save(self.saves)
        if not self._is_enabled(self.selected_index):
            self.selected_index = self._first_enabled_index()

    @property
    def can_continue(self) -> bool:
        """是否存在至少一个未损坏的有效存档。"""
        return self.continue_save is not None

    @property
    def recommend_tutorial(self) -> bool:
        """首次体验未看过教程时柔和显示推荐角标，绝不强制弹窗。"""
        if self.settings is None:
            return True
        return not bool(getattr(self.settings, "tutorial_seen", False))

    @property
    def selected_action(self) -> str:
        """返回当前键盘选中的菜单动作标识。"""
        return _MENU_ORDER[self.selected_index].action

    def _is_enabled(self, index: int) -> bool:
        if not (0 <= index < len(_MENU_ORDER)):
            return False
        if _MENU_ORDER[index].action == "continue":
            return self.can_continue
        return True

    def _first_enabled_index(self) -> int:
        for idx in range(len(_MENU_ORDER)):
            if self._is_enabled(idx):
                return idx
        return 1

    def _move_selection(self, delta: int) -> None:
        total = len(_MENU_ORDER)
        idx = self.selected_index
        for _ in range(total):
            idx = (idx + delta) % total
            if self._is_enabled(idx):
                self.selected_index = idx
                return

    def _emit(self, action: str) -> None:
        if action == "continue" and not self.can_continue:
            return
        self.last_action = action
        if self.on_action is not None:
            self.on_action(action)

    def update(self, dt: float) -> None:
        """推进战盘流光、单位行进与余烬呼吸动画。"""
        self._elapsed += max(0.0, float(dt))

    def click(self, button: int) -> None:
        """仅响应左键点击命中有效菜单按钮；右键不执行破坏性操作。"""
        if button != 1:
            return
        if not self.buttons:
            self.draw()
        for area, action in self.buttons:
            if area.collidepoint(self.mouse):
                for idx, spec in enumerate(_MENU_ORDER):
                    if spec.action == action:
                        self.selected_index = idx
                        break
                self._emit(action)
                return

    def key(self, k: int) -> None:
        """支持上下方向键与回车导航；Esc 不执行退出或破坏性操作。"""
        if k in (pg.K_UP, pg.K_w, pg.K_LEFT):
            self._move_selection(-1)
        elif k in (pg.K_DOWN, pg.K_s, pg.K_RIGHT):
            self._move_selection(1)
        elif k in (pg.K_RETURN, pg.K_KP_ENTER, pg.K_SPACE):
            if self._is_enabled(self.selected_index):
                self._emit(self.selected_action)
        elif k == pg.K_F2:
            self._emit("archive")
        elif k == pg.K_g:
            self._emit("almanac")
        elif k == pg.K_ESCAPE:
            return

    def _draw_backdrop(self) -> None:
        """绘制深色战术网格与氛围余烬辉光。"""
        s = self.s
        s.fill(BG)
        pulse = 0.5 + 0.5 * math.sin(self._elapsed * 1.8)

        for gx in range(28, W, 44):
            ln(s, "#121f2d", (gx, 0), (gx, H), 1)
        for gy in range(28, H, 44):
            ln(s, "#121f2d", (0, gy), (W, gy), 1)
        for gx in range(28, 660, 88):
            for gy in range(28, H, 88):
                dot(s, "#1f3548", (gx, gy), 2)

        glow(s, 172, 180, 175, ORANGE, int(56 + 18 * pulse))
        glow(s, 240, 215, 130, GOLD, int(36 + 12 * pulse))
        glow(s, 540, 505, 175, TEAL, int(54 + 18 * (1 - pulse)))

    def _lerp_path(self, pts: list[tuple[int, int]], t: float) -> tuple[int, int]:
        """沿折线按归一化进度 [0, 1) 插值像素位置，用于左侧动态沙盘。"""
        frac = t % 1.0
        segs = len(pts) - 1
        scaled = frac * segs
        idx = min(segs - 1, int(scaled))
        local = scaled - idx
        ax, ay = pts[idx]
        bx, by = pts[idx + 1]
        return (round(ax + (bx - ax) * local), round(ay + (by - ay) * local))

    def _draw_left_showcase(self) -> None:
        """绘制左上主徽章、极简标题、版本徽标与动态迷你战术沙盘。"""
        s = self.s
        pulse = 0.5 + 0.5 * math.sin(self._elapsed * 2.1)

        # 主徽标 + 标题（无冗余口号与长段文案）
        emblem(s, 132, 172, 68)
        badge = pg.Rect(228, 108, 64, 24)
        rect(s, "#142c35", badge, 12)
        rect(s, TEAL, badge, 12, 1)
        txt(s, self.version, *badge.center, 13, TEAL, True, "center")

        txt(s, "余烬要塞", 224, 172, 56, INK, True)
        txt(s, "E  M  B  E  R  H  O  L  D", 228, 224, 16, GOLD, True)

        # 左侧主视觉：动态战术沙盘微缩景观
        diorama = pg.Rect(58, 276, 580, 444)
        draw_panel(s, diorama, style="panel", accent=TEAL, radius=18)

        inner = pg.Rect(78, 298, 540, 400)
        rect(s, "#0e1925", inner, 12)
        rect(s, "#1f3447", inner, 12, 1)

        # 迷你地形格网
        step = 45
        for gx in range(inner.x + step, inner.right, step):
            ln(s, "#162636", (gx, inner.y + 8), (gx, inner.bottom - 8), 1)
        for gy in range(inner.y + step, inner.bottom, step):
            ln(s, "#162636", (inner.x + 8, gy), (inner.right - 8, gy), 1)

        # 射程光圈衬底
        for cx, cy, rad, col in (
            (282, 412, 74, CYAN),
            (376, 562, 62, GOLD),
            (464, 434, 54, TEAL),
        ):
            ring = pg.Surface((rad * 2 + 4, rad * 2 + 4), pg.SRCALPHA)
            pg.draw.circle(ring, (*pg.Color(col)[:3], 24), (rad + 2, rad + 2), rad)
            pg.draw.circle(ring, (*pg.Color(col)[:3], 72), (rad + 2, rad + 2), rad, 1)
            s.blit(ring, (cx - rad - 2, cy - rad - 2))

        # 三门汇聚炉心的双战术路线
        route_north = [(118, 368), (222, 368), (318, 446), (446, 446), (558, 500)]
        route_mid = [(118, 500), (236, 500), (318, 446), (446, 446), (558, 500)]
        route_south = [(118, 626), (254, 626), (344, 540), (464, 540), (558, 500)]

        pg.draw.lines(s, "#243b49", False, route_north, 6)
        pg.draw.lines(s, CYAN, False, route_north, 2)
        pg.draw.lines(s, "#213643", False, route_mid, 5)
        pg.draw.lines(s, "#528aa3", False, route_mid, 2)
        pg.draw.lines(s, "#432826", False, route_south, 6)
        pg.draw.lines(s, ORANGE, False, route_south, 2)

        # 左侧三座传送门箭头
        for py in (368, 500, 626):
            glow(s, 114, py, 26, ORANGE, 85)
            poly(s, ORANGE, [(126, py), (104, py - 12), (104, py + 12)])
            poly(s, "#ffca8c", [(118, py), (106, py - 6), (106, py + 6)])

        # 装饰防塔与路障
        tower(s, 282, 412, 1, 22)
        tower(s, 376, 562, 2, 22)
        tower(s, 464, 434, 0, 20)
        tower(s, 294, 536, 3, 18)

        # 沿路径移动的动态敌军小队
        t_base = self._elapsed * 0.14
        enemy(s, *self._lerp_path(route_north, t_base + 0.18), 0, 14)
        enemy(s, *self._lerp_path(route_south, t_base + 0.42), 1, 15)
        enemy(s, *self._lerp_path(route_south, t_base + 0.72), 2, 14)

        # 狙击激光弹道闪烁
        if pulse > 0.55:
            target_pt = self._lerp_path(route_north, t_base + 0.18)
            ln(s, CYAN, (282, 412), target_pt, 2)
            dot(s, "#e1fbff", target_pt, 4)

        # 右侧发光炉心
        glow(s, 558, 500, 56, TEAL, int(105 + 32 * pulse))
        dot(s, "#133a47", (558, 500), 26)
        dot(s, TEAL, (558, 500), 18, 2)
        poly(s, "#b6fff0", [(558, 483), (570, 500), (558, 517), (546, 500)])
        poly(s, TEAL, [(558, 489), (566, 500), (558, 511), (550, 500)])

    def _draw_menu(self) -> None:
        """绘制右侧极简立体按钮面板：统一聚焦态，无遮挡悬停提示与文案冲突。"""
        s = self.s
        self.buttons = []

        panel_rect = pg.Rect(682, 86, 462, 634)
        draw_panel(s, panel_rect, style="modal", accent=GOLD, radius=18)

        # 规划右侧全部按钮热区（无存档时「开始游戏」直接置顶为唯一主 CTA）
        layout: list[tuple[int, pg.Rect]] = []
        if self.can_continue:
            cont_rect = pg.Rect(714, 124, 398, 78)
            new_rect = pg.Rect(714, 216, 398, 68)
            layout.append((0, cont_rect))
            layout.append((1, new_rect))
            div1_y = 304
            row1_y = 324
            row2_y = 412
            div2_y = 502
            bottom_y = 526
        else:
            new_rect = pg.Rect(714, 124, 398, 84)
            layout.append((1, new_rect))
            div1_y = 264
            row1_y = 286
            row2_y = 376
            div2_y = 470
            bottom_y = 496

        row1_specs = (
            (2, pg.Rect(714, row1_y, 191, 70)),
            (3, pg.Rect(921, row1_y, 191, 70)),
        )
        row2_specs = (
            (4, pg.Rect(714, row2_y, 124, 66)),
            (5, pg.Rect(851, row2_y, 124, 66)),
            (6, pg.Rect(988, row2_y, 124, 66)),
        )
        bottom_specs = (
            (7, pg.Rect(714, bottom_y, 191, 62), "normal"),
            (8, pg.Rect(921, bottom_y, 191, 62), "danger"),
        )
        layout.extend(row1_specs)
        layout.extend(row2_specs)
        layout.extend((idx, box) for idx, box, _ in bottom_specs)

        # 鼠标移动命中按钮时同步唯一聚焦索引，避免悬停与键盘选中双高亮打架。
        if self.mouse != self._last_mouse:
            self._last_mouse = self.mouse
            for idx, box in layout:
                if box.collidepoint(self.mouse) and self._is_enabled(idx):
                    self.selected_index = idx
                    break

        # 顶部 Hero CTA 区
        if self.can_continue:
            cont_active = self.selected_index == 0
            self.buttons.append((cont_rect, "continue"))
            draw_button(
                s,
                cont_rect,
                "继续游戏",
                style="gold",
                hover=cont_active,
                selected=cont_active,
                icon="retry",
                icon_size=24,
                font_size=20,
                subtitle=_format_save_subtitle(self.continue_save),
            )
            new_active = self.selected_index == 1
            self.buttons.append((new_rect, "new_game"))
            draw_button(
                s,
                new_rect,
                "开始游戏",
                style="main",
                hover=new_active,
                selected=new_active,
                icon="play",
                icon_size=24,
                font_size=20,
            )
        else:
            new_active = self.selected_index == 1
            self.buttons.append((new_rect, "new_game"))
            draw_button(
                s,
                new_rect,
                "开始游戏",
                style="main",
                hover=new_active,
                selected=new_active,
                icon="play",
                icon_size=26,
                font_size=22,
            )
            draw_badge(
                s,
                913,
                232,
                "暂无进度",
                color=MUTED,
                bg="#142230",
                font_size=TYPO["caption"] - 1,
                height=24,
                align="center",
            )

        ln(s, EDGE, (720, div1_y), (1106, div1_y))

        # 中段第 1 排（2 列等宽）：教程 + 图鉴
        for idx, box in row1_specs:
            spec = _MENU_ORDER[idx]
            active = self.selected_index == idx
            self.buttons.append((box, spec.action))
            badge: str | None = None
            badge_col = GOLD
            if spec.action == "tutorial" and self.recommend_tutorial:
                badge = "推荐"
                badge_col = GOLD
            elif spec.action == "almanac":
                badge = "G"
                badge_col = TEAL
            draw_button(
                s,
                box,
                spec.title,
                style="normal",
                hover=active,
                selected=active,
                icon=spec.icon,
                icon_size=22,
                font_size=TYPO["h2"],
                badge=badge,
                badge_color=badge_col,
                align="left" if badge else "center",
            )

        # 中段第 2 排（3 列均分 398px）：沙盒 / 战报 / 生涯
        for idx, box in row2_specs:
            spec = _MENU_ORDER[idx]
            active = self.selected_index == idx
            self.buttons.append((box, spec.action))
            draw_button(
                s,
                box,
                spec.title,
                style="normal",
                hover=active,
                selected=active,
                icon=spec.icon,
                icon_size=20,
                font_size=TYPO["body"],
            )

        ln(s, EDGE, (720, div2_y), (1106, div2_y))

        # 底栏（与第一排两列等宽）：设置 / 退出游戏
        for idx, box, style in bottom_specs:
            spec = _MENU_ORDER[idx]
            active = self.selected_index == idx
            self.buttons.append((box, spec.action))
            draw_button(
                s,
                box,
                spec.title,
                style=style,
                hover=active,
                selected=active,
                icon=spec.icon,
                icon_size=20,
                font_size=TYPO["body"] + 1,
            )

        # 底部唯一说明条：始终与当前聚焦项完全一致，无浮动 Tooltip 遮挡打架。
        focused = _MENU_ORDER[self.selected_index]
        footer_bar = pg.Rect(714, 636, 398, 42)
        rect(s, "#101b27", footer_bar, 10)
        rect(s, EDGE, footer_bar, 10, 1)
        txt(
            s,
            focused.tooltip,
            *footer_bar.center,
            TYPO["caption"],
            INK,
            False,
            "center",
            374,
            ellipsis=True,
        )

    def draw(self) -> pg.Surface:
        """合成整张 1200×808 主菜单画面并返回 Surface。"""
        self._draw_backdrop()
        self._draw_left_showcase()
        self._draw_menu()
        return self.s
