"""攻城智能体。输入为当前公开防线、地形与词条，输出进攻方案、备选方案与预测伤害。"""

import random
from dataclasses import dataclass
from time import perf_counter

from .config import BEAM_WIDTH, GATE_NAMES, GATES, MAX_PLANS, UNITS, Board, Team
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


def plan(
    board: Board,
    w: int,
    hp: int,
    limit: int = MAX_PLANS,
    *,
    terrain: MapLayout = CLASSIC_MAP,
    modifier: WaveModifier = NONE_MODIFIER,
    seed: int | None = None,
) -> Decision:
    """在固定的推演次数内比较编队。w 为从 0 开始的波次，hp 为当前炉心生命。

    规则与随机性说明：
    - 地面兵种（斥候、重甲）沿绕开全部建筑的候选路线行军；第 3 波解锁的幽影额外
      获得穿行路障的候选路线，从而反制纯路障迷宫。
    - 词条影响的有效预算、幽影造价、血量与塔射程/间隔均在试算与正式模拟中完全一致。
    - 当 seed 不为 None 时，在达到最高预测伤害的前 3 个同阶最优方案中按 (seed, w)
      确定性抽选，既保留最强破防能力又避免重复对局策略单一；seed=None 时完全按字典序决定。
    """
    start = perf_counter()
    field = Field(board, terrain=terrain, modifier=modifier)
    ground_paths = field.routes(pass_barricades=False)
    if not ground_paths:
        raise ValueError("没有通往炉心的入口")
    shadow_paths = field.routes(pass_barricades=True) if w >= 2 else []
    unique_path_count = len(set(ground_paths) | set(shadow_paths))

    budget = modifier.effective_budget(w)
    unlocked = range(2 + (w >= 2))
    unit_costs = {kind: modifier.unit_cost(kind) for kind in unlocked}
    options = [
        (kind, path) for kind in unlocked for path in (shadow_paths if kind == 2 else ground_paths)
    ]
    pool: dict[Team, tuple[int, int, int, int, Team]] = {}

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
                sum(len(p) for _, p in team),
                team,
            )

    # 先保证有一个能用的最短路对照方案。再试单一路线满编，余款尝试补兵。
    shortest = min(ground_paths, key=lambda p: (len(p), p))
    base = ((0, shortest),) * (budget // unit_costs[0])
    evaluate(base)
    for kind, path in options:
        number = budget // unit_costs[kind]
        full = ((kind, path),) * number
        evaluate(full)
        spare = budget - price(full, modifier)
        for extra in unlocked:
            if unit_costs[extra] <= spare:
                evaluate(full + ((extra, path),) * (spare // unit_costs[extra]))

    # 束搜索按人数逐层扩展。每层只保留排名靠前的编队继续加人，
    # 但最终选择来自整个缓存，避免错过便宜而有效的小队。
    beam: list[Team] = [()]
    max_size = budget // min(unit_costs.values())
    for _ in range(max_size):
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
                if len(pool) >= limit:
                    break
            if len(pool) >= limit:
                break
        if not layer or len(pool) >= limit:
            break
        beam = [row[-1] for row in sorted(layer)[:BEAM_WIDTH]]

    ranked = sorted(pool.values())
    if seed is not None:
        top_neg_damage = ranked[0][0]
        tied_top = [row[-1] for row in ranked if row[0] == top_neg_damage][:3]
        rng = random.Random((seed * 1000003) ^ (w * 9176) ^ (-top_neg_damage))
        best = rng.choice(tied_top)
    else:
        best = ranked[0][-1]

    # 复盘优先保持兵种不变，只比较路线。若已经走最短路，就与斥候队比较。
    direct = tuple((kind, shortest) for kind, _ in best)
    rival = direct if direct != best else base
    if rival == best:
        rival = min((r for team, r in pool.items() if team != best), default=pool[best])[-1]
    validate(board, w, best, terrain=terrain, modifier=modifier)
    alt = field.simulate(rival, hp=hp).damage
    # 沿用试玩版的对照规则。若额外试算的直行队比候选池最优解还强，
    # 战报改用已入池的斥候基准。有限搜索不保证找到全局最优解。
    if alt > -pool[best][0]:
        rival = base
        alt = -pool[base][0]
    return Decision(
        best,
        -pool[best][0],
        rival,
        alt,
        len(pool),
        unique_path_count,
        round((perf_counter() - start) * 1000),
    )


def describe(team: Team) -> str:
    """按固定的兵种顺序统计人数，省略本波没有出现的兵种。"""
    return "  ".join(
        f"{unit.name}×{n}" for k, unit in enumerate(UNITS) if (n := sum(t == k for t, _ in team))
    )


def gates(team: Team) -> str:
    """同一入口可能派出多名单位，战报只列一次入口名称。"""
    return "、".join(GATE_NAMES[i] for i, g in enumerate(GATES) if any(p[0] == g for _, p in team))
