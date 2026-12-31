"""Original two-pixel combat silhouettes, layered from boots to headgear."""

from functools import lru_cache

import pygame as pg

# The left edge of each row starts at a fixed local pixel.
# Scout: red scarf, bone mask, leather armor and twin blades (variant accents layered below).
_SCOUT = (
    "   ...rrrrrrr..",
    "  rRRRroooorrrr.",
    "   ..rrrRRRrrrr.",
    ".   .qFFqqqqqqq.",
    ".q..qFFFqq.qqq...",
    " .qqqqqFq.y.q.y.",
    "  .ffqqqqqqqqFF.",
    "    .ffqqWqqqW.",
    "   .bb.fffff..",
    "   .BFqbbobb.",
    "    .fqqoobb.",
    "    .bb...bb.",
)
# Guard: iron armor, red plume, heavy shield (horns, banner and mask layered below).
_GUARD = (
    "      ...rrrr.",
    "     .rRRrr.",
    "    .rrrrr.",
    "   ...mmmMMmm..",
    "  .mMMWMMmmmmm.",
    "  .MmmGGGmmmmm.",
    "  .mG.....mmm..",
    "  .G..RRy.m.yy.",
    "   .G....mMmm..",
    " .mmm..mmMmmM..",
    ".MWMmm.m.m.m.m.",
    ".MmGmmM.......",
    ".rr...mmGmmGm.",
    ".r.r..bmmbbmm.",
    ".rrr..bbboobb.",
    ".rr..mmm...mm.",
    ".r..",
)
# Shade: purple hooded robe (skull mask, ghost-blue flames and black mist layered below).
_SHADE = (
    "     ......",
    "   ..vVVVVv..",
    "  .vvVLLVVVvv.",
    " .vVLLVVVvvvv.",
    " .vLVv....Vvvv.",
    " .VVv......Vvv.",
    " .Vv...C..CC.v.",
    " .Vv..CW..W..v.",
    " .vv.........v.",
    "  .vvv.....vv.",
    "  .VLLvv.vVLv.",
    " .vvvvLLCLvvv.",
    " .vVvvv.C.vVv.",
    ".vVvvv...vVVvv.",
    ".vvvVv..vVVvv.",
    ".vvVv..vVVvv.",
)
_BASE = {
    ".": "#120f22",
    "r": "#ae2442",
    "R": "#ff5341",
    "y": "#fff48c",
    "Y": "#ffcb62",
    "o": "#bc7035",
    "g": "#79ba4c",
    "G": "#c1e268",
    "s": "#39724a",
    "W": "#fffae3",
    "b": "#732d26",
    "B": "#c57143",
    "m": "#494766",
    "M": "#aca9c4",
    "v": "#51279f",
    "V": "#9851f0",
    "L": "#deaeff",
    "C": "#70f6ff",
}
# Extended material inks shared by the themed skins (bone, leather, iron, ghost blue, mist).
_EXTRA_INKS = {
    "n": "#cdb892",
    "h": "#b7874c",
    "H": "#ffe6a8",
    "Q": "#a85a32",
    "f": "#3f1f1a",
    "q": "#8a4427",
    "F": "#d69658",
    "i": "#2c2f46",
    "I": "#e2e7f2",
    "k": "#0a0714",
    "K": "#2d1e4d",
    "c": "#1f6f99",
    "u": "#47c8ea",
    "U": "#d0fcff",
}
# The four existing colourways keep their exact accent palettes.
_RED_ACCENTS = ("#ff5341", "#ff8045", "#ff3c75", "#e66530")
_GUARD_TRIMS = ("#85516a", "#935244", "#545c81", "#927453")
_SHADE_VIOLETS = ("#9851f0", "#825cf8", "#c34ee0", "#816bdb")

_SCOUT_MASKS = (
    ("nWWWWWn", "W..n..W", "W..n..W", "nWWWWWn", " nWnWn ", "  nnn  "),
    ("nWWWWWn", "W..n..W", "W..n..W", "nWWnWWn", " nWWnW ", "  nWn  ", "   n   "),
    (" nWWWn ", "nW.n.nW", "W..n..W", "nWWnWWn", " nWWWn ", "  nWn  "),
    ("nWWnWWn", "W..n..W", "W..n..W", "nWWWWWn", " nWnWn ", "n n n n"),
)
_SCOUT_EXTRAS = (
    {
        "tail": ((1, 9), ("rRR.", ".rrr", " ..r")),
        "right_blade": ((17, 9), (".W..", ".WI.", ".MI.", ".MI.", "YMI.", "oY..", "b...")),
        "left_blade": ((0, 8), ("..W.", ".WI.", ".MI.", ".MI.", ".oM.", "..Y.", "...o")),
        "armor": ((7, 14), ("FFF", "qFq", "oYo")),
    },
    {
        "tail": ((0, 8), ("rRRr", ".rrr", "  .r", "   r")),
        "right_blade": ((16, 8), ("...W.", ".WIW.", ".MIW.", ".MI..", "YMI..", "oY...", "b....")),
        "left_blade": ((0, 9), (".W...", ".WI..", ".MI..", ".MIM.", ".oMM.", "..Y..", "..o..")),
        "armor": ((7, 14), ("FFq", "qFq", "YoY", "qFq")),
    },
    {
        "tail": ((0, 7), ("rRr..", ".rRR.", "..r..", "   ..")),
        "right_blade": ((17, 10), (".W.", ".I.", ".I.", "YM.", "oY.", "b..")),
        "left_blade": ((0, 10), (".W.", ".I.", ".I.", ".MY", ".Yo", "..b")),
        "armor": ((7, 14), ("FFF", "oYo", "qFq")),
    },
    {
        "tail": ((0, 8), ("rRRr..", ".rrRR.", "..rr..", "   ...")),
        "right_blade": (
            (16, 8),
            ("...WW.", "..WIW.", ".MIW..", ".MI...", "YMI...", "oY....", "b....."),
        ),
        "left_blade": ((0, 8), (".WW...", ".WI...", ".MI...", ".MI...", ".oY...", "..o...")),
        "armor": ((6, 13), ("FFFq", "qFFq", "oYqo", " qFq", " qFq")),
    },
)
_SCOUT_BACK_ACCENTS = (
    (),
    (((14, 2), ("..R", ".RR", "RRy", ".Ry")),),
    (((0, 11), ("rR..", ".rR.", ".rr.", "..r.", "..r.", "...r")),),
    (),
)
_SCOUT_SHOULDER_ACCENTS = (
    (),
    (((3, 13), ("FFq.", "qFFq", ".qQ.")),),
    (((3, 14), ("Wn..", ".Wn.", "..n.")),),
    (((3, 12), ("Wn..", ".Wn.", "..Wn", "...n")),),
)

_GUARD_HORNS = (
    ((0, 4), (" HH   ", " HHh  ", "  HHh ", "  HHh ", "   HHh", "   hHh")),
    ((0, 4), ("  HH  ", "  HH  ", "  HHh ", "  HHh ", "   HHh", "   hHh")),
    ((0, 4), ("H  H  ", " HHH  ", "  HH  ", "  HHh ", "   HHh", "   hHh")),
    ((0, 4), ("      ", " HH   ", "  HHH ", "   HHH", "    HH", "    hH")),
)
_GUARD_BANNERS = (
    ("RRRRRR", "RrYYrR", "RrYyrR", "RRRRRR"),
    ("RRRRRR", "RrYYr ", " RrYr ", "  Rr  "),
    ("RRRRRR", "RRYYRR", "RRYyrR", " RRRR "),
    ("RRRRRR", "RRYYRR", " RrrR ", " R  R "),
)
_GUARD_MASKS = (
    ("mMMMMMMm", "M..MM..M", "My.MMy.M", "mMmiimMm", " mMmmM m"),
    ("mMMMMMMm", "M.i..i.M", "M.i..i.M", "M..ii..M", "mMiYiMm.", " mMMMm  "),
    ("imMMMMmi", "M..MM..M", "M.yMMy.M", "iMmiimMi", " mMmmM  "),
    ("mMYYYYMm", "M..MM..M", "My.MMy.M", "mMMiiMMm", "mMmmimM ", " mmmm   "),
)
_GUARD_SHIELDS = (
    (
        "  ......  ",
        " .oYYYYo. ",
        ".oRRRRRRo.",
        ".oRrYYrRo.",
        ".oRrYyYrR.",
        ".oRrYYrRo.",
        ".oRRrrRRo.",
        " .oRRRRo. ",
        "  .oRRo.  ",
        "   .oo.   ",
    ),
    (
        "  ......  ",
        " .oYYYYo. ",
        ".oRRRRRRo.",
        ".oRRRrRRo.",
        ".oRRrYYrR.",
        ".oRRrYYrR.",
        " .oRRrrRo.",
        "  .oRRRo.  ",
        "   .oRo.   ",
        "    .oo.   ",
    ),
    (
        " .mMMMMm. ",
        ".mRRRRRRm.",
        ".mRRYRRRm.",
        ".mRRYRRRm.",
        ".mRYYYyRm.",
        ".mRRYRRRm.",
        ".mRRYRRRm.",
        " .mRRRRm. ",
        "  .mMMm.  ",
        "   .mm.   ",
    ),
    (
        "   ....   ",
        " .oYYYYo. ",
        ".oRrrrrRo.",
        ".orYRrYro.",
        ".orYYyYro.",
        ".orYRrYro.",
        ".oRrrrrRo.",
        " .oRRRRo. ",
        "  .oRRo.  ",
        "   .oo.   ",
    ),
)
_GUARD_CRACK = (
    "...WW.",
    "..WW..",
    "..W...",
    ".WW...",
    ".W....",
    "WW.W..",
    ".WWW..",
    "..W...",
)

_SHADE_MASKS = (
    (" nWWWWn ", "nWWWWWWn", "W..WW..W", "W..WW..W", "nWWnnWWn", " nWnWnW ", "  nWWn  "),
    (" nWWWWn ", "nWWWWWWn", "W..WW..W", "W..WW..W", "nWWnnWWn", "nWnWnWn ", " nW..Wn "),
    (" nWWWWn ", "nWWWWWWn", "W..WW..W", "W..WW..W", "nWWnnWWn", " nWnnWn ", " nW  Wn "),
    ("nWWWWWWn", "W..WW..W", "W..WW..W", "W..nn..W", "nWWWWWWn", "WnWnWnWn", " nWnnWn "),
)
_SHADE_MIST_BACK = (
    (
        ((0, 13), ("..K..", ".KKK.", "kKKk.", ".kKKk", "..kK.", "...k.", "....k")),
        ((16, 14), ("..K..", ".KKK.", ".kKKk", "..kK.", "..k..", ".k...", "k....")),
    ),
    (
        ((0, 12), ("..K..", ".KKK.", "kKKKk", ".kKK.", "..kK.", ".kKKk", "kKKk.", "..k..")),
        ((16, 13), (".K...", "KKK..", "kKKk.", ".kKKk", "..kK.", ".kKKk", "kKKk.", "..k..")),
    ),
    (
        ((1, 14), (".KK..K", "KKK.KK", "kKKKKk", ".kKKk.", "..kK..", "...k..", "..k...")),
        ((15, 13), ("K..KK.", "KK.KKk", "kKKk.", ".kKKk.", "..kKKk", "...kK.", "..kK..", "..k...")),
    ),
    (
        (
            (0, 12),
            (
                "..KK..",
                ".KKKK.",
                "kKKKKk",
                ".kKKk.",
                "kKKKk.",
                ".kKKKk",
                "kKKk..",
                ".kK...",
                "..k...",
            ),
        ),
        (
            (15, 12),
            (
                "..KK..",
                ".KKKK.",
                "kKKKKk",
                ".kKKk.",
                ".kKKKk",
                "kKKk..",
                "..kKk.",
                "...kK.",
                "....k.",
            ),
        ),
    ),
)
_SHADE_MIST_FRONT = (
    (
        (
            (2, 17),
            (
                "vVvv..kKKKK...",
                ".kKKkKKkkKk...",
                "..kKKk..kKKk..",
                "...kk....kKk..",
                "....k.....k...",
            ),
        ),
    ),
    (
        (
            (1, 16),
            (
                ".KK..KKK....KK.",
                "kKKkkKKKk..kKKk",
                ".kKKKKkkKkKKk..",
                "..kKKk..kKKKk..",
                "...kK....kKk...",
                "....k.....k....",
            ),
        ),
    ),
    (
        ((1, 17), ("vVvv...", ".kKKK..", "..kKKk.", "...kKk.", "....k..")),
        (
            (10, 17),
            (".vVvv...", "..KKKk..", ".kKKKk..", "..kKKk..", "...kK..."),
        ),
    ),
    (
        (
            (1, 16),
            (
                ".KK..KKK..KKK..",
                "kKKkkKKKkkKKKk.",
                ".kKKKKkkkKKKKk.",
                "..kKKk...kKKk..",
                "...kK.....kK...",
                "....k.....k....",
            ),
        ),
    ),
)
_SHADE_FLAMES = (
    ((16, 9), ("  U  ", " UUU ", "UCuCU", "UCcCU", " uUU ", "  C  ")),
    ((16, 8), ("  U  ", " UUU ", "UCuCU", "UCCuU", " uCCu", "  uC ", "  c  ")),
    ((16, 9), (" uUU ", "UCCuU", "UCcCU", "uCCCu", " uCu ", "  c  ")),
    ((16, 9), ("  U  ", " UUU ", "UCWCU", "UCcCU", " uUU ", "  C  ")),
)
_SHADE_WISPS = (
    ((0, 10), ("  U ", " UUU", "uUCU", "uCcU", " uC ")),
    ((0, 9), ("  U  ", " UUU ", "uUCuU", "uCCcU", " uCu ", "  c  ")),
    ((0, 10), (" C ", "UCU", "UuU", " C ")),
    ((0, 9), (" uU ", "UCCU", "uUCU", " uC ")),
)
_SHADE_ROBE_DETAIL = (
    ((7, 14), ("LvvvvL", "vLRRLv", ".vLLv.")),
    ((4, 14), ("vLLvvvvLLv", ".vVLRVv.", "..vLLLv..")),
    ((6, 14), ("LvLvv..", ".vRRv..", "..vLLv.")),
    ((5, 14), ("vVLVv..vLVv", ".vvLLvRLvv.", "..vLLvLLv..")),
)
_CREST = ("Y Y Y Y", "YYYyYYY", "oYYYYYo")


def _paint(canvas, inks, x, y, lines):
    """Paint a clipped ASCII pixel layer using the supplied ink table."""
    height = canvas.get_height()
    width = canvas.get_width()
    for j, line in enumerate(lines):
        py = y + j
        if not 0 <= py < height:
            continue
        for i, code in enumerate(line):
            if code == " ":
                continue
            px = x + i
            if 0 <= px < width:
                canvas.fill(inks[code], (px, py, 1, 1))


def _paint_symmetric(canvas, inks, x, y, lines):
    """Paint a horn layer on both sides of the guard's helmet."""
    _paint(canvas, inks, x, y, lines)
    width = max(len(line) for line in lines)
    _paint(canvas, inks, 20 - x - width, y, tuple(line[::-1] for line in lines))


def _draw_scout(canvas, inks, gait, stride, variant):
    extent = _SCOUT_EXTRAS[variant]
    wave = (0, 1, 0, -1)[gait]
    bob = int(gait == 1)
    for side in (-1, 1):
        px = 10 + side * (3 + stride * wave)
        py = 18 - int(stride and side * wave > 0)
        _paint(canvas, inks, px - 2, py, ("....", ".bb..", ".bBB.", "....."))
    x, y = extent["left_blade"][0]
    _paint(canvas, inks, x, y + wave, extent["left_blade"][1])
    x, y = extent["right_blade"][0]
    _paint(canvas, inks, x, y - wave, extent["right_blade"][1])
    x, y = extent["tail"][0]
    _paint(canvas, inks, x, y + bob, extent["tail"][1])
    for (ax, ay), lines in _SCOUT_BACK_ACCENTS[variant]:
        _paint(canvas, inks, ax, ay + bob, lines)
    _paint(canvas, inks, 2, 6 + bob, _SCOUT)
    x, y = extent["armor"][0]
    _paint(canvas, inks, x, y + bob, extent["armor"][1])
    for (ax, ay), lines in _SCOUT_SHOULDER_ACCENTS[variant]:
        _paint(canvas, inks, ax, ay + bob, lines)
    _paint(canvas, inks, 10, 9 + bob, _SCOUT_MASKS[variant])


def _draw_guard(canvas, inks, gait, stride, variant, cracked):
    wave = (0, 1, 0, -1)[gait]
    bob = int(gait == 1)
    for side in (-1, 1):
        px = 10 + side * (3 + stride * wave)
        py = 18 - int(stride and side * wave > 0)
        _paint(canvas, inks, px - 2, py, ("....", ".mm..", ".bMM.", "....."))
    _paint(canvas, inks, 0, bob, ("Y",) + ("o",) * 17)
    _paint(canvas, inks, 1, bob, _GUARD_BANNERS[variant])
    (hx, hy), horn_lines = _GUARD_HORNS[variant]
    _paint_symmetric(canvas, inks, hx, hy + bob, horn_lines)
    _paint(canvas, inks, 1, 2 + bob, _GUARD)
    _paint(canvas, inks, 5, 8 + bob, _GUARD_MASKS[variant])
    _paint(canvas, inks, 11, 11 + bob, _GUARD_SHIELDS[variant])
    if cracked:
        for j, line in enumerate(_GUARD_CRACK):
            for i, code in enumerate(line):
                if code == " ":
                    continue
                px, py = 13 + i, 13 + bob + j
                if 0 <= px < 22 and 0 <= py < 22 and canvas.get_at((px, py)).a > 0:
                    canvas.set_at((px, py), inks[code])


def _draw_shade(canvas, inks, gait, variant):
    wave = (0, 1, 0, -1)[gait]
    for idx, (anchor, lines) in enumerate(_SHADE_MIST_BACK[variant]):
        shift = wave if idx == 1 else 0
        _paint(canvas, inks, anchor[0] + shift, anchor[1], lines)
    _paint(canvas, inks, 2, 2, _SHADE)
    for idx, (anchor, lines) in enumerate(_SHADE_MIST_FRONT[variant]):
        shift = wave if idx == 0 else -wave
        _paint(canvas, inks, anchor[0] + shift, anchor[1], lines)
    _paint(canvas, inks, 6, 7, _SHADE_MASKS[variant])
    _paint(canvas, inks, 8, 9, ("C",))
    _paint(canvas, inks, 11, 9, ("C",))
    (dx, dy), detail = _SHADE_ROBE_DETAIL[variant]
    _paint(canvas, inks, dx, dy, detail)
    (fx, fy), flame = _SHADE_FLAMES[variant]
    _paint(canvas, inks, fx, fy + wave, flame)
    (wx, wy), wisp = _SHADE_WISPS[variant]
    _paint(canvas, inks, wx, wy - wave, wisp)


@lru_cache(maxsize=512)
def fighter(kind, gait, stride, variant, cracked, elite, flip, flash):
    canvas = pg.Surface((22, 22), pg.SRCALPHA)
    inks = _BASE.copy()
    inks.update(_EXTRA_INKS)
    if kind == 1:
        inks["G"] = _GUARD_TRIMS[variant]
        inks["R"] = _RED_ACCENTS[variant]
    elif kind == 2:
        inks["V"] = _SHADE_VIOLETS[variant]
        inks["R"] = _RED_ACCENTS[variant]
    else:
        inks["R"] = _RED_ACCENTS[variant]

    if kind == 0:
        _draw_scout(canvas, inks, gait, stride, variant)
    elif kind == 1:
        _draw_guard(canvas, inks, gait, stride, variant, cracked)
    else:
        _draw_shade(canvas, inks, gait, variant)

    if elite:
        if kind == 0:
            _paint(canvas, inks, 8, 3 + int(gait == 1), _CREST)
        elif kind == 1:
            _paint(canvas, inks, 7, int(gait == 1), _CREST)
        else:
            _paint(canvas, inks, 7, 0, _CREST)

    if flip:
        canvas = pg.transform.flip(canvas, True, False)
    if flash:
        canvas = pg.mask.from_surface(canvas).to_surface(
            setcolor=(255, 244, 218, 255), unsetcolor=(0, 0, 0, 0)
        )
    return pg.transform.scale_by(canvas, 2)
