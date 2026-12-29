"""布防参谋。先按通道火力筛选落点，再按公开演练结果比较单座、组合与存钱。"""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations

from .config import TOWERS, Board, Cell, dist
from .defense_probes import Drill, Pressure
from .modifiers import NONE_MODIFIER, WaveModifier
from .rules import build_error
from .simulation import Field
from .terrain import CLASSIC_MAP, MapLayout

# 每类候选分别保留，避免长射程塔包揽所有试算名额。
DEFAULT_SITES = 5
PAIR_LIMIT = 12


@dataclass(frozen=True)
class Placement:
    cell: Cell
    kind: int

    @property
    def cost(self) -> int:
        return TOWERS[self.kind].cost

    @property
    def name(self) -> str:
        return TOWERS[self.kind].name


@dataclass(frozen=True)
class Comparison:
    """按相同顺序记录的攻防演练。正收益表示建造后减少损血。"""

    builds: tuple[Placement, ...]
    before: Pressure
    after: Pressure

    @property
    def cost(self) -> int:
        return sum(p.cost for p in self.builds)

    @property
    def useful(self) -> bool:
        return self.after.rank < self.before.rank

    @property
    def saved(self) -> int:
        return self.before.total - self.after.total

    @property
    def gain(self) -> float:
        return self.saved / self.before.case_count

    @property
    def efficiency(self) -> float:
        """折算每 10 金币减少的平均损血，允许出现负值。"""
        return 10 * self.gain / self.cost

    def order(self, economy: bool = False) -> tuple:
        """两种排序都优先减少失守数。节约模式随后按单位投入收益排序。"""
        efficiency = Fraction(self.saved, self.cost) if economy else 0
        return (
            not self.useful,
            self.after.defeats,
            -efficiency,
            self.after.peak,
            self.after.total,
            self.cost,
            tuple((p.kind, p.cell[1], p.cell[0]) for p in self.builds),
        )

    def explain(self) -> str:
        """用实际演练给出简短解释，区分无收益、局部退化和失守风险。"""
        fewer = self.before.defeats - self.after.defeats
        if fewer:
            return f"失守组合减少 {fewer} 组" if fewer > 0 else f"失守组合增加 {-fewer} 组"
        peak = self.before.peak - self.after.peak
        if peak:
            return f"最大损血减少 {peak} 点" if peak > 0 else f"最大损血增加 {-peak} 点"
        if self.saved < 0:
            return f"平均多损失 {-self.gain:.1f} 点，建议换位"
        if not self.saved:
            return "整体指标持平，可以保留金币"
        pairs = zip(self.before.gates, self.after.gates, strict=True)
        a, b = max(pairs, key=lambda pair: pair[0].mean - pair[1].mean)
        return f"{a.name}平均少损失 {a.mean - b.mean:.1f} 点"


def best_by_kind(results: list[Comparison], *, economy: bool = False) -> tuple[Comparison, ...]:
    """每个建筑类型只展示最佳落点，不过滤无效方案，便于玩家比较或存钱。"""
    choices = {}
    for result in sorted(results, key=lambda item: item.order(economy)):
        choices.setdefault(result.builds[0].kind, result)
    return tuple(choices.values())


def preview_purchase(
    board: Board, cash: int, builds: tuple[Placement, ...], terrain: MapLayout
) -> tuple[Board, int]:
    """在副本上按顺序验算费用与通路。任何一项失败时原棋盘都不受影响。"""
    trial = dict(board)
    for item in builds:
        if type(item.kind) is not int or not 0 <= item.kind < len(TOWERS):
            raise ValueError("无效建筑编号")
        reason = build_error(trial, cash, item.cell, item.kind, terrain)
        if reason:
            raise ValueError(reason)
        trial[item.cell] = item.kind
        cash -= item.cost
    return trial, cash


class Advisor:
    """一次准备阶段的只读快照。既支持自动选址，又支持玩家指定地块对照。"""

    def __init__(
        self,
        board: Board,
        cash: int,
        wave: int,
        hp: int,
        *,
        terrain: MapLayout = CLASSIC_MAP,
        modifier: WaveModifier = NONE_MODIFIER,
    ):
        if type(cash) is not int or cash < 0:
            raise ValueError("金币必须为非负整数")
        self.board = dict(board)
        self.cash = cash
        self.drill = Drill(wave, hp, terrain, modifier)
        self.before = self.drill.measure(self.board)
        self._cache: dict[tuple[Placement, ...], Comparison] = {}

    def reason(self, placement: Placement) -> str:
        """共享正式建造校验，除了价格还检查入口、护域、通路和路障总量。"""
        if type(placement.kind) is not int or not 0 <= placement.kind < len(TOWERS):
            return "无效建筑编号"
        return build_error(
            self.board, self.cash, placement.cell, placement.kind, terrain=self.drill.terrain
        )

    def compare(self, *builds: Placement) -> Comparison:
        """模拟一次购买。非法位置给出原因，重复比较不重新寻路。"""
        if not 1 <= len(builds) <= 2:
            raise ValueError("每次仅比较一至两座建筑")
        # 先拒绝 bool，防止 True 与已缓存的 1 命中同一个键。
        if any(type(p.kind) is not int or any(type(v) is not int for v in p.cell) for p in builds):
            raise ValueError("建筑编号和坐标必须是整数")
        if builds not in self._cache:
            board, _ = preview_purchase(self.board, self.cash, builds, self.drill.terrain)
            self._cache[builds] = Comparison(builds, self.before, self.drill.measure(board))
        return self._cache[builds]

    def at(self, cell: Cell) -> list[Comparison]:
        """对指定格逐一试放可购买的建筑。无可用建筑时返回空列表。"""
        placements = [Placement(cell, kind) for kind in range(len(TOWERS))]
        return [self.compare(p) for p in placements if not self.reason(p)]

    def _corridors(self) -> tuple[Counter[Cell], Counter[Cell]]:
        """根据各门压力加权统计通道，路障只能引导普通地面兵。"""
        field = Field(self.board, self.drill.terrain, self.drill.modifier)
        traffic = Counter()
        ground = Counter()
        for gate in self.before.gates:
            for path, shadow in self.drill.paths(field, gate.gate):
                for cell in path[:-1]:
                    ground[cell] += 1 + gate.peak
                    traffic[cell] += (1 + gate.peak) / (1 + field.risk[cell] / TOWERS[0].damage)
                if shadow != path:
                    for cell in shadow[:-1]:
                        traffic[cell] += 1 + gate.peak
        return traffic, ground

    def candidates(self, sites: int = DEFAULT_SITES) -> tuple[Placement, ...]:
        """先排位再验合法性，各类型优先保留分散位置，数量不足时再填近邻。

        攻击塔优先覆盖当前火力薄弱、来兵通道密集的格子。路障优先截断常用通道。
        粗筛不决定最终建议，所有入选格都要重新寻路与战斗试算。
        """
        if type(sites) is not int or sites < 1:
            raise ValueError("每类试算位置数必须为正整数")
        terrain = self.drill.terrain
        cells = sorted(terrain.buildable - self.board.keys(), key=lambda p: p[::-1])
        if not cells or self.cash < min(t.cost for t in TOWERS):
            return ()
        traffic, ground = self._corridors()
        groups = []
        for kind, tower in enumerate(TOWERS):
            if tower.cost > self.cash:
                continue
            if (
                not tower.damage
                and list(self.board.values()).count(kind) >= terrain.spec.max_barricades
            ):
                continue
            radius = self.drill.modifier.effective_radius(tower.radius)
            if tower.damage:
                scores = {
                    p: sum(value for q, value in traffic.items() if 0 < dist(p, q) <= radius)
                    for p in cells
                }
            else:
                scores = ground
            ranked = sorted(cells, key=lambda p: -scores[p])
            kept, near = [], []
            for cell in ranked:
                if scores[cell] <= 0:
                    break
                placement = Placement(cell, kind)
                if any(dist(cell, other.cell) < 3 for other in kept):
                    near.append(placement)
                elif not self.reason(placement):
                    kept.append(placement)
                    if len(kept) == sites:
                        break
            for placement in near:
                if len(kept) >= sites:
                    break
                if not self.reason(placement):
                    kept.append(placement)
            groups.append(kept)
        depth = max(map(len, groups), default=0)
        return tuple(group[i] for i in range(depth) for group in groups if i < len(group))

    def trials(self, sites: int = DEFAULT_SITES) -> Iterator[Comparison]:
        """逐步返回试算，允许界面在候选之间处理输入和取消。"""
        for placement in self.candidates(sites):
            yield self.compare(placement)

    def pairs(self, singles: list[Comparison], limit: int = PAIR_LIMIT) -> Iterator[Comparison]:
        """有界双建筑搜索。先估算两者在各入口的互补性，再对入围组合联合试算。

        同一入口同一队形取两者较低损血，仅用于筛选。先覆盖不同塔型组合，
        再补足总名额，保留单独无效、联合才有用的路障或双塔机会。
        """
        if type(limit) is not int or limit < 0:
            raise ValueError("组合上限应为非负整数")
        if not limit:
            return
        options = []
        for a, b in combinations(singles, 2):
            left, right = a.builds[0], b.builds[0]
            if left.cell == right.cell or a.cost + b.cost > self.cash:
                continue
            combined = [
                min(x, y)
                for u, v in zip(a.after.gates, b.after.gates, strict=True)
                for x, y in zip(u.losses, v.losses, strict=True)
            ]
            score = (
                max(combined),
                sum(combined),
                a.after.total + b.after.total,
                -dist(left.cell, right.cell),
            )
            options.append((score, left, right))
        options.sort(key=lambda entry: entry[0])
        seen = set()
        first, remaining = [], []
        for _, left, right in options:
            key = tuple(sorted((left.kind, right.kind)))
            (remaining if key in seen else first).append((left, right))
            seen.add(key)
        count = 0
        for left, right in first + remaining:
            # 两个分别可建的格子，组合时可能堵路或触及路障总量上限。
            if build_error(
                self.board | {left.cell: left.kind},
                self.cash - left.cost,
                right.cell,
                right.kind,
                self.drill.terrain,
            ):
                continue
            yield self.compare(left, right)
            count += 1
            if count == limit:
                break

    def recommend(
        self, sites: int = DEFAULT_SITES, *, economy: bool = False, pair_limit: int = PAIR_LIMIT
    ) -> Comparison | None:
        """无合法候选或所有候选均未改善时返回 None，表示存钱。"""
        singles = list(self.trials(sites))
        results = singles + list(self.pairs(singles, pair_limit))
        best = min(results, key=lambda item: item.order(economy), default=None)
        return best if best and best.useful else None
