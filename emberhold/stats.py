"""波次与整局战报统计聚合。只读消费 Battle 对象，不修改棋盘或回放帧。"""

from dataclasses import dataclass

from .config import TOWERS, UNITS, Cell, get_map_spec
from .modifiers import get_modifier
from .reports import Battle
from .rules import price


@dataclass
class TowerStat:
    """单座建筑在一波战斗内的累计输出。damage 为标称命中伤害之和（含过杀）。"""

    cell: Cell
    tower_id: int
    name: str
    shots: int
    damage: int
    kills: int


@dataclass
class WaveSummary:
    """单波统计摘要。wave 为从 1 开始的波次编号，与战报 JSON 口径一致。"""

    wave: int
    hp_before: int
    hp_after: int
    damage: int
    forecast: int
    alternative: int
    kills: int
    leaks: int
    ticks: int
    cost: int
    budget: int
    gates: tuple[str, ...]
    unit_counts: dict[str, int]
    evaluated: int
    ms: int
    towers: tuple[TowerStat, ...]


@dataclass
class MatchSummary:
    """整局统计摘要。complete 与 won 区分局部对局、失守终局和完整六波通关。"""

    waves_played: int
    waves_cleared: int
    complete: bool
    won: bool
    final_hp: int
    total_damage: int
    total_kills: int
    total_leaks: int
    total_ticks: int
    total_enemy_cost: int
    total_budget: int
    mean_ms: float
    max_ms: int
    waves: list[WaveSummary]


def summarize_wave(battle: Battle, wave: int) -> WaveSummary:
    """汇总单波攻防数据。wave 为从 0 开始的内部波次索引。

    规则与边界说明：
    - towers 按 (行, 列) 升序覆盖 battle.board 全部建筑（含路障与未开火塔，计数为 0），
      与 Field.__init__ 的塔射击顺序一致。
    - TowerStat.damage 累加 Frame.shots 中的标称命中伤害（含过杀），并非目标净扣血。
    - 若 Battle.result 由 record=False 生成导致 frames 为空，则 ticks、shots 与 kills
      均为 0，不代表本波未发生交战。
    - gates 按 GATES 固定顺序去重；unit_counts 包含全部已配置兵种（未出场记 0）。
    - 输入波次索引、生命/伤害范围、建筑或兵种编号、入口坐标或开火坐标非法时抛出 ValueError。
    """
    spec = get_map_spec(battle.map_key, battle.difficulty)
    if type(wave) is not int or not 0 <= wave < len(spec.budget):
        raise ValueError(f"波次索引无效: {wave!r}")
    wave_no = wave + 1
    if type(battle.hp) is not int or battle.hp <= 0:
        raise ValueError(f"第 {wave_no} 波战前生命无效: {battle.hp!r}")
    damage = battle.result.damage
    if type(damage) is not int or not 0 <= damage <= battle.hp:
        raise ValueError(f"第 {wave_no} 波实际损血越界: hp={battle.hp}, damage={damage!r}")

    tower_stats: dict[Cell, TowerStat] = {}
    for cell, kind in sorted(battle.board.items(), key=lambda item: item[0][::-1]):
        if type(kind) is not int or not 0 <= kind < len(TOWERS):
            raise ValueError(f"第 {wave_no} 波建筑 {cell} 编号无效: {kind!r}")
        tower_stats[cell] = TowerStat(cell, kind, TOWERS[kind].name, 0, 0, 0)

    gate_index = {gate: idx for idx, gate in enumerate(spec.gates)}
    seen_gates: set[int] = set()
    unit_counts = {unit.name: 0 for unit in UNITS}
    for item in battle.decision.team:
        kind, path = item[0], item[1]
        if type(kind) is not int or not 0 <= kind < len(UNITS):
            raise ValueError(f"第 {wave_no} 波包含未知兵种编号: {kind!r}")
        if not path or path[0] not in gate_index:
            raise ValueError(f"第 {wave_no} 波路线入口无效: {path!r}")
        seen_gates.add(gate_index[path[0]])
        unit_counts[UNITS[kind].name] += 1

    kills = 0
    for frame in battle.result.frames:
        for cell, _, hit, killed in frame.shots:
            stat = tower_stats.get(cell)
            if stat is None or stat.tower_id == 3:
                raise ValueError(f"第 {wave_no} 波存在非法开火建筑坐标: {cell}")
            if type(hit) is not int or hit < 0:
                raise ValueError(f"第 {wave_no} 波建筑 {cell} 命中伤害无效: {hit!r}")
            stat.shots += 1
            stat.damage += hit
            if killed:
                stat.kills += 1
                kills += 1

    mod = get_modifier(battle.modifier)
    return WaveSummary(
        wave=wave_no,
        hp_before=battle.hp,
        hp_after=battle.hp - damage,
        damage=damage,
        forecast=battle.decision.forecast,
        alternative=battle.decision.alternative,
        kills=kills,
        leaks=battle.result.leaks,
        ticks=len(battle.result.frames),
        cost=price(battle.decision.team, mod),
        budget=mod.effective_budget(wave, spec.budget),
        gates=tuple(spec.gate_names[idx] for idx in sorted(seen_gates)),
        unit_counts=unit_counts,
        evaluated=battle.decision.count,
        ms=battle.decision.ms,
        towers=tuple(tower_stats.values()),
    )


def summarize_match(history: list[Battle]) -> MatchSummary:
    """汇总整局或阶段性战报序列。

    输入长度须位于 1 到对应地图总波数之间，且地图标识与生命链须前后衔接（归零后不得再有后续波次）。
    won 仅在打满该地图全部波次且 final_hp > 0 时为 True；局部对局 complete 与 won 均为 False。
    mean_ms 保留原始浮点均值，供调用方按需格式化。
    """
    if not history:
        raise ValueError("战报波数不能为空")
    spec = get_map_spec(history[0].map_key, history[0].difficulty)
    total_waves = len(spec.budget)
    if len(history) > total_waves:
        raise ValueError(f"战报波数须为 1–{total_waves}，实际为 {len(history)}")

    waves: list[WaveSummary] = []
    prev_hp_after: int | None = None
    for wave_idx, battle in enumerate(history):
        if battle.map_key != spec.key:
            raise ValueError(f"第 {wave_idx + 1} 波地图类型与前序波次不一致")
        if battle.difficulty != spec.difficulty:
            raise ValueError(f"第 {wave_idx + 1} 波难度档位与前序波次不一致")
        if prev_hp_after == 0:
            raise ValueError(f"第 {wave_idx} 波炉心已归零，不应存在第 {wave_idx + 1} 波")
        summary = summarize_wave(battle, wave_idx)
        if prev_hp_after is not None and summary.hp_before != prev_hp_after:
            raise ValueError(
                f"第 {wave_idx + 1} 波战前生命 {summary.hp_before} 与上一波剩余 {prev_hp_after} 不一致"
            )
        waves.append(summary)
        prev_hp_after = summary.hp_after

    final_hp = waves[-1].hp_after
    elapsed = [wave.ms for wave in waves]
    return MatchSummary(
        waves_played=len(waves),
        waves_cleared=sum(1 for wave in waves if wave.hp_after > 0),
        complete=final_hp == 0 or len(waves) == total_waves,
        won=len(waves) == total_waves and final_hp > 0,
        final_hp=final_hp,
        total_damage=sum(wave.damage for wave in waves),
        total_kills=sum(wave.kills for wave in waves),
        total_leaks=sum(wave.leaks for wave in waves),
        total_ticks=sum(wave.ticks for wave in waves),
        total_enemy_cost=sum(wave.cost for wave in waves),
        total_budget=sum(wave.budget for wave in waves),
        mean_ms=sum(elapsed) / len(elapsed),
        max_ms=max(elapsed),
        waves=waves,
    )
