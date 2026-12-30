"""批量比较随机场景下的预设布防，生成 Excel 可读的中文 CSV。"""

import argparse
import csv
from dataclasses import astuple
from pathlib import Path

from emberhold.config import ALL_MAP_SPECS, CITADEL_SPEC, CLASSIC_SPEC, get_map_spec
from emberhold.robustness import MODES, Trial, batch, common_trials, metrics
from scripts.balance import CITADEL_LAYOUTS, LAYOUTS

PRESET_LAYOUTS = {
    CLASSIC_SPEC.key: LAYOUTS,
    CITADEL_SPEC.key: CITADEL_LAYOUTS,
}


def export(rows: list[Trial], folder: Path, mode: str = "full") -> None:
    """只写新目录。两个表都保留不可布置的信息，缺失统计量写为空单元格。"""
    folder.mkdir(parents=True, exist_ok=False)
    with (folder / "scenario_details.csv").open("w", encoding="utf-8-sig", newline="") as file:
        out = csv.writer(file)
        out.writerow(
            ["模式", "布局", "场景种子", "剩余生命", "波数", "每波规划毫秒", "不可布置原因"]
        )
        for r in rows:
            out.writerow(
                [
                    mode,
                    r.layout,
                    r.seed,
                    r.hp,
                    r.waves if r.hp is not None else None,
                    r.mean_ms,
                    r.reason,
                ]
            )
    with (folder / "scenario_summary.csv").open("w", encoding="utf-8-sig", newline="") as file:
        out = csv.writer(file)
        out.writerow(
            [
                "模式",
                "范围",
                "布局",
                "场景数",
                "可布置数",
                "胜局",
                "可用率",
                "有效胜率",
                "全场景成功率",
                "平均生命",
                "生命标准差",
                "平均失守波次",
                "每波规划毫秒",
            ]
        )
        for label, sample in [("全部", rows), ("共同可用", common_trials(rows))]:
            for name in dict.fromkeys(r.layout for r in rows):
                stats = metrics([r for r in sample if r.layout == name])
                out.writerow([mode, label, name, *astuple(stats)])


def main(argv: list[str] | None = None) -> None:
    """每个布局在相同的连续种子上评测。已有输出目录一律拒绝覆盖。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-seed", type=int, default=1000, help="首个非负场景种子")
    parser.add_argument("--count", type=int, default=30, help="连续种子个数")
    parser.add_argument(
        "--map",
        choices=tuple(s.key for s in ALL_MAP_SPECS),
        default=CLASSIC_SPEC.key,
        help="评测地图：pass（灰壁关隘，默认）或 citadel（余烬中庭）",
    )
    parser.add_argument("--layouts", nargs="+", help="默认使用所选地图的全部预设")
    parser.add_argument(
        "--output", type=Path, default=Path("reports/scenarios"), help="新建输出目录"
    )
    parser.add_argument(
        "--mode", choices=MODES, default="full", help="经典地形、仅随机地形或完整随机场景"
    )
    args = parser.parse_args(argv)
    if args.start_seed < 0 or args.count < 1:
        parser.error("起始种子不能为负，场景数必须大于零")
    if args.output.exists():
        parser.error("输出目录已存在，请更换 --output")
    spec = get_map_spec(args.map)
    preset_layouts = PRESET_LAYOUTS[spec.key]
    if args.layouts:
        unknown = [name for name in args.layouts if name not in preset_layouts]
        if unknown:
            parser.error(f"地图 {spec.key} 不存在预设布局：{', '.join(unknown)}")
    layouts = {name: preset_layouts[name] for name in args.layouts or preset_layouts}
    rows = batch(
        layouts,
        range(args.start_seed, args.start_seed + args.count),
        mode=args.mode,
        map_key=spec.key,
    )
    try:
        export(rows, args.output, args.mode)
    except OSError as exc:
        parser.error(str(exc))
    print(f"已导出 {spec.name}（{spec.key}）{len(rows)} 组评测至 {args.output}")


if __name__ == "__main__":
    main()
