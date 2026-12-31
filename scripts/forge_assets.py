#!/usr/bin/env python3
"""Offline Asset Forge pipeline for Emberhold Bundle C (昼灰余烬 × 熔金炉火).

Build-time script ONLY (uses Python 3.12 + Pillow + NumPy; adds zero runtime deps).
Reads verified CC0/MIT raw packs, palette-locks & polishes assets, renders VFX via
spritefx, rasterizes pixelarticons SVGs, and outputs runtime-ready PNGs plus
manifest.json and LICENSE.txt under Emberhold/assets/forge/.

Usage:
    python3 scripts/forge_assets.py \
        --raw /path/to/raw_assets \
        --out assets/forge \
        --showcase /path/to/forge_showcase.png
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

# ==============================================================================
# Palette: 昼灰余烬 × 熔金炉火 (Bundle C)
# ==============================================================================

OUTLINE_RGB = (0x15, 0x12, 0x1D)  # Unified dark plum-iron entity outline
COOL_RIM_RGB = (0x9E, 0xB8, 0xD8)  # 35° top-left cool sky rim
EMBER_BOUNCE_RGB = (0xD9, 0x7A, 0x42)  # Bottom-right warm forge bounce

TERRAIN_SLATE_HEX = [
    "#222732",
    "#2b3140",
    "#363e4f",
    "#444d61",
    "#576178",
    "#6d778e",
]
TERRAIN_PATH_HEX = [
    "#3b342f",
    "#4e453e",
    "#66584d",
    "#7d6c5d",
    "#8e7c6b",
]
CITADEL_SLATE_HEX = [
    "#1c202a",
    "#222732",
    "#2c3342",
    "#384052",
    "#464f63",
    "#576178",
]
MOAT_HEX = [
    "#1a2230",
    "#222d3e",
    "#2b384d",
    "#36465f",
    "#445674",
]

UI_COLORS = {
    "iron_dark": (0x1B, 0x20, 0x2B),
    "iron_rim": (0x4E, 0x56, 0x68),
    "iron_hi": (0x76, 0x81, 0x96),
    "iron_shadow": (0x0E, 0x11, 0x18),
    "brass_fill": (0x1F, 0x22, 0x2C),
    "brass_rim": (0xA6, 0x85, 0x50),
    "brass_hi": (0xD8, 0xB4, 0x74),
    "gold_fill": (0x34, 0x24, 0x14),
    "gold_rim": (0xFF, 0xB3, 0x47),
    "gold_hi": (0xFF, 0xDC, 0x8A),
    "btn_fill": (0x24, 0x2B, 0x38),
    "btn_rim": (0x5A, 0x65, 0x7A),
    "btn_hover_fill": (0x2D, 0x36, 0x47),
    "btn_active_fill": (0x3B, 0x2B, 0x1A),
    "tooltip_fill": (0x16, 0x1A, 0x23),
    "tooltip_rim": (0x6C, 0x76, 0x8B),
    "tab_idle_fill": (0x1D, 0x23, 0x30),
    "tab_idle_rim": (0x45, 0x4E, 0x62),
    "tab_active_fill": (0x27, 0x2F, 0x40),
}


def hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def ramp_array(hex_list: list[str]) -> np.ndarray:
    return np.array([hex_to_rgb(h) for h in hex_list], dtype=np.float32)


def luminance(rgb: np.ndarray) -> np.ndarray:
    return 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]


def rgb_to_hsv_np(rgb_u8: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rgb = rgb_u8.astype(np.float32) / 255.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    diff = mx - mn
    h = np.zeros_like(mx)
    mask = diff > 1e-6
    rm = mask & (mx == r)
    gm = mask & (mx == g)
    bm = mask & (mx == b)
    h[rm] = ((g[rm] - b[rm]) / diff[rm]) % 6.0
    h[gm] = ((b[gm] - r[gm]) / diff[gm]) + 2.0
    h[bm] = ((r[bm] - g[bm]) / diff[bm]) + 4.0
    h = h * 60.0
    s = np.where(mx > 1e-6, diff / np.maximum(mx, 1e-6), 0.0)
    v = mx
    return h, s, v


def lerp_ramp(t: np.ndarray, ramp: np.ndarray) -> np.ndarray:
    """Linearly interpolate a 0..1 array along an (N,3) color ramp."""
    tc = np.clip(t, 0.0, 1.0) * (len(ramp) - 1)
    idx = np.floor(tc).astype(np.int32)
    idx1 = np.minimum(idx + 1, len(ramp) - 1)
    frac = (tc - idx)[..., None]
    return ramp[idx] * (1.0 - frac) + ramp[idx1] * frac


def remap_grayscale_ramp(
    im: Image.Image,
    ramp_hex: list[str],
    lo: float = 0.05,
    hi: float = 0.92,
    contrast: float = 1.0,
    gamma: float = 1.0,
    quantize_steps: int | None = None,
) -> Image.Image:
    """Remap an image's luminance onto a controlled color ramp, preserving alpha."""
    arr = np.array(im.convert("RGBA"))
    lum = luminance(arr[..., :3].astype(np.float32)) / 255.0
    a = arr[..., 3]
    vis = a > 16
    if np.any(vis):
        p_lo = float(np.percentile(lum[vis], 4))
        p_hi = float(np.percentile(lum[vis], 96))
        if p_hi - p_lo > 0.06:
            t = (lum - p_lo) / (p_hi - p_lo)
        else:
            t = np.full_like(lum, 0.5)
    else:
        t = lum
    t = np.clip(t, 0.0, 1.0)
    # Apply gentle contrast around midtone and gamma curve
    t = np.clip((t - 0.5) * contrast + 0.5, 0.0, 1.0)
    t = np.power(t, gamma)
    t = lo + t * (hi - lo)
    if quantize_steps and quantize_steps >= 2:
        t = np.round(t * (quantize_steps - 1)) / (quantize_steps - 1)
    rgb = np.clip(np.round(lerp_ramp(t, ramp_array(ramp_hex))), 0, 255).astype(np.uint8)
    out = np.dstack([rgb, a])
    return Image.fromarray(out, "RGBA")


def polish_entity(
    im: Image.Image,
    outline_rgb: tuple[int, int, int] = OUTLINE_RGB,
    rim_strength: float = 0.16,
    bounce_strength: float = 0.16,
    pad_outline: bool = True,
    alpha_thresh: int = 128,
) -> Image.Image:
    """Apply crisp 1px unified dark outline + 35° TL cool rim + BR ember bounce."""
    arr = np.array(im.convert("RGBA"))
    a = (arr[..., 3] >= alpha_thresh).astype(np.uint8)
    h, w = a.shape
    rgb = arr[..., :3].astype(np.float32)

    # Interior 1px edge highlights before outlining
    padded = np.pad(a, 1, mode="constant", constant_values=0)
    tl_empty = (padded[0:h, 0:w] == 0) | (padded[0:h, 1 : w + 1] == 0)
    br_empty = (padded[2 : h + 2, 2 : w + 2] == 0) | (padded[2 : h + 2, 1 : w + 1] == 0)
    left_empty = padded[1 : h + 1, 0:w] == 0
    right_empty = padded[1 : h + 1, 2 : w + 2] == 0

    cool_mask = (a == 1) & (tl_empty | (left_empty & ~br_empty))
    warm_mask = (a == 1) & (br_empty | (right_empty & ~tl_empty)) & (~cool_mask)

    # Avoid tinting already-dark outlines inside sprites
    lum = luminance(rgb)
    not_black = lum > 42.0
    cm = cool_mask & not_black
    wm = warm_mask & not_black
    if rim_strength > 0:
        rgb[cm] = rgb[cm] * (1.0 - rim_strength) + np.array(COOL_RIM_RGB) * rim_strength
    if bounce_strength > 0:
        rgb[wm] = rgb[wm] * (1.0 - bounce_strength) + np.array(EMBER_BOUNCE_RGB) * bounce_strength

    # Build 4-connected outline mask on transparent pixels
    out_a = a * 255
    if pad_outline:
        dil = (
            (padded[0:h, 1 : w + 1] == 1)
            | (padded[2 : h + 2, 1 : w + 1] == 1)
            | (padded[1 : h + 1, 0:w] == 1)
            | (padded[1 : h + 1, 2 : w + 2] == 1)
        )
        om = dil & (a == 0)
        rgb[om] = np.array(outline_rgb, dtype=np.float32)
        out_a[om] = 255

    # Clean dark internal sprite outline pixels near-black to unified #15121d
    dark_int = (a == 1) & (lum < 34.0)
    rgb[dark_int] = np.array(outline_rgb, dtype=np.float32)

    out = np.dstack([np.clip(np.round(rgb), 0, 255).astype(np.uint8), out_a.astype(np.uint8)])
    return Image.fromarray(out, "RGBA")


def crisp_downsample_2x(im: Image.Image) -> Image.Image:
    """Alpha-aware 2x integer pixel downscale that preserves thin 1px details & outlines."""
    src = np.array(im.convert("RGBA"))
    h, w = src.shape[:2]
    if h % 2 != 0 or w % 2 != 0:
        new_w = w + (w % 2)
        new_h = h + (h % 2)
        pad = Image.new("RGBA", (new_w, new_h), (0, 0, 0, 0))
        pad.paste(im.convert("RGBA"), (0, 0))
        src = np.array(pad)
        h, w = new_h, new_w
    nh, nw = h // 2, w // 2
    blocks = src.reshape(nh, 2, nw, 2, 4).transpose(0, 2, 1, 3, 4).reshape(nh, nw, 4, 4)
    out = np.zeros((nh, nw, 4), dtype=np.uint8)
    for y in range(nh):
        for x in range(nw):
            b = blocks[y, x]  # (4, 4)
            alphas = b[:, 3]
            opaque = b[alphas >= 128]
            if len(opaque) == 0:
                continue
            # Prefer bright/saturated detail pixels if mixed with dark outline,
            # otherwise preserve dark outline when >= 2 dark pixels exist.
            lums = 0.2126 * opaque[:, 0] + 0.7152 * opaque[:, 1] + 0.0722 * opaque[:, 2]
            if len(opaque) == 1:
                pick = opaque[0]
            else:
                sat = opaque[:, :3].max(axis=1).astype(np.int16) - opaque[:, :3].min(axis=1).astype(
                    np.int16
                )
                dark_n = int(np.sum(lums < 46))
                if dark_n >= 3 or (len(opaque) == 2 and dark_n == 2):
                    pick = opaque[int(np.argmin(lums))]
                elif np.max(sat) >= 40:
                    # Pick most saturated visible feature color (keeps glowing cores & bolts!)
                    pick = opaque[int(np.argmax(sat * 2 + lums * 0.4))]
                else:
                    # Average opaque midtones cleanly? Use median-luminance pixel for hard crispness!
                    order = np.argsort(lums)
                    pick = opaque[order[len(order) // 2]]
            out[y, x] = [pick[0], pick[1], pick[2], 255]
    return Image.fromarray(out, "RGBA")


def save_png(im: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, format="PNG", optimize=True)


def find_foozle_file(raw: Path, filename: str) -> Path:
    hits = sorted(raw.glob(f"foozle/Foozle_2DS*/**/{filename}"))
    if not hits:
        raise FileNotFoundError(f"Foozle file not found: {filename}")
    return hits[0]


def make_hit_frame(im: Image.Image) -> Image.Image:
    """Create bright warm-white impact flash frame keeping crisp #15121d outline."""
    arr = np.array(im.convert("RGBA"))
    a = arr[..., 3]
    rgb = arr[..., :3].astype(np.float32)
    lum = luminance(rgb)
    interior = (a >= 128) & (lum > 38.0)
    rgb[interior] = rgb[interior] * 0.24 + np.array([255.0, 240.0, 206.0]) * 0.76
    out = np.dstack([np.clip(np.round(rgb), 0, 255).astype(np.uint8), a])
    return Image.fromarray(out, "RGBA")


def add_drop_shadow(im: Image.Image, dy: int = 1, alpha: int = 90) -> Image.Image:
    arr = np.array(im.convert("RGBA"))
    h, w = arr.shape[:2]
    mask = arr[..., 3] >= 128
    # Simple grounded contact oval at bottom of non-empty pixels
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return im
    cy = int(ys.max())
    cx = (int(xs.min()) + int(xs.max())) // 2
    rx = max(4, (int(xs.max()) - int(xs.min())) // 2 - 1)
    sh_im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(sh_im)
    d.ellipse((cx - rx, cy - 2 + dy, cx + rx, cy + 1 + dy), fill=(12, 10, 18, alpha))
    sh_im.alpha_composite(im)
    return sh_im


# ==============================================================================
# 1. TILES (32×32 exact integer pixel art, low-contrast projector-safe)
# ==============================================================================


def build_tiles(raw: Path, out: Path) -> dict[str, Any]:
    td = out / "tiles"
    td.mkdir(parents=True, exist_ok=True)
    crawl = raw / "crawl"
    f072 = raw / "0x72" / "frames"
    atlas = Image.open(raw / "0x72" / "0x72_DungeonTilesetII_v1.7.png").convert("RGBA")

    def c_open(rel: str) -> Image.Image:
        return Image.open(crawl / rel).convert("RGBA")

    def f_open(name: str, scale: int = 2) -> Image.Image:
        im = Image.open(f072 / name).convert("RGBA")
        if scale != 1:
            im = im.resize((im.width * scale, im.height * scale), Image.NEAREST)
        return im

    def soften_tile(im: Image.Image, mix_bg: tuple[int, int, int], amt: float) -> Image.Image:
        arr = np.array(im.convert("RGBA")).astype(np.float32)
        arr[..., :3] = arr[..., :3] * (1.0 - amt) + np.array(mix_bg) * amt
        return Image.fromarray(np.clip(np.round(arr), 0, 255).astype(np.uint8), "RGBA")

    def add_subtle_grout(
        im: Image.Image, col: tuple[int, int, int], alpha: int = 42
    ) -> Image.Image:
        ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        d.line((0, 0, 31, 0), fill=(*col, alpha))
        d.line((0, 0, 0, 31), fill=(*col, alpha))
        out_im = im.copy()
        out_im.alpha_composite(ov)
        return out_im

    # --- PASS BIOME (霜灰古隘): mid-bright cold ash-slate ---
    pass_sources = [
        ("rect_gray0.png", 0.24, 0.72, 0.70),
        ("rect_gray1.png", 0.24, 0.72, 0.72),
        ("rect_gray2.png", 0.24, 0.72, 0.68),
    ]
    for idx, (fn, lo, hi, con) in enumerate(pass_sources):
        im = remap_grayscale_ramp(
            c_open(f"floor/{fn}"), TERRAIN_SLATE_HEX, lo=lo, hi=hi, contrast=con, quantize_steps=6
        )
        im = soften_tile(im, (0x3A, 0x42, 0x54), 0.18)
        im = add_subtle_grout(im, (0x6D, 0x77, 0x8E), 24)
        save_png(im, td / f"pass_floor_{idx}.png")
    # Variant 3: 0x72 cracked stone floor_2 2x -> subtle cold slate
    fl2 = remap_grayscale_ramp(
        f_open("floor_2.png", 2),
        TERRAIN_SLATE_HEX,
        lo=0.22,
        hi=0.68,
        contrast=0.65,
        quantize_steps=5,
    )
    fl2 = soften_tile(fl2, (0x3B, 0x43, 0x56), 0.22)
    save_png(fl2, td / "pass_floor_3.png")

    # Warm ash-sandstone paths (distinct from cool slate buildables!)
    p0 = remap_grayscale_ramp(
        c_open("floor/cobble_blood1.png"),
        TERRAIN_PATH_HEX,
        lo=0.20,
        hi=0.78,
        contrast=0.72,
        quantize_steps=5,
    )
    p1 = remap_grayscale_ramp(
        c_open("floor/pebble_brown0.png"),
        TERRAIN_PATH_HEX,
        lo=0.24,
        hi=0.80,
        contrast=0.68,
        quantize_steps=5,
    )
    save_png(soften_tile(p0, (0x62, 0x54, 0x49), 0.14), td / "pass_path_0.png")
    save_png(soften_tile(p1, (0x64, 0x56, 0x4B), 0.16), td / "pass_path_1.png")

    # Walls: cliff top + 2.5D south brick face
    wt = remap_grayscale_ramp(
        c_open("wall/stone_dark0.png"),
        TERRAIN_SLATE_HEX,
        lo=0.38,
        hi=0.86,
        contrast=0.75,
        quantize_steps=5,
    )
    # Subtle bevel along top/bottom of wall cap for 2.5D cliff readability
    d = ImageDraw.Draw(wt)
    d.line((0, 0, 31, 0), fill=(0x7B, 0x86, 0x9E, 255))
    d.line((0, 31, 31, 31), fill=(0x24, 0x2A, 0x36, 255))
    save_png(wt, td / "pass_wall_top.png")

    wf = remap_grayscale_ramp(
        c_open("wall/brick_gray0.png"),
        TERRAIN_SLATE_HEX,
        lo=0.12,
        hi=0.64,
        contrast=0.85,
        quantize_steps=6,
    )
    df = ImageDraw.Draw(wf)
    df.line((0, 0, 31, 0), fill=(0x68, 0x72, 0x88, 255))
    df.rectangle((0, 29, 31, 31), fill=(0x1F, 0x24, 0x30, 255))
    save_png(wf, td / "pass_wall_face.png")

    # Rocks (3 transparent-BG dark slate rock clusters)
    def make_rock_cluster(variant: int, palette: list[tuple[int, int, int]]) -> Image.Image:
        im = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        c_dark, c_mid, c_hi, c_rim = palette
        if variant == 0:
            # Big stepped slate boulder + small pebble
            dr.polygon(
                [(5, 25), (8, 12), (16, 8), (24, 11), (27, 23), (22, 27), (9, 27)], fill=c_dark
            )
            dr.polygon([(8, 13), (16, 9), (23, 12), (24, 19), (14, 21), (8, 19)], fill=c_mid)
            dr.polygon([(9, 13), (16, 10), (20, 12), (14, 15)], fill=c_hi)
            dr.line([(9, 13), (16, 9), (22, 11)], fill=c_rim)
            dr.polygon([(22, 27), (24, 21), (29, 22), (29, 28)], fill=c_dark)
            dr.polygon([(24, 22), (28, 22), (28, 25), (24, 25)], fill=c_mid)
        elif variant == 1:
            # Twin jagged slate spires
            dr.polygon([(4, 26), (7, 13), (12, 7), (17, 16), (16, 27)], fill=c_dark)
            dr.polygon([(7, 14), (12, 8), (15, 16), (11, 20), (7, 19)], fill=c_mid)
            dr.line([(8, 13), (12, 8)], fill=c_rim)
            dr.polygon([(15, 26), (19, 11), (24, 9), (28, 18), (27, 27)], fill=c_dark)
            dr.polygon([(18, 13), (23, 10), (26, 17), (21, 20)], fill=c_mid)
            dr.polygon([(19, 12), (23, 10), (24, 14), (19, 15)], fill=c_hi)
            dr.line([(18, 12), (23, 10)], fill=c_rim)
        else:
            # Low wide shattered rubble cluster
            dr.polygon([(3, 25), (6, 16), (15, 13), (26, 17), (29, 26), (18, 28)], fill=c_dark)
            dr.polygon([(6, 17), (15, 14), (24, 18), (22, 22), (10, 22)], fill=c_mid)
            dr.polygon([(8, 17), (15, 15), (19, 17), (12, 19)], fill=c_hi)
            dr.line([(6, 17), (15, 14), (23, 17)], fill=c_rim)
            dr.rectangle((10, 23, 14, 25), fill=c_hi)
            dr.rectangle((20, 23, 23, 25), fill=c_mid)
        # Soft contact shadow baked underneath (no harsh outer line!)
        sh = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        sd.ellipse((4, 23, 29, 29), fill=(18, 21, 29, 95))
        sh.alpha_composite(im)
        return sh

    pass_rock_pal = [(0x25, 0x2B, 0x38), (0x3D, 0x46, 0x5A), (0x5A, 0x64, 0x7A), (0x78, 0x84, 0x9C)]
    for v in range(3):
        save_png(make_rock_cluster(v, pass_rock_pal), td / f"pass_rock_{v}.png")

    # Battlements (parapet / merlons matching pass_wall_face)
    def make_battlement(kind: str) -> Image.Image:
        base = remap_grayscale_ramp(
            c_open("wall/brick_gray1.png"),
            TERRAIN_SLATE_HEX,
            lo=0.14,
            hi=0.62,
            contrast=0.82,
            quantize_steps=6,
        )
        dr = ImageDraw.Draw(base)
        top_c = (0x59, 0x63, 0x7A, 255)
        hi_c = (0x75, 0x81, 0x9B, 255)
        gap_c = (0x1D, 0x22, 0x2C, 255)
        if kind == "h":
            dr.rectangle((0, 0, 31, 10), fill=gap_c)
            for x in (2, 13, 24):
                dr.rectangle((x, 1, x + 6, 11), fill=top_c)
                dr.line((x, 1, x + 6, 1), fill=hi_c)
                dr.line((x, 11, x + 6, 11), fill=(0x25, 0x2B, 0x38, 255))
            dr.line((0, 12, 31, 12), fill=hi_c)
        elif kind == "v":
            dr.rectangle((0, 0, 10, 31), fill=gap_c)
            for y in (2, 13, 24):
                dr.rectangle((1, y, 11, y + 6), fill=top_c)
                dr.line((1, y, 11, y), fill=hi_c)
            dr.line((12, 0, 12, 31), fill=hi_c)
        else:
            dr.rectangle((0, 0, 31, 31), fill=gap_c)
            dr.rectangle((2, 2, 29, 29), fill=(0x32, 0x39, 0x4A, 255))
            for x0, y0 in ((2, 2), (20, 2), (2, 20), (20, 20)):
                dr.rectangle((x0, y0, x0 + 9, y0 + 9), fill=top_c)
                dr.line((x0, y0, x0 + 9, y0), fill=hi_c)
            dr.rectangle((10, 10, 21, 21), fill=(0x22, 0x27, 0x33, 255))
        return base

    save_png(make_battlement("h"), td / "battlement_h.png")
    save_png(make_battlement("v"), td / "battlement_v.png")
    save_png(make_battlement("corner"), td / "battlement_corner.png")

    # Moat animation (2 subtle frames)
    dw = remap_grayscale_ramp(
        c_open("water/deep_water.png"), MOAT_HEX, lo=0.10, hi=0.72, contrast=0.75, quantize_steps=5
    )
    sw = remap_grayscale_ramp(
        c_open("water/shallow_water.png"),
        MOAT_HEX,
        lo=0.14,
        hi=0.78,
        contrast=0.72,
        quantize_steps=5,
    )
    # Add subtle shifted specular ripple lines on frame 1
    save_png(dw, td / "moat_0.png")
    m1 = Image.fromarray(np.roll(np.array(sw), shift=3, axis=1), "RGBA")
    save_png(m1, td / "moat_1.png")

    # Portal pad & Core sanctuary pad
    portal_base = remap_grayscale_ramp(
        c_open("floor/rect_gray0.png"),
        CITADEL_SLATE_HEX,
        lo=0.18,
        hi=0.58,
        contrast=0.75,
        quantize_steps=5,
    )
    pd = ImageDraw.Draw(portal_base)
    pd.ellipse((3, 3, 28, 28), outline=(0x9E, 0x45, 0x2F, 255), width=2)
    pd.ellipse(
        (6, 6, 25, 25), fill=(0x26, 0x1A, 0x1F, 255), outline=(0xFF, 0x92, 0x3C, 255), width=1
    )
    pd.ellipse((10, 10, 21, 21), fill=(0x54, 0x24, 0x1B, 255))
    pd.ellipse((13, 13, 18, 18), fill=(0xFF, 0xC6, 0x6A, 255))
    save_png(portal_base, td / "portal_floor.png")

    core_base = remap_grayscale_ramp(
        c_open("floor/rect_gray1.png"),
        TERRAIN_SLATE_HEX,
        lo=0.28,
        hi=0.78,
        contrast=0.78,
        quantize_steps=5,
    )
    cd = ImageDraw.Draw(core_base)
    cd.rectangle((2, 2, 29, 29), outline=(0xA6, 0x85, 0x50, 255), width=2)
    cd.polygon(
        [(16, 4), (27, 16), (16, 27), (4, 16)],
        fill=(0x2B, 0x23, 0x1E, 255),
        outline=(0xE6, 0xB3, 0x5A, 255),
    )
    cd.ellipse((10, 10, 22, 22), fill=(0xC4, 0x62, 0x24, 255), outline=(0xFF, 0xD4, 0x79, 255))
    cd.ellipse((13, 13, 19, 19), fill=(0xFF, 0xEA, 0x9E, 255))
    save_png(core_base, td / "core_floor.png")

    # Brazier animation (4 frames, forged iron bowl + flickering ember flame from makhleb_flame)
    fl1 = c_open("altars/makhleb_flame1.png")
    fl2 = c_open("altars/makhleb_flame2.png")

    def extract_flame_only(src: Image.Image, shift_x: int = 0, flip: bool = False) -> Image.Image:
        if flip:
            src = src.transpose(Image.FLIP_LEFT_RIGHT)
        arr = np.array(src)
        h_a, s_a, v_a = rgb_to_hsv_np(arr[..., :3])
        yy = np.indices((32, 32))[0]
        # Candidate flame pixels strictly above the grey stone pedestal (y <= 19)
        # Keep ALL inner white-hot pixels AND warm red/orange/yellow body, dropping grey outlines/stone!
        warm = ((h_a <= 68) | (h_a >= 332)) & (s_a > 0.22)
        white_hot = (v_a > 0.86) & (s_a <= 0.26)
        dark_rim = (v_a < 0.25) & (s_a < 0.35)
        cand = (arr[..., 3] > 64) & (yy <= 19) & (warm | white_hot) & (~dark_rim)
        # Also drop grey stone pedestal sides sitting on rows 16..19 with very low sat & mid value
        grey_stone = (s_a < 0.16) & (v_a <= 0.86)
        cand &= ~grey_stone
        # Flood-fill keep only the main flame connected component seeded from rows 8..18
        keep = np.zeros_like(cand)
        seeds = list(zip(*np.where(cand & (yy >= 8) & (yy <= 18))))
        stack = list(seeds)
        for sy, sx in seeds:
            keep[sy, sx] = True
        while stack:
            cy, cx = stack.pop()
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if 0 <= ny < 20 and 0 <= nx < 32 and cand[ny, nx] and not keep[ny, nx]:
                    keep[ny, nx] = True
                    stack.append((ny, nx))
        # Also keep bright flame pixels right next to bottom row inside white/gold core
        out = np.zeros_like(arr)
        out[keep] = arr[keep]
        # Gentle 1px warm ember rim outside flame (prevents chopped white edges on dark floor)
        kp = np.pad(keep.astype(np.uint8), 1, mode="constant", constant_values=0)
        dil = (
            (kp[0:32, 1:33] == 1)
            | (kp[2:34, 1:33] == 1)
            | (kp[1:33, 0:32] == 1)
            | (kp[1:33, 2:34] == 1)
        )
        rim = dil & (~keep) & (yy <= 20)
        out[rim] = [0xC9, 0x3E, 0x1A, 255]
        if shift_x:
            shifted = np.zeros_like(out)
            if shift_x > 0:
                shifted[:, shift_x:] = out[:, :-shift_x]
            else:
                shifted[:, :shift_x] = out[:, -shift_x:]
            out = shifted
        return Image.fromarray(out, "RGBA")

    flames = [
        extract_flame_only(fl1, 0, False),
        extract_flame_only(fl2, 0, False),
        extract_flame_only(fl1, 0, True),
        extract_flame_only(fl2, 0, True),
    ]

    def make_brazier(flame_im: Image.Image, obsidian: bool = False) -> Image.Image:
        im = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        dr.ellipse((7, 25, 25, 30), fill=(12, 10, 18, 105))
        body = (0x24, 0x20, 0x2C) if obsidian else (0x34, 0x3A, 0x48)
        hi = (0x54, 0x49, 0x5E) if obsidian else (0x5E, 0x67, 0x7A)
        trim = (0xFF, 0x92, 0x3C) if obsidian else (0xD9, 0x89, 0x36)
        dr.rectangle((12, 23, 19, 27), fill=body)
        dr.rectangle((9, 26, 22, 28), fill=body)
        dr.polygon([(7, 17), (25, 17), (22, 24), (10, 24)], fill=body)
        dr.line((8, 17, 24, 17), fill=hi, width=2)
        dr.rectangle((10, 20, 22, 21), fill=trim)
        dr.ellipse((10, 15, 22, 19), fill=(0xFF, 0x8C, 0x2E, 255))
        # Crop flame tightly & paste centered straight into bowl (zero edge clipping!)
        fa = np.array(flame_im)
        fys, fxs = np.where(fa[..., 3] > 0)
        if len(fxs) > 0:
            fc = flame_im.crop(
                (int(fxs.min()), int(fys.min()), int(fxs.max()) + 1, int(fys.max()) + 1)
            )
            im.alpha_composite(fc, ((32 - fc.width) // 2, 18 - fc.height))
        return polish_entity(im, rim_strength=0.14, bounce_strength=0.18)

    for i, fl in enumerate(flames):
        save_png(make_brazier(fl, obsidian=False), td / f"brazier_{i}.png")
        save_png(make_brazier(fl, obsidian=True), td / f"citadel_brazier_{i}.png")

    # Tattered Banner animation (3 frames from 0x72 atlas red banner + iron pole)
    raw_banner = atlas.crop((16, 32, 32, 48))

    # Mask out brick wall background behind banner -> keep cloth & crossbar
    def build_banner_frame(sway: int) -> Image.Image:
        im = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        dr.ellipse((11, 27, 21, 30), fill=(12, 10, 18, 95))
        # Iron pole
        dr.rectangle((15, 4, 16, 28), fill=(0x4A, 0x52, 0x64, 255))
        dr.rectangle((14, 3, 17, 5), fill=(0xE6, 0xB3, 0x5A, 255))
        dr.rectangle((9, 6, 22, 7), fill=(0x6C, 0x75, 0x89, 255))
        # Remap red banner cloth from raw_banner (skip brick pixels)
        barr = np.array(raw_banner)
        bh, bs, bv = rgb_to_hsv_np(barr[..., :3])
        is_cloth = (barr[..., 3] > 128) & ((bh <= 25) | (bh >= 335)) & (bs > 0.35)
        cloth_im = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
        carr = np.zeros_like(barr)
        carr[is_cloth] = barr[is_cloth]
        # Shift cloth hue slightly richer crimson-ember
        carr[is_cloth, 0] = np.clip(carr[is_cloth, 0] * 1.05, 0, 255)
        carr[is_cloth, 1] = np.clip(carr[is_cloth, 1] * 0.72, 0, 255)
        carr[is_cloth, 2] = np.clip(carr[is_cloth, 2] * 0.65, 0, 255)
        # Apply gentle bounds-checked row-wise sway (NO horizontal wraparound!)
        swayed = np.zeros_like(carr)
        for y in range(16):
            dx = int(round(sway * (y / 14.0)))
            if dx == 0:
                swayed[y] = carr[y]
            elif dx > 0:
                swayed[y, dx:] = carr[y, :-dx]
            else:
                swayed[y, :dx] = carr[y, -dx:]
        # Gold emblem diamond on cloth
        ex = 7 + (0 if sway <= 0 else 1)
        swayed[5:8, ex : ex + 2] = [0xFF, 0xC6, 0x62, 255]
        cloth_im = Image.fromarray(swayed, "RGBA").resize((24, 24), Image.NEAREST)
        im.alpha_composite(cloth_im, (4, 6))
        return polish_entity(im, rim_strength=0.12, bounce_strength=0.14)

    for i, sw_off in enumerate((-1, 0, 1)):
        save_png(build_banner_frame(sw_off), td / f"banner_{i}.png")

    # --- CITADEL BIOME (地脉赤庭): darker obsidian-slate + subtle ember veins ---
    cit_sources = [
        ("floor/black_cobalt01.png", 0.14, 0.56, 0.72),
        ("floor/black_cobalt02.png", 0.14, 0.58, 0.70),
        ("floor/black_cobalt03.png", 0.14, 0.54, 0.74),
        ("floor/grey_dirt0.png", 0.18, 0.58, 0.68),
    ]
    for idx, (rel, lo, hi, con) in enumerate(cit_sources):
        im = remap_grayscale_ramp(
            c_open(rel), CITADEL_SLATE_HEX, lo=lo, hi=hi, contrast=con, quantize_steps=6
        )
        im = soften_tile(im, (0x28, 0x2E, 0x3C), 0.24)
        save_png(im, td / f"citadel_floor_{idx}.png")

    # Sparse, delicate ember-vein hairline fissure overlays (calm, low-alpha, projector-safe!)
    vein_paths = [
        [
            [(2, 20), (8, 17), (14, 19), (21, 13), (29, 10)],
            [(14, 19), (17, 25), (22, 29)],
        ],
        [
            [(4, 4), (9, 10), (16, 12), (20, 21), (26, 26)],
            [(16, 12), (23, 8)],
        ],
        [
            [(1, 11), (7, 13), (12, 8), (19, 10), (26, 18), (30, 16)],
            [(19, 10), (15, 22)],
        ],
    ]
    for idx, paths in enumerate(vein_paths):
        ov = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        od = ImageDraw.Draw(ov)
        # Soft outer warm halo (very low alpha)
        for pts in paths:
            od.line(pts, fill=(0xD9, 0x56, 0x20, 42), width=3)
        # Thin crisp glowing core seam
        for pts in paths:
            od.line(pts, fill=(0xFF, 0x98, 0x3C, 96), width=1)
        # 2-3 bright hot node pixels at fissure junctions
        hx, hy = paths[0][len(paths[0]) // 2]
        ov.putpixel((hx, hy), (0xFF, 0xDC, 0x82, 135))
        save_png(ov, td / f"citadel_vein_{idx}.png")

    # Citadel walls & basalt rocks
    cwt = remap_grayscale_ramp(
        c_open("wall/stone_dark1.png"),
        CITADEL_SLATE_HEX,
        lo=0.28,
        hi=0.72,
        contrast=0.80,
        quantize_steps=5,
    )
    cd = ImageDraw.Draw(cwt)
    cd.line((0, 0, 31, 0), fill=(0x5E, 0x67, 0x7D, 255))
    cd.line((0, 31, 31, 31), fill=(0x19, 0x1D, 0x26, 255))
    save_png(cwt, td / "citadel_wall_top.png")

    cwf = remap_grayscale_ramp(
        c_open("wall/brick_gray1.png"),
        CITADEL_SLATE_HEX,
        lo=0.06,
        hi=0.52,
        contrast=0.88,
        quantize_steps=6,
    )
    cf = ImageDraw.Draw(cwf)
    cf.line((0, 0, 31, 0), fill=(0x52, 0x5A, 0x6F, 255))
    # Subtle glowing horizontal molten seam
    cf.line((4, 15, 13, 15), fill=(0xE0, 0x65, 0x2B, 170))
    cf.line((19, 23, 28, 23), fill=(0xC7, 0x4E, 0x22, 160))
    cf.rectangle((0, 29, 31, 31), fill=(0x16, 0x19, 0x22, 255))
    save_png(cwf, td / "citadel_wall_face.png")

    cit_rock_pal = [(0x1A, 0x1E, 0x29), (0x2E, 0x33, 0x44), (0x4A, 0x51, 0x66), (0x72, 0x53, 0x49)]
    for v in range(3):
        rk = make_rock_cluster(v, cit_rock_pal)
        # Tiny ember glint along base fracture
        rd = ImageDraw.Draw(rk)
        rd.line((11, 24, 17, 24), fill=(0xFF, 0x8A, 0x38, 190))
        save_png(rk, td / f"citadel_rock_{v}.png")

    # Citadel forge altar pad
    alt = remap_grayscale_ramp(
        c_open("floor/rect_gray2.png"),
        CITADEL_SLATE_HEX,
        lo=0.18,
        hi=0.60,
        contrast=0.82,
        quantize_steps=5,
    )
    ad = ImageDraw.Draw(alt)
    ad.rectangle((1, 1, 30, 30), outline=(0x5A, 0x47, 0x3E, 255), width=2)
    ad.ellipse(
        (4, 4, 27, 27), fill=(0x24, 0x1A, 0x1E, 255), outline=(0xE6, 0x7A, 0x34, 255), width=2
    )
    ad.polygon(
        [(16, 6), (25, 16), (16, 25), (7, 16)],
        fill=(0x3C, 0x1E, 0x1A, 255),
        outline=(0xFF, 0xC4, 0x66, 255),
    )
    ad.ellipse((12, 12, 19, 19), fill=(0xFF, 0x92, 0x3C, 255))
    ad.ellipse((14, 14, 17, 17), fill=(0xFF, 0xED, 0xB3, 255))
    save_png(alt, td / "citadel_altar.png")

    return {
        "tile_size": [32, 32],
        "pass": {
            "floors": [f"tiles/pass_floor_{i}.png" for i in range(4)],
            "paths": [f"tiles/pass_path_{i}.png" for i in range(2)],
            "wall_top": "tiles/pass_wall_top.png",
            "wall_face": "tiles/pass_wall_face.png",
            "rocks": [f"tiles/pass_rock_{i}.png" for i in range(3)],
            "battlements": {
                "h": "tiles/battlement_h.png",
                "v": "tiles/battlement_v.png",
                "corner": "tiles/battlement_corner.png",
            },
            "moat": ["tiles/moat_0.png", "tiles/moat_1.png"],
            "portal": "tiles/portal_floor.png",
            "core": "tiles/core_floor.png",
            "brazier": [f"tiles/brazier_{i}.png" for i in range(4)],
            "banner": [f"tiles/banner_{i}.png" for i in range(3)],
        },
        "citadel": {
            "floors": [f"tiles/citadel_floor_{i}.png" for i in range(4)],
            "veins": [f"tiles/citadel_vein_{i}.png" for i in range(3)],
            "wall_top": "tiles/citadel_wall_top.png",
            "wall_face": "tiles/citadel_wall_face.png",
            "rocks": [f"tiles/citadel_rock_{i}.png" for i in range(3)],
            "altar": "tiles/citadel_altar.png",
            "brazier": [f"tiles/citadel_brazier_{i}.png" for i in range(4)],
        },
    }


# ==============================================================================
# 2. TOWERS (Foozle Spire Pack 1,3,4 + bespoke Barricade bastion)
# ==============================================================================


def tint_tower_accent(im: Image.Image, mode: str) -> Image.Image:
    """Shift tower palette cleanly to Bundle C semantic materials."""
    arr = np.array(im.convert("RGBA"))
    a = arr[..., 3]
    rgb = arr[..., :3].astype(np.float32)
    h, s, v = rgb_to_hsv_np(arr[..., :3])
    vis = a >= 128

    if mode == "mg":
        # Tower 06: warm forged iron/steel + amber/brass shields + subtle teal spark tips!
        # Cyan/blue arrow tips -> crisp spark teal #5cd6c0
        cyan_mask = vis & (h >= 165) & (h <= 225) & (s > 0.25)
        rgb[cyan_mask, 0] = 0x5C * v[cyan_mask] + 20
        rgb[cyan_mask, 1] = 0xD6 * v[cyan_mask] + 15
        rgb[cyan_mask, 2] = 0xC0 * v[cyan_mask] + 10
        # Warm brass/wood boost slightly toward #e6b35a / #d98936
        warm_mask = vis & (h >= 15) & (h <= 55) & (s > 0.25)
        rgb[warm_mask, 0] = np.clip(rgb[warm_mask, 0] * 1.08, 0, 255)
        rgb[warm_mask, 1] = np.clip(rgb[warm_mask, 1] * 1.02, 0, 255)
        rgb[warm_mask, 2] = np.clip(rgb[warm_mask, 2] * 0.78, 0, 255)
        # Cool grey stone slightly warmer slate
        grey_mask = vis & (s < 0.20) & (v > 0.22)
        rgb[grey_mask] = rgb[grey_mask] * np.array([0.92, 0.94, 0.99])

    elif mode == "sniper":
        # Tower 01: dark gunmetal steel + crisp electric-blue rail accents (#6ed6ff / #3b8fd9)
        blue_mask = vis & (h >= 165) & (h <= 240) & (s > 0.22)
        rgb[blue_mask, 0] = np.clip(
            0x3B
            + (0x6E - 0x3B) * np.clip(v[blue_mask] * 1.25, 0, 1)
            + 45 * np.clip(v[blue_mask] - 0.75, 0, 1) * 4,
            0,
            255,
        )
        rgb[blue_mask, 1] = np.clip(
            0x8F
            + (0xD6 - 0x8F) * np.clip(v[blue_mask] * 1.25, 0, 1)
            + 30 * np.clip(v[blue_mask] - 0.75, 0, 1) * 4,
            0,
            255,
        )
        rgb[blue_mask, 2] = np.clip(
            0xD9 + (0xFF - 0xD9) * np.clip(v[blue_mask] * 1.2, 0, 1), 0, 255
        )
        # Warm wood/brown bow parts -> gunmetal steel-blue!
        wood_mask = vis & (h >= 10) & (h <= 50) & (s > 0.22)
        lv = v[wood_mask]
        rgb[wood_mask, 0] = lv * 105
        rgb[wood_mask, 1] = lv * 124
        rgb[wood_mask, 2] = lv * 152
        # Darken grey stone into gunmetal slate
        grey_mask = vis & (s < 0.22) & (v > 0.16)
        rgb[grey_mask] = rgb[grey_mask] * np.array([0.70, 0.78, 0.90])

    elif mode == "mortar":
        # Tower 07: heavy forged iron/copper + glowing molten-orange forge core (#ff923c / #ffd479)
        # Remap cyan (L1) & green (L3) glowing cores/conduits -> molten gold/orange!
        glow_mask = vis & (((h >= 70) & (h <= 215)) & (s > 0.28))
        lv = np.clip(v[glow_mask], 0.0, 1.0)
        molten_ramp = ramp_array(["#6e1f12", "#c94c1d", "#ff923c", "#ffd479", "#fff4c8"])
        rgb[glow_mask] = lerp_ramp(np.clip(lv * 1.12 - 0.08, 0, 1), molten_ramp)
        # Already orange/gold flames: boost crispness
        orange_mask = vis & (h >= 10) & (h <= 55) & (s > 0.35)
        rgb[orange_mask, 0] = np.clip(rgb[orange_mask, 0] * 1.08, 0, 255)
        rgb[orange_mask, 1] = np.clip(rgb[orange_mask, 1] * 1.04, 0, 255)
        # Neutral steel -> warm dark iron/copper
        grey_mask = vis & (s < 0.22) & (v > 0.16)
        rgb[grey_mask] = rgb[grey_mask] * np.array([0.84, 0.79, 0.80])

    out = np.dstack([np.clip(np.round(rgb), 0, 255).astype(np.uint8), a])
    return Image.fromarray(out, "RGBA")


def build_towers(raw: Path, out: Path) -> dict[str, Any]:
    """Forge 4 dramatically distinct tower silhouettes passing a 1x pure-black squint test.

    - tower_0 (MG Repeater): LOW, COMPACT, WIDE octagonal iron turret + short stubby multi-barrel rotary + side ammo drum (brass + teal spark hint).
    - tower_1 (Rail Sniper): TALL, SLIM stepped cold-steel spire + ultra-long needle-thin protruding railgun + rear breech block (gunmetal + electric blue).
    - tower_2 (Forge Mortar): WIDEST, CHUNKIEST low-center flared cast-iron bastion + thick wide-bell stubby mortar tube + molten orange furnace rim.
    - tower_3 (Barricade): LOW, FLAT, WIDE serrated iron-spiked stone barrier wall (zero tower look).

    All weapon frames are symmetric square canvases centered on weapon_pivot=[S//2, S//2],
    facing straight UP (base_angle_deg=-90 in screen coords where 0=+X right, +90=+Y down).
    """
    td = out / "towers"
    td.mkdir(parents=True, exist_ok=True)

    # Color helper palettes
    iron_d = (0x26, 0x2B, 0x38, 255)
    iron_m = (0x44, 0x4D, 0x60, 255)
    iron_h = (0x76, 0x82, 0x99, 255)
    iron_l = (0x9A, 0xA6, 0xBD, 255)
    brass_d = (0x85, 0x56, 0x24, 255)
    brass_m = (0xD9, 0x89, 0x36, 255)
    brass_h = (0xE6, 0xB3, 0x5A, 255)
    brass_l = (0xFF, 0xE2, 0x9A, 255)
    teal_c = (0x5C, 0xD6, 0xC0, 255)
    teal_hi = (0xCE, 0xFF, 0xF5, 255)

    gun_d = (0x1F, 0x27, 0x36, 255)
    gun_m = (0x39, 0x46, 0x5C, 255)
    gun_h = (0x62, 0x74, 0x90, 255)
    gun_l = (0x94, 0xA8, 0xC4, 255)
    eblue_d = (0x22, 0x5D, 0x9E, 255)
    eblue_m = (0x3B, 0x8F, 0xD9, 255)
    eblue_h = (0x6E, 0xD6, 0xFF, 255)
    eblue_l = (0xE6, 0xFA, 0xFF, 255)

    cast_d = (0x23, 0x1F, 0x26, 255)
    cast_m = (0x45, 0x3E, 0x46, 255)
    cast_h = (0x6F, 0x64, 0x6C, 255)
    cop_d = (0x6E, 0x36, 0x22, 255)
    cop_m = (0xB3, 0x5B, 0x2D, 255)
    cop_h = (0xDE, 0x85, 0x48, 255)
    mol_d = (0xB8, 0x38, 0x18, 255)
    mol_m = (0xFF, 0x92, 0x3C, 255)
    mol_h = (0xFF, 0xD4, 0x79, 255)
    mol_l = (0xFF, 0xF5, 0xCC, 255)

    def make_mg_base(lvl: int) -> tuple[Image.Image, list[float]]:
        # LOW, COMPACT, WIDE octagonal armored rotary turret platform (height 26/28/30!)
        w = 34 if lvl < 3 else 36
        h = 26 + (lvl - 1) * 2
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        cx = w // 2
        # Contact shadow
        dr.ellipse((2, h - 6, w - 3, h - 1), fill=(12, 10, 18, 120))
        # Octagonal low bunker wall face
        y_top = 4
        y_deck = h - 11
        # Lower front armored skirt (very short & wide!)
        dr.polygon([(3, y_deck), (w - 4, y_deck), (w - 2, h - 3), (1, h - 3)], fill=iron_d)
        dr.rectangle((4, y_deck + 1, w - 5, h - 5), fill=iron_m)
        dr.line((4, h - 4, w - 5, h - 4), fill=iron_d)
        # Brass bumper ribs & tier pips on short front face
        dr.rectangle((2, y_deck + 2, 5, h - 4), fill=brass_d)
        dr.rectangle((w - 6, y_deck + 2, w - 3, h - 4), fill=brass_d)
        for pi in range(lvl):
            px = cx - (lvl * 4 - 2) // 2 + pi * 4
            dr.rectangle((px, y_deck + 3, px + 2, y_deck + 6), fill=brass_h)
            dr.point((px + 1, y_deck + 4), fill=brass_l)
        # Top octagonal deck
        dr.polygon(
            [
                (7, y_top),
                (w - 8, y_top),
                (w - 3, y_top + 4),
                (w - 3, y_deck + 1),
                (w - 8, y_deck + 4),
                (7, y_deck + 4),
                (2, y_deck + 1),
                (2, y_top + 4),
            ],
            fill=iron_m,
        )
        dr.line((7, y_top, w - 8, y_top), fill=iron_l)
        dr.line((3, y_top + 4, 7, y_top), fill=iron_h)
        # Brass circular turret ring
        rcx, rcy = cx, (y_top + y_deck + 3) // 2
        rx, ry = 8 + lvl, 6
        dr.ellipse((rcx - rx, rcy - ry, rcx + rx, rcy + ry), fill=brass_d, outline=brass_h)
        dr.ellipse((rcx - rx + 2, rcy - ry + 2, rcx + rx - 2, rcy + ry - 2), fill=iron_d)
        # Corner rivets
        for rxp, ryp in ((5, y_top + 4), (w - 6, y_top + 4), (5, y_deck + 1), (w - 6, y_deck + 1)):
            dr.point((rxp, ryp), fill=brass_h)
        # L2/L3 side armor cheek plates (even wider squat stance!)
        if lvl >= 2:
            dr.rectangle((1, rcy - 2, 3, rcy + 4), fill=brass_m)
            dr.rectangle((w - 4, rcy - 2, w - 2, rcy + 4), fill=brass_m)
        if lvl == 3:
            dr.rectangle((0, rcy - 1, 2, rcy + 5), fill=brass_h)
            dr.rectangle((w - 3, rcy - 1, w - 1, rcy + 5), fill=brass_h)
        im = polish_entity(im, rim_strength=0.14, bounce_strength=0.15)
        return im, [float(rcx), float(rcy)]

    def make_mg_weapon_strip(lvl: int) -> tuple[Image.Image, int, int]:
        # Stubby-but-distinctive protruding TWIN/TRIPLE rapid-fire barrels w/ side ammo drum (facing UP = -90 deg!)
        # Separating barrel gap + asymmetric ammo drum makes MG instantly distinct from Mortar cauldron in pure black!
        S = 44
        cx = cy = S // 2
        frames = []
        n_frames = 6
        for fi in range(n_frames):
            im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            dr = ImageDraw.Draw(im)
            recoil = 2 if fi in (1, 3) else (1 if fi == 2 else 0)
            flash_side = -1 if fi == 1 else (1 if fi == 3 else 0)
            # Prominent right-side ammo drum box (strong asymmetric silhouette!)
            dr.rectangle((cx + 5, cy - 2 + recoil, cx + 12, cy + 7 + recoil), fill=brass_d)
            dr.rectangle((cx + 6, cy - 1 + recoil, cx + 11, cy + 6 + recoil), fill=brass_m)
            dr.line((cx + 6, cy - 1 + recoil, cx + 11, cy - 1 + recoil), fill=brass_l)
            dr.rectangle((cx + 3, cy + 0 + recoil, cx + 5, cy + 3 + recoil), fill=brass_h)
            # Compact left heat-sink pod
            dr.rectangle((cx - 8, cy - 1 + recoil, cx - 5, cy + 4 + recoil), fill=iron_m)
            dr.point((cx - 7, cy + 0 + recoil), fill=teal_c)
            # Clearly separated protruding rapid-fire barrels (gap readable even in pure black!)
            if lvl == 1:
                bxs = [cx - 4, cx + 2]
                b_len = 17
            elif lvl == 2:
                bxs = [cx - 5, cx - 1, cx + 3]
                b_len = 18
            else:
                bxs = [cx - 6, cx - 2, cx + 2, cx + 5]
                b_len = 19
            for bi, bx in enumerate(bxs):
                bt = cy - b_len + recoil + (1 if (fi % 2 == bi % 2 and fi in (1, 2, 3, 4)) else 0)
                dr.rectangle((bx, bt, bx + 1, cy - 1 + recoil), fill=iron_h)
                dr.line((bx, bt, bx, cy - 1 + recoil), fill=iron_l)
                dr.rectangle((bx, bt, bx + 1, bt + 1), fill=brass_h)
            # Slim mid-barrel brass clamp (keeps air gaps visible between barrels!)
            clamp_y = cy - 9 + recoil
            dr.rectangle((bxs[0] - 1, clamp_y, bxs[-1] + 2, clamp_y + 1), fill=brass_m)
            dr.line((bxs[0] - 1, clamp_y, bxs[-1] + 2, clamp_y), fill=brass_l)
            # Compact boxy turret housing
            dr.rectangle((cx - 5, cy - 2 + recoil, cx + 5, cy + 6 + recoil), fill=iron_m)
            dr.rectangle((cx - 4, cy - 1 + recoil, cx + 4, cy + 4 + recoil), fill=brass_d)
            dr.line((cx - 5, cy - 2 + recoil, cx + 5, cy - 2 + recoil), fill=iron_l)
            # Crisp teal spark core hint on breech!
            dr.rectangle((cx - 1, cy + 0 + recoil, cx + 1, cy + 2 + recoil), fill=teal_c)
            dr.point((cx, cy + 1 + recoil), fill=teal_hi)
            if lvl == 3:
                dr.polygon(
                    [
                        (cx - 8, cy - 4 + recoil),
                        (cx - 4, cy - 2 + recoil),
                        (cx - 4, cy + 2 + recoil),
                        (cx - 8, cy + 0 + recoil),
                    ],
                    fill=brass_h,
                )
                dr.polygon(
                    [
                        (cx + 8, cy - 4 + recoil),
                        (cx + 4, cy - 2 + recoil),
                        (cx + 4, cy + 2 + recoil),
                        (cx + 8, cy + 0 + recoil),
                    ],
                    fill=brass_h,
                )
            if flash_side != 0 or (lvl >= 2 and fi == 2):
                fx = cx + (flash_side * 3 if flash_side else 0)
                fy = cy - b_len - 2 + recoil
                dr.polygon(
                    [(fx, fy - 3), (fx + 3, fy + 1), (fx, fy + 2), (fx - 3, fy + 1)], fill=brass_h
                )
                dr.rectangle((fx - 1, fy - 1, fx + 1, fy + 1), fill=teal_hi)
            im = polish_entity(im, rim_strength=0.14, bounce_strength=0.14)
            frames.append(im)
        strip = Image.new("RGBA", (S * n_frames, S), (0, 0, 0, 0))
        for fi, fr in enumerate(frames):
            strip.paste(fr, (fi * S, 0))
        return strip, S, n_frames

    def make_sniper_base(lvl: int) -> tuple[Image.Image, list[float]]:
        # TALL, SLIM stepped gunmetal observation spire (width 26/28/28, height 46/50/54!)
        w = 26 if lvl == 1 else 28
        h = 46 + (lvl - 1) * 4
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        cx = w // 2
        # Narrow grounded shadow
        dr.ellipse((3, h - 6, w - 4, h - 1), fill=(12, 10, 18, 125))
        # Narrow flared base feet
        dr.polygon([(3, h - 10), (w - 4, h - 10), (w - 2, h - 2), (1, h - 2)], fill=gun_d)
        dr.rectangle((4, h - 9, w - 5, h - 4), fill=gun_m)
        # Tall tapered slender column shaft (obviously skinny & towering!)
        shaft_w = 14 if lvl == 1 else 16
        sx0, sx1 = cx - shaft_w // 2, cx + shaft_w // 2
        y_cap_bot = 17
        dr.rectangle((sx0, y_cap_bot, sx1, h - 9), fill=gun_d)
        dr.rectangle((sx0 + 1, y_cap_bot, sx1 - 1, h - 9), fill=gun_m)
        dr.line((sx0 + 1, y_cap_bot, sx0 + 1, h - 9), fill=gun_h)
        # Diagonal buttress ribs near bottom
        dr.polygon([(3, h - 9), (sx0 + 1, h - 20), (sx0 + 1, h - 9)], fill=gun_d)
        dr.polygon([(w - 4, h - 9), (sx1 - 1, h - 20), (sx1 - 1, h - 9)], fill=gun_d)
        # Vertical glowing electric-blue rail capacitor slits (1/2/3 glowing vertical strips!)
        slit_xs = [cx] if lvl == 1 else ([cx - 3, cx + 3] if lvl == 2 else [cx - 4, cx, cx + 4])
        for slx in slit_xs:
            dr.rectangle((slx, y_cap_bot + 4, slx + 1, h - 12), fill=eblue_d)
            dr.line((slx, y_cap_bot + 5, slx, h - 13), fill=eblue_h)
            dr.point((slx, y_cap_bot + 6), fill=eblue_l)
        # Small sleek horizontal masonry rings along the tall spire
        for ry in (h - 17, y_cap_bot + 10):
            if ry > y_cap_bot + 2:
                dr.line((sx0 - 1, ry, sx1 + 1, ry), fill=gun_l)
                dr.line((sx0 - 1, ry + 1, sx1 + 1, ry + 1), fill=gun_d)
        # Slim overhanging steel turret crow's-nest crown at top
        dr.rectangle((cx - 9, 4, cx + 9, y_cap_bot), fill=gun_m)
        dr.rectangle((cx - 8, 5, cx + 8, y_cap_bot - 2), fill=gun_d)
        dr.line((cx - 9, 4, cx + 9, 4), fill=gun_l)
        # Small corner merlons on spire crown
        for mx in (cx - 9, cx + 7):
            dr.rectangle((mx, 2, mx + 2, 6), fill=gun_h)
            dr.point((mx, 2), fill=eblue_h)
        # Circular turret pad at top
        rcx, rcy = cx, 11
        dr.ellipse((rcx - 6, rcy - 5, rcx + 6, rcy + 5), fill=eblue_d, outline=gun_l)
        dr.ellipse((rcx - 4, rcy - 3, rcx + 4, rcy + 3), fill=gun_d)
        im = polish_entity(im, rim_strength=0.14, bounce_strength=0.12)
        return im, [float(rcx), float(rcy)]

    def make_sniper_weapon_strip(lvl: int) -> tuple[Image.Image, int, int]:
        # ULTRA-LONG needle-thin electric railgun barrel + heavy rear breech counterbalance (facing UP = -90 deg!)
        # Dramatic overhang length: L1=46px, L2=52px, L3=56px canvas!
        S = 50 if lvl == 1 else (54 if lvl == 2 else 58)
        cx = cy = S // 2
        barrel_len = 19 + lvl * 2  # extends 21/23/25px UP from center!
        breech_len = 10 + lvl  # counter-balance tail extends 11/12/13px DOWN!
        frames = []
        n_frames = 6
        for fi in range(n_frames):
            im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            dr = ImageDraw.Draw(im)
            recoil = 4 if fi == 1 else (2 if fi == 2 else (1 if fi == 3 else 0))
            # Heavy slim rear breech & power-cell tail counterbalance
            dr.rectangle((cx - 3, cy + 1 + recoil, cx + 3, cy + breech_len + recoil), fill=gun_d)
            dr.rectangle(
                (cx - 2, cy + 2 + recoil, cx + 2, cy + breech_len - 1 + recoil), fill=gun_m
            )
            dr.line((cx - 2, cy + 2 + recoil, cx - 2, cy + breech_len - 1 + recoil), fill=gun_l)
            # Rear stabilizing fin / power capacitor butt
            dr.polygon(
                [
                    (cx - 5, cy + breech_len - 2 + recoil),
                    (cx + 5, cy + breech_len - 2 + recoil),
                    (cx + 3, cy + breech_len + 1 + recoil),
                    (cx - 3, cy + breech_len + 1 + recoil),
                ],
                fill=eblue_m,
            )
            # ULTRA-LONG twin parallel rail prongs (unmistakable thin spear!)
            top_y = cy - barrel_len + recoil
            dr.rectangle((cx - 2, top_y, cx - 1, cy + recoil), fill=gun_h)
            dr.rectangle((cx + 1, top_y, cx + 2, cy + recoil), fill=gun_h)
            dr.line((cx - 2, top_y, cx - 2, cy + recoil), fill=gun_l)
            # Glowing electric-blue rail slot straight down the middle!
            slot_col = eblue_l if fi in (1, 2) else eblue_h
            dr.line((cx, top_y + 1, cx, cy + 2 + recoil), fill=slot_col)
            # Accelerator coils spaced cleanly along long barrel
            for k in range(lvl + 1):
                ry = cy - 6 - k * 5 + recoil
                if ry > top_y + 2:
                    dr.line((cx - 4, ry, cx + 4, ry), fill=eblue_m)
                    dr.point((cx - 4, ry), fill=eblue_l)
                    dr.point((cx + 4, ry), fill=eblue_l)
            # Muzzle brake tip (sleek angled needle fins!)
            dr.polygon([(cx - 3, top_y + 3), (cx, top_y - 2), (cx + 3, top_y + 3)], fill=eblue_h)
            dr.point((cx, top_y - 1), fill=eblue_l)
            # Central targeting receiver + side scope prism
            dr.rectangle((cx - 4, cy - 3 + recoil, cx + 4, cy + 4 + recoil), fill=gun_m)
            dr.line((cx - 4, cy - 3 + recoil, cx + 4, cy - 3 + recoil), fill=gun_l)
            dr.rectangle((cx - 6, cy - 2 + recoil, cx - 4, cy + 2 + recoil), fill=eblue_h)
            dr.point((cx - 5, cy - 1 + recoil), fill=eblue_l)
            # L3 swept stealth wings at breech
            if lvl == 3:
                dr.polygon(
                    [
                        (cx - 8, cy + 4 + recoil),
                        (cx - 4, cy - 1 + recoil),
                        (cx - 4, cy + 5 + recoil),
                    ],
                    fill=gun_h,
                )
                dr.polygon(
                    [
                        (cx + 8, cy + 4 + recoil),
                        (cx + 4, cy - 1 + recoil),
                        (cx + 4, cy + 5 + recoil),
                    ],
                    fill=gun_h,
                )
            # Crisp electric-blue muzzle lance flash on fire!
            if fi == 1:
                dr.line((cx, max(1, top_y - 7), cx, top_y), fill=eblue_l, width=1)
                dr.polygon(
                    [(cx - 4, top_y + 1), (cx, top_y - 5), (cx + 4, top_y + 1)], fill=eblue_h
                )
                dr.rectangle((cx - 1, top_y - 2, cx + 1, top_y + 1), fill=eblue_l)
            elif fi == 2:
                dr.ellipse((cx - 3, max(1, top_y - 4), cx + 3, top_y + 1), fill=eblue_h)
            im = polish_entity(im, rim_strength=0.12, bounce_strength=0.10)
            frames.append(im)
        strip = Image.new("RGBA", (S * n_frames, S), (0, 0, 0, 0))
        for fi, fr in enumerate(frames):
            strip.paste(fr, (fi * S, 0))
        return strip, S, n_frames

    def make_mortar_base(lvl: int) -> tuple[Image.Image, list[float]]:
        # WIDEST, CHUNKIEST low-center flared circular cast-iron fortress bastion (width 38/40/42, height 30/32/34!)
        w = 38 + (lvl - 1) * 2
        h = 30 + (lvl - 1) * 2
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dr = ImageDraw.Draw(im)
        cx = w // 2
        # Big heavy wide shadow
        dr.ellipse((1, h - 7, w - 2, h - 1), fill=(12, 10, 18, 130))
        # Thick flared trapezoidal sloped cast-iron bunker walls
        y_top = 4
        y_deck = h - 12
        dr.polygon([(4, y_deck - 1), (w - 5, y_deck - 1), (w - 1, h - 3), (0, h - 3)], fill=cast_d)
        dr.polygon([(6, y_deck), (w - 7, y_deck), (w - 3, h - 5), (2, h - 5)], fill=cast_m)
        # Sloped copper armor ribs (heavy industrial silhouette!)
        for bx in (5, w - 9):
            dr.rectangle((bx, y_deck - 1, bx + 3, h - 4), fill=cop_d)
            dr.line((bx, y_deck - 1, bx, h - 4), fill=cop_h)
        # Glowing molten furnace hearth vent on front face!
        vw = 8 + lvl * 2
        vx0, vx1 = cx - vw // 2, cx + vw // 2
        dr.rectangle((vx0, y_deck + 2, vx1, h - 5), fill=cast_d)
        dr.rectangle((vx0 + 1, y_deck + 3, vx1 - 1, h - 6), fill=mol_d)
        dr.rectangle((vx0 + 2, y_deck + 4, vx1 - 2, h - 7), fill=mol_m)
        dr.line((vx0 + 2, y_deck + 5, vx1 - 2, y_deck + 5), fill=mol_h)
        # Iron grate bars across furnace vent
        for gx in range(vx0 + 3, vx1 - 1, 3):
            dr.line((gx, y_deck + 2, gx, h - 5), fill=cast_d)
        # Wide rounded/hexagonal armored deck rim
        dr.ellipse((2, y_top, w - 3, y_deck + 4), fill=cast_h)
        dr.ellipse((4, y_top + 2, w - 5, y_deck + 2), fill=cast_m)
        # Heavy sunken round mortar pit ringed in glowing copper & amber rivets
        rcx, rcy = cx, (y_top + y_deck + 3) // 2
        rx, ry = 11 + lvl, 7
        dr.ellipse((rcx - rx, rcy - ry, rcx + rx, rcy + ry), fill=cop_d, outline=cop_h)
        dr.ellipse((rcx - rx + 2, rcy - ry + 2, rcx + rx - 2, rcy + ry - 2), fill=cast_d)
        # Subtle glowing molten pool ring inside pit
        dr.ellipse((rcx - rx + 4, rcy - ry + 3, rcx + rx - 4, rcy + ry - 3), outline=mol_m)
        # Side ammo-shell boxes / blast shield ears jutting out left & right!
        dr.rectangle((0, rcy - 3, 5, rcy + 5), fill=cop_m)
        dr.line((0, rcy - 3, 5, rcy - 3), fill=cop_h)
        dr.rectangle((w - 6, rcy - 3, w - 1, rcy + 5), fill=cop_m)
        dr.line((w - 6, rcy - 3, w - 1, rcy - 3), fill=cop_h)
        # Extra shell tips visible on right box
        for si in range(min(lvl, 3)):
            dr.point((w - 5 + si * 2, rcy - 2), fill=mol_h)
        # Brass bolts around wide deck
        for ang in (0, 60, 120, 180, 240, 300):
            rrx = int(round(rcx + math.cos(math.radians(ang)) * (rx + 1)))
            rry = int(round(rcy + math.sin(math.radians(ang)) * (ry + 1)))
            if 0 <= rrx < w and 0 <= rry < h:
                dr.point((rrx, rry), fill=mol_h)
        im = polish_entity(im, rim_strength=0.14, bounce_strength=0.18)
        return im, [float(rcx), float(rcy)]

    def make_mortar_weapon_strip(lvl: int) -> tuple[Image.Image, int, int]:
        # FAT, SHORT, WIDE-MOUTHED siege mortar bell tube w/ side trunnion gears & glowing molten bore (facing UP = -90 deg!)
        S = 38
        cx = cy = S // 2
        frames = []
        n_frames = 6
        for fi in range(n_frames):
            im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
            dr = ImageDraw.Draw(im)
            recoil = 3 if fi == 1 else (2 if fi == 2 else (1 if fi == 3 else 0))
            # Heavy side trunnion gear wheels (wide chunky artillery silhouette!)
            gw = 9 + (1 if lvl == 3 else 0)
            dr.rectangle((cx - gw, cy - 3 + recoil, cx - 5, cy + 5 + recoil), fill=cop_d)
            dr.rectangle((cx + 5, cy - 3 + recoil, cx + gw, cy + 5 + recoil), fill=cop_d)
            dr.line((cx - gw, cy - 2 + recoil, cx - gw, cy + 4 + recoil), fill=cop_h)
            dr.line((cx + gw, cy - 2 + recoil, cx + gw, cy + 4 + recoil), fill=cop_h)
            # Round heavy armored breech dome at rear
            br_r = 7 + (1 if lvl >= 2 else 0)
            dr.ellipse(
                (cx - br_r, cy - 5 + recoil, cx + br_r, cy + 8 + recoil),
                fill=cast_m,
                outline=cast_h,
            )
            dr.ellipse((cx - 4, cy + 1 + recoil, cx + 4, cy + 6 + recoil), fill=mol_d)
            dr.point((cx, cy + 3 + recoil), fill=mol_h)
            # THICK, WIDE flared siege mortar barrel projecting clearly past the heavy cauldron!
            hw = 6 + (1 if lvl >= 2 else 0)
            mw = hw + 3  # dramatic wide bell mouth!
            top_y = cy - (13 + (1 if lvl == 3 else 0)) + recoil
            # Barrel cylinder
            dr.polygon(
                [
                    (cx - mw, top_y),
                    (cx + mw, top_y),
                    (cx + hw, top_y + 3),
                    (cx + hw + 1, cy + 2 + recoil),
                    (cx - hw - 1, cy + 2 + recoil),
                    (cx - hw, top_y + 3),
                ],
                fill=cast_m,
            )
            dr.line((cx - mw + 1, top_y + 1, cx - hw + 1, cy + 1 + recoil), fill=cast_h)
            # Heavy copper reinforcing bands wrapping the fat barrel
            dr.rectangle((cx - hw - 1, top_y + 4, cx + hw + 1, top_y + 6), fill=cop_m)
            dr.line((cx - hw - 1, top_y + 4, cx + hw + 1, top_y + 4), fill=cop_h)
            # Wide flared copper mouth collar
            dr.rectangle((cx - mw, top_y, cx + mw, top_y + 2), fill=cop_h)
            # Dark wide-open bore with GLOWING MOLTEN interior!
            dr.ellipse((cx - mw + 2, top_y - 2, cx + mw - 2, top_y + 3), fill=cast_d, outline=mol_m)
            bore_col = mol_l if fi in (1, 2) else (mol_h if fi == 0 else mol_m)
            dr.ellipse((cx - hw + 2, top_y - 1, cx + hw - 2, top_y + 2), fill=bore_col)
            # L3 twin armored cheek blast shields
            if lvl == 3:
                dr.rectangle((cx - gw - 1, top_y + 3, cx - gw + 1, cy + 4 + recoil), fill=cast_h)
                dr.rectangle((cx + gw - 1, top_y + 3, cx + gw + 1, cy + 4 + recoil), fill=cast_h)
            # Massive molten orange-gold mortar blast puff on fire frames!
            if fi == 1:
                dr.ellipse((cx - 8, max(0, top_y - 10), cx + 8, top_y + 1), fill=mol_m)
                dr.ellipse((cx - 5, max(0, top_y - 8), cx + 5, top_y), fill=mol_h)
                dr.ellipse((cx - 3, max(0, top_y - 6), cx + 3, top_y - 1), fill=mol_l)
            elif fi == 2:
                dr.ellipse((cx - 6, max(0, top_y - 7), cx + 6, top_y + 1), fill=mol_d)
                dr.ellipse((cx - 4, max(0, top_y - 6), cx + 4, top_y), fill=mol_m)
            im = polish_entity(im, rim_strength=0.14, bounce_strength=0.18)
            frames.append(im)
        strip = Image.new("RGBA", (S * n_frames, S), (0, 0, 0, 0))
        for fi, fr in enumerate(frames):
            strip.paste(fr, (fi * S, 0))
        return strip, S, n_frames

    # Keep Foozle projectiles (crisp, theme-locked!)
    foozle_projs = {
        "tower_0": [
            ("Tower 06 - Level 01 - Projectile.png", "mg"),
            ("Tower 06 - Level 02 - Projectile.png", "mg"),
            ("Tower 06 - Level 03 - Projectile.png", "mg"),
        ],
        "tower_1": [
            ("Tower 01 - Level 01 - Projectile.png", "sniper"),
            ("Tower 01 - Level 02 - Projectile.png", "sniper"),
            ("Tower 01 - Level 03 - Projectile.png", "sniper"),
        ],
    }

    builders = {
        "tower_0": (
            "MG Repeater",
            "Custom+Foozle Tower 06",
            make_mg_base,
            make_mg_weapon_strip,
            16,
        ),
        "tower_1": (
            "Rail Sniper",
            "Custom+Foozle Tower 01",
            make_sniper_base,
            make_sniper_weapon_strip,
            12,
        ),
        "tower_2": (
            "Forge Mortar",
            "Custom+Foozle Tower 07",
            make_mortar_base,
            make_mortar_weapon_strip,
            12,
        ),
    }

    manifest: dict[str, Any] = {}
    for tid, (label, src_note, base_fn, weap_fn, wfps) in builders.items():
        levels_meta: dict[str, Any] = {}
        projs: list[str] = []
        for li in range(3):
            lvl = li + 1
            lk = f"lvl{lvl}"
            b_im, mount = base_fn(lvl)
            b_path = td / f"{tid}_base_{lk}.png"
            save_png(b_im, b_path)

            w_strip, S, nf = weap_fn(lvl)
            w_path = td / f"{tid}_weapon_{lk}.png"
            save_png(w_strip, w_path)

            levels_meta[lk] = {
                "base": f"towers/{b_path.name}",
                "base_size": [b_im.width, b_im.height],
                "base_mount": mount,
                "anchor_foot": [b_im.width // 2, b_im.height - 2],
                "weapon": f"towers/{w_path.name}",
                "weapon_frame_size": [S, S],
                "weapon_frames": nf,
                "weapon_pivot": [S // 2, S // 2],
                "weapon_fps": wfps,
                "base_angle_deg": -90,
            }

        if tid == "tower_2":
            pim = Image.open(find_foozle_file(raw, "Tower 07 - Level X - Projectile.png")).convert(
                "RGBA"
            )
            pf = crisp_downsample_2x(pim.crop((64, 0, 96, 32)))
            pf = tint_tower_accent(pf, "mortar")
            pf = polish_entity(pf, rim_strength=0.10, bounce_strength=0.10)
            p_path = td / "tower_2_proj.png"
            save_png(pf, p_path)
            projs.append(f"towers/{p_path.name}")
            for lk in levels_meta:
                levels_meta[lk]["projectile"] = projs[0]
        else:
            for li, (pfn, mode) in enumerate(foozle_projs[tid]):
                pim = Image.open(find_foozle_file(raw, pfn)).convert("RGBA")
                p_ds = crisp_downsample_2x(pim)
                p_ds = tint_tower_accent(p_ds, mode)
                p_ds = polish_entity(p_ds, rim_strength=0.08, bounce_strength=0.08)
                p_path = td / f"{tid}_proj_lvl{li + 1}.png"
                save_png(p_ds, p_path)
                projs.append(f"towers/{p_path.name}")
                levels_meta[f"lvl{li + 1}"]["projectile"] = projs[-1]

        manifest[tid] = {
            "label": label,
            "source_foozle": src_note,
            "base_angle_deg": -90,
            "levels": levels_meta,
            "projectiles": projs,
        }

    # --- tower_3: LOW, FLAT, WIDE spiked iron-stone barricade barrier (zero tower silhouette!) ---
    bar = Image.new("RGBA", (34, 24), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bar)
    # Contact shadow
    bd.rectangle((1, 19, 32, 23), fill=(12, 10, 18, 120))
    # Jagged spiked iron cheval-de-frise teeth across low top ridge!
    for sx in (3, 10, 17, 24, 30):
        bd.polygon([(sx - 2, 10), (sx, 2), (sx + 2, 10)], fill=iron_h)
        bd.line((sx - 2, 10, sx, 2), fill=iron_l)
    # Low wide horizontal ash-stone & armored steel glacis block (y=9..20)
    bd.polygon([(2, 9), (31, 9), (33, 20), (0, 20)], fill=iron_d)
    bd.polygon([(3, 10), (30, 10), (31, 18), (2, 18)], fill=iron_m)
    bd.line((3, 10, 30, 10), fill=iron_l)
    # Diagonal amber-black hazard caution chevron band across center!
    for x in range(4, 28, 6):
        bd.polygon([(x, 12), (x + 2, 12), (x + 4, 16), (x + 2, 16)], fill=brass_h)
        bd.line((x, 12, x + 2, 12), fill=mol_m)
    # Heavy riveted X-strap iron endcaps
    for px in (2, 28):
        bd.rectangle((px, 9, px + 3, 19), fill=iron_d)
        bd.point((px + 1, 11), fill=brass_h)
        bd.point((px + 1, 17), fill=brass_h)
    bar = polish_entity(bar, rim_strength=0.14, bounce_strength=0.14)
    save_png(bar, td / "tower_3_barricade.png")

    manifest["tower_3"] = {
        "label": "Barricade Wall",
        "path": "towers/tower_3_barricade.png",
        "size": [bar.width, bar.height],
        "anchor_foot": [bar.width // 2, bar.height - 2],
    }
    return manifest


# ==============================================================================
# 3. ENEMIES (0x72 DungeonTilesetII v1.7, exact 2× NEAREST + semantic polish)
# ==============================================================================


def recolor_enemy(im: Image.Image, kind: str) -> Image.Image:
    arr = np.array(im.convert("RGBA"))
    a = arr[..., 3]
    rgb = arr[..., :3].astype(np.float32)
    h, s, v = rgb_to_hsv_np(arr[..., :3])
    vis = a >= 128

    # Identify eyes/teeth/bones: very high value, low saturation
    ivory = vis & (v > 0.72) & (s < 0.30)

    if kind == "enemy_0":
        # Goblin scout -> nimble warm scarlet/orange (#ff6b4a / #c93b2b)
        body = vis & (~ivory) & (v > 0.14)
        ramp = ramp_array(["#59191c", "#9e2724", "#c93b2b", "#ff6b4a", "#ffa06e"])
        rgb[body] = lerp_ramp(np.clip(v[body] * 1.15, 0, 1), ramp)
        rgb[ivory] = np.array([247, 236, 212], dtype=np.float32)

    elif kind == "enemy_1":
        # Masked orc -> heavy iron-crimson plate (#e04856 / #8f2535) + dark forged brass belt + weathered bone-iron mask!
        skull_mask = vis & (v > 0.68) & (s < 0.32)
        green_skin = vis & (h >= 70) & (h <= 170) & (s > 0.18)
        armor_warm = vis & ((h < 50) | (h > 320)) & (s > 0.18) & (v > 0.14)
        other = vis & (~skull_mask) & (~green_skin) & (~armor_warm) & (v > 0.14)
        iron_crimson = ramp_array(["#30141c", "#5e1a28", "#8f2535", "#cf3e4d", "#e8636d"])
        brass_plate = ramp_array(["#2e1e1c", "#592e2e", "#8f4238", "#c97a42"])
        rgb[green_skin] = lerp_ramp(np.clip(v[green_skin] * 1.12, 0, 1), iron_crimson)
        rgb[armor_warm] = lerp_ramp(np.clip(v[armor_warm] * 1.02, 0, 1), brass_plate)
        rgb[other] = rgb[other] * np.array([0.78, 0.64, 0.72])
        # Deepen pale cream mask slightly into weathered bone-iron so it sits solidly on mid-bright slate!
        mv = np.clip((v[skull_mask] - 0.68) / 0.32, 0.0, 1.0)
        mask_ramp = ramp_array(["#b39e8c", "#c9b6a3", "#dfd0be"])
        rgb[skull_mask] = lerp_ramp(mv, mask_ramp)

    elif kind == "enemy_2":
        # Necromancer -> spectral arcane violet (#b49bff / #7c52d9) + glowing white-cyan eyes!
        eyes = vis & (v > 0.78) & (s < 0.25)
        cloak = vis & (~eyes) & (v > 0.13)
        violet = ramp_array(["#23143d", "#4a2f8f", "#7c52d9", "#b49bff", "#dfd4ff"])
        rgb[cloak] = lerp_ramp(np.clip(v[cloak] * 1.25 - 0.06, 0, 1), violet)
        rgb[eyes] = np.array([224, 252, 255], dtype=np.float32)

    elif kind == "enemy_boss":
        # Big demon -> obsidian-crimson armor + glowing molten cracks & fierce lit maw!
        teeth = vis & (v > 0.72) & (s < 0.30)
        red_skin = vis & ((h <= 32) | (h >= 335)) & (s > 0.28)
        dark_body = vis & (~teeth) & (~red_skin) & (v > 0.04)
        demon_ramp = ramp_array(["#381622", "#691c2a", "#a62432", "#e64a32", "#ff963c", "#ffd97d"])
        rgb[red_skin] = lerp_ramp(np.clip(v[red_skin] * 1.18 - 0.06, 0, 1), demon_ramp)
        # Lift hollow dark mouth/chest cavities slightly into glowing dark magma-crimson
        rgb[dark_body] = lerp_ramp(np.clip(0.16 + v[dark_body] * 0.85, 0.14, 0.56), demon_ramp)
        rgb[teeth] = np.array([255, 238, 200], dtype=np.float32)

    out = np.dstack([np.clip(np.round(rgb), 0, 255).astype(np.uint8), a])
    return Image.fromarray(out, "RGBA")


def build_enemies(raw: Path, out: Path) -> dict[str, Any]:
    ed = out / "enemies"
    ed.mkdir(parents=True, exist_ok=True)
    f072 = raw / "0x72" / "frames"

    def load_2x(
        name: str, kind: str, target_size: tuple[int, int], foot_pad: int = 2
    ) -> Image.Image:
        im = Image.open(f072 / name).convert("RGBA")
        # Exact 2x integer pixel upscale!
        up = im.resize((im.width * 2, im.height * 2), Image.NEAREST)
        up = recolor_enemy(up, kind)
        up = polish_entity(up, rim_strength=0.18, bounce_strength=0.18, pad_outline=True)
        # Foot-align onto fixed target canvas
        arr = np.array(up)
        ys, xs = np.where(arr[..., 3] >= 128)
        if len(xs) == 0:
            return Image.new("RGBA", target_size, (0, 0, 0, 0))
        crop = up.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
        canvas = Image.new("RGBA", target_size, (0, 0, 0, 0))
        px = (target_size[0] - crop.width) // 2
        py = target_size[1] - crop.height - foot_pad
        canvas.alpha_composite(crop, (px, max(0, py)))
        return add_drop_shadow(canvas, dy=1, alpha=95)

    meta: dict[str, Any] = {}

    # enemy_0: goblin -> 32×32
    e0_idle = [load_2x(f"goblin_idle_anim_f{i}.png", "enemy_0", (32, 32)) for i in range(4)]
    e0_run = [load_2x(f"goblin_run_anim_f{i}.png", "enemy_0", (32, 32)) for i in range(4)]
    for i, im in enumerate(e0_idle):
        save_png(im, ed / f"enemy_0_idle_{i}.png")
    for i, im in enumerate(e0_run):
        save_png(im, ed / f"enemy_0_run_{i}.png")
    save_png(make_hit_frame(e0_idle[0]), ed / "enemy_0_hit_0.png")
    meta["enemy_0"] = {
        "label": "Goblin Scout",
        "source": "0x72/goblin",
        "size": [32, 32],
        "anchor_foot": [16, 30],
        "idle": [f"enemies/enemy_0_idle_{i}.png" for i in range(4)],
        "run": [f"enemies/enemy_0_run_{i}.png" for i in range(4)],
        "hit": "enemies/enemy_0_hit_0.png",
    }

    # enemy_1: masked_orc -> 32×46 (chunkiest readable armored silhouette w/ skull mask!)
    e1_idle = [load_2x(f"masked_orc_idle_anim_f{i}.png", "enemy_1", (32, 46)) for i in range(4)]
    e1_run = [load_2x(f"masked_orc_run_anim_f{i}.png", "enemy_1", (32, 46)) for i in range(4)]
    for i, im in enumerate(e1_idle):
        save_png(im, ed / f"enemy_1_idle_{i}.png")
    for i, im in enumerate(e1_run):
        save_png(im, ed / f"enemy_1_run_{i}.png")
    save_png(make_hit_frame(e1_idle[0]), ed / "enemy_1_hit_0.png")
    meta["enemy_1"] = {
        "label": "Masked Orc Armored",
        "source": "0x72/masked_orc",
        "size": [32, 46],
        "anchor_foot": [16, 44],
        "idle": [f"enemies/enemy_1_idle_{i}.png" for i in range(4)],
        "run": [f"enemies/enemy_1_run_{i}.png" for i in range(4)],
        "hit": "enemies/enemy_1_hit_0.png",
    }

    # enemy_2: necromancer -> 32×46
    e2_idle = [load_2x(f"necromancer_anim_f{i}.png", "enemy_2", (32, 46)) for i in range(4)]
    for i, im in enumerate(e2_idle):
        save_png(im, ed / f"enemy_2_idle_{i}.png")
    save_png(make_hit_frame(e2_idle[0]), ed / "enemy_2_hit_0.png")
    meta["enemy_2"] = {
        "label": "Necromancer Shadow",
        "source": "0x72/necromancer",
        "size": [32, 46],
        "anchor_foot": [16, 44],
        "float_amp_px": 2,
        "idle": [f"enemies/enemy_2_idle_{i}.png" for i in range(4)],
        "hit": "enemies/enemy_2_hit_0.png",
    }

    # enemy_boss: big_demon -> exact 2x trimmed 56×72 (razor sharp zero pixel distortion!)
    eb_idle = [load_2x(f"big_demon_idle_anim_f{i}.png", "enemy_boss", (56, 72)) for i in range(4)]
    eb_run = [load_2x(f"big_demon_run_anim_f{i}.png", "enemy_boss", (56, 72)) for i in range(4)]
    for i, im in enumerate(eb_idle):
        save_png(im, ed / f"enemy_boss_idle_{i}.png")
    for i, im in enumerate(eb_run):
        save_png(im, ed / f"enemy_boss_run_{i}.png")
    meta["enemy_boss"] = {
        "label": "Ember Demon Boss (cosmetic wave-end flagship)",
        "source": "0x72/big_demon",
        "size": [56, 72],
        "anchor_foot": [28, 70],
        "idle": [f"enemies/enemy_boss_idle_{i}.png" for i in range(4)],
        "run": [f"enemies/enemy_boss_run_{i}.png" for i in range(4)],
    }

    return meta


# ==============================================================================
# 4. LANDMARKS (HoangLong256/pixel-buildings + crawl makhleb_flame)
# ==============================================================================


def remap_landmark_to_emberhold(im: Image.Image, keep_roof_frost: bool = False) -> Image.Image:
    """Remap winter/summer pixel-building to ash-slate foundry stone + glowing amber hearthlight."""
    arr = np.array(im.convert("RGBA"))
    a = arr[..., 3]
    rgb = arr[..., :3].astype(np.float32)
    h, s, v = rgb_to_hsv_np(arr[..., :3])
    vis = a >= 128

    # Preserve warm ember / molten gold / fire / lantern pixels!
    warm_glow = vis & (
        ((h >= 16) & (h <= 56) & (s > 0.42) & (v > 0.55))  # golden windows / molten crucible
        | ((h <= 20) & (s > 0.55) & (v > 0.48))  # crimson banners / fire tips
    )

    # Green foliage/grass base disk -> dark cold ash-slate stone plinth!
    green_mask = vis & (h >= 62) & (h <= 168) & (s > 0.16)
    ash_ramp = ramp_array(["#1f2430", "#2b3242", "#3b4356", "#4e586e", "#636e86"])
    rgb[green_mask] = lerp_ramp(np.clip(v[green_mask] * 0.92, 0.0, 0.95), ash_ramp)

    # Bright white/cool-blue snow -> dark cold ash-slate (optionally keep subtle frost tint on upper half)
    yy = np.indices((arr.shape[0], arr.shape[1]))[0]
    snow_mask = (
        vis & (~warm_glow) & (v > 0.72) & ((s < 0.24) | ((h >= 180) & (h <= 255) & (s < 0.35)))
    )
    if keep_roof_frost:
        lower = snow_mask & (yy > arr.shape[0] * 0.62)
        upper = snow_mask & (~lower)
        rgb[lower] = lerp_ramp(np.clip((v[lower] - 0.55) * 1.4, 0.15, 0.85), ash_ramp)
        frost_ramp = ramp_array(["#444e63", "#5c6882", "#7986a3", "#9aa8c4"])
        rgb[upper] = lerp_ramp(np.clip((v[upper] - 0.65) * 2.0, 0.2, 0.95), frost_ramp)
    else:
        rgb[snow_mask] = lerp_ramp(np.clip((v[snow_mask] - 0.58) * 1.45, 0.15, 0.82), ash_ramp)

    # Cool down beige/warm sandstone walls slightly so buildings fit 昼灰余烬 ash-slate
    stone_mask = vis & (~warm_glow) & (~green_mask) & (~snow_mask) & (v > 0.16)
    # Blend stone 45% toward cool slate luminance
    lum = luminance(rgb[stone_mask]) / 255.0
    cool_stone = lerp_ramp(
        np.clip(lum * 0.98, 0.0, 1.0),
        ramp_array(["#181c26", "#2a303f", "#3e4659", "#58627a", "#768098"]),
    )
    # Retain subtle warm undertone on terracotta/wood so buildings still feel alive
    rgb[stone_mask] = rgb[stone_mask] * 0.44 + cool_stone * 0.56

    # Boost glowing amber windows & furnace cores slightly
    rgb[warm_glow, 0] = np.clip(rgb[warm_glow, 0] * 1.12 + 12, 0, 255)
    rgb[warm_glow, 1] = np.clip(rgb[warm_glow, 1] * 1.04 + 6, 0, 255)
    rgb[warm_glow, 2] = np.clip(rgb[warm_glow, 2] * 0.78, 0, 255)

    out = np.dstack([np.clip(np.round(rgb), 0, 255).astype(np.uint8), a])
    return Image.fromarray(out, "RGBA")


def build_landmarks(raw: Path, out: Path) -> dict[str, Any]:
    ld = out / "landmarks"
    ld.mkdir(parents=True, exist_ok=True)
    broot = raw / "pixel-buildings" / "buildings"

    picks = [
        ("core_keep", "19-14-foundry-cupola", "summer", False),
        ("gate_tower", "08-18-town-gate", "winter", True),
        ("title_bastion_a", "17-11-spire-castle", "winter", True),
        ("title_bastion_b", "17-08-beacon-tower", "summer", False),
    ]
    meta: dict[str, Any] = {}
    for out_name, folder, season, frost in picks:
        jp = broot / folder / f"{season}.json"
        pp = broot / folder / f"{season}.png"
        m = json.load(open(jp))
        sa = m["angles"]["s"]
        sheet = Image.open(pp).convert("RGBA")
        crop = sheet.crop((sa["x"], sa["y"], sa["x"] + sa["w"], sa["y"] + sa["h"]))
        remapped = remap_landmark_to_emberhold(crop, keep_roof_frost=frost)
        # Trim transparent border neatly, recording relative anchor
        arr = np.array(remapped)
        ys, xs = np.where(arr[..., 3] > 0)
        x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        trimmed = remapped.crop((x0, y0, x1, y1))
        anc = [int(m["anchor"][0] - x0), int(m["anchor"][1] - y0)]
        save_png(trimmed, ld / f"{out_name}.png")
        meta[out_name] = {
            "path": f"landmarks/{out_name}.png",
            "source": f"pixel-buildings/{folder} ({season}, s-angle)",
            "size": [trimmed.width, trimmed.height],
            "anchor": anc,
        }

    # core_flame_0..3 (crisp molten flame from crawl/altars/makhleb_flame1..2, glowing core!)
    fl1 = Image.open(raw / "crawl" / "altars" / "makhleb_flame1.png").convert("RGBA")
    fl2 = Image.open(raw / "crawl" / "altars" / "makhleb_flame2.png").convert("RGBA")

    def clean_core_flame(src: Image.Image, flip: bool, pulse: float) -> Image.Image:
        if flip:
            src = src.transpose(Image.FLIP_LEFT_RIGHT)
        arr = np.array(src)
        h_a, s_a, v_a = rgb_to_hsv_np(arr[..., :3])
        yy = np.indices((32, 32))[0]
        warm = ((h_a <= 68) | (h_a >= 332)) & (s_a > 0.22)
        white_hot = (v_a > 0.86) & (s_a <= 0.26)
        dark_rim = (v_a < 0.25) & (s_a < 0.35)
        grey_stone = (s_a < 0.16) & (v_a <= 0.86)
        cand = (arr[..., 3] > 64) & (yy <= 19) & (warm | white_hot) & (~dark_rim) & (~grey_stone)
        keep = np.zeros_like(cand)
        seeds = list(zip(*np.where(cand & (yy >= 8) & (yy <= 18))))
        stack = list(seeds)
        for sy, sx in seeds:
            keep[sy, sx] = True
        while stack:
            cy, cx = stack.pop()
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if 0 <= ny < 20 and 0 <= nx < 32 and cand[ny, nx] and not keep[ny, nx]:
                    keep[ny, nx] = True
                    stack.append((ny, nx))
        out_arr = np.zeros_like(arr)
        out_arr[keep] = arr[keep]
        kp = np.pad(keep.astype(np.uint8), 1, mode="constant", constant_values=0)
        dil = (
            (kp[0:32, 1:33] == 1)
            | (kp[2:34, 1:33] == 1)
            | (kp[1:33, 0:32] == 1)
            | (kp[1:33, 2:34] == 1)
        )
        out_arr[dil & (~keep) & (yy <= 20)] = [0xC9, 0x3E, 0x1A, 255]
        im = Image.fromarray(out_arr, "RGBA")
        ys, xs = np.where(out_arr[..., 3] > 0)
        if len(xs) == 0:
            return im
        c = im.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
        nw = max(8, min(28, int(round(c.width * pulse))))
        nh = max(12, min(28, int(round(c.height * pulse))))
        c = c.resize((nw, nh), Image.NEAREST)
        canvas = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
        canvas.alpha_composite(c, ((32 - nw) // 2, 30 - nh))
        return canvas

    cf_frames = [
        clean_core_flame(fl1, False, 1.35),
        clean_core_flame(fl2, False, 1.42),
        clean_core_flame(fl1, True, 1.38),
        clean_core_flame(fl2, True, 1.30),
    ]
    for i, cf in enumerate(cf_frames):
        save_png(cf, ld / f"core_flame_{i}.png")
    meta["core_flame"] = {
        "frames": [f"landmarks/core_flame_{i}.png" for i in range(4)],
        "size": [32, 32],
        "fps": 10,
    }
    return meta


# ==============================================================================
# 5. VFX via spritefx (custom Emberhold palette specs, compact strips!)
# ==============================================================================


def sample_strip(
    strip_path: Path,
    frame_w: int,
    frame_h: int,
    indices: list[int],
    out_path: Path,
    max_dim: int | None = None,
) -> tuple[int, int, int]:
    im = Image.open(strip_path).convert("RGBA")
    selected = []
    for idx in indices:
        fr = im.crop((idx * frame_w, 0, (idx + 1) * frame_w, frame_h))
        if max_dim and max(frame_w, frame_h) > max_dim:
            sc = max_dim / max(frame_w, frame_h)
            nw = max(8, int(round(frame_w * sc)))
            nh = max(8, int(round(frame_h * sc)))
            fr = fr.resize((nw, nh), Image.NEAREST)
        selected.append(fr)
    fw, fh = selected[0].size
    out_strip = Image.new("RGBA", (fw * len(selected), fh), (0, 0, 0, 0))
    for i, fr in enumerate(selected):
        out_strip.paste(fr, (i * fw, 0))
    save_png(out_strip, out_path)
    return fw, fh, len(selected)


def run_spritefx_spec(
    spritefx_dir: Path, spec: dict[str, Any], work_dir: Path
) -> tuple[Path, dict[str, Any]]:
    spec_path = work_dir / f"{spec['name']}.json"
    spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    out_root = work_dir / "out"
    res = subprocess.run(
        [sys.executable, "-m", "fx", "build", str(spec_path), "--out", str(out_root)],
        cwd=str(spritefx_dir),
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        print(
            f"  [spritefx] {spec['name']} build warning (rc={res.returncode}): {res.stdout.strip()} {res.stderr.strip()}"
        )
        # Fallback: spritefx render still writes sheets only on build; if audit fault, use render + compose check
        res_r = subprocess.run(
            [sys.executable, "-m", "fx", "render", str(spec_path), "--out", str(out_root)],
            cwd=str(spritefx_dir),
            capture_output=True,
            text=True,
        )
        if res_r.returncode != 0:
            raise RuntimeError(f"spritefx failed on {spec['name']}: {res_r.stdout}\n{res_r.stderr}")
    sheet_png = out_root / spec["name"] / "sheets" / f"{spec['name']}.png"
    sheet_json = out_root / spec["name"] / "sheets" / f"{spec['name']}.json"
    if not sheet_png.exists():
        # Assemble manually from frames dir if build stopped at audit
        frames_dir = out_root / spec["name"] / "frames"
        fpaths = sorted(frames_dir.glob("*.png"))
        if not fpaths:
            raise RuntimeError(f"spritefx produced no frames for {spec['name']}")
        ims = [Image.open(fp).convert("RGBA") for fp in fpaths]
        fw, fh = ims[0].size
        st = Image.new("RGBA", (fw * len(ims), fh), (0, 0, 0, 0))
        for i, im in enumerate(ims):
            st.paste(im, (i * fw, 0))
        sheet_png.parent.mkdir(parents=True, exist_ok=True)
        st.save(sheet_png)
        meta = {
            "frame_size": [fw, fh],
            "frames": [{"x": i * fw, "y": 0, "w": fw, "h": fh} for i in range(len(ims))],
            "fps": spec.get("fps", 30),
            "loop": bool(spec.get("loop", False)),
        }
        sheet_json.write_text(json.dumps(meta))
    else:
        meta = json.loads(sheet_json.read_text(encoding="utf-8"))
    print(
        f"  [spritefx] {spec['name']}: {len(meta['frames'])} raw frames @ {meta['frame_size']} (rc={res.returncode})"
    )
    return sheet_png, meta


def build_vfx(raw: Path, out: Path, work_dir: Path) -> dict[str, Any]:
    vd = out / "vfx"
    vd.mkdir(parents=True, exist_ok=True)
    sfx_dir = raw / "spritefx"
    ex_dir = sfx_dir / "examples"
    sfx_work = work_dir / "sfx_build"
    sfx_work.mkdir(parents=True, exist_ok=True)

    # Custom Emberhold palette-locked specs derived from verified spritefx examples
    def load_ex(name: str) -> dict[str, Any]:
        return json.loads((ex_dir / f"{name}.json").read_text(encoding="utf-8"))

    # 1. explosion (gold -> amber -> ember -> ash-slate soot; bright core >=0.15 L above rim!)
    exp_spec = load_ex("explosion")
    exp_spec["name"] = "eh_explosion"
    exp_spec["ramps"] = {
        "blast": {"colors": ["#9e2820", "#db6220", "#ff9d32", "#ffe666", "#ffffff"]},
        "soot": {"colors": ["#1c1e29", "#34394a", "#525a6e", "#8790a6"]},
    }

    # 2. hit_spark (crisp amber-gold impact, darker rim passes readability on mid & dark!)
    spark_spec = load_ex("hit_spark")
    spark_spec["name"] = "eh_hit_spark"
    spark_spec["ramps"] = {
        "spark": {"colors": ["#3d0c16", "#b83c18", "#ff9d2e", "#ffeb70", "#ffffff"]},
    }

    # 3. portal_ember (orange-red looping portal)
    pe_spec = load_ex("portal")
    pe_spec["name"] = "eh_portal_ember"
    pe_spec["ramps"] = {
        "void": {"colors": ["#210e14", "#541a1d", "#9e2b21", "#e65e26", "#ffb048", "#fff6d6"]},
        "rim": {"colors": ["#a63221", "#e66a2e", "#ffc470", "#ffffff"]},
        "teal": {"colors": ["#9e2e1d", "#e66428", "#ffbb5c", "#fff4cc"]},
    }

    # 4. portal_shadow (arcane violet shadow-raid looping portal)
    ps_spec = load_ex("portal")
    ps_spec["name"] = "eh_portal_shadow"
    ps_spec["ramps"] = {
        "void": {"colors": ["#160c2e", "#311b6e", "#5b36b8", "#8f66eb", "#6ed6ff", "#ecfbff"]},
        "rim": {"colors": ["#5a38b0", "#9570f0", "#cfbfff", "#ffffff"]},
        "teal": {"colors": ["#2b78a8", "#6ed6ff", "#b8eeff", "#ffffff"]},
    }

    # 5. lightning_arc (electric-blue sniper/EMP flash; crisp deep-navy rim passes all audits!)
    ln_spec = load_ex("lightning_strike")
    ln_spec["name"] = "eh_lightning_arc"
    ln_spec["ramps"] = {
        "bolt": {"colors": ["#0e1836", "#265ea8", "#6ed6ff", "#c4f2ff", "#ffffff"]},
        "scorch": {"colors": ["#141a2b", "#212b45", "#344975", "#5876b0"]},
    }

    # 6. demon_burst (big crimson-molten kill/breach shock)
    db_spec = load_ex("demon_burst")
    db_spec["name"] = "eh_demon_burst"
    db_spec["ramps"] = {
        "hellfire": {"colors": ["#450f19", "#9e1f2d", "#e04028", "#ffa44d", "#ffffff"]},
        "soot": {"colors": ["#16121d", "#2c1d2e", "#4d2c40", "#734252"]},
    }

    # 7. smoke_puff (cold ash-slate dust/recoil puff)
    sm_spec = load_ex("smoke_puff")
    sm_spec["name"] = "eh_smoke_puff"
    sm_spec["ramps"] = {
        "dust": {"colors": ["#2b3140", "#444d61", "#6d778e", "#a4aec4"]},
    }

    # Build & compactly sample each strip using phase-aware keyframe picks!
    jobs = [
        ("explosion", exp_spec, False, 16, 64, [1, 2, 3, 4, 6, 8, 11, 15, 21, 29]),
        ("hit_spark", spark_spec, False, 24, 36, [0, 1, 2, 3, 4, 5, 7, 9]),
        ("portal_ember", pe_spec, True, 12, 48, "portal_swirl"),
        ("portal_shadow", ps_spec, True, 12, 48, "portal_swirl"),
        ("lightning_arc", ln_spec, False, 18, 64, [1, 2, 3, 4, 5, 6, 8, 10, 14, 20]),
        ("demon_burst", db_spec, False, 14, 64, [0, 1, 2, 3, 4, 5, 7, 10, 15, 22]),
        ("smoke_puff", sm_spec, False, 14, 40, [0, 1, 2, 4, 7, 11, 16, 22]),
    ]

    meta: dict[str, Any] = {}
    for out_name, spec, is_loop, out_fps, max_dim, strategy in jobs:
        png_path, s_meta = run_spritefx_spec(sfx_dir, spec, sfx_work)
        n = len(s_meta["frames"])
        fw_raw, fh_raw = s_meta["frame_size"]
        if isinstance(strategy, list):
            indices = [i for i in strategy if 0 <= i < n]
        elif strategy == "portal_swirl":
            rjson = sfx_work / "out" / spec["name"] / "render.json"
            swirl_idx = []
            if rjson.exists():
                rj = json.loads(rjson.read_text(encoding="utf-8"))
                swirl_idx = [f["index"] for f in rj["frames"] if f.get("phase") == "swirl"]
            if len(swirl_idx) >= 8:
                step = max(1, len(swirl_idx) // 10)
                indices = swirl_idx[::step][:10]
            else:
                indices = list(range(max(0, n // 4), min(n, (3 * n) // 4)))[:10]
        else:
            indices = list(range(min(n, 8)))

        dest = vd / f"{out_name}.png"
        fw, fh, count = sample_strip(png_path, fw_raw, fh_raw, indices, dest, max_dim=max_dim)
        meta[out_name] = {
            "path": f"vfx/{out_name}.png",
            "frame_size": [fw, fh],
            "frames": count,
            "fps": out_fps,
            "loop": is_loop,
            "anchor": [fw // 2, fh - 1] if spec.get("anchor") == "bottom" else [fw // 2, fh // 2],
        }
    return meta


# ==============================================================================
# 6. UI 9-SLICE BORDERS (Kenney CC0) + 24×24 SVG ICONS (pixelarticons MIT)
# ==============================================================================


def tint_kenney_9slice(
    src_path: Path,
    fill_rgb: tuple[int, int, int],
    rim_rgb: tuple[int, int, int],
    hi_rgb: tuple[int, int, int],
    shadow_rgb: tuple[int, int, int] = UI_COLORS["iron_shadow"],
    fill_alpha: int = 238,
) -> Image.Image:
    """Turn white Kenney 48x48 Fantasy UI Border panel into beveled iron/brass/gold 9-slice."""
    im = Image.open(src_path).convert("RGBA")
    arr = np.array(im)
    a = arr[..., 3]
    lum = luminance(arr[..., :3].astype(np.float32))
    out = np.zeros_like(arr)
    h, w = a.shape
    # Kenney panels are pure white center + thick white border bevels with alpha=0 outside.
    # Distinguish border edge pixels (within 6px of transparent or outer edge) vs solid fill interior!
    pad = np.pad((a > 128).astype(np.uint8), 3, mode="constant", constant_values=0)
    near_out = np.zeros((h, w), dtype=bool)
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            near_out |= pad[3 + dy : 3 + dy + h, 3 + dx : 3 + dx + w] == 0

    # Inner dark hairline separating rim from interior fill
    pad1 = np.pad((a > 128).astype(np.uint8), 1, mode="constant", constant_values=0)
    edge1 = (
        (pad1[0:h, 1 : w + 1] == 0)
        | (pad1[2 : h + 2, 1 : w + 1] == 0)
        | (pad1[1 : h + 1, 0:w] == 0)
        | (pad1[1 : h + 1, 2 : w + 2] == 0)
    )
    top_edge = (np.indices((h, w))[0] < h // 2) & near_out
    bot_edge = (np.indices((h, w))[0] >= h // 2) & near_out

    # Fill interior
    interior = (a > 128) & (~near_out)
    out[interior, :3] = fill_rgb
    out[interior, 3] = fill_alpha

    # Crisp rim band (top slightly brighter for lit bevel!)
    rim = (a > 128) & near_out
    out[rim, :3] = rim_rgb
    out[rim, 3] = 255
    # Highlight top-left edge inside rim
    hi_mask = rim & top_edge & (~edge1)
    out[hi_mask, :3] = hi_rgb
    # Outer 1px crisp dark shadow/iron border for contrast against bright ash tiles
    out[(a > 128) & edge1, :3] = shadow_rgb
    out[(a > 128) & edge1, 3] = 255
    # Slightly darker lower edge bevel
    lo_mask = rim & bot_edge & (~edge1)
    out[lo_mask, :3] = tuple(max(0, int(c * 0.78)) for c in rim_rgb)
    # Also respect original alpha-transparent gaps in decorative Kenney corners
    cut = (a > 16) & (a <= 128)
    out[cut, :3] = shadow_rgb
    out[cut, 3] = a[cut]
    # Keep solid center fill on panel-transparent-center variants if ever passed
    _ = lum
    return Image.fromarray(out, "RGBA")


def tint_kenney_solid_fill_panel(
    border_path: Path,
    fill_rgb: tuple[int, int, int],
    rim_rgb: tuple[int, int, int],
    hi_rgb: tuple[int, int, int],
    shadow_rgb: tuple[int, int, int] = UI_COLORS["iron_shadow"],
    fill_alpha: int = 238,
) -> Image.Image:
    """Combine Kenney border alpha with a solid dark-iron fill (guaranteed clean 9-slice interior!)."""
    b = Image.open(border_path).convert("RGBA")
    ba = np.array(b)[..., 3] > 128
    h, w = ba.shape
    out = np.zeros((h, w, 4), dtype=np.uint8)
    # Compute filled mask from border bounding region (preserve cut corners)
    ys, xs = np.where(ba)
    # Flood-fill exterior from image borders using simple BFS on ~ba
    ext = np.zeros((h, w), dtype=bool)
    stack = []
    for x in range(w):
        for y in (0, h - 1):
            if not ba[y, x] and not ext[y, x]:
                ext[y, x] = True
                stack.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if not ba[y, x] and not ext[y, x]:
                ext[y, x] = True
                stack.append((y, x))
    while stack:
        cy, cx = stack.pop()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not ba[ny, nx] and not ext[ny, nx]:
                ext[ny, nx] = True
                stack.append((ny, nx))
    interior = (~ext) & (~ba)
    # Subtle top-to-bottom forged metal vertical gradient inside panel
    yy = np.indices((h, w))[0].astype(np.float32) / max(1, h - 1)
    grad = (1.12 - 0.24 * yy)[..., None]
    out[interior, :3] = np.clip(
        np.round(np.array(fill_rgb, dtype=np.float32) * grad[interior]), 0, 255
    ).astype(np.uint8)
    out[interior, 3] = fill_alpha

    # Border pixels: outer 1px shadow, lit top half highlight, crisp metal rim
    pad1 = np.pad((~ext).astype(np.uint8), 1, mode="constant", constant_values=0)
    outer1 = ba & (
        (pad1[0:h, 1 : w + 1] == 0)
        | (pad1[2 : h + 2, 1 : w + 1] == 0)
        | (pad1[1 : h + 1, 0:w] == 0)
        | (pad1[1 : h + 1, 2 : w + 2] == 0)
    )
    out[ba, :3] = rim_rgb
    out[ba, 3] = 255
    top_hi = ba & (~outer1) & (yy[..., 0] < 0.35)
    bot_lo = ba & (~outer1) & (yy[..., 0] > 0.70)
    out[top_hi, :3] = hi_rgb
    out[bot_lo, :3] = tuple(max(0, int(c * 0.76)) for c in rim_rgb)
    out[outer1, :3] = shadow_rgb
    _ = (ys, xs)
    return Image.fromarray(out, "RGBA")


def tint_divider(
    src_path: Path, rim_rgb: tuple[int, int, int], hi_rgb: tuple[int, int, int]
) -> Image.Image:
    im = Image.open(src_path).convert("RGBA")
    arr = np.array(im)
    a = arr[..., 3]
    out = np.zeros_like(arr)
    yy = np.indices((arr.shape[0], arr.shape[1]))[0]
    mid = arr.shape[0] // 2
    out[a > 64, :3] = rim_rgb
    out[(a > 64) & (yy < mid), :3] = hi_rgb
    out[..., 3] = a
    return Image.fromarray(out, "RGBA")


# --- Pure-Python Orthogonal Pixel SVG Rasterizer (for pixelarticons!) ---

_TOKEN_RE = re.compile(r"[MmHhVvZz]|-?\d+(?:\.\d+)?")


def parse_pixel_svg_subpaths(d_str: str) -> list[list[tuple[float, float]]]:
    """Parse M/m/H/h/V/v/Z/z SVG path into closed orthogonal polygon point lists."""
    tokens = _TOKEN_RE.findall(d_str)
    i = 0
    cmd = ""
    cx = cy = sx = sy = 0.0
    subpaths: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []

    while i < len(tokens):
        t = tokens[i]
        if t.isalpha():
            cmd = t
            i += 1
            if cmd in ("Z", "z"):
                if cur:
                    subpaths.append(cur)
                    cur = []
                cx, cy = sx, sy
            continue
        if cmd == "M":
            x, y = float(tokens[i]), float(tokens[i + 1])
            i += 2
            if cur:
                subpaths.append(cur)
            cur = [(x, y)]
            cx, cy = sx, sy = x, y
            cmd = "L"  # implicit subsequent pairs
        elif cmd == "m":
            x, y = cx + float(tokens[i]), cy + float(tokens[i + 1])
            i += 2
            if cur:
                subpaths.append(cur)
            cur = [(x, y)]
            cx, cy = sx, sy = x, y
            cmd = "l"
        elif cmd == "H":
            cx = float(tokens[i])
            i += 1
            cur.append((cx, cy))
        elif cmd == "h":
            cx += float(tokens[i])
            i += 1
            cur.append((cx, cy))
        elif cmd == "V":
            cy = float(tokens[i])
            i += 1
            cur.append((cx, cy))
        elif cmd == "v":
            cy += float(tokens[i])
            i += 1
            cur.append((cx, cy))
        elif cmd in ("L", "l"):
            dx, dy = float(tokens[i]), float(tokens[i + 1])
            i += 2
            cx, cy = (dx, dy) if cmd == "L" else (cx + dx, cy + dy)
            cur.append((cx, cy))
        else:
            raise ValueError(f"Unsupported SVG command {cmd!r} in {d_str[:60]}")
    if cur:
        subpaths.append(cur)
    return subpaths


def rasterize_pixelarticon(svg_path: Path, size: int = 24) -> Image.Image:
    """Exact even-odd scanline rasterizer for 24×24 axis-aligned pixelarticons SVGs."""
    text = svg_path.read_text(encoding="utf-8")
    m_vb = re.search(r'viewBox="([^"]+)"', text)
    if m_vb:
        parts = [float(x) for x in m_vb.group(1).split()]
        vx, vy, vw, vh = parts
    else:
        vx, vy, vw, vh = 0.0, 0.0, 24.0, 24.0

    # Collect vertical edges per <path> (some SVGs have multiple <path> tags)
    # Note: pixelarticons uses default SVG nonzero/evenodd fill per path — multiple <path> tags are unioned!
    paths = re.findall(r'\bd="([^"]+)"', text)
    grid = np.zeros((size, size), dtype=bool)
    sx = vw / size
    sy = vh / size

    for d_str in paths:
        subpaths = parse_pixel_svg_subpaths(d_str)
        vedges = []
        for poly in subpaths:
            n = len(poly)
            if n < 3:
                continue
            for k in range(n):
                x0, y0 = poly[k]
                x1, y1 = poly[(k + 1) % n]
                if abs(x0 - x1) < 1e-6 and abs(y0 - y1) > 1e-6:
                    vedges.append((x0, min(y0, y1), max(y0, y1)))
                elif abs(y0 - y1) > 1e-6:
                    # Generic non-vertical edge support just in case
                    vedges.append(((x0, y0), (x1, y1), None))

        local = np.zeros((size, size), dtype=bool)
        for py in range(size):
            yc = vy + (py + 0.5) * sy
            xs_cross = []
            for e in vedges:
                if e[2] is not None:
                    ex, y0, y1 = e
                    if y0 < yc < y1:
                        xs_cross.append(ex)
                else:
                    (x0, y0), (x1, y1), _ = e
                    if (y0 < yc < y1) or (y1 < yc < y0):
                        t = (yc - y0) / (y1 - y0)
                        xs_cross.append(x0 + t * (x1 - x0))
            xs_cross.sort()
            # Even-odd fill between paired crossings
            for j in range(0, len(xs_cross) - 1, 2):
                x_left = (xs_cross[j] - vx) / sx
                x_right = (xs_cross[j + 1] - vx) / sx
                for px in range(size):
                    xc = px + 0.5
                    if x_left < xc < x_right:
                        local[py, px] = True
        grid |= local

    out = np.zeros((size, size, 4), dtype=np.uint8)
    out[grid] = [255, 255, 255, 255]
    return Image.fromarray(out, "RGBA")


def build_ui(raw: Path, out: Path) -> dict[str, Any]:
    ud = out / "ui"
    id_dir = ud / "icons"
    ud.mkdir(parents=True, exist_ok=True)
    id_dir.mkdir(parents=True, exist_ok=True)

    bdir = raw / "kenney_ui_borders" / "PNG" / "Default" / "Border"
    ddir = raw / "kenney_ui_borders" / "PNG" / "Default" / "Divider"

    slices = [
        (
            "panel_slate.png",
            bdir / "panel-border-001.png",
            UI_COLORS["iron_dark"],
            UI_COLORS["iron_rim"],
            UI_COLORS["iron_hi"],
            240,
        ),
        (
            "panel_brass.png",
            bdir / "panel-border-011.png",
            UI_COLORS["brass_fill"],
            UI_COLORS["brass_rim"],
            UI_COLORS["brass_hi"],
            242,
        ),
        (
            "panel_gold_cta.png",
            bdir / "panel-border-013.png",
            UI_COLORS["gold_fill"],
            UI_COLORS["gold_rim"],
            UI_COLORS["gold_hi"],
            250,
        ),
        (
            "panel_card.png",
            bdir / "panel-border-009.png",
            UI_COLORS["iron_dark"],
            UI_COLORS["iron_rim"],
            UI_COLORS["iron_hi"],
            236,
        ),
        (
            "button_idle.png",
            bdir / "panel-border-015.png",
            UI_COLORS["btn_fill"],
            UI_COLORS["btn_rim"],
            UI_COLORS["iron_hi"],
            244,
        ),
        (
            "button_hover.png",
            bdir / "panel-border-005.png",
            UI_COLORS["btn_hover_fill"],
            UI_COLORS["brass_rim"],
            UI_COLORS["brass_hi"],
            248,
        ),
        (
            "button_active.png",
            bdir / "panel-border-005.png",
            UI_COLORS["btn_active_fill"],
            UI_COLORS["gold_rim"],
            UI_COLORS["gold_hi"],
            252,
        ),
        (
            "tooltip.png",
            bdir / "panel-border-009.png",
            UI_COLORS["tooltip_fill"],
            UI_COLORS["tooltip_rim"],
            UI_COLORS["iron_hi"],
            246,
        ),
        (
            "tab_idle.png",
            bdir / "panel-border-015.png",
            UI_COLORS["tab_idle_fill"],
            UI_COLORS["tab_idle_rim"],
            UI_COLORS["iron_rim"],
            232,
        ),
        (
            "tab_active.png",
            bdir / "panel-border-001.png",
            UI_COLORS["tab_active_fill"],
            UI_COLORS["gold_rim"],
            UI_COLORS["gold_hi"],
            248,
        ),
    ]
    slice_meta = {}
    for fname, src, fill, rim, hi, alpha in slices:
        im = tint_kenney_solid_fill_panel(src, fill, rim, hi, fill_alpha=alpha)
        save_png(im, ud / fname)
        slice_meta[fname.replace(".png", "")] = {
            "path": f"ui/{fname}",
            "size": [48, 48],
            "border_inset": 12,
        }

    # Dividers
    dh = tint_divider(ddir / "divider-002.png", UI_COLORS["iron_rim"], UI_COLORS["brass_rim"])
    do = tint_divider(ddir / "divider-003.png", UI_COLORS["brass_rim"], UI_COLORS["gold_hi"])
    save_png(dh, ud / "divider_h.png")
    save_png(do, ud / "divider_ornate.png")

    # Rasterize all 54 selected pixelarticons SVGs -> 24×24 crisp white RGBA PNGs
    svg_files = sorted((raw / "pixelarticons" / "selected").glob("*.svg"))
    icons_meta = {}
    for svg_p in svg_files:
        icon_im = rasterize_pixelarticon(svg_p, size=24)
        px_count = int(np.sum(np.array(icon_im)[..., 3] > 0))
        if px_count == 0:
            raise RuntimeError(f"Icon rasterized empty: {svg_p.name}")
        stem = svg_p.stem
        out_p = id_dir / f"{stem}.png"
        save_png(icon_im, out_p)
        icons_meta[stem] = f"ui/icons/{stem}.png"

    return {
        "slices": slice_meta,
        "dividers": {
            "h": "ui/divider_h.png",
            "ornate": "ui/divider_ornate.png",
        },
        "icons": icons_meta,
        "icon_size": [24, 24],
    }


# ==============================================================================
# 7. SHOWCASE CONTACT SHEET (for visual inspection!)
# ==============================================================================


def draw_9slice(
    dst: Image.Image, tile: Image.Image, rect: tuple[int, int, int, int], inset: int = 12
) -> None:
    x, y, w, h = rect
    tw, th = tile.size
    m = min(inset, w // 2, h // 2, tw // 2, th // 2)
    # 9 regions
    src_xs = [0, inset, tw - inset, tw]
    src_ys = [0, inset, th - inset, th]
    dst_xs = [x, x + m, x + w - m, x + w]
    dst_ys = [y, y + m, y + h - m, y + h]
    for ry in range(3):
        for rx in range(3):
            sw, sh = src_xs[rx + 1] - src_xs[rx], src_ys[ry + 1] - src_ys[ry]
            dw, dh = dst_xs[rx + 1] - dst_xs[rx], dst_ys[ry + 1] - dst_ys[ry]
            if sw > 0 and sh > 0 and dw > 0 and dh > 0:
                piece = tile.crop((src_xs[rx], src_ys[ry], src_xs[rx + 1], src_ys[ry + 1]))
                if (dw, dh) != (sw, sh):
                    piece = piece.resize((dw, dh), Image.NEAREST)
                dst.alpha_composite(piece, (dst_xs[rx], dst_ys[ry]))


def rotate_around_center(im: Image.Image, angle_deg: float) -> Image.Image:
    # Pillow rotate is CCW positive; screen clockwise is negative
    return im.rotate(angle_deg, resample=Image.NEAREST, expand=True)


def build_showcase(out_dir: Path, manifest: dict[str, Any], showcase_path: Path) -> None:
    W, H = 1600, 1560
    canvas = Image.new("RGBA", (W, H), (0x1A, 0x1F, 0x28, 255))
    dr = ImageDraw.Draw(canvas)
    gold = (0xFF, 0xD4, 0x79, 255)
    sub = (0x9E, 0xAA, 0xC2, 255)

    def open_rel(rel: str) -> Image.Image:
        return Image.open(out_dir / rel).convert("RGBA")

    dr.text(
        (20, 12), "EMBERHOLD BUNDLE C  --  ASSET FORGE SHOWCASE  (Day Ash x Molten Gold)", fill=gold
    )
    dr.line((20, 32, W - 20, 32), fill=(0x4E, 0x56, 0x68, 255))

    # --- SECTION 1: TILES (PASS & CITADEL) ---
    y0 = 44
    dr.text((20, y0), "1. TILES -- PASS & CITADEL  [shown 2x = 64x64]", fill=gold)
    y = y0 + 20
    pass_t = manifest["tiles"]["pass"]
    pass_list = [
        ("pf0", pass_t["floors"][0]),
        ("pf1", pass_t["floors"][1]),
        ("pf2", pass_t["floors"][2]),
        ("pf3", pass_t["floors"][3]),
        ("pp0", pass_t["paths"][0]),
        ("pp1", pass_t["paths"][1]),
        ("wt", pass_t["wall_top"]),
        ("wf", pass_t["wall_face"]),
        ("rk0", pass_t["rocks"][0]),
        ("rk1", pass_t["rocks"][1]),
        ("rk2", pass_t["rocks"][2]),
        ("bh", pass_t["battlements"]["h"]),
        ("bv", pass_t["battlements"]["v"]),
        ("bc", pass_t["battlements"]["corner"]),
        ("mt0", pass_t["moat"][0]),
        ("mt1", pass_t["moat"][1]),
        ("prt", pass_t["portal"]),
        ("cor", pass_t["core"]),
        ("bz0", pass_t["brazier"][0]),
        ("bz1", pass_t["brazier"][1]),
        ("bn0", pass_t["banner"][0]),
        ("bn2", pass_t["banner"][2]),
    ]
    for i, (lbl, rel) in enumerate(pass_list):
        x = 20 + i * 70
        bg = open_rel(pass_t["floors"][0]).resize((64, 64), Image.NEAREST)
        canvas.alpha_composite(bg, (x, y))
        canvas.alpha_composite(open_rel(rel).resize((64, 64), Image.NEAREST), (x, y))
        dr.text((x + 2, y + 66), lbl, fill=sub)

    y += 88
    cit_t = manifest["tiles"]["citadel"]
    cit_list = [
        ("cf0", cit_t["floors"][0], None),
        ("cf1", cit_t["floors"][1], None),
        ("cf2", cit_t["floors"][2], None),
        ("cf3", cit_t["floors"][3], None),
        ("cv0", cit_t["floors"][0], cit_t["veins"][0]),
        ("cv1", cit_t["floors"][1], cit_t["veins"][1]),
        ("cv2", cit_t["floors"][2], cit_t["veins"][2]),
        ("cwt", cit_t["wall_top"], None),
        ("cwf", cit_t["wall_face"], None),
        ("cr0", cit_t["floors"][0], cit_t["rocks"][0]),
        ("cr1", cit_t["floors"][1], cit_t["rocks"][1]),
        ("cr2", cit_t["floors"][2], cit_t["rocks"][2]),
        ("alt", cit_t["altar"], None),
        ("cb0", cit_t["floors"][0], cit_t["brazier"][0]),
        ("cb2", cit_t["floors"][0], cit_t["brazier"][2]),
    ]
    for i, (lbl, base_rel, ov_rel) in enumerate(cit_list):
        x = 20 + i * 70
        canvas.alpha_composite(open_rel(base_rel).resize((64, 64), Image.NEAREST), (x, y))
        if ov_rel:
            canvas.alpha_composite(open_rel(ov_rel).resize((64, 64), Image.NEAREST), (x, y))
        dr.text((x + 2, y + 66), lbl, fill=sub)

    # --- SECTION 2: TOWERS x 3 TIERS (0 deg & 45 deg assembled over pass_floor!) ---
    y = 248
    dr.text(
        (20, y),
        "2. TOWERS x 3 TIERS -- Assembled at 0 deg (native -90 deg UP) AND +45 deg CCW (pivot lock check!) [shown 2x]",
        fill=gold,
    )
    y += 24
    pf_bg = open_rel(pass_t["floors"][0]).resize((64, 64), Image.NEAREST)
    col_x = 20
    for tid in ("tower_0", "tower_1", "tower_2"):
        tm = manifest["towers"][tid]
        dr.text(
            (col_x, y),
            f"{tid}: {tm['label']} ({tm['source_foozle']})",
            fill=(0xE6, 0xB3, 0x5A, 255),
        )
        for li, lk in enumerate(("lvl1", "lvl2", "lvl3")):
            lm = tm["levels"][lk]
            bx = col_x + li * 165
            by = y + 36
            for ai, ang in enumerate((0, 45)):
                tx = bx + ai * 78
                canvas.alpha_composite(pf_bg, (tx, by + 56))
                dr.rectangle((tx, by + 56, tx + 64, by + 120), outline=(0x57, 0x61, 0x78, 90))
                base_im = open_rel(lm["base"])
                w_im = open_rel(lm["weapon"])
                fw, fh = lm["weapon_frame_size"]
                fr0 = w_im.crop((0, 0, fw, fh))
                fr_rot = rotate_around_center(fr0, ang) if ang else fr0
                b_up = base_im.resize((base_im.width * 2, base_im.height * 2), Image.NEAREST)
                w_up = fr_rot.resize((fr_rot.width * 2, fr_rot.height * 2), Image.NEAREST)
                base_x = tx + (64 - b_up.width) // 2
                base_y = by + 120 - b_up.height
                canvas.alpha_composite(b_up, (base_x, base_y))
                mx = base_x + int(round(lm["base_mount"][0] * 2))
                my = base_y + int(round(lm["base_mount"][1] * 2))
                canvas.alpha_composite(w_up, (mx - w_up.width // 2, my - w_up.height // 2))
                dr.line((mx - 3, my, mx + 3, my), fill=(0x5C, 0xD6, 0xC0, 170))
                dr.line((mx, my - 3, mx, my + 3), fill=(0x5C, 0xD6, 0xC0, 170))
                dr.text((tx + 4, by + 126), f"{lk} {ang}d", fill=sub)
            fire_fi = min(lm["weapon_frames"] - 1, 3 if tid == "tower_2" else 1)
            fr_f = w_im.crop((fire_fi * fw, 0, (fire_fi + 1) * fw, fh))
            fr_f_up = fr_f.resize((min(68, int(fw * 1.4)), min(68, int(fh * 1.4))), Image.NEAREST)
            canvas.alpha_composite(fr_f_up, (bx + 6, by + 144))
            pim = open_rel(lm["projectile"])
            p_up = pim.resize((pim.width * 2, pim.height * 2), Image.NEAREST)
            canvas.alpha_composite(p_up, (bx + 86, by + 150))
        col_x += 510

    by_bar = y + 266
    dr.text((20, by_bar - 18), "tower_3: Barricade (2x)", fill=(0xE6, 0xB3, 0x5A, 255))
    canvas.alpha_composite(pf_bg, (20, by_bar))
    bar_im = open_rel(manifest["towers"]["tower_3"]["path"])
    bar_up = bar_im.resize((bar_im.width * 2, bar_im.height * 2), Image.NEAREST)
    canvas.alpha_composite(bar_up, (20, by_bar + 64 - bar_up.height))

    y_en = by_bar + 2
    ex = 170
    dr.text(
        (ex, y_en - 18),
        "3. ENEMIES -- idle / run / hit + big_demon boss [over pass_floor]",
        fill=gold,
    )
    for eid, slots in [
        ("enemy_0", ["idle_0", "idle_2", "run_0", "run_2", "hit_0"]),
        ("enemy_1", ["idle_0", "idle_2", "run_0", "run_2", "hit_0"]),
        ("enemy_2", ["idle_0", "idle_2", "hit_0"]),
        ("enemy_boss", ["idle_0", "idle_2", "run_0", "run_2"]),
    ]:
        dr.text((ex, y_en + 68), eid, fill=(0xE6, 0xB3, 0x5A, 255))
        for sk in slots:
            im = open_rel(f"enemies/{eid}_{sk}.png")
            sc = 1 if eid == "enemy_boss" else 1
            # Draw at natural 1x + crisp padding over slate tile
            tw_box = max(58, im.width + 10)
            tile_bg = open_rel(pass_t["floors"][1]).resize((tw_box, 76), Image.NEAREST)
            canvas.alpha_composite(tile_bg, (ex, y_en - 8))
            canvas.alpha_composite(im, (ex + (tw_box - im.width) // 2, y_en + 64 - im.height))
            ex += tw_box + 4
        ex += 18

    # --- SECTION 4: LANDMARKS ---
    y_lm = 656
    dr.text(
        (20, y_lm),
        "4. LANDMARKS (pixel-buildings remapped to ash-slate + warm amber hearthlight) & core_flame_0..3",
        fill=gold,
    )
    y_lm += 20
    lx = 20
    for lname in ("core_keep", "gate_tower", "title_bastion_a", "title_bastion_b"):
        im = open_rel(manifest["landmarks"][lname]["path"])
        sc = min(195 / im.width, 185 / im.height)
        nw, nh = int(im.width * sc), int(im.height * sc)
        # Subtle dark backdrop box
        dr.rectangle(
            (lx, y_lm, lx + 210, y_lm + 205),
            fill=(0x22, 0x27, 0x32, 255),
            outline=(0x4E, 0x56, 0x68, 255),
        )
        canvas.alpha_composite(
            im.resize((nw, nh), Image.NEAREST), (lx + (210 - nw) // 2, y_lm + 190 - nh)
        )
        dr.text((lx + 6, y_lm + 188), f"{lname} ({im.width}x{im.height})", fill=sub)
        lx += 224
    # Core flame 4 frames
    dr.rectangle(
        (lx, y_lm, lx + 290, y_lm + 120),
        fill=(0x22, 0x27, 0x32, 255),
        outline=(0x4E, 0x56, 0x68, 255),
    )
    dr.text((lx + 8, y_lm + 6), "core_flame_0..3 (2x)", fill=sub)
    for fi in range(4):
        fl = open_rel(f"landmarks/core_flame_{fi}.png").resize((64, 64), Image.NEAREST)
        canvas.alpha_composite(fl, (lx + 10 + fi * 68, y_lm + 36))

    # --- SECTION 5: VFX STRIPS (spritefx!) ---
    y_vfx = 892
    dr.text(
        (20, y_vfx),
        "5. VFX STRIPS (HoangLong256/spritefx with Emberhold palette ramps -- phase-accurate frames)",
        fill=gold,
    )
    y_vfx += 22
    vfx_keys = list(manifest["vfx"].keys())
    vx_col = 0
    vy_row = 0
    for vk in vfx_keys:
        vm = manifest["vfx"][vk]
        st = open_rel(vm["path"])
        fw, fh = vm["frame_size"]
        nf = vm["frames"]
        bx = 20 + vx_col * 515
        by = y_vfx + vy_row * 96
        dr.rectangle(
            (bx, by, bx + 502, by + 86),
            fill=(0x14, 0x18, 0x20, 255),
            outline=(0x3A, 0x42, 0x54, 255),
        )
        dr.text(
            (bx + 6, by + 3),
            f"{vk} ({fw}x{fh} x{nf}f, {'loop' if vm['loop'] else 'once'})",
            fill=(0xE6, 0xB3, 0x5A, 255),
        )
        max_show = min(nf, 8)
        sc = min(56 / fw, 58 / fh)
        dw, dh = max(1, int(fw * sc)), max(1, int(fh * sc))
        for si in range(max_show):
            fi = int(round(si * (nf - 1) / max(1, max_show - 1)))
            fr = st.crop((fi * fw, 0, (fi + 1) * fw, fh)).resize((dw, dh), Image.NEAREST)
            canvas.alpha_composite(
                fr, (bx + 8 + si * 60 + (56 - dw) // 2, by + 22 + (58 - dh) // 2)
            )
        vx_col += 1
        if vx_col >= 3:
            vx_col = 0
            vy_row += 1

    # --- SECTION 6: UI 9-SLICE BORDERS & DIVIDERS ---
    y_ui = 1206
    dr.text(
        (20, y_ui),
        "6. UI 9-SLICE BORDERS (Kenney Fantasy UI Borders forged to dark iron/brass/gold) & DIVIDERS",
        fill=gold,
    )
    y_ui += 22
    snames = list(manifest["ui"]["slices"].keys())
    for i, sn in enumerate(snames):
        r, c = divmod(i, 5)
        tx = 20 + c * 195
        ty = y_ui + r * 58
        sim = open_rel(manifest["ui"]["slices"][sn]["path"])
        draw_9slice(canvas, sim, (tx, ty, 180, 48), inset=12)
        dr.text((tx + 14, ty + 16), sn, fill=(0xEC, 0xF0, 0xF7, 255))
    # Dividers on right side
    dh = open_rel(manifest["ui"]["dividers"]["h"])
    do = open_rel(manifest["ui"]["dividers"]["ornate"])
    canvas.alpha_composite(dh.resize((384, dh.height * 2), Image.NEAREST), (1030, y_ui + 16))
    dr.text((1030, y_ui + 2), "divider_h (2x)", fill=sub)
    canvas.alpha_composite(do.resize((384, do.height * 2), Image.NEAREST), (1030, y_ui + 66))
    dr.text((1030, y_ui + 46), "divider_ornate (2x)", fill=sub)

    # --- SECTION 7: ALL 54 RASTERIZED PIXELARTICONS ---
    y_ic = 1350
    dr.text(
        (20, y_ic),
        f"7. RASTERIZED PIXELARTICONS ({len(manifest['ui']['icons'])} crisp 24x24 RGBA PNGs)",
        fill=gold,
    )
    y_ic += 20
    icons = sorted(manifest["ui"]["icons"].items())
    for i, (iname, irel) in enumerate(icons):
        r, c = divmod(i, 18)
        ix = 20 + c * 85
        iy = y_ic + r * 54
        dr.rectangle(
            (ix, iy, ix + 80, iy + 48),
            fill=(0x22, 0x27, 0x32, 255),
            outline=(0x3A, 0x42, 0x54, 255),
        )
        ico = open_rel(irel)
        canvas.alpha_composite(ico, (ix + 28, iy + 4))
        dr.text((ix + 4, iy + 32), iname[:11], fill=sub)

    showcase_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(showcase_path, format="PNG")
    print(f"SHOWCASE SAVED: {showcase_path} ({canvas.size})")


# ==============================================================================
# 8. LICENSE & MANIFEST
# ==============================================================================


LICENSE_TEXT = """Emberhold Asset Forge — Third-Party Asset Provenance & Licenses
================================================================
Palette Theme: Bundle C (昼灰余烬 × 熔金炉火)
Generated offline by scripts/forge_assets.py (no extra runtime dependencies).

1. Foozle Spire Tower Pack 1, 3, 4 (Towers 01, 06, 07 — bases, weapons, projectiles)
   - Author / Distributor: Baldur / Foozle (https://foozlecc.itch.io/)
   - License: CC0-1.0 Universal (Public Domain)
   - Modifications: Downsampled 2× (alpha-aware crisp pixel scale), palette-locked,
     symmetric pivot-cropped, unified #15121d outline & directional rim baked.

2. 0x72 DungeonTileset II v1.7 (enemies, floor cracks, red banner)
   - Author: Robert Norenberg "0x72" (recolours by GrafxKid)
   - Source: https://0x72.itch.io/dungeontileset-ii / Tiddybub/2d-assets
   - License: CC0-1.0 Universal (Public Domain)
   - Modifications: 2× NEAREST upscaled, palette-locked to Emberhold archetypes,
     unified #15121d outline, directional rim & foot contact shadow baked.

3. Dungeon Crawl Stone Soup Tiles (crawl/tiles Nov-2015 safe CC0 subset ONLY)
   - Source: https://github.com/crawl/tiles
   - License: CC0-1.0 Universal
   - Compliance: Filtered against TILES_UNDER_UNKNOWN_LICENSE.md BEFORE ingestion;
     0 excluded files used. Only verified safe tiles used:
     rect_gray0..2, cobble_blood1, pebble_brown0, stone_dark0..1, stone2_dark0,
     brick_gray0..1, black_cobalt01..03, grey_dirt0, volcanic_floor0..2,
     deep_water, shallow_water, makhleb_flame1..2.

4. HoangLong256/pixel-buildings (landmarks: core_keep, gate_tower, title_bastion_a/b)
   - Source: https://github.com/HoangLong256/pixel-buildings
   - License: CC0-1.0 Universal
   - Modifications: Extracted south ('s') angle, remapped snow/grass plinths and
     sandstone to cold ash-slate foundry stone with warm amber hearthlight highlights.

5. HoangLong256/spritefx (vfx: explosion, hit_spark, portal_ember, portal_shadow,
   lightning_arc, demon_burst, smoke_puff)
   - Author: Copyright (c) 2026 Long Nguyen
   - Source: https://github.com/HoangLong256/spritefx
   - License: MIT License
   - Modifications: Built from custom Emberhold palette JSON recipes derived from
     official example specs; sampled into compact sprite strips.

6. Kenney Fantasy UI Borders 1.0 (ui 9-slice panels, buttons, tooltips, tabs, dividers)
   - Author: Kenney (www.kenney.nl)
   - License: CC0-1.0 Universal
   - Modifications: Tinted to forged dark-iron, brass, and molten-gold bevels.

7. halfmage/pixelarticons (ui/icons — 54 crisp 24×24 RGBA icons)
   - Author: Copyright (c) 2019 Gerrit Halfmann
   - Source: https://github.com/halfmage/pixelarticons
   - License: MIT License
   - Modifications: Rasterized offline from selected 24×24 SVGs to white RGBA PNGs.

Notice: MIT License texts (spritefx, pixelarticons) require keeping the above
copyright notices in redistributions. No unknown-license or OFL fonts included.
"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Emberhold Bundle C forged runtime assets.")
    parser.add_argument("--raw", type=Path, required=True, help="Path to raw_assets staging folder")
    parser.add_argument(
        "--out", type=Path, required=True, help="Output folder (e.g. Emberhold/assets/forge)"
    )
    parser.add_argument(
        "--showcase", type=Path, required=True, help="Path for forge_showcase.png preview"
    )
    parser.add_argument("--work", type=Path, default=None, help="Temporary build dir for spritefx")
    args = parser.parse_args()

    raw = args.raw.resolve()
    out = args.out.resolve()
    work = (args.work or (Path("/tmp") / "emberhold_forge_work")).resolve()
    work.mkdir(parents=True, exist_ok=True)

    # Clean ONLY the target forge output dir (never touches assets/ui!)
    if out.exists():
        if out.name != "forge":
            raise SystemExit(f"Refusing to clean non-'forge' directory: {out}")
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    print("[1/5] Forging tiles...")
    tiles_meta = build_tiles(raw, out)
    print("[2/5] Forging towers...")
    towers_meta = build_towers(raw, out)
    print("[3/5] Forging enemies...")
    enemies_meta = build_enemies(raw, out)
    print("[4/5] Forging landmarks & VFX (spritefx)...")
    landmarks_meta = build_landmarks(raw, out)
    vfx_meta = build_vfx(raw, out, work)
    print("[5/5] Forging UI borders & 54 icons...")
    ui_meta = build_ui(raw, out)

    manifest = {
        "schema_version": 1,
        "theme": "bundle_c_day_ash_molten_gold",
        "palette": {
            "outline": "#15121d",
            "terrain_slate": TERRAIN_SLATE_HEX,
            "terrain_path": TERRAIN_PATH_HEX,
            "citadel_slate": CITADEL_SLATE_HEX,
            "accents": {
                "mg_brass": "#e6b35a",
                "mg_teal": "#5cd6c0",
                "sniper_blue": "#6ed6ff",
                "mortar_orange": "#ff923c",
                "mortar_gold": "#ffd479",
                "scout_scarlet": "#ff6b4a",
                "armored_crimson": "#e04856",
                "shadow_violet": "#b49bff",
            },
        },
        "tiles": tiles_meta,
        "towers": towers_meta,
        "enemies": enemies_meta,
        "landmarks": landmarks_meta,
        "vfx": vfx_meta,
        "ui": ui_meta,
    }

    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / "LICENSE.txt").write_text(LICENSE_TEXT, encoding="utf-8")

    # Compute total size
    total_bytes = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    file_count = sum(1 for p in out.rglob("*") if p.is_file())
    print(
        f"FORGED COMPLETE: {file_count} files, {total_bytes / 1024:.1f} KB ({total_bytes / (1024 * 1024):.2f} MB) -> {out}"
    )

    build_showcase(out, manifest, args.showcase.resolve())


if __name__ == "__main__":
    main()
