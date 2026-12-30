"""随机场景布防实验。用同一个种子重建地图、波次词条与同分决策。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from statistics import mean, pstdev

from .config import CLASSIC_SPEC, get_map_spec
from .modifiers import roll_modifiers
from .runner import BuildStep, run_match
from .stats import summarize_match
from .terrain import default_map, generate_map

MODES = ("classic", "terrain", "full")


@dataclass(frozen=True)
class Trial:
    """不可布置时保留失败原因，不把缺失的生命值记成零。"""

    layout: str
    seed: int
    hp: int | None = None
    waves: int = 0
    mean_ms: float | None = None
    reason: str = ""


def simulate(
    name: str,
    steps: Sequence[BuildStep],
    seed: int,
    *,
    mode: str = "full",
    map_key: str = CLASSIC_SPEC.key,
) -> Trial:
    """按原顺序购买建筑。静态地形冲突或实际落子失败时记录原因，其余错误向上抛出。"""
    if type(seed) is not int or seed < 0:
        raise ValueError("场景种子必须是非负整数")
    if mode not in MODES:
        raise ValueError("未知场景模式")
    spec = get_map_spec(map_key)
    # 对照组也传入决策种子，避免切换模式同时改变同分方案选择规则。
    terrain = default_map(spec) if mode == "classic" else generate_map(seed, spec=spec)
    modifiers = roll_modifiers(seed, waves=len(spec.budget)) if mode == "full" else None
    try:
        history = run_match(steps, terrain=terrain, modifiers=modifiers, seed=seed)
    except ValueError as exc:
        reason = str(exc)
        if "不可建造" not in reason and "波无法在" not in reason:
            raise
        return Trial(name, seed, reason=reason)
    result = summarize_match(history)
    return Trial(name, seed, result.final_hp, result.waves_played, result.mean_ms)


@dataclass(frozen=True)
class Metrics:
    """比率取 0 到 1；无有效分母的统计量留空。"""

    total: int
    valid: int
    wins: int
    availability: float | None
    win_rate: float | None
    success: float | None
    mean_hp: float | None
    sd_hp: float | None
    loss_wave: float | None
    ms_per_wave: float | None


def metrics(rows: Sequence[Trial]) -> Metrics:
    """汇总单套布防。失守计零血，不可布置只进入总数；规划耗时按波数加权。"""
    hp = [r.hp for r in rows if r.hp is not None]
    losses = [r.waves for r in rows if r.hp == 0]
    timed = [r for r in rows if r.hp is not None and r.mean_ms is not None]
    waves = sum(r.waves for r in timed)
    total, valid, wins = len(rows), len(hp), sum(h > 0 for h in hp)
    return Metrics(
        total,
        valid,
        wins,
        valid / total if total else None,
        wins / valid if valid else None,
        wins / total if total else None,
        mean(hp) if hp else None,
        pstdev(hp) if hp else None,
        mean(losses) if losses else None,
        sum(r.mean_ms * r.waves for r in timed) / waves if waves else None,
    )


def batch(
    layouts: Mapping[str, Sequence[BuildStep]],
    seeds: Sequence[int],
    *,
    mode: str = "full",
    map_key: str = CLASSIC_SPEC.key,
) -> list[Trial]:
    """每个种子下测试全部布局，拒绝重复种子以避免重复加权。"""
    if len(set(seeds)) != len(seeds):
        raise ValueError("场景种子不能重复")
    spec = get_map_spec(map_key)
    return [
        simulate(name, steps, seed, mode=mode, map_key=spec.key)
        for seed in seeds
        for name, steps in layouts.items()
    ]


def common_trials(rows: Sequence[Trial]) -> list[Trial]:
    """只保留所有参评方案均可布置的种子，避免不同布局挑选不同地图。"""
    layouts = {r.layout for r in rows}
    valid = {}
    for r in rows:
        if r.hp is not None:
            valid.setdefault(r.seed, set()).add(r.layout)
    return [r for r in rows if valid.get(r.seed) == layouts]
