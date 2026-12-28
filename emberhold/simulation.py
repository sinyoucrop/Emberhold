"""确定性战斗模拟。智能体试算和最终战斗调用同一个模拟器。"""

from dataclasses import dataclass
from heapq import heappop, heappush
from typing import NamedTuple

from .config import (
    HP,
    MORTAR_SPLASH_RADIUS,
    MORTAR_SPLASH_RATIO,
    TOWERS,
    UNITS,
    Board,
    Cell,
    Route,
    Team,
    Tower,
    dist,
)
from .modifiers import NONE_MODIFIER, WaveModifier
from .terrain import CLASSIC_MAP, MapLayout


class Frame(NamedTuple):
    """一拍的回放数据。只存普通数值，不与模拟器中的活体对象共享可变状态。"""

    before: list[tuple[int, int, Cell, int]]  # 开火前的编号、兵种、位置、生命
    shots: list[tuple[Cell, int, int, bool]]  # 塔位置、目标编号、伤害、是否击杀（含溅射命中）
    after: dict[int, tuple[Cell, int, int]]  # 移动后仍在场的单位及其位置、生命、剩余步数
    events: list[tuple[int, int]]  # 发生突破的单位编号及对应伤害
    damage: int  # 截至这一拍的累计损血，最多扣至炉心归零


@dataclass
class Result:
    """单波结算。关闭记录时保留同样的伤害与突破人数，帧列表为空。"""

    damage: int
    leaks: int
    frames: list[Frame]


@dataclass(slots=True)
class Soldier:
    """一名士兵的临时状态，每次推演都重新创建，路径本身是不可变元组。"""

    left: int
    health: int
    index: int
    kind: int
    path: Route

    @property
    def position(self) -> Cell:
        """从终点倒推当前位置。剩余 0 步时应恰好落在路径最后一格。"""
        return self.path[-1 - self.left]

    def move(self, tick: int) -> None:
        """重甲在奇数拍停步。幽影剩余一格时只走到炉心，避免越界。"""
        if self.kind == 1 and tick % 2:
            return
        self.left = max(0, self.left - (2 if self.kind == 2 else 1))


class Field:
    """固定布防、地形与波次词条下的可通行格、射程与风险图。一波内所有编队共用。"""

    def __init__(
        self,
        board: Board,
        terrain: MapLayout = CLASSIC_MAP,
        modifier: WaveModifier = NONE_MODIFIER,
    ):
        """把锁定的建筑转换为有序有效塔表，并缓存普通地面与幽影穿障的火力信息。"""
        self.terrain = terrain
        self.modifier = modifier
        self.cells = terrain.ground - set(board)
        self.shadow_cells = terrain.ground - {p for p, k in board.items() if k != 3}
        # 先按行，再按列确定射击次序，防止建造先后影响同拍集火。
        raw_towers = [
            (p, board[p], TOWERS[board[p]])
            for p in sorted(board, key=lambda p: p[::-1])
            if board[p] != 3
        ]
        jammed: set[Cell] = set()
        if modifier.emp_count > 0 and raw_towers:
            core = terrain.spec.core
            nearest = sorted(
                raw_towers, key=lambda item: (dist(item[0], core), item[0][1], item[0][0])
            )
            jammed = {item[0] for item in nearest[: modifier.emp_count]}
        self.jammed_towers: frozenset[Cell] = frozenset(jammed)

        self.towers: list[tuple[Cell, Tower]] = []
        self.tower_kinds: list[int] = []
        for pos, kind, base in raw_towers:
            eff = Tower(
                base.name,
                base.cost,
                modifier.effective_radius(base.radius),
                base.damage,
                base.interval + (1 if pos in self.jammed_towers else 0),
            )
            self.towers.append((pos, eff))
            self.tower_kinds.append(kind)

        # 幽影可经过路障格，因此覆盖表须覆盖全部 shadow_cells；对外 cover/risk 仍按 ground cells 暴露。
        self._shadow_cover = {
            p: [i for i, (q, tower) in enumerate(self.towers) if dist(p, q) <= tower.radius]
            for p in self.shadow_cells
        }
        self._shadow_risk = {
            p: sum(self.towers[i][1].damage / self.towers[i][1].interval for i in ids)
            for p, ids in self._shadow_cover.items()
        }
        self.cover = {p: self._shadow_cover[p] for p in self.cells}
        self.risk = {p: self._shadow_risk[p] for p in self.cells}

    def find_route(
        self, gate: Cell, weight: float, *, pass_barricades: bool = False
    ) -> Route | None:
        """用 A* 找累计风险代价最低的通路。地图与战术预览共用这份搜索实现。

        每条边代价至少为 1，而移动一步最多缩短 1 格曼哈顿距离。
        因此 h 不高估余下代价，满足一致性，第一次取出终点即可结束。
        """
        if weight < 0:
            raise ValueError("风险权重不能为负数")
        walkable = self.shadow_cells if pass_barricades else self.cells
        if gate not in walkable:
            return None
        risk = self._shadow_risk if pass_barricades else self.risk
        core = self.terrain.spec.core
        # 堆按 f=g+h 排序，同分按整条路径的坐标序列决定，保留稳定的重放顺序。
        heap = [(float(dist(gate, core)), (gate,), 0.0)]
        best = {gate: (0.0, (gate,))}
        while heap:
            _, path, cost = heappop(heap)
            cell = path[-1]
            if best[cell] != (cost, path):
                continue
            if cell == core:
                return path
            # 先射击后移动，计入离开格的风险；代价相同时保留字典序较小的路径。
            new_cost = cost + 1.0 + weight * risk[cell]
            for neighbor in self.terrain.adj[cell]:
                if neighbor not in walkable:
                    continue
                new_path = path + (neighbor,)
                candidate = (new_cost, new_path)
                if neighbor in best and best[neighbor] <= candidate:
                    continue
                best[neighbor] = candidate
                heappush(heap, (new_cost + dist(neighbor, core), new_path, new_cost))
        return None

    def routes(self, *, pass_barricades: bool = False) -> list[Route]:
        """对每个入口分别偏向最短路、折中和避火，去重后按坐标序列稳定排序。"""
        candidates = (
            self.find_route(g, k, pass_barricades=pass_barricades)
            for g in self.terrain.spec.gates
            for k in (0, 0.12, 1)
        )
        return sorted({p for p in candidates if p})

    def simulate(self, team: Team, record: bool = False, hp: int = HP) -> Result:
        """从第 0 拍开始执行开火、溅射、移动、结算。仅正式战斗需要保存回放。"""
        live = [
            Soldier(len(path) - 1, self.modifier.unit_health(k), j, k, path)
            for j, (k, path) in enumerate(team)
        ]
        damage = leaks = tick = 0
        frames: list[Frame] = []
        while live and damage < hp:
            if record:
                shots: list[tuple[Cell, int, int, bool]] = []
                events: list[tuple[int, int]] = []
                before = [(u.index, u.kind, u.position, u.health) for u in live]
            # 同一拍内所有塔先于士兵行动。每个士兵只查一次覆盖表，
            # 按塔号分组，避开逐塔扫描全场。目标优先级必须在每次命中后重新比较。
            targets: dict[int, list[Soldier]] = {}
            for unit in live:
                for idx in self._shadow_cover[unit.position]:
                    if tick % self.towers[idx][1].interval == 0:
                        targets.setdefault(idx, []).append(unit)
            for idx in sorted(targets):
                pos, tower = self.towers[idx]
                target = min(
                    (unit for unit in targets[idx] if unit.health > 0),
                    key=lambda u: (u.left, u.health, u.index),
                    default=None,
                )
                if target is None:
                    continue
                target_pos = target.position
                target.health -= tower.damage
                if record:
                    shots.append((pos, target.index, tower.damage, target.health <= 0))
                # 迫击炮具备范围溅射：对距主目标曼哈顿距离 <= 1 的其余敌军造成半额伤害。
                if self.tower_kinds[idx] == 2:
                    splash = int(tower.damage * MORTAR_SPLASH_RATIO)
                    if splash > 0:
                        for other in live:
                            if (
                                other is not target
                                and dist(other.position, target_pos) <= MORTAR_SPLASH_RADIUS
                            ):
                                other.health -= splash
                                if record:
                                    shots.append((pos, other.index, splash, other.health <= 0))
                # 立即移除本轮阵亡单位，避免后续防塔浪费射击，也防止死兵继续移动。
                live = [u for u in live if u.health > 0]
            # 遍历副本，避免移除突破者时跳过队伍中的下一人。
            for unit in live[:]:
                unit.move(tick)
                if unit.left == 0:
                    hit = UNITS[unit.kind].damage
                    damage += hit
                    leaks += 1
                    if record:
                        events.append((unit.index, hit))
                    live.remove(unit)
                    if damage >= hp:
                        break
            if record:
                after = {u.index: (u.position, u.health, u.left) for u in live}
                frames.append(Frame(before, shots, after, events, min(damage, hp)))
            tick += 1
        return Result(min(damage, hp), leaks, frames)
