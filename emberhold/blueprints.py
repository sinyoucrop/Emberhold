"""防线蓝图预设、自定义持久化与棋盘半透明预览面板。核心数据层零 pygame 依赖。"""

import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .config import MAP_SPECS, TOWERS, Board, Cell, get_map_spec
from .rules import build_error
from .terrain import MapLayout

if TYPE_CHECKING:
    from .game import Game

BLUEPRINTS_FILENAME = "blueprints.json"
PAGE_SIZE = 5
MAX_NAME_LEN = 24


@dataclass(frozen=True)
class Blueprint:
    """单份防线蓝图，按建造顺序记录 (坐标, 建筑编号)。"""

    name: str
    map_key: str
    towers: tuple[tuple[Cell, int], ...]
    builtin: bool = False


@dataclass(frozen=True)
class BlueprintCellStatus:
    """蓝图中单个建筑格在当前棋盘与预算下的评估状态。"""

    cell: Cell
    kind: int
    status: str  # "existing" | "ready" | "unaffordable" | "blocked"
    reason: str
    cost: int


@dataclass(frozen=True)
class BlueprintPreview:
    """蓝图套用模拟结果，包含逐格状态、花费统计以及按预算落子后的新棋盘快照。"""

    blueprint: Blueprint
    items: tuple[BlueprintCellStatus, ...]
    existing_count: int
    ready_count: int
    unaffordable_count: int
    blocked_count: int
    total_cost: int
    new_board: Board
    new_cash: int
    built_count: int


# 内置预设均已针对灰壁关隘（CLASSIC_MAP）与余烬中庭（CITADEL_MAP）核验通过全部规则约束。
BUILTIN_BLUEPRINTS: tuple[Blueprint, ...] = (
    Blueprint(
        name="双狙核心",
        map_key="pass",
        towers=(((8, 6), 1), ((8, 10), 1), ((11, 8), 0)),
        builtin=True,
    ),
    Blueprint(
        name="混合防线",
        map_key="pass",
        towers=(((10, 7), 1), ((8, 9), 2), ((11, 10), 0), ((7, 7), 3), ((7, 9), 3)),
        builtin=True,
    ),
    Blueprint(
        name="路障导流",
        map_key="pass",
        towers=(
            ((9, 7), 1),
            ((11, 9), 2),
            ((8, 12), 0),
            ((5, 7), 3),
            ((5, 8), 3),
            ((5, 9), 3),
            ((8, 5), 3),
        ),
        builtin=True,
    ),
    Blueprint(
        name="四面均衡",
        map_key="citadel",
        towers=(((10, 6), 1), ((14, 10), 1), ((10, 14), 0), ((6, 10), 0)),
        builtin=True,
    ),
    Blueprint(
        name="路障导流",
        map_key="citadel",
        towers=(
            ((10, 6), 2),
            ((14, 10), 1),
            ((10, 14), 2),
            ((6, 10), 1),
            ((8, 7), 3),
            ((12, 7), 3),
            ((12, 13), 3),
            ((8, 13), 3),
        ),
        builtin=True,
    ),
    Blueprint(
        name="中庭重炮",
        map_key="citadel",
        towers=(
            ((10, 6), 2),
            ((14, 10), 2),
            ((10, 14), 1),
            ((6, 10), 1),
            ((8, 8), 0),
            ((12, 12), 0),
        ),
        builtin=True,
    ),
)

_BUILTIN_KEYS: frozenset[tuple[str, str]] = frozenset(
    (bp.map_key, bp.name) for bp in BUILTIN_BLUEPRINTS
)


def _userdata_folder() -> Path:
    """优先复用 emberhold.settings.userdata_folder，尚未存在时回退至仓库 userdata/ 目录。"""
    try:
        from .settings import userdata_folder

        return Path(userdata_folder())
    except Exception:
        return Path(__file__).resolve().parents[1] / "userdata"


def blueprints_file(folder: Path | None = None) -> Path:
    """返回蓝图 JSON 持久化路径。不主动创建目录。"""
    base = _userdata_folder() if folder is None else Path(folder)
    return base / BLUEPRINTS_FILENAME


def _parse_custom_entry(raw: object) -> Blueprint | None:
    """严格校验单条自定义蓝图记录；损坏或越界条目返回 None 并跳过。"""
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    map_key = raw.get("map_key")
    towers_raw = raw.get("towers")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > MAX_NAME_LEN:
        return None
    if not isinstance(map_key, str) or map_key not in MAP_SPECS:
        return None
    if not isinstance(towers_raw, list) or not towers_raw:
        return None

    spec = get_map_spec(map_key)
    seen: set[Cell] = set()
    parsed: list[tuple[Cell, int]] = []
    for item in towers_raw:
        if not isinstance(item, list) or len(item) != 2:
            return None
        raw_cell, kind = item
        if not isinstance(raw_cell, list) or len(raw_cell) != 2:
            return None
        cx, cy = raw_cell
        if (
            type(cx) is not int
            or type(cy) is not int
            or type(kind) is not int
            or not (0 <= cx < spec.size and 0 <= cy < spec.size)
            or not (0 <= kind < len(TOWERS))
        ):
            return None
        cell = (cx, cy)
        if cell in seen:
            return None
        seen.add(cell)
        parsed.append((cell, kind))
    return Blueprint(name=name.strip(), map_key=map_key, towers=tuple(parsed), builtin=False)


def _read_custom_blueprints(folder: Path | None = None) -> list[Blueprint]:
    """仅读取磁盘中的自定义蓝图，文件缺失或损坏时静默返回空列表。"""
    path = blueprints_file(folder)
    if not path.exists() or not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(payload, list):
        return []
    custom: list[Blueprint] = []
    seen_keys: set[tuple[str, str]] = set()
    for entry in payload:
        bp = _parse_custom_entry(entry)
        if bp is None:
            continue
        ident = (bp.map_key, bp.name)
        if ident in _BUILTIN_KEYS or ident in seen_keys:
            continue
        seen_keys.add(ident)
        custom.append(bp)
    return custom


def _write_custom_blueprints(items: list[Blueprint], folder: Path | None = None) -> None:
    """将自定义蓝图列表写入 userdata/blueprints.json。"""
    path = blueprints_file(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = [
        {
            "name": bp.name,
            "map_key": bp.map_key,
            "towers": [[[cell[0], cell[1]], kind] for cell, kind in bp.towers],
        }
        for bp in items
        if not bp.builtin
    ]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")


def load_blueprints(
    folder: Path | None = None,
    *,
    map_key: str | None = None,
) -> list[Blueprint]:
    """加载全部内置预设与自定义蓝图；可选按 map_key 过滤。"""
    if map_key is not None:
        get_map_spec(map_key)
    all_items = list(BUILTIN_BLUEPRINTS) + _read_custom_blueprints(folder)
    if map_key is None:
        return all_items
    return [bp for bp in all_items if bp.map_key == map_key]


def save_blueprint(
    name: str,
    map_key: str,
    board: Board,
    folder: Path | None = None,
) -> Blueprint:
    """将当前棋盘保存为自定义蓝图并写入 userdata/blueprints.json。"""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("蓝图名称不能为空")
    clean_name = name.strip()[:MAX_NAME_LEN]
    spec = get_map_spec(map_key)
    if not board:
        raise ValueError("当前棋盘为空，无法保存蓝图")
    if (spec.key, clean_name) in _BUILTIN_KEYS:
        raise ValueError(f"「{clean_name}」为内置预设名称，请更换名称")

    towers: list[tuple[Cell, int]] = []
    for cell, kind in sorted(
        board.items(), key=lambda item: (item[1] == 3, item[0][1], item[0][0])
    ):
        cx, cy = cell
        if (
            type(cx) is not int
            or type(cy) is not int
            or type(kind) is not int
            or not (0 <= cx < spec.size and 0 <= cy < spec.size)
            or not (0 <= kind < len(TOWERS))
        ):
            raise ValueError(f"非法建筑条目: {cell!r} -> {kind!r}")
        towers.append(((cx, cy), kind))

    bp = Blueprint(name=clean_name, map_key=spec.key, towers=tuple(towers), builtin=False)
    custom = _read_custom_blueprints(folder)
    updated = [
        item for item in custom if not (item.map_key == spec.key and item.name == clean_name)
    ]
    updated.append(bp)
    _write_custom_blueprints(updated, folder)
    return bp


def delete_blueprint(
    name: str,
    folder: Path | None = None,
    *,
    map_key: str | None = None,
) -> bool:
    """删除自定义蓝图；内置预设不可删除并返回 False。"""
    if not isinstance(name, str) or not name.strip():
        return False
    clean_name = name.strip()
    custom = _read_custom_blueprints(folder)
    remaining: list[Blueprint] = []
    removed = False
    for item in custom:
        if item.name == clean_name and (map_key is None or item.map_key == map_key):
            removed = True
            continue
        remaining.append(item)
    if not removed:
        return False
    _write_custom_blueprints(remaining, folder)
    return True


def evaluate_blueprint(
    board: Board,
    cash: int,
    blueprint: Blueprint,
    terrain: MapLayout,
) -> BlueprintPreview:
    """按蓝图顺序模拟套用每座建筑，返回逐格分类、总花费与可安全落子的新棋盘/余额。"""
    sim_board: Board = dict(board)
    sim_cash = cash
    items: list[BlueprintCellStatus] = []
    existing_count = 0
    ready_count = 0
    unaffordable_count = 0
    blocked_count = 0
    total_cost = 0

    for cell, kind in blueprint.towers:
        if cell in sim_board:
            if sim_board[cell] == kind:
                existing_count += 1
                items.append(BlueprintCellStatus(cell, kind, "existing", "", 0))
            else:
                blocked_count += 1
                items.append(BlueprintCellStatus(cell, kind, "blocked", "该格已有其他建筑", 0))
            continue

        rule_err = build_error(sim_board, 10**9, cell, kind, terrain=terrain)
        if rule_err:
            blocked_count += 1
            items.append(BlueprintCellStatus(cell, kind, "blocked", rule_err, 0))
            continue

        cost = TOWERS[kind].cost
        if sim_cash >= cost:
            sim_board[cell] = kind
            sim_cash -= cost
            total_cost += cost
            ready_count += 1
            items.append(BlueprintCellStatus(cell, kind, "ready", "", cost))
        else:
            unaffordable_count += 1
            items.append(BlueprintCellStatus(cell, kind, "unaffordable", "金币不足", cost))

    return BlueprintPreview(
        blueprint=blueprint,
        items=tuple(items),
        existing_count=existing_count,
        ready_count=ready_count,
        unaffordable_count=unaffordable_count,
        blocked_count=blocked_count,
        total_cost=total_cost,
        new_board=sim_board,
        new_cash=sim_cash,
        built_count=ready_count,
    )


def _next_auto_name(existing: list[Blueprint]) -> str:
    """自动生成不冲突的 `自建方案 #N` 名称。"""
    used = {bp.name for bp in existing}
    max_num = 0
    for name in used:
        m = re.fullmatch(r"自建方案\s*#(\d+)", name)
        if m:
            max_num = max(max_num, int(m.group(1)))
    idx = max_num + 1
    while f"自建方案 #{idx}" in used:
        idx += 1
    return f"自建方案 #{idx}"


class BlueprintPanel:
    """布防右侧蓝图叠加面板（Kenney CC0 触感按钮 + 幽灵格悬停提示）。"""

    def __init__(self, game: "Game", *, folder: Path | None = None):
        self.game = game
        self.folder = folder
        self.blueprints: list[Blueprint] = []
        self.selected = 0
        self.notice = ""
        self.notice_error = False
        self.custom_name = ""
        self.editing_name = False
        self.reload()

    def reload(self) -> None:
        """按当前地图重新加载内置与自定义蓝图列表。"""
        self.blueprints = load_blueprints(self.folder, map_key=self.game.spec.key)
        if self.blueprints:
            self.selected = max(0, min(self.selected, len(self.blueprints) - 1))
        else:
            self.selected = 0

    @property
    def choice(self) -> Blueprint | None:
        """当前选中的蓝图；列表为空时返回 None。"""
        return self.blueprints[self.selected] if self.blueprints else None

    def preview(self, game: "Game | None" = None) -> BlueprintPreview | None:
        """返回当前选中蓝图在目标对局上的实时预览结果。"""
        target = self.game if game is None else game
        bp = self.choice
        if bp is None:
            return None
        return evaluate_blueprint(target.board, target.cash, bp, target.terrain)

    def advance(self) -> None:
        """与其他右侧面板保持接口一致。"""

    def select(self, index: int) -> None:
        """切换当前选中的蓝图并清空旧提示。"""
        if self.blueprints:
            self.selected = index % len(self.blueprints)
            self.notice = ""
            self.notice_error = False

    def pick(self, cell: Cell) -> None:
        """点击地图格子时，如命中当前蓝图格位则展示其可建或冲突原因。"""
        pv = self.preview()
        if pv is None:
            return
        for item in pv.items:
            if item.cell == cell:
                tname = TOWERS[item.kind].name
                if item.status == "ready":
                    self.notice = f"{cell} {tname} · 可建（{item.cost} 金）"
                    self.notice_error = False
                elif item.status == "existing":
                    self.notice = f"{cell} {tname} · 已有"
                    self.notice_error = False
                elif item.status == "unaffordable":
                    self.notice = f"{cell} {tname} · 金币不足（需 {item.cost}）"
                    self.notice_error = True
                else:
                    self.notice = f"{cell} {tname} · {item.reason}"
                    self.notice_error = True
                return

    def apply_to(self, game: "Game") -> tuple[Board, int, int]:
        """按当前预算一键套用选中蓝图，仅压入一次撤销快照并播放建塔音效。"""
        bp = self.choice
        if bp is None or not game.prep:
            return dict(game.board), game.cash, 0
        pv = evaluate_blueprint(game.board, game.cash, bp, game.terrain)
        if pv.built_count <= 0:
            self.notice = "预算不足" if pv.unaffordable_count > 0 else "无可建空位"
            self.notice_error = True
            return dict(game.board), game.cash, 0
        game.undo.append((dict(game.board), game.cash))
        game.board = dict(pv.new_board)
        game.cash = pv.new_cash
        game.audio.play("build")
        self.notice = f"已套用「{bp.name}」· +{pv.built_count} 座 · -{pv.total_cost} 金"
        self.notice_error = False
        return dict(game.board), game.cash, pv.built_count

    def save_current(self, game: "Game", name: str | None = None) -> Blueprint | None:
        """将当前棋盘保存为自定义蓝图（留空时自动命名为 `自建方案 #N`）。"""
        if not game.board:
            self.notice = "棋盘为空，无法保存"
            self.notice_error = True
            return None
        chosen = (name if name is not None else self.custom_name).strip()
        if not chosen:
            chosen = _next_auto_name(self.blueprints)
        try:
            saved = save_blueprint(chosen, game.spec.key, game.board, folder=self.folder)
        except ValueError as exc:
            self.notice = str(exc)
            self.notice_error = True
            return None
        self.custom_name = ""
        self.editing_name = False
        self.reload()
        for idx, bp in enumerate(self.blueprints):
            if bp.name == saved.name and not bp.builtin:
                self.selected = idx
                break
        self.notice = f"已保存「{saved.name}」（{len(saved.towers)} 座）"
        self.notice_error = False
        return saved

    def delete_selected(self) -> bool:
        """删除当前选中的自定义蓝图。内置方案不可删除。"""
        bp = self.choice
        if bp is None or bp.builtin:
            self.notice = "内置预设不可删除"
            self.notice_error = True
            return False
        ok = delete_blueprint(bp.name, folder=self.folder, map_key=bp.map_key)
        if ok:
            self.reload()
            self.notice = f"已删除「{bp.name}」"
            self.notice_error = False
        return ok

    def action(self, key: str) -> None:
        """响应面板内部按钮事件。关闭动作由外层 Game 处理。"""
        if key == "prev":
            self.select(self.selected - 1)
        elif key == "next":
            self.select(self.selected + 1)
        elif key.startswith("pick:"):
            self.select(int(key.split(":", 1)[1]))
        elif key == "apply":
            self.apply_to(self.game)
        elif key == "save":
            self.save_current(self.game)
        elif key == "delete":
            self.delete_selected()
        elif key == "edit_name":
            self.editing_name = not self.editing_name

    def text_input(self, text: str) -> None:
        """接收 UTF-8 / IME 输入（含中文），仅在名称编辑态生效。"""
        if not self.editing_name or not text:
            return
        for ch in text:
            if len(self.custom_name) >= MAX_NAME_LEN:
                break
            if ch.isprintable() and ch not in "\r\n\t":
                self.custom_name += ch

    def wheel(self, dy: int) -> None:
        """滚轮上下切换蓝图预设。"""
        if dy > 0:
            self.select(self.selected - 1)
        elif dy < 0:
            self.select(self.selected + 1)

    def key(self, k: int) -> None:
        """支持上下翻选蓝图、输入自定义方案名、S 保存、Enter 套用。"""
        import pygame as pg

        if self.editing_name:
            if k == pg.K_ESCAPE:
                self.editing_name = False
            elif k in (pg.K_RETURN, pg.K_KP_ENTER):
                self.save_current(self.game)
            elif k == pg.K_BACKSPACE:
                self.custom_name = self.custom_name[:-1]
            elif pg.K_0 <= k <= pg.K_9 and len(self.custom_name) < MAX_NAME_LEN:
                self.custom_name += chr(k)
            elif pg.K_a <= k <= pg.K_z and len(self.custom_name) < MAX_NAME_LEN:
                self.custom_name += chr(k).upper()
            elif k == pg.K_MINUS and len(self.custom_name) < MAX_NAME_LEN:
                self.custom_name += "-"
            elif k == pg.K_SPACE and len(self.custom_name) < MAX_NAME_LEN:
                self.custom_name += " "
            return
        if k in (pg.K_UP, pg.K_LEFT):
            self.select(self.selected - 1)
        elif k in (pg.K_DOWN, pg.K_RIGHT):
            self.select(self.selected + 1)
        elif k in (pg.K_RETURN, pg.K_KP_ENTER):
            self.apply_to(self.game)
        elif k == pg.K_s:
            self.save_current(self.game)
        elif k in (pg.K_DELETE, pg.K_BACKSPACE):
            if self.choice and not self.choice.builtin:
                self.delete_selected()

    def draw(self, game: "Game") -> None:
        """绘制地图半透明蓝图幽灵预览与锻铁黄铜右侧面板（动态适配 W×H）。"""
        import pygame as pg

        from .art import CYAN, GOLD, INK, MUTED, RED, TEAL, H, W, ln, rect, tower, txt
        from .ui_skin import (
            draw_button,
            draw_icon,
            draw_icon_button,
            draw_panel,
            draw_tooltip,
        )

        self.game = game
        game.buttons = []
        s = game.s
        hover_tip: tuple[str, tuple[int, int], str] | None = None

        pv = self.preview(game)
        if pv is not None:
            hover_tip = self._draw_map(game, pv)

        panel_x = 748
        panel_w = W - panel_x - 16
        panel_y = 70
        cta_h = 60
        cta_y = H - 30 - cta_h
        panel_h = cta_y - 10 - panel_y
        inner_x = panel_x + 18
        inner_w = panel_w - 36
        panel_cx = panel_x + panel_w // 2

        draw_panel(s, (panel_x, panel_y, panel_w, panel_h), style="panel", accent="#8c724b")
        draw_icon(s, "blueprint", inner_x + 10, panel_y + 32, 22, GOLD)
        txt(s, "蓝图", inner_x + 32, panel_y + 32, 21, INK, True)
        map_pill = pg.Rect(inner_x + 88, panel_y + 19, 96, 26)
        rect(s, "#161a24", map_pill, 7)
        rect(s, "#464f62", map_pill, 7, 1)
        txt(s, game.spec.name, *map_pill.center, 12, CYAN, True, "center", 86, ellipsis=True)

        top_close = pg.Rect(inner_x + inner_w - 36, panel_y + 14, 36, 36)
        game.buttons.append((top_close, "close"))
        tc_hover = top_close.collidepoint(game.mouse)
        draw_icon_button(s, top_close, "close", hover=tc_hover, icon_size=16)
        if tc_hover:
            hover_tip = ("关闭蓝图 [Esc / L]", game.mouse, GOLD)

        from .atlas import draw_map_emblem

        # 蓝图列表（每页 5 条）
        start = self.selected // PAGE_SIZE * PAGE_SIZE
        visible = self.blueprints[start : start + PAGE_SIZE]
        for i, bp in enumerate(visible, start):
            y = panel_y + 62 + (i - start) * 45
            area = pg.Rect(inner_x, y, inner_w, 39)
            game.buttons.append((area, f"pick:{i}"))
            active = i == self.selected
            hover = area.collidepoint(game.mouse)
            fill = "#322c23" if active else "#2a3140" if hover else "#222836"
            rect(s, fill, area, 9)
            rect(
                s,
                GOLD if active else ("#5a657d" if hover else "#464f62"),
                area,
                9,
                2 if active else 1,
            )
            tag_text = "内置" if bp.builtin else "自建"
            tag_color = CYAN if bp.builtin else GOLD
            rect(s, "#161a24", (inner_x + 10, y + 8, 42, 23), 5)
            txt(s, tag_text, inner_x + 31, y + 19, 12, tag_color, True, "center")
            draw_map_emblem(
                s,
                (inner_x + 61, y + 3, 33, 33),
                bp.map_key,
                rocks=game.terrain.rocks,
                towers=bp.towers,
            )
            txt(s, bp.name, inner_x + 104, y + 19, 15, INK, True, maxw=inner_w - 172, ellipsis=True)
            txt(s, f"{len(bp.towers)}座", inner_x + inner_w - 12, y + 19, 13, MUTED, True, "right")

        # 翻页图标栏
        can_page = len(self.blueprints) > 1
        page_y = panel_y + 292
        prev_rect = pg.Rect(inner_x, page_y, 42, 32)
        next_rect = pg.Rect(inner_x + inner_w - 42, page_y, 42, 32)
        if can_page:
            game.buttons.append((prev_rect, "prev"))
            game.buttons.append((next_rect, "next"))
        draw_icon_button(
            s,
            prev_rect,
            "arrow_left",
            hover=prev_rect.collidepoint(game.mouse),
            enabled=can_page,
            icon_size=16,
        )
        txt(
            s,
            f"{self.selected + 1} / {len(self.blueprints)}",
            panel_cx,
            page_y + 16,
            14,
            INK,
            True,
            "center",
        )
        draw_icon_button(
            s,
            next_rect,
            "arrow_right",
            hover=next_rect.collidepoint(game.mouse),
            enabled=can_page,
            icon_size=16,
        )
        ln(s, "#464f62", (inner_x, page_y + 42), (inner_x + inner_w, page_y + 42))

        # 图形化配置条 + 4 状态徽章 + 花费芯片
        if pv is not None:
            bp = pv.blueprint
            counts = Counter(kind for _, kind in bp.towers)
            cx = inner_x + 16
            summary_y = page_y + 66
            for k in range(len(TOWERS)):
                if counts[k]:
                    tower(s, cx, summary_y, k, 13)
                    txt(s, f"×{counts[k]}", cx + 18, summary_y, 14, INK, True)
                    cx += 68
            # 右侧总费用芯片（固定安全槽位避免与左侧图标重叠）
            cost_chip = pg.Rect(inner_x + inner_w - 172, summary_y - 13, 172, 26)
            rect(s, "#161a24", cost_chip, 7)
            rect(s, "#8c724b" if pv.total_cost else "#464f62", cost_chip, 7, 1)
            draw_icon(s, "coin", cost_chip.x + 15, summary_y, 15, GOLD)
            txt(
                s,
                f"{pv.total_cost}  → 余 {pv.new_cash}",
                cost_chip.x + 28,
                summary_y,
                13,
                GOLD if pv.total_cost else MUTED,
                True,
                maxw=136,
                ellipsis=True,
            )

            badges = (
                ("可建", pv.ready_count, TEAL, "当前预算内可立即建造"),
                ("已有", pv.existing_count, CYAN, "棋盘上已存在同款防塔"),
                ("不足", pv.unaffordable_count, GOLD, "规则合法但金币不足"),
                ("冲突", pv.blocked_count, RED, "岩石/护域/间距/连通冲突"),
            )
            bgap = 10
            bw = (inner_w - 3 * bgap) // 4
            by_badge = page_y + 90
            for idx, (label_text, val, col, btip) in enumerate(badges):
                bx = inner_x + idx * (bw + bgap)
                bbox = pg.Rect(bx, by_badge, bw, 54)
                draw_panel(
                    s,
                    bbox,
                    style="card",
                    border_color=col if val > 0 else "#464f62",
                    radius=9,
                )
                txt(s, label_text, bx + bw // 2, by_badge + 16, 12, MUTED, True, "center")
                txt(
                    s,
                    val,
                    bx + bw // 2,
                    by_badge + 38,
                    18,
                    col if val > 0 else MUTED,
                    True,
                    "center",
                )
                if bbox.collidepoint(game.mouse):
                    hover_tip = (btip, game.mouse, col)

        # 自定义命名框 + 明确编辑态指示与闪烁光标（支持中文/IME 输入）
        name_placeholder = (
            self.custom_name if self.custom_name else _next_auto_name(self.blueprints)
        )
        name_y = panel_y + 454
        name_box = pg.Rect(inner_x, name_y, inner_w, 36)
        game.buttons.append((name_box, "edit_name"))
        name_hover = name_box.collidepoint(game.mouse)
        rect(s, "#1a1f29" if (self.editing_name or name_hover) else "#161a24", name_box, 8)
        rect(
            s,
            GOLD if self.editing_name else ("#8c724b" if name_hover else "#464f62"),
            name_box,
            8,
            2 if self.editing_name else 1,
        )
        txt(s, "名称", inner_x + 14, name_y + 18, 13, GOLD if self.editing_name else MUTED, True)
        caret = "|" if (self.editing_name and int(time.monotonic() * 2) % 2 == 0) else ""
        display_name = f"{self.custom_name}{caret}" if self.editing_name else name_placeholder
        txt(
            s,
            display_name,
            inner_x + 58,
            name_y + 18,
            14,
            GOLD if self.editing_name else (INK if self.custom_name else MUTED),
            bool(self.editing_name or self.custom_name),
            maxw=inner_w - 130,
            ellipsis=True,
        )
        edit_pill = pg.Rect(name_box.right - 60, name_box.y + 6, 52, 24)
        rect(s, "#322c23" if self.editing_name else "#222836", edit_pill, 6)
        rect(s, GOLD if self.editing_name else "#464f62", edit_pill, 6, 1)
        txt(
            s,
            "输入中" if self.editing_name else "改名",
            *edit_pill.center,
            11,
            GOLD if self.editing_name else MUTED,
            True,
            "center",
        )
        if name_hover:
            hover_tip = (
                "输入中：支持中文/字母，回车保存，Esc 取消"
                if self.editing_name
                else "点击输入自定义蓝图名称（支持中文/英文）",
                game.mouse,
                GOLD,
            )

        can_save = bool(game.board)
        save_y = name_y + 52
        del_w = 50
        save_w = inner_w - del_w - 10
        save_rect = pg.Rect(inner_x, save_y, save_w, 44)
        if can_save:
            game.buttons.append((save_rect, "save"))
        s_hover = save_rect.collidepoint(game.mouse) and can_save
        draw_button(
            s,
            save_rect,
            "保存防线",
            style="gold",
            hover=s_hover,
            enabled=can_save,
            icon="save",
            badge="S",
            badge_color=GOLD,
            font_size=15,
        )
        if save_rect.collidepoint(game.mouse):
            hover_tip = (
                "将当前棋盘保存为自定义蓝图 [S]" if can_save else "请先在棋盘布置至少一座建筑",
                game.mouse,
                GOLD,
            )

        can_del = self.choice is not None and not self.choice.builtin
        del_rect = pg.Rect(inner_x + save_w + 10, save_y, del_w, 44)
        if can_del:
            game.buttons.append((del_rect, "delete"))
        d_hover = del_rect.collidepoint(game.mouse) and can_del
        draw_icon_button(
            s,
            del_rect,
            "clear",
            style="danger" if can_del else "disabled",
            hover=d_hover,
            enabled=can_del,
            icon_size=20,
        )
        if del_rect.collidepoint(game.mouse):
            hover_tip = (
                "删除选中自建蓝图 [Del]" if can_del else "内置预设方案不可删除",
                game.mouse,
                RED if can_del else MUTED,
            )

        if self.notice:
            notice_box = pg.Rect(inner_x, save_y + 60, inner_w, 46)
            ncol = RED if self.notice_error else GOLD
            draw_panel(s, notice_box, style="card", border_color=ncol, radius=9)
            txt(
                s,
                self.notice,
                *notice_box.center,
                13,
                ncol,
                True,
                "center",
                inner_w - 20,
                ellipsis=True,
            )

        # 底部主 CTA 栏（与地图面板底边 y=770 齐平）
        close_w = 140
        cta_gap = 12
        apply_w = panel_w - close_w - cta_gap
        close_btn = pg.Rect(panel_x, cta_y, close_w, cta_h)
        game.buttons.append((close_btn, "close"))
        draw_button(
            s,
            close_btn,
            "关闭",
            style="normal",
            hover=close_btn.collidepoint(game.mouse),
            icon="close",
            font_size=15,
        )

        ready_n = pv.built_count if pv is not None else 0
        cost_n = pv.total_cost if pv is not None else 0
        can_apply = ready_n > 0 and game.prep
        apply_btn = pg.Rect(panel_x + close_w + cta_gap, cta_y, apply_w, cta_h)
        if can_apply:
            game.buttons.append((apply_btn, "apply"))
        a_hover = apply_btn.collidepoint(game.mouse) and can_apply
        draw_button(
            s,
            apply_btn,
            "一键套用" if can_apply else "无可建项",
            style="main",
            hover=a_hover,
            enabled=can_apply,
            icon="check",
            badge=f"{ready_n}座 · {cost_n}金" if can_apply else None,
            font_size=17,
        )
        if apply_btn.collidepoint(game.mouse):
            hover_tip = (
                "按当前预算一键落地蓝图（Z 可整组撤销）" if can_apply else "当前无可建造的蓝图空位",
                game.mouse,
                GOLD,
            )

        if hover_tip is not None:
            draw_tooltip(s, hover_tip[0], hover_tip[1], accent=hover_tip[2])

    def _draw_map(
        self, game: "Game", pv: BlueprintPreview
    ) -> tuple[str, tuple[int, int], str] | None:
        """在左侧棋盘叠加半透明幽灵塔预览，并在悬停幽灵格时绘制射程覆盖与 tooltip。"""
        import pygame as pg

        from .art import COLORS, CYAN, GOLD, MUTED, RED, TEAL, H, center, dot, ln, rect, tower, txt
        from .config import dist

        s, m = game.s, game.metrics
        cell_px = m.cell
        half = m.half
        icon_r = max(10, round(18 * m.scale))
        tile_tip: tuple[str, tuple[int, int], str] | None = None
        hovered_range: tuple[Cell, int] | None = None
        for item in pv.items:
            cx, cy = center(item.cell, m)
            tile_rect = pg.Rect(cx - half + 1, cy - half + 1, cell_px - 1, cell_px - 1)
            if tile_rect.collidepoint(game.mouse) and item.kind < 3:
                hovered_range = (item.cell, item.kind)
                break
        if hovered_range is not None:
            h_cell, h_kind = hovered_range
            eff_r = game.current_modifier.effective_radius(TOWERS[h_kind].radius)
            cover = pg.Surface((cell_px - 1, cell_px - 1), pg.SRCALPHA)
            rect(cover, (*pg.Color(COLORS[h_kind])[:3], 36), (0, 0, cell_px - 1, cell_px - 1), 4)
            for q in game.terrain.ground:
                if dist(h_cell, q) <= eff_r:
                    qx, qy = center(q, m)
                    s.blit(cover, (qx - half + 1, qy - half + 1))

        for item in pv.items:
            cx, cy = center(item.cell, m)
            left, top = cx - half + 1, cy - half + 1
            size = cell_px - 1
            tile_rect = pg.Rect(left, top, size, size)
            if item.status == "existing":
                rect(s, CYAN, tile_rect, 5, 1)
                dot(s, CYAN, (left + size - 6, top + 6), 4)
                if tile_rect.collidepoint(game.mouse):
                    tile_tip = (f"{TOWERS[item.kind].name} {item.cell} · 已有", game.mouse, CYAN)
                continue

            outline = (
                TEAL if item.status == "ready" else GOLD if item.status == "unaffordable" else RED
            )
            rgb = pg.Color(outline)[:3]
            ghost = pg.Surface((size, size), pg.SRCALPHA)
            rect(ghost, (*rgb, 48), (0, 0, size, size), 6)
            tower(ghost, size // 2, size // 2, item.kind, icon_r)
            ghost.set_alpha(192 if item.status == "ready" else 158)
            s.blit(ghost, (left, top))
            rect(s, outline, tile_rect, 6, 2)
            if item.status == "blocked":
                pad = max(5, round(8 * m.scale))
                ln(s, RED, (left + pad, top + pad), (left + size - pad, top + size - pad), 2)
                ln(s, RED, (left + size - pad, top + pad), (left + pad, top + size - pad), 2)

            if tile_rect.collidepoint(game.mouse):
                tname = TOWERS[item.kind].name
                if item.status == "ready":
                    tile_tip = (f"{tname} {item.cell} · 可建（{item.cost} 金）", game.mouse, TEAL)
                elif item.status == "unaffordable":
                    tile_tip = (
                        f"{tname} {item.cell} · 金币不足（需 {item.cost} 金）",
                        game.mouse,
                        GOLD,
                    )
                else:
                    tile_tip = (f"{tname} {item.cell} · 冲突：{item.reason}", game.mouse, RED)

        # 极简棋盘底栏图例（紧贴 770 面板底边下方）
        legend_y = H - 16
        for lx, col, name in (
            (32, TEAL, "可建"),
            (108, GOLD, "不足"),
            (184, RED, "冲突"),
            (260, CYAN, "已有"),
        ):
            dot(s, col, (lx, legend_y), 5)
            txt(s, name, lx + 11, legend_y, 14, MUTED)
        txt(s, pv.blueprint.name, 724, legend_y, 14, GOLD, True, "right", 340, ellipsis=True)
        return tile_tip
