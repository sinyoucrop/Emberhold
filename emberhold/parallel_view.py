"""沙盒的三路对照视窗。唯一时钟驱动三份现有回放记录。"""

import pygame as pg

from .art import CYAN, GOLD, INK, MUTED, TEAL, rect, txt
from .atlas import draw_map_emblem
from .ui_skin import draw_panel


def draw_parallel(g):
    s = g.s
    s.fill("#0d121d")
    total = max(len(e.result.frames) for e in g.entries)
    t = min(total - 1, int(g.sync_time))
    txt(s, "三军同场推演", 42, 51, 26, GOLD, True)
    txt(s, f"第 {t + 1} / {total} 拍", 1236, 51, 18, INK, True, "right")
    for n, e in enumerate(g.entries):
        x = 34 + n * 409
        c = (GOLD, CYAN, TEAL)[n]
        draw_panel(s, (x, 94, 394, 570), style="panel", accent=c)
        txt(s, e.label, x + 20, 127, 20, c, True)
        count = len(e.result.frames)
        txt(s, "结束" if t >= count - 1 else "交战", x + 372, 127, 14, MUTED, True, "right")
        side = 356
        draw_map_emblem(
            s,
            (x + 19, 164, side, side),
            g.map_key,
            rocks=g.terrain.rocks,
            towers=tuple(g.board.items()),
            team=e.decision.team,
            accent=c,
        )
        frames = e.result.frames[: t + 1]
        f = frames[-1]
        for q, _, _ in f.after.values():
            px, py = (int((v + 0.5) * (side - 6) / g.spec.size) for v in q)
            pg.draw.circle(s, "#101520", (x + 22 + px, 167 + py), 7)
            pg.draw.circle(s, "#fff5d0", (x + 22 + px, 167 + py), 5)
        kills = sum(dead for fr in frames for *_, dead in fr.shots)
        leaks = sum(len(fr.events) for fr in frames)
        txt(
            s,
            f"损血 {f.damage}     击杀 {kills}     突破 {leaks}",
            x + 197,
            556,
            17,
            INK,
            True,
            "center",
        )
        txt(
            s,
            f"实际在场 {len(f.after)}   /   编队 {len(e.decision.team)} 人",
            x + 197,
            596,
            14,
            MUTED,
            False,
            "center",
        )
        rect(s, "#303949", (x + 21, 629, 352, 5))
        rect(s, c, (x + 21, 629, round(352 * len(frames) / count), 5))
    txt(s, "亮点为在场单位   ·   颜色线为行军路线", 640, 705, 15, INK, False, "center")
    txt(
        s,
        "空格  暂停 / 继续       ← →  逐拍       V 或点击返回",
        640,
        745,
        16,
        GOLD,
        True,
        "center",
    )
