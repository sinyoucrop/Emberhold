"""无头对局执行与多布局批量评测核心模块。只读复用既有规则与模拟器，不依赖 pygame。"""

import json
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .agent import plan, validate_ai_mode
from .config import HP, TOWERS, Board, Cell, get_difficulty_profile
from .defense_memory import prefer_less_covered
from .modifiers import NONE_MODIFIER, WaveModifier
from .reports import Battle, save
from .rules import build_error, connected, has_adjacent_attack_tower
from .simulation import Field
from .stats import MatchSummary, summarize_match
from .terrain import CLASSIC_MAP, MapLayout

# 与 scripts/balance.py 保持一致：(建筑编号, 列, 行)。
BuildStep = tuple[int, int, int]


@dataclass
class EvaluationRecord:
    """单套布防方案的无头六波评测结果。"""

    name: str
    source: str
    limit: int
    planned_buildings: int
    built_buildings: int
    final_cash: int
    pattern: tuple[str, ...]
    summary: MatchSummary
    report_path: str | None = None


def _require_int(
    value: object,
    label: str,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """严格校验整数类型与上下界，拒绝 bool 冒充 int。"""
    if type(value) is not int:
        raise ValueError(f"{label} 必须是整数，实际为 {value!r}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label} 不能小于 {minimum}，实际为 {value}")
    if maximum is not None and value > maximum:
        raise ValueError(f"{label} 不能大于 {maximum}，实际为 {value}")
    return value


def validate_spec(
    spec: Sequence[BuildStep],
    *,
    terrain: MapLayout = CLASSIC_MAP,
) -> list[BuildStep]:
    """校验购买队列的结构与坐标合法性，返回标准化后的副本列表。

    规则依据与边界条件：
    - 接受空序列（对应空地对照），但不接受字符串或字节串。
    - 每项必须为长度为 3 的 (建筑编号, 列, 行)，全部元素使用严格整数校验。
    - 建筑编号须位于 0–3；坐标须属于 terrain.buildable（不含岩石、入口、炉心与炉心护域）
      且队列内不可重复占格。
    - 仅做静态结构与位置校验，动态连通约束与路障上限在落子时由 build_error() 逐项核验。
    - 输入非法时抛出 ValueError。
    """
    if not isinstance(spec, Sequence) or isinstance(spec, (str, bytes)):
        raise ValueError("建造队列必须是序列")

    validated: list[BuildStep] = []
    seen: set[Cell] = set()
    for idx, step in enumerate(spec):
        label = f"建造队列第 {idx + 1} 项"
        if not isinstance(step, (tuple, list)) or len(step) != 3:
            raise ValueError(f"{label} 必须是长度为 3 的 (建筑编号, 列, 行)")
        kind = _require_int(step[0], f"{label}建筑编号", 0, len(TOWERS) - 1)
        x = _require_int(step[1], f"{label}列坐标")
        y = _require_int(step[2], f"{label}行坐标")
        cell = (x, y)
        if cell not in terrain.buildable:
            raise ValueError(f"{label}坐标 {cell} 不可建造")
        if cell in seen:
            raise ValueError(f"{label}坐标 {cell} 与前序建造步骤重复")
        seen.add(cell)
        validated.append((kind, x, y))
    return validated


def run_match(
    spec: Sequence[BuildStep],
    *,
    limit: int | None = None,
    record: bool = True,
    terrain: MapLayout = CLASSIC_MAP,
    modifiers: Sequence[WaveModifier] | None = None,
    seed: int | None = None,
    ai_mode: str | None = None,
) -> list[Battle]:
    """按固定购买顺序无头运行一整局（最多六波），返回标准 Battle 列表。

    规则依据与边界条件：
    - 初始状态遵循 config.HP 与 terrain.spec.start_cash；每波前按队列顺序检查资金，买不起
      队首建筑即保留金币进入战斗，不跳过队首购买后续建筑（与 scripts/balance.py 一致）。
    - 每次落子前调用 rules.build_error() 核验，不满足建造、路障上限或连通约束时抛出 ValueError。
    - 支持传入自定义 terrain、逐波 modifiers、随机 seed 与 ai_mode；ai_mode 为 None 时
      自动取 terrain.spec.difficulty 绑定的策略，并同步写入 Battle.ai_mode。
    - 仅在守住非终局波次后发放 terrain.spec.income 与本波词条额外悬赏；炉心归零即结束对局。
    - 参数非法时抛出 ValueError；若预演与实战损血出现偏差则抛出 RuntimeError。
    """
    map_spec = terrain.spec
    resolved_ai_mode = (
        get_difficulty_profile(map_spec.difficulty).ai_mode
        if ai_mode is None
        else validate_ai_mode(ai_mode)
    )
    plan_limit = map_spec.max_plans if limit is None else _require_int(limit, "推演上限 limit", 1)
    if type(record) is not bool:
        raise ValueError(f"record 必须是布尔值，实际为 {record!r}")
    if seed is not None and type(seed) is not int:
        raise ValueError(f"随机种子 seed 必须是整数或 None，实际为 {seed!r}")
    if modifiers is not None and len(modifiers) < len(map_spec.budget):
        raise ValueError(f"波次词条序列长度不能少于 {len(map_spec.budget)}")

    queue = validate_spec(spec, terrain=terrain)
    board: Board = {}
    cash = map_spec.start_cash
    hp = HP
    history: list[Battle] = []
    saved_rocks = None if terrain.is_classic else tuple(sorted(terrain.rocks))

    for wave_idx in range(len(map_spec.budget)):
        mod = modifiers[wave_idx] if modifiers is not None else NONE_MODIFIER
        opening = (dict(board), cash)
        while queue and cash >= TOWERS[queue[0][0]].cost:
            kind, x, y = queue.pop(0)
            cell = (x, y)
            error = build_error(board, cash, cell, kind, terrain=terrain)
            if error:
                raise ValueError(
                    f"第 {wave_idx + 1} 波无法在 {cell} 建造 {TOWERS[kind].name}：{error}"
                )
            board[cell] = kind
            cash -= TOWERS[kind].cost

        decision = plan(
            board,
            wave_idx,
            hp,
            limit=plan_limit,
            terrain=terrain,
            modifier=mod,
            seed=seed,
            ai_mode=resolved_ai_mode,
        )
        if wave_idx and not terrain.is_classic and resolved_ai_mode != "basic":
            decision = prefer_less_covered(decision, (b.board for b in history))
        result = Field(board, terrain=terrain, modifier=mod).simulate(
            decision.team, record=record, hp=hp
        )
        if result.damage != decision.forecast:
            raise RuntimeError(
                f"第 {wave_idx + 1} 波预演损血 {decision.forecast} 与实战损血 {result.damage} 不一致"
            )
        if decision.forecast < decision.alternative:
            raise RuntimeError(
                f"第 {wave_idx + 1} 波预演损血 {decision.forecast} 低于备选损血 {decision.alternative}"
            )

        history.append(
            Battle(
                dict(board),
                hp,
                cash,
                decision,
                result,
                opening,
                rocks=saved_rocks,
                modifier=mod.key,
                seed=seed,
                map_key=map_spec.key,
                difficulty=map_spec.difficulty,
                ai_mode=resolved_ai_mode,
            )
        )
        hp -= result.damage
        if hp <= 0:
            break
        if wave_idx + 1 < len(map_spec.budget):
            cash += map_spec.income + mod.effective_bonus_income(map_spec)

    return history


def random_layout(
    seed: int,
    count: int = 9,
    *,
    allow_barricade: bool = False,
    terrain: MapLayout = CLASSIC_MAP,
) -> list[BuildStep]:
    """按固定随机种子生成保证逐次可建的随机布防购买队列。

    规则依据与边界条件：
    - 基于 sorted(terrain.buildable) 与 random.Random(seed) 确定性洗牌，结果不受进程哈希种子影响。
    - 逐格增量校验 rules.connected()，并遵守全局路障上限 MAX_BARRICADES。
    - 默认仅采样攻击塔（0–2，与 tests/test_game.py 一致）；allow_barricade=True 时含路障。
    - 参数非法或无法在满足连通约束前提下凑齐 count 座建筑时抛出 ValueError。
    """
    seed_val = _require_int(seed, "随机种子 seed")
    count_val = _require_int(count, "建筑数量 count", 0, len(terrain.buildable))
    if type(allow_barricade) is not bool:
        raise ValueError(f"allow_barricade 必须是布尔值，实际为 {allow_barricade!r}")

    rng = random.Random(seed_val)
    candidates = sorted(terrain.buildable)
    rng.shuffle(candidates)

    placed: Board = {}
    steps: list[BuildStep] = []
    barricades = 0
    for cell in candidates:
        if len(steps) >= count_val:
            break
        if allow_barricade and barricades < terrain.spec.max_barricades:
            kind = rng.randrange(len(TOWERS))
        else:
            kind = rng.randrange(len(TOWERS) - 1)
        if kind != 3 and has_adjacent_attack_tower(placed, cell):
            if allow_barricade and barricades < terrain.spec.max_barricades:
                kind = 3
            else:
                continue
        if connected(set(placed) | {cell}, terrain=terrain):
            placed[cell] = kind
            if kind == 3:
                barricades += 1
            steps.append((kind, cell[0], cell[1]))

    if len(steps) < count_val:
        raise ValueError(f"无法在不阻断通路的前提下生成 {count_val} 座建筑")
    return steps


def load_blueprints(
    path: Path | str,
    *,
    terrain: MapLayout = CLASSIC_MAP,
) -> dict[str, list[BuildStep]]:
    """从 UTF-8 JSON 文件读取并校验一套或多套命名布防蓝图。

    输入格式为顶层非空 JSON 对象：{方案名: [[建筑编号或中文名, 列, 行], ...]}。
    允许空列表 [] 表示空地对照；拒绝空白方案名、去空白后重名方案、非整数坐标或
    未知建筑。文件不可读或为目录时抛出 OSError；编码、JSON 或内容非法时抛出 ValueError。
    """
    tower_ids = {tower.name: idx for idx, tower in enumerate(TOWERS)}
    raw_data = json.loads(Path(path).read_text(encoding="utf8"))
    if not isinstance(raw_data, dict) or not raw_data:
        raise ValueError("蓝图顶层必须是非空 JSON 对象")

    blueprints: dict[str, list[BuildStep]] = {}
    for raw_name, raw_steps in raw_data.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError(f"蓝图方案名必须是非空字符串，实际为 {raw_name!r}")
        name = raw_name.strip()
        if name in blueprints:
            raise ValueError(f"蓝图文件包含重复方案名：{name}")
        if not isinstance(raw_steps, list):
            raise ValueError(f"蓝图 {name!r} 的建造序列必须是列表")

        parsed: list[BuildStep] = []
        for idx, item in enumerate(raw_steps):
            label = f"蓝图 {name!r} 第 {idx + 1} 项"
            if not isinstance(item, list) or len(item) != 3:
                raise ValueError(f"{label} 必须是长度为 3 的数组 [建筑, 列, 行]")
            raw_kind = item[0]
            if isinstance(raw_kind, str):
                if raw_kind not in tower_ids:
                    raise ValueError(f"{label} 包含未知建筑名：{raw_kind!r}")
                kind = tower_ids[raw_kind]
            else:
                kind = _require_int(raw_kind, f"{label}建筑编号", 0, len(TOWERS) - 1)
            x = _require_int(item[1], f"{label}列坐标")
            y = _require_int(item[2], f"{label}行坐标")
            parsed.append((kind, x, y))

        blueprints[name] = validate_spec(parsed, terrain=terrain)
    return blueprints


def evaluate_layouts(
    layouts: Mapping[str, Sequence[BuildStep]],
    *,
    source: str = "custom",
    sources: Mapping[str, str] | None = None,
    limit: int | None = None,
    save_dir: Path | str | None = None,
    terrain: MapLayout = CLASSIC_MAP,
    modifiers: Sequence[WaveModifier] | None = None,
    seed: int | None = None,
    ai_mode: str | None = None,
) -> list[EvaluationRecord]:
    """批量无头评测多套布防方案，汇总整局统计并按需保存标准战报 JSON。

    规则依据与边界条件：
    - layouts 必须为非空映射；每套方案始终以 record=True 运行以确保 ticks/kills/towers 完整。
    - ai_mode 为 None 时按 terrain.spec.difficulty 自动解析，显式传入时严格遵循。
    - 若指定 save_dir，将调用既有的 reports.save() 写入战报 JSON。
    - 输入为空、方案名空白或任一方案不满足建造规则时抛出 ValueError；目录不可写时抛出 OSError。
    """
    if not isinstance(layouts, Mapping) or not layouts:
        raise ValueError("待评测的布防方案集合不能为空")
    resolved_ai_mode = (
        get_difficulty_profile(terrain.spec.difficulty).ai_mode
        if ai_mode is None
        else validate_ai_mode(ai_mode)
    )
    plan_limit = (
        terrain.spec.max_plans if limit is None else _require_int(limit, "推演上限 limit", 1)
    )
    output_dir = Path(save_dir) if save_dir is not None else None

    records: list[EvaluationRecord] = []
    for name, spec in layouts.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"方案名必须是非空字符串，实际为 {name!r}")
        validated = validate_spec(spec, terrain=terrain)
        history = run_match(
            validated,
            limit=plan_limit,
            record=True,
            terrain=terrain,
            modifiers=modifiers,
            seed=seed,
            ai_mode=resolved_ai_mode,
        )
        summary = summarize_match(history)
        pattern = tuple(
            f"{battle.result.damage}:" + "".join(str(item[0]) for item in battle.decision.team)
            for battle in history
        )
        saved_path = str(save(history, output_dir)) if output_dir is not None else None
        item_source = sources.get(name, source) if sources is not None else source
        records.append(
            EvaluationRecord(
                name=name,
                source=item_source,
                limit=plan_limit,
                planned_buildings=len(validated),
                built_buildings=len(history[-1].board),
                final_cash=history[-1].cash,
                pattern=pattern,
                summary=summary,
                report_path=saved_path,
            )
        )
    return records
