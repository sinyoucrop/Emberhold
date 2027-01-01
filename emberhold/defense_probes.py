"""防线压力测试：各门独立发兵，固定兵种和出发时刻，每次试放后重新寻路。

只使用公开预算和规则。与攻城规划器隔离，以下测试不预测真实波次的编队。
"""

from dataclasses import dataclass

from .config import HP, Board, Cell, Route, Team, compact_order
from .modifiers import NONE_MODIFIER, WaveModifier
from .rules import inventory
from .simulation import Field
from .terrain import CLASSIC_MAP, MapLayout


@dataclass(frozen=True)
class Probe:
    """一种公开演练队形。delay 表示相邻单位的出发间隔。"""

    name: str
    kinds: tuple[int, ...]
    delay: int = 0

    def deploy(self, ground: Route, shadow: Route) -> Team:
        """普通兵走地面，幽影允许穿过路障。队形不依赖任何实际 AI 决策。"""
        return tuple(
            compact_order(kind, shadow if kind == 2 else ground, self.delay * i)
            for i, kind in enumerate(self.kinds)
        )


def make_probes(wave: int, budget: int, modifier: WaveModifier) -> tuple[Probe, ...]:
    """按零基波次、已含词条的预算配兵。费用不够时跳过买不起的主力兵种。"""
    kinds = range(3 if wave >= 2 else 2)
    caps = inventory(wave, budget, modifier)
    probes = []
    for kind, name in zip(kinds, ("斥候齐发", "重甲推进", "幽影突袭")):
        count = caps[kind]
        rest = budget - count * modifier.unit_cost(kind)
        if not count:
            continue
        # 重甲及幽影队用余款补斥候，以便在相同预算下比较。
        units = (kind,) * count + (0,) * (
            min(caps[0], rest // modifier.unit_cost(0)) if kind else 0
        )
        probes.append(Probe(name, units))
        if kind == 0 and count > 1:
            probes.append(Probe("斥候错峰", units, 1))
    if not probes:
        raise ValueError("演练预算无法购买任何兵种")
    return tuple(probes)


@dataclass(frozen=True)
class GatePressure:
    """固定一个入口，逐队取直行和避火两次进攻中的较大损血。"""

    gate: Cell
    name: str
    losses: tuple[int, ...]

    @property
    def peak(self) -> int:
        return max(self.losses)

    @property
    def mean(self) -> float:
        return sum(self.losses) / len(self.losses)


@dataclass(frozen=True)
class Pressure:
    """所有入口使用同一套队形。用满血炉心测损血，用当前生命判断失守。"""

    gates: tuple[GatePressure, ...]
    hp: int

    @property
    def case_count(self) -> int:
        return sum(len(g.losses) for g in self.gates)

    @property
    def total(self) -> int:
        return sum(sum(g.losses) for g in self.gates)

    @property
    def mean(self) -> float:
        return self.total / self.case_count

    @property
    def peak(self) -> int:
        return max(g.peak for g in self.gates)

    @property
    def defeats(self) -> int:
        return sum(loss >= self.hp for g in self.gates for loss in g.losses)

    @property
    def rank(self) -> tuple[int, int, int]:
        """从小到大：先减少失守组合，再压低最坏损血和累计损血。"""
        return self.defeats, self.peak, self.total


class Drill:
    """锁定地图、波次、剩余生命与词条，在多个候选棋盘上重复相同压力测试。"""

    def __init__(
        self,
        wave: int,
        hp: int,
        terrain: MapLayout = CLASSIC_MAP,
        modifier: WaveModifier = NONE_MODIFIER,
    ):
        if type(hp) is not int or not 1 <= hp <= HP:
            raise ValueError(f"当前生命必须为 1 至 {HP} 的整数")
        self.budget = modifier.effective_budget(wave, terrain.spec.budget)
        self.probes = make_probes(wave, self.budget, modifier)
        self.terrain = terrain
        self.modifier = modifier
        self.wave = wave
        self.hp = hp

    def paths(self, field: Field, gate: Cell) -> tuple[tuple[Route, Route], ...]:
        """按最短、避火两种策略生成普通与穿障路线，没有路障或幽影时复用。"""
        pairs = []
        for weight in (0, 1):
            normal = field.find_route(gate, weight)
            shadow = normal
            if self.wave >= 2 and field.shadow_cells != field.cells:
                shadow = field.find_route(gate, weight, pass_barricades=True)
            if not normal or not shadow:
                raise ValueError(f"入口 {gate} 无法到达炉心")
            pair = normal, shadow
            if pair not in pairs:
                pairs.append(pair)
        return tuple(pairs)

    def measure(self, board: Board) -> Pressure:
        """每次在新防线上重建火力表，重新计算干扰目标和每门的绕行路线。"""
        field = Field(board, self.terrain, self.modifier)
        spec = self.terrain.spec
        gates = []
        for gate, name in zip(spec.gates, spec.gate_names, strict=True):
            pairs = self.paths(field, gate)
            losses = []
            for probe in self.probes:
                teams = dict.fromkeys(probe.deploy(*pair) for pair in pairs)
                losses.append(max(field.simulate(team, hp=HP).damage for team in teams))
            gates.append(GatePressure(gate, name, tuple(losses)))
        return Pressure(tuple(gates), self.hp)
