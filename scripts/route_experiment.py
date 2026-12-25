"""首波单塔实验。固定 AI 选出的兵种和顺序，只改变行军路线。"""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass

from emberhold.agent import describe, gates, plan
from emberhold.config import HP, START, TOWERS, Cell, Team
from emberhold.rules import build_error, validate
from emberhold.simulation import Field


@dataclass(frozen=True)
class Trial:
    """一次对照的两支队伍按下标一一对应，步数不含起点。"""

    cell: Cell
    tower: str
    team: Team
    direct: Team
    damage: int
    direct_damage: int

    @property
    def gain(self) -> int:
        """正数表示智能选路比同编队走最短路多造成的炉心损血。"""
        return self.damage - self.direct_damage


def compare_routes(cell: Cell, kind: int = 1) -> Trial:
    """只在指定格建一座攻击塔，用同一防线、波次和初始生命复算两队。

    战报备选可能更换兵种，因此这里独立选取最短路，等长时按路径字典序决定。
    非法塔型或位置拒绝试算，预演与实战不一致时停止实验。
    """
    if type(kind) is not int or not 0 <= kind < len(TOWERS) or not TOWERS[kind].damage:
        raise ValueError("请选择攻击塔")
    error = build_error({}, START, cell, kind)
    if error:
        raise ValueError(f"{cell}：{error}")
    board = {cell: kind}
    decision = plan(board, 0, HP)
    field = Field(board)
    shortest = min(field.routes(), key=lambda path: (len(path), path))
    direct = tuple((unit, shortest) for unit, _ in decision.team)
    validate(board, 0, direct)
    actual = field.simulate(decision.team, record=True, hp=HP)
    if actual.damage != decision.forecast:
        raise RuntimeError(f"{cell} 预演与实战损血不一致")
    baseline = field.simulate(direct, record=True, hp=HP)
    return Trial(cell, TOWERS[kind].name, decision.team, direct, actual.damage, baseline.damage)


def describe_route(team: Team) -> str:
    """展示入口与每名士兵的步数，保留分路时的不同长度。"""
    steps = "/".join(str(len(path) - 1) for _, path in team)
    return f"{gates(team)} {steps} 步"


def run_trials(cells: Sequence[Cell], *, all_towers: bool = False) -> list[Trial]:
    """按输入顺序逐格测试，每次只建一座塔。比较塔型时允许 AI 重新选兵。"""
    kinds = [i for i, tower in enumerate(TOWERS) if tower.damage] if all_towers else [1]
    return [compare_routes(cell, kind) for cell in cells for kind in kinds]


def main(argv: Sequence[str] | None = None) -> None:
    """默认复现大纲中的两处狙击塔位，也可以指定坐标做塔型对照。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cell",
        type=int,
        nargs=2,
        action="append",
        metavar=("X", "Y"),
        help="按列、行指定塔位，可多次传入，每个位置单独试验",
    )
    parser.add_argument("--all-towers", action="store_true", help="同一位置依次测试所有攻击塔")
    args = parser.parse_args(argv)
    cells = [(x, y) for x, y in args.cell] if args.cell else [(4, 6), (4, 12)]
    try:
        trials = run_trials(cells, all_towers=args.all_towers)
    except ValueError as exc:
        parser.error(str(exc))
    for trial in trials:
        print(
            f"{trial.tower} {trial.cell} | {describe(trial.team)}"
            f" | 智能选路 {describe_route(trial.team)} 损血 {trial.damage}"
            f" | 最短路 {describe_route(trial.direct)} 损血 {trial.direct_damage}"
            f" | 差值 {trial.gain:+d}"
        )


if __name__ == "__main__":
    main()
