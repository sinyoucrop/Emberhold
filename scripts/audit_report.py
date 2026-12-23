"""离线战报审计脚本。读取并复算校验战报 JSON，输出文本摘要或结构化 JSON。"""

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from emberhold.config import BUDGET, HP
from emberhold.reports import load
from emberhold.stats import MatchSummary, summarize_match


def _status_code(summary: MatchSummary) -> str:
    """将整局完成态与胜负标志映射为机器可读状态码。"""
    if summary.won:
        return "won"
    if summary.complete:
        return "defeat"
    return "partial"


def _status_label(summary: MatchSummary) -> str:
    """返回面向中文终端展示的对局结果标签。"""
    return {
        "won": "六波通关",
        "defeat": "炉心失守",
        "partial": "局部对局",
    }[_status_code(summary)]


def audit_report(path: Path | str) -> MatchSummary:
    """读取、校验并聚合指定战报 JSON。

    输入为 reports.save() 生成的 UTF-8 JSON 文件路径。底层依次执行
    reports.load()（结构、严格类型、防线连通、编队合法性与确定性重算一致校验）
    和 stats.summarize_match()（波次范围与生命链校验）。本函数纯只读。
    文件不可读或为目录时抛出 OSError；编码、JSON、规则或数值不一致时抛出
    ValueError（UnicodeDecodeError 与 json.JSONDecodeError 均继承自 ValueError）。
    """
    return summarize_match(load(path))


def summary_to_dict(summary: MatchSummary, source: Path | str) -> dict[str, object]:
    """将 MatchSummary 转为可直接 JSON 序列化的字典，附加来源路径与状态码。"""
    return {
        "source": str(source),
        "status": _status_code(summary),
        "summary": asdict(summary),
    }


def format_report(
    summary: MatchSummary,
    source: Path | str,
    *,
    show_towers: bool = False,
) -> str:
    """渲染人类可读的中文审计摘要。

    文本模式默认省略数量为 0 的兵种；show_towers=True 时附加各波按 (行, 列)
    升序排列的单塔输出明细（含路障与未开火塔，计数为 0）。单塔伤害口径与
    TowerStat.damage 一致，即 Frame.shots 的标称命中伤害之和（含过杀）。
    """
    lines = [
        f"战报来源：{source}",
        f"对局结果：{_status_label(summary)}",
        f"波次进度：{summary.waves_cleared} / {summary.waves_played}（总波次上限 {len(BUDGET)}）",
        f"终局炉心：{summary.final_hp} / {HP}",
        (
            f"累计战果：损血 {summary.total_damage} | 击杀 {summary.total_kills}"
            f" | 突破 {summary.total_leaks} | 拍数 {summary.total_ticks}"
        ),
        (
            f"预算投入：{summary.total_enemy_cost} / {summary.total_budget}"
            f" | 规划耗时均值 {summary.mean_ms:.1f} ms | 最长 {summary.max_ms} ms"
        ),
        "",
        "逐波明细：",
    ]
    for wave in summary.waves:
        units = "、".join(
            f"{name}×{count}" for name, count in wave.unit_counts.items() if count > 0
        )
        gates = "、".join(wave.gates)
        lines.append(
            f"  第 {wave.wave} 波 | 炉心 {wave.hp_before}->{wave.hp_after}"
            f" | 损血 {wave.damage}（预演 {wave.forecast} / 备选 {wave.alternative}）"
            f" | 击杀 {wave.kills} 突破 {wave.leaks} 拍数 {wave.ticks}"
            f" | 投入 {wave.cost}/{wave.budget} | 入口 {gates or '无'} | 兵种 {units or '无'}"
            f" | 推演 {wave.evaluated} 次 {wave.ms} ms"
        )
        if show_towers:
            if not wave.towers:
                lines.append("    单塔明细：本波无建筑")
            else:
                for tower in wave.towers:
                    lines.append(
                        f"    - {tower.name} {tower.cell}："
                        f"开火 {tower.shots} 次 | 标称伤害 {tower.damage} | 击杀 {tower.kills}"
                    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口。返回 0 表示校验通过，1 表示战报读写或校验失败，2 表示参数错误。"""
    parser = argparse.ArgumentParser(
        prog="python -m scripts.audit_report",
        description="读取并校验余烬要塞战报 JSON，输出确定性复盘校验与统计摘要。",
    )
    parser.add_argument("path", type=Path, help="由 reports.save() 生成的战报 JSON 文件路径")
    parser.add_argument(
        "--json", action="store_true", help="以 JSON 格式输出审计摘要（始终包含单塔明细）"
    )
    parser.add_argument("--towers", action="store_true", help="文本模式下附加各波单塔输出明细")
    args = parser.parse_args(argv)
    try:
        summary = audit_report(args.path)
    except (OSError, ValueError) as exc:
        print(f"战报审计失败（{args.path}）：{exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(summary_to_dict(summary, args.path), ensure_ascii=False, indent=2))
    else:
        print(format_report(summary, args.path, show_towers=args.towers))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
