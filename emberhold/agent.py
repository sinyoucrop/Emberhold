"""攻城智能体。输入为当前公开防线、地形与词条，输出进攻方案、备选方案与预测伤害。"""

import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as data_field
from time import perf_counter

from .config import (
    BEAM_WIDTH,
    CLASSIC_SPEC,
    GA_GENERATIONS,
    GA_MUTATION_RATE,
    GA_POPULATION,
    MAX_SPAWN_DELAY,
    MORTAR_SPLASH_RADIUS,
    UNITS,
    Board,
    FireGate,
    MapSpec,
    Order,
    OrderLike,
    Route,
    Team,
    compact_order,
    dist,
    normalize_order,
)
from .modifiers import NONE_MODIFIER, WaveModifier
from .rules import inventory, price, validate
from .simulation import Field
from .terrain import CLASSIC_MAP, MapLayout


@dataclass
class Decision:
    """战报使用的决策快照。耗时只作性能参考，不参与方案选择。"""

    team: Team
    forecast: int
    rival: Team
    alternative: int
    count: int  # 已试算的不同编队数，重复访问缓存不重复计数
    paths: int
    ms: int
    # 只用于当场显示，旧战报不含搜索过程，读取时沿用原有格式。
    genetic_count: int = data_field(default=0, compare=False)


# 可选 AI 策略档位：供新局弹窗切换与基准对照实验复用。
AI_MODES: tuple[str, ...] = ("basic", "standard", "tactical")
DEFAULT_AI_MODE = "tactical"
AI_MODE_LABELS: dict[str, str] = {
    "basic": "基础直攻",
    "standard": "标准混合",
    "tactical": "完全体协同",
}
AI_MODE_DESCRIPTIONS: dict[str, str] = {
    "basic": "仅沿各城门地面最短路进攻，关闭避火、穿障、遗传与协同战术。",
    "standard": "启用 A* 避火穿障、束搜索与遗传优化，关闭分兵错峰集结。",
    "tactical": "避火分流、遗传优化、分兵集结与按实际开火时机突进。",
}


def validate_ai_mode(ai_mode: str) -> str:
    """校验并返回合法的 AI 策略档位标识；非法类型或未知档位抛出 ValueError。"""
    if not isinstance(ai_mode, str) or ai_mode not in AI_MODE_LABELS:
        raise ValueError(f"未知 AI 策略档位: {ai_mode!r}，可选值为 {', '.join(AI_MODES)}")
    return ai_mode


# 排序时以最小值为优：主目标为最大化伤害与突破数，次目标按逼近炉心深度、防线承压与战术丰富度排序。
Score = tuple[int, int, int, int, int, int, int, int, Team]


def _path_exposure(field: Field, path: Route, *, kind: int = 0) -> float:
    """计算路径沿途（不含炉心）的累计风险暴露值，供分兵与战术选路排序。"""
    risk = field._shadow_risk if kind == 2 else field.risk
    return sum(risk[cell] for cell in path[:-1])


def _tactical_richness(team: Team, board: Board, field: Field, spec: MapSpec) -> int:
    """衡量编队采用的协同战术维度，仅在零伤且战场压迫度同分时作为平局打破项。"""
    orders = [normalize_order(item) for item in team]
    richness = 0
    used_gates = {o.path[0] for o in orders if o.path and o.path[0] in spec.gates}
    used_paths = {o.path for o in orders}
    if len(used_gates) >= 2:
        richness += 2
    elif len(used_paths) >= 2:
        richness += 1
    if board and any(o.kind == 2 and any(cell in board for cell in o.path) for o in orders):
        richness += 2
    if len(orders) >= 2 and any(o.delay > 0 for o in orders):
        richness += 1
    rally_counts = Counter(o.rally for o in orders if o.rally > 0)
    if any(
        cnt >= 2
        and any(o.rally == gid and field.rally_step(o.path, o.kind) is not None for o in orders)
        for gid, cnt in rally_counts.items()
    ):
        richness += 1
    return richness


def _best_gate_paths(
    field: Field,
    paths: list[Route],
    *,
    kind: int = 0,
) -> list[Route]:
    """为每扇城门选出风险暴露最低的一条路线，并按暴露由低到高排序。"""
    per_gate: dict[tuple[int, int], Route] = {}
    for path in paths:
        gate = path[0]
        cur = per_gate.get(gate)
        if cur is None or (_path_exposure(field, path, kind=kind), len(path), path) < (
            _path_exposure(field, cur, kind=kind),
            len(cur),
            cur,
        ):
            per_gate[gate] = path
    return sorted(per_gate.values(), key=lambda p: (_path_exposure(field, p, kind=kind), len(p), p))


def _stagger_team(team: Team, *, step: int | None = None, decoy_only: bool = False) -> Team:
    """对同路径单位施加错峰延迟，避免同格扎堆吃迫击炮 2 格溅射。

    decoy_only=True 时令同路首名单位 0 拍先探触发迫击炮，其余单位统一错后 step 拍冲过装填窗口。
    """
    seen_counts: dict[Route, int] = {}
    out: list[OrderLike] = []
    for raw in team:
        order = normalize_order(raw)
        idx = seen_counts.get(order.path, 0)
        seen_counts[order.path] = idx + 1
        stride = (
            step if step is not None else (6 if order.kind == 1 else (2 if order.kind == 2 else 3))
        )
        if idx == 0:
            delay = 0
        elif decoy_only:
            delay = min(MAX_SPAWN_DELAY, stride)
        else:
            delay = min(MAX_SPAWN_DELAY, idx * stride)
        out.append(compact_order(order.kind, order.path, delay, 0))
    return tuple(out)


def _split_bunched_team(
    team: Team,
    field: Field,
    ground_paths: list[Route],
    shadow_paths: list[Route],
) -> Team | None:
    """将走同一条路线的同类扎堆单位拆分一半至另一条低暴露分流路径/入口。"""
    orders = [normalize_order(raw) for raw in team]
    groups: dict[tuple[int, Route], list[int]] = {}
    for idx, order in enumerate(orders):
        groups.setdefault((order.kind, order.path), []).append(idx)
    bunched = [(key, idxs) for key, idxs in groups.items() if len(idxs) >= 2]
    if not bunched:
        return None
    (kind, old_path), idxs = max(bunched, key=lambda item: len(item[1]))
    pool_paths = shadow_paths if kind == 2 else ground_paths
    alt_paths = [p for p in pool_paths if p != old_path]
    if not alt_paths:
        return None
    # 优先选不同入口的低暴露路线，其次选同入口的另一条分流路线。
    alt_paths.sort(
        key=lambda p: (
            p[0] == old_path[0],
            _path_exposure(field, p, kind=kind),
            len(p),
            p,
        )
    )
    target_path = alt_paths[0]
    move_count = len(idxs) // 2
    move_set = set(idxs[len(idxs) - move_count :])
    out = [
        compact_order(
            o.kind,
            target_path if i in move_set else o.path,
            o.delay,
            o.rally,
        )
        for i, o in enumerate(orders)
    ]
    return tuple(out)


def _rally_team(team: Team, field: Field, *, heavy_first: bool = True) -> Team | None:
    """为含射程外安全格的队伍绑定 rally=1，令快兵/多路部队在射程外等齐后同步强冲。"""
    orders = [normalize_order(raw) for raw in team]
    eligible = [i for i, o in enumerate(orders) if field.rally_step(o.path, o.kind) is not None]
    if len(eligible) < 2:
        return None
    if heavy_first:
        orders.sort(key=lambda o: (0 if o.kind == 1 else 1, o.kind))
    out = [
        compact_order(
            o.kind,
            o.path,
            0,
            1 if field.rally_step(o.path, o.kind) is not None else 0,
        )
        for o in orders
    ]
    result = tuple(out)
    return None if result == team else result


def _clear_timing(team: Team) -> Team | None:
    """移除全部延迟与集结标记，用于检验精简直冲是否更优。"""
    cleaned = tuple(
        compact_order(normalize_order(raw).kind, normalize_order(raw).path) for raw in team
    )
    return None if cleaned == team else cleaned


def _delay_team_by_kind(team: Team, target_kind: int, delay: int) -> Team | None:
    """对编队中指定兵种统一施加出生延迟，用于重甲先行吸火后快兵/幽影错峰进场。"""
    clamped = min(MAX_SPAWN_DELAY, max(0, delay))
    out = tuple(
        compact_order(
            o.kind,
            o.path,
            clamped if o.kind == target_kind else o.delay,
            0,
        )
        for raw in team
        if (o := normalize_order(raw)) is not None
    )
    return None if out == team else out


def _drop_orphan_rally(team: Team) -> Team:
    """清除仅含 1 名单位的孤立集结编组号，避免战报出现无意义的单兵 rally 标记。"""
    orders = [normalize_order(raw) for raw in team]
    rally_counts = Counter(o.rally for o in orders if o.rally > 0)
    if not any(cnt == 1 for cnt in rally_counts.values()):
        return team
    return tuple(
        o
        if o.gate
        else compact_order(
            o.kind, o.path, o.delay, 0 if o.rally > 0 and rally_counts[o.rally] < 2 else o.rally
        )
        for o in orders
    )


def _single_group_swaps(
    team: Team,
    field: Field,
    ground_paths: list[Route],
    shadow_paths: list[Route],
    unlocked: range,
    unit_costs: dict[int, int],
    budget: int,
    modifier: WaveModifier,
) -> list[Team]:
    """生成针对场内主塔型的单组兵种替换候选（严守预算与通行层合法性）。"""
    orders = [normalize_order(raw) for raw in team]
    has_mg = 0 in field.tower_kinds
    has_sniper = 1 in field.tower_kinds
    has_mortar = 2 in field.tower_kinds
    best_ground = _best_gate_paths(field, ground_paths, kind=0)
    best_shadow = _best_gate_paths(field, shadow_paths, kind=2) if 2 in unlocked else best_ground
    if not best_ground:
        return []

    candidates: list[Team] = []
    # 按防线主塔型确定优先尝试的兵种替换方向（旧兵种 -> 新兵种）。
    swap_pairs: list[tuple[int, int]] = []
    if has_mg and 1 in unlocked:
        swap_pairs.append((0, 1))
        if 2 in unlocked:
            swap_pairs.append((2, 1))
    if has_sniper:
        if 2 in unlocked:
            swap_pairs.append((1, 2))
        swap_pairs.append((1, 0))
    if has_mortar:
        if 2 in unlocked:
            swap_pairs.append((0, 2))
        if 1 in unlocked:
            swap_pairs.append((0, 1))
    # 通用兜底替换，覆盖无明显单塔偏重的混合防线。
    for src in (0, 1, 2):
        for dst in (1, 2, 0):
            if src != dst and src in unlocked and dst in unlocked and (src, dst) not in swap_pairs:
                swap_pairs.append((src, dst))

    for src, dst in swap_pairs:
        src_indices = [i for i, o in enumerate(orders) if o.kind == src]
        if not src_indices:
            continue
        dst_paths = best_shadow if dst == 2 else best_ground
        dst_path = dst_paths[0]
        dst_cost = unit_costs[dst]
        src_cost = unit_costs[src]
        # 计算需要移除多少个 src 单位以腾出购买至少 1 个 dst 单位的预算。
        cur_spent = price(team, modifier)
        need_remove = 1
        while (
            need_remove < len(src_indices)
            and budget - (cur_spent - need_remove * src_cost) < dst_cost
        ):
            need_remove += 1
        remove_set = set(src_indices[-need_remove:])
        kept = [o for i, o in enumerate(orders) if i not in remove_set]
        rem = budget - sum(unit_costs[o.kind] for o in kept)
        if rem < dst_cost:
            continue
        # 若原兵种为地面路线则尽量保持同门；穿障路线仅允许幽影沿用，地面兵改走合法地面路线。
        sample_src = orders[src_indices[-1]]
        if dst == 2:
            use_path = dst_path
        elif set(sample_src.path) - field.cells:
            same_gate = [p for p in ground_paths if p[0] == sample_src.path[0]]
            use_path = same_gate[0] if same_gate else dst_path
        else:
            use_path = sample_src.path
        add_cnt = rem // dst_cost
        rebuilt: list[OrderLike] = [compact_order(o.kind, o.path, o.delay, o.rally) for o in kept]
        for _ in range(add_cnt):
            rebuilt.append(compact_order(dst, use_path, 0, 0))
        leftover = rem - add_cnt * dst_cost
        min_cost = min(unit_costs.values())
        while leftover >= min_cost:
            filler = next(
                (k for k in (2, 0, 1) if k in unlocked and unit_costs[k] <= leftover), None
            )
            if filler is None:
                break
            f_path = best_shadow[0] if filler == 2 else best_ground[0]
            rebuilt.append(compact_order(filler, f_path, 0, 0))
            leftover -= unit_costs[filler]
        cand = _drop_orphan_rally(tuple(rebuilt))
        if cand and cand != team:
            candidates.append(cand)
        if len(candidates) >= 4:
            break
    return candidates


def _seed_tactical_templates(
    field: Field,
    board: Board,
    ground_paths: list[Route],
    shadow_paths: list[Route],
    unlocked: range,
    unit_costs: dict[int, int],
    budget: int,
    evaluate: Callable[[Team], None],
    limit_cap: int,
    pool: dict[Team, Score],
) -> None:
    """生成多门分兵、混编钳击、穿障夹击、反迫击炮错峰、反狙击饱和强冲与集结热启动模板。"""
    if not field.towers or len(pool) >= limit_cap:
        return

    best_ground = _best_gate_paths(field, ground_paths, kind=0)
    best_shadow = _best_gate_paths(field, shadow_paths, kind=2) if 2 in unlocked else best_ground
    has_sniper = 1 in field.tower_kinds
    has_bypass = 2 in unlocked and shadow_paths != ground_paths
    min_fast_cost = min(unit_costs[k] for k in unlocked if k != 1)

    # 1. 多门/多路分兵模板：把同类单位均摊到暴露最低的 2–3 扇城门，并试同步集结变体。
    for kind in unlocked:
        if len(pool) >= limit_cap:
            return
        count = budget // unit_costs[kind]
        if count < 2:
            continue
        paths = shadow_paths if kind == 2 else ground_paths
        best_gates = _best_gate_paths(field, paths, kind=kind)
        for fanout in (2, 3):
            if len(best_gates) < fanout or count < fanout or len(pool) >= limit_cap:
                continue
            chosen = best_gates[:fanout]
            split_team = tuple(compact_order(kind, chosen[i % fanout]) for i in range(count))
            evaluate(split_team)
            if (
                len(pool) < limit_cap
                and sum(field.rally_step(p, kind) is not None for p in chosen) >= 2
            ):
                synced = _rally_team(split_team, field, heavy_first=False)
                if synced is not None:
                    evaluate(synced)

    # 2. 迫击炮错峰模板：单兵种错峰 + 诱饵冲装填 + 重甲先行/快兵错峰混编。
    if field.has_mortar:
        for kind in unlocked:
            if len(pool) >= limit_cap:
                return
            count = budget // unit_costs[kind]
            if count < 2:
                continue
            paths = shadow_paths if kind == 2 else ground_paths
            primary = _best_gate_paths(field, paths, kind=kind)[0]
            base_full = tuple(compact_order(kind, primary) for _ in range(count))
            evaluate(_stagger_team(base_full))
            if len(pool) < limit_cap and kind != 1:
                evaluate(_stagger_team(base_full, step=2 if kind == 2 else 3, decoy_only=True))
        if budget >= unit_costs[1] + min_fast_cost and best_ground:
            tank_path = best_ground[0]
            for fast_kind in (k for k in (2, 0) if k in unlocked):
                if len(pool) >= limit_cap:
                    return
                fast_gates = best_shadow if fast_kind == 2 else best_ground
                rem = budget - unit_costs[1]
                fast_cnt = rem // unit_costs[fast_kind]
                if fast_cnt < 1:
                    continue
                # 同门重甲 0 拍先行 + 快兵错峰避溅射。
                same_fast = fast_gates[0]
                mixed_same = tuple(
                    [compact_order(1, tank_path, 0, 0)]
                    + [
                        compact_order(
                            fast_kind,
                            same_fast,
                            min(MAX_SPAWN_DELAY, (i + 1) * (2 if fast_kind == 2 else 3)),
                            0,
                        )
                        for i in range(fast_cnt)
                    ]
                )
                evaluate(mixed_same)
                # 分门避溅射混编：重甲顶一门，快兵从低暴露另一门错峰切入。
                if len(fast_gates) >= 2 and len(pool) < limit_cap:
                    alt_fast = next((p for p in fast_gates if p[0] != tank_path[0]), fast_gates[0])
                    mixed_split = tuple(
                        [compact_order(1, tank_path, 0, 0)]
                        + [
                            compact_order(
                                fast_kind,
                                alt_fast,
                                min(MAX_SPAWN_DELAY, 2 + i * (2 if fast_kind == 2 else 3)),
                                0,
                            )
                            for i in range(fast_cnt)
                        ]
                    )
                    evaluate(mixed_split)

    # 3. 路障穿障夹击：地面重甲绕路吸火 + 幽影直穿路障（直冲、延迟入场、射程外集结）。
    if has_bypass and budget >= unit_costs[1] + unit_costs[2] and best_ground:
        bypass_routes = sorted(
            (p for p in shadow_paths if any(cell in board for cell in p)),
            key=lambda p: (_path_exposure(field, p, kind=2), len(p), p),
        )
        if bypass_routes:
            g_path = best_ground[0]
            s_path = bypass_routes[0]
            for heavy_cnt in (1, 2):
                rem = budget - heavy_cnt * unit_costs[1]
                shadow_cnt = rem // unit_costs[2]
                if shadow_cnt < 1 or len(pool) >= limit_cap:
                    continue
                leftover = rem - shadow_cnt * unit_costs[2]
                extras = (
                    [compact_order(0, g_path)] * (leftover // unit_costs[0])
                    if leftover >= unit_costs[0]
                    else []
                )
                pincer = tuple(
                    [compact_order(1, g_path)] * heavy_cnt
                    + extras
                    + [compact_order(2, s_path)] * shadow_cnt
                )
                evaluate(pincer)
                if len(pool) < limit_cap:
                    delayed = _delay_team_by_kind(pincer, 2, 4)
                    if delayed is not None:
                        evaluate(delayed)
                if len(pool) < limit_cap:
                    synced = _rally_team(pincer, field, heavy_first=True)
                    if synced is not None:
                        evaluate(synced)

    # 4. 多门混编钳击（声东击西）：重甲（+斥候）压制一门吸火，快兵/幽影从低暴露另一门包抄。
    if len(best_ground) >= 2 and budget >= unit_costs[1] + min_fast_cost:
        for fast_kind in (k for k in (2, 0) if k in unlocked):
            if len(pool) >= limit_cap:
                return
            fast_gates = best_shadow if fast_kind == 2 else best_ground
            flank_path = fast_gates[0]
            tank_path = next((p for p in best_ground if p[0] != flank_path[0]), best_ground[1])
            for heavy_cnt in (1, 2):
                rem = budget - heavy_cnt * unit_costs[1]
                if heavy_cnt == 2 and rem < 2 * unit_costs[fast_kind]:
                    continue
                fast_cnt = rem // unit_costs[fast_kind]
                if fast_cnt < 1 or len(pool) >= limit_cap:
                    continue
                leftover = rem - fast_cnt * unit_costs[fast_kind]
                extras = (
                    [compact_order(0, tank_path)] * (leftover // unit_costs[0])
                    if leftover >= unit_costs[0]
                    else []
                )
                flank = tuple(
                    [compact_order(1, tank_path)] * heavy_cnt
                    + extras
                    + [compact_order(fast_kind, flank_path)] * fast_cnt
                )
                evaluate(flank)
                if len(pool) < limit_cap:
                    synced = _rally_team(flank, field, heavy_first=True)
                    if synced is not None:
                        evaluate(synced)
        # 含斥候陪跑重甲 + 幽影侧翼的经典声东击西变体。
        if (
            2 in unlocked
            and budget >= unit_costs[1] + unit_costs[0] + unit_costs[2]
            and len(pool) < limit_cap
        ):
            flank_path = best_shadow[0]
            tank_path = next((p for p in best_ground if p[0] != flank_path[0]), best_ground[1])
            rem = budget - unit_costs[1] - unit_costs[0]
            s_cnt = rem // unit_costs[2]
            if s_cnt >= 1:
                decoy_flank = tuple(
                    [compact_order(1, tank_path), compact_order(0, tank_path)]
                    + [compact_order(2, flank_path)] * s_cnt
                )
                evaluate(decoy_flank)
                if len(pool) < limit_cap:
                    synced = _rally_team(decoy_flank, field, heavy_first=True)
                    if synced is not None:
                        evaluate(synced)

    # 5. 反狙击多门同步饱和强冲：利用狙击塔装填间隔与目标切换。
    if has_sniper and len(best_ground) >= 2:
        for fanout in (2, 3):
            if len(best_ground) < fanout or len(pool) >= limit_cap:
                continue
            # 构造跨多门的混编（重甲 + 幽影/斥候）同步集结饱和冲锋。
            fast_kind = 2 if 2 in unlocked else 0
            fast_gates = best_shadow if fast_kind == 2 else best_ground
            if len(fast_gates) < fanout:
                continue
            chosen_ground = best_ground[:fanout]
            chosen_fast = fast_gates[:fanout]
            if budget >= unit_costs[1] + fanout * unit_costs[fast_kind]:
                orders: list[OrderLike] = [compact_order(1, chosen_ground[0], 0, 1)]
                rem = budget - unit_costs[1]
                f_cnt = rem // unit_costs[fast_kind]
                for i in range(f_cnt):
                    orders.append(compact_order(fast_kind, chosen_fast[i % fanout], 0, 1))
                sat_team = tuple(orders)
                if sum(field.rally_step(o.path, o.kind) is not None for o in sat_team) >= 2:
                    evaluate(sat_team)

    # 6. 单门重甲掩护快兵射程外集结强冲模板。
    if budget >= unit_costs[1] + min_fast_cost:
        rally_ground = [p for p in best_ground if field.rally_step(p, 1) is not None]
        for path in rally_ground[:2]:
            for fast_kind in (k for k in unlocked if k != 1):
                if len(pool) >= limit_cap:
                    return
                fast_path = path
                if fast_kind == 2 and shadow_paths != ground_paths:
                    same_gate = [
                        p
                        for p in shadow_paths
                        if p[0] == path[0] and field.rally_step(p, 2) is not None
                    ]
                    if same_gate:
                        fast_path = min(
                            same_gate, key=lambda p: (_path_exposure(field, p, kind=2), len(p), p)
                        )
                if field.rally_step(fast_path, fast_kind) is None:
                    continue
                for heavy_cnt in (1, 2):
                    rem = budget - heavy_cnt * unit_costs[1]
                    if rem < unit_costs[fast_kind] or len(pool) >= limit_cap:
                        continue
                    fast_cnt = rem // unit_costs[fast_kind]
                    synced_push = tuple(
                        [compact_order(1, path, 0, 1)] * heavy_cnt
                        + [compact_order(fast_kind, fast_path, 0, 1)] * fast_cnt
                    )
                    evaluate(synced_push)

    # 7. 重甲先导吸火 + 快兵延迟跟进模板：适配全塔距塔最近索敌，令重甲先行吸引火力后再放快兵/幽影切入。
    if budget >= unit_costs[1] + min_fast_cost and best_ground:
        lead_path = best_ground[0]
        for fast_kind in (k for k in (2, 0) if k in unlocked):
            if len(pool) >= limit_cap:
                return
            rem = budget - unit_costs[1]
            fast_cnt = rem // unit_costs[fast_kind]
            if fast_cnt < 1:
                continue
            fast_gates = best_shadow if fast_kind == 2 else best_ground
            follow_path = fast_gates[0]
            lead_delay = 4 if fast_kind == 2 else 3
            tank_lead = tuple(
                [compact_order(1, lead_path, 0, 0)]
                + [compact_order(fast_kind, follow_path, lead_delay, 0) for _ in range(fast_cnt)]
            )
            evaluate(tank_lead)
            if len(pool) < limit_cap and len(fast_gates) >= 2:
                alt_follow = next((p for p in fast_gates if p[0] != lead_path[0]), fast_gates[0])
                if alt_follow != follow_path:
                    tank_flank_lead = tuple(
                        [compact_order(1, lead_path, 0, 0)]
                        + [
                            compact_order(fast_kind, alt_follow, lead_delay, 0)
                            for _ in range(fast_cnt)
                        ]
                    )
                    evaluate(tank_flank_lead)


def _evolve(
    pool: dict[Team, Score],
    evaluate: Callable[[Team], None],
    options: Team,
    costs: dict[int, int],
    budget: int,
    slots: int,
    caps: tuple[int, int, int],
    rng: random.Random,
    *,
    field: Field | None = None,
    ground_paths: list[Route] | None = None,
    shadow_paths: list[Route] | None = None,
    use_tactics: bool = False,
) -> None:
    """遗传算法：对整队做选择、交叉和战术感知变异，探索束搜索早期可能淘汰的组合。

    每条染色体为有序编队。把兵种、路线与时序指令当成完整基因，交叉或变异均不拆开
    兵种与路径，避免把幽影穿障路线转给地面兵；启用战术模式时额外执行分兵、错峰与集结变异。
    """
    population = sorted(pool, key=pool.__getitem__)[:GA_POPULATION]

    def select() -> Team:
        """二元锦标赛选择。较优个体胜出，排名靠后的个体也有繁殖机会。"""
        return min(rng.sample(population, 2), key=pool.__getitem__)

    for _ in range(GA_GENERATIONS):
        children = []
        for _ in range(GA_POPULATION):
            if slots <= 0:
                return
            first, second = select(), select()
            # 拼接父代的前缀、后缀，优先保留兵种与路线基因重组能力，辅以轻量战术微操变异。
            genes = list(first[: rng.randint(1, len(first))] + second[rng.randrange(len(second)) :])
            if rng.random() < GA_MUTATION_RATE:
                genes[rng.randrange(len(genes))] = rng.choice(options)
            elif use_tactics and field is not None and field.towers and rng.random() < 0.25:
                roll = rng.random()
                if roll < 0.45 and ground_paths and shadow_paths:
                    split = _split_bunched_team(tuple(genes), field, ground_paths, shadow_paths)
                    if split is not None:
                        genes = list(split)
                elif roll < 0.75:
                    rallied = _rally_team(tuple(genes), field)
                    if rallied is not None:
                        genes = list(rallied)
                else:
                    idx = rng.randrange(len(genes))
                    o = normalize_order(genes[idx])
                    delta = 6 if o.kind == 1 else (2 if o.kind == 2 else 3)
                    genes[idx] = compact_order(
                        o.kind, o.path, min(MAX_SPAWN_DELAY, o.delay + delta), 0
                    )

            # 由前到后保留买得起的单位，再用余款随机补兵。这样不会产生超预算个体。
            remaining = budget
            child: list[OrderLike] = []
            left = list(caps)
            for gene in genes:
                if left[gene[0]] and costs[gene[0]] <= remaining:
                    left[gene[0]] -= 1
                    child.append(gene)
                    remaining -= costs[gene[0]]
            while affordable := [g for g in options if left[g[0]] and costs[g[0]] <= remaining]:
                gene = rng.choice(affordable)
                child.append(gene)
                left[gene[0]] -= 1
                remaining -= costs[gene[0]]
            team = _drop_orphan_rally(tuple(child))
            if team not in pool:
                evaluate(team)
                slots -= 1
            children.append(team)
        # 合并父代和子代，保留排序最靠前的不同个体。
        population = sorted(set(population + children), key=pool.__getitem__)[:GA_POPULATION]


def _refine_tactics(
    pool: dict[Team, Score],
    diag: dict[Team, tuple[int, int, int, int]],
    evaluate: Callable[[Team], None],
    field: Field,
    ground_paths: list[Route],
    shadow_paths: list[Route],
    unlocked: range,
    unit_costs: dict[int, int],
    budget: int,
    modifier: WaveModifier,
    refine_limit: int,
) -> None:
    """诊断式局部精炼：基于溅射、脱节与近核逼近度，对 Top-5 强队定向尝试协同变阵与换兵。"""
    if not field.towers or len(pool) >= refine_limit:
        return
    top_teams = [row[-1] for row in sorted(pool.values())[:5]]
    for rank, team in enumerate(top_teams):
        if len(pool) >= refine_limit:
            return
        damage, splash_hits, desync_deaths, min_left = diag.get(team, (0, 0, 0, 999))
        orders = [normalize_order(raw) for raw in team]

        # 诊断 A：命中迫击炮溅射 -> 定向尝试分兵、全员错峰与诱饵错峰。
        if splash_hits > 0:
            split = _split_bunched_team(team, field, ground_paths, shadow_paths)
            if split is not None and len(pool) < refine_limit:
                evaluate(split)
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team))
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team, step=2))
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team, step=3, decoy_only=True))
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team, step=2, decoy_only=True))

        # 诊断 B：快慢兵脱节或含重甲/多门进攻未集结 -> 尝试射程外同步强冲及重甲先导延迟跟进。
        has_heavy = any(o.kind == 1 for o in orders)
        has_fast = any(o.kind != 1 for o in orders)
        distinct_gates = len({o.path[0] for o in orders})
        if (desync_deaths > 0 or (has_heavy and has_fast) or distinct_gates >= 2) and len(
            pool
        ) < refine_limit:
            synced = _rally_team(team, field, heavy_first=True)
            if synced is not None:
                evaluate(synced)
            if len(pool) < refine_limit and has_heavy and has_fast:
                synced_keep = _rally_team(team, field, heavy_first=False)
                if synced_keep is not None:
                    evaluate(synced_keep)
            if len(pool) < refine_limit and has_heavy and has_fast:
                for fast_k, d_ticks in ((2, 4), (0, 3)):
                    if len(pool) >= refine_limit:
                        break
                    if any(o.kind == fast_k for o in orders):
                        delayed = _delay_team_by_kind(team, fast_k, d_ticks)
                        if delayed is not None:
                            evaluate(delayed)

        # 诊断 C：零伤近核逼近强队或头部零伤强队 -> 试分兵、集结、错峰与反制换兵。
        if damage == 0 and (min_left <= 6 or rank < 2) and len(pool) < refine_limit:
            split = _split_bunched_team(team, field, ground_paths, shadow_paths)
            if split is not None and len(pool) < refine_limit:
                evaluate(split)
            if len(pool) < refine_limit:
                synced = _rally_team(team, field, heavy_first=True)
                if synced is not None:
                    evaluate(synced)
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team))
            if len(pool) < refine_limit:
                evaluate(_stagger_team(team, step=3, decoy_only=True))
            for cand in _single_group_swaps(
                team,
                field,
                ground_paths,
                shadow_paths,
                unlocked,
                unit_costs,
                budget,
                modifier,
            ):
                if len(pool) >= refine_limit:
                    break
                evaluate(cand)

        # 诊断 D：仅在 damage > 0 时检验移除时序是否更优，避免将零伤战术退化为直冲。
        if damage > 0 and any(o.delay or o.rally for o in orders) and len(pool) < refine_limit:
            cleaned = _clear_timing(team)
            if cleaned is not None:
                evaluate(cleaned)


def _fire_plans(field: Field, ranked: list[Team]):
    """按已试算路线选择先锋和掩护点。每种队形交替试单塔、错峰双塔和备用先锋。"""
    seen = set()
    trials = []
    for team in ranked:
        if len(team) < 2:
            continue
        # 同路部队优先；保留不同入口和兵种组合，避免全被高分排列副本占据。
        path = Counter(o[1] for o in team).most_common(1)[0][0]
        kinds = tuple(sorted(o[0] for o in team if o[1] == path))
        if len(kinds) < 2 or (path, kinds) in seen:
            continue
        seen.add((path, kinds))
        threats = []
        for idx, (pos, tower) in enumerate(field.towers):
            first = next((i for i, p in enumerate(path[:-1]) if dist(pos, p) <= tower.radius), None)
            if first is not None and first > 0:
                threats.append((first, idx, pos))
        threats.sort()
        for n, (first, idx, pos) in enumerate(threats):
            kind = field.tower_kinds[idx]
            step = first - 1
            if kind == 2:
                while step >= 0 and dist(path[first], path[step]) <= MORTAR_SPLASH_RADIUS:
                    step -= 1
            if step < 0:
                continue
            lead = min(
                (i for i, o in enumerate(team) if o[1] == path),
                key=lambda i: ((1, 0, 2) if kind == 0 else (0, 1, 2)).index(team[i][0]),
            )
            members = [i for i, o in enumerate(team) if i != lead and o[1] == path]
            watches = [(pos,)]
            if n + 1 < len(threats) and threats[n + 1][0] - first <= 2:
                watches.append((pos, threats[n + 1][2]))
            options = []
            for watch in watches:
                for reserve in [-1, members[0]] if len(members) > 1 else [-1]:
                    group = list(team)
                    group[lead] = (team[lead][0], path)
                    for i in members:
                        group[i] = Order(
                            team[i][0], path, gate=FireGate(step, watch, lead, reserve)
                        )
                    options.append(_drop_orphan_rally(tuple(group)))
            trials.append((kind, options))
        if len(seen) >= 24:
            break
    # 不让单一门或单一种塔占满推演额度。
    for variant in range(4):
        for _, options in sorted(trials, key=lambda pair: -pair[0]):
            if variant < len(options):
                yield options[variant]


def plan(
    board: Board,
    w: int,
    hp: int,
    limit: int | None = None,
    *,
    terrain: MapLayout = CLASSIC_MAP,
    modifier: WaveModifier = NONE_MODIFIER,
    seed: int | None = None,
    use_genetic: bool | None = None,
    use_tactics: bool | None = None,
    ai_mode: str = DEFAULT_AI_MODE,
) -> Decision:
    """在固定的推演次数内比较编队。w 为从 0 开始的波次，hp 为当前炉心生命。

    ai_mode 控制整体策略档位（默认 "tactical"）：
    - "basic"：仅以各城门地面最短路为候选路线，强制关闭遗传优化与协同战术。
    - "standard"：保留 A* 避火穿障、束搜索与遗传优化，默认关闭协同战术。
    - "tactical"：启用协同搜索，最后绑定按射击放行的命令。
    当显式传入 use_genetic / use_tactics（非 basic 档）时覆盖对应开关以兼容对照实验。
    非法 ai_mode、推演上限、波次或炉心生命均抛出 ValueError。
    规则与随机性说明：
    - 地面兵种（斥候、重甲）沿绕开全部建筑的候选路线行军；第 3 波解锁的幽影额外
      获得穿行路障的候选路线，从而反制纯路障迷宫；存在迫击炮时额外生成避溅射分流路线。
    - 词条影响的有效预算、幽影造价、血量与塔射程/间隔均在试算与正式模拟中完全一致。
    - 当 seed 不为 None 时，在预测伤害和突破数同为最优的前 3 个方案中按 (seed, w)
      确定性抽选，既保留最强破防能力又避免重复对局策略单一；seed=None 时完全按字典序决定。
    """
    validate_ai_mode(ai_mode)
    if ai_mode == "basic":
        eff_genetic = False
        eff_tactics = False
    elif ai_mode == "standard":
        eff_genetic = True if use_genetic is None else use_genetic
        eff_tactics = False if use_tactics is None else use_tactics
    else:
        eff_genetic = True if use_genetic is None else use_genetic
        eff_tactics = True if use_tactics is None else use_tactics
    spec = terrain.spec
    if limit is None:
        limit = spec.max_plans
    if type(limit) is not int or limit < 1:
        raise ValueError("推演上限必须是正整数")
    if type(w) is not int or not 0 <= w < len(spec.budget):
        raise ValueError("无效波次")
    if type(hp) is not int or hp <= 0:
        raise ValueError("规划时炉心生命必须为正整数")
    start = perf_counter()
    field = Field(board, terrain=terrain, modifier=modifier)
    if ai_mode == "basic":
        ground_paths = sorted(
            {
                path
                for g in spec.gates
                if (path := field.find_route(g, 0, pass_barricades=False)) is not None
            }
        )
        if not ground_paths:
            raise ValueError("没有通往炉心的入口")
        shadow_paths = ground_paths
    else:
        ground_paths = field.routes(pass_barricades=False)
        if not ground_paths:
            raise ValueError("没有通往炉心的入口")
        # 没有路障时两种通行图完全相同，复用寻路结果。
        shadow_paths = ground_paths
        if w >= 2 and field.shadow_cells != field.cells:
            shadow_paths = field.routes(pass_barricades=True)
    unique_path_count = len(set(ground_paths) | set(shadow_paths))

    budget = modifier.effective_budget(w, spec.budget)
    caps = inventory(w, budget, modifier)
    unlocked = range(2 + (w >= 2))
    unit_costs = {kind: modifier.unit_cost(kind) for kind in unlocked}
    options = tuple(
        (kind, path) for kind in unlocked for path in (shadow_paths if kind == 2 else ground_paths)
    )
    # 束搜索分支按门取最低暴露路线（含路障穿障最优路线），防止大预算下在 2–3 层耗尽额度。
    min_cost = min(unit_costs.values())
    if len(options) > 12 or budget // min_cost >= 5:
        beam_ground_set = sorted(set(_best_gate_paths(field, ground_paths, kind=0)))
        if shadow_paths == ground_paths:
            beam_shadow_set = beam_ground_set
        else:
            bypass_only = sorted(
                (p for p in shadow_paths if any(cell in board for cell in p)),
                key=lambda p: (_path_exposure(field, p, kind=2), len(p), p),
            )
            beam_shadow_set = sorted(
                set(_best_gate_paths(field, shadow_paths, kind=2)) | set(bypass_only[:1])
            )
        beam_options: Team = tuple(
            (kind, path)
            for kind in unlocked
            for path in (beam_shadow_set if kind == 2 else beam_ground_set)
        )
    else:
        beam_options = options

    pool: dict[Team, Score] = {}
    diag: dict[Team, tuple[int, int, int, int]] = {}
    # 最后给同编队直行对照保留一次机会，连对照也不突破 limit。
    search_limit = max(1, limit - 1)
    ga_slots = (
        min(GA_GENERATIONS * GA_POPULATION, limit // 8)
        if eff_genetic and w >= 2 and limit >= 96
        else 0
    )
    refine_slots = min(44, limit // 9) if eff_tactics and field.towers and limit >= 64 else 0
    signal_slots = limit // 5 if eff_tactics and field.towers and limit >= 64 else 0
    beam_limit = max(1, search_limit - ga_slots - refine_slots - signal_slots)

    def evaluate(team: Team) -> None:
        """缓存完整编队的得分与轻量诊断指标。元组可哈希，且保留影响射击平局的出兵顺序。"""
        if team and team not in pool and len(pool) < limit:
            counts = [0, 0, 0]
            for item in team:
                counts[item[0]] += 1
                if counts[item[0]] > caps[item[0]]:
                    return
            result = field.simulate(team, hp=hp)
            diag[team] = (result.damage, result.splash_hits, result.desync_deaths, result.min_left)
            team_price = price(team, modifier)
            # 统一选最小元组：主目标永远为最大化 damage 与 leaks；
            # 零伤时以逼近炉心深度、防线承压（shots_absorbed）及战术丰富度打破平局，根治最短路退化。
            if result.damage > 0:
                coordination = int(bool(result.releases and result.waits))
                sum_path_len = sum(len(item[1]) for item in team)
                pool[team] = (
                    -result.damage,
                    -result.leaks,
                    result.min_left,
                    -result.penetration_score,
                    result.splash_hits + result.desync_deaths,
                    result.shots_absorbed - coordination,
                    result.waits,
                    sum_path_len,
                    team,
                )
            elif eff_tactics:
                richness = _tactical_richness(team, board, field, spec)
                pool[team] = (
                    0,
                    0,
                    result.min_left,
                    -result.penetration_score,
                    result.splash_hits + result.desync_deaths,
                    -result.shots_absorbed,
                    -richness,
                    -team_price,
                    team,
                )
            else:
                sum_path_len = sum(len(item[1]) for item in team)
                pool[team] = (
                    0,
                    0,
                    result.min_left,
                    -result.penetration_score,
                    result.splash_hits + result.desync_deaths,
                    -result.shots_absorbed,
                    -team_price,
                    sum_path_len,
                    team,
                )

    # 阶段 1：保证有一个能用的最短路对照方案，试单一路线满编，再生成战术热启动模板。
    shortest = min(ground_paths, key=lambda p: (len(p), p))
    base = ((0, shortest),) * caps[0]
    evaluate(base)
    for kind, path in options:
        if len(pool) >= beam_limit:
            break
        number = caps[kind]
        full = ((kind, path),) * number
        evaluate(full)
        spare = budget - price(full, modifier)
        # 只有幽影可以穿越路障。同路补兵时跳过不能通过的兵种，混合路线交给后续搜索。
        crosses_wall = kind == 2 and any(cell in board for cell in path)
        for extra in unlocked:
            if len(pool) >= beam_limit:
                break
            if crosses_wall and extra != 2:
                continue
            if extra != kind and unit_costs[extra] <= spare:
                evaluate(full + ((extra, path),) * min(caps[extra], spare // unit_costs[extra]))
        if not crosses_wall:
            for priority in ((1, 2, 0), (0, 2, 1), (2, 1, 0)):
                rem = budget
                mixed = []
                for k in priority:
                    if k in unlocked:
                        n = min(caps[k], rem // unit_costs[k])
                        mixed.extend([(k, path)] * n)
                        rem -= n * unit_costs[k]
                if len(pool) < beam_limit:
                    evaluate(tuple(mixed))

    if eff_tactics:
        seed_cap = min(beam_limit, len(pool) + max(28, beam_limit // 4))
        _seed_tactical_templates(
            field,
            board,
            ground_paths,
            shadow_paths,
            unlocked,
            unit_costs,
            budget,
            evaluate,
            seed_cap,
            pool,
        )

    # 阶段 2：自适应宽度束搜索（按组成去重并过滤已满预算节点），保证能推进至满编深度。
    beam: list[Team] = [()]
    max_size = budget // min_cost
    opt_count = max(1, len(beam_options))
    for _ in range(max_size):
        if len(pool) >= beam_limit:
            break
        layer = []
        for partial in beam:
            left = budget - price(partial, modifier)
            for kind, path in beam_options:
                if unit_costs[kind] > left:
                    continue
                team = partial + ((kind, path),)
                evaluate(team)
                if team in pool:
                    layer.append(pool[team])
                if len(pool) >= beam_limit:
                    break
            if len(pool) >= beam_limit:
                break
        if not layer or len(pool) >= beam_limit:
            break
        # 同一兵种+路线多重集合只保留排序最优的 1 条顺序，避免排列副本占满束宽度。
        seen_sigs: set[tuple[tuple[OrderLike, int], ...]] = set()
        expandable: list[Team] = []
        for row in sorted(layer):
            cand = row[-1]
            if budget - price(cand, modifier) < min_cost:
                continue
            sig = tuple(sorted(Counter(cand).items()))
            if sig in seen_sigs:
                continue
            seen_sigs.add(sig)
            expandable.append(cand)
        if not expandable:
            break
        remaining_evals = max(0, beam_limit - len(pool))
        max_rem_units = max(1, max((budget - price(t, modifier)) // min_cost for t in expandable))
        layer_width = max(
            2,
            min(BEAM_WIDTH, remaining_evals // max(1, max_rem_units * opt_count)),
        )
        next_beam = expandable[:layer_width]
        # 若解锁重甲且当前束不含重甲前排，保留 1 个最优含重甲分支防止快兵早期挤出坦克。
        if (
            1 in unlocked
            and layer_width >= 2
            and not any(any(item[0] == 1 for item in t) for t in next_beam)
        ):
            heavy_cand = next(
                (t for t in expandable if any(item[0] == 1 for item in t)),
                None,
            )
            if heavy_cand is not None:
                next_beam[-1] = heavy_cand
        beam = next_beam

    # 阶段 3：遗传算法（第 3 波起）在完整路线集合上探索跨路线混编与战术变异。
    beam_count = len(pool)
    if ga_slots and beam_count >= 2:
        # 独立随机流避免改变地图生成、波次词条和同分抽选的随机序列。
        rng = random.Random((seed or 0) * 1000003 + w * 9176 + 37)
        _evolve(
            pool,
            evaluate,
            options,
            unit_costs,
            budget,
            ga_slots,
            caps,
            rng,
            field=field,
            ground_paths=ground_paths,
            shadow_paths=shadow_paths,
            use_tactics=eff_tactics,
        )
    genetic_count = len(pool) - beam_count

    # 阶段 4：诊断式局部精炼（溅射、脱节、零伤近核逼近强队与反制换兵）。
    if refine_slots:
        _refine_tactics(
            pool,
            diag,
            evaluate,
            field,
            ground_paths,
            shadow_paths,
            unlocked,
            unit_costs,
            budget,
            modifier,
            min(search_limit, len(pool) + refine_slots),
        )

    # 最后再绑定先锋编号，避免交叉或变异后引用另一支队伍的成员。
    if signal_slots:
        for trial in _fire_plans(field, sorted(pool, key=pool.__getitem__)):
            if len(pool) >= search_limit:
                break
            evaluate(trial)
    ranked = sorted(pool.values())
    if seed is not None:
        top_neg_damage = ranked[0][0]
        tied_top = [row[-1] for row in ranked if row[:2] == ranked[0][:2]][:3]
        rng = random.Random((seed * 1000003) ^ (w * 9176) ^ (-top_neg_damage))
        best = rng.choice(tied_top)
    else:
        best = ranked[0][-1]

    # 复盘优先保持兵种不变，只比较路线与时序。若已经走最短路且无时序，就与斥候队比较。
    direct = tuple((item[0], shortest) for item in best)
    if any(normalize_order(o).gate for o in best):
        direct = tuple(
            compact_order(o.kind, o.path, o.delay, o.rally) for o in map(normalize_order, best)
        )
    rival = direct if direct != best else base
    if rival == best:
        rival = min((r for team, r in pool.items() if team != best), default=pool[best])[-1]
    # 直行对照可能恰好是搜索截断时漏掉的强队。让它参与比较，不隐藏更高伤害。
    evaluate(rival)
    if pool[rival][:2] < pool[best][:2]:
        best, rival = rival, best
    validate(board, w, best, terrain=terrain, modifier=modifier)
    validate(board, w, rival, terrain=terrain, modifier=modifier)
    alt = -pool[rival][0]
    return Decision(
        best,
        -pool[best][0],
        rival,
        alt,
        len(pool),
        unique_path_count,
        round((perf_counter() - start) * 1000),
        genetic_count,
    )


def tactics_tags(team: Team, spec: MapSpec = CLASSIC_SPEC) -> tuple[str, ...]:
    """提取编队实际采用的协同战术标签，供战报复盘界面向玩家直观展示。"""
    orders = [normalize_order(item) for item in team]
    tags: list[str] = []
    used_gates = {o.path[0] for o in orders if o.path and o.path[0] in spec.gates}
    used_paths = {o.path for o in orders}
    if len(used_gates) >= 2:
        tags.append("多门分兵")
    elif len(used_paths) >= 2:
        tags.append("分路规避")
    if any(o.gate for o in orders):
        tags.append("火力观察")
    if any(o.delay > 0 for o in orders):
        tags.append("错峰防溅射")
    rally_counts = Counter(o.rally for o in orders if o.rally > 0)
    if any(cnt >= 2 for cnt in rally_counts.values()):
        tags.append("射程外集结")
    return tuple(tags)


def describe(team: Team) -> str:
    """按固定的兵种顺序统计人数，省略本波没有出现的兵种。"""
    return "  ".join(
        f"{unit.name}×{n}"
        for k, unit in enumerate(UNITS)
        if (n := sum(item[0] == k for item in team))
    )


def gates(team: Team, spec: MapSpec = CLASSIC_SPEC) -> str:
    """同一入口可能派出多名单位，战报只列一次入口名称。"""
    return "、".join(
        spec.gate_names[i]
        for i, g in enumerate(spec.gates)
        if any(item[1][0] == g for item in team)
    )
