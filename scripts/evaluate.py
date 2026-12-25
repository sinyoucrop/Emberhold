"""多布局无头批量评测脚本。支持预设布局、自定义蓝图 JSON、随机种子与战报导出。"""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from emberhold.config import BUDGET, HP, MAX_PLANS
from emberhold.runner import (
    BuildStep,
    EvaluationRecord,
    evaluate_layouts,
    load_blueprints,
    random_layout,
)
from scripts.balance import LAYOUTS


def _status_label(record: EvaluationRecord) -> str:
    """将单局结果映射为面向中文终端的状态标签。"""
    if record.summary.won:
        return "六波通关"
    if record.summary.complete:
        return "炉心失守"
    return "局部对局"


def build_aggregate(records: Sequence[EvaluationRecord], *, limit: int) -> dict[str, object]:
    """将批量评测记录汇总为可直接 JSON 序列化的结构化字典。

    包含整体胜率、累计波次、跨局加权单波规划耗时均值与峰值，以及每套方案的完整
    EvaluationRecord（含 MatchSummary 与各波单塔统计）。records 为空时抛出 ValueError。
    """
    if not records:
        raise ValueError("评测记录列表不能为空")
    total_layouts = len(records)
    wins = sum(1 for item in records if item.summary.won)
    all_ms = [wave.ms for item in records for wave in item.summary.waves]
    total_waves = len(all_ms)
    return {
        "limit": limit,
        "total_layouts": total_layouts,
        "wins": wins,
        "win_rate": wins / total_layouts,
        "total_waves": total_waves,
        "mean_ms": sum(all_ms) / total_waves if total_waves else 0.0,
        "max_ms": max(all_ms, default=0),
        "results": [asdict(item) for item in records],
    }


def format_evaluation(records: Sequence[EvaluationRecord], *, limit: int) -> str:
    """渲染人类可读的中文多布局评测报告。

    展示每套方案的来源、终局状态、剩余炉心、通波数、实际建塔数、累计击杀/突破、
    规划耗时以及与 scripts/balance.py 一致的逐波损血与出兵简写；末尾附整体胜率与耗时摘要。
    """
    agg = build_aggregate(records, limit=limit)
    lines = [
        (
            f"评测配置：共 {agg['total_layouts']} 套布防 | 搜索上限 limit={limit}"
            f" | 初始炉心 {HP} | 总波次 {len(BUDGET)}"
        ),
        "",
    ]
    for idx, item in enumerate(records, start=1):
        summary = item.summary
        lines.append(
            f"{idx}. {item.name} [{item.source}] | {_status_label(item)}"
            f" | 炉心 {summary.final_hp}/{HP}"
            f" | 通波 {summary.waves_cleared}/{summary.waves_played}"
            f" | 建塔 {item.built_buildings}/{item.planned_buildings}"
            f" | 击杀 {summary.total_kills} 突破 {summary.total_leaks}"
            f" | 耗时均值 {summary.mean_ms:.1f} ms（峰值 {summary.max_ms} ms）"
        )
        lines.append(f"   逐波损血：{' / '.join(item.pattern)}")
        if item.report_path is not None:
            lines.append(f"   战报文件：{item.report_path}")
    lines.append("")
    lines.append(
        f"总体汇总：通关 {agg['wins']}/{agg['total_layouts']}"
        f"（胜率 {float(agg['win_rate']) * 100:.1f}%）"
        f" | 累计 {agg['total_waves']} 波"
        f" | 单波规划均值 {float(agg['mean_ms']):.1f} ms | 峰值 {agg['max_ms']} ms"
    )
    return "\n".join(lines)


def _collect_layouts(
    args: argparse.Namespace,
) -> tuple[dict[str, list[BuildStep]], dict[str, str]]:
    """按命令行选项顺序组装待评测布局字典及来源映射，拒绝未知预设与重名方案。"""
    if args.random < 0:
        raise ValueError(f"--random 必须为非负整数，实际为 {args.random}")
    if args.buildings < 0:
        raise ValueError(f"--buildings 必须为非负整数，实际为 {args.buildings}")
    if args.limit < 1:
        raise ValueError(f"--limit 必须为正整数，实际为 {args.limit}")

    selected: dict[str, list[BuildStep]] = {}
    sources: dict[str, str] = {}

    def add_entry(name: str, spec: Sequence[BuildStep], source: str) -> None:
        if name in selected:
            raise ValueError(f"待评测方案存在重名：{name}")
        selected[name] = list(spec)
        sources[name] = source

    use_default = not (args.all_presets or args.layouts or args.blueprint or args.random > 0)
    if use_default or args.all_presets:
        for name, spec in LAYOUTS.items():
            add_entry(name, spec, "preset")

    if args.layouts:
        for name in args.layouts:
            if name not in LAYOUTS:
                available = "、".join(LAYOUTS)
                raise ValueError(f"未知预设布局：{name!r}（可选：{available}）")
            if args.all_presets and name in selected:
                continue
            add_entry(name, LAYOUTS[name], "preset")

    for bp_path in args.blueprint:
        for name, spec in load_blueprints(bp_path).items():
            add_entry(name, spec, "blueprint")

    for idx in range(args.random):
        seed = args.seed + idx
        name = f"随机#{idx + 1}(seed={seed})"
        spec = random_layout(seed, count=args.buildings, allow_barricade=args.allow_barricade)
        add_entry(name, spec, "random")

    return selected, sources


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口。返回 0 表示评测成功，1 表示输入/规则/读写错误，2 表示参数语法错误。"""
    parser = argparse.ArgumentParser(
        prog="python -m scripts.evaluate",
        description="无头批量评测余烬要塞布防方案，支持预设、自定义蓝图 JSON、随机种子与战报导出。",
    )
    parser.add_argument(
        "--all-presets",
        action="store_true",
        help="包含 scripts/balance.py 中的全部 9 套预设布防",
    )
    parser.add_argument(
        "--layouts",
        nargs="+",
        metavar="NAME",
        help="按名称筛选要评测的预设布防（如：--layouts 双狙 机枪）",
    )
    parser.add_argument(
        "--blueprint",
        type=Path,
        action="append",
        default=[],
        metavar="PATH",
        help="从 UTF-8 JSON 文件读取自定义布防蓝图（可多次传入）",
    )
    parser.add_argument(
        "--random",
        type=int,
        default=0,
        metavar="N",
        help="追加 N 套确定性随机布防用于批量压力测试（默认 0）",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="随机布防的起始种子，依次递增 seed+0, seed+1, ...（默认 42）",
    )
    parser.add_argument(
        "--buildings",
        type=int,
        default=9,
        help="每套随机布防生成的建筑数量（默认 9）",
    )
    parser.add_argument(
        "--allow-barricade",
        action="store_true",
        help="允许随机布防包含路障（默认仅采样攻击塔）",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=MAX_PLANS,
        help=f"攻城智能体单波最大推演编队数（默认 {MAX_PLANS}）",
    )
    parser.add_argument(
        "--save-reports",
        type=Path,
        default=None,
        metavar="DIR",
        help="将每局标准 15 字段战报 JSON 写入指定目录",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以结构化 JSON 格式输出评测汇总",
    )
    args = parser.parse_args(argv)

    try:
        selected, sources = _collect_layouts(args)
        records = evaluate_layouts(
            selected,
            sources=sources,
            limit=args.limit,
            save_dir=args.save_reports,
        )
    except (OSError, ValueError) as exc:
        print(f"批量评测失败：{exc}", file=sys.stderr)
        return 1

    if args.json:
        payload = build_aggregate(records, limit=args.limit)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(format_evaluation(records, limit=args.limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
