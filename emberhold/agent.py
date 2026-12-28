"""攻城智能体。输入为当前公开防线、地形与词条，输出进攻方案、备选方案与预测伤害。"""

import random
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
    UNITS,
    Board,
    MapSpec,
    Team,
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


# 排序时以最小值为优，负号将伤害、突破数和花费转换为降序。
Score = tuple[int, int, int, int, Team]


def _evolve(
    pool: dict[Team, Score],
    evaluate: Callable[[Team], None],
    options: Team,
    costs: dict[int, int],
    budget: int,
    slots: int,
    rng: random.Random,
) -> None:
    """遗传算法：对整队做选择、交叉和变异，探索束搜索早期可能淘汰的组合。

    每条染色体为有序编队。把兵种与对应路径当成一个基因，交叉或变异均不拆开它们，
    从而避免把幽影的穿障路线转给地面兵。精英保留和固定代数让耗时可控。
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
            # 拼接父代的前缀、后缀，再随机改变其中一个兵种和路径组合。
            genes = list(first[: rng.randint(1, len(first))] + second[rng.randrange(len(second)) :])
            if rng.random() < GA_MUTATION_RATE:
                genes[rng.randrange(len(genes))] = rng.choice(options)

            # 由前到后保留买得起的单位，再用余款随机补兵。这样不会产生超预算个体。
            remaining = budget
            child = []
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


def plan(
    board: Board,
    w: int,
    hp: int,
    limit: int | None = None,
    *,
    terrain: MapLayout = CLASSIC_MAP,
    modifier: WaveModifier = NONE_MODIFIER,
    seed: int | None = None,
    use_genetic: bool = True,
) -> Decision:
    """在固定的推演次数内比较编队。w 为从 0 开始的波次，hp 为当前炉心生命。

    use_genetic=False 可在相同推演上限下单独测试束搜索。
    规则与随机性说明：
    - 地面兵种（斥候、重甲）沿绕开全部建筑的候选路线行军；第 3 波解锁的幽影额外
      获得穿行路障的候选路线，从而反制纯路障迷宫。
    - 词条影响的有效预算、幽影造价、血量与塔射程/间隔均在试算与正式模拟中完全一致。
    - 当 seed 不为 None 时，在达到最高预测伤害的前 3 个同阶最优方案中按 (seed, w)
      确定性抽选，既保留最强破防能力又避免重复对局策略单一；seed=None 时完全按字典序决定。
    """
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
    pool: dict[Team, Score] = {}
    # 最后给同编队直行对照保留一次机会，连对照也不突破 limit。
    search_limit = max(1, limit - 1)
    ga_slots = (
        min(GA_GENERATIONS * GA_POPULATION, limit // 8)
        if use_genetic and w >= 2 and limit >= 96
        else 0
    )
    beam_limit = search_limit - ga_slots

    def evaluate(team: Team) -> None:
        """缓存完整编队的得分。元组可哈希，且保留影响射击平局的出兵顺序。"""
        if team and team not in pool and len(pool) < limit:
            result = field.simulate(team, hp=hp)
            # 统一选最小元组。前三项取负号，是为了优先最大伤害、突破人数、投入。
            # 仍相同时先选较短路线，再按单位编号和坐标序列决定。
            pool[team] = (
                -result.damage,
                -result.leaks,
                -price(team, modifier),
                sum(len(item[1]) for item in team),
                team,
            )

    # 先保证有一个能用的最短路对照方案。再试单一路线满编，余款尝试补兵。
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

    # 束搜索按人数逐层扩展。每层只保留排名靠前的编队继续加人，
    # 但最终选择来自整个缓存，避免错过便宜而有效的小队。
    beam: list[Team] = [()]
    max_size = budget // min(unit_costs.values())
    for _ in range(max_size):
        if len(pool) >= beam_limit:
            break
        layer = []
        for partial in beam:
            left = budget - price(partial, modifier)
            for kind, path in options:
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

    beam_count = len(pool)
    if ga_slots and beam_count >= 2:
        # 独立随机流避免改变地图生成、波次词条和同分抽选的随机序列。
        rng = random.Random((seed or 0) * 1000003 + w * 9176 + 37)
        _evolve(pool, evaluate, options, unit_costs, budget, ga_slots, rng)
    genetic_count = len(pool) - beam_count
    ranked = sorted(pool.values())
    if seed is not None:
        top_neg_damage = ranked[0][0]
        tied_top = [row[-1] for row in ranked if row[0] == top_neg_damage][:3]
        rng = random.Random((seed * 1000003) ^ (w * 9176) ^ (-top_neg_damage))
        best = rng.choice(tied_top)
    else:
        best = ranked[0][-1]

    # 复盘优先保持兵种不变，只比较路线。若已经走最短路，就与斥候队比较。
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
