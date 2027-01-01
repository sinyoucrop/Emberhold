"""确定性战斗模拟。智能体试算和最终战斗调用同一个模拟器。"""

from dataclasses import dataclass
from heapq import heappop, heappush
from typing import NamedTuple

from .config import (
    HEAVY_ARMOR,
    HP,
    MAX_RALLY_WAIT_FACTOR,
    MG_MAGAZINE,
    MG_RELOAD,
    MG_SHADOW_BONUS,
    MORTAR_SPLASH_RADIUS,
    MORTAR_SPLASH_RATIO,
    SHADOW_MORTAR_RESIST,
    SNIPER_HEAVY_BONUS,
    SNIPER_PIERCES_ARMOR,
    TOWERS,
    UNITS,
    Board,
    Cell,
    FireGate,
    Route,
    Team,
    Tower,
    dist,
    normalize_order,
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
    before_steps: dict[int, int] | None = None  # 开火前在场单位的路径下标（避免 path.index）
    waiting: frozenset[int] = frozenset()  # 本拍处于射程外集结等待状态的单位编号
    pending_gates: frozenset[Cell] = frozenset()
    reloads: tuple[tuple[Cell, int, int], ...] = ()  # 坐标、距下次可射拍数、机枪余弹
    signals: tuple[tuple[int, str], ...] = ()  # 部队编号与实际执行的动作


@dataclass
class Result:
    """单波结算。关闭记录时保留同样的伤害、突破数与防线承压遥测指标，帧列表为空。"""

    damage: int
    leaks: int
    frames: list[Frame]
    splash_hits: int = 0
    desync_deaths: int = 0
    min_left: int = 0
    penetration_score: int = 0
    shots_absorbed: int = 0
    releases: int = 0
    waits: int = 0


@dataclass(slots=True)
class Soldier:
    """一名士兵的临时状态，每次推演都重新创建，路径本身是不可变元组。"""

    step: int
    health: int
    index: int
    kind: int
    path: Route
    delay: int = 0
    rally: int = 0
    rally_step: int | None = None
    waiting: bool = False

    @property
    def left(self) -> int:
        """剩余步数。到达炉心时恰好为 0。"""
        return len(self.path) - 1 - self.step

    @property
    def position(self) -> Cell:
        """当前所在格坐标。"""
        return self.path[self.step]

    def move(self, tick: int, *, hold_at_rally: bool = False) -> None:
        """重甲在奇数拍停步；若处于未释放集结组则精确停在射程外安全格。"""
        if hold_at_rally and self.rally_step is not None:
            if self.step >= self.rally_step:
                self.waiting = True
                return
            if self.kind == 1 and tick % 2:
                self.waiting = False
                return
            stride = 2 if self.kind == 2 else 1
            next_step = min(self.step + stride, self.rally_step)
            self.step = next_step
            self.waiting = self.step == self.rally_step
            return
        self.waiting = False
        if self.kind == 1 and tick % 2:
            return
        stride = 2 if self.kind == 2 else 1
        self.step = min(len(self.path) - 1, self.step + stride)


def effective_damage(raw_damage: int, tower_kind: int, unit_kind: int) -> int:
    """计算单次命中（含直击与溅射）结算机制克制后的实际伤害。

    规则依据与边界条件：
    - 狙击塔（tower_kind == 1）打重甲（unit_kind == 1）且启用 SNIPER_PIERCES_ARMOR 时，
      无视重甲护甲减伤并触发破甲加成（raw_damage + SNIPER_HEAVY_BONUS）。
    - 机枪塔（tower_kind == 0）打幽影（unit_kind == 2）时触发高频锁影加成
      （raw_damage + MG_SHADOW_BONUS）。
    - 幽影（unit_kind == 2）面对迫击炮（tower_kind == 2）具备闪避减伤
      （int(raw_damage * SHADOW_MORTAR_RESIST)，保底 1 伤）。
    - 重甲（unit_kind == 1）受到非破甲攻击时按 HEAVY_ARMOR 固定减伤，保底 1 伤。
    - raw_damage <= 0 时返回 0，避免无伤害事件产生伪扣血。
    """
    if raw_damage <= 0:
        return 0
    if tower_kind == 1 and unit_kind == 1 and SNIPER_PIERCES_ARMOR:
        return raw_damage + SNIPER_HEAVY_BONUS
    if tower_kind == 0 and unit_kind == 2:
        return raw_damage + MG_SHADOW_BONUS
    if tower_kind == 2 and unit_kind == 2:
        return max(1, int(raw_damage * SHADOW_MORTAR_RESIST))
    if unit_kind == 1 and not (SNIPER_PIERCES_ARMOR and tower_kind == 1):
        return max(1, raw_damage - HEAVY_ARMOR)
    return raw_damage


def sustained_damage(tower: Tower, kind: int) -> float:
    """按持续有目标时的完整弹匣周期估算每拍伤害，含电磁干扰。"""
    period = tower.interval + ((MG_RELOAD - 1) / MG_MAGAZINE if kind == 0 else 0)
    return tower.damage / period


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
        emp_count = modifier.effective_emp_count(terrain.spec)
        if emp_count > 0 and raw_towers:
            core = terrain.spec.core
            nearest = sorted(
                raw_towers, key=lambda item: (dist(item[0], core), item[0][1], item[0][0])
            )
            jammed = {item[0] for item in nearest[:emp_count]}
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
            p: sum(sustained_damage(self.towers[i][1], self.tower_kinds[i]) for i in ids)
            for p, ids in self._shadow_cover.items()
        }
        self.cover = {p: self._shadow_cover[p] for p in self.cells}
        self.risk = {p: self._shadow_risk[p] for p in self.cells}
        self.has_mortar = 2 in self.tower_kinds
        # 场上存在迫击炮时额外构建迫击炮加重风险图，用于生成避开群伤溅射区的分流路线。
        if self.has_mortar:
            self._shadow_mortar_risk = {
                p: self._shadow_risk[p]
                + sum(
                    2.5 * self.towers[i][1].damage / self.towers[i][1].interval
                    for i in ids
                    if self.tower_kinds[i] == 2
                )
                for p, ids in self._shadow_cover.items()
            }
            self._mortar_risk = {p: self._shadow_mortar_risk[p] for p in self.cells}
        else:
            self._shadow_mortar_risk = self._shadow_risk
            self._mortar_risk = self.risk

    def find_route(
        self,
        gate: Cell,
        weight: float,
        *,
        pass_barricades: bool = False,
        risk_map: dict[Cell, float] | None = None,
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
        risk = (
            risk_map
            if risk_map is not None
            else (self._shadow_risk if pass_barricades else self.risk)
        )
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
        """对每个入口分别偏向最短路、折中、避火及迫击炮避让分流，去重后稳定排序。"""
        candidates = [
            self.find_route(g, k, pass_barricades=pass_barricades)
            for g in self.terrain.spec.gates
            for k in (0, 0.12, 1)
        ]
        if self.has_mortar:
            mortar_risk = self._shadow_mortar_risk if pass_barricades else self._mortar_risk
            for g in self.terrain.spec.gates:
                candidates.append(
                    self.find_route(
                        g,
                        1.0,
                        pass_barricades=pass_barricades,
                        risk_map=mortar_risk,
                    )
                )
        return sorted({p for p in candidates if p})

    def rally_step(self, path: Route, kind: int) -> int | None:
        """返回沿指定路线踏入敌塔射程前的最后安全格下标。

        规则依据与边界条件：
        - 幽影读取 _shadow_cover，地面兵种读取 cover。
        - 若全路无塔覆盖，或入口格本身已在射程内（下标 0 即有火力），返回 None 表示无需停步集结。
        """
        cover = self._shadow_cover if kind == 2 else self.cover
        for idx, cell in enumerate(path):
            if cover.get(cell):
                return None if idx == 0 else idx - 1
        return None

    def simulate(self, team: Team, record: bool = False, hp: int = HP) -> Result:
        """从第 0 拍开始执行延迟入场、开火、溅射、集结放行、移动与结算。"""
        # 每次推演独立维护塔与分队状态，不从仅回放模式才保存的 shots 推断开火。
        ready = [0] * len(self.towers)
        ammo = [MG_MAGAZINE] * len(self.towers)
        tower_ids = {p: i for i, (p, _) in enumerate(self.towers)}
        gates: dict[int, tuple[FireGate, tuple[int, ...]]] = {}
        starts: dict[tuple, int] = {}
        released: set[int] = set()
        releases = waits = 0
        live: list[Soldier] = []
        unit_meta: list[tuple[int, int]] = []
        unit_min_left: list[int] = []
        for j, raw in enumerate(team):
            order = normalize_order(raw)
            r_step = self.rally_step(order.path, order.kind) if order.rally > 0 else None
            if gate := order.gate:
                r_step = gate.step
                gates[j] = (gate, tuple(tower_ids[p] for p in gate.towers if p in tower_ids))
            path_steps = len(order.path) - 1
            unit_meta.append((order.kind, path_steps))
            unit_min_left.append(path_steps)
            live.append(
                Soldier(
                    step=0,
                    health=self.modifier.unit_health(order.kind),
                    index=j,
                    kind=order.kind,
                    path=order.path,
                    delay=order.delay,
                    rally=order.rally,
                    rally_step=r_step,
                )
            )
        released_groups: set[int] = set()
        rally_wait_start: dict[int, int] = {}
        max_rally_wait = self.terrain.spec.size * MAX_RALLY_WAIT_FACTOR

        damage = leaks = tick = splash_hits = desync_deaths = shots_absorbed = 0
        frames: list[Frame] = []
        while live and damage < hp:
            active = [u for u in live if tick >= u.delay]
            heavy_outside = any(
                u.kind == 1 and (tick < u.delay or not self._shadow_cover[u.position]) for u in live
            )
            if record:
                signals: list[tuple[int, str]] = []
                shots: list[tuple[Cell, int, int, bool]] = []
                events: list[tuple[int, int]] = []
                before = [(u.index, u.kind, u.position, u.health) for u in active]
                before_steps = {u.index: u.step for u in active}
            # 同一拍内所有塔先于士兵行动。仅在场单位进入射程检测与溅射判定。
            targets: dict[int, list[Soldier]] = {}
            for unit in active:
                for idx in self._shadow_cover[unit.position]:
                    if tick >= ready[idx]:
                        targets.setdefault(idx, []).append(unit)
            for idx in sorted(targets):
                pos, tower = self.towers[idx]
                tower_kind = self.tower_kinds[idx]
                # 全部攻击塔统一锁定距塔本身最近的目标（同距依次比剩余步数、低生命与小编号）。
                target = min(
                    (unit for unit in targets[idx] if unit.health > 0),
                    key=lambda u: (dist(pos, u.position), u.left, u.health, u.index),
                    default=None,
                )
                if target is None:
                    continue
                ready[idx] = tick + tower.interval
                if tower_kind == 0:
                    if not ammo[idx]:
                        ammo[idx] = MG_MAGAZINE
                    ammo[idx] -= 1
                    if not ammo[idx]:
                        ready[idx] += MG_RELOAD - 1
                target_pos = target.position
                hit_damage = effective_damage(tower.damage, tower_kind, target.kind)
                if hit_damage > 0:
                    target.health -= hit_damage
                    shots_absorbed += 1
                if target.health <= 0 and target.kind != 1 and heavy_outside:
                    desync_deaths += 1
                if record:
                    shots.append((pos, target.index, hit_damage, target.health <= 0))
                # 迫击炮具备范围溅射：对距主目标曼哈顿距离 <= MORTAR_SPLASH_RADIUS 的其余在场敌军造成溅射伤害（计入重甲护甲）。
                if tower_kind == 2:
                    raw_splash = int(tower.damage * MORTAR_SPLASH_RATIO)
                    if raw_splash > 0:
                        for other in active:
                            if (
                                other is not target
                                and other.health > 0
                                and dist(other.position, target_pos) <= MORTAR_SPLASH_RADIUS
                            ):
                                splash = effective_damage(raw_splash, tower_kind, other.kind)
                                if splash > 0:
                                    if other.kind == 1:
                                        splash = max(1, splash // 3)
                                    other.health -= splash
                                    shots_absorbed += 1
                                splash_hits += 1
                                if other.health <= 0 and other.kind != 1 and heavy_outside:
                                    desync_deaths += 1
                                if record:
                                    shots.append((pos, other.index, splash, other.health <= 0))
                # 立即移除本轮阵亡单位，避免后续防塔浪费射击，也防止死兵继续移动。
                live = [u for u in live if u.health > 0]
                active = [u for u in active if u.health > 0]

            # 判定射程外集结编组是否满足同步放行条件（防单兵空等、防奇偶拍脱节、防死锁）。
            group_members: dict[int, list[Soldier]] = {}
            for unit in live:
                if (
                    unit.rally > 0
                    and unit.rally not in released_groups
                    and unit.rally_step is not None
                ):
                    group_members.setdefault(unit.rally, []).append(unit)
            for gid, members in group_members.items():
                if len(members) <= 1:
                    released_groups.add(gid)
                    continue
                all_ready = all(
                    tick >= u.delay and u.step >= u.rally_step  # type: ignore[operator]
                    for u in members
                )
                if all_ready:
                    # 编组含重甲时仅在偶数拍同步释放，保证快慢单位同拍踏入火力网。
                    has_heavy = any(u.kind == 1 for u in members)
                    if not has_heavy or tick % 2 == 0:
                        released_groups.add(gid)
                elif gid in rally_wait_start and tick - rally_wait_start[gid] >= max_rally_wait:
                    released_groups.add(gid)

            # 火控命令在本拍全部射击完成后、任何单位移动前统一求值。
            if gates:
                alive = {u.index for u in live}
                for unit in active:
                    uid = unit.index
                    if uid not in gates or uid in released:
                        continue
                    gate, watched = gates[uid]
                    group = gate[1:]
                    if unit.step >= gate.step:
                        starts.setdefault(group, tick)
                    reason = ""
                    if not watched:
                        reason = "威胁解除"
                    elif group in starts and tick - starts[group] >= gate.timeout:
                        reason = "超时推进"
                    elif (
                        unit.step >= gate.step
                        and all(ready[idx] - tick > gate.window for idx in watched)
                        and (unit.kind != 1 or tick % 2 == 0)
                    ):
                        reason = "趁装填推进"
                        releases += 1
                    elif (
                        uid == gate.reserve
                        and gate.lead not in alive
                        and any(ready[idx] <= tick for idx in watched)
                    ):
                        reason = "补派先锋"
                    if reason:
                        released.add(uid)
                        if record:
                            signals.append((uid, reason))

            # 遍历副本，避免移除突破者时跳过队伍中的下一人。
            for unit in active[:]:
                hold = (
                    unit.rally > 0
                    and unit.rally not in released_groups
                    and unit.rally_step is not None
                )
                if unit.index in gates:
                    hold = unit.index not in released
                unit.move(tick, hold_at_rally=hold)
                if unit.waiting and unit.index in gates:
                    waits += 1
                    if record:
                        signals.append((unit.index, "等待火力间隙"))
                if unit.left < unit_min_left[unit.index]:
                    unit_min_left[unit.index] = unit.left
                if unit.waiting and unit.rally and unit.rally not in rally_wait_start:
                    rally_wait_start[unit.rally] = tick
                if unit.left == 0:
                    hit = UNITS[unit.kind].damage
                    damage += hit
                    leaks += 1
                    if record:
                        events.append((unit.index, hit))
                    live.remove(unit)
                    active.remove(unit)
                    if damage >= hp:
                        break
            if record:
                after = {u.index: (u.position, u.health, u.left) for u in active}
                waiting_ids = frozenset(u.index for u in active if u.waiting)
                pending = frozenset(u.path[0] for u in live if tick < u.delay)
                frames.append(
                    Frame(
                        before,
                        shots,
                        after,
                        events,
                        min(damage, hp),
                        before_steps,
                        waiting_ids,
                        pending,
                        tuple(
                            (
                                p,
                                max(0, ready[i] - tick),
                                (ammo[i] or (MG_MAGAZINE if ready[i] <= tick else 0))
                                if self.tower_kinds[i] == 0
                                else -1,
                            )
                            for i, (p, _) in enumerate(self.towers)
                        ),
                        tuple(signals),
                    )
                )
            tick += 1
        if unit_min_left:
            min_left = min(unit_min_left)
            penetration_score = sum(
                UNITS[kind].damage * (1000 * (path_steps - u_min) // max(1, path_steps))
                for (kind, path_steps), u_min in zip(unit_meta, unit_min_left)
            )
        else:
            min_left = 0
            penetration_score = 0
        return Result(
            min(damage, hp),
            leaks,
            frames,
            splash_hits,
            desync_deaths,
            min_left,
            penetration_score,
            shots_absorbed,
            releases,
            waits,
        )
