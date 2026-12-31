"""生涯战绩统计、成就系统与独立战绩界面。数据层零 pygame 依赖，界面层使用 Kenney CC0 皮肤。"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .config import (
    ALL_MAP_SPECS,
    DIFFICULTIES,
    DIFFICULTY_LABELS,
    DIFFICULTY_SHORT_LABELS,
    HP,
    TOWERS,
)
from .reports import load as load_report
from .reports import report_folder
from .stats import summarize_match

if TYPE_CHECKING:
    import pygame as pg


@dataclass(frozen=True)
class Achievement:
    """单条生涯成就及其当前进度。"""

    key: str
    name: str
    description: str
    unlocked: bool
    progress: str
    ratio: float = 0.0
    accent: str = "gold"


@dataclass(frozen=True)
class RecordBucket:
    """按地图与/或难度维度汇总的战绩桶。best_hp 仅统计完整通关局的最高剩余生命。"""

    map_key: str
    map_name: str
    difficulty: str
    difficulty_name: str
    matches: int
    wins: int
    best_hp: int

    @property
    def win_rate(self) -> float:
        """当前统计维度下的胜率（0.0–1.0）。"""
        return self.wins / self.matches if self.matches else 0.0


@dataclass(frozen=True)
class CareerStats:
    """跨战报聚合的生涯总览、分图分难度记录、防塔统计与 8 项自动成就。"""

    total_matches: int
    completed_matches: int
    completed_wins: int
    win_rate: float
    per_map: dict[str, RecordBucket]
    per_difficulty: dict[str, RecordBucket]
    records: tuple[RecordBucket, ...]
    total_waves_cleared: int
    total_kills: int
    total_damage_taken: int
    favorite_tower: str
    favorite_tower_kind: int | None
    tower_shots: dict[str, int]
    tower_kills: dict[str, int]
    tower_builds: dict[str, int]
    tower_damage: dict[str, int]
    skipped_files: int
    achievements: tuple[Achievement, ...]
    layouts: tuple = ()


def _build_achievements(
    *,
    total_matches: int,
    completed_wins: int,
    perfect_wins: int,
    hard_wins: int,
    maps_won: int,
    sniper_kills: int,
    mortar_damage: int,
    total_waves_cleared: int,
    total_kills: int,
) -> tuple[Achievement, ...]:
    """根据汇总指标自动判定 8 项生涯成就及其进度比例。"""
    map_target = len(ALL_MAP_SPECS)
    vet_done = total_matches >= 5 and total_kills >= 60
    vet_ratio = 0.5 * min(1.0, total_matches / 5) + 0.5 * min(1.0, total_kills / 60)
    return (
        Achievement(
            key="first_win",
            name="初战告捷",
            description="完成任意一场 6 波通关胜利",
            unlocked=completed_wins >= 1,
            progress="已达成" if completed_wins >= 1 else f"{completed_wins}/1",
            ratio=min(1.0, completed_wins / 1),
            accent="teal",
        ),
        Achievement(
            key="perfect_defense",
            name="零伤完美",
            description=f"单局 6 波通关且炉心满血（{HP}/{HP}）",
            unlocked=perfect_wins >= 1,
            progress="已达成" if perfect_wins >= 1 else f"{perfect_wins}/1",
            ratio=min(1.0, perfect_wins / 1),
            accent="gold",
        ),
        Achievement(
            key="hard_victory",
            name="高压守城",
            description="在困难或极难难度下取得通关胜利",
            unlocked=hard_wins >= 1,
            progress="已达成" if hard_wins >= 1 else f"{hard_wins}/1",
            ratio=min(1.0, hard_wins / 1),
            accent="orange",
        ),
        Achievement(
            key="dual_conqueror",
            name="双图制霸",
            description="灰壁关隘与余烬中庭均取得通关胜利",
            unlocked=maps_won >= map_target,
            progress="已达成" if maps_won >= map_target else f"{maps_won}/{map_target}",
            ratio=min(1.0, maps_won / max(1, map_target)),
            accent="gold",
        ),
        Achievement(
            key="sniper_master",
            name="狙击大师",
            description="狙击塔累计完成 20 次击杀",
            unlocked=sniper_kills >= 20,
            progress="已达成" if sniper_kills >= 20 else f"{sniper_kills}/20",
            ratio=min(1.0, sniper_kills / 20),
            accent="cyan",
        ),
        Achievement(
            key="mortar_barrage",
            name="迫击炮洗地",
            description="迫击炮累计造成 500 点命中与溅射伤害",
            unlocked=mortar_damage >= 500,
            progress="已达成" if mortar_damage >= 500 else f"{mortar_damage}/500",
            ratio=min(1.0, mortar_damage / 500),
            accent="gold",
        ),
        Achievement(
            key="iron_bastion",
            name="钢铁防线",
            description="累计成功守住 18 个攻城波次",
            unlocked=total_waves_cleared >= 18,
            progress="已达成" if total_waves_cleared >= 18 else f"{total_waves_cleared}/18",
            ratio=min(1.0, total_waves_cleared / 18),
            accent="teal",
        ),
        Achievement(
            key="tactical_veteran",
            name="战术老兵",
            description="累计完成 5 场对局并击杀 60 名敌军",
            unlocked=vet_done,
            progress=(
                "已达成" if vet_done else f"{min(total_matches, 5)}/5局 · {min(total_kills, 60)}/60"
            ),
            ratio=1.0 if vet_done else vet_ratio,
            accent="cyan",
        ),
    )


def compute_career(folder: Path | None = None) -> CareerStats:
    """扫描战报目录并聚合生涯战绩与成就，自动跳过损坏或无法解析的 JSON 文件。"""
    target_folder = report_folder() if folder is None else Path(folder)

    total_matches = 0
    completed_matches = 0
    completed_wins = 0
    perfect_wins = 0
    hard_wins = 0
    total_waves_cleared = 0
    total_kills = 0
    total_damage_taken = 0
    skipped_files = 0

    map_raw: dict[str, list[int]] = {spec.key: [0, 0, 0] for spec in ALL_MAP_SPECS}
    diff_raw: dict[str, list[int]] = {diff: [0, 0, 0] for diff in DIFFICULTIES}
    pair_raw: dict[tuple[str, str], list[int]] = {
        (spec.key, diff): [0, 0, 0] for spec in ALL_MAP_SPECS for diff in DIFFICULTIES
    }

    tower_shots: dict[str, int] = {t.name: 0 for t in TOWERS}
    tower_kills: dict[str, int] = {t.name: 0 for t in TOWERS}
    tower_builds: dict[str, int] = {t.name: 0 for t in TOWERS}
    tower_damage: dict[str, int] = {t.name: 0 for t in TOWERS}
    won_maps: set[str] = set()
    layouts = {}

    if target_folder.exists() and target_folder.is_dir():
        for path in sorted(target_folder.glob("*.json")):
            if not path.is_file():
                continue
            try:
                history = load_report(path)
                summary = summarize_match(history)
            except (OSError, ValueError, TypeError, KeyError):
                skipped_files += 1
                continue

            map_key = history[0].map_key
            difficulty = history[0].difficulty
            total_matches += 1
            if summary.complete:
                completed_matches += 1
            if summary.won:
                completed_wins += 1
                won_maps.add(map_key)
                key = (map_key, difficulty)
                if key not in layouts or layouts[key][0] < summary.final_hp:
                    last = history[-1]
                    layouts[key] = (summary.final_hp, last.rocks, tuple(last.board.items()))
                if summary.final_hp == HP and summary.total_damage == 0:
                    perfect_wins += 1
                if difficulty in ("hard", "extreme"):
                    hard_wins += 1

            total_waves_cleared += summary.waves_cleared
            total_kills += summary.total_kills
            total_damage_taken += summary.total_damage

            for bucket in (
                map_raw.get(map_key),
                diff_raw.get(difficulty),
                pair_raw.get((map_key, difficulty)),
            ):
                if bucket is None:
                    continue
                bucket[0] += 1
                if summary.won:
                    bucket[1] += 1
                    bucket[2] = max(bucket[2], summary.final_hp)

            built_in_match: set[tuple[tuple[int, int], int]] = set()
            for wave_summary in summary.waves:
                for ts in wave_summary.towers:
                    tower_shots[ts.name] += ts.shots
                    tower_kills[ts.name] += ts.kills
                    tower_damage[ts.name] += ts.damage
                    built_in_match.add((ts.cell, ts.tower_id))
            for _, kind in built_in_match:
                tower_builds[TOWERS[kind].name] += 1

    per_map = {
        spec.key: RecordBucket(
            map_key=spec.key,
            map_name=spec.name,
            difficulty="all",
            difficulty_name="全部",
            matches=map_raw[spec.key][0],
            wins=map_raw[spec.key][1],
            best_hp=map_raw[spec.key][2],
        )
        for spec in ALL_MAP_SPECS
    }
    per_difficulty = {
        diff: RecordBucket(
            map_key="all",
            map_name="全部",
            difficulty=diff,
            difficulty_name=DIFFICULTY_LABELS[diff],
            matches=diff_raw[diff][0],
            wins=diff_raw[diff][1],
            best_hp=diff_raw[diff][2],
        )
        for diff in DIFFICULTIES
    }
    records = tuple(
        RecordBucket(
            map_key=spec.key,
            map_name=spec.name,
            difficulty=diff,
            difficulty_name=DIFFICULTY_LABELS[diff],
            matches=pair_raw[(spec.key, diff)][0],
            wins=pair_raw[(spec.key, diff)][1],
            best_hp=pair_raw[(spec.key, diff)][2],
        )
        for spec in ALL_MAP_SPECS
        for diff in DIFFICULTIES
    )

    fav_name = "暂无"
    fav_kind: int | None = None
    best_tower_score = (0, 0, 0)
    for idx, t in enumerate(TOWERS):
        score = (tower_shots[t.name], tower_builds[t.name], -idx)
        if (tower_shots[t.name] > 0 or tower_builds[t.name] > 0) and score > best_tower_score:
            best_tower_score = score
            fav_name = t.name
            fav_kind = idx

    achievements = _build_achievements(
        total_matches=total_matches,
        completed_wins=completed_wins,
        perfect_wins=perfect_wins,
        hard_wins=hard_wins,
        maps_won=len(won_maps),
        sniper_kills=tower_kills[TOWERS[1].name],
        mortar_damage=tower_damage[TOWERS[2].name],
        total_waves_cleared=total_waves_cleared,
        total_kills=total_kills,
    )
    win_rate = completed_wins / total_matches if total_matches else 0.0

    return CareerStats(
        total_matches=total_matches,
        completed_matches=completed_matches,
        completed_wins=completed_wins,
        win_rate=win_rate,
        per_map=per_map,
        per_difficulty=per_difficulty,
        records=records,
        total_waves_cleared=total_waves_cleared,
        total_kills=total_kills,
        total_damage_taken=total_damage_taken,
        favorite_tower=fav_name,
        favorite_tower_kind=fav_kind,
        tower_shots=tower_shots,
        tower_kills=tower_kills,
        tower_builds=tower_builds,
        tower_damage=tower_damage,
        skipped_files=skipped_files,
        achievements=achievements,
        layouts=tuple(layouts.items()),
    )


class CareerView:
    """独立极简视觉化生涯战绩与成就界面（动态适配 W×H，悬停卡片查看完整详情）。"""

    def __init__(
        self,
        folder: Path | None = None,
        *,
        stats: CareerStats | None = None,
        on_close: Callable[[], None] | None = None,
    ):
        import pygame as pg

        from .art import H, W

        self.folder = folder
        self.on_close = on_close
        self.stats = stats if stats is not None else compute_career(folder)
        self.s = pg.Surface((W, H))
        self.mouse: tuple[int, int] = (-1, -1)
        self.buttons: list[tuple[pg.Rect, str]] = []
        self._pulse = 0.0

    def refresh(self) -> None:
        """重新扫描战报目录并更新生涯统计。"""
        self.stats = compute_career(self.folder)

    def update(self, dt: float) -> None:
        """推进轻量徽章光晕脉动计时器。"""
        self._pulse += max(0.0, dt)

    def key(self, k: int) -> None:
        """支持 Esc 返回与 R 键刷新战绩。"""
        import pygame as pg

        if k == pg.K_ESCAPE:
            if self.on_close is not None:
                self.on_close()
        elif k == pg.K_r:
            self.refresh()

    def click(self, button: int) -> None:
        """处理顶栏刷新/返回按钮点击，支持右键返回。"""
        if button == 3:
            if self.on_close is not None:
                self.on_close()
            return
        if button != 1:
            return
        for area, action in reversed(self.buttons):
            if area.collidepoint(self.mouse):
                if action == "close" and self.on_close is not None:
                    self.on_close()
                elif action == "refresh":
                    self.refresh()
                return

    def draw(self) -> "pg.Surface":
        """绘制锻铁黄铜风格的生涯战绩与 2×4 成就徽章墙（动态适配 W×H）。"""
        import math

        import pygame as pg

        from .art import (
            BG,
            COLORS,
            CYAN,
            GOLD,
            INK,
            MUTED,
            ORANGE,
            RED,
            TEAL,
            H,
            W,
            glow,
            ln,
            rect,
            tower,
            txt,
        )
        from .ui_skin import (
            TYPO,
            draw_badge,
            draw_card,
            draw_icon,
            draw_panel,
            draw_screen_header,
            draw_stat_bar,
            draw_tooltip,
        )

        s = self.s
        stats = self.stats
        self.buttons = []
        hover_tip: tuple[str, tuple[int, int], str] | None = None
        s.fill(BG)

        margin = 24
        content_w = W - 2 * margin
        hdr_h = 64

        # 统一顶栏：标题 + 成就徽章数 + 可选损坏过滤提示 + 刷新/返回
        unlocked_cnt = sum(1 for a in stats.achievements if a.unlocked)
        header_chips: list[tuple[str, str, str]] = [
            (f"{unlocked_cnt} / {len(stats.achievements)}", GOLD if unlocked_cnt else MUTED, "star")
        ]
        if stats.skipped_files > 0:
            header_chips.append((f"已过滤 {stats.skipped_files}", ORANGE, "warning"))
        hdr_btns = draw_screen_header(
            s,
            "生涯战绩",
            chips=header_chips,
            actions=[("refresh", "retry", "normal")],
            mouse=self.mouse,
            height=hdr_h,
            back_action="close",
            back_label="返回",
            back_badge="Esc",
        )
        self.buttons.extend(hdr_btns)
        for rect_h, act_h in hdr_btns:
            if act_h == "refresh" and rect_h.collidepoint(self.mouse):
                hover_tip = ("刷新战绩 [R]", self.mouse, GOLD)
        if stats.skipped_files > 0 and pg.Rect(300, 16, 140, 32).collidepoint(self.mouse):
            hover_tip = (
                f"已自动过滤 {stats.skipped_files} 份格式损坏的本地战报",
                self.mouse,
                ORANGE,
            )

        # 第一行：5 张高密度视觉 KPI 卡片（大数字 + 图标 + 2 字标签）
        kpi_cards = [
            (
                "flag",
                "通关",
                f"{stats.completed_wins} / {stats.total_matches}",
                TEAL,
                f"总对局 {stats.total_matches} 场 · 完赛 {stats.completed_matches} 场 · 通关 {stats.completed_wins} 场",
            ),
            (
                "career",
                "胜率",
                f"{stats.win_rate * 100:.0f}%",
                GOLD if stats.win_rate >= 0.5 else INK,
                f"通关胜率 {stats.win_rate * 100:.1f}%",
            ),
            (
                "shield",
                "守波",
                f"{stats.total_waves_cleared}",
                CYAN,
                f"累计守住 {stats.total_waves_cleared} 波 · 累计损血 {stats.total_damage_taken}",
            ),
            (
                "sword",
                "击杀",
                f"{stats.total_kills}",
                ORANGE,
                f"累计击溃 {stats.total_kills} 名敌军",
            ),
            (
                "star",
                "最爱",
                stats.favorite_tower,
                COLORS[stats.favorite_tower_kind]
                if stats.favorite_tower_kind is not None
                else MUTED,
                (
                    f"{stats.favorite_tower} · 建造 {stats.tower_builds.get(stats.favorite_tower, 0)} 座 · "
                    f"开火 {stats.tower_shots.get(stats.favorite_tower, 0)} 次"
                    if stats.favorite_tower_kind is not None
                    else "完成首场作战后统计偏爱防塔"
                ),
            ),
        ]
        kpi_gap = 14
        card_w = (content_w - 4 * kpi_gap) // 5
        kpi_y = 78
        kpi_h = 90
        for idx, (icon_name, short_label, value_text, accent, tip_text) in enumerate(kpi_cards):
            cx = margin + idx * (card_w + kpi_gap)
            cbox = pg.Rect(cx, kpi_y, card_w, kpi_h)
            draw_panel(s, cbox, style="card", accent=accent)
            if idx == 4 and stats.favorite_tower_kind is not None:
                tower(s, cx + 38, kpi_y + kpi_h // 2, stats.favorite_tower_kind, 20)
            else:
                draw_icon(s, icon_name, cx + 38, kpi_y + kpi_h // 2, 28, accent)
            txt(s, short_label, cx + 70, kpi_y + 26, TYPO["caption"], MUTED, True)
            txt(
                s,
                value_text,
                cx + 70,
                kpi_y + 58,
                TYPO["h1"] if idx != 4 else 21,
                accent,
                True,
                maxw=card_w - 82,
                ellipsis=True,
            )
            if cbox.collidepoint(self.mouse):
                hover_tip = (tip_text, self.mouse, accent)

        # 第二行左：地图与难度战绩表（与主界面 732 / 748 分栏齐平）
        row2_y = 182
        row2_h = 244
        left_x = margin
        left_w = 732 - left_x
        left_right = left_x + left_w
        left_cx = left_x + left_w // 2
        draw_panel(s, (left_x, row2_y, left_w, row2_h), style="panel", accent="#8c724b")
        draw_icon(s, "map", left_x + 24, row2_y + 28, 19, GOLD)
        txt(s, "战绩", left_x + 44, row2_y + 28, TYPO["h2"], INK, True)
        pass_b = stats.per_map["pass"]
        citadel_b = stats.per_map["citadel"]
        txt(
            s,
            f"灰壁 {pass_b.wins}/{pass_b.matches}   ·   中庭 {citadel_b.wins}/{citadel_b.matches}",
            left_right - 22,
            row2_y + 28,
            TYPO["caption"],
            MUTED,
            True,
            "right",
        )
        if stats.total_matches == 0:
            ln(s, "#464f62", (left_x + 18, row2_y + 52), (left_right - 18, row2_y + 52))
            empty_box = pg.Rect(left_x + 44, row2_y + 80, left_w - 88, 136)
            draw_card(s, empty_box, accent="#8c724b", radius=12)
            draw_icon(s, "flag", left_cx, row2_y + 120, 28, GOLD)
            txt(s, "尚未完成任何对局", left_cx, row2_y + 160, TYPO["h2"], INK, True, "center")
            txt(
                s,
                "返回主界面开始征战后，此处将自动记录各图胜率与最高剩余生命",
                left_cx,
                row2_y + 190,
                TYPO["caption"],
                MUTED,
                False,
                "center",
                left_w - 132,
                ellipsis=True,
            )
        else:
            diff_colors = {
                "novice": TEAL,
                "standard": CYAN,
                "hard": ORANGE,
                "extreme": RED,
            }
            pair_map = {(rec.map_key, rec.difficulty): rec for rec in stats.records}
            col_div1 = left_x + 112
            col_div2 = col_div1 + (left_right - 16 - col_div1) // 2
            pass_cx = (col_div1 + col_div2) // 2
            cit_cx = (col_div2 + left_right - 16) // 2
            txt(
                s,
                "难度",
                (left_x + 16 + col_div1) // 2,
                row2_y + 58,
                TYPO["caption"],
                MUTED,
                True,
                "center",
            )
            txt(
                s,
                "灰壁关隘（胜/场 · 最佳）",
                pass_cx,
                row2_y + 58,
                TYPO["caption"],
                GOLD,
                True,
                "center",
            )
            txt(
                s,
                "余烬中庭（胜/场 · 最佳）",
                cit_cx,
                row2_y + 58,
                TYPO["caption"],
                CYAN,
                True,
                "center",
            )
            ln(s, "#464f62", (left_x + 18, row2_y + 72), (left_right - 18, row2_y + 72))

            def _draw_cell_bucket(rec: RecordBucket, col_x0: int) -> None:
                mid_y = ry + 16
                txt(
                    s,
                    f"{rec.wins}/{rec.matches}",
                    col_x0 + 56,
                    mid_y,
                    TYPO["body"] - 1,
                    TEAL if rec.wins else (INK if rec.matches else MUTED),
                    True,
                    "center",
                )
                rate_str = f"{rec.win_rate * 100:.0f}%" if rec.matches else "—"
                txt(
                    s,
                    rate_str,
                    col_x0 + 134,
                    mid_y,
                    TYPO["caption"],
                    INK if rec.matches else MUTED,
                    False,
                    "center",
                )
                hp_col = GOLD if rec.best_hp == HP else TEAL if rec.wins else MUTED
                if rec.wins:
                    draw_icon(s, "heart", col_x0 + 192, mid_y, 13, hp_col)
                    txt(
                        s,
                        f"{rec.best_hp}/{HP}",
                        col_x0 + 206,
                        mid_y,
                        TYPO["body"] - 1,
                        hp_col,
                        True,
                    )
                else:
                    txt(s, "—", col_x0 + 224, mid_y, TYPO["body"] - 1, MUTED, False, "center")

            def _fmt_bucket_tip(rec: RecordBucket) -> str:
                short_map = rec.map_name[:2] if rec.map_key == "pass" else rec.map_name[-2:]
                if not rec.matches:
                    return f"{short_map} 暂无"
                rate = f"{rec.win_rate * 100:.0f}%"
                best = f"{rec.best_hp}/{HP}" if rec.wins else "未通"
                return f"{short_map} {rec.wins}/{rec.matches}({rate}) {best}"

            for row_idx, diff in enumerate(DIFFICULTIES):
                ry = row2_y + 80 + row_idx * 39
                row_rect = pg.Rect(left_x + 16, ry, left_w - 32, 33)
                hovered_row = row_rect.collidepoint(self.mouse)
                diff_col = diff_colors.get(diff, INK)
                bg_row = (
                    "#2c3445" if hovered_row else ("#222836" if row_idx % 2 == 0 else "#1b202b")
                )
                rect(s, bg_row, row_rect, 8)
                if hovered_row:
                    rect(s, diff_col, row_rect, 8, 1)

                draw_badge(
                    s,
                    (left_x + 16 + col_div1) // 2,
                    ry + 6,
                    DIFFICULTY_SHORT_LABELS[diff],
                    color=diff_col,
                    bg="#161a24",
                    font_size=TYPO["caption"] - 1,
                    height=20,
                    align="center",
                )
                ln(s, "#464f62", (col_div1, ry + 6), (col_div1, ry + 27))
                p_rec = pair_map[("pass", diff)]
                c_rec = pair_map[("citadel", diff)]
                _draw_cell_bucket(p_rec, col_div1)
                ln(s, "#464f62", (col_div2, ry + 6), (col_div2, ry + 27))
                _draw_cell_bucket(c_rec, col_div2)

                if hovered_row:
                    hover_tip = (
                        f"{DIFFICULTY_LABELS[diff]}  |  "
                        f"{_fmt_bucket_tip(p_rec)}  |  {_fmt_bucket_tip(c_rec)}",
                        self.mouse,
                        diff_col,
                    )

        # 第二行右：防塔累计数据 (748..W-24)
        right_x = 748
        right_w = W - right_x - margin
        r_inner_x = right_x + 18
        r_inner_w = right_w - 36
        draw_panel(s, (right_x, row2_y, right_w, row2_h), style="panel", accent=CYAN)
        draw_icon(s, "stats", right_x + 26, row2_y + 28, 19, CYAN)
        txt(s, "防塔", right_x + 46, row2_y + 28, TYPO["h2"], INK, True)
        ln(s, "#464f62", (r_inner_x, row2_y + 52), (r_inner_x + r_inner_w, row2_y + 52))
        max_metric = max(1, *stats.tower_builds.values())
        txt(s, "横条表示建造数量", right_x + right_w - 20, row2_y + 28, 13, MUTED, False, "right")
        bar_x = r_inner_x + 126
        bar_w = max(108, r_inner_w - 280)
        for idx, t in enumerate(TOWERS):
            ty = row2_y + 66 + idx * 42
            tbox = pg.Rect(r_inner_x, ty, r_inner_w, 36)
            rect(s, "#222836", tbox, 8)
            rect(s, "#464f62", tbox, 8, 1)
            tower(s, r_inner_x + 24, ty + 18, idx, 14)
            txt(s, t.name, r_inner_x + 48, ty + 18, TYPO["body"], COLORS[idx], True)
            builds = stats.tower_builds[t.name]
            shots = stats.tower_shots[t.name]
            kills = stats.tower_kills[t.name]
            dmg = stats.tower_damage[t.name]
            draw_stat_bar(
                s,
                (bar_x, ty + 13, bar_w, 10),
                builds,
                max_metric,
                color=COLORS[idx],
                radius=4,
            )
            chip_text = f"射{shots}  杀{kills}" if idx != 3 else f"建{builds}"
            txt(
                s,
                chip_text,
                r_inner_x + r_inner_w - 10,
                ty + 18,
                TYPO["caption"],
                INK if builds or shots else MUTED,
                True,
                "right",
            )
            if tbox.collidepoint(self.mouse):
                detail = (
                    f"{t.name}：建造 {builds} 座 · 射击 {shots} 次 · 击杀 {kills} · 伤害 {dmg}"
                    if idx != 3
                    else f"{t.name}：累计建造 {builds} 座"
                )
                hover_tip = (detail, self.mouse, COLORS[idx])

        # 第三行：2×4 成就徽章墙（底边 <= 784，留出 16px 画布底边距）
        ach_y = 442
        ach_h = H - ach_y - 16
        draw_panel(s, (margin, ach_y, content_w, ach_h), style="panel", accent=GOLD)
        draw_icon(s, "career", margin + 26, ach_y + 30, 20, GOLD)
        txt(s, "成就", margin + 48, ach_y + 30, TYPO["h2"], INK, True)
        txt(
            s,
            f"{unlocked_cnt} / {len(stats.achievements)}",
            margin + 100,
            ach_y + 30,
            TYPO["body"],
            GOLD,
            True,
        )

        accent_map = {"gold": GOLD, "teal": TEAL, "cyan": CYAN, "orange": ORANGE}
        bx0 = margin + 20
        by0 = ach_y + 58
        grid_w = content_w - 40
        col_gap = 14
        row_gap = 14
        badge_w = (grid_w - 3 * col_gap) // 4
        badge_h = 128
        pulse_alpha = round(54 + 22 * math.sin(self._pulse * 2.4))

        for idx, ach in enumerate(stats.achievements):
            row = idx // 4
            col = idx % 4
            bx = bx0 + col * (badge_w + col_gap)
            by = by0 + row * (badge_h + row_gap)
            abox = pg.Rect(bx, by, badge_w, badge_h)
            accent = accent_map.get(ach.accent, GOLD)
            hovered = abox.collidepoint(self.mouse)

            draw_card(
                s,
                abox,
                selected=ach.unlocked,
                hover=hovered,
                enabled=True,
                accent=accent if ach.unlocked else "#464f62",
                stripe=ach.unlocked,
                radius=12,
            )
            medal_icon = ("flag", "shield", "sword", "map", "target", "fire", "shield", "career")[
                idx
            ]
            metal = accent if ach.unlocked else "#8894a8"
            mx, my = bx + 34, by + 33
            for d in (-1, 1):
                x = mx + d * 7
                pg.draw.polygon(
                    s,
                    "#a44938" if ach.unlocked else "#4e576e",
                    [
                        (x - 5, my + 7),
                        (x + 5, my + 7),
                        (x + 5, my + 25),
                        (x, my + 21),
                        (x - 5, my + 25),
                    ],
                )
            for radius, color in ((19, "#10131e"), (17, metal), (14, "#2b3040")):
                pg.draw.circle(s, color, (mx, my), radius)
            draw_icon(s, medal_icon, mx, my, 18, metal)
            if ach.unlocked:
                glow(s, bx + 34, by + 36, 22, accent, pulse_alpha)
                draw_icon(s, medal_icon, mx, my, 18, accent)
                txt(
                    s,
                    ach.name,
                    bx + 62,
                    by + 32,
                    TYPO["body"] + 2,
                    INK,
                    True,
                    maxw=badge_w - 150,
                    ellipsis=True,
                )
                draw_badge(
                    s,
                    bx + badge_w - 14,
                    by + 20,
                    "已达成",
                    color=accent,
                    bg="#161a24",
                    icon="check",
                    font_size=TYPO["micro"],
                    height=22,
                    align="right",
                )
                txt(
                    s,
                    ach.description,
                    bx + 18,
                    by + 74,
                    TYPO["caption"],
                    MUTED,
                    False,
                    "left",
                    badge_w - 34,
                    ellipsis=True,
                )
                draw_stat_bar(
                    s, (bx + 18, by + 100, badge_w - 36, 7), 1.0, 1.0, color=accent, radius=3
                )
            else:
                txt(
                    s,
                    ach.name,
                    bx + 60,
                    by + 32,
                    TYPO["body"] + 1,
                    INK if hovered else MUTED,
                    True,
                    maxw=badge_w - 166,
                    ellipsis=True,
                )
                txt(
                    s,
                    ach.progress,
                    bx + badge_w - 14,
                    by + 32,
                    TYPO["caption"] - 1,
                    GOLD if ach.ratio > 0 else MUTED,
                    True,
                    "right",
                    112,
                    ellipsis=True,
                )
                txt(
                    s,
                    ach.description,
                    bx + 18,
                    by + 70,
                    TYPO["caption"],
                    INK if hovered else MUTED,
                    False,
                    "left",
                    badge_w - 34,
                    ellipsis=True,
                )
                draw_stat_bar(
                    s,
                    (bx + 18, by + 98, badge_w - 36, 8),
                    ach.ratio,
                    1.0,
                    color=accent,
                    radius=4,
                )

        if hover_tip is not None and self.stats.layouts:
            from .atlas import draw_map_emblem

            for idx, diff in enumerate(DIFFICULTIES):
                if pg.Rect(left_x + 16, row2_y + 80 + idx * 39, left_w - 32, 33).collidepoint(
                    self.mouse
                ):
                    key = "pass" if self.mouse[0] < col_div2 else "citadel"
                    saved = dict(self.stats.layouts).get((key, diff))
                    if saved and self.mouse[0] > col_div1:
                        hp, rocks, towers = saved
                        draw_panel(s, (748, row2_y, right_w, row2_h), style="panel", accent=GOLD)
                        draw_map_emblem(
                            s, (766, row2_y + 18, 200, 200), key, rocks=rocks, towers=towers
                        )
                        txt(s, "最佳通关防线", 994, row2_y + 65, 20, GOLD, True)
                        txt(
                            s,
                            f"炉心 {hp}/{HP}   ·   {len(towers)} 座建筑",
                            994,
                            row2_y + 110,
                            16,
                            INK,
                            True,
                        )
                        txt(s, "同地图、同难度剩余生命最高", 994, row2_y + 154, 14, MUTED)
        if hover_tip is not None:
            draw_tooltip(s, hover_tip[0], hover_tip[1], accent=hover_tip[2])
        return s
