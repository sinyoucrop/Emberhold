"""Pixel-cut plinths, bridge timbers and rotating fittings, in 32 px board units."""

import math
from functools import lru_cache

import pygame as pg

from . import sprites

# A shot and its weapon share the same pivot even on a tier change.
PIVOT = (-4, -14, -3)
LENGTH = (18, 24, 16)
DARK = "#100f1b"
BRONZE = "#ac5b2b"
GOLD = "#ffba51"
LIGHT = "#fff2b6"
STEEL = "#65667a"
SILVER = "#b8c9d7"
GLOW = ("#ffb23c", "#55deff", "#ff612c")


@lru_cache(maxsize=120)
def plinth(kind, tier, pulse):
    """Static copper + enamel undercarriage. Pivot and feet are invariant across skins."""
    tile = pg.Surface((40, 48), pg.SRCALPHA)

    def box(c, x, y, w, h):
        tile.fill(c, (x + 20, y + 32, w, h))

    def band(c, x, y, w, h, ch):
        box(c, x, y + ch, w, h - 2 * ch)
        for sy in range(ch):
            dx = ch - sy
            for fy in (y + sy, y + h - 1 - sy):
                box(c, x + dx, fy, w - 2 * dx, 1)

    def bolt(x, y):
        box(DARK, x, y, 3, 3)
        box(SILVER, x, y, 2, 1)
        box(STEEL, x, y + 1, 2, 1)

    beam = GLOW[kind]
    trim = (STEEL, BRONZE, GOLD)[tier - 1]
    band(DARK, -15, 0, 30, 15, 3)
    band("#302935", -13, 1, 26, 12, 2)
    if kind == 0:
        band(DARK, -15, -11, 30, 22, 5)
        band(BRONZE, -13, -10, 26, 19, 4)
        band("#ec9d3f", -12, -10, 24, 17, 4)
        band("#533142", -10, -9, 20, 15, 4)
        for x in (-15, 9):
            box(DARK, x, -5, 6, 15)
            box("#76402a", x + 1, -4, 4, 13)
            box(GOLD, x + 1, -4, 4, 9)
            box(LIGHT, x + 1, -4, 4, 1)
            for y in (0, 3, 6):
                box(BRONZE, x + 1, y, 4, 1)
            bolt(x + 2, 6)
        box(DARK, -8, 6, 16, 6)
        box(trim, -7, 6, 14, 1)
        for i in range(5):
            box(LIGHT if i == pulse % 5 else beam, -7 + 3 * i, 8, 2, 3)
    elif kind == 1:
        # Tiered observatory, fluted shaft and an animated voltaic lift.
        band(DARK, -10, -20, 20, 30, 2)
        band("#334267", -8, -19, 16, 29, 2)
        for x in (-7, 5):
            box("#5594b6", x, -13, 2, 21)
            box("#cefaff", x, -8 - pulse, 2, 4)
        box(DARK, -4, -13, 8, 22)
        for j in range(5):
            box("#1b6299" if j != pulse % 5 else "#8ef8ff", -2, 4 - j * 3, 4, 2)
        for y in (-19, -7, 5):
            box(DARK, -10, y, 20, 3)
            box(SILVER, -9, y, 18, 1)
            box(trim, -8, y + 1, 16, 1)
        for x in (-14, 8):
            box(DARK, x, 2, 6, 10)
            box("#4c5572", x + 1, 3, 4, 8)
            box("#a9ddff", x + 1, 3, 4, 2)
            bolt(x + 2, 7)
        box("#63c4fe", -4, 10, 8, 2)
    else:
        band(DARK, -16, -12, 32, 25, 6)
        band("#9b4431", -14, -11, 28, 23, 6)
        band("#e47335", -13, -10, 26, 18, 6)
        band("#34252d", -11, -9, 22, 16, 5)
        for x in (-17, 10):
            band(DARK, x, -8, 7, 20, 2)
            box("#754035", x + 1, -7, 5, 16)
            box("#ff9751", x + 1, -7, 5, 2)
            box(trim, x + 1, -4, 5, 2)
            box(SILVER, x + 2, -2, 2, 6)
            box(BRONZE, x + 4, -2, 1, 6)
            box("#ab5030", x + 1, 4, 5, 2)
            bolt(x + 2, 7)
        box(DARK, -8, 5, 16, 8)
        for i in range(4):
            box("#ce3428", -7 + 4 * i, 6, 2, 6)
            box(beam, -7 + 4 * i, 7, 2, 4)
            box(LIGHT, -7 + 4 * i, 7 + (pulse + i) % 3, 2, 2)

    for side in (-1, 1):
        box(trim, side * 10 - 1, 11, 4, 2)
        box("#eefcff" if tier == 1 else LIGHT, side * 10 - 1, 11, 4, 1)
    if tier > 1:
        for n in range(tier - 1):
            box(DARK, -15, -12 - n * 4, 6, 4)
            box(GOLD, -14, -11 - n * 4, 4, 2)
    return tile


@lru_cache(maxsize=32)
def palisade(links, lit):
    """N,E,S,W bitset. Paired halves meet at the exact edge of each cell."""
    tile = pg.Surface((32, 32), pg.SRCALPHA)

    def b(col, x, y, w, h):
        tile.fill(col, (x, y, w, h))

    for bit, y in ((1, 0), (4, 16)):
        if links & bit:
            for x in (7, 19):
                b(DARK, x, y, 6, 16)
                b("#b9602c", x + 1, y, 4, 16)
                b(GOLD, x + 1, y, 1, 16)
                b(STEEL, x, y + 6, 6, 3)
                b(SILVER, x, y + 6, 6, 1)
    b(DARK, 0, 11, 32, 16)
    b("#793b28", 1, 13, 30, 13)
    for x in (4, 12, 20, 28):
        for y in range(10):
            w = min(3, y // 2)
            b(DARK, x - w, 3 + y, 1 + 2 * w, 1)
            if w:
                b(SILVER, x - w + 1, 3 + y, w, 1)
                b(STEEL, x + 1, 3 + y, w - 1, 1)
        b(DARK, x - 3, 13, 7, 15)
        b(BRONZE, x - 2, 13, 5, 14)
        b("#dd8a47", x - 2, 13, 2, 13)
    b(DARK, 0, 14, 32, 10)
    b("#474355", 0, 15, 32, 8)
    b(SILVER, 0, 15, 32, 1)
    for x in (5, 13, 21):
        for y in range(5):
            b(GOLD, x + y // 2, 17 + y, 3, 1)
    for bit, x in ((2, 27), (8, 0)):
        b(DARK, x, 12, 5, 14)
        b(STEEL, x + 1, 13, 3, 12)
        b(SILVER, x + 1, 13, 3, 2)
        b(DARK, x + 1, 17, 3, 5)
        b(LIGHT if lit else "#ff7530", x + 1, 18, 3, 3)
        if links & bit:
            b("#82604e", x, 16, 5, 6)
            b(GOLD, x, 17, 5, 1)
            b(BRONZE, x, 20, 5, 1)
    return tile


def machinery(s, x, y, k, r, ang, recoil, flash, tier, phase, links):
    sc = r / 20

    def stamp(image, x0, y0):
        if abs(sc - 1.0) > 0.02:
            image = pg.transform.scale_by(image, sc)
        s.blit(image, image.get_rect(center=(round(x0), round(y0))))

    shadow = sprites.ground_shadow(round(34 * sc), round(10 * sc), 135)
    s.blit(shadow, shadow.get_rect(center=(round(x), round(y + 11 * sc))))
    pulse = int(phase * 6 + x * 0.01 + y * 0.013) % 6
    if k == 3:
        stamp(palisade(links, pulse == 5), x, y)
        return
    stamp(plinth(k, tier, pulse), x, y - 8 * sc)
    if ang is None:
        ang = (-2.6, -2.79, -2.18)[k] + (
            math.sin(phase * 1.25 + x * 0.04 + y * 0.012) * 0.30 if phase else 0
        )
    kick = recoil * (2, 4, 5)[k]
    dx, dy = math.cos(ang), math.sin(ang)
    mx = x - dx * kick * sc
    my = y + (PIVOT[k] - dy * kick) * sc
    frame = 0
    if flash > 0.01:
        frame = min(5, 1 + int((1 - flash) * 5))
    weapon = sprites.tower_weapon(k, tier, frame=frame, angle_deg=math.degrees(ang))
    if weapon is not None:
        stamp(weapon, mx, my)
    if flash > 0.05:
        arm = (LENGTH[k] + (tier - 1)) * sc
        end_x = mx + arm * dx
        end_y = my + arm * dy
        color = GLOW[k]
        rad = round(sc * (2 + flash * 3))

        def point(u, v):
            return round(end_x + rad * (u * dx - v * dy)), round(end_y + rad * (u * dy + v * dx))

        for offset in (-4, 4) if k == 0 else (0,):
            axis = offset * sc / max(1, rad)
            pg.draw.polygon(
                s,
                color,
                [
                    point(-0.65, axis),
                    point(0.45, axis - 0.7),
                    point(2.8, axis),
                    point(0.42, axis + 0.72),
                ],
            )
            pg.draw.line(s, "#fffde0", point(0, axis), point(1.9, axis), max(1, round(sc * 2)))
        return end_x, end_y
    return None
