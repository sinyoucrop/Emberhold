"""战后布防复盘。只接受选格、浏览和独立重算，不接受建造或重试。"""

from typing import TYPE_CHECKING

import pygame as pg

from .agent import describe, gates
from .art import CYAN, EDGE, GOLD, INK, MUTED, ORANGE, RED, TEAL, center, ln, rect, txt
from .config import TOWERS, Cell
from .defense_review import DefenseReview, Outcome, Removal
from .ui_skin import TYPO, draw_badge, draw_card, draw_icon, draw_panel

if TYPE_CHECKING:
    from .game import Game

PAGE_SIZE = 4


class ReviewPanel:
    """按原指令下的损血差排序，重算后仍保留原排位，便于对照。"""

    def __init__(self, game: "Game"):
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
        draw_panel(s, (744, 86, 432, 620), style="panel", accent=GOLD)
        draw_icon(s, "advisor", 768, 118, 20, GOLD)
        txt(s, "布防复盘", 788, 118, TYPO["h1"] - 3, INK, True)
        draw_badge(
            s,
            1156,
            107,
            f"第 {game.w + 1} 波 · {self.review.modifier.name}",
            color=GOLD,
            font_size=TYPO["caption"] - 1,
            height=22,
            align="right",
        )
        game.btn(
            744,
            718,
            432,
            66,
            "返回战报",
            "close",
            "main",
            TYPO["h2"],
            icon="arrow_left",
            badge="Esc",
        )
        if not self.choice:
            txt(s, "本波没有建筑可供移除", 960, 357, TYPO["h2"] + 1, GOLD, True, "center")
            txt(s, "可以回到战报查看进攻路线。", 960, 405, TYPO["body"], MUTED, False, "center")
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
            game.routes(alternative.team, CYAN)
            label, color = "移除后重新规划", CYAN
        else:
            game.routes(row.actual.team, ORANGE)
            label, color = "实战路线", ORANGE
        rect(game.s, GOLD, box, 6, 3)
        name = TOWERS[row.kind].name
        txt(game.s, f"{label}    /    {name} {row.cell}", 38, 784, 16, color, True)
        txt(game.s, "点击建筑可切换实验对象", 707, 784, 15, MUTED, False, "right")

    def _list(self, game: "Game") -> None:
        s = game.s
        rows = self.review.rows
        start = self.selected // PAGE_SIZE * PAGE_SIZE
        txt(s, "逐座移除 · 保留原指令", 766, 166, TYPO["body"], INK, True)
        txt(s, "炉心损血差", 1153, 166, TYPO["caption"], MUTED, False, "right")
        for i, row in enumerate(rows[start : start + PAGE_SIZE], start):
            y = 187 + (i - start) * 41
            area = pg.Rect(763, y, 394, 36)
            game.buttons.append((area, f"row:{i}"))
            active = i == self.selected
            hovered = area.collidepoint(game.mouse)
            draw_card(s, area, selected=active, hover=hovered, accent=TEAL, stripe=active, radius=8)
            txt(s, TOWERS[row.kind].name, 780, y + 18, TYPO["body"], INK, True)
            txt(s, row.cell, 874, y + 18, TYPO["caption"] + 1, MUTED)
            txt(s, f"{row.actual.damage} → {row.fixed.damage}", 992, y + 18, TYPO["body"], INK)
            tint = RED if row.delta > 0 else TEAL if row.delta < 0 else MUTED
            txt(
                s,
                f"{row.delta:+}" if row.delta else "0",
                1139,
                y + 18,
                TYPO["body"] + 1,
                tint,
                True,
                "right",
            )
        game.btn(
            763,
            354,
            106,
            32,
            "上一座",
            "back",
            n=TYPO["caption"],
            icon="arrow_left",
            enabled=len(rows) > 1,
        )
        txt(s, f"{self.selected + 1} / {len(rows)}", 960, 370, TYPO["body"], INK, True, "center")
        game.btn(
            1051,
            354,
            106,
            32,
            "下一座",
            "forward",
            n=TYPO["caption"],
            icon="arrow_right",
            enabled=len(rows) > 1,
        )
        ln(s, EDGE, (763, 399), (1157, 399))

    def _compare(self, game: "Game", row: Removal) -> None:
        s = game.s
        alternative = self.alternative
        for x, label in ((766, "对照条件"), (935, "突破"), (1015, "损血"), (1095, "剩余生命")):
            txt(s, label, x, 423, TYPO["caption"], MUTED)
        actual_col = TEAL if row.actual.damage == 0 else ORANGE
        for i, (title, result) in enumerate(
            (
                ("实战", row.actual),
                ("移除 · 原指令", row.fixed),
                ("移除 · 重算", alternative),
            )
        ):
            y = 455 + 32 * i
            color = (actual_col, INK, CYAN)[i]
            txt(s, title, 766, y, TYPO["body"], color, True)
            if result is None:
                txt(s, "尚未重新规划", 935, y, TYPO["caption"], MUTED)
                continue
            remaining = self.review.hp - result.damage
            txt(s, result.leaks, 948, y, TYPO["body"] + 1, color, True, "center")
            txt(s, result.damage, 1029, y, TYPO["body"] + 1, color, True, "center")
            txt(
                s,
                remaining,
                1122,
                y,
                TYPO["body"] + 1,
                RED if remaining <= 0 else color,
                True,
                "center",
            )
        if alternative:
            info = f"{gates(alternative.team, game.spec)}   {describe(alternative.team)}"
            txt(s, "重算 " + info, 766, 559, TYPO["body"], CYAN, True, maxw=385, ellipsis=True)
            button = "显示实战路线" if self.alternate else "显示重算路线"
        else:
            txt(s, "重算允许敌军改变编队、路线和入场时机。", 766, 559, TYPO["caption"], MUTED)
            button = "移除选中建筑并重新规划"
        game.btn(
            763,
            584,
            394,
            43,
            button,
            "replan",
            "gold",
            TYPO["body"],
            icon="heatmap",
            badge="Tab",
        )
        txt(s, "正值表示移除后损血增加。各座差值不可相加。", 766, 650, TYPO["caption"], INK)
        txt(s, "仅在战报副本试算，保留战前生命与词条。", 766, 676, TYPO["caption"], MUTED)
