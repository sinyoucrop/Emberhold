"""前端战场缩略图。复用已记录的地形、建筑和进攻路径，不参与寻路。"""

from functools import lru_cache

import pygame as pg

from .config import dist, get_map_spec, normalize_order


@lru_cache(maxsize=112)
def _plate(side, map_key, rocks, towers, paths, accent):
    spec = get_map_spec(map_key)
    citadel = map_key == "citadel"
    s = pg.Surface((side, side))
    s.fill("#101320")
    pad = 3 if side >= 48 else 2
    step = (side - 2 * pad) / spec.size
    grid = [pad + round(i * step) for i in range(spec.size + 1)]

    def point(p):
        return tuple(pad + int((i + 0.5) * step) for i in p)

    for x in range(spec.size):
        for y in range(spec.size):
            tint = ("#3b2a36", "#372633") if citadel else ("#273848", "#2a4052")
            s.fill(
                tint[(x // 3 + y // 3) % 2],
                (grid[x], grid[y], grid[x + 1] - grid[x], grid[y + 1] - grid[y]),
            )
            if dist((x, y), spec.core) <= spec.core_buffer:
                s.fill("#285557", (grid[x], grid[y], grid[x + 1] - grid[x], grid[y + 1] - grid[y]))
    for x, y in rocks:
        box = pg.Rect(grid[x], grid[y], grid[x + 1] - grid[x], grid[y + 1] - grid[y])
        s.fill("#9b7872" if citadel else "#8090a3", box)
        if step > 2:
            s.fill("#66535b" if citadel else "#53627a", (box.x, box.bottom - 1, box.w, 1))
    for path in paths:
        if len(path) > 1:
            pg.draw.lines(s, accent, False, [point(p) for p in path], 2 if side >= 78 else 1)

    def pin(p, col, w):
        r = pg.Rect(0, 0, w, w)
        r.center = point(p)
        if step >= 3:
            s.fill("#0c111e", r.inflate(2, 2))
        s.fill(col, r)

    for p in spec.gates:
        pin(p, "#ff8556", max(2, round(step + 1)))
    for p, k in towers:
        pin(p, ("#f9ce69", "#81dbff", "#ff8d47", "#ddccd0")[k], max(2, round(step)))
    pin(spec.core, "#43ebcf", max(3, round(step + 2)))
    s.fill("#fff9cc", (*point(spec.core), 1, 1))
    pg.draw.rect(s, "#885642" if citadel else "#546e8a", s.get_rect(), 1)
    return s


def draw_map_emblem(
    s, rect, map_key, difficulty=None, *, rocks=None, towers=(), team=(), accent="#ffd17a"
):
    """在任意矩形内居中绘制一张像素战术图，未指定岩石时使用该地图的经典地形。"""
    spec = get_map_spec(map_key, difficulty) if difficulty else get_map_spec(map_key)
    r = pg.Rect(rect)
    paths = tuple(dict.fromkeys(tuple(normalize_order(raw).path) for raw in team))
    plate = _plate(
        min(r.size),
        map_key,
        frozenset(spec.classic_rocks if rocks is None else rocks),
        tuple(towers),
        paths,
        accent,
    )
    s.blit(plate, plate.get_rect(center=r.center))
