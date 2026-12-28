"""对比攻城 AI 在关闭与开启协同战术（分兵/错峰/射程外集结）下的伤害与耗时。"""

import argparse
from dataclasses import dataclass

from emberhold.agent import Decision, plan, tactics_tags
from emberhold.config import CITADEL_SPEC, CLASSIC_SPEC, HP, TOWERS, MapSpec
from emberhold.modifiers import roll_modifiers
from emberhold.rules import build_error
from emberhold.runner import random_layout
from emberhold.terrain import generate_map


@dataclass(frozen=True)
class TacticsTrial:
    """同一地图、布防、波次与词条下，关闭与开启协同战术的成对规划对照。"""

    map_key: str
    seed: int
    wave: int
    baseline: Decision
    tactical: Decision
    tags: tuple[str, ...]


def compare_tactics(
    spec: MapSpec,
    *,
    start: int = 1,
    seeds: int = 12,
    waves: tuple[int, ...] = (2, 3, 4, 5),
    limit: int | None = None,
) -> list[TacticsTrial]:
    """在指定地图与连续种子下生成随机布防，成对对比 use_tactics=False 与 True。"""
    trials: list[TacticsTrial] = []
    plan_limit = spec.max_plans if limit is None else limit
    tower_count = 8 if spec.key == CLASSIC_SPEC.key else 14

    for seed in range(start, start + seeds):
        terrain = generate_map(seed, spec=spec)
        mods = roll_modifiers(seed, waves=len(spec.budget))
        queue = list(random_layout(seed, count=tower_count, allow_barricade=True, terrain=terrain))
        board: dict[tuple[int, int], int] = {}
        cash = spec.start_cash
        for w in range(len(spec.budget)):
            while queue and cash >= TOWERS[queue[0][0]].cost:
                kind, x, y = queue.pop(0)
                if not build_error(board, cash, (x, y), kind, terrain=terrain):
                    board[x, y] = kind
                    cash -= TOWERS[kind].cost
            if w in waves:
                mod = mods[w]
                base = plan(
                    board,
                    w,
                    HP,
                    limit=plan_limit,
                    terrain=terrain,
                    modifier=mod,
                    seed=seed,
                    use_tactics=False,
                )
                tact = plan(
                    board,
                    w,
                    HP,
                    limit=plan_limit,
                    terrain=terrain,
                    modifier=mod,
                    seed=seed,
                    use_tactics=True,
                )
                trials.append(
                    TacticsTrial(
                        map_key=spec.key,
                        seed=seed,
                        wave=w + 1,
                        baseline=base,
                        tactical=tact,
                        tags=tactics_tags(tact.team, spec),
                    )
                )
            if w + 1 < len(spec.budget):
                cash += spec.income + mods[w].effective_bonus_income(spec)
    return trials


def summarize_trials(name: str, trials: list[TacticsTrial]) -> str:
    """汇总成对对照实验的平均损血、胜负分布、战术触发率与耗时。"""
    n = len(trials)
    if not n:
        return f"{name}: 0 个样本"
    base_avg = sum(t.baseline.forecast for t in trials) / n
    tact_avg = sum(t.tactical.forecast for t in trials) / n
    higher = sum(t.tactical.forecast > t.baseline.forecast for t in trials)
    equal = sum(t.tactical.forecast == t.baseline.forecast for t in trials)
    lower = sum(t.tactical.forecast < t.baseline.forecast for t in trials)
    split_cnt = sum("多门分兵" in t.tags or "分路规避" in t.tags for t in trials)
    stagger_cnt = sum("错峰防溅射" in t.tags for t in trials)
    rally_cnt = sum("射程外集结" in t.tags for t in trials)
    base_ms = sum(t.baseline.ms for t in trials) / n
    tact_ms = sum(t.tactical.ms for t in trials) / n
    return (
        f"{name} ({n} 局): 基线均值 {base_avg:.2f} -> 协同均值 {tact_avg:.2f} "
        f"(提升 {higher} / 持平 {equal} / 降低 {lower}) | "
        f"分兵 {split_cnt}, 错峰 {stagger_cnt}, 集结 {rally_cnt} | "
        f"耗时 {base_ms:.1f}ms -> {tact_ms:.1f}ms"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="批量对比协同战术对攻城 AI 伤害与耗时的影响。")
    parser.add_argument("--start", type=int, default=1, help="起始随机种子。")
    parser.add_argument("--seeds", type=int, default=15, help="每张地图评测的种子数量。")
    args = parser.parse_args(argv)

    for spec in (CLASSIC_SPEC, CITADEL_SPEC):
        trials = compare_tactics(spec, start=args.start, seeds=args.seeds)
        print(summarize_trials(f"{spec.name} ({spec.size}×{spec.size})", trials))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
