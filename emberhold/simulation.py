"""确定性战斗模拟。智能体试算和最终战斗调用同一个模拟器。"""

from dataclasses import dataclass
from heapq import heappop, heappush
from typing import NamedTuple

from .config import ADJ, CORE, GATES, GROUND, HP, TOWERS, UNITS, Board, Cell, Route, Team, dist


class Frame(NamedTuple):
    """一拍的回放数据。只存普通数值，不与模拟器中的活体对象共享可变状态。"""

    before: list[tuple[int, int, Cell, int]]  # 开火前的编号、兵种、位置、生命
    shots: list[tuple[Cell, int, int, bool]]  # 塔位置、目标编号、伤害、是否击杀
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
    """固定布防下的可通行格、射程与风险图。一波内所有编队共用这份数据。"""

    def __init__(self, board: Board):
        """把锁定的建筑转换为有序塔表，并缓存每个可通行格的火力信息。"""
        self.cells = GROUND - set(board)
        # 先按行，再按列确定射击次序，防止建造先后影响同拍集火。
        self.towers = [
            (p, TOWERS[board[p]]) for p in sorted(board, key=lambda p: p[::-1]) if board[p] != 3
        ]
        self.cover = {
            p: [i for i, (q, tower) in enumerate(self.towers) if dist(p, q) <= tower.radius]
            for p in self.cells
        }
        # 风险只用于生成候选。实际伤害必须考虑射击节奏、目标选择和移动速度。
        self.risk = {
            p: sum(self.towers[i][1].damage / self.towers[i][1].interval for i in ids)
            for p, ids in self.cover.items()
        }

    def routes(self) -> list[Route]:
        """逐入口运行 Dijkstra。三档权重分别偏向最短路、折中和避开火力。"""

        def search(gate: Cell, weight: float) -> Route | None:
            """从指定入口求给定风险权重下的最低代价路线。不可达时返回 None。"""
            # 最小堆先比较总成本；相同成本时再比较坐标序列，确保结果稳定。
            heap = [(0, (gate,))]
            done = set()
            while heap:
                cost, path = heappop(heap)
                cell = path[-1]
                if cell in done:
                    continue
                if cell == CORE:
                    return path
                done.add(cell)
                for neighbor in ADJ[cell]:
                    if neighbor in self.cells and neighbor not in done:
                        # 先射击后移动，风险应记在离开的格子，而非将要进入的格子。
                        heappush(heap, (cost + 1 + weight * self.risk[cell], path + (neighbor,)))
            return None

        candidates = (search(g, k) for g in GATES for k in (0, 0.12, 1))
        return sorted({p for p in candidates if p})

    def simulate(self, team: Team, record: bool = False, hp: int = HP) -> Result:
        """从第 0 拍开始执行开火、移动、结算。仅正式战斗需要保存回放。"""
        live = [
            Soldier(len(path) - 1, UNITS[k].health, j, k, path) for j, (k, path) in enumerate(team)
        ]
        damage = leaks = tick = 0
        frames = []
        while live and damage < hp:
            if record:
                shots, events = [], []
                before = [(u.index, u.kind, u.position, u.health) for u in live]
            for idx, (pos, tower) in enumerate(self.towers):
                if tick % tower.interval:
                    continue
                # 剩余路程相同时优先击杀残血单位，再以稳定编号决定顺序。
                target = min(
                    (u for u in live if idx in self.cover[u.position]),
                    key=lambda u: (u.left, u.health, u.index),
                    default=None,
                )
                if target is None:
                    continue
                target.health -= tower.damage
                if record:
                    shots.append((pos, target.index, tower.damage, target.health <= 0))
                # 立即移除，避免后续的塔浪费射击，也防止死兵继续移动。
                if target.health <= 0:
                    live.remove(target)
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
