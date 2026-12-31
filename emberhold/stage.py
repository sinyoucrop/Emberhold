"""桌面战场的可选紧凑布局、动态指针和开波演出。"""

import math
from functools import lru_cache

import pygame as pg

from .art import (
    CYAN,
    GOLD,
    INK,
    MUTED,
    ORANGE,
    TEAL,
    center,
    dashed_route,
    enemy,
    gem,
    glow,
    txt,
)
from .config import TOWERS
from .ui_skin import draw_panel

# 右列缩至 32%，指针坐标按实际绘制矩形逆变换。
REGIONS = (
    (pg.Rect(0, 64, 748, 736), pg.Rect(49, 64, 748, 736)),
    (pg.Rect(748, 64, 532, 736), pg.Rect(847, 151, 420, 581)),
)


def compact(g):
    deck = getattr(g, "deck", None)
    return bool(
        deck
        and deck.compact
        and not deck.focus
        and not g.modal
        and not g.advisor
        and g.mode in ("play", "prep", "report")
        and not (g.tutorial and g.tutorial.active)
    )


def local_point(view, pos):
    if not compact(view) or pos[1] < 64:
        return pos
    for src, dest in REGIONS:
        if dest.collidepoint(pos):
            return src.left + (pos[0] - dest.left) * src.width // dest.width, src.top + (
                pos[1] - dest.top
            ) * src.height // dest.height
    return (-1, -1)


def present(g, frame):
    if not compact(g):
        return frame
    s = pg.Surface(frame.get_size())
    s.fill("#10151f")
    s.blit(frame, (0, 0), (0, 0, 1280, 64))
    for src, dst in REGIONS:
        part = frame.subsurface(src)
        s.blit(part if src.size == dst.size else pg.transform.smoothscale(part, dst.size), dst)
    for x in (26, 818):
        pg.draw.line(s, "#394153", (x, 102), (x, 741), 2)
        for y in (98, 749, 422):
            pg.draw.polygon(s, GOLD, [(x, y - 6), (x - 4, y), (x, y + 6), (x + 4, y)])
    gates = g.spec.gates
    names = g.spec.gate_names
    for i, gate in enumerate(gates):
        width = 408 // len(gates)
        x = 853 + width * i
        draw_panel(s, (x, 78, width - 6, 64), style="card", accent=GOLD)
        txt(s, names[i], x + width // 2, 95, 14, INK, True, "center")
        if g.prep:
            route = next((r for r in g.defense_map().safest_routes if r.gate_index == i), None)
            detail = f"预测 {route.steps} 步" if route else "无通路"
        else:
            team = g.battle.decision.team
            waves = {j for j, u in enumerate(team) if u[1][0] == gate}
            frames = g.battle.result.frames
            shown = frames[: int(g.frame) + 1] if g.mode == "play" else frames
            seen = {j for f in shown for j, *_ in f.before}
            detail = f"入场 {len(waves & seen)} / {len(waves)}"
        txt(s, detail, x + width // 2, 122, 13, TEAL, True, "center")
    txt(s, "F6   展开侧栏     /     F9   全景", 1057, 751, 14, MUTED, True, "center")
    return s


@lru_cache(2)
def tool_pointer(sell):
    p = pg.Surface((28, 30), pg.SRCALPHA)
    for col, w in (("#111622", 7), ("#b77646", 4)):
        pg.draw.line(p, col, (7, 8), (23, 25), w)
    if sell:
        pg.draw.circle(p, "#151821", (8, 8), 8)
        pg.draw.circle(p, "#ec8560", (8, 8), 6)
        pg.draw.polygon(p, "#141922", [(0, 0), (8, 1), (9, 8), (2, 8)])
    else:
        pg.draw.polygon(p, "#101820", [(0, 12), (12, 0), (20, 7), (7, 20)])
        pg.draw.polygon(p, "#fed084", [(3, 12), (12, 3), (17, 7), (7, 17)])
        pg.draw.line(p, "#fff6dd", (4, 12), (12, 4), 2)
    return pg.cursors.Cursor((6, 7), p)


def brief(g):
    phase = 1 - g.deck.brief / 0.92
    m = g.metrics
    b = g.battle
    s = g.s
    side = m.cell * m.size
    s.blit(g._cached_rect_veil(side, side, (4, 10, 22, 110)), (m.x, m.y))
    if phase < 0.58:
        for p, risk in g._play_field.risk.items():
            if risk > 0:
                g.deck.mark(g, p, ORANGE, min(105, round(5 * risk)))
        for q in g.spec.gates[: 1 + int(phase * 7)]:
            glow(s, *center(q, m), 36, GOLD, 168)
    orders = b.decision.rival if phase < 0.47 else b.decision.team
    if phase > 0.18:
        for path in dict.fromkeys(tuple(o[1]) for o in orders):
            dashed_route(s, path, CYAN if phase < 0.47 else GOLD, True, m)
            if phase > 0.62:
                glow(s, *center(path[0], m), 32, GOLD, 175)
    draw_panel(s, (767, 345, 481, 222), style="panel", accent=GOLD)
    label = "防线火力" if phase < 0.18 else "备选路线" if phase < 0.47 else "进攻方案已确定"
    txt(s, label, 1007, 395, 23, GOLD, True, "center")
    txt(
        s,
        f"推演 {b.decision.count} 案    /    {b.decision.paths} 条路线",
        1007,
        444,
        16,
        INK,
        True,
        "center",
    )
    for i, u in enumerate(b.decision.team[:10]):
        enemy(
            s,
            1007 + (i - (min(10, len(b.decision.team)) - 1) / 2) * 36,
            491,
            u[0],
            14,
            phase=g._anim_phase,
            variant=i,
        )
    txt(s, "方案回顾   ·   点按跳过", 1007, 539, 14, MUTED, False, "center")


def purse(g):
    s = g.s
    d = g.deck
    cash = g.cash if g.prep else g.battle.cash
    t = g._anim_phase
    if d.wallet != cash:
        d.wallet_delta = cash - d.wallet if d.wallet is not None and g.prep else 0
        d.wallet = cash
        d.wallet_at = t
    u = min(1, (t - d.wallet_at) / 0.36) if not d.reduced else 1
    value = cash - round(max(0, d.wallet_delta) * (1 - u) ** 3)
    dx = 0
    if (
        g.prep
        and g.tool in range(4)
        and TOWERS[g.tool].cost > cash
        and g.cell in g.terrain.buildable
        and not d.reduced
    ):
        dx = round(2 * math.sin(t * 31))
    if d.reduced:
        gem(s, 434, 32)
    else:
        coin = pg.Surface((28, 28), pg.SRCALPHA)
        gem(coin, 14, 14)
        w = round(28 * max(0.24, abs(math.cos(t * 2)))) if t % 5 < 1.57 else 28
        s.blit(pg.transform.scale(coin, (w, 28)), (434 + dx - w // 2, 18))
    txt(
        s,
        value,
        514 + dx,
        32,
        21,
        (TEAL if d.wallet_delta > 0 else ORANGE) if u < 1 and d.wallet_delta else GOLD,
        True,
        "right",
    )
    if not g.modal and not g.advisor and pg.Rect(210, 8, 195, 46).collidepoint(g.mouse):
        loss = 0 if g.prep else g.battle.hp - g._live_hp()
        g._set_tooltip(f"本波炉心损血 {loss}", (302, 61))
    if (
        g.mode == "report"
        and not d.reduced
        and g.index + 1 < len(g.spec.budget)
        and g._live_hp() > 0
    ):
        for i in range(4):
            a = (t - d.finish_time - 0.3 - i * 0.11) / 0.75
            if 0 < a < 1:
                gem(s, round(1100 - 666 * a), round(633 - 601 * a - 98 * math.sin(a * math.pi)))
