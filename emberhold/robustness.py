"""随机场景布防实验。用同一个种子重建地图、波次词条与同分决策。"""

from collections.abc import Sequence
from dataclasses import dataclass

from .modifiers import roll_modifiers
from .runner import BuildStep, run_match
from .stats import summarize_match
from .terrain import generate_map


@dataclass(frozen=True)
class Trial:
    """不可布置时保留失败原因，不把缺失的生命值记成零。"""

    layout: str
    seed: int
    hp: int | None = None
    waves: int = 0
    mean_ms: float | None = None
    reason: str = ""


def simulate(name: str, steps: Sequence[BuildStep], seed: int) -> Trial:
    """按原顺序购买建筑。静态地形冲突或实际落子失败时记录原因，其余错误向上抛出。"""
    if type(seed) is not int or seed < 0:
        raise ValueError("场景种子必须是非负整数")
    terrain = generate_map(seed)
    try:
        history = run_match(steps, terrain=terrain, modifiers=roll_modifiers(seed), seed=seed)
    except ValueError as exc:
        reason = str(exc)
        if "不可建造" not in reason and "波无法在" not in reason:
            raise
        return Trial(name, seed, reason=reason)
    result = summarize_match(history)
    return Trial(name, seed, result.final_hp, result.waves_played, result.mean_ms)
