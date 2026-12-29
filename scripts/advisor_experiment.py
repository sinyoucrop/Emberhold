"""离线验证布防建议。每个测试局面分别交给存钱、随机同价、推荐三个策略。"""

import argparse
import csv
import random
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean

from emberhold.advisor import (
    DEFAULT_SITES,
    PAIR_LIMIT,
    Advisor,
    Placement,
    preview_purchase,
)
from emberhold.agent import plan
from emberhold.config import ALL_MAP_SPECS, HP, MAP_SPECS, Board, MapSpec
from emberhold.modifiers import roll_modifiers
from emberhold.rules import build_error, validate
from emberhold.runner import random_layout
from emberhold.simulation import Field
from emberhold.terrain import MapLayout, generate_map


@dataclass(frozen=True)
class ComparisonRow:
    """同一局面的配对样本。三列损血都来自独立运行的正式攻城规划器。"""

    map_key: str
    seed: int
    wave: int
    modifier: str
    existing: str
    cash: int
    suggestion: str
    control: str
    spent: int
    drill_mean_before: float
    drill_mean_after: float
    hold_damage: int
    control_damage: int
    advised_damage: int

    @property
    def improvement(self) -> int:
        return self.control_damage - self.advised_damage


def describe_builds(builds: tuple[Placement, ...]) -> str:
    """坐标按列、行输出；空列表表示保留金币，便于区分空样本。"""
    return "、".join(f"{p.name}{p.cell}" for p in builds) or "存钱"


def random_control(
    advisor: Advisor, builds: tuple[Placement, ...], seed: int
) -> tuple[Placement, ...]:
    """只随机落点。保留购买类型、数量和花费，逐步复查合法性。

    局部贪心可能使第二座无处可建，回溯至第一座继续。允许抽中推荐位置，
    避免对照组人为排除好位置。只处理参谋可能返回的零至两座。
    """
    if not builds:
        return ()
    if len(builds) > 2:
        raise ValueError("对照仅支持一至两座建筑")
    terrain = advisor.drill.terrain
    cells = sorted(terrain.buildable - advisor.board.keys())
    rng = random.Random(seed)
    rng.shuffle(cells)

    def search(board: Board, cash: int, i: int) -> tuple[Placement, ...] | None:
        if i == len(builds):
            return ()
        kind = builds[i].kind
        for cell in cells:
            if build_error(board, cash, cell, kind, terrain):
                continue
            item = Placement(cell, kind)
            rest = search(board | {cell: kind}, cash - item.cost, i + 1)
            if rest is not None:
                return (item, *rest)
        return None

    result = search(advisor.board, advisor.cash, 0)
    if result is None:
        raise RuntimeError("找不到同价方案，请检查推荐方案的合法性")
    return result


def opening(terrain: MapLayout, wave: int, seed: int) -> tuple[Board, int]:
    """构造独立的第 wave 波样本（零基），预留至少初始经费供新增布防。

    只花前面各波的基础收入，按随机购买序列建造已有塔。不假定真实对局
    一定能到达这波，忽略前序额外悬赏，统一以满血开始评估。
    """
    spec = terrain.spec
    allowance = wave * spec.income
    board: Board = {}
    if wave:
        steps = random_layout(seed, count=2 * wave, terrain=terrain)
        for kind, x, y in steps:
            item = Placement((x, y), kind)
            if item.cost > allowance:
                break
            board, allowance = preview_purchase(board, allowance, (item,), terrain)
    return board, spec.start_cash + allowance


def actual_damage(board: Board, advisor: Advisor, seed: int) -> int:
    """建议确定后才调用正式 AI。每组单独重算路线和编队，并对拍实际结算。"""
    drill = advisor.drill
    decision = plan(
        board,
        drill.wave,
        drill.hp,
        terrain=drill.terrain,
        modifier=drill.modifier,
        seed=seed,
    )
    validate(board, drill.wave, decision.team, drill.terrain, drill.modifier)
    result = Field(board, drill.terrain, drill.modifier).simulate(
        decision.team, record=True, hp=drill.hp
    )
    if decision.forecast != result.damage:
        raise RuntimeError(f"种子 {seed} 的预演与实战损血不一致")
    return result.damage


def run_case(
    spec: MapSpec,
    seed: int,
    wave: int,
    *,
    sites: int = DEFAULT_SITES,
    pair_limit: int = PAIR_LIMIT,
    economy: bool = False,
) -> ComparisonRow:
    """面向命令行的波次从 1 开始。每组对照共用地图、词条与攻城随机种子。"""
    if type(wave) is not int or not 1 <= wave <= len(spec.budget):
        raise ValueError(f"波次范围为 1 到 {len(spec.budget)}")
    terrain = generate_map(seed, spec=spec)
    modifier = roll_modifiers(seed, len(spec.budget))[wave - 1]
    board, cash = opening(terrain, wave - 1, seed)
    advisor = Advisor(board, cash, wave - 1, HP, terrain=terrain, modifier=modifier)
    choice = advisor.recommend(sites, pair_limit=pair_limit, economy=economy)
    builds = choice.builds if choice else ()
    # 随机对照与已有塔使用不同且稳定的随机流。
    control = random_control(advisor, builds, seed ^ 0x45A9)
    advised, left = preview_purchase(board, cash, builds, terrain)
    random_board, control_left = preview_purchase(board, cash, control, terrain)
    if left != control_left:
        raise RuntimeError("推荐组与随机组花费不一致")
    existing = tuple(Placement(p, k) for p, k in sorted(board.items()))
    return ComparisonRow(
        spec.key,
        seed,
        wave,
        modifier.key,
        describe_builds(existing) if existing else "空地",
        cash,
        describe_builds(builds),
        describe_builds(control),
        cash - left,
        round(advisor.before.mean, 3),
        round(choice.after.mean if choice else advisor.before.mean, 3),
        actual_damage(board, advisor, seed),
        actual_damage(random_board, advisor, seed),
        actual_damage(advised, advisor, seed),
    )


def summary(rows: Sequence[ComparisonRow]) -> str:
    """按同一局面内损血差汇总，保留持平、存钱和变差样本。"""
    if not rows:
        raise ValueError("汇总需要至少一个样本")
    better = sum(row.improvement > 0 for row in rows)
    worse = sum(row.improvement < 0 for row in rows)
    same = len(rows) - better - worse
    saved = sum(row.spent == 0 for row in rows)
    return (
        f"{len(rows)} 个独立局面（建议存钱 {saved} 个）"
        f" | 平均损血：不建 {mean(r.hold_damage for r in rows):.2f}"
        f" / 同价随机 {mean(r.control_damage for r in rows):.2f}"
        f" / 推荐 {mean(r.advised_damage for r in rows):.2f}"
        f" | 相对随机少损血 / 持平 / 多损血：{better} / {same} / {worse}"
    )


def save_csv(path: Path, rows: Sequence[ComparisonRow]) -> None:
    """输出所有配对样本，不覆盖已有实验记录。"""
    if not rows:
        raise ValueError("没有可写入的实验记录")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[*asdict(rows[0]), "improvement"])
        writer.writeheader()
        for row in rows:
            writer.writerow({**asdict(row), "improvement": row.improvement})


def main(argv: Sequence[str] | None = None) -> None:
    """默认运行两张地图的首波和第四波。种子、波次、搜索规模可单独设置。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", choices=[*MAP_SPECS, "all"], default="all")
    parser.add_argument("--start", type=int, default=42, help="起始种子")
    parser.add_argument("--seeds", type=int, default=1, help="连续种子数")
    parser.add_argument("--waves", nargs="+", type=int, default=[1, 4], help="波次，从 1 开始")
    parser.add_argument("--sites", type=int, default=DEFAULT_SITES, help="每类建筑的候选上限")
    parser.add_argument("--single", action="store_true", help="仅允许购买一座建筑")
    parser.add_argument("--economy", action="store_true", help="同失守数时优先每金币收益")
    parser.add_argument("--csv", type=Path, help="配对结果保存至新文件")
    args = parser.parse_args(argv)
    if args.seeds < 1 or args.sites < 1:
        parser.error("种子数和试算位置数必须为正整数")
    if len(set(args.waves)) != len(args.waves):
        parser.error("请勿重复指定相同波次")
    specs = ALL_MAP_SPECS if args.map == "all" else (MAP_SPECS[args.map],)
    if any(not 1 <= w <= len(s.budget) for s in specs for w in args.waves):
        parser.error("波次超出地图范围")
    if args.csv and args.csv.exists():
        parser.error("目标文件已存在，请更换文件名")
    rows = []
    for spec in specs:
        for seed in range(args.start, args.start + args.seeds):
            for wave in args.waves:
                row = run_case(
                    spec,
                    seed,
                    wave,
                    sites=args.sites,
                    pair_limit=0 if args.single else PAIR_LIMIT,
                    economy=args.economy,
                )
                rows.append(row)
                print(
                    f"{spec.name} #{seed} 第{wave}波  {row.suggestion}"
                    f"  不建/同价随机/推荐损血 {row.hold_damage}/{row.control_damage}/{row.advised_damage}"
                )
    print(summary(rows))
    if args.csv:
        try:
            save_csv(args.csv, rows)
        except OSError as exc:
            parser.error(f"写入失败：{exc}")


if __name__ == "__main__":
    main()
