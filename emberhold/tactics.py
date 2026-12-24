"""布防阶段的战术态势分析。纯只读复用 Field 风险口径，不依赖 pygame。"""

from dataclasses import dataclass
from heapq import heappop, heappush
from typing import NamedTuple

from .config import (
    ADJ,
    BUILDABLE,
    CORE,
    GATE_NAMES,
    GATES,
    TOWERS,
    Board,
    Cell,
    Route,
    dist,
)
from .rules import connected
from .simulation import Field

# 火力档位阈值（每拍平均伤害）：单狙 10、单炮 12、单机枪 14、双狙 20、机枪+迫击炮 26。
RISK_THRESHOLDS = (0.0, 12.0, 22.0, 34.0)


class GateRoute(NamedTuple):
    """单扇城门的避火候选路线及其累计暴露火力。"""

    gate_index: int
    gate_name: str
    path: Route
    steps: int
    exposure: float


class PlacementPreview(NamedTuple):
    """悬停试放单个建筑时的战术变化预估，不会修改真实棋盘。"""

    new_covered: int
    total_in_range: int
    route_step_delta: int
    weakest_exposure_before: float
    weakest_exposure_after: float


@dataclass(frozen=True)
class DefenseMap:
    """当前防线的火力覆盖、盲区与三门避火路线摘要。"""

    risk: dict[Cell, float]
    coverage: dict[Cell, int]
    max_risk: float
    covered_cells: int
    total_cells: int
    blindspots: frozenset[Cell]
    safest_routes: tuple[GateRoute, ...]
    weakest_gate: GateRoute | None

    @property
    def coverage_ratio(self) -> float:
        """返回已被至少一座攻击塔覆盖的可通行格比例。"""
        return self.covered_cells / self.total_cells if self.total_cells else 0.0


def risk_level(value: float) -> int:
    """将单格平均火力映射为 0–4 档位（0 为盲区，4 为高密度交叉火力区）。

    输入为非负浮点火力值。采用按塔型数值标定的绝对阈值，保证单塔布防时
    画面温和、交叉集火时层次分明，不随全局最大值剧烈跳变。
    """
    if value <= RISK_THRESHOLDS[0]:
        return 0
    if value <= RISK_THRESHOLDS[1]:
        return 1
    if value <= RISK_THRESHOLDS[2]:
        return 2
    if value <= RISK_THRESHOLDS[3]:
        return 3
    return 4


def _safest_route(field: Field, gate: Cell, weight: float = 1.0) -> Route | None:
    """沿用 Field.routes 的 Dijkstra 代价口径，返回指定城门的最低风险路径。

    离开一格的代价为 1 + weight * risk[cell]（先开火再移动）。最小堆在代价相同时
    按坐标序列字典序打破平局，确保与模拟器的路线生成完全确定且一致。
    """
    if gate not in field.cells:
        return None
    heap: list[tuple[float, Route]] = [(0.0, (gate,))]
    done: set[Cell] = set()
    while heap:
        cost, path = heappop(heap)
        cell = path[-1]
        if cell in done:
            continue
        if cell == CORE:
            return path
        done.add(cell)
        for neighbor in ADJ[cell]:
            if neighbor in field.cells and neighbor not in done:
                heappush(heap, (cost + 1.0 + weight * field.risk[cell], path + (neighbor,)))
    return None


def route_exposure(field: Field, path: Route) -> float:
    """累计路线沿途所有离开格（不含炉心终点）的平均火力暴露值。"""
    return sum(field.risk[cell] for cell in path[:-1])


def analyze_defense(board: Board) -> DefenseMap:
    """基于当前公开棋盘计算火力热力图、盲区与三门避火路线。

    规则依据与边界说明：
    - 火力口径与 Field.risk 完全一致：对覆盖该格的攻击塔累加 damage / interval，
      路障占格但不产生火力覆盖。
    - 每扇可达城门取 weight=1.0 的避火路线，按 (暴露火力, 步数, 入口编号)
      选出最薄弱入口（weakest_gate），便于玩家直观发现防线缺口。
    - 本函数只读，不修改输入 board，也不触发智能体配兵搜索。
    """
    field = Field(board)
    risk = dict(field.risk)
    coverage = {cell: len(ids) for cell, ids in field.cover.items()}
    blindspots = frozenset(cell for cell, count in coverage.items() if count == 0)
    max_risk = max(risk.values(), default=0.0)
    covered_cells = len(coverage) - len(blindspots)

    routes: list[GateRoute] = []
    for idx, gate in enumerate(GATES):
        path = _safest_route(field, gate, weight=1.0)
        if path is not None:
            routes.append(
                GateRoute(
                    gate_index=idx,
                    gate_name=GATE_NAMES[idx],
                    path=path,
                    steps=len(path) - 1,
                    exposure=route_exposure(field, path),
                )
            )
    weakest = min(
        routes, key=lambda item: (item.exposure, item.steps, item.gate_index), default=None
    )
    return DefenseMap(
        risk=risk,
        coverage=coverage,
        max_risk=max_risk,
        covered_cells=covered_cells,
        total_cells=len(coverage),
        blindspots=blindspots,
        safest_routes=tuple(routes),
        weakest_gate=weakest,
    )


def preview_placement(
    board: Board,
    cell: Cell,
    tower_kind: int,
    base: DefenseMap | None = None,
) -> PlacementPreview | None:
    """预估在指定空位建造一座建筑后的覆盖增量与路线变化。

    输入为当前棋盘、目标格坐标与建筑编号（0–3）。若位置不可建造、已被占用、
    编号越界或建造后会破坏双通路连通，则返回 None。原棋盘不会被修改。
    """
    if cell not in BUILDABLE or cell in board or tower_kind not in range(len(TOWERS)):
        return None
    if not connected(set(board) | {cell}):
        return None

    before = base if base is not None else analyze_defense(board)
    trial_board = dict(board)
    trial_board[cell] = tower_kind
    after = analyze_defense(trial_board)

    tower = TOWERS[tower_kind]
    if tower_kind == 3:
        total_in_range = 0
        new_covered = 0
    else:
        in_range = [p for p in after.risk if dist(p, cell) <= tower.radius]
        total_in_range = len(in_range)
        new_covered = sum(1 for p in in_range if before.coverage.get(p, 0) == 0)

    before_steps = sum(route.steps for route in before.safest_routes)
    after_steps = sum(route.steps for route in after.safest_routes)
    before_weak = before.weakest_gate.exposure if before.weakest_gate else 0.0
    after_weak = after.weakest_gate.exposure if after.weakest_gate else 0.0
    return PlacementPreview(
        new_covered=new_covered,
        total_in_range=total_in_range,
        route_step_delta=after_steps - before_steps,
        weakest_exposure_before=before_weak,
        weakest_exposure_after=after_weak,
    )
