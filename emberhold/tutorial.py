"""手把手 6 步“包教包会过第 1 波”交互式新手教程（非强制、每步可随时跳过）。"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pygame as pg

from .art import CYAN, GOLD, INK, ORANGE, TEAL, center, glow, rect, txt
from .config import HP, TOWERS, Cell
from .ui_skin import draw_button, draw_icon, draw_panel, draw_pointer_arrow, draw_tooltip

if TYPE_CHECKING:
    from .game import Game


@dataclass(frozen=True)
class TutorialStep:
    """单个教学步骤的标题、双行实战说明与视觉强调色。"""

    index: int
    badge: str
    title: str
    line1: str
    line2: str
    icon: str
    accent: str


try:
    from .layout import MAP_PANEL, MAP_SLOT_Y, PANEL_H, PANEL_W, PANEL_X, PANEL_Y
except ImportError:
    MAP_PANEL = (16, 70, 716, 700)
    MAP_SLOT_Y = 90
    PANEL_X, PANEL_Y, PANEL_W, PANEL_H = 748, 70, 516, 700

_TAG_BG = "#161a24"
_BADGE_BG = "#252b38"

TUTORIAL_STEPS: tuple[TutorialStep, ...] = (
    TutorialStep(
        index=0,
        badge="1/6",
        title="守住余烬炉心 6 波",
        line1="敌军从左3橙门攻向右炉心，跨波不回血、守波发金币。",
        line2="",
        icon="shield",
        accent=TEAL,
    ),
    TutorialStep(
        index=1,
        badge="2/6",
        title="先看敌军预估路线",
        line1="按 R 一键开启「热力+路」（或点右侧「开启路线」），告别盲摆！",
        line2="已开热力图！再按一次 H（或按 R）叠加金色最弱缺口路线。",
        icon="heatmap",
        accent=GOLD,
    ),
    TutorialStep(
        index=2,
        badge="3/6",
        title="放第 1 座狙击塔",
        line1=f"点高亮格放狙击塔 ({TOWERS[1].cost}金) 封锁北/中路，看金色缺口立刻南移！",
        line2="",
        icon="tutorial",
        accent=GOLD,
    ),
    TutorialStep(
        index=3,
        badge="4/6",
        title="补第 2 座塔封南门",
        line1="在南侧高亮格补狙击塔形成交叉火力（攻击塔8邻禁贴，路障可贴）。",
        line2="",
        icon="tutorial",
        accent=GOLD,
    ),
    TutorialStep(
        index=4,
        badge="5/6",
        title="开战拿下第 1 波！",
        line1="点「开始第 1 波」或按空格开打，交战中可空格暂停、S切倍速。",
        line2="",
        icon="play",
        accent=ORANGE,
    ),
    TutorialStep(
        index=5,
        badge="6/6",
        title="过关！看战报与复盘",
        line1="点「备选路线」看AI换路；失误可点「重试」无损重摆，迷茫按 B 参谋。",
        line2="",
        icon="advisor",
        accent=CYAN,
    ),
)

# 经 Field/plan 实测验证：灰壁关隘经典图 (13, 6) 放第 1 座狙击塔后最弱缺口立刻移向南门；
# 补放 (13, 10) 第 2 座狙击塔（共 2×TOWERS[1].cost=100 金，余 44 金；START=144）
# 在 novice 与 standard（及 hard/extreme）难度下第 1 波与第 2 波均为 0 损血守城。
DEFAULT_TARGET_CELL: Cell = (13, 6)
SECOND_TARGET_CELL: Cell = (13, 10)
# 停靠在地图面板底缘内、灰壁关隘 16×16 棋盘正下方 (y=704..762)，绝不遮挡任意棋格且不越出 800px 画布。
TUTORIAL_BANNER_RECT = pg.Rect(
    MAP_PANEL[0] + 16,
    MAP_PANEL[1] + MAP_PANEL[3] - 66,
    MAP_PANEL[2] - 32,
    58,
)


class TutorialGuide:
    """运行在经典灰壁关隘第 1 波之上的 6 步“包教包会过第 1 波”交互引导。

    设计原则：
    - 先开「热力+路」告别盲摆，再分两步放狙击塔亲眼看缺口转移并 0 伤拿下第 1 波。
    - 零遮挡布局：58px 紧凑条停靠在棋盘底缘外 (y=704..762)，完全不遮挡 16×16 任意棋格。
    - 绝不死锁：每一步均支持「跳过」/ Esc 退出，且点击条内绝不穿透误建底图。
    """

    def __init__(
        self,
        *,
        on_finish: Callable[[bool], None] | None = None,
        target_cell: Cell = DEFAULT_TARGET_CELL,
        second_target_cell: Cell = SECOND_TARGET_CELL,
    ):
        self.on_finish = on_finish
        self.target_cell: Cell = target_cell
        self.second_target_cell: Cell = second_target_cell
        self.active: bool = True
        self.step: int = 0
        self.skipped: bool = False
        self.completed: bool = False
        self.compared: bool = False
        self._phase: float = 0.0
        self._notified: bool = False
        self._last_tool_step: int = -1
        self.card_rect: pg.Rect = TUTORIAL_BANNER_RECT.copy()

    @property
    def current(self) -> TutorialStep:
        """返回当前步骤配置。"""
        idx = max(0, min(self.step, len(TUTORIAL_STEPS) - 1))
        return TUTORIAL_STEPS[idx]

    def update(self, dt: float) -> None:
        """推进高亮光环与跳动箭头的动画相位。"""
        if self.active:
            self._phase += max(0.0, float(dt))

    def _finish(self, *, skipped: bool) -> None:
        self.active = False
        self.skipped = skipped
        self.completed = not skipped
        if not self._notified:
            self._notified = True
            if self.on_finish is not None:
                self.on_finish(skipped)

    def sync(self, game: "Game | Any") -> int:
        """根据当前对局状态自动推进教程步骤，确保永不倒退或卡死。"""
        if not self.active:
            return self.step

        board = getattr(game, "board", {}) or {}
        history = getattr(game, "history", []) or []
        mode = getattr(game, "mode", "prep")
        overlay_mode = int(getattr(game, "overlay_mode", 0) or 0)
        alternate = bool(getattr(game, "alternate", False))

        # Step 0 -> 1: 若玩家已直接放塔或开战，顺滑跳过开场说明。
        if self.step == 0 and (len(board) >= 1 or len(history) >= 1 or mode != "prep"):
            self.step = 1
        # Step 1 -> 2: 开启「热力+路」（overlay_mode == 2），或玩家已提前放塔/开战即推进。
        if self.step == 1 and (
            overlay_mode >= 2 or len(board) >= 1 or len(history) >= 1 or mode != "prep"
        ):
            self.step = 2
        # Step 2 -> 3: 放下第 1 座塔（目标格或任意合法格）后引导补放第 2 座塔。
        if self.step == 2 and (len(board) >= 1 or len(history) >= 1 or mode != "prep"):
            self.step = 3
        # Step 3 -> 4: 放下第 2 座塔（或玩家已直接开战）后进入开战步骤。
        if self.step == 3 and (len(board) >= 2 or len(history) >= 1 or mode != "prep"):
            self.step = 4
        # Step 4 -> 5: 第 1 波进入战报后进入恭喜过关与复盘步骤。
        if self.step == 4 and mode == "report" and len(history) >= 1:
            self.step = 5
        # Step 5: 记录玩家体验了备选路线对比。
        if self.step == 5 and alternate:
            self.compared = True

        # 仅在首次进入建塔步骤时默认选中狙击塔 [2]，不再每帧覆盖玩家右键/Esc 取消操作。
        if self.step in (2, 3) and self._last_tool_step != self.step:
            self._last_tool_step = self.step
            if mode == "prep" and getattr(game, "tool", None) is None:
                game.tool = 1

        return self.step

    def consumes_point(self, pos: tuple[int, int]) -> bool:
        """判断坐标是否落在教学条内，防止点击卡片背景穿透编辑下方棋盘。"""
        return self.active and self.card_rect.collidepoint(pos)

    def handle_action(self, action: Any, game: "Game | Any | None" = None) -> bool:
        """处理 `tut:` 前缀按钮事件；Step 1 点「开启路线」时自动开启 overlay_mode=2。"""
        if not self.active or not isinstance(action, str) or not action.startswith("tut:"):
            return False
        if action == "tut:skip":
            self._finish(skipped=True)
            return True
        if action == "tut:finish":
            self._finish(skipped=False)
            return True
        if action == "tut:next":
            if self.step == 1 and game is not None and getattr(game, "mode", "prep") == "prep":
                game.overlay_mode = 2
            if self.step < len(TUTORIAL_STEPS) - 1:
                self.step += 1
            else:
                self._finish(skipped=False)
            return True
        return False

    def handle_key(self, key: int, game: "Game | Any | None" = None) -> bool:
        """按 Esc 时先取消当前手持建筑工具，工具已空再无惩罚跳过教程。"""
        if self.active and key == pg.K_ESCAPE:
            if (
                game is not None
                and getattr(game, "prep", False)
                and getattr(game, "tool", None) is not None
            ):
                self._last_tool_step = self.step
                game.tool = None
                if hasattr(game, "toast"):
                    game.toast("已取消建筑选择（再按 Esc 或点「跳过」可退出引导）")
                return True
            return self.handle_action("tut:skip", game)
        return False

    def _find_button_rect(self, game: "Game | Any", action_key: str) -> pg.Rect | None:
        for area, key in getattr(game, "buttons", ()):
            if key == action_key:
                return area
        return None

    def _draw_tag(self, s: pg.Surface, cx: int, cy: int, text: str, color: str) -> None:
        w = max(86, len(text) * 13 + 22)
        tag = pg.Rect(0, 0, w, 24)
        min_x = MAP_PANEL[0] + 16 + w // 2
        max_x = MAP_PANEL[0] + MAP_PANEL[2] - 16 - w // 2
        min_y = MAP_SLOT_Y + 10
        max_y = TUTORIAL_BANNER_RECT.top - 16
        tag.center = (max(min_x, min(max_x, cx)), max(min_y, min(max_y, cy)))
        rect(s, _TAG_BG, tag, 7)
        rect(s, color, tag, 7, 1)
        txt(s, text, *tag.center, 12, color, True, "center", w - 10, ellipsis=True)

    def _draw_target_arrow(self, s: pg.Surface, target: pg.Rect, color: str, pulse: float) -> None:
        expand = round(2 + 3 * pulse)
        rect(s, color, target.inflate(expand * 2, expand * 2), 11, 2)
        rect(s, GOLD, target.inflate(2, 2), 10, 2)
        if target.top >= 132:
            draw_pointer_arrow(
                s,
                target.centerx,
                target.top - 24,
                direction="down",
                size=36,
                bob_phase=self._phase,
            )
        else:
            draw_pointer_arrow(
                s,
                target.centerx,
                target.bottom + 24,
                direction="up",
                size=36,
                bob_phase=self._phase,
            )

    def _draw_cell_target(
        self,
        game: "Game | Any",
        cell: Cell,
        tag_text: str,
        pulse: float,
    ) -> None:
        s = game.s
        metrics = getattr(game, "metrics", None)
        cell_px = metrics.cell if metrics is not None else 40
        cx, cy = center(cell, metrics)
        # 聚光仅在落塔两步开启。保留快捷栏与实际合法提示。
        if metrics is not None:
            shade = pg.Surface((metrics.cell * game.spec.size,) * 2, pg.SRCALPHA)
            shade.fill((7, 11, 21, 82))
            pg.draw.circle(
                shade, (0, 0, 0, 0), (cx - metrics.x, cy - metrics.y), round(cell_px * 1.65)
            )
            s.blit(shade, (metrics.x, metrics.y))
        ring_r = max(18, round(cell_px * (0.54 + 0.12 * pulse)))
        glow(s, cx, cy, ring_r + 16, GOLD, int(78 + 42 * pulse))
        pg.draw.circle(s, GOLD, (cx, cy), ring_r, 3)
        pg.draw.circle(s, "#fff0c2", (cx, cy), max(12, ring_r - 6), 1)
        draw_pointer_arrow(
            s,
            cx,
            cy - cell_px // 2 - 24,
            direction="down",
            size=36,
            bob_phase=self._phase,
        )
        self._draw_tag(s, cx, cy - cell_px // 2 - 56, tag_text, GOLD)

    def _draw_step_highlight(self, game: "Game | Any", pulse: float) -> None:
        """按当前步骤高亮城门/炉心、热力按钮、两处建塔格、开战按钮或对比按钮。"""
        s = game.s
        metrics = getattr(game, "metrics", None)
        cell_px = metrics.cell if metrics is not None else 40
        spec = getattr(game, "spec", None)

        if self.step == 0 and getattr(game, "mode", "prep") == "prep":
            gates = getattr(spec, "gates", ((0, 2), (0, 8), (0, 13)))
            core_cell = getattr(spec, "core", (15, 8))
            ring_r = max(18, round(cell_px * (0.56 + 0.10 * pulse)))
            for gate in gates:
                gx, gy = center(gate, metrics)
                glow(s, gx, gy, ring_r + 14, ORANGE, int(65 + 35 * pulse))
                pg.draw.circle(s, ORANGE, (gx, gy), ring_r, 2)
            mid_gate = gates[len(gates) // 2] if gates else (0, 8)
            mgx, mgy = center(mid_gate, metrics)
            draw_pointer_arrow(
                s,
                mgx + cell_px // 2 + 24,
                mgy,
                direction="left",
                size=34,
                bob_phase=self._phase,
            )
            self._draw_tag(s, mgx + cell_px // 2 + 86, mgy, "敌军入口", ORANGE)

            cx, cy = center(core_cell, metrics)
            glow(s, cx, cy, ring_r + 18, TEAL, int(80 + 40 * pulse))
            pg.draw.circle(s, TEAL, (cx, cy), ring_r + 2, 3)
            pg.draw.circle(s, GOLD, (cx, cy), ring_r - 3, 1)
            draw_pointer_arrow(
                s,
                cx,
                cy - cell_px // 2 - 24,
                direction="down",
                size=34,
                bob_phase=self._phase,
            )
            self._draw_tag(s, cx - 22, cy - cell_px // 2 - 58, f"炉心 {HP}血", TEAL)
        elif self.step == 1 and getattr(game, "mode", "prep") == "prep":
            target = self._find_button_rect(game, "overlay") or pg.Rect(
                PANEL_X + 224, PANEL_Y + 16, 99, 35
            )
            self._draw_target_arrow(s, target, GOLD, pulse)
        elif self.step == 2 and getattr(game, "mode", "prep") == "prep":
            self._draw_cell_target(game, self.target_cell, "放第1座狙击塔", pulse)
        elif self.step == 3 and getattr(game, "mode", "prep") == "prep":
            self._draw_cell_target(game, self.second_target_cell, "放第2座封南门", pulse)
        elif self.step == 4 and getattr(game, "mode", "prep") == "prep":
            target = self._find_button_rect(game, "start") or pg.Rect(
                PANEL_X, PANEL_Y + PANEL_H - 66, PANEL_W, 66
            )
            self._draw_target_arrow(s, target, ORANGE, pulse)
        elif self.step == 5 and getattr(game, "mode", "") == "report" and not self.compared:
            target = self._find_button_rect(game, "compare") or pg.Rect(
                PANEL_X + 20, PANEL_Y + 467, 137, 47
            )
            self._draw_target_arrow(s, target, CYAN, pulse)

    def draw(self, game: "Game | Any") -> None:
        """同步进度并在棋盘底缘外 (y=704..762) 绘制 58px 零遮挡引导条与跳动箭头。"""
        self.sync(game)
        if not self.active:
            return

        s = game.s
        mouse = getattr(game, "mouse", (-1, -1))
        pulse = 0.5 + 0.5 * math.sin(self._phase * 4.2)
        self._draw_step_highlight(game, pulse)

        step_info = self.current
        accent = GOLD if (self.step == 5 and self.compared) else step_info.accent

        # 紧凑 58px 引导条停靠在 16×16 棋盘正下方 (y=704..762)，完全不遮挡任何棋格及底部图例栏。
        card = TUTORIAL_BANNER_RECT.copy()
        self.card_rect = card
        draw_panel(
            s, card, style="callout", accent=accent, alpha=255, border_color=accent, radius=10
        )

        badge_rect = pg.Rect(card.x + 10, card.y + 7, 38, 20)
        rect(s, _BADGE_BG, badge_rect, 8)
        rect(s, accent, badge_rect, 8, 1)
        txt(s, step_info.badge, *badge_rect.center, 11, accent, True, "center")

        draw_icon(s, step_info.icon, card.x + 60, card.y + 17, size=16, color=accent)

        hovered_tip: str | None = None
        skip_rect = pg.Rect(card.right - 84, card.y + 5, 76, 24)
        skip_hover = skip_rect.collidepoint(mouse)
        game.buttons.append((skip_rect, "tut:skip"))
        draw_button(
            s,
            skip_rect,
            "跳过",
            style="ghost",
            hover=skip_hover,
            icon="skip",
            icon_size=12,
            font_size=12,
        )
        if skip_hover:
            hovered_tip = "退出新手引导 [Esc]"

        if self.step == 0:
            action_rect = pg.Rect(skip_rect.x - 118, card.y + 5, 112, 24)
            action_hover = action_rect.collidepoint(mouse)
            game.buttons.append((action_rect, "tut:next"))
            draw_button(
                s,
                action_rect,
                "先看路线",
                style="main",
                hover=action_hover,
                icon="arrow_right",
                icon_size=12,
                font_size=12,
            )
            if action_hover:
                hovered_tip = "进入下一步：查看敌军预估路线"
        elif self.step == 1:
            action_rect = pg.Rect(skip_rect.x - 118, card.y + 5, 112, 24)
            action_hover = action_rect.collidepoint(mouse)
            game.buttons.append((action_rect, "tut:next"))
            draw_button(
                s,
                action_rect,
                "开启路线",
                style="main",
                hover=action_hover,
                icon="heatmap",
                icon_size=12,
                font_size=12,
            )
            if action_hover:
                hovered_tip = "一键开启「热力+路」并进入建塔引导"
        elif self.step < len(TUTORIAL_STEPS) - 1:
            action_rect = pg.Rect(skip_rect.x - 98, card.y + 5, 92, 24)
            action_hover = action_rect.collidepoint(mouse)
            game.buttons.append((action_rect, "tut:next"))
            draw_button(
                s,
                action_rect,
                "下一步",
                style="normal",
                hover=action_hover,
                icon="arrow_right",
                icon_size=12,
                font_size=12,
            )
            if action_hover:
                hovered_tip = "手动进入下一步"
        else:
            action_rect = pg.Rect(skip_rect.x - 154, card.y + 5, 148, 24)
            action_hover = action_rect.collidepoint(mouse)
            game.buttons.append((action_rect, "tut:finish"))
            draw_button(
                s,
                action_rect,
                "完成 · 打第2波",
                style="main",
                hover=action_hover,
                icon="check",
                icon_size=12,
                font_size=12,
            )
            if action_hover:
                hovered_tip = "结束引导并保留当前胜局继续征战"

        title_max_w = max(80, action_rect.x - (card.x + 74) - 8)
        txt(
            s,
            step_info.title,
            card.x + 74,
            card.y + 17,
            14,
            accent,
            True,
            "left",
            title_max_w,
            ellipsis=True,
        )

        overlay_mode = int(getattr(game, "overlay_mode", 0) or 0)
        if self.step == 5 and self.compared:
            cue = "已切换备选路线！对比实战与备选损血，点「完成 · 打第2波」继续征战。"
        elif self.step == 1 and overlay_mode == 1 and step_info.line2:
            cue = step_info.line2
        else:
            cue = step_info.line1
        txt(
            s,
            cue,
            card.x + 12,
            card.y + 42,
            12,
            INK,
            False,
            "left",
            card.width - 24,
            ellipsis=True,
        )

        width = (card.width - 24) // len(TUTORIAL_STEPS)
        for i in range(len(TUTORIAL_STEPS)):
            color = TEAL if i < self.step else accent if i == self.step else "#424c61"
            s.fill(color, (card.x + 12 + i * width, card.bottom - 5, width - 3, 2))
        if hovered_tip:
            draw_tooltip(s, hovered_tip, mouse, accent=GOLD)
