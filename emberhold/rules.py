"""建造和行军的合法性检查。任何试放都不会直接扣除玩家金币。"""

from .config import (
    MAX_RALLY_GROUPS,
    MAX_SPAWN_DELAY,
    TOWERS,
    Board,
    Cell,
    Team,
    dist,
    normalize_order,
)
from .modifiers import NONE_MODIFIER, WaveModifier
from .terrain import CLASSIC_MAP, MapLayout, check_connectivity


def connected(blocks: set[Cell], terrain: MapLayout = CLASSIC_MAP) -> bool:
    """检查防线是否同时满足全部城门全连通与双不共格通路。

    规则依据：
    - 全部城门各自均须存在通往炉心的通路，禁止用建筑封死单门；
    - 炉心到入口集合须保留两条除炉心外不共用格子的通路，防止所有敌人被挤进同一必经格。
    """
    spec = terrain.spec
    all_gates, two_paths = check_connectivity(
        terrain.ground,
        terrain.adj,
        blocks,
        core=spec.core,
        gates=spec.gates,
    )
    return all_gates and two_paths


def build_error(
    board: Board,
    cash: int,
    p: Cell,
    k: int,
    terrain: MapLayout = CLASSIC_MAP,
) -> str:
    """返回用户能读懂的失败原因。空字符串代表试放通过。

    按顺序检查：炉心护域禁建、位置可建性与重复占用、路障全局上限、金币余额、
    全部城门连通以及双不共格通路。
    """
    spec = terrain.spec
    if p in terrain.core_zone:
        return "炉心护域禁建，请在外围布防"
    if p not in terrain.buildable or p in board:
        return "此处无法建造"
    if k == 3 and sum(1 for kind in board.values() if kind == 3) >= spec.max_barricades:
        return f"路障已达上限（最多 {spec.max_barricades} 座）"
    if cash < TOWERS[k].cost:
        return "金币不足，试试更便宜的建筑"
    all_gates, two_paths = check_connectivity(
        terrain.ground,
        terrain.adj,
        set(board) | {p},
        core=spec.core,
        gates=spec.gates,
    )
    if not all_gates:
        return "不能封死任意敌军入口"
    if not two_paths:
        return "请保留两条互不重合的通路"
    return ""


def price(team: Team, modifier: WaveModifier = NONE_MODIFIER) -> int:
    """按实际兵种与当前波次词条重新计价，不依赖智能体提供的总价。"""
    return sum(modifier.unit_cost(normalize_order(item).kind) for item in team)


def validate(
    board: Board,
    w: int,
    team: Team,
    terrain: MapLayout = CLASSIC_MAP,
    modifier: WaveModifier = NONE_MODIFIER,
) -> None:
    """核验编队。内部波次从 0 开始，幽影在 w >= 2 解锁且可穿行路障格。

    同时校验每个单位的出生延迟（delay ∈ [0, MAX_SPAWN_DELAY]）与集结编组号
    （rally ∈ [0, MAX_RALLY_GROUPS]），拒绝 bool 冒充整数。
    """
    spec = terrain.spec
    if not 0 <= w < len(spec.budget) or not team:
        raise ValueError("波次无效或编队为空")
    ground_cells = terrain.ground - set(board)
    shadow_cells = terrain.ground - {cell for cell, kind in board.items() if kind != 3}
    for raw in team:
        order = normalize_order(raw)
        k, path, delay, rally = order
        if type(k) is not int or k not in range(2 + (w >= 2)):
            raise ValueError("兵种未解锁或编号无效")
        if type(delay) is not int or not 0 <= delay <= MAX_SPAWN_DELAY:
            raise ValueError(f"出生延迟超出范围 [0, {MAX_SPAWN_DELAY}]: {delay!r}")
        if type(rally) is not int or not 0 <= rally <= MAX_RALLY_GROUPS:
            raise ValueError(f"集结编组号超出范围 [0, {MAX_RALLY_GROUPS}]: {rally!r}")
        if not path or path[0] not in spec.gates or path[-1] != spec.core:
            raise ValueError("兵种未解锁或路线端点无效")
        allowed = shadow_cells if k == 2 else ground_cells
        # 幽影可穿行路障且一拍可走两步，但路径仍须逐格四邻连续、不得穿岩石或攻击塔。
        if len(set(path)) != len(path) or set(path) - allowed:
            raise ValueError("路线绕圈或穿过障碍物")
        if any(dist(a, b) != 1 for a, b in zip(path, path[1:])):
            raise ValueError("路线存在跳格或斜走")
    if price(team, modifier) > modifier.effective_budget(w, spec.budget):
        raise ValueError("编队超出预算")
