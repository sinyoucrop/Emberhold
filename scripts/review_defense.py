"""从本地 JSON 战报导出逐波拆塔实验。默认保留原进攻指令，--replan 可让 AI 重新规划。"""

import argparse
import csv
from collections.abc import Sequence
from pathlib import Path

from emberhold.agent import describe, gates
from emberhold.config import TOWERS, get_map_spec, normalize_order
from emberhold.defense_review import DefenseReview, Outcome, Removal
from emberhold.reports import load
from emberhold.terrain import build_map, default_map

Row = dict[str, int | str | None]


def changes(actual: Outcome, alternate: Outcome) -> str:
    """区分攻城方重选编队、入口、行走路径和时序。按士兵编号对齐指令。"""
    old = [normalize_order(item) for item in actual.team]
    new = [normalize_order(item) for item in alternate.team]
    labels = []
    if [o.kind for o in old] != [o.kind for o in new]:
        labels.append("编队")
    if {o.path[0] for o in old} != {o.path[0] for o in new}:
        labels.append("入口集合")
    if [o.path for o in old] != [o.path for o in new]:
        labels.append("路线序列")
    if any(o.delay or o.rally or o.gate for o in old + new) and [
        (o.delay, o.rally, o.gate) for o in old
    ] != [(o.delay, o.rally, o.gate) for o in new]:
        labels.append("时序")
    return "、".join(labels) or "指令相同"


def experiment_row(review: DefenseReview, item: Removal, wave: int, rank: int) -> Row:
    """每行记录一次独立移除。未运行重新规划时相应列留空，以区别于零损血。"""
    spec = review.terrain.spec
    actual = item.actual
    other = review.cached(item.cell)
    return {
        "地图": spec.name,
        "种子": review.seed,
        "波次": wave,
        "词条": review.modifier.name,
        "战前生命": review.hp,
        "原指令损血差排名": rank,
        "建筑": TOWERS[item.kind].name,
        "列": item.cell[0],
        "行": item.cell[1],
        "实战入口": gates(actual.team, spec),
        "实战编队": describe(actual.team),
        "实战突破": actual.leaks,
        "实战损血": actual.damage,
        "原指令突破": item.fixed.leaks,
        "原指令损血": item.fixed.damage,
        "原指令损血差": item.delta,
        "重算入口": gates(other.team, spec) if other else None,
        "重算编队": describe(other.team) if other else None,
        "重算突破": other.leaks if other else None,
        "重算损血": other.damage if other else None,
        "重算损血差": other.damage - actual.damage if other else None,
        "重算变化": changes(actual, other) if other else None,
    }


def analyze(
    path: Path, *, wave: int | None = None, replan: bool = False, top: int | None = None
) -> list[Row]:
    """先校验完整战报。筛选单波时依然还原此前各波防线，支持两张地图及自定义岩石。"""
    history = load(path)
    if wave is not None and not 1 <= wave <= len(history):
        raise ValueError(f"波次应在 1 到 {len(history)} 之间")
    if top is not None and top < 1:
        raise ValueError("每波导出数量应为正整数")
    first = history[0]
    spec = get_map_spec(first.map_key, first.difficulty)
    terrain = (
        default_map(spec)
        if first.rocks is None
        else build_map(first.rocks, seed=first.seed, spec=spec)
    )
    rows = []
    for index in range(len(history)):
        if wave is not None and wave != index + 1:
            continue
        review = DefenseReview(history, index, terrain)
        for rank, item in enumerate(review.rows[:top], 1):
            if replan:
                review.replan(item.cell)
            rows.append(experiment_row(review, item, index + 1, rank))
    return rows


def save_csv(path: Path, rows: Sequence[Row]) -> None:
    """使用带 BOM 的 UTF-8，便于在 Windows 电子表格软件中打开。"""
    if not rows:
        raise ValueError("所选战报波次没有建筑可分析")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="已保存的战报 JSON 文件")
    parser.add_argument("--wave", type=int, help="仅显示指定波次，从 1 开始")
    parser.add_argument("--top", type=int, help="每波仅分析原指令损血差最高的前 N 座")
    parser.add_argument("--replan", action="store_true", help="对筛选后的每座建筑重新选兵选路")
    parser.add_argument("--csv", type=Path, help="将对照结果写入新 CSV 文件")
    args = parser.parse_args(argv)
    if args.csv and args.csv.exists():
        parser.error("输出文件已存在，请更换文件名")
    try:
        rows = analyze(args.report, wave=args.wave, replan=args.replan, top=args.top)
        if args.csv:
            save_csv(args.csv, rows)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    if not rows:
        print("所选波次没有建筑可分析")
        return
    for row in rows:
        line = (
            f"第{row['波次']}波  {row['建筑']} ({row['列']},{row['行']})"
            f"  实战 {row['实战损血']}  移除后原指令 {row['原指令损血']}"
        )
        if args.replan:
            line += f"  重算 {row['重算损血']}  {row['重算变化']}"
        print(line)
    print(f"共 {len(rows)} 次独立移除实验，损血差不可累加。")


if __name__ == "__main__":
    main()
