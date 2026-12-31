"""从逐拍记录提取战勋和镜头。既不补算战斗，也不写入存档。"""

from collections import Counter
from dataclasses import dataclass

import pygame as pg

from .art import CYAN, GOLD, INK, RED, TEAL, VIOLET, center, glow, rect, txt
from .chronicle import SNIPER_CORE_SAVE_STEPS, events
from .config import TOWERS, UNITS, dist
from .modifiers import get_modifier
from .tactics import analyze_defense


@dataclass(frozen=True)
class Moment:
    weight: int
    title: str
    detail: str
    cell: tuple[int, int]
    source: tuple[int, int] | None = None


def summarize(g):
    b = g.battle
    team = b.decision.team
    frames = b.result.frames
    marks = events(b)
    clips = {}
    awards = {}
    streak = Counter()
    pierce = Counter()
    absorbed = Counter()
    used = set()
    crossed = set()

    def award(title, detail):
        awards.setdefault(title, detail)

    for t, f in enumerate(frames):

        def scene(rank, title, detail, cell, source=None):
            if t not in clips or rank > clips[t].weight:
                clips[t] = Moment(rank, title, detail, cell, source)

        units = {i: (k, q) for i, k, q, _ in f.before}
        counts = Counter()
        guns = set()
        for q, i, _, dead in f.shots:
            guns.add(q)
            absorbed[i] += 1
            k, p = units[i]
            used.add(p)
            if not dead:
                continue
            counts[q] += 1
            start = (f.before_steps or {}).get(i)
            left = len(team[i][1]) - 1 - start if start is not None else None
            tower = b.board[q]
            if left == 1:
                award("极限拦截", "距炉心仅一步时击杀")
                scene(
                    100,
                    "极限拦截",
                    f"{TOWERS[tower].name}击杀{UNITS[k].name} · 距炉心仅 1 步",
                    p,
                    q,
                )
            if left is not None and left <= SNIPER_CORE_SAVE_STEPS and tower == 1:
                award("最后防线", "狙击塔在救核范围内完成击杀")
                scene(85, "最后防线", f"狙击优先救核 · 目标距炉心 {left} 步", p, q)
            if tower == 0:
                streak[q] = streak[q] + 1 if k == 2 else 0
                if streak[q] >= 2:
                    award("幽影猎手", "同一机枪塔连续击杀两名幽影")
            if tower == 1 and k == 1:
                pierce[q] += 1
                if pierce[q] >= 2:
                    award("破甲专家", "同一狙击塔击杀两名重甲")
        if len(guns) >= 2:
            award("火力全开", "多座炮塔同拍开火")
        for q, n in counts.items():
            if n >= 2:
                award("集群歼灭", "单次攻击至少击杀两名敌人")
                if n >= 3 and b.board[q] == 2:
                    award("一炮三响", "一炮至少击杀三名敌人")
                target = next(i for pos, i, _, _ in f.shots if pos == q)
                scene(
                    94 if n >= 3 else 76,
                    "一炮三响" if n >= 3 else "集群歼灭",
                    f"迫击炮单发击杀 {n} 名敌军",
                    units[target][1],
                    q,
                )
        for i, (k, p) in units.items():
            if k != 2:
                continue
            path = team[i][1]
            offset = (f.before_steps or {}).get(i)
            if offset is None:
                continue
            end = (
                len(path) - 1 - f.after[i][2]
                if i in f.after
                else len(path) - 1
                if any(j == i for j, _ in f.events)
                else offset
            )
            for cell in path[offset + 1 : end + 1]:
                if b.board.get(cell) == 3:
                    crossed.add(i)
                    scene(66, "幽影穿障", "相位移动穿越人工路障", cell)
        for i, _ in f.events:
            if i in crossed:
                scene(89, "防线撕裂", "幽影穿过路障后突破", g.spec.core)
            if team[i][0] == 1 and absorbed[i] >= 2:
                scene(81, "重甲强袭", f"承受 {absorbed[i]} 次命中后突破", g.spec.core)
            scene(56, "炉心受击", f"本拍 {len(f.events)} 名敌军突破", g.spec.core)
        if len({team[i][1][0] for i, _ in f.events}) >= 2:
            scene(93, "多门合击", "来自不同入口的敌军同拍突破", g.spec.core)
        for uid, reason in f.signals:
            if uid in units and reason in ("趁装填推进", "补派先锋"):
                scene(
                    75,
                    reason,
                    "观察塔进入装填" if reason == "趁装填推进" else "先锋被截杀",
                    units[uid][1],
                )
        if "集结释放" in marks.get(t, ()):
            ids = frames[t - 1].waiting if t else ()
            cells = [p for i, (_, p) in units.items() if i in ids and i not in f.waiting]
            if cells:
                scene(52, "集结出击", "等待结束 · 继续推进", cells[0])
        if t in clips:
            marks[t] = tuple(dict.fromkeys((clips[t].title, *marks.get(t, ()))))
    if frames:
        marks[len(frames) - 1] = (*marks.get(len(frames) - 1, ()), "波次结束")
    if b.result.damage == 0:
        award("铜墙铁壁", "本波炉心无损")
    if b.hp - b.result.damage == 1:
        award("风中残烛", "仅余一点生命守住")
    if 0 < b.hp <= 5 and b.result.damage < b.hp:
        award("绝地反击", "以五点或更少生命进入本波并守住")
    if g.index + 1 == len(g.spec.budget) and all(
        not h.result.damage for h in g.history[: g.index + 1]
    ):
        award("完美要塞", "所有波次零损伤")
    mod = get_modifier(b.modifier)
    if any(
        sum(
            k != 3 and dist(p, q) <= mod.effective_radius(TOWERS[k].radius)
            for q, k in b.board.items()
        )
        >= 2
        for p in used
    ):
        award("交叉火力", "实际命中格受到至少两座塔覆盖")
    if 3 in b.board.values():

        def lengths(board):
            return {
                r.gate_index: r.steps
                for r in analyze_defense(board, terrain=g.terrain, modifier=mod).safest_routes
            }

        base = lengths({q: k for q, k in b.board.items() if k != 3})
        if any(i in base and n - base[i] >= 4 for i, n in lengths(b.board).items()):
            award("迷宫大师", "相比移除全部路障，至少一门预计绕行增加四步")
    return marks, clips, awards


def spotlight(g, clip):
    m = g.metrics
    x, y = center(clip.cell, m)
    side = m.cell * m.size
    layer = pg.Surface((side, side), pg.SRCALPHA)
    layer.fill((5, 7, 16, 85))
    for q in (clip.cell, clip.source):
        if q is None:
            continue
        cx, cy = center(q, m)
        for r in range(88, 30, -6):
            pg.draw.circle(layer, (5, 7, 16, r - 30), (cx - m.x, cy - m.y), r)
    g.s.blit(layer, (m.x, m.y))
    glow(g.s, x, y, 46, GOLD, 95)
    pg.draw.circle(g.s, GOLD, (x, y), 23, 2)
    cy = 674 if y < 230 else 156
    rect(g.s, "#101725", (208, cy - 30, 332, 60), 6)
    txt(g.s, clip.title, 374, cy - 11, 20, GOLD, True, "center")
    txt(g.s, clip.detail, 374, cy + 13, 13, INK, True, "center")


def callouts(g, t, f):
    """同类至多一次，每拍至多两枚标记。"""
    b = g.battle
    chips = []

    def add(rank, i, label, c):
        if i in g.deck.tracked:
            chips.append((rank, i, label, c))

    for q, i, _, dead in f.shots:
        k = b.board[q]
        kind = b.decision.team[i][0]
        if k == 1:
            left = len(b.decision.team[i][1]) - 1 - (f.before_steps or {}).get(i, 0)
            if left <= SNIPER_CORE_SAVE_STEPS:
                add(9, i, "救核", GOLD)
            elif kind == 1:
                add(7, i, "破甲", CYAN)
            else:
                add(3, i, "◎", CYAN)
        elif k == 2:
            add(4, i, "爆破", RED)
        elif kind == 1:
            add(3, i, "盾", INK)
        elif kind == 2:
            add(5, i, "锁影", GOLD)
    signals = dict(f.signals)
    for i, (_, _, left) in f.after.items():
        if i in signals:
            add(12, i, signals[i], GOLD if i in f.waiting else CYAN)
            continue
        if left <= 2:
            add(8, i, "逼近", RED)
        if i in f.waiting:
            add(6, i, "集结", TEAL)
        elif t and i in b.result.frames[t - 1].waiting:
            add(7, i, "冲锋", GOLD)
        if b.decision.team[i][0] == 2 and "幽影穿障" in g.deck.events.get(t, ()):
            path = b.decision.team[i][1]
            if any(
                b.board.get(q) == 3
                for q in path[(f.before_steps or {}).get(i, 0) + 1 : len(path) - left]
            ):
                add(10, i, "穿障", VIOLET)
    shown = set()
    boxes = []
    for _, i, label, c in sorted(chips, reverse=True):
        if label in shown:
            continue
        x, y = g.deck.tracked[i]
        box = pg.Rect(0, 0, max(36, 14 * len(label) + 10), 18)
        box.center = (max(38, min(712, x)), max(96, y - 40))
        if box.collidelist(boxes) != -1:
            continue
        boxes.append(box)
        shown.add(label)
        rect(g.s, "#101725", box, 4)
        txt(g.s, label, *box.center, 12, c, True, "center")
        if len(boxes) == 2:
            break
