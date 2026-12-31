"""建造和行军的合法性检查。任何试放都不会直接扣除玩家金币。"""

from .config import (
    MAX_RALLY_GROUPS,
    MAX_SPAWN_DELAY,
    TOWERS,
    Board,
    Cell,
    FireGate,
    Team,
    dist,
    normalize_order,
)
from .modifiers import NONE_MODIFIER, WaveModifier
from .terrain import CLASSIC_MAP, MapLayout, check_connectivity


def has_adjacent_attack_tower(board: Board, cell: Cell) -> bool:
    """判断给定格子的 8 邻（含四邻与斜邻，切比雪夫距离 <= 1）内是否存在攻击塔。

    规则依据与边界条件：
    - 仅检查攻击塔（kind != 3）；路障（kind == 3）不触发间距冲突，允许贴邻衔接。
    - 不检查 cell 自身是否已占用，供建造预检与战报防线核验共用。
    """
    cx, cy = cell
    return any(
        kind != 3 and (qx, qy) != cell and max(abs(cx - qx), abs(cy - qy)) <= 1
        for (qx, qy), kind in board.items()
    )


def valid_tower_spacing(board: Board) -> bool:
    """核验整张防线是否满足攻击塔 8 邻禁贴规则（路障不受限）。"""
    return not any(
        kind != 3 and has_adjacent_attack_tower(board, cell) for cell, kind in board.items()
    )


def connected(blocks: set[Cell], terrain: MapLayout = CLASSIC_MAP) -> bool:
    """检查防线是否同时满足全部城门全连通与足够条数的不共格入核通路。

    规则依据：
    - 全部城门各自均须存在通往炉心的通路，禁止用建筑封死单门；
    - 炉心到入口集合须保留至少 spec.min_disjoint_paths 条除炉心外不共格通路
      （灰壁关隘 2 条，余烬中庭 3 条），防止所有敌人被挤进极窄漏斗。
    """
    spec = terrain.spec
    all_gates, enough_paths = check_connectivity(
        terrain.ground,
        terrain.adj,
        blocks,
        core=spec.core,
        gates=spec.gates,
        min_paths=spec.min_disjoint_paths,
    )
    return all_gates and enough_paths


def build_error(
    board: Board,
    cash: int,
    p: Cell,
    k: int,
    terrain: MapLayout = CLASSIC_MAP,
) -> str:
    """返回用户能读懂的失败原因。空字符串代表试放通过。

    按顺序检查：炉心护域禁建、位置可建性与重复占用、攻击塔 8 邻禁贴（路障例外）、
    路障全局上限、金币余额、全部城门连通以及不共格入核通路数。
    """
    spec = terrain.spec
    if p in terrain.core_zone:
        return "炉心护域禁建，请在外围布防"
    if p not in terrain.buildable or p in board:
        return "此处无法建造"
    if k != 3 and has_adjacent_attack_tower(board, p):
        return "攻击塔不能紧贴相邻（含斜邻），请保留间距或改用路障"
    if k == 3 and sum(1 for kind in board.values() if kind == 3) >= spec.max_barricades:
        return f"路障已达上限（最多 {spec.max_barricades} 座）"
    if cash < TOWERS[k].cost:
        return "金币不足，试试更便宜的建筑"
    all_gates, enough_paths = check_connectivity(
        terrain.ground,
        terrain.adj,
        set(board) | {p},
        core=spec.core,
        gates=spec.gates,
        min_paths=spec.min_disjoint_paths,
    )
    if not all_gates:
        return "不能封死任意敌军入口"
    if not enough_paths:
        return f"请保留至少 {spec.min_disjoint_paths} 条互不重合的通路"
    return ""


def price(team: Team, modifier: WaveModifier = NONE_MODIFIER) -> int:
    """按实际兵种与当前波次词条重新计价，不依赖智能体提供的总价。"""
    return sum(modifier.unit_cost(normalize_order(item).kind) for item in team)


def inventory(wave: int, budget: int, modifier: WaveModifier) -> tuple[int, int, int]:
    """按零基波次与词条后的预算计算三类上限。库存独立于塔位，不结转。"""
    scout, heavy, shadow = (modifier.unit_cost(i) for i in range(3))

    def quota(cost: int, percent: int) -> int:
        return min(budget // cost, (percent * budget + cost * 100 - 1) // (cost * 100))

    return (
        quota(scout, 75 if wave < 2 else 55),
        quota(heavy, 60),
        max(1, 35 * budget // (shadow * 100)) if wave >= 2 and budget >= shadow else 0,
    )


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
    counts = [0, 0, 0]
    for raw in team:
        order = normalize_order(raw)
        k, path, delay, rally, gate = order
        if type(k) is not int or k not in range(2 + (w >= 2)):
            raise ValueError("兵种未解锁或编号无效")
        counts[k] += 1
        if gate != ():
            if not isinstance(gate, FireGate) or any(
                type(v) is not int
                for v in (gate.step, gate.window, gate.timeout, gate.lead, gate.reserve)
            ):
                raise ValueError("条件指令参数类型无效")
            if (
                rally
                or not 0 <= gate.step < len(path) - 1
                or not isinstance(gate.towers, tuple)
                or any(
                    not isinstance(pos, tuple)
                    or len(pos) != 2
                    or any(type(n) is not int for n in pos)
                    for pos in gate.towers
                )
                or not 1 <= len(set(gate.towers)) == len(gate.towers) <= 2
                or any(board.get(pos) not in (0, 1, 2) for pos in gate.towers)
                or not 1 <= gate.window <= 6
                or not 1 <= gate.timeout <= 6
                or not 0 <= gate.lead < len(team)
                or normalize_order(team[gate.lead]).gate
                or not -1 <= gate.reserve < len(team)
                or gate.reserve == gate.lead
            ):
                raise ValueError("条件指令无效")
            if gate.reserve >= 0:
                reserve = normalize_order(team[gate.reserve]).gate
                if not isinstance(reserve, FireGate) or reserve._replace(step=gate.step) != gate:
                    raise ValueError("预备兵未归入同一分队")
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
    budget = modifier.effective_budget(w, spec.budget)
    if any(n > cap for n, cap in zip(counts, inventory(w, budget, modifier))):
        raise ValueError("编队超出兵种库存")
    if price(team, modifier) > budget:
        raise ValueError("编队超出预算")
