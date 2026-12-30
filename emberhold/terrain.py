"""可复现地形与岩石分布模块。支持多地图经典固定地形与基于种子的随机地形生成，不依赖 pygame。"""

import random
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass

from .config import (
    CITADEL_SPEC,
    CLASSIC_SPEC,
    CORE,
    GATES,
    ROCKS,
    Cell,
    MapSpec,
    dist,
)
from .config import CORE_BUFFER as CORE_BUFFER

# 随机地形中各入口周围的最小净空曼哈顿距离，避免出生点被天然岩石堵死。
GATE_CLEARANCE = 2
# 经典图默认随机地形岩石数量（向后兼容旧常量名）。
DEFAULT_ROCK_COUNT = CLASSIC_SPEC.random_rock_count


@dataclass(frozen=True)
class MapLayout:
    """单局不可变地形数据，供规则校验、模拟器、战术热力与底图绘制共用。"""

    rocks: frozenset[Cell]
    ground: frozenset[Cell]
    core_zone: frozenset[Cell]
    buildable: frozenset[Cell]
    adj: dict[Cell, tuple[Cell, ...]]
    seed: int | None = None
    spec: MapSpec = CLASSIC_SPEC

    @property
    def is_classic(self) -> bool:
        """当前地形是否与所属地图的预设固定岩石布局完全一致。"""
        return self.rocks == self.spec.classic_rocks


def _all_cells(spec: MapSpec) -> frozenset[Cell]:
    return frozenset((x, y) for x in range(spec.size) for y in range(spec.size))


def _core_zone_cells(spec: MapSpec, all_cells: frozenset[Cell]) -> frozenset[Cell]:
    return frozenset(
        p for p in all_cells if p != spec.core and dist(p, spec.core) <= spec.core_buffer
    )


CLASSIC_ROCKS: frozenset[Cell] = frozenset(ROCKS)
ALL_CELLS: frozenset[Cell] = _all_cells(CLASSIC_SPEC)
CORE_ZONE: frozenset[Cell] = _core_zone_cells(CLASSIC_SPEC, ALL_CELLS)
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


def _has_vertex_disjoint_paths(
    cells: frozenset[Cell] | set[Cell],
    adj: dict[Cell, tuple[Cell, ...]],
    core: Cell,
    gates: tuple[Cell, ...],
    min_paths: int,
) -> bool:
    """用拆点单位容量最大流检验炉心到入口集合是否存在至少 min_paths 条点不相交路径。

    规则依据与边界条件：
    - 除炉心本身外，每个可通行格拆为入点 (cell, 0) 与出点 (cell, 1) 并设容量 1，
      由 Menger 定理确保结果等价于至少 min_paths 条除炉心外不共格的通路。
    - 达到 min_paths 条增广路即提前终止，21×21 网格内单次耗时在亚毫秒级。
    """
    if min_paths <= 0:
        return True
    if core not in cells:
        return False
    gate_set = set(gates)
    # 拆点残量网络：src 为炉心出点，snk 为汇点。
    src = (core, 1)
    snk = ("SINK", 0)
    graph: dict[tuple[object, int], dict[tuple[object, int], int]] = {}

    def add_edge(u: tuple[object, int], v: tuple[object, int]) -> None:
        graph.setdefault(u, {})[v] = 1
        graph.setdefault(v, {}).setdefault(u, 0)

    for cell in cells:
        if cell != core:
            add_edge((cell, 0), (cell, 1))
        if cell in gate_set:
            add_edge((cell, 1), snk)
        for neighbor in adj[cell]:
            if neighbor in cells and neighbor != core:
                add_edge((cell, 1), (neighbor, 0))

    flow = 0
    while flow < min_paths:
        parent: dict[tuple[object, int], tuple[object, int] | None] = {src: None}
        queue = deque([src])
        while queue and snk not in parent:
            current = queue.popleft()
            for nxt, cap in graph.get(current, {}).items():
                if cap > 0 and nxt not in parent:
                    parent[nxt] = current
                    queue.append(nxt)
        if snk not in parent:
            break
        node: tuple[object, int] = snk
        while node != src:
            prev = parent[node]
            assert prev is not None
            graph[prev][node] -= 1
            graph[node][prev] += 1
            node = prev
        flow += 1
    return flow >= min_paths


def check_connectivity(
    ground: frozenset[Cell],
    adj: dict[Cell, tuple[Cell, ...]],
    blocks: Iterable[Cell],
    *,
    core: Cell = CORE,
    gates: tuple[Cell, ...] = GATES,
    min_paths: int = 2,
) -> tuple[bool, bool]:
    """核验障碍放置后的两项拓扑约束。

    返回 `(all_gates_reachable, enough_disjoint_paths)`：
    - `all_gates_reachable`：全部城门各自均存在通往炉心的四邻通路（防止封死单门）。
    - `enough_disjoint_paths`：炉心到入口集合存在至少 `min_paths` 条除炉心外不共格通路。
    """
    if type(min_paths) is not int or min_paths < 1:
        raise ValueError(f"最小不共格通路数必须是正整数: {min_paths!r}")
    cells = ground - set(blocks)
    core_target = frozenset({core})
    all_gates = all(bool(_shortest_path(gate, core_target, cells, adj)) for gate in gates)
    if not all_gates:
        return False, False
    enough_paths = _has_vertex_disjoint_paths(cells, adj, core, gates, min_paths)
    return True, enough_paths


def build_map(
    rocks: Iterable[Cell],
    *,
    seed: int | None = None,
    spec: MapSpec = CLASSIC_SPEC,
) -> MapLayout:
    """从给定岩石坐标集合构建并校验指定地图规格的 MapLayout。

    规则依据与边界条件：
    - 每个岩石坐标必须为棋盘范围内的二元整数元组，禁止以 bool 冒充 int。
    - 岩石不得占据入口、炉心或炉心护域（距离炉心 <= spec.core_buffer）。
    - 岩石布局本身必须满足全部入口可达与双不共格通路；非法时抛出 ValueError。
    """
    if seed is not None and type(seed) is not int:
        raise ValueError(f"地形种子必须是整数或 None，实际为 {seed!r}")

    all_cells = _all_cells(spec)
    core_zone_all = _core_zone_cells(spec, all_cells)
    protected = frozenset(spec.gates) | {spec.core} | core_zone_all

    parsed_rocks: set[Cell] = set()
    for raw in rocks:
        if not isinstance(raw, tuple) or len(raw) != 2:
            raise ValueError(f"岩石坐标必须是二元元组: {raw!r}")
        x, y = raw
        if (
            type(x) is not int
            or type(y) is not int
            or not (0 <= x < spec.size and 0 <= y < spec.size)
        ):
            raise ValueError(f"岩石坐标越界或类型非法: {raw!r}")
        cell = (x, y)
        if cell in protected:
            raise ValueError(f"岩石不能位于入口、炉心或炉心护域: {cell}")
        parsed_rocks.add(cell)

    rock_set = frozenset(parsed_rocks)
    ground = all_cells - rock_set
    adj = {p: tuple(sorted(q for q in ground if dist(p, q) == 1)) for p in ground}
    all_gates, enough_paths = check_connectivity(
        ground, adj, (), core=spec.core, gates=spec.gates, min_paths=spec.min_disjoint_paths
    )
    if not (all_gates and enough_paths):
        raise ValueError(f"岩石地形未满足入口全连通与 {spec.min_disjoint_paths} 条不共格通路约束")

    core_zone = core_zone_all & ground
    buildable = ground - set(spec.gates) - {spec.core} - core_zone
    return MapLayout(
        rocks=rock_set,
        ground=ground,
        core_zone=core_zone,
        buildable=buildable,
        adj=adj,
        seed=seed,
        spec=spec,
    )


def generate_map(
    seed: int,
    *,
    rock_count: int | None = None,
    spec: MapSpec = CLASSIC_SPEC,
) -> MapLayout:
    """按固定整数种子确定性生成自然成簇且合法的随机地形。

    规则依据与边界条件：
    - seed 与 rock_count 均执行严格整数校验（拒绝 bool）。
    - 避开全部城门 2 格净空区、炉心及炉心护域，避免开局堵门或贴核死角。
    - 生成结果保证全部入口均可达炉心、存在双不共格通路，且各门最短步数处于 spec.step_range。
    - 若给定 rock_count 超出可用范围或无法在有限尝试内找到合法布局，抛出 ValueError。
    """
    if type(seed) is not int:
        raise ValueError(f"随机种子必须是整数，实际为 {seed!r}")

    target_rocks = spec.random_rock_count if rock_count is None else rock_count
    all_cells = _all_cells(spec)
    core_zone_all = _core_zone_cells(spec, all_cells)
    forbidden = set(spec.gates) | {spec.core} | set(core_zone_all)
    for gate in spec.gates:
        for cell in all_cells:
            if dist(cell, gate) <= GATE_CLEARANCE:
                forbidden.add(cell)
    candidates = sorted(all_cells - forbidden)

    if type(target_rocks) is not int or not 0 <= target_rocks <= len(candidates) // 2:
        raise ValueError(f"岩石数量超出合法范围 [0, {len(candidates) // 2}]: {target_rocks!r}")

    candidate_set = set(candidates)
    rng = random.Random(seed)
    core_target = frozenset({spec.core})
    min_steps, max_steps = spec.step_range
    cluster_target = max(10, round(target_rocks * 0.38))

    for _ in range(120):
        rocks: set[Cell] = set()
        cluster_seeds = (
            rng.sample(candidates, min(cluster_target, target_rocks)) if target_rocks else []
        )
        for sx, sy in cluster_seeds:
            if len(rocks) >= target_rocks:
                break
            rocks.add((sx, sy))
            offsets = [(1, 0), (-1, 0), (0, 1), (0, -1)]
            rng.shuffle(offsets)
            for dx, dy in offsets:
                if len(rocks) >= target_rocks:
                    break
                neighbor = (sx + dx, sy + dy)
                if neighbor in candidate_set and rng.random() < 0.55:
                    rocks.add(neighbor)
        while len(rocks) < target_rocks:
            rocks.add(rng.choice(candidates))

        rock_set = frozenset(rocks)
        ground = all_cells - rock_set
        adj = {p: tuple(sorted(q for q in ground if dist(p, q) == 1)) for p in ground}
        all_gates, enough_paths = check_connectivity(
            ground, adj, (), core=spec.core, gates=spec.gates, min_paths=spec.min_disjoint_paths
        )
        if not (all_gates and enough_paths):
            continue
        distances = [len(_shortest_path(gate, core_target, ground, adj)) for gate in spec.gates]
        if all(min_steps <= step_len <= max_steps for step_len in distances):
            core_zone = core_zone_all & ground
            buildable = ground - set(spec.gates) - {spec.core} - core_zone
            return MapLayout(
                rocks=rock_set,
                ground=ground,
                core_zone=core_zone,
                buildable=buildable,
                adj=adj,
                seed=seed,
                spec=spec,
            )

    raise ValueError(f"种子 {seed} 在 120 次尝试内未能生成合法地形")


CLASSIC_MAP: MapLayout = build_map(CLASSIC_SPEC.classic_rocks, seed=None, spec=CLASSIC_SPEC)
CITADEL_MAP: MapLayout = build_map(CITADEL_SPEC.classic_rocks, seed=None, spec=CITADEL_SPEC)
DEFAULT_MAPS: dict[str, MapLayout] = {
    CLASSIC_SPEC.key: CLASSIC_MAP,
    CITADEL_SPEC.key: CITADEL_MAP,
}


_DEFAULT_MAP_CACHE: dict[MapSpec, MapLayout] = {
    CLASSIC_SPEC: CLASSIC_MAP,
    CITADEL_SPEC: CITADEL_MAP,
}


def default_map(spec: MapSpec = CLASSIC_SPEC) -> MapLayout:
    """返回指定地图规格对应的预设固定岩石布局（保留难度等完整 MapSpec 配置）。"""
    cached = _DEFAULT_MAP_CACHE.get(spec)
    if cached is not None:
        return cached
    built = build_map(spec.classic_rocks, seed=None, spec=spec)
    _DEFAULT_MAP_CACHE[spec] = built
    return built
