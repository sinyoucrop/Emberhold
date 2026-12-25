"""可复现地形与岩石分布模块。支持经典固定地形与基于种子的随机地形生成，不依赖 pygame。"""

import random
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass

from .config import CORE, GATES, ROCKS, Cell, N, dist

# 炉心周围曼哈顿距离不超过该值的格子划为炉心护域，禁止建造塔与路障。
CORE_BUFFER = 2
# 随机地形中各入口周围的最小净空曼哈顿距离，避免出生点被天然岩石堵死。
GATE_CLEARANCE = 2
# 默认随机地形岩石数量（经典地形为 29 格，随机地形取 26 格以兼顾通路多样性）。
DEFAULT_ROCK_COUNT = 26


@dataclass(frozen=True)
class MapLayout:
    """单局不可变地形数据，供规则校验、模拟器、战术热力与底图绘制共用。"""

    rocks: frozenset[Cell]
    ground: frozenset[Cell]
    core_zone: frozenset[Cell]
    buildable: frozenset[Cell]
    adj: dict[Cell, tuple[Cell, ...]]
    seed: int | None = None

    @property
    def is_classic(self) -> bool:
        """当前地形是否与经典默认岩石布局完全一致。"""
        return self.rocks == CLASSIC_ROCKS


CLASSIC_ROCKS: frozenset[Cell] = frozenset(ROCKS)
ALL_CELLS: frozenset[Cell] = frozenset((x, y) for x in range(N) for y in range(N))
CORE_ZONE: frozenset[Cell] = frozenset(
    p for p in ALL_CELLS if p != CORE and dist(p, CORE) <= CORE_BUFFER
)
PROTECTED_CELLS: frozenset[Cell] = frozenset(GATES) | {CORE} | CORE_ZONE


def _shortest_path(
    start: Cell,
    targets: frozenset[Cell],
    cells: frozenset[Cell] | set[Cell],
    adj: dict[Cell, tuple[Cell, ...]],
    excluded: Cell | None = None,
) -> list[Cell]:
    """广度优先搜索返回从 start 到 targets 集合中任意格的最短路径（不含 start）。"""
    if start not in cells or start == excluded:
        return []
    todo = deque([start])
    previous: dict[Cell, Cell | None] = {start: None}
    while todo:
        current = todo.popleft()
        if current in targets:
            path: list[Cell] = []
            while current != start:
                path.append(current)
                parent = previous[current]
                assert parent is not None
                current = parent
            return path
        for neighbor in adj[current]:
            if neighbor in cells and neighbor != excluded and neighbor not in previous:
                previous[neighbor] = current
                todo.append(neighbor)
    return []


def check_connectivity(
    ground: frozenset[Cell],
    adj: dict[Cell, tuple[Cell, ...]],
    blocks: Iterable[Cell],
) -> tuple[bool, bool]:
    """核验障碍放置后的两项拓扑约束。

    返回 `(all_gates_reachable, two_disjoint_paths)`：
    - `all_gates_reachable`：三座城门各自均存在通往炉心的四邻通路（防止封死单门）。
    - `two_disjoint_paths`：炉心到入口集合存在两条除炉心外不共用格子的通路（防单点瓶颈）。
    """
    cells = ground - set(blocks)
    core_target = frozenset({CORE})
    all_gates = all(bool(_shortest_path(gate, core_target, cells, adj)) for gate in GATES)
    if not all_gates:
        return False, False
    gate_targets = frozenset(GATES)
    path = _shortest_path(CORE, gate_targets, cells, adj)
    two_paths = bool(path) and all(
        bool(_shortest_path(CORE, gate_targets, cells, adj, excluded=cell)) for cell in path
    )
    return True, two_paths


def build_map(rocks: Iterable[Cell], *, seed: int | None = None) -> MapLayout:
    """从给定岩石坐标集合构建并校验 MapLayout。

    规则依据与边界条件：
    - 每个岩石坐标必须为棋盘范围内的二元整数元组，禁止以 bool 冒充 int。
    - 岩石不得占据入口、炉心或炉心护域（距离炉心 <= CORE_BUFFER）。
    - 岩石布局本身必须满足三门全连通与双不共格通路；非法时抛出 ValueError。
    """
    if seed is not None and type(seed) is not int:
        raise ValueError(f"地形种子必须是整数或 None，实际为 {seed!r}")

    parsed_rocks: set[Cell] = set()
    for raw in rocks:
        if not isinstance(raw, tuple) or len(raw) != 2:
            raise ValueError(f"岩石坐标必须是二元元组: {raw!r}")
        x, y = raw
        if type(x) is not int or type(y) is not int or not (0 <= x < N and 0 <= y < N):
            raise ValueError(f"岩石坐标越界或类型非法: {raw!r}")
        cell = (x, y)
        if cell in PROTECTED_CELLS:
            raise ValueError(f"岩石不能位于入口、炉心或炉心护域: {cell}")
        parsed_rocks.add(cell)

    rock_set = frozenset(parsed_rocks)
    ground = ALL_CELLS - rock_set
    adj = {p: tuple(sorted(q for q in ground if dist(p, q) == 1)) for p in ground}
    all_gates, two_paths = check_connectivity(ground, adj, ())
    if not (all_gates and two_paths):
        raise ValueError("岩石地形未满足三门全连通与双不共格通路约束")

    core_zone = CORE_ZONE & ground
    buildable = ground - set(GATES) - {CORE} - core_zone
    return MapLayout(
        rocks=rock_set,
        ground=ground,
        core_zone=core_zone,
        buildable=buildable,
        adj=adj,
        seed=seed,
    )


def generate_map(seed: int, *, rock_count: int = DEFAULT_ROCK_COUNT) -> MapLayout:
    """按固定整数种子确定性生成自然成簇且合法的随机地形。

    规则依据与边界条件：
    - seed 与 rock_count 均执行严格整数校验（拒绝 bool）。
    - 避开三座城门 2 格净空区、炉心及炉心 2 格护域，避免开局堵门或贴核死角。
    - 生成结果保证三门均可达炉心、存在双不共格通路，且三门最短步数处于 [14, 28]。
    - 若给定 rock_count 超出可用范围或无法在有限尝试内找到合法布局，抛出 ValueError。
    """
    if type(seed) is not int:
        raise ValueError(f"随机种子必须是整数，实际为 {seed!r}")

    forbidden = set(PROTECTED_CELLS)
    for gate in GATES:
        for cell in ALL_CELLS:
            if dist(cell, gate) <= GATE_CLEARANCE:
                forbidden.add(cell)
    candidates = sorted(ALL_CELLS - forbidden)

    if type(rock_count) is not int or not 0 <= rock_count <= len(candidates) // 2:
        raise ValueError(f"岩石数量超出合法范围 [0, {len(candidates) // 2}]: {rock_count!r}")

    candidate_set = set(candidates)
    rng = random.Random(seed)
    core_target = frozenset({CORE})

    for _ in range(120):
        rocks: set[Cell] = set()
        cluster_seeds = rng.sample(candidates, min(10, rock_count)) if rock_count else []
        for sx, sy in cluster_seeds:
            if len(rocks) >= rock_count:
                break
            rocks.add((sx, sy))
            offsets = [(1, 0), (-1, 0), (0, 1), (0, -1)]
            rng.shuffle(offsets)
            for dx, dy in offsets:
                if len(rocks) >= rock_count:
                    break
                neighbor = (sx + dx, sy + dy)
                if neighbor in candidate_set and rng.random() < 0.55:
                    rocks.add(neighbor)
        while len(rocks) < rock_count:
            rocks.add(rng.choice(candidates))

        rock_set = frozenset(rocks)
        ground = ALL_CELLS - rock_set
        adj = {p: tuple(sorted(q for q in ground if dist(p, q) == 1)) for p in ground}
        all_gates, two_paths = check_connectivity(ground, adj, ())
        if not (all_gates and two_paths):
            continue
        distances = [len(_shortest_path(gate, core_target, ground, adj)) for gate in GATES]
        if all(14 <= step_len <= 28 for step_len in distances):
            core_zone = CORE_ZONE & ground
            buildable = ground - set(GATES) - {CORE} - core_zone
            return MapLayout(
                rocks=rock_set,
                ground=ground,
                core_zone=core_zone,
                buildable=buildable,
                adj=adj,
                seed=seed,
            )

    raise ValueError(f"种子 {seed} 在 120 次尝试内未能生成合法地形")


CLASSIC_MAP: MapLayout = build_map(ROCKS, seed=None)
