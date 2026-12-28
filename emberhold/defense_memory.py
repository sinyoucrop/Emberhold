"""在单波规划结束后，以本局公开布防记录区分同编队、同伤害的路线。"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import replace
from time import perf_counter

from .agent import Decision
from .config import TOWERS, Board, Team, dist


def prefer_less_covered(decision: Decision, boards: Iterable[Board]) -> Decision:
    """对合法决策和此前各波锁定的建筑快照择路，不修改输入，也不再次推演。

    每座攻击塔按其基础射程统计覆盖的行军格次，重复出现的塔按波次累计。忽略临时
    词条、路障和抵达即移除的炉心格。相同兵种顺序、预测损血下才比较，平手或
    空历史保留原方案。快照应来自合法对局，越界建筑编号可能触发 IndexError。
    """
    if decision.forecast != decision.alternative or decision.team == decision.rival:
        return decision
    if [item[0] for item in decision.team] != [item[0] for item in decision.rival]:
        return decision

    start = perf_counter()
    towers = Counter((p, k) for board in boards for p, k in board.items() if TOWERS[k].damage)

    def exposure(team: Team) -> int:
        return sum(
            waves
            for (pos, kind), waves in towers.items()
            for item in team
            for cell in item[1][:-1]
            if dist(pos, cell) <= TOWERS[kind].radius
        )

    swap = exposure(decision.rival) < exposure(decision.team)
    return replace(
        decision,
        team=decision.rival if swap else decision.team,
        rival=decision.team if swap else decision.rival,
        ms=decision.ms + round((perf_counter() - start) * 1000),
    )
