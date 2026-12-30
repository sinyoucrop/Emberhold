"""一键生成双地图全链路消融基准与布防参谋对比的 Markdown 与纯矢量 SVG 报告。"""

import argparse
import html
import json
import math
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean

from emberhold.agent import Decision, plan, tactics_tags
from emberhold.config import CLASSIC_SPEC, HP, MAP_SPECS, TOWERS, MapSpec
from emberhold.modifiers import roll_modifiers
from emberhold.rules import build_error
from emberhold.runner import random_layout
from emberhold.terrain import generate_map
from scripts.advisor_experiment import ComparisonRow, run_case

# 消融实验固定覆盖第 3–6 波（零基 2–5），保证幽影、遗传优化与协同战术全部启用。
ABLATION_WAVES: tuple[int, ...] = (2, 3, 4, 5)
VARIANT_SPECS: tuple[tuple[str, str, str], ...] = (
    ("basic", "基础直攻", "#ff855c"),
    ("beam", "仅束搜索", "#74caff"),
    ("standard", "束搜索+遗传", "#ffc677"),
    ("tactical", "完全体协同", "#59e2c4"),
)
SVG_FONT_FAMILY = (
    "'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', "
    "'Noto Sans CJK SC', 'WenQuanYi Zen Hei', sans-serif"
)


@dataclass(frozen=True)
class VariantSample:
    """单个消融档位在某一固定局面下的规划结果。"""

    key: str
    forecast: int
    ms: int
    count: int
    genetic_count: int
    paths: int
    tags: tuple[str, ...]


@dataclass(frozen=True)
class AblationTrial:
    """同一地图、种子、波次与固定防线下的四档成对消融记录。"""

    map_key: str
    seed: int
    wave: int
    modifier: str
    modifier_name: str
    tower_count: int
    tower_summary: str
    variants: dict[str, VariantSample]


def _format_tower_summary(board: dict[tuple[int, int], int]) -> str:
    """按配置顺序汇总防线建筑数量，供代表性战例展示。"""
    if not board:
        return "空地"
    counts = Counter(board.values())
    return "、".join(f"{TOWERS[k].name}×{counts[k]}" for k in range(len(TOWERS)) if counts[k])


def _run_variant(
    key: str,
    board: dict[tuple[int, int], int],
    w: int,
    hp: int,
    *,
    limit: int,
    terrain,
    modifier,
    seed: int,
) -> Decision:
    """按消融档位标识调用统一规划入口。"""
    if key == "basic":
        return plan(
            board,
            w,
            hp,
            limit=limit,
            terrain=terrain,
            modifier=modifier,
            seed=seed,
            ai_mode="basic",
        )
    if key == "beam":
        return plan(
            board,
            w,
            hp,
            limit=limit,
            terrain=terrain,
            modifier=modifier,
            seed=seed,
            use_genetic=False,
            use_tactics=False,
        )
    if key == "standard":
        return plan(
            board,
            w,
            hp,
            limit=limit,
            terrain=terrain,
            modifier=modifier,
            seed=seed,
            ai_mode="standard",
        )
    if key == "tactical":
        return plan(
            board,
            w,
            hp,
            limit=limit,
            terrain=terrain,
            modifier=modifier,
            seed=seed,
            ai_mode="tactical",
        )
    raise ValueError(f"未知消融档位: {key!r}")


def run_ablation(
    spec: MapSpec,
    *,
    start: int = 42,
    seeds: int = 6,
    waves: Sequence[int] = ABLATION_WAVES,
) -> list[AblationTrial]:
    """在指定地图与连续种子下生成固定随机防线，成对运行四档攻城 AI 消融。"""
    trials: list[AblationTrial] = []
    plan_limit = spec.max_plans
    tower_limit = 8 if spec.key == CLASSIC_SPEC.key else 14
    wave_set = set(waves)

    for seed in range(start, start + seeds):
        terrain = generate_map(seed, spec=spec)
        mods = roll_modifiers(seed, waves=len(spec.budget))
        queue = list(random_layout(seed, count=tower_limit, allow_barricade=True, terrain=terrain))
        board: dict[tuple[int, int], int] = {}
        cash = spec.start_cash
        for w in range(len(spec.budget)):
            while queue and cash >= TOWERS[queue[0][0]].cost:
                kind, x, y = queue.pop(0)
                if not build_error(board, cash, (x, y), kind, terrain=terrain):
                    board[x, y] = kind
                    cash -= TOWERS[kind].cost
            if w in wave_set:
                mod = mods[w]
                samples: dict[str, VariantSample] = {}
                for v_key, _, _ in VARIANT_SPECS:
                    decision = _run_variant(
                        v_key,
                        board,
                        w,
                        HP,
                        limit=plan_limit,
                        terrain=terrain,
                        modifier=mod,
                        seed=seed,
                    )
                    samples[v_key] = VariantSample(
                        key=v_key,
                        forecast=decision.forecast,
                        ms=decision.ms,
                        count=decision.count,
                        genetic_count=decision.genetic_count,
                        paths=decision.paths,
                        tags=tactics_tags(decision.team, spec),
                    )
                trials.append(
                    AblationTrial(
                        map_key=spec.key,
                        seed=seed,
                        wave=w + 1,
                        modifier=mod.key,
                        modifier_name=mod.name,
                        tower_count=len(board),
                        tower_summary=_format_tower_summary(board),
                        variants=samples,
                    )
                )
            if w + 1 < len(spec.budget):
                cash += spec.income + mods[w].effective_bonus_income(spec)
    return trials


def _pick_representative(
    trials: Sequence[AblationTrial],
    base_key: str,
) -> dict[str, object] | None:
    """选取完全体协同相对指定基线损血提升最大的战例，无正提升时返回 None。"""
    if not trials:
        return None
    best = max(
        trials,
        key=lambda t: (
            t.variants["tactical"].forecast - t.variants[base_key].forecast,
            t.variants["tactical"].forecast - t.variants["basic"].forecast,
            -t.seed,
            -t.wave,
        ),
    )
    gain = best.variants["tactical"].forecast - best.variants[base_key].forecast
    if gain <= 0:
        return None
    return {
        "compared_to": base_key,
        "gain": gain,
        "seed": best.seed,
        "wave": best.wave,
        "modifier": best.modifier,
        "modifier_name": best.modifier_name,
        "tower_count": best.tower_count,
        "tower_summary": best.tower_summary,
        "forecasts": {k: best.variants[k].forecast for k, _, _ in VARIANT_SPECS},
        "ms": {k: best.variants[k].ms for k, _, _ in VARIANT_SPECS},
        "tactical_tags": list(best.variants["tactical"].tags),
    }


def summarize_ablation(spec: MapSpec, trials: Sequence[AblationTrial]) -> dict[str, object]:
    """汇总单张地图的四档消融统计指标与代表性战例。"""
    n = len(trials)
    variant_rows: list[dict[str, object]] = []
    for v_key, v_label, v_color in VARIANT_SPECS:
        damages = [t.variants[v_key].forecast for t in trials]
        times = [t.variants[v_key].ms for t in trials]
        better = sum(t.variants[v_key].forecast > t.variants["basic"].forecast for t in trials)
        equal = sum(t.variants[v_key].forecast == t.variants["basic"].forecast for t in trials)
        worse = sum(t.variants[v_key].forecast < t.variants["basic"].forecast for t in trials)
        split_cnt = sum(
            "多门分兵" in t.variants[v_key].tags or "分路规避" in t.variants[v_key].tags
            for t in trials
        )
        stagger_cnt = sum("错峰防溅射" in t.variants[v_key].tags for t in trials)
        rally_cnt = sum("射程外集结" in t.variants[v_key].tags for t in trials)
        variant_rows.append(
            {
                "key": v_key,
                "label": v_label,
                "color": v_color,
                "trials": n,
                "mean_damage": round(mean(damages), 3) if n else 0.0,
                "better_vs_basic": better,
                "equal_vs_basic": equal,
                "worse_vs_basic": worse,
                "mean_ms": round(mean(times), 2) if n else 0.0,
                "max_ms": max(times) if n else 0,
                "split_count": split_cnt,
                "stagger_count": stagger_cnt,
                "rally_count": rally_cnt,
            }
        )

    rep_basic = _pick_representative(trials, "basic")
    rep_standard = _pick_representative(trials, "standard")
    representatives: dict[str, object] = {}
    if rep_basic is not None:
        representatives["vs_basic"] = rep_basic
    if rep_standard is not None and (
        rep_basic is None
        or (rep_standard["seed"], rep_standard["wave"]) != (rep_basic["seed"], rep_basic["wave"])
    ):
        representatives["vs_standard"] = rep_standard

    return {
        "key": spec.key,
        "name": spec.name,
        "size": spec.size,
        "max_plans": spec.max_plans,
        "trials_count": n,
        "variants": variant_rows,
        "representative_cases": representatives,
        "trials": [
            {
                "map_key": t.map_key,
                "seed": t.seed,
                "wave": t.wave,
                "modifier": t.modifier,
                "modifier_name": t.modifier_name,
                "tower_count": t.tower_count,
                "tower_summary": t.tower_summary,
                "variants": {
                    k: {
                        "forecast": s.forecast,
                        "ms": s.ms,
                        "count": s.count,
                        "genetic_count": s.genetic_count,
                        "paths": s.paths,
                        "tags": list(s.tags),
                    }
                    for k, s in t.variants.items()
                },
            }
            for t in trials
        ],
    }


def summarize_advisor(spec: MapSpec, rows: Sequence[ComparisonRow]) -> dict[str, object]:
    """汇总单张地图下布防参谋与不建、同价随机的成对复测指标。"""
    n = len(rows)
    mean_hold = mean(r.hold_damage for r in rows) if n else 0.0
    mean_ctrl = mean(r.control_damage for r in rows) if n else 0.0
    mean_adv = mean(r.advised_damage for r in rows) if n else 0.0
    better = sum(r.improvement > 0 for r in rows)
    worse = sum(r.improvement < 0 for r in rows)
    equal = n - better - worse
    saved = sum(r.spent == 0 for r in rows)
    return {
        "key": spec.key,
        "name": spec.name,
        "size": spec.size,
        "cases": n,
        "saved_cash_cases": saved,
        "mean_hold_damage": round(mean_hold, 3),
        "mean_control_damage": round(mean_ctrl, 3),
        "mean_advised_damage": round(mean_adv, 3),
        "better_vs_random": better,
        "equal_vs_random": equal,
        "worse_vs_random": worse,
        "delta_vs_hold": round(mean_hold - mean_adv, 3),
        "delta_vs_random": round(mean_ctrl - mean_adv, 3),
        "rows": [{**asdict(r), "improvement": r.improvement} for r in rows],
    }


def _nice_ceiling(value: float, ticks: int = 4) -> tuple[float, float]:
    """为柱状图计算规整的 Y 轴上限与刻度步长，零值时返回安全正区间。"""
    raw = max(value * 1.18, 4.0)
    raw_step = raw / ticks
    exp = 10 ** math.floor(math.log10(raw_step))
    frac = raw_step / exp
    if frac <= 1.0:
        step = 1.0 * exp
    elif frac <= 2.0:
        step = 2.0 * exp
    elif frac <= 2.5:
        step = 2.5 * exp
    elif frac <= 5.0:
        step = 5.0 * exp
    else:
        step = 10.0 * exp
    ceiling = math.ceil(raw / step) * step
    return ceiling, step


def _esc(text: object) -> str:
    """对 SVG 文本做 XML 实体转义。"""
    return html.escape(str(text), quote=True)


def _format_tick(val: float) -> str:
    """整数刻度省去小数点，其余保留一位小数。"""
    return str(int(round(val))) if abs(val - round(val)) < 1e-6 else f"{val:.1f}"


def render_ablation_svg(
    ablation_summary: dict[str, dict[str, object]],
    *,
    start: int,
    seeds: int,
) -> str:
    """生成纯 Python 矢量 SVG：各图四档 AI 平均损血与耗时分组柱状图。"""
    maps = list(ablation_summary.values())
    panel_w = 450
    panel_h = 342
    gap = 24
    margin_x = 28
    header_h = 84
    footer_h = 54
    width = margin_x * 2 + panel_w * len(maps) + gap * max(0, len(maps) - 1)
    height = header_h + panel_h + footer_h
    end_seed = start + seeds - 1

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-labelledby="ablation-title">',
        '  <title id="ablation-title">攻城 AI 四档消融对比</title>',
        "  <defs>",
        "    <style>",
        f"      text {{ font-family: {SVG_FONT_FAMILY}; }}",
        "    </style>",
        "  </defs>",
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="#0c141e"/>',
        f'  <text x="{margin_x}" y="36" fill="#edf5f6" font-size="21" font-weight="700">'
        "攻城 AI 四档消融对比（平均炉心损血）</text>",
        f'  <text x="{margin_x}" y="61" fill="#99afc0" font-size="13">'
        f"种子 #{start}–#{end_seed}（每图 {seeds} 个种子 × 第 3–6 波固定防线） · "
        "数值越高代表攻城破防越强 · 柱下方标注平均规划耗时</text>",
    ]

    for idx, mdata in enumerate(maps):
        px = margin_x + idx * (panel_w + gap)
        py = header_h
        variants: list[dict[str, object]] = mdata["variants"]  # type: ignore[assignment]
        max_dmg = max((float(v["mean_damage"]) for v in variants), default=0.0)
        ceiling, step = _nice_ceiling(max_dmg)
        tick_count = max(1, int(round(ceiling / step)))

        plot_x = px + 56
        plot_y = py + 62
        plot_w = panel_w - 78
        plot_h = 188
        plot_bottom = plot_y + plot_h

        lines.append(
            f'  <rect x="{px}" y="{py}" width="{panel_w}" height="{panel_h}" rx="14" '
            'fill="#141f2d" stroke="#2a3d4d" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{px + 22}" y="{py + 30}" fill="#edf5f6" font-size="16" font-weight="700">'
            f"{_esc(mdata['name'])}（{mdata['size']}×{mdata['size']}）</text>"
        )
        lines.append(
            f'  <text x="{px + panel_w - 22}" y="{py + 30}" fill="#99afc0" font-size="12" '
            f'text-anchor="end">{mdata["trials_count"]} 局 · 上限 {mdata["max_plans"]}</text>'
        )
        lines.append(
            f'  <text x="{plot_x}" y="{plot_y - 12}" fill="#99afc0" font-size="11">'
            "平均损血（点）</text>"
        )

        for t_i in range(tick_count + 1):
            val = t_i * step
            yy = plot_bottom - (val / ceiling) * plot_h
            stroke = "#3d5568" if t_i == 0 else "#243646"
            dash = "" if t_i == 0 else ' stroke-dasharray="4,4"'
            lines.append(
                f'  <line x1="{plot_x}" y1="{yy:.1f}" x2="{plot_x + plot_w}" y2="{yy:.1f}" '
                f'stroke="{stroke}" stroke-width="1"{dash}/>'
            )
            lines.append(
                f'  <text x="{plot_x - 8}" y="{yy + 4:.1f}" fill="#99afc0" font-size="11" '
                f'text-anchor="end">{_format_tick(val)}</text>'
            )

        slot_w = plot_w / len(variants)
        bar_w = 48.0
        for v_i, var in enumerate(variants):
            cx = plot_x + slot_w * (v_i + 0.5)
            dmg = float(var["mean_damage"])
            bh = (dmg / ceiling) * plot_h if ceiling > 0 else 0.0
            bx = cx - bar_w / 2
            by = plot_bottom - bh
            color = str(var["color"])
            if bh > 0:
                lines.append(
                    f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
                    f'rx="5" fill="{color}"/>'
                )
            else:
                lines.append(
                    f'  <line x1="{bx:.1f}" y1="{plot_bottom:.1f}" x2="{bx + bar_w:.1f}" '
                    f'y2="{plot_bottom:.1f}" stroke="{color}" stroke-width="2"/>'
                )
            lines.append(
                f'  <text x="{cx:.1f}" y="{max(plot_y - 4, by - 7):.1f}" fill="#edf5f6" '
                f'font-size="12" font-weight="700" text-anchor="middle">{dmg:.2f}</text>'
            )
            lines.append(
                f'  <text x="{cx:.1f}" y="{plot_bottom + 21}" fill="#edf5f6" font-size="12" '
                f'text-anchor="middle">{_esc(var["label"])}</text>'
            )
            lines.append(
                f'  <text x="{cx:.1f}" y="{plot_bottom + 39}" fill="#99afc0" font-size="11" '
                f'text-anchor="middle">{float(var["mean_ms"]):.1f} ms</text>'
            )

        base_dmg = float(variants[0]["mean_damage"])
        tact = variants[-1]
        tact_dmg = float(tact["mean_damage"])
        diff = tact_dmg - base_dmg
        caption = (
            f"完全体 vs 基础直攻：{diff:+.2f} 伤"
            f"（↑{tact['better_vs_basic']} / ={tact['equal_vs_basic']} / ↓{tact['worse_vs_basic']}）"
            f"  ·  分兵{tact['split_count']} / 错峰{tact['stagger_count']} / 集结{tact['rally_count']}"
        )
        lines.append(
            f'  <line x1="{px + 20}" y1="{py + panel_h - 36}" '
            f'x2="{px + panel_w - 20}" y2="{py + panel_h - 36}" stroke="#243646" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{px + panel_w / 2:.1f}" y="{py + panel_h - 14}" fill="#59e2c4" '
            f'font-size="11.5" text-anchor="middle">{_esc(caption)}</text>'
        )

    # 底部共享图例。
    legend_y = header_h + panel_h + 30
    lx = margin_x
    for _, label, color in VARIANT_SPECS:
        lines.append(
            f'  <rect x="{lx}" y="{legend_y - 10}" width="12" height="12" rx="3" fill="{color}"/>'
        )
        lines.append(
            f'  <text x="{lx + 18}" y="{legend_y}" fill="#cbd8e2" font-size="12">'
            f"{_esc(label)}</text>"
        )
        lx += 116 if len(label) >= 5 else 94
    if width >= 720:
        lines.append(
            f'  <text x="{width - margin_x}" y="{legend_y}" fill="#99afc0" font-size="11.5" '
            'text-anchor="end">纯 Python 矢量生成 · 无第三方绘图库</text>'
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_advisor_svg(
    advisor_summary: dict[str, dict[str, object]],
    *,
    start: int,
    seeds: int,
    waves: Sequence[int],
) -> str:
    """生成纯 Python 矢量 SVG：不建 vs 同价随机 vs 参谋推荐平均损血对比图。"""
    maps = list(advisor_summary.values())
    panel_w = 450
    panel_h = 336
    gap = 24
    margin_x = 28
    header_h = 84
    footer_h = 52
    width = margin_x * 2 + panel_w * len(maps) + gap * max(0, len(maps) - 1)
    height = header_h + panel_h + footer_h
    end_seed = start + seeds - 1
    wave_text = "、".join(f"第{w}波" for w in waves)

    series_meta = (
        ("mean_hold_damage", "不建（基准）", "#ff707a"),
        ("mean_control_damage", "同价随机", "#ffc677"),
        ("mean_advised_damage", "参谋推荐", "#59e2c4"),
    )

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-labelledby="advisor-title">',
        '  <title id="advisor-title">布防参谋独立复测对比</title>',
        "  <defs>",
        "    <style>",
        f"      text {{ font-family: {SVG_FONT_FAMILY}; }}",
        "    </style>",
        "  </defs>",
        f'  <rect x="0" y="0" width="{width}" height="{height}" fill="#0c141e"/>',
        f'  <text x="{margin_x}" y="36" fill="#edf5f6" font-size="21" font-weight="700">'
        "布防参谋独立复测对比（平均炉心损血）</text>",
        f'  <text x="{margin_x}" y="61" fill="#99afc0" font-size="13">'
        f"种子 #{start}–#{end_seed} · {wave_text} · 正式攻城 AI 独立重算 · 数值越低代表防守越稳</text>",
    ]

    for idx, mdata in enumerate(maps):
        px = margin_x + idx * (panel_w + gap)
        py = header_h
        max_dmg = max(float(mdata[key]) for key, _, _ in series_meta)
        ceiling, step = _nice_ceiling(max_dmg)
        tick_count = max(1, int(round(ceiling / step)))

        plot_x = px + 56
        plot_y = py + 62
        plot_w = panel_w - 78
        plot_h = 186
        plot_bottom = plot_y + plot_h

        lines.append(
            f'  <rect x="{px}" y="{py}" width="{panel_w}" height="{panel_h}" rx="14" '
            'fill="#141f2d" stroke="#2a3d4d" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{px + 22}" y="{py + 30}" fill="#edf5f6" font-size="16" font-weight="700">'
            f"{_esc(mdata['name'])}（{mdata['size']}×{mdata['size']}）</text>"
        )
        lines.append(
            f'  <text x="{px + panel_w - 22}" y="{py + 30}" fill="#99afc0" font-size="12" '
            f'text-anchor="end">{mdata["cases"]} 个独立局面</text>'
        )
        lines.append(
            f'  <text x="{plot_x}" y="{plot_y - 12}" fill="#99afc0" font-size="11">'
            "平均损血（点，越低越优）</text>"
        )

        for t_i in range(tick_count + 1):
            val = t_i * step
            yy = plot_bottom - (val / ceiling) * plot_h
            stroke = "#3d5568" if t_i == 0 else "#243646"
            dash = "" if t_i == 0 else ' stroke-dasharray="4,4"'
            lines.append(
                f'  <line x1="{plot_x}" y1="{yy:.1f}" x2="{plot_x + plot_w}" y2="{yy:.1f}" '
                f'stroke="{stroke}" stroke-width="1"{dash}/>'
            )
            lines.append(
                f'  <text x="{plot_x - 8}" y="{yy + 4:.1f}" fill="#99afc0" font-size="11" '
                f'text-anchor="end">{_format_tick(val)}</text>'
            )

        slot_w = plot_w / len(series_meta)
        bar_w = 58.0
        for s_i, (metric_key, s_label, color) in enumerate(series_meta):
            cx = plot_x + slot_w * (s_i + 0.5)
            val = float(mdata[metric_key])
            bh = (val / ceiling) * plot_h if ceiling > 0 else 0.0
            bx = cx - bar_w / 2
            by = plot_bottom - bh
            if bh > 0:
                lines.append(
                    f'  <rect x="{bx:.1f}" y="{by:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" '
                    f'rx="5" fill="{color}"/>'
                )
            else:
                lines.append(
                    f'  <line x1="{bx:.1f}" y1="{plot_bottom:.1f}" x2="{bx + bar_w:.1f}" '
                    f'y2="{plot_bottom:.1f}" stroke="{color}" stroke-width="2"/>'
                )
            lines.append(
                f'  <text x="{cx:.1f}" y="{max(plot_y - 4, by - 7):.1f}" fill="#edf5f6" '
                f'font-size="12.5" font-weight="700" text-anchor="middle">{val:.2f}</text>'
            )
            lines.append(
                f'  <text x="{cx:.1f}" y="{plot_bottom + 24}" fill="#edf5f6" font-size="12.5" '
                f'text-anchor="middle">{_esc(s_label)}</text>'
            )

        caption = (
            f"相对同价随机：少损 {mdata['better_vs_random']} / 持平 {mdata['equal_vs_random']} / "
            f"多损 {mdata['worse_vs_random']}  ·  存钱 {mdata['saved_cash_cases']} 局  ·  "
            f"均值差 {float(mdata['delta_vs_random']):+.2f}"
        )
        lines.append(
            f'  <line x1="{px + 20}" y1="{py + panel_h - 36}" '
            f'x2="{px + panel_w - 20}" y2="{py + panel_h - 36}" stroke="#243646" stroke-width="1"/>'
        )
        lines.append(
            f'  <text x="{px + panel_w / 2:.1f}" y="{py + panel_h - 14}" fill="#74caff" '
            f'font-size="11.5" text-anchor="middle">{_esc(caption)}</text>'
        )

    legend_y = header_h + panel_h + 28
    lx = margin_x
    for _, s_label, color in series_meta:
        lines.append(
            f'  <rect x="{lx}" y="{legend_y - 10}" width="12" height="12" rx="3" fill="{color}"/>'
        )
        lines.append(
            f'  <text x="{lx + 18}" y="{legend_y}" fill="#cbd8e2" font-size="12">'
            f"{_esc(s_label)}</text>"
        )
        lx += 116 if len(s_label) >= 5 else 98
    if width >= 720:
        lines.append(
            f'  <text x="{width - margin_x}" y="{legend_y}" fill="#99afc0" font-size="11.5" '
            'text-anchor="end">纯 Python 矢量生成 · 无第三方绘图库</text>'
        )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_markdown_report(
    payload: dict[str, object],
) -> str:
    """生成含复现命令、样本说明、两张汇总表、代表性战例、局限性声明与 SVG 引用的报告。"""
    meta: dict[str, object] = payload["meta"]  # type: ignore[assignment]
    ablation: dict[str, dict[str, object]] = payload["ablation"]  # type: ignore[assignment]
    advisor: dict[str, dict[str, object]] = payload["advisor"]  # type: ignore[assignment]

    map_names = "、".join(f"{ablation[k]['name']}（`{k}`）" for k in ablation)
    advisor_waves_text = "、".join(f"第 {w} 波" for w in meta["advisor_waves"])  # type: ignore[union-attr]
    ablation_waves_text = "、".join(f"第 {w} 波" for w in meta["ablation_waves"])  # type: ignore[union-attr]
    end_seed = int(meta["start"]) + int(meta["seeds"]) - 1  # type: ignore[arg-type]

    lines: list[str] = [
        "# Emberhold 全链路消融基准评测报告",
        "",
        "## 评测配置与复现命令",
        "",
        "```bash",
        str(meta["command"]),
        "```",
        "",
        f"- **地图范围**：{map_names}",
        f"- **种子区间**：`#{meta['start']}–#{end_seed}`（每图 `{meta['seeds']}` 个连续种子）",
        f"- **攻城 AI 消融波次**：{ablation_waves_text}（随机固定防线队列，各档位成对控制变量）",
        f"- **防守参谋复测波次**：{advisor_waves_text}（复用 `scripts.advisor_experiment.run_case`，正式攻城 AI 独立重算）",
        "- **实现方式**：纯 Python 标准库生成 SVG 与 Markdown，无额外第三方绘图依赖",
        "",
        "## 1. 攻城 AI 四档消融对照",
        "",
        "![攻城 AI 四档消融对比](ablation_damage.svg)",
        "",
        "| 地图 | AI 策略档位 | 样本数 | 平均损血 | 相对基础直攻（↑ / = / ↓） | 平均耗时 (ms) | 峰值耗时 (ms) | 分兵 / 错峰 / 集结 |",
        "| --- | --- | ---: | ---: | :---: | ---: | ---: | :---: |",
    ]

    for mdata in ablation.values():
        map_label = f"{mdata['name']} ({mdata['size']}×{mdata['size']})"
        for var in mdata["variants"]:  # type: ignore[union-attr]
            rel = (
                "基线"
                if var["key"] == "basic"
                else f"↑{var['better_vs_basic']} / ={var['equal_vs_basic']} / ↓{var['worse_vs_basic']}"
            )
            tactics = f"{var['split_count']} / {var['stagger_count']} / {var['rally_count']}"
            lines.append(
                f"| {map_label} | {var['label']} | {var['trials']} | "
                f"{float(var['mean_damage']):.2f} | {rel} | "
                f"{float(var['mean_ms']):.1f} | {var['max_ms']} | {tactics} |"
            )

    lines.extend(["", "### 代表性战例（提升最大样本）", ""])
    any_rep = False
    for mdata in ablation.values():
        reps: dict[str, dict[str, object]] = mdata["representative_cases"]  # type: ignore[assignment]
        if not reps:
            lines.append(
                f"- **{mdata['name']}**：当前样本区间内未出现完全体协同优于基础直攻的战例。"
            )
            continue
        any_rep = True
        for tag, rep in reps.items():
            ref_name = "基础直攻" if tag == "vs_basic" else "束搜索+遗传"
            forecasts: dict[str, int] = rep["forecasts"]  # type: ignore[assignment]
            times: dict[str, int] = rep["ms"]  # type: ignore[assignment]
            t_tags = "、".join(rep["tactical_tags"]) or "无额外标签"  # type: ignore[arg-type]
            lines.append(
                f"- **{mdata['name']}** 相对{ref_name}提升最大（`+{rep['gain']}` 伤）："
                f"种子 `#{rep['seed']}` 第 {rep['wave']} 波（词条：{rep['modifier_name']}，"
                f"防线 {rep['tower_count']} 座：{rep['tower_summary']}）。"
                f"四档损血（基础 / 仅束 / 标准 / 完全体）："
                f"`{forecasts['basic']} / {forecasts['beam']} / {forecasts['standard']} / {forecasts['tactical']}`；"
                f"耗时：`{times['basic']} / {times['beam']} / {times['standard']} / {times['tactical']} ms`；"
                f"战术标签：{t_tags}。"
            )
    if not any_rep:
        lines.append("")

    lines.extend(
        [
            "",
            "## 2. 防守参谋独立复测汇总",
            "",
            "![布防参谋独立复测对比](advisor_comparison.svg)",
            "",
            "| 地图 | 局面数 | 建议存钱 | 不建均损 | 同价随机均损 | 参谋推荐均损 | 相对随机（少损 / 持平 / 多损） | 较随机均值差 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | :---: | ---: |",
        ]
    )

    for adata in advisor.values():
        map_label = f"{adata['name']} ({adata['size']}×{adata['size']})"
        rel = (
            f"{adata['better_vs_random']} / {adata['equal_vs_random']} / {adata['worse_vs_random']}"
        )
        lines.append(
            f"| {map_label} | {adata['cases']} | {adata['saved_cash_cases']} | "
            f"{float(adata['mean_hold_damage']):.2f} | "
            f"{float(adata['mean_control_damage']):.2f} | "
            f"{float(adata['mean_advised_damage']):.2f} | {rel} | "
            f"{float(adata['delta_vs_random']):+.2f} |"
        )

    lines.extend(
        [
            "",
            "## 3. 局限性与解释边界",
            "",
            "- 消融对照使用 `random_layout` 生成的固定随机布防队列，防守参谋复测使用 `advisor_experiment.opening` 构造的独立局面，均不能等同于真实玩家动态调防的对局分布。",
            "- 本报告仅在给定种子区间与默认 `max_plans` 推演上限（灰壁 400 / 中庭 600）下成立，不应直接外推至任意人工迷宫、极端词条组合或更高搜索预算。",
            "- 表中规划耗时（ms）为单机墙钟时间，受当前 CPU 负载与环境影响，仅作同批相对量级对比。",
            "- 若个别局面中某增强档位损血低于基础直攻或参谋推荐高于同价随机（↓ / 多损 > 0），属于固定预算分配、同分抽选或有限候选剪枝导致的真实负面样本，报告均完整保留且不作剔除。",
            "",
        ]
    )
    return "\n".join(lines)


def generate_benchmark_report(
    output_dir: Path,
    *,
    start: int = 42,
    seeds: int = 6,
    map_keys: Sequence[str] = ("pass", "citadel"),
    advisor_waves: Sequence[int] = (1, 3, 5),
    command: str | None = None,
) -> dict[str, object]:
    """执行消融与参谋复测并写出 Markdown、JSON 与两张矢量 SVG，拒绝覆盖已有路径。"""
    if output_dir.exists():
        raise FileExistsError(f"输出目录已存在，拒绝覆盖：{output_dir}")
    if type(seeds) is not int or seeds < 1:
        raise ValueError("seeds 必须是正整数")
    if not map_keys or len(set(map_keys)) != len(map_keys):
        raise ValueError("map_keys 必须非空且不可重复")
    if not advisor_waves or len(set(advisor_waves)) != len(advisor_waves):
        raise ValueError("advisor_waves 必须非空且不可重复")
    specs = tuple(MAP_SPECS[k] for k in map_keys)
    if any(type(w) is not int or not 1 <= w <= len(s.budget) for s in specs for w in advisor_waves):
        raise ValueError("advisor_waves 超出所选地图波次范围")

    ablation_summary: dict[str, dict[str, object]] = {}
    advisor_summary: dict[str, dict[str, object]] = {}

    for spec in specs:
        print(
            f"[ablation] 开始 {spec.name} ({spec.key}) · 种子 #{start}–#{start + seeds - 1} · 第 3–6 波",
            flush=True,
        )
        trials = run_ablation(spec, start=start, seeds=seeds, waves=ABLATION_WAVES)
        ablation_summary[spec.key] = summarize_ablation(spec, trials)
        tact_row = ablation_summary[spec.key]["variants"][-1]  # type: ignore[index]
        base_row = ablation_summary[spec.key]["variants"][0]  # type: ignore[index]
        print(
            f"[ablation] 完成 {spec.name}: 基础直攻 {float(base_row['mean_damage']):.2f} -> "
            f"完全体协同 {float(tact_row['mean_damage']):.2f}",
            flush=True,
        )

        print(
            f"[advisor]  开始 {spec.name} ({spec.key}) · 波次 {list(advisor_waves)}",
            flush=True,
        )
        rows: list[ComparisonRow] = []
        for seed in range(start, start + seeds):
            for wave in advisor_waves:
                rows.append(run_case(spec, seed, wave))
        advisor_summary[spec.key] = summarize_advisor(spec, rows)
        adata = advisor_summary[spec.key]
        print(
            f"[advisor]  完成 {spec.name}: 不建 {float(adata['mean_hold_damage']):.2f} / "
            f"同价随机 {float(adata['mean_control_damage']):.2f} / "
            f"参谋推荐 {float(adata['mean_advised_damage']):.2f}",
            flush=True,
        )

    cmd_text = command or (
        f"python -m scripts.benchmark_report --output {output_dir} "
        f"--start {start} --seeds {seeds} "
        f"--maps {' '.join(map_keys)} --waves {' '.join(str(w) for w in advisor_waves)}"
    )
    payload: dict[str, object] = {
        "meta": {
            "command": cmd_text,
            "start": start,
            "seeds": seeds,
            "maps": list(map_keys),
            "ablation_waves": [w + 1 for w in ABLATION_WAVES],
            "advisor_waves": list(advisor_waves),
        },
        "ablation": ablation_summary,
        "advisor": advisor_summary,
    }

    ablation_svg = render_ablation_svg(ablation_summary, start=start, seeds=seeds)
    advisor_svg = render_advisor_svg(advisor_summary, start=start, seeds=seeds, waves=advisor_waves)
    markdown = render_markdown_report(payload)

    output_dir.mkdir(parents=True, exist_ok=False)
    (output_dir / "benchmark_data.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output_dir / "ablation_damage.svg").write_text(ablation_svg, encoding="utf-8")
    (output_dir / "advisor_comparison.svg").write_text(advisor_svg, encoding="utf-8")
    (output_dir / "benchmark_report.md").write_text(markdown, encoding="utf-8")
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口：生成双地图全链路消融与参谋对比报告目录。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="报告输出目录（禁止已存在）。")
    parser.add_argument("--start", type=int, default=42, help="起始随机种子。")
    parser.add_argument("--seeds", type=int, default=6, help="每张地图评测的连续种子数。")
    parser.add_argument(
        "--maps",
        nargs="+",
        choices=list(MAP_SPECS),
        default=["pass", "citadel"],
        help="要评测的地图标识列表。",
    )
    parser.add_argument(
        "--waves",
        nargs="+",
        type=int,
        default=[1, 3, 5],
        help="布防参谋复测波次（从 1 开始）；消融固定评测第 3–6 波。",
    )
    args = parser.parse_args(argv)

    if args.output.exists():
        parser.error(f"目标目录已存在，拒绝覆盖：{args.output}")
    if args.seeds < 1:
        parser.error("--seeds 必须为正整数")
    if len(set(args.maps)) != len(args.maps):
        parser.error("--maps 不可包含重复地图")
    if len(set(args.waves)) != len(args.waves):
        parser.error("--waves 不可包含重复波次")
    specs = tuple(MAP_SPECS[k] for k in args.maps)
    if any(not 1 <= w <= len(s.budget) for s in specs for w in args.waves):
        parser.error("--waves 超出所选地图波次范围")

    cmd_args = " ".join(
        [
            "python -m scripts.benchmark_report",
            "--output",
            str(args.output),
            "--start",
            str(args.start),
            "--seeds",
            str(args.seeds),
            "--maps",
            *args.maps,
            "--waves",
            *(str(w) for w in args.waves),
        ]
    )
    try:
        generate_benchmark_report(
            args.output,
            start=args.start,
            seeds=args.seeds,
            map_keys=args.maps,
            advisor_waves=args.waves,
            command=cmd_args,
        )
    except (FileExistsError, ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    print(f"报告已生成：{args.output}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
