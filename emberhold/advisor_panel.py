"""布防参谋的交互与绘制。只维护试放草稿，正式购买由 Game 再次校验。"""

from collections.abc import Iterator
from typing import TYPE_CHECKING

import pygame as pg

from .advisor import Advisor, Comparison, Placement, best_by_kind
from .art import (
    COLORS,
    EDGE,
    GOLD,
    INK,
    MUTED,
    RED,
    TEAL,
    center,
    dot,
    ln,
    rect,
    tower,
    txt,
)
from .config import TOWERS, Cell, dist
from .ui_skin import (
    TYPO,
    draw_badge,
    draw_card,
    draw_icon,
    draw_panel,
    draw_stat_bar,
    draw_tabs,
)

if TYPE_CHECKING:
    from .game import Game


class AdvisorPanel:
    """一份不可跨波复用的选址会话。按帧推进试算，取消时可以直接丢弃。"""

    def __init__(self, game: "Game"):
        self.advisor = Advisor(
            game.board,
            game.cash,
            game.w,
            game.hp,
            terrain=game.terrain,
            modifier=game.current_modifier,
        )
        self.singles: list[Comparison] = []
        self.doubles: list[Comparison] = []
        self.options: list[Comparison] = []
        self.selected = 0
        self.economy = False
        self.details = False
        self.tab = "auto"
        self.pin: Placement | None = None
        self.cell: Cell | None = None
        self.note = ""
        self._pending: Iterator[Comparison] | None = self._scan()

    @property
    def busy(self) -> bool:
        return self._pending is not None

    @property
    def choice(self) -> Comparison | None:
        return self.options[self.selected] if self.options else None

    @property
    def draft(self) -> tuple[Placement, ...]:
        """选中落点时展示整个方案，等第二个位置时保留第一个标记。"""
        if self.choice:
            return self.choice.builds
        return (self.pin,) if self.pin else ()

    def matches(self, game: "Game") -> bool:
        """避免旧建议在切图、金币变动或外部编辑后生效。"""
        a = self.advisor
        d = a.drill
        return (
            game.prep
            and not game.pending
            and game.board == a.board
            and game.cash == a.cash
            and game.w == d.wave
            and game.hp == d.hp
            and game.terrain is d.terrain
            and game.current_modifier == d.modifier
        )

    def _scan(self) -> Iterator[Comparison]:
        for result in self.advisor.trials():
            self.singles.append(result)
            yield result
        for result in self.advisor.pairs(self.singles):
            self.doubles.append(result)
            yield result

    def advance(self) -> None:
        """每帧最多两项。帧率仅影响等待时长，不改变候选池或评分。"""
        if self._pending is None:
            return
        for _ in range(2):
            if next(self._pending, None) is None:
                self._pending = None
                self.refresh()
                break

    def refresh(self) -> None:
        """换页与排序复用已有试算，切换模式不触发重新搜索。"""
        self.selected = 0
        self.details = False
        self.note = ""
        self.options = []
        if self.busy:
            return
        if self.tab == "manual":
            if self.cell is None:
                self.note = "点地图选择第二个位置" if self.pin else "点左侧地图，比较同一位置的建筑"
                return
            self._manual_options(self.cell)
        elif self.tab == "single":
            self.options = list(best_by_kind(self.singles, economy=self.economy))
        else:
            # 自动页展示全局首选及不同建筑搭配，避免四行都是相邻的同款双塔。
            shown = set()
            for result in sorted(self.singles + self.doubles, key=lambda r: r.order(self.economy)):
                kinds = tuple(sorted(p.kind for p in result.builds))
                if kinds not in shown:
                    self.options.append(result)
                    shown.add(kinds)
                if len(self.options) == 4:
                    break
        if not self.options and not self.note:
            money = self.advisor.cash
            if money < min(t.cost for t in TOWERS):
                self.note = "金币不足，建议留到下一波"
            else:
                self.note = "未找到可负担的候选位置"
        self.options.sort(key=lambda r: r.order(self.economy))

    def _manual_options(self, cell: Cell) -> None:
        """手选模式只试算该格，允许锁定一座后再看另一座的联合效果。"""
        if self.pin is None:
            self.options = self.advisor.at(cell)
            if not self.options:
                self.note = self.advisor.reason(Placement(cell, 3))
            return
        reasons = []
        for kind in range(len(TOWERS)):
            try:
                self.options.append(self.advisor.compare(self.pin, Placement(cell, kind)))
            except ValueError as exc:
                reasons.append(str(exc))
        if not self.options:
            self.note = reasons[-1]

    def pick(self, cell: Cell) -> None:
        """地图左键只设置试验位置，不触发真实编辑。"""
        if self.busy:
            return
        self.tab = "manual"
        self.cell = cell
        self.refresh()

    def select(self, index: int) -> None:
        if self.options:
            self.selected = index % len(self.options)

    def wheel(self, delta: int) -> None:
        """响应鼠标滚轮切换候选布防方案。"""
        if not self.busy and self.options:
            self.select(self.selected - 1 if delta > 0 else self.selected + 1)

    def action(self, key: str) -> None:
        """处理面板内部操作，关闭与正式建造由上层拦截。"""
        if self.busy:
            return
        if key in ("auto", "single", "manual"):
            self.tab = key
            self.pin = None
            self.cell = None
            self.refresh()
        elif key == "sort":
            self.economy = not self.economy
            self.refresh()
        elif key == "detail" and self.choice:
            self.details = not self.details
        elif key == "pin":
            if self.pin:
                self.pin = None
            elif self.choice and len(self.choice.builds) == 1:
                self.pin = self.choice.builds[0]
                self.tab = "manual"
                self.cell = None
            self.refresh()
        elif key.startswith("pick:"):
            self.select(int(key.split(":")[1]))

    def key(self, key: int) -> None:
        """键盘仅浏览草稿。购买始终需要点击明确的建造按钮。"""
        if key in (pg.K_UP, pg.K_LEFT):
            self.select(self.selected - 1)
        elif key in (pg.K_DOWN, pg.K_RIGHT):
            self.select(self.selected + 1)
        elif key == pg.K_TAB:
            self.action("detail")
        elif key == pg.K_e:
            self.action("sort")
        elif pg.K_1 <= key <= pg.K_4 and key - pg.K_1 < len(self.options):
            self.select(key - pg.K_1)

    def draw(self, game: "Game") -> None:
        """右侧接管原布防面板，使用统一 ui_skin 皮肤并清空底层按钮避免穿透。"""
        game.buttons = []
        surface = game.s
        self._draw_map(game)
        draw_panel(surface, (744, 86, 432, 620), style="panel", accent=TEAL)
        draw_icon(surface, "advisor", 768, 118, 20, TEAL)
        txt(surface, "布防参谋", 788, 118, TYPO["h1"] - 3, INK, True)
        if game.current_modifier.key != "none":
            draw_badge(
                surface,
                886,
                107,
                game.current_modifier.name,
                color=GOLD,
                font_size=TYPO["caption"] - 1,
                height=22,
            )
        game.btn(1058, 100, 100, 36, "退出", "close", n=TYPO["body"] - 1, badge="Esc")
        if self.busy:
            self._progress(game)
            return
        tab_btns = draw_tabs(
            surface,
            (762, 149, 250, 38),
            (("auto", "优选"), ("single", "单建"), ("manual", "自选")),
            self.tab,
            mouse=game.mouse,
            accent=TEAL,
            font_size=TYPO["body"] - 1,
        )
        game.buttons.extend(tab_btns)
        game.btn(
            1020,
            149,
            138,
            38,
            "节约优先" if self.economy else "防守优先",
            "sort",
            "gold" if self.economy else "normal",
            TYPO["caption"],
            badge="E",
        )
        if self.details and self.choice:
            self._matrix(game, self.choice)
        else:
            self._cards(game)
            if self.choice:
                self._comparison(game, self.choice)
        self._footer(game)

    def _draw_map(self, game: "Game") -> None:
        """仅在预览层绘制有效射程和编号，以彩色边框区别于实塔。"""
        s, m = game.s, game.metrics
        size = m.cell
        mod = game.current_modifier
        for item in self.draft:
            radius = mod.effective_radius(TOWERS[item.kind].radius)
            if radius == 0:
                continue
            tint = pg.Color(COLORS[item.kind])
            tile = pg.Surface((size - 1, size - 1), pg.SRCALPHA)
            rect(tile, (*tint[:3], 38), tile.get_rect(), 4)
            for p in game.terrain.ground:
                distance = dist(p, item.cell)
                if distance <= radius and p not in game.board and p != game.spec.core:
                    x, y = center(p, m)
                    s.blit(tile, (x - m.half + 1, y - m.half + 1))
                    if distance == radius:
                        dot(s, tint, (x, y), 2)
        for i, item in enumerate(self.draft, 1):
            x, y = center(item.cell, m)
            color = COLORS[item.kind]
            box = pg.Rect(0, 0, size, size)
            box.center = x, y
            rect(s, "#12202c", box, 7)
            rect(s, color, box, 7, 2)
            tower(s, x, y, item.kind, max(11, m.half - 4))
            badge = box.right - 2, box.top + 3
            dot(s, "#0b1420", badge, 11)
            dot(s, color, badge, 9)
            txt(s, i, *badge, 12, "#0b1420", True, "center")
        if (
            not self.busy
            and game.cell in game.terrain.ground | game.terrain.rocks
            and all(game.cell != item.cell for item in self.draft)
        ):
            box = pg.Rect(0, 0, size - 1, size - 1)
            box.center = center(game.cell, m)
            legal = game.cell in game.terrain.buildable and game.cell not in game.board
            rect(s, INK if legal else RED, box, 5, 2)
        if self.draft:
            for i, item in enumerate(self.draft, 1):
                x = 37 + (i - 1) * 196
                dot(s, COLORS[item.kind], (x + 4, 784), 9)
                txt(s, i, x + 4, 784, 12, "#0b1420", True, "center")
                txt(s, f"{item.name}  {item.cell}", x + 23, 784, 15, INK, True)
            txt(s, "仅预览   ·   点击地图可换位", 707, 784, 14, MUTED, False, "right")
        else:
            txt(s, "试放不扣金币，只有点击建造才会改变防线", 374, 784, 16, MUTED, False, "center")

    def _progress(self, game: "Game") -> None:
        s = game.s
        total = len(self.singles) + len(self.doubles)
        for i in range(3):
            dot(s, TEAL if i == total // 2 % 3 else EDGE, (937 + i * 23, 325), 6)
        txt(
            s,
            "正在比较建筑组合" if self.doubles else "正在评估单座建筑",
            960,
            382,
            21,
            INK,
            True,
            "center",
        )
        txt(s, f"已完成 {total} 次试放", 960, 423, 16, TEAL, True, "center")
        txt(
            s, "每次试放后，演练队伍都会重新寻路", 960, 481, TYPO["caption"], MUTED, False, "center"
        )
        game.btn(744, 718, 432, 66, "取消试算", "close", n=TYPO["h2"], icon="close", badge="Esc")

    def _cards(self, game: "Game") -> None:
        s = game.s
        if not self.options:
            txt(s, self.note, 960, 355, 19, GOLD, True, "center", 382)
            hint = "选择另一格，或点击「优选」返回" if self.tab == "manual" else "点击退出继续游戏"
            txt(s, hint, 960, 398, 15, MUTED, False, "center")
            if self.pin:
                game.btn(873, 449, 174, 42, "取消固定", "pin")
            return
        subtitle = {
            "auto": f"已试放 {len(self.singles) + len(self.doubles)} 组，按搭配择优",
            "single": "每类建筑仅列出最佳位置",
            "manual": f"自选位置  {self.cell}",
        }[self.tab]
        txt(s, subtitle, 765, 207, 14, MUTED)
        txt(s, "演练平均损血", 1154, 207, 14, MUTED, False, "right")
        for index, result in enumerate(self.options):
            y = 224 + index * 55
            area = pg.Rect(762, y, 396, 49)
            game.buttons.append((area, f"pick:{index}"))
            active = self.selected == index
            hover = area.collidepoint(game.mouse)
            draw_card(s, area, selected=active, hover=hover, accent=TEAL, stripe=active, radius=10)
            txt(
                s,
                index + 1,
                780,
                y + 24,
                TYPO["caption"],
                TEAL if active else MUTED,
                True,
                "center",
            )
            for j, item in enumerate(result.builds):
                tower(s, 808 + j * 29, y + 24, item.kind, 15)
            names = " + ".join(p.name for p in result.builds)
            txt(s, names, 863, y + 15, TYPO["body"], INK, True, maxw=196, ellipsis=True)
            txt(
                s,
                f"{result.cost} 金 · 余 {game.cash - result.cost}",
                863,
                y + 35,
                TYPO["caption"],
                GOLD,
            )
            color = TEAL if result.saved > 0 else RED if result.saved < 0 else MUTED
            txt(s, f"{result.after.mean:.1f}", 1141, y + 24, 20, color, True, "right")

    def _comparison(self, game: "Game", choice: Comparison) -> None:
        """每条细灰线表示现有均值，彩色线表示新均值，所有入口共用相同刻度。"""
        s = game.s
        before, after = choice.before, choice.after
        ln(s, EDGE, (765, 451), (1155, 451))
        txt(s, "各门平均损血", 765, 475, TYPO["body"] + 1, INK, True)
        txt(s, "当前 → 试放", 1153, 475, TYPO["caption"], MUTED, False, "right")
        scale = max(1, before.peak, after.peak)
        for i, (a, b) in enumerate(zip(before.gates, after.gates, strict=True)):
            y = 505 + i * 26
            color = TEAL if b.mean < a.mean else RED if b.mean > a.mean else MUTED
            txt(s, a.name, 766, y, TYPO["caption"] + 1, INK)
            draw_stat_bar(
                s,
                (818, y - 5, 190, 11),
                b.mean,
                scale,
                color=color,
                bg=EDGE,
                compare_value=a.mean,
                radius=4,
            )
            txt(s, f"{a.mean:.1f}", 1071, y, TYPO["body"], MUTED, False, "right")
            txt(s, "→", 1092, y, TYPO["caption"], MUTED, False, "center")
            txt(s, f"{b.mean:.1f}", 1153, y, TYPO["body"] + 1, color, True, "right")
        txt(
            s,
            f"失守 {before.defeats} → {after.defeats} / {after.case_count} 组",
            766,
            613,
            TYPO["caption"] + 1,
            INK,
            True,
        )
        txt(
            s,
            f"最大损血 {before.peak} → {after.peak}",
            1153,
            613,
            TYPO["caption"] + 1,
            INK,
            True,
            "right",
        )
        text = choice.explain()
        if self.economy:
            text = f"每 10 金平均少损血 {choice.efficiency:.2f}" if choice.saved > 0 else text
        txt(
            s,
            text,
            766,
            643,
            TYPO["body"],
            TEAL if choice.useful else GOLD,
            True,
            maxw=266,
            ellipsis=True,
        )
        if self.pin or len(choice.builds) == 1:
            game.btn(
                1041, 629, 116, 29, "取消固定" if self.pin else "固定加建", "pin", n=TYPO["caption"]
            )
        txt(s, "基于公开队形演练，实战可能不同", 766, 681, TYPO["caption"], MUTED)
        game.btn(1032, 667, 125, 29, "明细", "detail", n=TYPO["caption"], badge="Tab")

    def _matrix(self, game: "Game", choice: Comparison) -> None:
        """展示每种队形的两次损血，避免只显示平均值而忽略恶化方向。"""
        s = game.s
        before, after = choice.before, choice.after
        probes = self.advisor.drill.probes
        txt(s, "逐门演练", 765, 220, 18, INK, True)
        txt(
            s,
            f"样本 {before.case_count} 组   ·   炉心 {before.hp} 生命",
            1154,
            220,
            14,
            MUTED,
            False,
            "right",
        )
        width = 340 / len(probes)
        for col, probe in enumerate(probes):
            txt(s, probe.name, round(818 + (col + 0.5) * width), 263, 14, GOLD, True, "center")
        for i, (a, b) in enumerate(zip(before.gates, after.gates, strict=True)):
            y = 305 + 54 * i
            rect(s, "#1c2d3d" if i % 2 == 0 else "#192635", (763, y - 23, 394, 46), 8)
            txt(s, a.name, 775, y, 15, INK, True)
            for j, (old, new) in enumerate(zip(a.losses, b.losses, strict=True)):
                x = round(818 + (j + 0.5) * width)
                txt(
                    s,
                    f"{old}→{new}",
                    x,
                    y,
                    15,
                    TEAL if new < old else RED if new > old else MUTED,
                    True,
                    "center",
                )
                if new >= after.hp:
                    rect(s, RED, (x - 15, y + 15, 30, 2))
        txt(s, "每格为当前 → 试放后的损血，红线表示仍会失守。", 766, 523, 14, INK)
        txt(s, "各门单独出兵。每种队形取直行和避火的较高损血。", 766, 552, 14, MUTED)
        txt(s, "按满血测量损血，以当前生命判断是否失守。", 766, 581, 14, MUTED)
        txt(
            s,
            f"方案 {self.selected + 1}    {choice.explain()}",
            766,
            622,
            16,
            TEAL if choice.useful else GOLD,
            True,
            maxw=386,
        )
        game.btn(
            763,
            654,
            394,
            37,
            "返回选址列表",
            "detail",
            n=TYPO["body"] - 1,
            icon="arrow_left",
            badge="Tab",
        )

    def _footer(self, game: "Game") -> None:
        choice = self.choice
        if not choice or not choice.useful:
            game.btn(
                744,
                718,
                432,
                66,
                "保留金币，返回布防",
                "close",
                "main",
                TYPO["h2"],
                icon="arrow_left",
            )
            return
        game.btn(744, 718, 126, 66, "暂不建造", "close", n=TYPO["body"])
        game.btn(
            882,
            718,
            294,
            66,
            f"建造 {len(choice.builds)} 座 · {choice.cost} 金",
            "buy",
            "main",
            TYPO["h2"],
            icon="check",
        )
