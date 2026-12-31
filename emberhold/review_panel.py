"""战后布防复盘。只接受选格、浏览和独立重算，不接受建造或重试。"""

from typing import TYPE_CHECKING

import pygame as pg

from .agent import describe, gates
from .art import CYAN, EDGE, GOLD, INK, ORANGE, RED, TEAL, center, ln, rect, txt
from .config import TOWERS, Cell
from .defense_review import DefenseReview, Outcome, Removal
from .ui_skin import TYPO, draw_badge, draw_card, draw_icon, draw_panel

if TYPE_CHECKING:
    from .game import Game

try:
    from .layout import BOTTOM_LEGEND_Y, MAP_PANEL, PANEL_H, PANEL_W, PANEL_X, PANEL_Y
except ImportError:
    MAP_PANEL = (16, 70, 716, 700)
    PANEL_X, PANEL_Y, PANEL_W, PANEL_H = 748, 70, 516, 700
    BOTTOM_LEGEND_Y = 774

PAGE_SIZE = 4
_SEC = "#b4bdcc"
_ROW_EVEN = "#212734"
_ROW_ODD = "#1a1f29"

_TOP_PANEL_H = PANEL_H - 78  # 622 -> y=70..692
_FOOTER_Y = PANEL_Y + PANEL_H - 66  # 704 -> y=704..770，底边齐平地图框
_INNER_X = PANEL_X + 18
_INNER_W = PANEL_W - 36
_INNER_RIGHT = _INNER_X + _INNER_W
_PANEL_CX = PANEL_X + PANEL_W // 2
_MAP_LEFT = MAP_PANEL[0] + 14
_MAP_RIGHT = MAP_PANEL[0] + MAP_PANEL[2] - 12
_LEGEND_Y = BOTTOM_LEGEND_Y + 12


class ReviewPanel:
    """按原指令下的损血差排序，重算后仍保留原排位，便于对照。"""

    def __init__(self, game: "Game"):
        self.fade_start = None
        self.review = DefenseReview(game.history, game.index, game.terrain)
        self.selected = 0
        self.alternate = False
        self.pending: Cell | None = None

    @property
    def choice(self) -> Removal | None:
        return self.review.rows[self.selected] if self.review.rows else None

    @property
    def alternative(self) -> Outcome | None:
        return self.review.cached(self.choice.cell) if self.choice else None

    def advance(self) -> None:
        """只在明确请求后跑一次完整规划，绘制、悬停和翻页均不搜索。"""
        if self.pending is not None:
            cell = self.pending
            self.pending = None
            self.fade_start = None
            self.review.replan(cell)
            self.alternate = True

    def select(self, index: int) -> None:
        if self.review.rows:
            self.selected = index % len(self.review.rows)
            self.pending = None
            self.alternate = False

    def pick(self, cell: Cell) -> None:
        for index, item in enumerate(self.review.rows):
            if item.cell == cell:
                self.select(index)
                return

    def action(self, key: str) -> None:
        if key == "back":
            self.select(self.selected - 1)
        elif key == "forward":
            self.select(self.selected + 1)
        elif key.startswith("row:"):
            self.select(int(key.split(":")[1]))
        elif key == "replan" and self.choice:
            if self.alternative:
                self.alternate = not self.alternate
            else:
                self.pending = self.choice.cell

    def key(self, key: int) -> None:
        if key in (pg.K_LEFT, pg.K_UP):
            self.action("back")
        elif key in (pg.K_RIGHT, pg.K_DOWN):
            self.action("forward")
        elif key == pg.K_TAB:
            self.action("replan")

    def wheel(self, delta: int) -> None:
        """响应鼠标滚轮切换逐座移除实验对象。"""
        if self.review.rows:
            self.action("back" if delta > 0 else "forward")

    def draw(self, game: "Game") -> None:
        game.buttons = []
        s = game.s
        draw_panel(s, (PANEL_X, PANEL_Y, PANEL_W, _TOP_PANEL_H), style="panel", accent=GOLD)
        hy = PANEL_Y + 32
        draw_icon(s, "advisor", _INNER_X + 10, hy, 20, GOLD)
        txt(s, "布防复盘", _INNER_X + 30, hy, TYPO["h1"] - 3, INK, True)
        draw_badge(
            s,
            _INNER_RIGHT,
            hy - 11,
            f"第 {game.w + 1} 波 · {self.review.modifier.name}",
            color=GOLD,
            font_size=TYPO["caption"] - 1,
            height=22,
            align="right",
        )
        game.btn(
            PANEL_X,
            _FOOTER_Y,
            PANEL_W,
            66,
            "返回战报",
            "close",
            "main",
            TYPO["h2"],
            icon="arrow_left",
            badge="Esc",
        )
        if not self.choice:
            txt(s, "本波没有建筑可供移除", _PANEL_CX, 344, TYPO["h2"] + 1, GOLD, True, "center")
            txt(
                s, "可以回到战报查看进攻路线。", _PANEL_CX, 392, TYPO["body"], _SEC, False, "center"
            )
            return
        self._draw_map(game, self.choice)
        self._list(game)
        self._compare(game, self.choice)

    def _draw_map(self, game: "Game", row: Removal) -> None:
        """标出实验对象，按当前对照条件绘制实战或重算路线。"""
        m = game.metrics
        box = pg.Rect(0, 0, m.cell - 1, m.cell - 1)
        box.center = center(row.cell, m)
        alternative = self.alternative
        if self.alternate and alternative:
            from .art import dashed_route, tower

            if self.fade_start is None:
                self.fade_start = game._anim_phase
            fade = (
                0 if game.deck.reduced else max(0, 1 - (game._anim_phase - self.fade_start) / 0.7)
            )
            if fade:
                layer = pg.Surface(game.s.get_size(), pg.SRCALPHA)
                tower(layer, *box.center, row.kind, 20)
                if row.kind != 3:
                    rad = game.current_modifier.effective_radius(TOWERS[row.kind].radius) * m.cell
                    pg.draw.polygon(
                        layer,
                        ORANGE,
                        [
                            (box.centerx + dx * rad, box.centery + dy * rad)
                            for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0))
                        ],
                        2,
                    )
                layer.set_alpha(round(226 * fade))
                game.s.blit(layer, (0, 0))
            for path in dict.fromkeys(tuple(order[1]) for order in row.actual.team):
                dashed_route(game.s, path, ORANGE, False, m)
            game.routes(alternative.team, CYAN)
            delta = alternative.damage - row.actual.damage
            label, color = f"橙·实战  青·重算   损血 {delta:+d}", CYAN
        else:
            game.routes(row.actual.team, ORANGE)
            label, color = "实战路线", ORANGE
        rect(game.s, GOLD, box, 5, 3)
        name = TOWERS[row.kind].name
        txt(game.s, f"{label}    /    {name} {row.cell}", _MAP_LEFT, _LEGEND_Y, 15, color, True)
        txt(game.s, "点击建筑可切换实验对象", _MAP_RIGHT, _LEGEND_Y, 14, _SEC, False, "right")

    def _list(self, game: "Game") -> None:
        s = game.s
        rows = self.review.rows
        start = self.selected // PAGE_SIZE * PAGE_SIZE
        txt(s, "逐座移除 · 保留原指令", _INNER_X + 2, 152, TYPO["body"], INK, True)
        txt(s, "炉心损血差", _INNER_RIGHT - 2, 152, TYPO["caption"], _SEC, False, "right")
        for i, row in enumerate(rows[start : start + PAGE_SIZE], start):
            y = 174 + (i - start) * 44
            area = pg.Rect(_INNER_X, y, _INNER_W, 38)
            game.buttons.append((area, f"row:{i}"))
            active = i == self.selected
            hovered = area.collidepoint(game.mouse)
            draw_card(s, area, selected=active, hover=hovered, accent=GOLD, stripe=active, radius=7)
            txt(s, TOWERS[row.kind].name, _INNER_X + 16, y + 19, TYPO["body"], INK, True)
            txt(s, row.cell, _INNER_X + 122, y + 19, TYPO["caption"] + 1, _SEC)
            txt(
                s,
                f"{row.actual.damage} → {row.fixed.damage}",
                _INNER_X + 278,
                y + 19,
                TYPO["body"],
                INK,
            )
            tint = RED if row.delta > 0 else TEAL if row.delta < 0 else _SEC
            txt(
                s,
                f"{row.delta:+}" if row.delta else "0",
                _INNER_RIGHT - 16,
                y + 19,
                TYPO["body"] + 1,
                tint,
                True,
                "right",
            )
        game.btn(
            _INNER_X,
            356,
            114,
            32,
            "上一座",
            "back",
            n=TYPO["caption"],
            icon="arrow_left",
            enabled=len(rows) > 1,
        )
        txt(
            s,
            f"{self.selected + 1} / {len(rows)}",
            _PANEL_CX,
            372,
            TYPO["body"],
            INK,
            True,
            "center",
        )
        game.btn(
            _INNER_RIGHT - 114,
            356,
            114,
            32,
            "下一座",
            "forward",
            n=TYPO["caption"],
            icon="arrow_right",
            enabled=len(rows) > 1,
        )
        ln(s, EDGE, (_INNER_X, 402), (_INNER_RIGHT, 402))

    def _compare(self, game: "Game", row: Removal) -> None:
        s = game.s
        alternative = self.alternative
        col_leak = _INNER_X + 224
        col_dmg = _INNER_X + 322
        col_hp = _INNER_X + 422
        txt(s, "对照条件", _INNER_X + 10, 424, TYPO["caption"], _SEC)
        txt(s, "突破", col_leak, 424, TYPO["caption"], _SEC, False, "center")
        txt(s, "损血", col_dmg, 424, TYPO["caption"], _SEC, False, "center")
        txt(s, "剩余生命", col_hp, 424, TYPO["caption"], _SEC, False, "center")
        actual_col = TEAL if row.actual.damage == 0 else ORANGE
        for i, (title, result) in enumerate(
            (
                ("实战", row.actual),
                ("移除 · 原指令", row.fixed),
                ("移除 · 重算", alternative),
            )
        ):
            y = 458 + 34 * i
            rect(s, _ROW_EVEN if i % 2 == 0 else _ROW_ODD, (_INNER_X, y - 15, _INNER_W, 30), 5)
            color = (actual_col, INK, CYAN)[i]
            txt(s, title, _INNER_X + 10, y, TYPO["body"], color, True)
            if result is None:
                txt(s, "尚未重新规划", col_leak - 18, y, TYPO["caption"], _SEC)
                continue
            remaining = self.review.hp - result.damage
            txt(s, result.leaks, col_leak, y, TYPO["body"] + 1, color, True, "center")
            txt(s, result.damage, col_dmg, y, TYPO["body"] + 1, color, True, "center")
            txt(
                s,
                remaining,
                col_hp,
                y,
                TYPO["body"] + 1,
                RED if remaining <= 0 else color,
                True,
                "center",
            )
        if alternative:
            info = f"{gates(alternative.team, game.spec)}   {describe(alternative.team)}"
            txt(
                s,
                "重算 " + info,
                _INNER_X + 2,
                560,
                TYPO["body"],
                CYAN,
                True,
                maxw=_INNER_W - 8,
                ellipsis=True,
            )
            button = "显示实战路线" if self.alternate else "显示重算路线"
        else:
            txt(
                s,
                "重算允许敌军改变编队、路线和入场时机。",
                _INNER_X + 2,
                560,
                TYPO["caption"],
                _SEC,
            )
            button = "移除选中建筑并重新规划"
        game.btn(
            _INNER_X,
            584,
            _INNER_W,
            44,
            button,
            "replan",
            "gold",
            TYPO["body"],
            icon="heatmap",
            badge="Tab",
        )
        txt(
            s, "正值表示移除后损血增加。各座差值不可相加。", _INNER_X + 2, 648, TYPO["caption"], INK
        )
        txt(s, "仅在战报副本试算，保留战前生命与词条。", _INNER_X + 2, 674, TYPO["caption"], _SEC)
