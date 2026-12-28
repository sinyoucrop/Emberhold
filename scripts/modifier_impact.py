"""按布局和随机地图配对，每次只关闭一个已经遭遇的词条，比较整局结果。"""

import argparse
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean

from emberhold.config import HP, MAX_PLANS, TOWERS
from emberhold.modifiers import NONE_MODIFIER, get_modifier, roll_modifiers
from emberhold.rules import build_error
from emberhold.runner import run_match
from emberhold.terrain import generate_map
from scripts.balance import LAYOUTS


@dataclass
class Pair:
    """同图同布局的一组逐波损血。wave 从 1 起算，提前失守后不补零。"""

    seed: int
    layout: str
    wave: int
    modifier: str
    original: list[int]
    without: list[int]


def compare(seed: int, layout: str, limit: int = MAX_PLANS) -> tuple[list[Pair], str]:
    """返回原局与逐次移除词条的对照及跳过原因。非法种子、布局名或搜索上限抛 ValueError。

    先校验整条购买队列的空间约束，使成对样本不受购买进度影响。双方都从第一波
    重新结算，保留后续收入、购买和提前失守的差异。规划或结算异常直接向上传递。
    """
    if layout not in LAYOUTS or type(limit) is not int or limit < 1:
        raise ValueError("请指定预设布局和正整数搜索上限")
    terrain = generate_map(seed)
    spec = LAYOUTS[layout]
    board = {}
    for kind, x, y in spec:
        error = build_error(board, TOWERS[kind].cost, (x, y), kind, terrain)
        if error:
            return [], f"({x}, {y}) {error}"
        board[x, y] = kind

    def play(sequence):
        battles = run_match(
            spec, terrain=terrain, modifiers=sequence, seed=seed, limit=limit, record=False
        )
        return [b.result.damage for b in battles]

    mods = roll_modifiers(seed)
    original = play(mods)
    pairs = []
    for i, mod in enumerate(mods[: len(original)]):
        if mod.is_none:
            continue
        without = play((*mods[:i], NONE_MODIFIER, *mods[i + 1 :]))
        pairs.append(Pair(seed, layout, i + 1, mod.key, original, without))
    return pairs, ""


def summarize(pairs: Sequence[Pair]) -> list[dict]:
    """按布局、词条汇总已配对的整局结果。生命差为原局减去关闭词条后的剩余生命。"""
    groups = defaultdict(list)
    for pair in pairs:
        groups[pair.layout, pair.modifier].append((HP - sum(pair.original), HP - sum(pair.without)))
    return [
        {
            "layout": layout,
            "modifier": key,
            "samples": len(rows),
            "wins": sum(a > 0 for a, b in rows),
            "wins_without": sum(b > 0 for a, b in rows),
            "win_to_loss": sum(a > 0 == b for a, b in rows),
            "loss_to_win": sum(a == 0 < b for a, b in rows),
            "hp_delta": mean(a - b for a, b in rows),
        }
        for (layout, key), rows in sorted(groups.items())
    ]


def main(argv: Sequence[str] | None = None) -> None:
    """从 start 连续取 seeds 张地图，打印分组结果。可选 JSON 只新建，参数错误退出 2。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=int, default=1000)
    parser.add_argument("--seeds", type=int, default=5)
    parser.add_argument("--layouts", nargs="+", choices=LAYOUTS, default=["机枪", "双狙", "远程"])
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    if args.seeds < 1 or len(set(args.layouts)) != len(args.layouts):
        parser.error("地图数应为正整数，布局不可重复")
    pairs = []
    skipped = []
    for seed in range(args.start, args.start + args.seeds):
        for name in args.layouts:
            rows, reason = compare(seed, name)
            if reason:
                skipped.append(dict(seed=seed, layout=name, reason=reason))
                print(f"跳过 {seed} {name} {reason}")
            pairs.extend(rows)
    summary = summarize(pairs)
    print(f"共 {len(pairs)} 对，跳过 {len(skipped)} 个地图与布局组合")
    for row in summary:
        n = row["samples"]
        print(
            f"{row['layout']} {get_modifier(row['modifier']).name}  原局胜 {row['wins']}/{n}"
            f"  关闭后胜 {row['wins_without']}/{n}  胜转负 {row['win_to_loss']}"
            f"  负转胜 {row['loss_to_win']}  平均剩余生命差 {row['hp_delta']:+.2f}"
        )
    if args.json:
        try:
            with args.json.open("x", encoding="utf-8") as stream:
                json.dump(
                    dict(summary=summary, skipped=skipped, pairs=[asdict(p) for p in pairs]),
                    stream,
                    ensure_ascii=False,
                    indent=2,
                )
        except OSError as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
