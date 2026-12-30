"""攻城智能体。输入为当前公开防线、地形与词条，输出进攻方案、备选方案与预测伤害。"""

import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as data_field
from time import perf_counter

from .config import (
    BEAM_WIDTH,
    CLASSIC_SPEC,
    GA_GENERATIONS,
    GA_MUTATION_RATE,
    GA_POPULATION,
    MAX_SPAWN_DELAY,
    UNITS,
    Board,
    MapSpec,
    OrderLike,
    Route,
    Team,
    compact_order,
    normalize_order,
)
from .modifiers import NONE_MODIFIER, WaveModifier
from .rules import price, validate
from .simulation import Field
from .terrain import CLASSIC_MAP, MapLayout


@dataclass
class Decision:
    """战报使用的决策快照。耗时只作性能参考，不参与方案选择。"""

    team: Team
    forecast: int
    rival: Team
    alternative: int
    count: int  # 已试算的不同编队数，重复访问缓存不重复计数
    paths: int
    ms: int
    # 只用于当场显示，旧战报不含搜索过程，读取时沿用原有格式。
    genetic_count: int = data_field(default=0, compare=False)


# 可选 AI 策略档位：供新局弹窗切换与基准对照实验复用；默认 tactical 与原 plan() 完全等价。
AI_MODES: tuple[str, ...] = ("basic", "standard", "tactical")
DEFAULT_AI_MODE = "tactical"
AI_MODE_LABELS: dict[str, str] = {
    "basic": "基础直攻",
    "standard": "标准混合",
    "tactical": "完全体协同",
}
AI_MODE_DESCRIPTIONS: dict[str, str] = {
    "basic": "仅沿各城门地面最短路进攻，关闭避火、穿障、遗传与协同战术。",
    "standard": "启用 A* 避火穿障、束搜索与遗传优化，关闭分兵错峰集结。",
    "tactical": "完整四阶段 AI：含避火分流、遗传优化与分兵错峰集结。",
}


def validate_ai_mode(ai_mode: str) -> str:
    """校验并返回合法的 AI 策略档位标识；非法类型或未知档位抛出 ValueError。"""
    if not isinstance(ai_mode, str) or ai_mode not in AI_MODE_LABELS:
        raise ValueError(f"未知 AI 策略档位: {ai_mode!r}，可选值为 {', '.join(AI_MODES)}")
    return ai_mode


# 排序时以最小值为优，负号将伤害、突破数和花费转换为降序；同分时优先无冗余时序的简洁编队。
Score = tuple[int, int, int, int, int, Team]


def _path_exposure(field: Field, path: Route, *, kind: int = 0) -> float:
    """计算路径沿途（不含炉心）的累计风险暴露值，供分兵与战术选路排序。"""
    risk = field._shadow_risk if kind == 2 else field.risk
    return sum(risk[cell] for cell in path[:-1])


def _best_gate_paths(
    field: Field,
    paths: list[Route],
    *,
    kind: int = 0,
) -> list[Route]:
    """为每扇城门选出风险暴露最低的一条路线，并按暴露由低到高排序。"""
    per_gate: dict[tuple[int, int], Route] = {}
    for path in paths:
        gate = path[0]
        cur = per_gate.get(gate)
        if cur is None or (_path_exposure(field, path, kind=kind), len(path), path) < (
            _path_exposure(field, cur, kind=kind),
            len(cur),
            cur,
        ):
            per_gate[gate] = path
    return sorted(per_gate.values(), key=lambda p: (_path_exposure(field, p, kind=kind), len(p), p))


def _stagger_team(team: Team, *, step: int | None = None, decoy_only: bool = False) -> Team:
    """对同路径单位施加错峰延迟，避免同格扎堆吃迫击炮 2 格溅射。

    decoy_only=True 时令同路首名单位 0 拍先探触发迫击炮，其余单位统一错后 step 拍冲过装填窗口。
    """
    seen_counts: dict[Route, int] = {}
    out: list[OrderLike] = []
    for raw in team:
        order = normalize_order(raw)
        idx = seen_counts.get(order.path, 0)
        seen_counts[order.path] = idx + 1
        stride = (
            step if step is not None else (6 if order.kind == 1 else (2 if order.kind == 2 else 3))
        )
        if idx == 0:
            delay = 0
        elif decoy_only:
            delay = min(MAX_SPAWN_DELAY, stride)
        else:
            delay = min(MAX_SPAWN_DELAY, idx * stride)
        out.append(compact_order(order.kind, order.path, delay, 0))
    return tuple(out)


def _split_bunched_team(
    team: Team,
    field: Field,
    ground_paths: list[Route],
    shadow_paths: list[Route],
) -> Team | None:
    """将走同一条路线的同类扎堆单位拆分一半至另一条低暴露分流路径/入口。"""
    orders = [normalize_order(raw) for raw in team]
    groups: dict[tuple[int, Route], list[int]] = {}
    for idx, order in enumerate(orders):
        groups.setdefault((order.kind, order.path), []).append(idx)
    bunched = [(key, idxs) for key, idxs in groups.items() if len(idxs) >= 2]
    if not bunched:
        return None
    (kind, old_path), idxs = max(bunched, key=lambda item: len(item[1]))
    pool_paths = shadow_paths if kind == 2 else ground_paths
    alt_paths = [p for p in pool_paths if p != old_path]
    if not alt_paths:
        return None
    # 优先选不同入口的低暴露路线，其次选同入口的另一条分流路线。
    alt_paths.sort(
        key=lambda p: (
            p[0] == old_path[0],
            _path_exposure(field, p, kind=kind),
            len(p),
            p,
        )
    )
    target_path = alt_paths[0]
    move_count = len(idxs) // 2
    move_set = set(idxs[len(idxs) - move_count :])
    out = [
        compact_order(
            o.kind,
            target_path if i in move_set else o.path,
            o.delay,
            o.rally,
        )
        for i, o in enumerate(orders)
    ]
    return tuple(out)


def _rally_team(team: Team, field: Field, *, heavy_first: bool = True) -> Team | None:
    """为含射程外安全格的队伍绑定 rally=1，令快兵/多路部队在射程外等齐后同步强冲。"""
    orders = [normalize_order(raw) for raw in team]
    eligible = [i for i, o in enumerate(orders) if field.rally_step(o.path, o.kind) is not None]
    if len(eligible) < 2:
        return None
    if heavy_first:
        orders.sort(key=lambda o: (0 if o.kind == 1 else 1, o.kind))
    out = [
        compact_order(
            o.kind,
            o.path,
            0,
            1 if field.rally_step(o.path, o.kind) is not None else 0,
        )
        for o in orders
    ]
    result = tuple(out)
    return None if result == team else result


def _clear_timing(team: Team) -> Team | None:
    """移除全部延迟与集结标记，用于检验精简直冲是否更优。"""
    cleaned = tuple(
        compact_order(normalize_order(raw).kind, normalize_order(raw).path) for raw in team
    )
    return None if cleaned == team else cleaned


def _seed_tactical_templates(
    field: Field,
    ground_paths: list[Route],
    shadow_paths: list[Route],
    unlocked: range,
    unit_costs: dict[int, int],
    budget: int,
    evaluate: Callable[[Team], None],
    limit_cap: int,
    pool: dict[Team, Score],
) -> None:
    """生成多路分兵、迫击炮错峰防溅射与射程外协同集结的战术热启动模板。"""
    if not field.towers or len(pool) >= limit_cap:
        return

    # 1. 多门/多路分兵模板：把同类单位均摊到暴露最低的 2–3 扇城门。
    for kind in unlocked:
        if len(pool) >= limit_cap:
            return
        count = budget // unit_costs[kind]
        if count < 2:
            continue
        paths = shadow_paths if kind == 2 else ground_paths
        best_gates = _best_gate_paths(field, paths, kind=kind)
        for fanout in (2, 3):
            if len(best_gates) < fanout or count < fanout or len(pool) >= limit_cap:
                continue
            chosen = best_gates[:fanout]
            split_team = tuple(compact_order(kind, chosen[i % fanout]) for i in range(count))
            evaluate(split_team)
            # 若多门都有射程外安全格，顺带测试多门同步集结包抄。
            if (
                len(pool) < limit_cap
                and sum(field.rally_step(p, kind) is not None for p in chosen) >= 2
            ):
                synced = _rally_team(split_team, field, heavy_first=False)
                if synced is not None:
                    evaluate(synced)

    # 2. 迫击炮错峰模板：当场上存在迫击炮时，对最优单路满编尝试错峰拉开溅射距离与诱饵冲装填。
    if field.has_mortar:
        for kind in unlocked:
            if len(pool) >= limit_cap:
                return
            count = budget // unit_costs[kind]
            if count < 2:
                continue
            paths = shadow_paths if kind == 2 else ground_paths
            primary = _best_gate_paths(field, paths, kind=kind)[0]
            base_full = tuple(compact_order(kind, primary) for _ in range(count))
            evaluate(_stagger_team(base_full))
            if len(pool) < limit_cap and kind != 1:
                evaluate(_stagger_team(base_full, step=2 if kind == 2 else 3, decoy_only=True))

    # 3. 重甲掩护快兵射程外集结强冲模板。
    min_fast_cost = min(unit_costs[k] for k in unlocked if k != 1)
    if budget >= unit_costs[1] + min_fast_cost:
        best_ground = _best_gate_paths(field, ground_paths, kind=1)
        rally_ground = [p for p in best_ground if field.rally_step(p, 1) is not None]
        for path in rally_ground[:2]:
            for fast_kind in (k for k in unlocked if k != 1):
                if len(pool) >= limit_cap:
                    return
                fast_path = path
                if fast_kind == 2 and shadow_paths != ground_paths:
                    same_gate = [
                        p
                        for p in shadow_paths
                        if p[0] == path[0] and field.rally_step(p, 2) is not None
                    ]
                    if same_gate:
                        fast_path = min(
                            same_gate, key=lambda p: (_path_exposure(field, p, kind=2), len(p), p)
                        )
                if field.rally_step(fast_path, fast_kind) is None:
                    continue
                for heavy_cnt in (1, 2):
                    rem = budget - heavy_cnt * unit_costs[1]
                    if rem < unit_costs[fast_kind] or len(pool) >= limit_cap:
                        continue
                    fast_cnt = rem // unit_costs[fast_kind]
                    synced_push = tuple(
                        [compact_order(1, path, 0, 1)] * heavy_cnt
                        + [compact_order(fast_kind, fast_path, 0, 1)] * fast_cnt
                    )
                    evaluate(synced_push)


def _evolve(
    pool: dict[Team, Score],
    evaluate: Callable[[Team], None],
    options: Team,
    costs: dict[int, int],
    budget: int,
    slots: int,
    rng: random.Random,
    *,
    field: Field | None = None,
    ground_paths: list[Route] | None = None,
    shadow_paths: list[Route] | None = None,
    use_tactics: bool = False,
) -> None:
    """遗传算法：对整队做选择、交叉和战术感知变异，探索束搜索早期可能淘汰的组合。

    每条染色体为有序编队。把兵种、路线与时序指令当成完整基因，交叉或变异均不拆开
    兵种与路径，避免把幽影穿障路线转给地面兵；启用战术模式时额外执行分兵、错峰与集结变异。
    """
    population = sorted(pool, key=pool.__getitem__)[:GA_POPULATION]

    def select() -> Team:
        """二元锦标赛选择。较优个体胜出，排名靠后的个体也有繁殖机会。"""
        return min(rng.sample(population, 2), key=pool.__getitem__)

    for _ in range(GA_GENERATIONS):
        children = []
        for _ in range(GA_POPULATION):
            if slots <= 0:
                return
            first, second = select(), select()
            # 拼接父代的前缀、后缀，优先保留兵种与路线基因重组能力，辅以轻量战术微操变异。
            genes = list(first[: rng.randint(1, len(first))] + second[rng.randrange(len(second)) :])
            if rng.random() < GA_MUTATION_RATE:
                genes[rng.randrange(len(genes))] = rng.choice(options)
            elif use_tactics and field is not None and field.towers and rng.random() < 0.25:
                roll = rng.random()
                if roll < 0.45 and ground_paths and shadow_paths:
                    split = _split_bunched_team(tuple(genes), field, ground_paths, shadow_paths)
                    if split is not None:
                        genes = list(split)
                elif roll < 0.75:
                    rallied = _rally_team(tuple(genes), field)
                    if rallied is not None:
                        genes = list(rallied)
                else:
                    idx = rng.randrange(len(genes))
                    o = normalize_order(genes[idx])
                    delta = 6 if o.kind == 1 else (2 if o.kind == 2 else 3)
                    genes[idx] = compact_order(
                        o.kind, o.path, min(MAX_SPAWN_DELAY, o.delay + delta), 0
                    )

            # 由前到后保留买得起的单位，再用余款随机补兵。这样不会产生超预算个体。
            remaining = budget
            child: list[OrderLike] = []
            for gene in genes:
                if costs[gene[0]] <= remaining:
                    child.append(gene)
                    remaining -= costs[gene[0]]
            while affordable := [g for g in options if costs[g[0]] <= remaining]:
                gene = rng.choice(affordable)
                child.append(gene)
                remaining -= costs[gene[0]]
            team = tuple(child)
            if team not in pool:
                evaluate(team)
                slots -= 1
            children.append(team)
        # 合并父代和子代，保留排序最靠前的不同个体。
        population = sorted(set(population + children), key=pool.__getitem__)[:GA_POPULATION]


def _refine_tactics(
    pool: dict[Team, Score],
    diag: dict[Team, tuple[int, int]],
    evaluate: Callable[[Team], None],
    field: Field,
    ground_paths: list[Route],
    shadow_paths: list[Route],
    refine_limit: int,
) -> None:
    """诊断式局部精炼：基于既有模拟记录的溅射与脱节指标，定向对强队尝试分兵、错峰与集结。"""
    if not field.towers or len(pool) >= refine_limit:
        return
    top_teams = [row[-1] for row in sorted(pool.values())[:4]]
    for team in top_teams:
        if len(pool) >= refine_limit:
            return
        splash_hits, desync_deaths = diag.get(team, (0, 0))
        orders = [normalize_order(raw) for raw in team]

        # 诊断 A：命中迫击炮溅射 -> 定向尝试分兵、全员错峰与诱饵错峰。
        if splash_hits > 0:
            split = _split_bunched_team(team, field, ground_paths, shadow_paths)
            if split is not None and len(pool) < refine_limit:
                evaluate(split)
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team))
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team, step=2))
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team, step=3, decoy_only=True))
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team, step=2, decoy_only=True))

        # 诊断 B：快慢兵脱节或含重甲/多门进攻未集结 -> 尝试射程外同步强冲。
        has_heavy = any(o.kind == 1 for o in orders)
        has_fast = any(o.kind != 1 for o in orders)
        distinct_gates = len({o.path[0] for o in orders})
        if (desync_deaths > 0 or (has_heavy and has_fast) or distinct_gates >= 2) and len(
            pool
        ) < refine_limit:
            synced = _rally_team(team, field, heavy_first=True)
            if synced is not None:
                evaluate(synced)
            if len(pool) < refine_limit and has_heavy and has_fast:
                synced_keep = _rally_team(team, field, heavy_first=False)
                if synced_keep is not None:
                    evaluate(synced_keep)

        # 诊断 C：已有延迟或集结时检验移除时序是否反而更优。
        if any(o.delay or o.rally for o in orders) and len(pool) < refine_limit:
            cleaned = _clear_timing(team)
            if cleaned is not None:
                evaluate(cleaned)


def plan(
    board: Board,
    w: int,
    hp: int,
    limit: int | None = None,
    *,
    terrain: MapLayout = CLASSIC_MAP,
    modifier: WaveModifier = NONE_MODIFIER,
    seed: int | None = None,
    use_genetic: bool | None = None,
    use_tactics: bool | None = None,
    ai_mode: str = DEFAULT_AI_MODE,
) -> Decision:
    """在固定的推演次数内比较编队。w 为从 0 开始的波次，hp 为当前炉心生命。

    ai_mode 控制整体策略档位（默认 "tactical" 与原有行为 100% 等价）：
    - "basic"：仅以各城门地面最短路为候选路线，强制关闭遗传优化与协同战术。
    - "standard"：保留 A* 避火穿障、束搜索与遗传优化，默认关闭协同战术。
    - "tactical"：启用完整四阶段协同搜索。
    当显式传入 use_genetic / use_tactics（非 basic 档）时覆盖对应开关以兼容对照实验。
    非法 ai_mode、推演上限、波次或炉心生命均抛出 ValueError。
    规则与随机性说明：
    - 地面兵种（斥候、重甲）沿绕开全部建筑的候选路线行军；第 3 波解锁的幽影额外
      获得穿行路障的候选路线，从而反制纯路障迷宫；存在迫击炮时额外生成避溅射分流路线。
    - 词条影响的有效预算、幽影造价、血量与塔射程/间隔均在试算与正式模拟中完全一致。
    - 当 seed 不为 None 时，在达到最高预测伤害的前 3 个同阶最优方案中按 (seed, w)
      确定性抽选，既保留最强破防能力又避免重复对局策略单一；seed=None 时完全按字典序决定。
    """
    validate_ai_mode(ai_mode)
    if ai_mode == "basic":
        eff_genetic = False
        eff_tactics = False
    elif ai_mode == "standard":
        eff_genetic = True if use_genetic is None else use_genetic
        eff_tactics = False if use_tactics is None else use_tactics
    else:
        eff_genetic = True if use_genetic is None else use_genetic
        eff_tactics = True if use_tactics is None else use_tactics
    spec = terrain.spec
    if limit is None:
        limit = spec.max_plans
    if type(limit) is not int or limit < 1:
        raise ValueError("推演上限必须是正整数")
    if type(w) is not int or not 0 <= w < len(spec.budget):
        raise ValueError("无效波次")
    if type(hp) is not int or hp <= 0:
        raise ValueError("规划时炉心生命必须为正整数")
    start = perf_counter()
    field = Field(board, terrain=terrain, modifier=modifier)
    if ai_mode == "basic":
        ground_paths = sorted(
            {
                path
                for g in spec.gates
                if (path := field.find_route(g, 0, pass_barricades=False)) is not None
            }
        )
        if not ground_paths:
            raise ValueError("没有通往炉心的入口")
        shadow_paths = ground_paths
    else:
        ground_paths = field.routes(pass_barricades=False)
        if not ground_paths:
            raise ValueError("没有通往炉心的入口")
        # 没有路障时两种通行图完全相同，复用寻路结果。
        shadow_paths = ground_paths
        if w >= 2 and field.shadow_cells != field.cells:
            shadow_paths = field.routes(pass_barricades=True)
    unique_path_count = len(set(ground_paths) | set(shadow_paths))

    budget = modifier.effective_budget(w, spec.budget)
    unlocked = range(2 + (w >= 2))
    unit_costs = {kind: modifier.unit_cost(kind) for kind in unlocked}
    options = tuple(
        (kind, path) for kind in unlocked for path in (shadow_paths if kind == 2 else ground_paths)
    )
    # 大图多门高预算下对束搜索分支做轻度剪枝（每门保留低暴露 Top-2 路径），防止早期耗尽额度。
    if len(options) > 28 and budget // min(unit_costs.values()) >= 7:
        beam_ground = _best_gate_paths(field, ground_paths, kind=0)
        extra_ground = [p for p in ground_paths if p not in beam_ground]
        beam_ground_set = sorted(
            set(beam_ground)
            | set(
                sorted(extra_ground, key=lambda p: (_path_exposure(field, p), len(p), p))[
                    : len(spec.gates)
                ]
            )
        )
        beam_shadow_set = (
            beam_ground_set
            if shadow_paths == ground_paths
            else sorted(
                set(_best_gate_paths(field, shadow_paths, kind=2))
                | set(
                    sorted(
                        shadow_paths, key=lambda p: (_path_exposure(field, p, kind=2), len(p), p)
                    )[: len(spec.gates)]
                )
            )
        )
        beam_options: Team = tuple(
            (kind, path)
            for kind in unlocked
            for path in (beam_shadow_set if kind == 2 else beam_ground_set)
        )
    else:
        beam_options = options

    pool: dict[Team, Score] = {}
    diag: dict[Team, tuple[int, int]] = {}
    # 最后给同编队直行对照保留一次机会，连对照也不突破 limit。
    search_limit = max(1, limit - 1)
    ga_slots = (
        min(GA_GENERATIONS * GA_POPULATION, limit // 8)
        if eff_genetic and w >= 2 and limit >= 96
        else 0
    )
    refine_slots = min(28, limit // 14) if eff_tactics and field.towers and limit >= 64 else 0
    beam_limit = max(1, search_limit - ga_slots - refine_slots)

    def evaluate(team: Team) -> None:
        """缓存完整编队的得分与轻量诊断指标。元组可哈希，且保留影响射击平局的出兵顺序。"""
        if team and team not in pool and len(pool) < limit:
            result = field.simulate(team, hp=hp)
            diag[team] = (result.splash_hits, result.desync_deaths)
            timing_complexity = sum(1 for item in team if len(item) > 2)
            # 统一选最小元组。前三项取负号，是为了优先最大伤害、突破人数、投入。
            # 仍相同时先选较短路线与无冗余等待的简洁编队，再按单位编号和坐标序列决定。
            pool[team] = (
                -result.damage,
                -result.leaks,
                -price(team, modifier),
                sum(len(item[1]) for item in team),
                timing_complexity,
                team,
            )

    # 阶段 1：保证有一个能用的最短路对照方案，试单一路线满编，再生成战术热启动模板。
    shortest = min(ground_paths, key=lambda p: (len(p), p))
    base = ((0, shortest),) * (budget // unit_costs[0])
    evaluate(base)
    for kind, path in options:
        if len(pool) >= beam_limit:
            break
        number = budget // unit_costs[kind]
        full = ((kind, path),) * number
        evaluate(full)
        spare = budget - price(full, modifier)
        # 只有幽影可以穿越路障。同路补兵时跳过不能通过的兵种，混合路线交给后续搜索。
        crosses_wall = kind == 2 and any(cell in board for cell in path)
        for extra in unlocked:
            if len(pool) >= beam_limit:
                break
            if crosses_wall and extra != 2:
                continue
            if unit_costs[extra] <= spare:
                evaluate(full + ((extra, path),) * (spare // unit_costs[extra]))

    if eff_tactics:
        seed_cap = min(beam_limit, len(pool) + max(16, beam_limit // 5))
        _seed_tactical_templates(
            field,
            ground_paths,
            shadow_paths,
            unlocked,
            unit_costs,
            budget,
            evaluate,
            seed_cap,
            pool,
        )

    # 阶段 2：束搜索按人数逐层扩展。每层只保留排名靠前的编队继续加人，
    # 但最终选择来自整个缓存，避免错过便宜而有效的小队。
    beam: list[Team] = [()]
    max_size = budget // min(unit_costs.values())
    for _ in range(max_size):
        if len(pool) >= beam_limit:
            break
        layer = []
        for partial in beam:
            left = budget - price(partial, modifier)
            for kind, path in beam_options:
                if unit_costs[kind] > left:
                    continue
                team = partial + ((kind, path),)
                evaluate(team)
                if team in pool:
                    layer.append(pool[team])
                if len(pool) >= beam_limit:
                    break
            if len(pool) >= beam_limit:
                break
        if not layer or len(pool) >= beam_limit:
            break
        beam = [row[-1] for row in sorted(layer)[:BEAM_WIDTH]]

    # 阶段 3：遗传算法（第 3 波起）探索跨路线混编与战术变异。
    beam_count = len(pool)
    if ga_slots and beam_count >= 2:
        # 独立随机流避免改变地图生成、波次词条和同分抽选的随机序列。
        rng = random.Random((seed or 0) * 1000003 + w * 9176 + 37)
        _evolve(
            pool,
            evaluate,
            beam_options,
            unit_costs,
            budget,
            ga_slots,
            rng,
            field=field,
            ground_paths=ground_paths,
            shadow_paths=shadow_paths,
            use_tactics=eff_tactics,
        )
    genetic_count = len(pool) - beam_count

    # 阶段 4：诊断式局部精炼（对真实吃溅射或快慢脱节的强队定向尝试分兵/错峰/集结）。
    if refine_slots:
        _refine_tactics(
            pool,
            diag,
            evaluate,
            field,
            ground_paths,
            shadow_paths,
            min(search_limit, len(pool) + refine_slots),
        )

    ranked = sorted(pool.values())
    if seed is not None:
        top_neg_damage = ranked[0][0]
        tied_top = [row[-1] for row in ranked if row[0] == top_neg_damage][:3]
        rng = random.Random((seed * 1000003) ^ (w * 9176) ^ (-top_neg_damage))
        best = rng.choice(tied_top)
    else:
        best = ranked[0][-1]

    # 复盘优先保持兵种不变，只比较路线与时序。若已经走最短路且无时序，就与斥候队比较。
    direct = tuple((item[0], shortest) for item in best)
    rival = direct if direct != best else base
    if rival == best:
        rival = min((r for team, r in pool.items() if team != best), default=pool[best])[-1]
    # 直行对照可能恰好是搜索截断时漏掉的强队。让它参与比较，不隐藏更高伤害。
    evaluate(rival)
    if pool[rival][0] < pool[best][0]:
        best, rival = rival, best
    validate(board, w, best, terrain=terrain, modifier=modifier)
    validate(board, w, rival, terrain=terrain, modifier=modifier)
    alt = -pool[rival][0]
    return Decision(
        best,
        -pool[best][0],
        rival,
        alt,
        len(pool),
        unique_path_count,
        round((perf_counter() - start) * 1000),
        genetic_count,
    )


def tactics_tags(team: Team, spec: MapSpec = CLASSIC_SPEC) -> tuple[str, ...]:
    """提取编队实际采用的协同战术标签，供战报复盘界面向玩家直观展示。"""
    orders = [normalize_order(item) for item in team]
    tags: list[str] = []
    used_gates = {o.path[0] for o in orders if o.path and o.path[0] in spec.gates}
    used_paths = {o.path for o in orders}
    if len(used_gates) >= 2:
        tags.append("多门分兵")
    elif len(used_paths) >= 2:
        tags.append("分路规避")
    if any(o.delay > 0 for o in orders):
        tags.append("错峰防溅射")
    rally_counts = Counter(o.rally for o in orders if o.rally > 0)
    if any(cnt >= 2 for cnt in rally_counts.values()):
        tags.append("射程外集结")
    return tuple(tags)


def describe(team: Team) -> str:
    """按固定的兵种顺序统计人数，省略本波没有出现的兵种。"""
    return "  ".join(
        f"{unit.name}×{n}"
        for k, unit in enumerate(UNITS)
        if (n := sum(item[0] == k for item in team))
    )


def gates(team: Team, spec: MapSpec = CLASSIC_SPEC) -> str:
    """同一入口可能派出多名单位，战报只列一次入口名称。"""
    return "、".join(
        spec.gate_names[i]
        for i, g in enumerate(spec.gates)
        if any(item[1][0] == g for item in team)
    )
