"""战报复盘视图的数据组装与时间轴定位辅助。纯只读消费 stats 聚合，不依赖 pygame。"""

from dataclasses import dataclass
from typing import NamedTuple

from .reports import Battle
from .stats import MatchSummary, TowerStat, WaveSummary, summarize_match


class TowerRankRow(NamedTuple):
    """单塔排行条目，附加占全波标称输出比例与相对最高输出塔的进度条宽度比例。"""

    stat: TowerStat
    damage_share: float
    bar_ratio: float


class TickMarker(NamedTuple):
    """回放时间轴上的关键事件标记，仅收录发生击杀或炉心突破的拍号。"""

    tick: int
    kills: int
    leak_damage: int
    shots: int


@dataclass(frozen=True)
class WaveAnalytics:
    """复盘统计面板与时间轴共用的单波/整局只读数据快照。"""

    wave_summary: WaveSummary
    match_summary: MatchSummary
    ranked_towers: tuple[TowerRankRow, ...]
    total_tower_damage: int
    total_shots: int
    timeline_markers: tuple[TickMarker, ...]


def build_wave_analytics(history: list[Battle], wave_index: int) -> WaveAnalytics:
    """汇总当前整局趋势、指定波次的单塔输出排行以及回放时间轴关键拍标记。

    规则依据与边界说明：
    - 底层直接调用 emberhold.stats.summarize_match(history)，保证单塔标称伤害
      （含过杀）、击杀数、突破数与离线审计脚本口径完全一致。
    - ranked_towers 按 (攻击塔优先于路障, 标称伤害降序, 击杀降序, 开火降序, (行, 列) 升序) 排序，
      保留路障与零开火防塔以便完整对照。
    - wave_index 越界或非整数时抛出 ValueError；本函数纯只读，不修改 history。
    """
    if type(wave_index) is not int or not 0 <= wave_index < len(history):
        raise ValueError(f"波次索引无效: {wave_index!r}")

    match_summary = summarize_match(history)
    wave_summary = match_summary.waves[wave_index]

    ordered = sorted(
        wave_summary.towers,
        key=lambda t: (t.tower_id == 3, -t.damage, -t.kills, -t.shots, t.cell[::-1]),
    )
    total_damage = sum(t.damage for t in ordered)
    max_damage = max((t.damage for t in ordered), default=0)
    total_shots = sum(t.shots for t in ordered)

    ranked_towers = tuple(
        TowerRankRow(
            stat=stat,
            damage_share=(stat.damage / total_damage) if total_damage > 0 else 0.0,
            bar_ratio=(stat.damage / max_damage) if max_damage > 0 else 0.0,
        )
        for stat in ordered
    )

    markers: list[TickMarker] = []
    for tick, frame in enumerate(history[wave_index].result.frames):
        kills = sum(1 for shot in frame.shots if shot[-1])
        leak_damage = sum(hit for _, hit in frame.events)
        if kills > 0 or leak_damage > 0:
            markers.append(
                TickMarker(
                    tick=tick,
                    kills=kills,
                    leak_damage=leak_damage,
                    shots=len(frame.shots),
                )
            )

    return WaveAnalytics(
        wave_summary=wave_summary,
        match_summary=match_summary,
        ranked_towers=ranked_towers,
        total_tower_damage=total_damage,
        total_shots=total_shots,
        timeline_markers=tuple(markers),
    )


def seek_tick_from_x(mouse_x: int, bar_x: int, bar_width: int, total_frames: int) -> int:
    """将时间轴进度条上的水平像素坐标映射为合法逻辑拍索引 [0, total_frames - 1]。

    当总拍数小于等于 1 或进度条宽度无效时返回 0；超出进度条左右边缘的坐标会被
    安全钳制到首拍或末拍，避免索引越界。
    """
    if total_frames <= 1 or bar_width <= 0:
        return 0
    ratio = (mouse_x - bar_x) / bar_width
    clamped = max(0.0, min(1.0, ratio))
    return min(total_frames - 1, round(clamped * (total_frames - 1)))
