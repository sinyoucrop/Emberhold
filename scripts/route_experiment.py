"""首波单塔实验。固定 AI 选出的兵种和顺序，只改变行军路线。"""

from dataclasses import dataclass

from emberhold.agent import gates, plan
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


def main() -> None:
    """复现大纲中的两处狙击塔位，列出首波损血差。"""
    for cell in ((4, 6), (4, 12)):
        trial = compare_routes(cell)
        print(
            f"{trial.tower} {trial.cell} | 智能选路 {describe_route(trial.team)} 损血 {trial.damage}"
            f" | 最短路 {describe_route(trial.direct)} 损血 {trial.direct_damage}"
            f" | 差值 {trial.gain:+d}"
        )


if __name__ == "__main__":
    main()
