"""对局存档与读档模块。支持自动存档与 3 个手动槽位，采用原子写入与严格确定性校验。"""

import json
import os
import tempfile
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from .agent import validate_ai_mode
from .config import (
    CLASSIC_SPEC,
    DEFAULT_DIFFICULTY,
    HP,
    TOWERS,
    Board,
    Cell,
    get_difficulty_profile,
    get_map_spec,
    validate_difficulty,
)
from .modifiers import NONE_MODIFIER, get_modifier, roll_modifiers
from .reports import Battle, deserialize_history, serialize_history
from .rules import connected, valid_tower_spacing
from .settings import userdata_folder
from .terrain import MapLayout, build_map, default_map, generate_map

AUTOSAVE_SLOT = "autosave"
MANUAL_SLOTS: tuple[str, ...] = ("slot_1", "slot_2", "slot_3")
ALL_SLOTS: tuple[str, ...] = (AUTOSAVE_SLOT, *MANUAL_SLOTS)
SAVE_VERSION = 2
VALID_MODES: tuple[str, ...] = ("prep", "play", "report")


@dataclass(frozen=True)
class SaveSummary:
    """单个存档槽位的展示摘要；文件损坏时标记 corrupted=True 且不崩溃。"""

    slot: str
    exists: bool
    corrupted: bool
    saved_at: str
    map_key: str
    difficulty: str
    ai_mode: str
    classic: bool
    seed: int | None
    wave: int
    total_waves: int
    hp: int
    cash: int
    error: str = ""


@dataclass
class SaveState:
    """经完整校验后的可恢复对局快照。"""

    map_key: str
    difficulty: str
    ai_mode: str
    classic: bool
    seed: int | None
    rocks: tuple[Cell, ...] | None
    board: Board
    cash: int
    hp: int
    history: list[Battle]
    saved_at: str
    mode: str = "prep"
    index: int = 0


def saves_folder(folder: Path | None = None) -> Path:
    """返回存档目录路径（默认 <userdata>/saves）。只计算路径，不创建目录。"""
    return userdata_folder() / "saves" / "v2" if folder is None else Path(folder)


def _slot_path(slot: str, folder: Path | None = None) -> Path:
    if not isinstance(slot, str) or slot not in ALL_SLOTS:
        raise ValueError(f"未知存档槽位: {slot!r}，可选值为 {', '.join(ALL_SLOTS)}")
    return saves_folder(folder) / f"{slot}.json"


def _require_int(value: object, label: str, minimum: int = 0, maximum: int | None = None) -> int:
    if type(value) is not int:
        raise ValueError(f"{label} 必须是整数")
    if value < minimum or (maximum is not None and value > maximum):
        bound = f"[{minimum}, {maximum}]" if maximum is not None else f">= {minimum}"
        raise ValueError(f"{label} 超出范围 {bound}: {value}")
    return value


def _parse_cell(raw: object, label: str) -> Cell:
    if not isinstance(raw, list) or len(raw) != 2:
        raise ValueError(f"{label} 必须是二元坐标数组")
    return (_require_int(raw[0], f"{label}[0]"), _require_int(raw[1], f"{label}[1]"))


def _parse_board(raw: object, terrain: MapLayout) -> Board:
    if not isinstance(raw, list):
        raise ValueError("存档棋盘 board 必须是列表")
    tower_ids = {tower.name: idx for idx, tower in enumerate(TOWERS)}
    spec = terrain.spec
    board: Board = {}
    barricades = 0
    for idx, item in enumerate(raw):
        label = f"存档棋盘 board[{idx}]"
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError(f"{label} 必须是 [坐标, 建筑名]")
        cell = _parse_cell(item[0], f"{label}[0]")
        name = item[1]
        if not isinstance(name, str) or name not in tower_ids:
            raise ValueError(f"{label} 包含未知建筑: {name!r}")
        if cell not in terrain.buildable or cell in board:
            raise ValueError(f"{label} 位置不可建造或重复: {cell}")
        kind = tower_ids[name]
        if kind == 3:
            barricades += 1
            if barricades > spec.max_barricades:
                raise ValueError(f"存档路障数量超过上限 {spec.max_barricades}")
        board[cell] = kind
    if not valid_tower_spacing(board):
        raise ValueError("存档防线违反攻击塔 8 邻禁贴规则")
    if not connected(set(board), terrain=terrain):
        raise ValueError(f"存档防线未满足入口全连通与 {spec.min_disjoint_paths} 条不共格通路约束")
    return board


def save_match(game, slot: str = AUTOSAVE_SLOT, folder: Path | None = None) -> Path:
    """将当前活动对局状态原子写入指定存档槽位并返回文件路径。"""
    target = _slot_path(slot, folder)
    target.parent.mkdir(parents=True, exist_ok=True)

    difficulty = validate_difficulty(game.difficulty)
    spec = get_map_spec(game.map_key, difficulty)
    default_ai = get_difficulty_profile(difficulty).ai_mode
    raw_game_ai = getattr(game, "ai_mode", default_ai)
    ai_mode = validate_ai_mode(default_ai if raw_game_ai is None else raw_game_ai)
    classic = bool(game.classic)
    seed = None if classic else game.seed
    if seed is not None and type(seed) is not int:
        raise ValueError(f"存档随机种子必须是整数或 None: {seed!r}")

    saved_at = datetime.now().isoformat(timespec="seconds")
    rocks = None if game.terrain.is_classic else [list(cell) for cell in sorted(game.terrain.rocks)]
    board_entries = [[list(cell), TOWERS[kind].name] for cell, kind in sorted(game.board.items())]
    mode = game.mode if game.mode in VALID_MODES else "prep"
    index = int(game.index)
    history_entries = serialize_history(list(game.history), ai_mode_override=ai_mode)

    payload: dict[str, object] = {
        "version": SAVE_VERSION,
        "saved_at": saved_at,
        "map_key": spec.key,
        "difficulty": difficulty,
        "ai_mode": ai_mode,
        "classic": classic,
        "seed": seed,
        "rocks": rocks,
        "board": board_entries,
        "cash": int(game.cash),
        "hp": int(game.hp),
        "mode": mode,
        "index": index,
        "history": history_entries,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf8",
            dir=target.parent,
            prefix=f".{slot}-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise
    return target


def load_match(slot: str = AUTOSAVE_SLOT, folder: Path | None = None) -> SaveState:
    """读取并严格校验指定槽位存档；缺失抛 FileNotFoundError，损坏或非法抛 ValueError。"""
    path = _slot_path(slot, folder)
    if not path.exists():
        raise FileNotFoundError(f"存档槽位 {slot} 不存在: {path}")
    try:
        raw_text = path.read_text(encoding="utf8")
        raw = json.loads(raw_text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"存档 {slot} 文件损坏，无法解析 JSON: {exc}") from exc

    if not isinstance(raw, dict):
        raise ValueError("存档顶层必须是 JSON 对象")

    if raw.get("version") != SAVE_VERSION or type(raw.get("version")) is not int:
        raise ValueError("存档版本不兼容，请开始新对局")

    saved_at = raw.get("saved_at", "")
    if not isinstance(saved_at, str):
        raise ValueError("存档时间 saved_at 必须是字符串")

    raw_map = raw.get("map_key", CLASSIC_SPEC.key)
    raw_diff = raw.get("difficulty", DEFAULT_DIFFICULTY)
    difficulty = validate_difficulty(raw_diff)
    spec = get_map_spec(raw_map, difficulty)
    default_ai = get_difficulty_profile(difficulty).ai_mode
    raw_ai = raw.get("ai_mode", default_ai)
    if raw_ai is None:
        raw_ai = default_ai
    ai_mode = validate_ai_mode(raw_ai)

    raw_classic = raw.get("classic")
    if not isinstance(raw_classic, bool):
        raise ValueError("存档字段 classic 必须是布尔值")
    classic = raw_classic

    raw_seed = raw.get("seed")
    if raw_seed is not None and type(raw_seed) is not int:
        raise ValueError("存档字段 seed 必须是整数或 null")
    if classic and raw_seed is not None:
        raise ValueError("经典模式存档不能包含随机种子")

    raw_rocks = raw.get("rocks")
    if raw_rocks is None:
        if classic or raw_seed is None:
            terrain = default_map(spec)
        else:
            terrain = generate_map(raw_seed, spec=spec)
    else:
        if not isinstance(raw_rocks, list):
            raise ValueError("存档字段 rocks 必须是列表或 null")
        parsed_rocks: list[Cell] = []
        seen_rocks: set[Cell] = set()
        for idx, item in enumerate(raw_rocks):
            cell = _parse_cell(item, f"存档 rocks[{idx}]")
            if cell in seen_rocks:
                raise ValueError(f"存档 rocks 包含重复坐标: {cell}")
            seen_rocks.add(cell)
            parsed_rocks.append(cell)
        terrain = build_map(parsed_rocks, seed=raw_seed, spec=spec)
        if classic and not terrain.is_classic:
            raise ValueError("经典模式存档不能包含自定义岩石布局")

    board = _parse_board(raw.get("board"), terrain)
    cash = _require_int(raw.get("cash"), "存档金币 cash", 0)
    hp = _require_int(raw.get("hp"), "存档炉心生命 hp", 0, HP)

    mode = raw.get("mode", "prep")
    if not isinstance(mode, str) or mode not in VALID_MODES:
        raise ValueError(f"存档阶段 mode 非法: {mode!r}")
    index = _require_int(raw.get("index", 0), "存档波次下标 index", 0)

    if "history" not in raw or not isinstance(raw["history"], list):
        raise ValueError("存档历史 history 必须是列表")
    history = deserialize_history(raw["history"], allow_empty=True)

    # 正式对局的每一波开局都由上一波锁定棋盘、余额及唯一一次收入决定。
    # 仅在完整存档恢复时重建，独立战报仍为只读锁定态。
    opening = ({}, spec.start_cash)

    def check_balance(locked: Board, coins: int) -> None:
        # 出售返还六成。反复买卖只会损失金币，余额不得超过逐格净变动的上限。
        prior, maximum = opening
        maximum += sum(TOWERS[k].cost * 3 // 5 for pos, k in prior.items() if locked.get(pos) != k)
        maximum -= sum(TOWERS[k].cost for pos, k in locked.items() if prior.get(pos) != k)
        if coins > maximum:
            raise ValueError("存档金币超出波初可用余额")

    for battle in history:
        check_balance(battle.board, battle.cash)
        battle.opening = opening
        earned = spec.income + get_modifier(battle.modifier).effective_bonus_income(spec)
        opening = (dict(battle.board), battle.cash + earned)
    if history and (len(history) == len(spec.budget) or hp == 0):
        if board != history[-1].board or cash != history[-1].cash:
            raise ValueError("终局防线或金币与战报不一致")
    else:
        check_balance(board, cash)
    if not history:
        if hp <= 0:
            raise ValueError("未结算任何波次的存档炉心生命必须大于 0")
        if mode != "prep":
            raise ValueError("未结算任何波次的存档只能处于布防阶段")
        if index != 0:
            raise ValueError(f"未结算波次时存档下标 index 必须为 0，实际为 {index}")
    else:
        last = history[-1]
        if last.map_key != spec.key:
            raise ValueError("存档地图与历史波次记录不一致")
        if last.difficulty != difficulty:
            raise ValueError("存档难度与历史波次记录不一致")
        if last.ai_mode != ai_mode:
            raise ValueError("存档 AI 策略档位与历史波次记录不一致")
        if last.seed != raw_seed:
            raise ValueError("存档随机种子与历史波次记录不一致")
        last_rocks = spec.classic_rocks if last.rocks is None else frozenset(last.rocks)
        if last_rocks != terrain.rocks:
            raise ValueError("存档地形岩石布局与历史波次记录不一致")
        expected_hp = last.hp - last.result.damage
        if hp != expected_hp:
            raise ValueError(f"存档炉心生命 {hp} 与历史结算剩余生命 {expected_hp} 不一致")
        if mode in ("play", "report"):
            if not 0 <= index < len(history):
                raise ValueError(f"存档浏览下标 index={index} 超出历史波数范围 [0, {len(history)})")
        else:
            if hp <= 0 or len(history) >= len(spec.budget):
                raise ValueError("已结束的对局存档不能处于布防阶段")
            if index > len(history):
                raise ValueError(f"存档下标 index={index} 超出合法范围 [0, {len(history)}]")

    saved_rocks = None if terrain.is_classic else tuple(sorted(terrain.rocks))
    return SaveState(
        map_key=spec.key,
        difficulty=difficulty,
        ai_mode=ai_mode,
        classic=classic,
        seed=raw_seed,
        rocks=saved_rocks,
        board=board,
        cash=cash,
        hp=hp,
        history=history,
        saved_at=saved_at,
        mode=mode,
        index=index,
    )


def list_saves(folder: Path | None = None) -> list[SaveSummary]:
    """扫描全部 4 个存档槽位并返回摘要；单个槽位损坏时捕获为 corrupted=True。"""
    summaries: list[SaveSummary] = []
    for slot in ALL_SLOTS:
        try:
            state = load_match(slot, folder=folder)
        except FileNotFoundError:
            summaries.append(
                SaveSummary(
                    slot=slot,
                    exists=False,
                    corrupted=False,
                    saved_at="",
                    map_key="",
                    difficulty="",
                    ai_mode="",
                    classic=False,
                    seed=None,
                    wave=0,
                    total_waves=0,
                    hp=0,
                    cash=0,
                    error="",
                )
            )
        except (ValueError, OSError) as exc:
            summaries.append(
                SaveSummary(
                    slot=slot,
                    exists=True,
                    corrupted=True,
                    saved_at="",
                    map_key="",
                    difficulty="",
                    ai_mode="",
                    classic=False,
                    seed=None,
                    wave=0,
                    total_waves=0,
                    hp=0,
                    cash=0,
                    error=str(exc),
                )
            )
        else:
            spec = get_map_spec(state.map_key, state.difficulty)
            total_waves = len(spec.budget)
            if state.mode == "prep" and state.hp > 0:
                wave = min(len(state.history) + 1, total_waves)
            else:
                wave = max(1, len(state.history))
            summaries.append(
                SaveSummary(
                    slot=slot,
                    exists=True,
                    corrupted=False,
                    saved_at=state.saved_at,
                    map_key=state.map_key,
                    difficulty=state.difficulty,
                    ai_mode=state.ai_mode,
                    classic=state.classic,
                    seed=state.seed,
                    wave=wave,
                    total_waves=total_waves,
                    hp=state.hp,
                    cash=state.cash,
                    error="",
                )
            )
    return summaries


def delete_save(slot: str, folder: Path | None = None) -> bool:
    """删除指定槽位存档；文件存在并成功删除返回 True，不存在返回 False。"""
    path = _slot_path(slot, folder)
    if not path.exists():
        return False
    path.unlink()
    return True


def apply_save(game, state: SaveState) -> None:
    """将已校验的 SaveState 完整恢复到 Game 实例，并清理撤销栈与态势缓存。"""
    from .art import background, grid_metrics

    difficulty = validate_difficulty(state.difficulty)
    spec = get_map_spec(state.map_key, difficulty)
    ai_mode = validate_ai_mode(state.ai_mode)

    if state.rocks is not None:
        terrain = build_map(state.rocks, seed=state.seed, spec=spec)
    elif state.classic or state.seed is None:
        terrain = default_map(spec)
    else:
        terrain = generate_map(state.seed, spec=spec)

    if state.classic or state.seed is None:
        modifiers = (NONE_MODIFIER,) * len(spec.budget)
    else:
        modifiers = roll_modifiers(state.seed, waves=len(spec.budget))

    game.difficulty = difficulty
    game._modal_difficulty = difficulty
    game.map_key = spec.key
    game._modal_map_key = spec.key
    game.ai_mode = ai_mode
    game._modal_ai_mode = ai_mode
    game.classic = bool(state.classic)
    game.seed = None if game.classic else state.seed
    game.terrain = terrain
    game.modifiers = modifiers
    game.metrics = grid_metrics(spec.size)
    game.bg = background(terrain)
    game.board = dict(state.board)
    game.cash = state.cash
    game.wave_opening = ({}, spec.start_cash)
    if state.history:
        last = state.history[-1]
        income = spec.income + get_modifier(last.modifier).effective_bonus_income(spec)
        game.wave_opening = (dict(last.board), last.cash + income)
    game.hp = state.hp
    game.history = [
        replace(
            battle,
            board=dict(battle.board),
            opening=(dict(battle.opening[0]), battle.opening[1]),
        )
        for battle in state.history
    ]

    if state.mode in ("play", "report") and game.history:
        game.mode = state.mode
        game.index = state.index
    else:
        game.mode = "prep"
        game.index = state.index if game.history else 0

    if hasattr(game, "undo") and isinstance(game.undo, list):
        game.undo.clear()
    else:
        game.undo = []
    if hasattr(game, "redo") and isinstance(game.redo, list):
        game.redo.clear()

    game.tool = 1
    game.modal = ""
    game.advisor = None
    game.message = ""
    game.alternate = False
    game.frame = 0.0
    game.paused = False
    game.failed = False
    game.pending = False
    game._defense_key = None
    game._defense_cache = None
    game._preview_key = None
    game._preview_cache = None
    game.timeline_rect = None
    game._last_sound_tick = None
    if hasattr(game, "audio") and game.audio is not None:
        game.audio.reset_playback()
