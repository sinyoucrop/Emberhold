"""同一防线、相同推演次数上限，比较束搜索和加入遗传优化后的单波伤害。"""

import argparse
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from emberhold.agent import Decision, describe, gates, plan
from emberhold.config import ALL_MAP_SPECS, CLASSIC_SPEC, HP, TOWERS, get_map_spec
from emberhold.modifiers import roll_modifiers
from emberhold.runner import random_layout
from emberhold.simulation import Field
from emberhold.terrain import generate_map


@dataclass(frozen=True)
class Trial:
    """两次搜索使用相同的地图、波次、预算、词条和随机种子。"""

    seed: int
    wave: int
    beam: Decision
    hybrid: Decision
    board: dict[tuple[int, int], int]


def compare(seed: int, *, map_key: str = CLASSIC_SPEC.key) -> Iterator[Trial]:
    """按种子生成一套合法的购买序列。每波单独从满血开始，避免前一波的胜负截断样本。"""
    spec = get_map_spec(map_key)
    terrain = generate_map(seed, spec=spec)
    queue = random_layout(seed, 9, allow_barricade=True, terrain=terrain)
    board = {}
    cash = spec.start_cash
    for w, modifier in enumerate(roll_modifiers(seed, waves=len(spec.budget))):
        while queue and cash >= TOWERS[queue[0][0]].cost:
            kind, x, y = queue.pop(0)
            board[x, y] = kind
            cash -= TOWERS[kind].cost
        cash += spec.income + modifier.effective_bonus_income(spec)
        if w < 2:
            continue
        field = Field(board, terrain=terrain, modifier=modifier)
        pair = []
        for enabled in (False, True):
            decision = plan(
                board,
                w,
                HP,
                limit=spec.max_plans,
                terrain=terrain,
                modifier=modifier,
                seed=seed,
                use_genetic=enabled,
            )
            result = field.simulate(decision.team, record=True, hp=HP)
            if result.damage != decision.forecast or decision.count > spec.max_plans:
                raise RuntimeError(f"种子 {seed} 第 {w + 1} 波校验失败")
            pair.append(decision)
        yield Trial(seed, w + 1, pair[0], pair[1], dict(board))


def main(argv: Sequence[str] | None = None) -> None:
    """输出差异和完整样本统计，包括混合搜索表现较差的情况。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--map",
        choices=tuple(s.key for s in ALL_MAP_SPECS),
        default=CLASSIC_SPEC.key,
        help="评测地图：pass（灰壁关隘，默认）或 citadel（余烬中庭）",
    )
    parser.add_argument("--start", type=int, default=1, help="起始种子")
    parser.add_argument("--seeds", type=int, default=50, help="连续测试的种子数量")
    args = parser.parse_args(argv)
    if args.seeds < 1:
        parser.error("--seeds 至少为 1")
    spec = get_map_spec(args.map)
    wins = ties = losses = beam_damage = hybrid_damage = 0
    for seed in range(args.start, args.start + args.seeds):
        for trial in compare(seed, map_key=spec.key):
            before, after = trial.beam.forecast, trial.hybrid.forecast
            beam_damage += before
            hybrid_damage += after
            wins += int(after > before)
            ties += int(after == before)
            losses += int(after < before)
            if after != before:
                print(
                    f"种子 {seed} 第 {trial.wave} 波  {before} → {after}  "
                    f"{gates(trial.hybrid.team, spec)}  {describe(trial.hybrid.team)}"
                )
    n = wins + ties + losses
    print(
        f"{spec.name}（{spec.key}）：{n} 个单波局面，每次最多 {spec.max_plans} 队。"
        f"混合搜索提高 {wins}，持平 {ties}，降低 {losses}。"
    )
    print(f"平均炉心损血：束搜索 {beam_damage / n:.2f}，束搜索加遗传优化 {hybrid_damage / n:.2f}。")


if __name__ == "__main__":
    main()
