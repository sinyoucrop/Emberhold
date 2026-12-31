"""Pixel scenery. All animation is derived from the display clock and public combat data."""

from functools import lru_cache
from math import cos, sin, tau

import pygame as pg


@lru_cache(256)
def cliff_tile(mask, basalt, variant, cell):
    """Half-resolution cut stone with N/E/S/W neighbours and a separate south face."""
    n, e, b, w = mask & 1, mask & 2, mask & 4, mask & 8
    t = pg.Surface((16, 16), pg.SRCALPHA)
    if basalt:
        colors = ("#161521", "#382535", "#583248", "#865262", "#ac6c64", "#d38b63", "#ffd293")
    else:
        colors = ("#111b2a", "#223248", "#324761", "#50677f", "#748fa2", "#9cb7c2", "#d8ebdb")

    def bar(x, y, width, height, c):
        t.fill(colors[c], (x, y, width, height))

    def poly(c, *pts):
        pg.draw.polygon(t, colors[c], pts)

    # Chip only the exposed corners; full edges meet adjacent tiles without gaps.
    h = 16 if b else 10
    left = 0 if w else 1
    r = 16 if e else 15
    bar(0, 0, 16, 16, 0)
    bar(left, 0, r - left, 15 if not b else 16, 1)
    if not b:
        for i in range(3):
            x = i * 5 + left
            width = min(4, r - x)
            bar(x, h, width, 4, 2)
            bar(x, h, 1, 3, 3)
            bar(x + 1, h + 3, 2, 1, 1)
            if (variant + i) % 3 == 1:
                bar(x + 1, h + 1, 2, 1, 3)
        bar(left, h, r - left, 1, 1)
    base_y = 0 if n else 1
    bar(left, base_y, r - left, h - base_y, 4)
    shift = variant % 4
    # Chisel fractures never spill into the neighbouring tile.
    poly(
        3,
        (left, h - 2),
        (6 + shift, 3),
        (6 + shift, h - 3),
        (r - 1, h - 6),
        (r - 1, h - 1),
        (left, h - 1),
    )
    poly(5, (left, base_y), (r - 1, base_y), (6 + shift, 3), (left, h - 3))
    poly(4, (left, base_y + 1), (3 + shift, base_y), (left, 5))
    if not b:
        bar(left, h - 1, r - left, 1, 2)
        bar(left + 1, h - 2, 4, 1, 4)
        bar(r - 4, h - 1, 3, 1, 3)
    if not n:
        bar(left, 1, r - left, 1, 6)
        bar(left + 2 + shift, 2, 3, 1, 6)
    if not w:
        bar(left, base_y + 1, 1, h - base_y - 2, 5)
    if not e:
        bar(r - 1, base_y + 1, 1, h - base_y - 1, 2)
    seam = 6 + shift
    bar(seam, 2, 1, 2, 3)
    bar(seam - 1, 4, 1, 2, 2)
    bar(seam, 4, 1, 2, 5)
    bar(seam - 3, 6, 2, 1, 3)
    bar(11, 3 + variant % 2, 2, 1, 5)
    if basalt:
        t.fill("#612733", (seam, 3, 1, 2))
        t.fill("#ff703c", (seam - 1, 4, 1, 2))
        t.fill("#ffc65e", (seam - 2, 6, 2, 1))
        if not b:
            t.fill("#fa6239", (seam - 2, h + 1, 1, 2))
            t.fill("#ffbd5e", (seam - 2, h + 1, 1, 1))
    elif variant % 3 != 1:
        x = left + 1 if variant % 2 else r - 5
        t.fill("#486160", (x, h - 2, 4, 2))
        t.fill("#719061", (x, h - 3, 3, 2))
        t.fill("#afbc6e", (x + 1, h - 3, 2, 1))
        if not b:
            t.fill("#4a6a56", (x + 1, h, 1, 2))
    for x, exposed in [(0, not w), (15, not e)]:
        if not exposed:
            continue
        d = 1 if x == 0 else -1
        if not n:
            for xx, yy in [(x, 0), (x, 1), (x + d, 0)]:
                t.set_at((xx, yy), (0, 0, 0, 0))
            t.set_at((x + d, 1), colors[0])
        if not b:
            t.set_at((x, 15), (0, 0, 0, 0))
            t.set_at((x + d, 14), colors[0])
    return pg.transform.scale(t, (cell, cell))


@lru_cache(192)
def _furnace(stage, phase):
    """32×34 hand-drawn smithy. Keep the silhouette fixed while the crystal floats."""
    t = pg.Surface((32, 34), pg.SRCALPHA)
    ink, plum, iron, light = "#120f1c", "#2c2230", "#495067", "#86859a"
    rust, copper, gold, sun = "#72341e", "#bc6127", "#f7a63a", "#ffe490"
    fire = ["#fff5bc", "#ffe694", "#ffb65f", "#ff7863", iron][stage]
    lava = ["#fd8129", "#ff7025", "#ed4124", "#b82833", plum][stage]
    crystal = ["#4bf1dc", "#52e4c9", "#ffc647", "#ff534d", iron][stage]

    def bar(x, y, w, h, c):
        t.fill(c, (x, y, w, h))

    def line(c, *points):
        pg.draw.lines(t, c, False, points)

    def poly(c, *pts):
        pg.draw.polygon(t, c, pts)

    # Faceted octagonal masonry.
    pg.draw.ellipse(t, (10, 9, 18, 150), (0, 25, 32, 9))
    poly(ink, (2, 23), (8, 18), (24, 18), (29, 23), (29, 29), (23, 32), (8, 32), (2, 29))
    poly(iron, (3, 23), (9, 19), (22, 19), (28, 23), (28, 28), (22, 31), (9, 31), (3, 28))
    bar(5, 24, 22, 4, plum)
    bar(7, 26, 18, 3, ink)
    for x in range(9, 24, 3):
        bar(x, 26, 2, 2, lava)
        bar(x, 26, 1, 1, fire)
    bar(9, 29, 14, 1, copper)
    bar(9, 30, 14, 1, rust)
    # Counter-rotating brass cogs and two hot flues.
    for x, d in [(6, 1), (25, -1)]:
        bar(x - 2, 10, 5, 16, ink)
        bar(x - 1, 11, 3, 12, rust)
        bar(x - 1, 12, 1, 10, copper)
        for y in [11, 15, 20]:
            bar(x - 2, y, 5, 2, ink)
            bar(x - 1, y, 3, 1, gold)
        bar(x, 13, 1, 2, lava)
        if stage != 4:
            bar(x - 1, 9, 3, 1, fire)
        pg.draw.circle(t, ink, (x, 24), 5)
        for i in range(8):
            a = tau * (i / 8 + d * phase / 192)
            bar(x + round(4 * cos(a)), 24 + round(4 * sin(a)), 2, 2, copper)
        pg.draw.circle(t, gold, (x, 24), 3)
        pg.draw.circle(t, rust, (x, 24), 2)
        bar(x, 24, 1, 1, sun)
    # Brass armillary ring behind the suspended stone.
    pg.draw.circle(t, ink, (16, 14), 10)
    pg.draw.circle(t, rust, (16, 14), 9)
    pg.draw.circle(t, gold, (16, 13), 8, 1)
    pg.draw.circle(t, plum, (16, 14), 7)
    pg.draw.circle(t, lava, (16, 14), 6)
    pg.draw.circle(t, rust if stage < 4 else ink, (16, 14), 5)
    for i in range(4):
        a = tau * (i / 4 + phase / 96)
        x, y = round(16 + 9 * cos(a)), round(14 + 9 * sin(a))
        bar(x - 1, y - 1, 3, 3, ink)
        bar(x - 1, y - 1, 2, 2, copper)
        bar(x, y, 1, 1, fire)
    y = 13 + round(sin(phase * tau / 24))
    poly(ink, (16, y - 8), (21, y), (16, y + 7), (11, y))
    poly(crystal, (16, y - 7), (20, y), (16, y + 6), (12, y))
    poly("#fffcc7" if stage < 4 else light, (16, y - 6), (16, y + 2), (13, y))
    poly("#278c98" if stage < 2 else rust, (16, y + 5), (19, y), (16, y + 1))
    if stage != 4:
        bar(15, y - 2, 2, 3, "#ffffff")
    bar(8, 22, 16, 4, ink)
    bar(9, 22, 14, 1, sun)
    bar(9, 23, 14, 1, copper)
    bar(10, 24, 12, 1, rust)
    if stage >= 1:
        line(ink, (21, 22), (20, 24), (22, 25))
    if stage >= 2:
        line(ink, (14, 13), (17, 14), (16, 16), (18, 17))
    if stage >= 3:
        line(ink, (6, 11), (5, 14), (7, 15), (6, 17))
    return pg.transform.scale2x(t)


def furnace(s, x, y, r, ratio, pulse):
    stage = (
        4
        if ratio <= 0
        else 3
        if ratio <= 0.25
        else 2
        if ratio <= 0.5
        else 1
        if ratio <= 0.75
        else 0
    )
    phase = 0 if stage == 4 else int(pulse * 14) % 24
    tile = _furnace(stage, phase)
    if r != 20:
        tile = pg.transform.scale_by(tile, r / 20)
    s.blit(tile, tile.get_rect(midbottom=(round(x), round(y + 0.95 * r))))


def draw_scene(game):
    """Replay-safe ambient animation on the baked terrain layer."""
    if game.spec.key == "citadel":
        from .art import center

        px, py = center(game.spec.core, game.metrics)
        dial = _astrolabe(0 if game.deck.reduced else int(game._anim_phase * 12) % 64)
        game.s.blit(dial, (px - 69, py - 69))
    from .outposts import draw_outposts

    draw_outposts(game)
    if game.deck.reduced:
        return
    from .patrol import draw_patrol

    draw_patrol(game)
    if game.mode == "play" and game.index + 1 == len(game.spec.budget) and game.frame < 5:
        m = game.metrics
        span = m.cell * m.size
        t = game.frame / 5
        silhouette = wyrm(int(t * 16) % 8, True)
        clip = game.s.get_clip()
        game.s.set_clip((m.x, m.y, span, span))
        game.s.blit(
            silhouette,
            (m.x - 340 + round((span + 340) * t), m.y + round(span * (0.78 - 0.58 * t)) - 120),
        )
        game.s.set_clip(clip)


@lru_cache(64)
def _astrolabe(frame):
    """The engraved mechanism lies within the sanctuary, never on a buildable tile."""
    s = pg.Surface((138, 138), pg.SRCALPHA)
    origin = (69, 69)
    for r, c, w in (
        (60, (255, 123, 58, 46), 1),
        (52, (24, 19, 28, 174), 7),
        (54, (234, 155, 77, 121), 2),
        (48, (234, 155, 77, 72), 1),
        (41, (13, 15, 23, 125), 4),
        (37, (246, 184, 74, 110), 1),
    ):
        pg.draw.circle(s, c, origin, r, w)
    for n in range(32):
        a = tau * (n + frame / 64) / 32

        def point(radius, offset=0, theta=a):
            return (
                69 + round(radius * cos(theta) - offset * sin(theta)),
                69 + round(radius * sin(theta) + offset * cos(theta)),
            )

        if n % 4 == 0:
            pg.draw.polygon(
                s, (58, 41, 44, 204), [point(62), point(52, 6), point(42), point(52, -6)]
            )
            pg.draw.polygon(
                s, (240, 171, 85, 189), [point(60), point(52, 4), point(44), point(52, -4)], 1
            )
            pg.draw.circle(s, (255, 196, 102, 230), point(52), 2)
        else:
            pg.draw.line(s, (241, 179, 83, 137), point(50), point(53), 2)
        pg.draw.line(s, (181, 119, 74, 135), point(38, theta=-a), point(43, theta=-a), 2)
    return s


def gate_flare(g):
    """A moving lintel above the actual attacking gates."""
    from .art import center, glow

    if g.mode != "play" or g.deck.reduced:
        return
    b = g.battle
    gates = {o[1][0] for o in b.decision.team}
    t = g.frame
    for q in gates:
        x, y = center(q, g.metrics)
        if t < 1.5:
            glow(g.s, x, y, 42, "#ff7437", round(145 * (1 - t / 1.5)))
        if g.index + 1 != len(g.spec.budget) and b.modifier != "surge":
            continue
        for n in range(4):
            a = tau * n / 4 + g._anim_phase
            pt = x + round(19 * cos(a)), y + round(19 * sin(a))
            pg.draw.circle(g.s, "#ff7247", pt, 2)


@lru_cache(16)
def wyrm(beat, shadow=False):
    """A distant silhouette. The same outline crosses the ground on the final wave."""
    art = pg.Surface((68, 48), pg.SRCALPHA)
    ink = (10, 6, 20, 52) if shadow else (47, 29, 43, 255)

    def shape(points):
        pg.draw.polygon(art, ink, points)

    lift = round(18 * cos(beat * tau / 8))
    for side in (1, -1):
        tip = 24 - side * lift
        shape(
            [
                (35, 23),
                (28, 24),
                (20, tip),
                (31, tip + side * 3),
                (34, tip + side * 6),
                (37, tip + side * 5),
                (39, tip + side * 9),
                (42, tip + side * 8),
                (40, 23),
            ]
        )
    shape(
        [
            (0, 17),
            (7, 22),
            (18, 22),
            (30, 20),
            (45, 22),
            (54, 17),
            (61, 17),
            (67, 20),
            (62, 21),
            (55, 20),
            (46, 27),
            (37, 28),
            (32, 30),
            (34, 27),
            (22, 24),
            (9, 25),
            (4, 23),
        ]
    )
    shape([(52, 18), (49, 14), (58, 18)])
    shape([(42, 25), (39, 31), (35, 31), (39, 29)])
    if not shadow:
        art.fill("#ffbe65", (60, 18, 2, 1))
    return pg.transform.scale_by(art, 5 if shadow else 2)
