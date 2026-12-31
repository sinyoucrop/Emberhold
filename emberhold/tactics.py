"""布防阶段的战术态势分析。纯只读复用 Field 风险口径，不依赖 pygame。"""

from dataclasses import dataclass
from typing import NamedTuple

from .config import (
    TOWERS,
    Board,
    Cell,
    Route,
    dist,
)
from .modifiers import NONE_MODIFIER, WaveModifier
from .rules import connected, has_adjacent_attack_tower
from .simulation import Field
from .terrain import CLASSIC_MAP, MapLayout

# 火力档位阈值（每拍平均伤害）：单炮 9.33、单狙 11、单机枪 12、双狙 22、机枪+狙击 23.0。
# 维持既有阈值以兼容战术热力覆盖测试，确保 0–4 档位层次清晰。
RISK_THRESHOLDS = (0.0, 11.5, 22.0, 34.0)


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
    """当前防线的火力覆盖、盲区、受干扰防塔与各门避火路线摘要。"""

    risk: dict[Cell, float]
    coverage: dict[Cell, int]
    max_risk: float
    covered_cells: int
    total_cells: int
    blindspots: frozenset[Cell]
    safest_routes: tuple[GateRoute, ...]
    weakest_gate: GateRoute | None
    jammed_towers: frozenset[Cell] = frozenset()
    shadow_routes: tuple[GateRoute, ...] = ()
    shadow_weakest_gate: GateRoute | None = None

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


def route_exposure(field: Field, path: Route, *, pass_barricades: bool = False) -> float:
    """累计路线沿途所有离开格（不含炉心终点）的平均火力暴露值。"""
    risk_map = field._shadow_risk if pass_barricades else field.risk
    return sum(risk_map[cell] for cell in path[:-1])


def analyze_defense(
    board: Board,
    *,
    terrain: MapLayout = CLASSIC_MAP,
    modifier: WaveModifier = NONE_MODIFIER,
    include_shadow: bool = False,
) -> DefenseMap:
    """基于当前公开棋盘、地形与词条计算火力热力图、盲区与各门避火路线。

    规则依据与边界说明：
    - 火力口径与 Field.risk 完全一致：对覆盖该格的攻击塔累加有效 damage / interval，
      路障占格但不产生火力覆盖；浓雾减射程与电磁干扰减速均实时计入。
    - 每扇可达城门取 weight=1.0 的避火路线，按 (暴露火力, 步数, 入口编号)
      选出最薄弱入口（weakest_gate），便于玩家直观发现防线缺口。
    - 当 include_shadow=True 且棋盘存在路障时，额外计算幽影穿障避火路线与最薄弱入口。
    - 本函数只读，不修改输入 board，也不触发智能体配兵搜索。
    """
    field = Field(board, terrain=terrain, modifier=modifier)
    risk = dict(field.risk)
    coverage = {cell: len(ids) for cell, ids in field.cover.items()}
    blindspots = frozenset(cell for cell, count in coverage.items() if count == 0)
    max_risk = max(risk.values(), default=0.0)
    covered_cells = len(coverage) - len(blindspots)

    spec = terrain.spec
    routes: list[GateRoute] = []
    for idx, gate in enumerate(spec.gates):
        path = field.find_route(gate, weight=1.0)
        if path is not None:
            routes.append(
                GateRoute(
                    gate_index=idx,
                    gate_name=spec.gate_names[idx],
                    path=path,
                    steps=len(path) - 1,
                    exposure=route_exposure(field, path),
                )
            )
    weakest = min(
        routes, key=lambda item: (item.exposure, item.steps, item.gate_index), default=None
    )

    shadow_routes: list[GateRoute] = []
    shadow_weakest: GateRoute | None = None
    if include_shadow and any(kind == 3 for kind in board.values()):
        for idx, gate in enumerate(spec.gates):
            path = field.find_route(gate, weight=1.0, pass_barricades=True)
            if path is not None:
                shadow_routes.append(
                    GateRoute(
                        gate_index=idx,
                        gate_name=spec.gate_names[idx],
                        path=path,
                        steps=len(path) - 1,
                        exposure=route_exposure(field, path, pass_barricades=True),
                    )
                )
        shadow_weakest = min(
            shadow_routes,
            key=lambda item: (item.exposure, item.steps, item.gate_index),
            default=None,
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
        jammed_towers=field.jammed_towers,
        shadow_routes=tuple(shadow_routes),
        shadow_weakest_gate=shadow_weakest,
    )


def preview_placement(
    board: Board,
    cell: Cell,
    tower_kind: int,
    base: DefenseMap | None = None,
    *,
    terrain: MapLayout = CLASSIC_MAP,
    modifier: WaveModifier = NONE_MODIFIER,
) -> PlacementPreview | None:
    """预估在指定空位建造一座建筑后的覆盖增量与路线变化。

    输入为当前棋盘、目标格坐标与建筑编号（0–3）。若位置不可建造、位于炉心护域、
    已被占用、攻击塔与已有攻击塔 8 邻紧贴、路障超上限、编号越界或建造后会破坏
    连通约束，则返回 None。原棋盘不变。
    """
    if cell not in terrain.buildable or cell in board or tower_kind not in range(len(TOWERS)):
        return None
    if tower_kind < 3 and has_adjacent_attack_tower(board, cell):
        return None
    if tower_kind == 3 and sum(1 for k in board.values() if k == 3) >= terrain.spec.max_barricades:
        return None
    if not connected(set(board) | {cell}, terrain=terrain):
        return None

    before = (
        base if base is not None else analyze_defense(board, terrain=terrain, modifier=modifier)
    )
    trial_board = dict(board)
    trial_board[cell] = tower_kind
    after = analyze_defense(trial_board, terrain=terrain, modifier=modifier)

    tower = TOWERS[tower_kind]
    if tower_kind == 3:
        total_in_range = 0
        new_covered = 0
    else:
        eff_radius = modifier.effective_radius(tower.radius)
        in_range = [p for p in after.risk if dist(p, cell) <= eff_radius]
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
