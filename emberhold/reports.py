"""战报持久化。回放帧保留在内存中，磁盘只保存复核决策需要的关键信息。"""

import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .agent import DEFAULT_AI_MODE, Decision, validate_ai_mode
from .config import (
    CLASSIC_SPEC,
    DEFAULT_DIFFICULTY,
    HP,
    MAX_RALLY_GROUPS,
    MAX_SPAWN_DELAY,
    TOWERS,
    UNITS,
    Board,
    Cell,
    FireGate,
    MapSpec,
    Order,
    Team,
    compact_order,
    get_difficulty_profile,
    get_map_spec,
    normalize_order,
    validate_difficulty,
)
from .modifiers import get_modifier
from .rules import connected, price, valid_tower_spacing, validate
from .simulation import Field, Result
from .terrain import MapLayout, build_map, default_map


@dataclass
class Battle:
    """锁定后的建筑、战前资源和战后结果。opening 另存本轮第一次建造前的状态。"""

    board: Board
    hp: int
    cash: int
    decision: Decision
    result: Result
    opening: tuple[Board, int]
    rocks: tuple[Cell, ...] | None = None
    modifier: str = "none"
    seed: int | None = None
    map_key: str = CLASSIC_SPEC.key
    difficulty: str = DEFAULT_DIFFICULTY
    ai_mode: str = DEFAULT_AI_MODE


def fire_summary(battle: Battle) -> str:
    """从实际战斗帧提取首次引火、待命拍数和放行后的突破。未下达条件命令返回空串。"""
    orders = [normalize_order(raw) for raw in battle.decision.team]
    gates = [o.gate for o in orders if o.gate]
    if not gates:
        return ""
    leads = {uid for g in gates for uid in (g.lead, g.reserve) if uid >= 0}
    watched = {p for g in gates for p in g.towers}
    waits = 0
    released = set()
    breaches = 0
    first = ""
    backup = timeout = False
    for tick, frame in enumerate(battle.result.frames):
        fired = set()
        for pos, uid, _, _ in frame.shots:
            if pos in fired:
                continue  # 同一炮的其余命中是溅射。
            fired.add(pos)
            if pos in watched and uid in leads and not first:
                first = (
                    f"T{tick} {TOWERS[battle.board[pos]].name}击中{UNITS[orders[uid].kind].name}"
                )
        waits += int(any(reason == "等待火力间隙" for _, reason in frame.signals))
        for uid, reason in frame.signals:
            if reason == "趁装填推进":
                released.add(uid)
            elif reason == "补派先锋":
                backup = True
            elif reason == "超时推进":
                timeout = True
        breaches += sum(uid in released for uid, _ in frame.events)
    source = first or ("其他目标引火" if released else "未诱发放行")
    if backup:
        source += " · 补派"
    if timeout:
        source += " · 超时"
    return f"{source} · 等 {waits} 拍 · 放行 {len(released)} 人 · 突破 {breaches} 人"


def report_folder() -> Path:
    """返回源码根目录或打包程序旁的战报目录。只计算路径，不创建目录。"""
    root = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1]
    )
    return root / "reports" / "v2"


def serialize_history(
    history: list[Battle],
    *,
    ai_mode_override: str | None = None,
) -> list[dict[str, object]]:
    """将对战历史列表编码为可 JSON 序列化的战报条目列表。

    经典默认配置下严格输出原有 15 字段；仅在非默认地图、难度、随机地形、波次词条
    或非默认 AI 档位时追加可选字段。
    """
    override = validate_ai_mode(ai_mode_override) if ai_mode_override is not None else None

    def orders(team: Team) -> list[dict]:
        """坐标元组由 JSON 编码为数组，仅在存在延迟、集结或条件指令时追加可选字段。"""
        items: list[dict] = []
        for raw in team:
            order = normalize_order(raw)
            row: dict[str, object] = dict(rules=2, unit=UNITS[order.kind].name, path=order.path)
            if order.delay:
                row["delay"] = order.delay
            if order.rally:
                row["rally"] = order.rally
            if order.gate:
                row["gate"] = order.gate._asdict()
            items.append(row)
        return items

    data: list[dict[str, object]] = []
    for w, battle in enumerate(history):
        decision = battle.decision
        difficulty = validate_difficulty(battle.difficulty)
        expected_ai = get_difficulty_profile(difficulty).ai_mode
        ai_mode = override if override is not None else validate_ai_mode(battle.ai_mode)
        spec = get_map_spec(battle.map_key, difficulty)
        mod = get_modifier(battle.modifier)
        # 波次在文件里从 1 开始。记录预演和实战两栏，方便排查两者不一致的问题。
        entry: dict[str, object] = dict(
            wave=w + 1,
            hp=battle.hp,
            coins=battle.cash,
            towers=[(p, TOWERS[k].name) for p, k in battle.board.items()],
            budget=mod.effective_budget(w, spec.budget),
            orders=orders(decision.team),
            cost=price(decision.team, mod),
            forecast=decision.forecast,
            actual=battle.result.damage,
            remaining=battle.hp - battle.result.damage,
            comparison=orders(decision.rival),
            comparison_damage=decision.alternative,
            evaluated=decision.count,
            paths=decision.paths,
            ms=decision.ms,
        )
        if spec.key != CLASSIC_SPEC.key:
            entry["map"] = spec.key
        if difficulty != DEFAULT_DIFFICULTY:
            entry["difficulty"] = difficulty
        if ai_mode != expected_ai:
            entry["ai_mode"] = ai_mode
        if battle.seed is not None:
            entry["seed"] = battle.seed
        if battle.rocks is not None and frozenset(battle.rocks) != spec.classic_rocks:
            entry["rocks"] = [list(cell) for cell in sorted(battle.rocks)]
        if not mod.is_none:
            entry["modifier"] = mod.key
        data.append(entry)
    return data


def save(history: list[Battle], folder: Path | None = None) -> Path:
    """终局写入 UTF-8 文件。源码模式跟随仓库根目录，打包后跟随可执行文件。

    经典无词条对局严格输出原有 15 字段；启用随机地形、波次词条或非默认 AI 档位时，
    追加可选字段（seed、rocks、modifier、ai_mode），供 load() 完整重建校验。
    """
    if folder is None:
        folder = report_folder()
    folder.mkdir(parents=True, exist_ok=True)
    data = serialize_history(history)
    output = folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    return output


def deserialize_history(raw_data: object, *, allow_empty: bool = False) -> list[Battle]:
    """校验已解析的战报 JSON 对象列表，并通过确定性模拟重建 Battle 回放历史。"""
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

    def parse_terrain(entry: dict, wave_no: int) -> tuple[MapLayout, int | None, str]:
        raw_map = entry.get("map", CLASSIC_SPEC.key)
        if raw_map is None:
            raw_map = CLASSIC_SPEC.key
        raw_diff = entry.get("difficulty", DEFAULT_DIFFICULTY)
        if raw_diff is None:
            raw_diff = DEFAULT_DIFFICULTY
        difficulty = validate_difficulty(raw_diff)
        spec: MapSpec = get_map_spec(raw_map, difficulty)
        raw_seed = entry.get("seed")
        if raw_seed is not None and type(raw_seed) is not int:
            raise ValueError(f"第 {wave_no} 波 seed 必须是整数")
        if "rocks" not in entry or entry["rocks"] is None:
            return default_map(spec), raw_seed, difficulty
        raw_rocks = entry["rocks"]
        if not isinstance(raw_rocks, list):
            raise ValueError(f"第 {wave_no} 波 rocks 必须是列表")
        parsed: list[Cell] = []
        seen: set[Cell] = set()
        for idx, item in enumerate(raw_rocks):
            cell = parse_cell(item, f"第 {wave_no} 波 rocks[{idx}]")
            if cell in seen:
                raise ValueError(f"第 {wave_no} 波 rocks 包含重复坐标: {cell}")
            seen.add(cell)
            parsed.append(cell)
        return build_map(parsed, seed=raw_seed, spec=spec), raw_seed, difficulty

    def parse_board(raw: object, wave_no: int, terrain: MapLayout) -> Board:
        if not isinstance(raw, list):
            raise ValueError(f"第 {wave_no} 波 towers 必须是列表")
        spec = terrain.spec
        board: Board = {}
        barricades = 0
        for idx, item in enumerate(raw):
            label = f"第 {wave_no} 波 towers[{idx}]"
            if not isinstance(item, list) or len(item) != 2:
                raise ValueError(f"{label} 必须是 [坐标, 建筑名]")
            cell = parse_cell(item[0], f"{label}[0]")
            name = item[1]
            if not isinstance(name, str) or name not in tower_ids:
                raise ValueError(f"{label} 包含未知建筑: {name!r}")
            if cell not in terrain.buildable or cell in board:
                raise ValueError(f"{label} 位置不可建造或重复: {cell}")
            kind = tower_ids[name]
            if kind == 3:
                barricades += 1
                if barricades > spec.max_barricades:
                    raise ValueError(f"第 {wave_no} 波路障数量超过上限 {spec.max_barricades}")
            board[cell] = kind
        if not valid_tower_spacing(board):
            raise ValueError(f"第 {wave_no} 波防线违反攻击塔 8 邻禁贴规则")
        if not connected(set(board), terrain=terrain):
            raise ValueError(
                f"第 {wave_no} 波防线未满足入口全连通与 {spec.min_disjoint_paths} 条不共格通路约束"
            )
        return board

    def parse_team(
        raw: object,
        board: Board,
        wave_idx: int,
        label: str,
        terrain: MapLayout,
        mod_key: str,
    ) -> Team:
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
            raw_delay = order.get("delay", 0)
            delay = (
                0
                if raw_delay is None
                else require_int(raw_delay, f"{item_label}.delay", 0, MAX_SPAWN_DELAY)
            )
            raw_rally = order.get("rally", 0)
            rally = (
                0
                if raw_rally is None
                else require_int(raw_rally, f"{item_label}.rally", 0, MAX_RALLY_GROUPS)
            )
            if type(order.get("rules")) is not int or order["rules"] != 2:
                raise ValueError(f"{item_label} 战报版本不兼容，请使用新版战报")
            if "gate" not in order:
                entries.append(compact_order(unit_ids[name], path, delay, rally))
                continue
            gate = order["gate"]
            if not isinstance(gate, dict) or set(gate) != set(FireGate._fields):
                raise ValueError(f"{item_label} 条件指令格式错误")
            towers = gate["towers"]
            if not isinstance(towers, (list, tuple)) or not 1 <= len(towers) <= 2:
                raise ValueError("观察塔数量无效")
            control = FireGate(
                require_int(gate["step"], "等待位置", 0, len(path) - 2),
                tuple(parse_cell(pos, "观察塔") for pos in towers),
                require_int(gate["lead"], "先锋", 0, len(raw) - 1),
                require_int(gate["reserve"], "预备兵", -1, len(raw) - 1),
                require_int(gate["window"], "安全拍数", 1, 6),
                require_int(gate["timeout"], "等待上限", 1, 6),
            )
            entries.append(Order(unit_ids[name], path, delay, rally, control))
        team = tuple(entries)
        try:
            validate(board, wave_idx, team, terrain=terrain, modifier=get_modifier(mod_key))
        except ValueError as exc:
            raise ValueError(f"第 {wave_no} 波 {label} 非法: {exc}") from exc
        return team

    if not isinstance(raw_data, list):
        raise ValueError("战报顶层必须是非空列表")
    if not raw_data:
        if allow_empty:
            return []
        raise ValueError("战报顶层必须是非空列表")

    history: list[Battle] = []
    prev_remaining: int | None = None
    match_map_key: str | None = None
    match_difficulty: str | None = None
    match_ai_mode: str | None = None
    match_rocks: frozenset[Cell] | None = None
    match_seed: int | None = None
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

        terrain, wave_seed, wave_difficulty = parse_terrain(entry, wave_no)
        default_ai_mode = get_difficulty_profile(wave_difficulty).ai_mode
        raw_ai_mode = entry.get("ai_mode", default_ai_mode)
        if raw_ai_mode is None:
            raw_ai_mode = default_ai_mode
        wave_ai_mode = validate_ai_mode(raw_ai_mode)
        spec = terrain.spec
        if match_rocks is None:
            match_map_key = spec.key
            match_difficulty = wave_difficulty
            match_ai_mode = wave_ai_mode
            match_rocks = terrain.rocks
            match_seed = wave_seed
            if len(raw_data) > len(spec.budget):
                raise ValueError(
                    f"战报顶层列表长度超出地图 {spec.key!r} 总波数上限 {len(spec.budget)}: {len(raw_data)}"
                )
        else:
            if spec.key != match_map_key:
                raise ValueError(f"第 {wave_no} 波地图类型与前序波次不一致")
            if wave_difficulty != match_difficulty:
                raise ValueError(f"第 {wave_no} 波难度档位与前序波次不一致")
            if wave_ai_mode != match_ai_mode:
                raise ValueError(f"第 {wave_no} 波 AI 策略档位与前序波次不一致")
            if terrain.rocks != match_rocks:
                raise ValueError(f"第 {wave_no} 波地形岩石布局与前序波次不一致")
            if wave_seed != match_seed:
                raise ValueError(f"第 {wave_no} 波随机种子与前序波次不一致")

        raw_mod = entry.get("modifier", "none")
        if raw_mod is None:
            raw_mod = "none"
        mod = get_modifier(raw_mod)
        if w < mod.min_wave:
            raise ValueError(f"第 {wave_no} 波不允许出现词条 {mod.key!r}")

        hp = require_int(entry["hp"], f"第 {wave_no} 波 hp", 1, HP)
        if prev_remaining is not None and hp != prev_remaining:
            raise ValueError(f"第 {wave_no} 波 hp={hp} 与上一波剩余 {prev_remaining} 不一致")
        cash = require_int(entry["coins"], f"第 {wave_no} 波 coins", 0)
        budget = require_int(entry["budget"], f"第 {wave_no} 波 budget", 0)
        expected_budget = mod.effective_budget(w, spec.budget)
        if budget != expected_budget:
            raise ValueError(f"第 {wave_no} 波预算 {budget} 与当前配置 {expected_budget} 不一致")
        board = parse_board(entry["towers"], wave_no, terrain)
        team = parse_team(entry["orders"], board, w, "orders", terrain, mod.key)
        rival = parse_team(entry["comparison"], board, w, "comparison", terrain, mod.key)
        cost = require_int(entry["cost"], f"第 {wave_no} 波 cost", 0)
        expected_cost = price(team, mod)
        if cost != expected_cost:
            raise ValueError(f"第 {wave_no} 波 cost={cost} 与实际造价 {expected_cost} 不一致")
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

        field = Field(board, terrain=terrain, modifier=mod)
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
        saved_rocks = None if terrain.is_classic else tuple(sorted(terrain.rocks))
        history.append(
            Battle(
                board,
                hp,
                cash,
                decision,
                result,
                (dict(board), cash),
                rocks=saved_rocks,
                modifier=mod.key,
                seed=wave_seed,
                map_key=spec.key,
                difficulty=wave_difficulty,
                ai_mode=wave_ai_mode,
            )
        )
        prev_remaining = remaining
    return history


def load(path: Path | str) -> list[Battle]:
    """读取并校验终局或阶段性战报 JSON，通过确定性模拟重建回放帧。

    输入为 save() 生成的 UTF-8 JSON 文件路径。支持规则 v2 经典 15 字段格式以及包含可选
    seed / rocks / modifier / ai_mode 的战报。所有字段校验均采用严格类型检查
    （拒绝以 bool 冒充 int），并核验地形连通、路障上限、编队合法性与重算损血一致。
    若文件不存在将抛出 FileNotFoundError；内容格式、规则或数值不一致时抛出
    ValueError（含 JSONDecodeError / UnicodeDecodeError）。

    边界说明：存档不含建造前的 opening 快照，还原后的 Battle.opening 仅以锁定态
    (dict(board), cash) 独立副本填充，仅供只读回放与复盘，不应直接用于重试本波。
    """
    raw_data = json.loads(Path(path).read_text(encoding="utf8"))
    return deserialize_history(raw_data, allow_empty=False)
