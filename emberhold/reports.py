"""战报持久化。回放帧保留在内存中，磁盘只保存复核决策需要的关键信息。"""

import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .agent import Decision
from .config import BUDGET, BUILDABLE, HP, TOWERS, UNITS, Board, Cell, Team
from .rules import connected, price, validate
from .simulation import Field, Result


@dataclass
class Battle:
    """锁定后的建筑、战前资源和战后结果。opening 另存本轮第一次建造前的状态。"""

    board: Board
    hp: int
    cash: int
    decision: Decision
    result: Result
    opening: tuple[Board, int]


def save(history: list[Battle], folder: Path | None = None) -> Path:
    """终局写入 UTF-8 文件。源码模式跟随仓库根目录，打包后跟随可执行文件。"""
    if folder is None:
        root = (
            Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[1]
        )
        folder = root / "reports"
    folder.mkdir(parents=True, exist_ok=True)

    def orders(team: Team) -> list[dict]:
        """坐标元组由 JSON 编码为数组，使用兵种名便于脱离程序直接阅读。"""
        return [dict(unit=UNITS[k].name, path=p) for k, p in team]

    data = []
    for w, battle in enumerate(history):
        decision = battle.decision
        # 波次在文件里从 1 开始。记录预演和实战两栏，方便排查两者不一致的问题。
        data.append(
            dict(
                wave=w + 1,
                hp=battle.hp,
                coins=battle.cash,
                towers=[(p, TOWERS[k].name) for p, k in battle.board.items()],
                budget=BUDGET[w],
                orders=orders(decision.team),
                cost=price(decision.team),
                forecast=decision.forecast,
                actual=battle.result.damage,
                remaining=battle.hp - battle.result.damage,
                comparison=orders(decision.rival),
                comparison_damage=decision.alternative,
                evaluated=decision.count,
                paths=decision.paths,
                ms=decision.ms,
            )
        )
    output = folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    return output


def load(path: Path | str) -> list[Battle]:
    """读取并校验终局或阶段性战报 JSON，通过确定性模拟重建回放帧。

    输入为 save() 生成的 UTF-8 JSON 文件路径。所有字段校验均采用严格类型检查
    （拒绝以 bool 冒充 int），并核验地形连通、编队合法性与重算损血一致。
    若文件不存在将抛出 FileNotFoundError；内容格式、规则或数值不一致时抛出
    ValueError（含 JSONDecodeError / UnicodeDecodeError）。

    边界说明：存档不含建造前的 opening 快照，还原后的 Battle.opening 仅以锁定态
    (dict(board), cash) 独立副本填充，仅供只读回放与复盘，不应直接用于重试本波。
    """
    required_keys = {
        "wave",
        "hp",
        "coins",
        "towers",
        "budget",
        "orders",
        "cost",
        "forecast",
        "actual",
        "remaining",
        "comparison",
        "comparison_damage",
        "evaluated",
        "paths",
        "ms",
    }
    tower_ids = {tower.name: idx for idx, tower in enumerate(TOWERS)}
    unit_ids = {unit.name: idx for idx, unit in enumerate(UNITS)}

    def require_int(value: object, label: str, minimum: int = 0, maximum: int | None = None) -> int:
        if type(value) is not int:
            raise ValueError(f"{label} 必须是整数")
        if value < minimum or (maximum is not None and value > maximum):
            bound = f"[{minimum}, {maximum}]" if maximum is not None else f">= {minimum}"
            raise ValueError(f"{label} 超出范围 {bound}: {value}")
        return value

    def parse_cell(raw: object, label: str) -> Cell:
        if not isinstance(raw, list) or len(raw) != 2:
            raise ValueError(f"{label} 必须是二元坐标数组")
        return (require_int(raw[0], f"{label}[0]"), require_int(raw[1], f"{label}[1]"))

    def parse_board(raw: object, wave_no: int) -> Board:
        if not isinstance(raw, list):
            raise ValueError(f"第 {wave_no} 波 towers 必须是列表")
        board: Board = {}
        for idx, item in enumerate(raw):
            label = f"第 {wave_no} 波 towers[{idx}]"
            if not isinstance(item, list) or len(item) != 2:
                raise ValueError(f"{label} 必须是 [坐标, 建筑名]")
            cell = parse_cell(item[0], f"{label}[0]")
            name = item[1]
            if not isinstance(name, str) or name not in tower_ids:
                raise ValueError(f"{label} 包含未知建筑: {name!r}")
            if cell not in BUILDABLE or cell in board:
                raise ValueError(f"{label} 位置不可建造或重复: {cell}")
            board[cell] = tower_ids[name]
        if not connected(set(board)):
            raise ValueError(f"第 {wave_no} 波防线未保留两条互不重合的通路")
        return board

    def parse_team(raw: object, board: Board, wave_idx: int, label: str) -> Team:
        wave_no = wave_idx + 1
        if not isinstance(raw, list) or not raw:
            raise ValueError(f"第 {wave_no} 波 {label} 必须是非空列表")
        entries = []
        for idx, order in enumerate(raw):
            item_label = f"第 {wave_no} 波 {label}[{idx}]"
            if not isinstance(order, dict):
                raise ValueError(f"{item_label} 必须是对象")
            name = order.get("unit")
            if not isinstance(name, str) or name not in unit_ids:
                raise ValueError(f"{item_label} 包含未知兵种: {name!r}")
            raw_path = order.get("path")
            if not isinstance(raw_path, list) or not raw_path:
                raise ValueError(f"{item_label}.path 必须是非空列表")
            path = tuple(
                parse_cell(cell, f"{item_label}.path[{step}]") for step, cell in enumerate(raw_path)
            )
            entries.append((unit_ids[name], path))
        team = tuple(entries)
        try:
            validate(board, wave_idx, team)
        except ValueError as exc:
            raise ValueError(f"第 {wave_no} 波 {label} 非法: {exc}") from exc
        return team

    raw_data = json.loads(Path(path).read_text(encoding="utf8"))
    if not isinstance(raw_data, list) or not 1 <= len(raw_data) <= len(BUDGET):
        raise ValueError(f"战报顶层必须是长度为 1–{len(BUDGET)} 的列表")

    history: list[Battle] = []
    prev_remaining: int | None = None
    for w, entry in enumerate(raw_data):
        wave_no = w + 1
        if not isinstance(entry, dict):
            raise ValueError(f"第 {wave_no} 波记录必须是对象")
        missing = sorted(required_keys - entry.keys())
        if missing:
            raise ValueError(f"第 {wave_no} 波缺少字段: {', '.join(missing)}")
        if prev_remaining == 0:
            raise ValueError(f"第 {w} 波炉心已归零，不应存在第 {wave_no} 波")
        if require_int(entry["wave"], f"第 {wave_no} 波 wave", 1) != wave_no:
            raise ValueError(f"第 {wave_no} 波编号不连续: {entry['wave']}")
        hp = require_int(entry["hp"], f"第 {wave_no} 波 hp", 1, HP)
        if prev_remaining is not None and hp != prev_remaining:
            raise ValueError(f"第 {wave_no} 波 hp={hp} 与上一波剩余 {prev_remaining} 不一致")
        cash = require_int(entry["coins"], f"第 {wave_no} 波 coins", 0)
        budget = require_int(entry["budget"], f"第 {wave_no} 波 budget", 0)
        if budget != BUDGET[w]:
            raise ValueError(f"第 {wave_no} 波预算 {budget} 与当前配置 {BUDGET[w]} 不一致")
        board = parse_board(entry["towers"], wave_no)
        team = parse_team(entry["orders"], board, w, "orders")
        rival = parse_team(entry["comparison"], board, w, "comparison")
        cost = require_int(entry["cost"], f"第 {wave_no} 波 cost", 0)
        if cost != price(team):
            raise ValueError(f"第 {wave_no} 波 cost={cost} 与实际造价 {price(team)} 不一致")
        forecast = require_int(entry["forecast"], f"第 {wave_no} 波 forecast", 0, hp)
        actual = require_int(entry["actual"], f"第 {wave_no} 波 actual", 0, hp)
        remaining = require_int(entry["remaining"], f"第 {wave_no} 波 remaining", 0, hp)
        alt_damage = require_int(
            entry["comparison_damage"], f"第 {wave_no} 波 comparison_damage", 0, hp
        )
        if remaining != hp - actual:
            raise ValueError(f"第 {wave_no} 波 remaining={remaining} 与 {hp - actual} 不一致")
        if forecast != actual:
            raise ValueError(f"第 {wave_no} 波预演损血 {forecast} 与实战损血 {actual} 不一致")
        if forecast < alt_damage:
            raise ValueError(f"第 {wave_no} 波预演损血 {forecast} 低于备选损血 {alt_damage}")
        count = require_int(entry["evaluated"], f"第 {wave_no} 波 evaluated", 1)
        paths = require_int(entry["paths"], f"第 {wave_no} 波 paths", 1)
        ms = require_int(entry["ms"], f"第 {wave_no} 波 ms", 0)

        field = Field(board)
        result = field.simulate(team, record=True, hp=hp)
        if result.damage != actual:
            raise ValueError(
                f"第 {wave_no} 波回放校验失败：存档损血 {actual}，重新模拟为 {result.damage}"
            )
        alt_result = field.simulate(rival, record=False, hp=hp)
        if alt_result.damage != alt_damage:
            raise ValueError(
                f"第 {wave_no} 波备选校验失败：存档损血 {alt_damage}，重新模拟为 {alt_result.damage}"
            )

        decision = Decision(team, forecast, rival, alt_damage, count, paths, ms)
        history.append(Battle(board, hp, cash, decision, result, (dict(board), cash)))
        prev_remaining = remaining
    return history
