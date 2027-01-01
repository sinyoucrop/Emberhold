"""按固定顺序购买建筑，比较不同布防在六波内的表现。"""

import argparse
from collections import Counter

from emberhold.agent import plan, tactics_tags, validate_ai_mode
from emberhold.config import (
    DEFAULT_DIFFICULTY,
    DIFFICULTIES,
    DIFFICULTY_LABELS,
    HP,
    TOWERS,
    get_difficulty_profile,
    get_map_spec,
)
from emberhold.defense_memory import prefer_less_covered
from emberhold.modifiers import NONE_MODIFIER, WaveModifier
from emberhold.rules import build_error
from emberhold.simulation import Field
from emberhold.terrain import CLASSIC_MAP, MapLayout, default_map

# 每个三元组依次为建筑编号、列、行。编号从 0 开始，对应配置表中的顺序。
# 所有坐标均位于炉心禁建护域之外，且攻击塔之间满足 8 邻禁贴（路障可贴邻衔接）。
LAYOUTS = {
    "空地": [],
    "中场": [(1, 6, 5), (1, 6, 10), (2, 10, 8), (0, 12, 10), (1, 8, 7), (0, 14, 6), (2, 12, 6)],
    "双狙": [(1, 11, 6), (1, 11, 10), (0, 14, 6), (0, 14, 10), (2, 9, 8), (0, 11, 8), (2, 13, 4)],
    "机枪": [
        (0, 14, 6),
        (0, 14, 10),
        (0, 12, 6),
        (0, 12, 10),
        (0, 10, 8),
        (0, 10, 6),
        (0, 10, 10),
        (0, 8, 8),
    ],
    "火炮": [(2, 13, 6), (2, 13, 10), (2, 11, 8), (2, 9, 6), (2, 9, 9)],
    "前置": [(1, 3, 3), (1, 3, 12), (0, 3, 8), (2, 8, 7), (1, 11, 9), (0, 14, 6), (0, 14, 10)],
    "远程": [(1, 13, 6), (1, 13, 10), (1, 11, 8), (1, 9, 6), (1, 9, 9), (1, 7, 7)],
    "路障": [
        (1, 11, 6),
        (1, 11, 10),
        (3, 13, 7),
        (3, 13, 9),
        (0, 14, 6),
        (0, 14, 10),
        (2, 11, 8),
        (2, 9, 8),
    ],
    "混合": [(1, 11, 6), (0, 14, 6), (1, 11, 10), (0, 14, 10), (2, 11, 8), (2, 9, 6), (0, 9, 9)],
    "精密联防": [
        (1, 11, 6),
        (1, 11, 10),
        (0, 13, 6),
        (0, 13, 10),
        (0, 11, 8),
        (0, 13, 4),
        (0, 13, 12),
        (2, 8, 8),
    ],
}

# 「余烬中庭」（21×21 中心炉心，3 格护域，四面四门）的代表性布防方案。
CITADEL_LAYOUTS = {
    "空地": [],
    "四面均衡": [
        (1, 8, 8),
        (1, 12, 12),
        (2, 12, 8),
        (2, 8, 12),
        (0, 10, 6),
        (0, 10, 14),
        (0, 14, 10),
        (0, 6, 10),
        (1, 8, 5),
        (1, 12, 15),
        (2, 15, 8),
        (2, 5, 12),
    ],
    "内环机枪": [
        (0, 10, 6),
        (0, 14, 10),
        (0, 10, 14),
        (0, 6, 10),
        (0, 8, 8),
        (0, 12, 8),
        (0, 12, 12),
        (0, 8, 12),
        (0, 8, 5),
        (0, 12, 5),
        (0, 15, 8),
        (0, 15, 12),
    ],
    "四隅狙击": [
        (1, 8, 8),
        (1, 12, 8),
        (1, 12, 12),
        (1, 8, 12),
        (1, 10, 6),
        (1, 14, 10),
        (1, 10, 14),
        (1, 6, 10),
        (1, 8, 5),
        (1, 12, 15),
    ],
    "四门火炮": [
        (2, 10, 6),
        (2, 14, 10),
        (2, 10, 14),
        (2, 6, 10),
        (2, 8, 8),
        (2, 12, 8),
        (2, 12, 12),
        (2, 8, 12),
        (2, 8, 5),
    ],
    "路障导流": [
        (1, 8, 8),
        (1, 12, 12),
        (2, 12, 8),
        (2, 8, 12),
        (0, 10, 6),
        (0, 10, 14),
        (0, 14, 10),
        (0, 6, 10),
        (3, 9, 7),
        (3, 11, 13),
        (3, 13, 9),
        (3, 7, 11),
        (1, 15, 8),
        (1, 5, 12),
    ],
    "精密联防": [
        (1, 8, 8),
        (1, 12, 12),
        (0, 12, 8),
        (0, 8, 12),
        (0, 10, 6),
        (0, 10, 14),
        (0, 14, 10),
        (0, 6, 10),
        (2, 8, 5),
        (2, 12, 15),
        (1, 15, 8),
        (1, 5, 12),
    ],
}


# 独立胜例，避免改写原来 17 套购买顺序。均按当波实际金币依次建造。
CLOSE_WINS = {
    "pass": [(1, 11, 6), (0, 14, 6), (1, 11, 10), (0, 14, 10), (2, 11, 8), (1, 9, 6), (0, 9, 9)],
    "citadel": [
        (1, 8, 8),
        (1, 12, 12),
        (2, 12, 8),
        (2, 8, 12),
        (2, 5, 12),
        (0, 10, 14),
        (0, 14, 10),
        (0, 6, 10),
        (1, 8, 5),
        (1, 12, 15),
        (2, 15, 8),
        (0, 10, 6),
    ],
}


def _run_layout(
    spec,
    *,
    terrain: MapLayout = CLASSIC_MAP,
    modifiers: tuple[WaveModifier, ...] | None = None,
    seed: int | None = None,
    ai_mode: str | None = None,
    with_tactics: bool = False,
):
    """内部执行器：按难度绑定的 ai_mode 推演六波，并按需附带战术标签与推进深度。"""
    map_spec = terrain.spec
    resolved_ai_mode = (
        get_difficulty_profile(map_spec.difficulty).ai_mode
        if ai_mode is None
        else validate_ai_mode(ai_mode)
    )
    board = {}
    cash = map_spec.start_cash
    hp = HP
    queue = list(spec)
    pattern = []
    past_boards = []
    tag_counter: Counter[str] = Counter()
    tagged_waves = 0
    for w in range(len(map_spec.budget)):
        mod = modifiers[w] if modifiers is not None else NONE_MODIFIER
        # 买不起下一件就存钱，不能跳过它购买后面的建筑。
        while queue and cash >= TOWERS[queue[0][0]].cost:
            k, x, y = queue.pop(0)
            error = build_error(board, cash, (x, y), k, terrain=terrain)
            if error:
                raise ValueError((x, y, error))
            board[x, y] = k
            cash -= TOWERS[k].cost
        d = plan(board, w, hp, terrain=terrain, modifier=mod, seed=seed, ai_mode=resolved_ai_mode)
        if not terrain.is_classic and resolved_ai_mode != "basic":
            if w:
                d = prefer_less_covered(d, past_boards)
            past_boards.append(dict(board))
        out = Field(board, terrain=terrain, modifier=mod).simulate(d.team, True, hp)
        assert out.damage == d.forecast and d.forecast >= d.alternative
        units = "".join(str(item[0]) for item in d.team)
        if with_tactics:
            tags = tactics_tags(d.team, map_spec)
            if tags:
                tagged_waves += 1
                tag_counter.update(tags)
            tag_text = ",".join(tags) if tags else "无战术"
            pattern.append(f"{out.damage}:{units}[{tag_text}|minL={out.min_left}]")
        else:
            pattern.append(f"{out.damage}:{units}")
        hp -= out.damage
        if not hp:
            break
        cash += map_spec.income + mod.effective_bonus_income(map_spec)
    return hp, pattern, tagged_waves, tag_counter


def evaluate_layout(
    spec,
    *,
    terrain: MapLayout = CLASSIC_MAP,
    modifiers: tuple[WaveModifier, ...] | None = None,
    seed: int | None = None,
    ai_mode: str | None = None,
):
    """返回终局剩余生命和逐波摘要。只复制购买队列，原始布防可重复使用。"""
    hp, pattern, _, _ = _run_layout(
        spec,
        terrain=terrain,
        modifiers=modifiers,
        seed=seed,
        ai_mode=ai_mode,
        with_tactics=False,
    )
    return hp, pattern


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="运行预设布防的六波平衡回归。")
    parser.add_argument(
        "--map",
        choices=("pass", "citadel", "all"),
        default="pass",
        help="选择评测地图：pass（灰壁关隘，默认）、citadel（余烬中庭）或 all。",
    )
    parser.add_argument(
        "--difficulty",
        choices=(*DIFFICULTIES, "all"),
        default=DEFAULT_DIFFICULTY,
        help="选择难度档位：novice、standard（默认）、hard、extreme 或 all。",
    )
    parser.add_argument(
        "--tactics",
        action="store_true",
        help="逐波输出协同战术标签、最小剩余步数 minL 与整局触发统计。",
    )
    parser.add_argument("--wins", action="store_true", help="在极难档额外复现精调通关队列。")
    args = parser.parse_args()
    diffs = DIFFICULTIES if args.difficulty == "all" else (args.difficulty,)
    maps = ("pass", "citadel") if args.map == "all" else (args.map,)
    for diff in diffs:
        for map_key in maps:
            spec = get_map_spec(map_key, diff)
            terrain = default_map(spec)
            layouts = LAYOUTS if map_key == "pass" else CITADEL_LAYOUTS
            if args.wins and diff == "extreme":
                layouts = {**layouts, "精调": CLOSE_WINS[map_key]}
            if len(maps) > 1 or len(diffs) > 1 or diff != DEFAULT_DIFFICULTY:
                print(f"== {spec.name} ({spec.size}×{spec.size}) · {DIFFICULTY_LABELS[diff]} ==")
            total_waves = 0
            total_tagged = 0
            total_tags: Counter[str] = Counter()
            for name, build_spec in layouts.items():
                hp, pattern, tagged_waves, tag_counter = _run_layout(
                    build_spec,
                    terrain=terrain,
                    with_tactics=args.tactics,
                )
                print(name, hp, pattern)
                if args.tactics and name != "空地":
                    total_waves += len(pattern)
                    total_tagged += tagged_waves
                    total_tags.update(tag_counter)
            if args.tactics and total_waves:
                pct = 100.0 * total_tagged / total_waves
                tag_summary = " ".join(f"{k}={v}" for k, v in total_tags.most_common())
                print(
                    f"  [战术统计·非空地] 触发 {total_tagged}/{total_waves} 波 ({pct:.1f}%) | "
                    f"{tag_summary or '无'}"
                )
