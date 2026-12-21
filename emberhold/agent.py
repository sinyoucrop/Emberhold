"""攻城智能体。输入为当前公开防线，输出为进攻方案、备选方案与预测伤害。"""

from dataclasses import dataclass
from time import perf_counter

from .config import BEAM_WIDTH, BUDGET, GATE_NAMES, GATES, MAX_PLANS, UNITS, Board, Team
from .rules import price, validate
from .simulation import Field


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


def plan(board: Board, w: int, hp: int, limit: int = MAX_PLANS) -> Decision:
    """在固定的推演次数内比较编队。w 为从 0 开始的波次，hp 为当前炉心生命。"""
    start = perf_counter()
    field = Field(board)
    paths = field.routes()
    if not paths:
        raise ValueError("没有通往炉心的入口")
    budget = BUDGET[w]
    unlocked = range(2 + (w >= 2))
    options = [(kind, path) for kind in unlocked for path in paths]
    pool = {}

    def evaluate(team: Team) -> None:
        """缓存完整编队的得分。元组可哈希，且保留影响射击平局的出兵顺序。"""
        if team and team not in pool and len(pool) < limit:
            result = field.simulate(team, hp=hp)
            # 统一选最小元组。前三项取负号，是为了优先最大伤害、突破人数、投入。
            # 仍相同时先选较短路线，再按单位编号和坐标序列决定。
            pool[team] = (
                -result.damage,
                -result.leaks,
                -price(team),
                sum(len(p) for _, p in team),
                team,
            )

    # 先保证有一个能用的最短路对照方案。再试单一路线满编，余款尝试补兵。
    shortest = min(paths, key=lambda p: (len(p), p))
    base = ((0, shortest),) * (budget // UNITS[0].cost)
    evaluate(base)
    for kind, path in options:
        number = budget // UNITS[kind].cost
        full = ((kind, path),) * number
        evaluate(full)
        spare = budget - price(full)
        for extra in unlocked:
            if UNITS[extra].cost <= spare:
                evaluate(full + ((extra, path),) * (spare // UNITS[extra].cost))

    # 束搜索按人数逐层扩展。每层只保留排名靠前的编队继续加人，
    # 但最终选择来自整个缓存，避免错过便宜而有效的小队。
    beam = [()]
    max_size = budget // min(UNITS[i].cost for i in unlocked)
    for _ in range(max_size):
        layer = []
        for partial in beam:
            left = budget - price(partial)
            for kind, path in options:
                if UNITS[kind].cost > left:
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

    # 复盘优先保持兵种不变，只比较路线。若已经走最短路，就与斥候队比较。
    best = min(pool.values())[-1]
    direct = tuple((kind, shortest) for kind, _ in best)
    rival = direct if direct != best else base
    if rival == best:
        rival = min((r for team, r in pool.items() if team != best), default=pool[best])[-1]
    validate(board, w, best)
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
        len(paths),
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
