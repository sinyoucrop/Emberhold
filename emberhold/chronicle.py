"""战报编年史：严格只读地从战报帧提取逐拍事件与当波战勋。

本模块不依赖 pygame、game.py、simulation.py 或 AI 模块，仅消费战报的只读字段：
- battle.board：建筑格 -> 建筑编号（0 机枪塔 / 1 狙击塔 / 2 迫击炮 / 3 路障）。
- battle.decision.team：敌方指令（兵种 0 斥候 / 1 重甲 / 2 幽影，含路径、delay、rally）。
- battle.result.frames：逐拍回放帧；result.damage / result.leaks 为已结算事实。

事件标签（每条不超过 6 个汉字，同一拍内去重，无事件的拍不出现在结果中）：
- 首次开火：首个存在开火记录的拍。
- 首杀：首个出现击杀记录的拍。
- 集结等待：有单位首次真实处于射程外集结等待态（frame.waiting）的拍。
- 集结释放：曾真实等待的单位在该拍向前移动（含突破炉心）的拍。
- 幽影穿障：幽影在该拍实际经过路障格；按步数区间检查，覆盖一拍跨两格越过路障。
- 迫击炮多目标：同一座迫击炮单拍命中不少于 2 名不同敌人（直击 + 溅射）。
- 迫击炮多杀：同一座迫击炮单拍击杀不少于 2 名不同敌人。
- 救核击杀：狙击塔击杀开火前剩余步数 <= SNIPER_CORE_SAVE_STEPS 的敌人。
- 突破：frame.events 非空（有敌人抵达炉心）。
- 多门入场：同一拍有来自不少于 2 扇不同城门的延迟到期单位入场。

当波战勋（按固定顺序去重）：
- 零损：本波炉心实际损血为 0。
- 单血：本波结束后炉心剩余生命恰为 1。
- 六波无损：第 6 波（索引 5）结算时，前六波损血全为 0。
- 拦截：本波实际突破数 result.leaks 为 0（敌军无一抵达炉心）。
- 机枪杀幽影：至少一次机枪塔击杀命中的目标是幽影。
- 狙击杀重甲：至少一次狙击塔击杀命中的目标是重甲。
- 多杀：至少一拍击杀不少于 2 名敌人（覆盖迫击炮多杀，按实际击杀记录判定）。
"""

# 救核击杀判定阈值（纯战报演出/战勋展示常量，与索敌规则解耦）。
SNIPER_CORE_SAVE_STEPS = 3

MACHINE_GUN = 0
SNIPER = 1
MORTAR = 2
BARRICADE = 3
HEAVY = 1
WRAITH = 2

FIRST_SHOT = "首次开火"
FIRST_KILL = "首杀"
RALLY_WAIT = "集结等待"
RALLY_RELEASE = "集结释放"
WRAITH_PASS = "幽影穿障"
MORTAR_MULTI_TARGET = "迫击炮多目标"
MORTAR_MULTIKILL = "迫击炮多杀"
SNIPER_RESCUE_KILL = "救核击杀"
BREACH = "突破"
MULTI_GATE = "多门入场"

HONOR_ORDER = (
    "零损",
    "单血",
    "六波无损",
    "拦截",
    "机枪杀幽影",
    "狙击杀重甲",
    "多杀",
)


def _cell(cell):
    """把坐标统一成可哈希元组，兼容列表形式的帧数据。"""
    return tuple(cell) if isinstance(cell, (list, tuple)) else cell


def _orders(battle):
    """解析队伍指令；兼容二元组、四元组 Order 与带属性的鸭子类型对象。"""
    team = getattr(getattr(battle, "decision", None), "team", None) or ()
    parsed = []
    for item in team:
        if isinstance(item, (tuple, list)):
            kind, path = item[0], item[1]
            delay = item[2] if len(item) > 2 else 0
            rally = item[3] if len(item) > 3 else 0
        else:
            kind, path = item.kind, item.path
            delay = getattr(item, "delay", 0)
            rally = getattr(item, "rally", 0)
        parsed.append((kind, tuple(path or ()), delay, rally))
    return tuple(parsed)


def _frames(battle):
    """只读取得回放帧序列；缺少帧时视为无事件。"""
    result = getattr(battle, "result", None)
    return tuple(getattr(result, "frames", None) or ())


def _tower_kinds(battle):
    """只读取得棋盘上的建筑编号映射。"""
    board = getattr(battle, "board", None) or {}
    return {_cell(cell): kind for cell, kind in board.items()}


def _before_map(frame):
    """把开火前快照整理为 {单位编号: (兵种, 位置, 生命)}。"""
    result = {}
    for entry in getattr(frame, "before", None) or ():
        if len(entry) >= 4:
            result[entry[0]] = (entry[1], entry[2], entry[3])
    return result


def _path_index(path, pos):
    """在路径中查找坐标下标；缺省时返回 None。"""
    target = _cell(pos)
    for idx, cell in enumerate(path):
        if _cell(cell) == target:
            return idx
    return None


def events(battle) -> dict[int, tuple[str, ...]]:
    """纯只读提取逐拍事件，返回 {拍号: (去重标签, ...)}，按拍号升序。

    所有标签均来自已发生的帧事实：没有开火记录不报首次开火，没有等待态不报集结，
    没有实际经过路障格不报穿障，没有同一座迫击炮的多目标/多杀记录不报炮击事件，
    没有接触记录的拍不会生成标签。重复标签在同一拍内只保留一次。
    """
    frames = _frames(battle)
    if not frames:
        return {}

    orders = _orders(battle)
    paths = [order[1] for order in orders]
    kinds = [order[0] for order in orders]
    tower_kinds = _tower_kinds(battle)
    barricades = {cell for cell, kind in tower_kinds.items() if kind == BARRICADE}
    found: dict[int, list[str]] = {}

    def mark(tick: int, label: str) -> None:
        bucket = found.setdefault(tick, [])
        if label not in bucket:
            bucket.append(label)

    fired = False
    killed_any = False
    wait_reported: set[int] = set()
    waited: set[int] = set()
    released: set[int] = set()
    prev_left: dict[int, int] = {}
    prev_pos: dict[int, object] = {}

    for tick, frame in enumerate(frames):
        before = _before_map(frame)
        before_steps = getattr(frame, "before_steps", None) or {}
        after = getattr(frame, "after", None) or {}
        events_raw = getattr(frame, "events", None) or ()
        leaked = {entry[0] for entry in events_raw if len(entry) >= 2}
        shots = tuple(getattr(frame, "shots", None) or ())
        waiting = frozenset(getattr(frame, "waiting", None) or ())

        def step_before(uid: int):
            if uid in before_steps:
                return before_steps[uid]
            if uid in before and 0 <= uid < len(paths) and paths[uid]:
                idx = _path_index(paths[uid], before[uid][1])
                if idx is not None:
                    return idx
            if uid in prev_left and 0 <= uid < len(paths) and paths[uid]:
                return len(paths[uid]) - 1 - prev_left[uid]
            return None

        def step_after(uid: int):
            if not 0 <= uid < len(paths) or not paths[uid]:
                return None
            path = paths[uid]
            if uid in leaked:
                return len(path) - 1
            if uid in after:
                entry = after[uid]
                if len(entry) >= 3:
                    return len(path) - 1 - entry[2]
                idx = _path_index(path, entry[0])
                if idx is not None:
                    return idx
            return None

        # 首次开火 / 首杀：只在首次发生的拍标注。
        if shots:
            if not fired:
                fired = True
                mark(tick, FIRST_SHOT)
            if not killed_any and any(len(shot) >= 4 and shot[3] for shot in shots):
                killed_any = True
                mark(tick, FIRST_KILL)

        # 真实集结等待：以 frame.waiting 中单位首次进入等待态为准。
        signals = dict(getattr(frame, "signals", ()))
        for uid, reason in signals.items():
            if reason != "等待火力间隙" or uid not in wait_reported:
                mark(tick, reason)
                wait_reported.add(uid)
        new_wait = {uid for uid in waiting if uid not in wait_reported}
        if new_wait:
            wait_reported.update(new_wait)
            waited.update(new_wait)
            mark(tick, RALLY_WAIT)

        # 集结释放：曾真实等待且尚未释放的单位本拍实际向前移动。
        moved_out: list[int] = []
        for uid in waited - released:
            if uid in waiting:
                continue
            end = step_after(uid)
            if end is None:
                continue
            start = step_before(uid)
            if start is not None:
                moved = end > start
            else:
                path = paths[uid] if 0 <= uid < len(paths) else ()
                if uid in after:
                    new_pos = after[uid][0]
                elif uid in leaked and path:
                    new_pos = path[-1]
                else:
                    new_pos = None
                old_pos = before[uid][1] if uid in before else prev_pos.get(uid)
                moved = (
                    new_pos is not None and old_pos is not None and _cell(new_pos) != _cell(old_pos)
                )
            if moved:
                moved_out.append(uid)
        if moved_out:
            released.update(moved_out)
            mark(tick, RALLY_RELEASE)

        # 幽影穿障：检查本拍实际走过的步数区间，允许一拍两步直接越过路障格。
        for uid in sorted(set(after) | leaked):
            if not 0 <= uid < len(orders) or kinds[uid] != WRAITH:
                continue
            path = paths[uid]
            if not path:
                continue
            start = step_before(uid)
            end = step_after(uid)
            crossed = False
            if start is not None and end is not None:
                hi = min(end, len(path) - 1)
                lo = max(start + 1, 0)
                crossed = any(_cell(path[i]) in barricades for i in range(lo, hi + 1))
            elif end is not None and 0 <= end < len(path):
                crossed = _cell(path[end]) in barricades
            if crossed:
                mark(tick, WRAITH_PASS)
                break

        # 迫击炮多目标 / 多杀：按同一座迫击炮单拍分组，统计不同目标编号。
        mortar_hits: dict[object, list[tuple[int, bool]]] = {}
        for shot in shots:
            if len(shot) < 4:
                continue
            tower = _cell(shot[0])
            if tower_kinds.get(tower) != MORTAR:
                continue
            mortar_hits.setdefault(tower, []).append((shot[1], bool(shot[3])))
        if any(len({uid for uid, _ in hits}) >= 2 for hits in mortar_hits.values()):
            mark(tick, MORTAR_MULTI_TARGET)
        if any(len({uid for uid, killed in hits if killed}) >= 2 for hits in mortar_hits.values()):
            mark(tick, MORTAR_MULTIKILL)

        # 狙击塔救核范围内击杀：开火前剩余步数不超过救核阈值。
        for shot in shots:
            if len(shot) < 4 or not shot[3]:
                continue
            if tower_kinds.get(_cell(shot[0])) != SNIPER:
                continue
            uid = shot[1]
            if not 0 <= uid < len(paths) or not paths[uid]:
                continue
            start = step_before(uid)
            if start is None:
                continue
            left = len(paths[uid]) - 1 - start
            if 0 <= left <= SNIPER_CORE_SAVE_STEPS:
                mark(tick, SNIPER_RESCUE_KILL)
                break

        # 突破：本拍有单位抵达炉心并造成伤害。
        if leaked:
            mark(tick, BREACH)

        # 多门同拍入场：本拍延迟到期且出现在开火前快照中的单位来自至少两扇不同城门。
        gates = set()
        for uid in before:
            if not 0 <= uid < len(orders) or orders[uid][2] != tick:
                continue
            path = paths[uid]
            if path:
                gates.add(_cell(path[0]))
        if len(gates) >= 2:
            mark(tick, MULTI_GATE)

        prev_left = {uid: entry[2] for uid, entry in after.items() if len(entry) >= 3}
        prev_pos = {uid: entry[0] for uid, entry in after.items() if len(entry) >= 1}

    return {tick: tuple(found[tick]) for tick in sorted(found)}


def honors(history, index: int) -> tuple[str, ...]:
    """返回 history[index]（从 0 起）的当波战勋，纯只读、无重复、固定顺序。

    仅依据战报真实字段判定：result.damage / result.leaks / battle.hp、前六波损血，
    以及逐拍 shots 中带击杀标记且塔型、目标兵种均可确认的记录；没有记录不臆造战勋。
    索引越界或非整数时抛出 ValueError。
    """
    if type(index) is not int or not hasattr(history, "__len__") or not 0 <= index < len(history):
        raise ValueError(f"波次索引无效: {index!r}")
    battle = history[index]
    result = getattr(battle, "result", None)
    frames = _frames(battle)
    orders = _orders(battle)
    kinds = [order[0] for order in orders]
    tower_kinds = _tower_kinds(battle)
    earned: set[str] = set()

    damage = getattr(result, "damage", None)
    if damage == 0:
        earned.add("零损")
    hp = getattr(battle, "hp", None)
    if type(hp) is int and type(damage) is int and hp - damage == 1:
        earned.add("单血")
    if index == 5 and len(history) >= 6:
        if all(getattr(getattr(history[i], "result", None), "damage", None) == 0 for i in range(6)):
            earned.add("六波无损")
    if getattr(result, "leaks", None) == 0:
        earned.add("拦截")

    for frame in frames:
        before = _before_map(frame)
        kills_in_tick = 0
        for shot in getattr(frame, "shots", None) or ():
            if len(shot) < 4 or not shot[3]:
                continue
            kills_in_tick += 1
            tower = tower_kinds.get(_cell(shot[0]))
            uid = shot[1]
            if 0 <= uid < len(kinds):
                target = kinds[uid]
            elif uid in before:
                target = before[uid][0]
            else:
                target = None
            if tower == MACHINE_GUN and target == WRAITH:
                earned.add("机枪杀幽影")
            if tower == SNIPER and target == HEAVY:
                earned.add("狙击杀重甲")
        if kills_in_tick >= 2:
            earned.add("多杀")

    return tuple(name for name in HONOR_ORDER if name in earned)
