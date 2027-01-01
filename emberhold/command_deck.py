"""战术图层、回放与观战。所有缓存均属于当前前端实例。"""

import math
from collections import Counter

import pygame as pg

from .art import (
    CYAN,
    EDGE,
    GOLD,
    INK,
    MUTED,
    ORANGE,
    RED,
    TEAL,
    VIOLET,
    center,
    dashed_route,
    dot,
    glow,
    ln,
    rect,
    txt,
)
from .config import TOWERS, UNITS, dist
from .tactics import analyze_defense
from .ui_skin import draw_card, draw_icon, draw_panel

LAYERS = (
    ("原貌", "map", "关闭所有布防图层"),
    ("热力", "heatmap", "显示本波实际火力热力 [H]"),
    ("避火", "compass", "各门预测路线，金色为最弱门 [R]"),
    ("交叉", "target", "数字表示覆盖此格的攻击塔数"),
    ("盲区", "eye-off", "红色斜纹标出无人覆盖的通路"),
    ("幽影", "moon", "紫线预估幽影穿过路障时的路线"),
    ("城门", "flag", "比较各门避火路线的步数和累计暴露"),
    ("干扰", "gear", "本波受干扰的塔与实际射击间隔"),
    ("战史", "bookmark", "逐格统计此前各波基础射程覆盖次数"),
)
REPORTS = ("实战路线", "击杀分布", "突破轨迹", "战勋回顾", "双盘推演")


class Deck:
    def __init__(self, previous=None):
        self.prev_hp = None
        self.hurt_at = -5
        self.ambient_at = 4.5
        self.hover = None
        self.hover_at = -5.0
        self.expanded = False
        self.layer = 0
        self.focus = False
        self.reduced = getattr(previous, "reduced", False)
        self.director = getattr(previous, "director", False)
        self.report_layer = 0
        self.selected = None
        self.history_key = None
        self.trial = None
        self.finish_time = -10
        self.music = getattr(previous, "music", 0.45)
        self.last_battle = None
        self.clips = {}
        self.awards = {}
        self.excerpt = None
        self.ambient_step = 0
        self.wallet = None
        self.wallet_at = -10
        self.wallet_delta = 0
        self.brief = 0.0
        self.compact = getattr(previous, "compact", False)
        self.events = {}
        self.honors = ()
        self.board = None
        self.work = {}
        self.tracked = {}

    def begin(self, g):
        self.brief = 0.0
        self.report_layer = 0
        self.excerpt = None
        self.selected = None
        self.tracked = {}
        self.hurt_at = -5
        self.prev_hp = None
        self.layer = 0
        self.focus = False
        self.expanded = False
        self.board = None
        self.work.clear()

    def finish(self, g):
        self.begin(g)
        self.finish_time = g._anim_phase if g.mode == "play" else -10

    def key(self, g, k):
        if g.pending or (g.tutorial and g.tutorial.active):
            return False
        if self.brief:
            self.brief = 0.0
            return True
        if k == pg.K_F6 and not self.focus:
            return self.action(g, "deck:compact")
        if self.excerpt and k in (pg.K_ESCAPE, pg.K_F9, pg.K_LEFT, pg.K_RIGHT):
            g.report(g.index)
            self.finish_time = -10
            return True
        if g.mode == "report" and k == pg.K_j and not self.focus:
            self.reel(g)
            return True
        if k == pg.K_ESCAPE and self.expanded:
            self.expanded = False
            return True
        if k == pg.K_F9 or (self.focus and k == pg.K_ESCAPE):
            self.focus = not self.focus
            g.buttons.clear()
            return True
        if self.focus:
            if g.mode == "play" and k in (pg.K_SPACE, pg.K_LEFT, pg.K_RIGHT):
                return False
            return True
        if k == pg.K_F8:
            self.reduced = not self.reduced
            if self.reduced:
                self.director = False
            g.toast("已减弱动态效果" if self.reduced else "完整动态效果")
            return True
        if k == pg.K_F7:
            self.music = next((n for n in (0.22, 0.45, 0.72, 1.0) if n > self.music), 0)
            g.toast(f"配乐 {round(self.music * 100)}%")
            return True
        if k == pg.K_d:
            return self.action(g, "deck:director")
        if g.mode == "report" and k == pg.K_v:
            return self.action(g, "deck:report4")
        if g.mode == "play" and k == pg.K_j:
            return self.action(g, "deck:jump")
        return False

    def action(self, g, key):
        if key in ("overlay", "routes_preview"):
            self.layer = 0
        if key in ("return", "retry"):
            self.report_layer = 0
        if key == "compare":
            self.report_layer = 0
        if not isinstance(key, str) or not key.startswith("deck:"):
            return False
        op = key[5:]
        if op == "compact":
            self.expanded = False
            self.compact = not self.compact
        elif op == "expand":
            self.expanded = not self.expanded
        elif op == "focus":
            self.focus = True
        elif op == "director":
            self.director = not self.director
            if self.director:
                self.reduced = False
            g.toast("导演模式 · 关键交锋慢放" if self.director else "已恢复常速播放")
        elif op.startswith("layer") and g.prep:
            self.expanded = False
            n = int(op[5:])
            self.layer = n if n > 2 else 0
            g.overlay_mode = n if n < 3 else 0
        elif op.startswith("report") and g.mode == "report":
            n = int(op[6:])
            self.report_layer = n if self.report_layer != n else 0
            self.finish_time = -10
            self.compare_start = g._anim_phase
            g.alternate = False
        elif op == "jump" and g.mode == "play":
            self.index_events(g)
            if self.events:
                t = next((t for t in sorted(self.events) if t > int(g.frame)), min(self.events))
                g.frame = t + 0.24
                g.paused = True
                g._last_sound_tick = t
                g.vfx.reset()
        else:
            return False
        g.audio.play("click")
        return True

    def click(self, g, button):
        if self.brief:
            self.brief = 0.0
            return True
        if self.excerpt:
            g.report(g.index)
            self.finish_time = -10
            return True
        if self.focus:
            self.focus = False
            g.buttons.clear()
            return True
        if (
            g.mode == "report"
            and button == 1
            and self.clips
            and pg.Rect(766, 650, 480, 36).collidepoint(g.mouse)
        ):
            self.reel(g)
            return True
        if g.mode != "play":
            return False
        if button == 1 and 290 <= g.mouse[1] <= 325:
            for t in sorted(
                self.events,
                key=lambda t: abs(
                    766 + round(480 * t / max(1, len(g.battle.result.frames) - 1)) - g.mouse[0]
                ),
            ):
                if (
                    abs(766 + round(480 * t / max(1, len(g.battle.result.frames) - 1)) - g.mouse[0])
                    <= 6
                ):
                    g._seek_timeline(766 + round(480 * t / max(1, len(g.battle.result.frames) - 1)))
                    g.frame = t + 0.32
                    g._last_sound_tick = t
                    return True
        if button == 3:
            self.selected = None
            return True
        if (
            button != 1
            or g.cell not in g.terrain.ground
            or any(r.collidepoint(g.mouse) for r, _ in g.buttons)
        ):
            return False
        q = g.cell
        nearby = [
            (math.dist(g.mouse, p), uid)
            for uid, p in self.tracked.items()
            if math.dist(g.mouse, p) < 21
        ]
        if nearby:
            self.selected = ("unit", min(nearby)[1])
        elif q in g.shown:
            self.selected = ("tower", q)
        else:
            self.selected = None
        return True

    def cues(self, g):
        if g.modal or g.advisor or g.audio.muted:
            return
        t = g._anim_phase
        if g.prep and t >= self.ambient_at:
            self.ambient_at = t + 7.4 + math.sin(t)
            names = (
                ("moat", "wind", "crow")
                if g.spec.key == "pass"
                else ("furnace_vent", "lava", "steam")
            )
            g.audio.play(names[self.ambient_step % 3])
            self.ambient_step += 1
        hover = next((k for r, k in g.buttons if r.collidepoint(g.mouse)), None)
        if hover != self.hover:
            self.hover = hover
            if hover is not None and t - self.hover_at > 0.16:
                self.hover_at = t
                g.audio.play("pointer")

    def gauge(self, g, hp, maximum):
        if self.prev_hp is not None and hp < self.prev_hp:
            self.hurt_at = g._anim_phase
            self.prior_hp = self.prev_hp
        self.prev_hp = hp
        elapsed = g._anim_phase - self.hurt_at
        if self.reduced:
            return
        if 0 <= elapsed < 0.52 and hp < self.prior_hp:
            a = 241 + round(156 * hp / maximum)
            b = a + round(156 * (self.prior_hp - hp) / maximum * (1 - (elapsed / 0.52) ** 2))
            ln(g.s, RED, (a, 45), (b, 45), 3)
        if 0 < hp <= maximum / 4:
            glow(g.s, 245, 32, 24, RED, round(70 + 45 * math.sin(g._anim_phase * 5)))

    def toolbar(self, g):
        s = g.s
        g.btn(
            764,
            85,
            108,
            38,
            "参谋",
            "advisor",
            n=14,
            icon="advisor",
            badge="B",
            tooltip="比较布防方案 [B]",
        )
        g.btn(
            882,
            85,
            98,
            38,
            "热力",
            "overlay",
            n=14,
            selected=g.overlay_mode == 1,
            icon="heatmap",
            tooltip="切换火力态势 [H]",
        )
        g.btn(
            990,
            85,
            98,
            38,
            "路线",
            "routes_preview",
            n=14,
            selected=g.overlay_mode == 2,
            icon="compass",
            tooltip="避火预测路线 [R]",
        )
        g.btn(
            1098,
            85,
            98,
            38,
            "蓝图",
            "blueprint",
            n=14,
            icon="blueprint",
            tooltip="选择防线布局 [L]",
        )
        g.icon_btn(
            1206,
            85,
            42,
            38,
            "sliders-horizontal",
            "deck:expand",
            selected=bool(self.expanded or self.layer),
            tooltip="更多战术图层与全景模式",
        )
        if self.layer:
            dot(s, CYAN, (1240, 91), 3)

    def layers(self, g):
        d = g.defense_map()
        g.btn(
            764,
            515,
            139,
            34,
            "展开侧栏" if self.compact else "紧凑侧栏",
            "deck:compact",
            badge="F6",
            n=13,
        )
        weak = d.weakest_gate.gate_name if d.covered_cells and d.weakest_gate else "—"
        txt(
            g.s,
            f"覆盖 {d.coverage_ratio:.0%}   ·   薄弱入口 {weak}",
            1246,
            533,
            14,
            TEAL,
            True,
            "right",
        )
        for j, n in enumerate((0, 3, 4, 5, 6, 7, 8)):
            name, icon, desc = LAYERS[n]
            g.btn(
                764 + j % 4 * 123,
                557 + j // 4 * 62,
                114,
                49,
                name,
                f"deck:layer{n}",
                n=14,
                selected=(self.layer or g.overlay_mode) == n,
                icon=icon,
                tooltip=desc,
            )
        g.btn(1133, 619, 114, 49, "全景", "deck:focus", n=14, badge="F9", tooltip="点击或 F9 返回")

    def ghost(self, g, x, y, k):
        from .art import tower

        preview = pg.Surface((80, 84), pg.SRCALPHA)
        tower(preview, 40, 54, k, 20, phase=g._anim_phase)
        preview.set_alpha(176)
        g.s.blit(preview, (x - 40, y - 54))
        for i in (-1, 1):
            for j in (-1, 1):
                corner = x + 15 * i, y + 15 * j
                ln(g.s, TEAL, corner, (x + 9 * i, y + 15 * j), 2)
                ln(g.s, TEAL, corner, (x + 15 * i, y + 9 * j), 2)

    def construction(self, g):
        if not g.prep or self.reduced or g.advisor:
            return
        if self.board != g.board:
            if self.board is not None:
                for q in self.board.keys() | g.board.keys():
                    if self.board.get(q) != g.board.get(q):
                        self.work[q] = (g._anim_phase, q in g.board)
            self.board = g.board.copy()
        for q, (when, build) in tuple(self.work.items()):
            a = (g._anim_phase - when) / 0.52
            if a >= 1:
                del self.work[q]
                continue
            x, y = center(q, g.metrics)
            for n in range(6):
                t = n * math.tau / 6
                r = 18 + 11 * (1 - a if build else a)
                px = x + round(math.cos(t) * r)
                py = y + round(math.sin(t) * r * 0.55 - 18 * math.sin(a * math.pi))
                rect(g.s, GOLD if n % 2 else INK, (px, py, 3, 3))
            if not build:
                dot(
                    g.s,
                    GOLD,
                    (
                        round(x + (434 - x) * a),
                        round(y + (32 - y) * a - 38 * math.sin(math.pi * a)),
                    ),
                    4,
                )
            else:
                pg.draw.circle(g.s, TEAL, (x, y), round(24 - 8 * a), 1, True, True, True, True)

    def mark(self, g, q, c, a=54):
        m = g.metrics
        x, y = center(q, m)
        size = m.cell - 2
        g.s.blit(
            g._cached_rect_veil(size, size, (*pg.Color(c)[:3], a), 3),
            (x - size // 2, y - size // 2),
        )

    def terrain(self, g):
        if g.advisor or g.modal or self.focus:
            return
        if not g.prep:
            if g.mode == "report":
                self.distribution(g)
            return
        s, m = g.s, g.metrics
        d = g.defense_map()
        layer = self.layer
        if layer == 3:
            for q, n in d.coverage.items():
                if n:
                    self.mark(g, q, CYAN if n == 1 else GOLD, min(140, n * 32))
                    txt(s, n, *center(q, m), 13, INK, True, "center")
        elif layer == 4:
            for q in d.blindspots:
                self.mark(g, q, RED, 41)
                x, y = center(q, m)
                ln(s, "#995562", (x - 5, y + 5), (x + 5, y - 5))
        elif layer == 5:
            for r in d.shadow_routes or d.safest_routes:
                dashed_route(s, r.path, VIOLET, True, m)
        elif layer == 6:
            for r in d.safest_routes:
                dashed_route(s, r.path, GOLD if r == d.weakest_gate else CYAN, False, m)
        elif layer == 7:
            for p in d.jammed_towers:
                glow(s, *center(p, m), 42, VIOLET, 200)
        elif layer == 8:
            key = tuple(id(b) for b in g.history)
            if self.history_key != key:
                self.history_key = key
                self.cover = Counter(
                    q
                    for b in g.history
                    for pos, k in b.board.items()
                    if k != 3
                    for q in g.terrain.ground
                    if dist(pos, q) <= TOWERS[k].radius
                )
            for q, count in self.cover.items():
                self.mark(g, q, ORANGE, min(148, 18 * count))
                txt(s, count, *center(q, m), 12, INK, True, "center")
        p, k = g.cell, g.tool
        if p in g.terrain.rocks:
            seen = {p}
            stack = [p]
            while stack:
                x, y = stack.pop()
                for a, b in ((1, 0), (0, 1), (-1, 0), (0, -1)):
                    q = x + a, y + b
                    if q not in seen and q in g.terrain.rocks:
                        seen.add(q)
                        stack.append(q)
            for q in seen:
                self.mark(g, q, GOLD, 76)
        if k not in range(4) or p not in g.terrain.buildable or p in g.board:
            return
        if g._hover_build_error(p, k):
            if k != 3:
                for q, v in g.board.items():
                    if v != 3 and max(abs(q[i] - p[i]) for i in (0, 1)) <= 1:
                        for cell in g.terrain.buildable:
                            if max(abs(q[i] - cell[i]) for i in (0, 1)) == 1:
                                self.mark(g, cell, RED, 69)
            return
        if k == 3:
            key = (g._defense_key, p)
            if self.trial != key:
                self.trial = key
                self.predicted = analyze_defense(
                    {**g.board, p: 3},
                    terrain=g.terrain,
                    modifier=g.current_modifier,
                    include_shadow=g.w >= 2,
                )
            for old, new in zip(d.safest_routes, self.predicted.safest_routes, strict=False):
                if old.path != new.path:
                    dashed_route(s, old.path, ORANGE, False, m)
                    dashed_route(s, new.path, TEAL, True, m)
            for r in self.predicted.shadow_routes:
                if p in r.path:
                    dashed_route(s, r.path, VIOLET, True, m)
        else:
            radius = g.current_modifier.effective_radius(TOWERS[k].radius)
            for q in g.terrain.ground:
                n = dist(p, q)
                if n <= radius and q in d.blindspots:
                    dot(s, TEAL, center(q, m), 2)
                if radius < n <= TOWERS[k].radius:
                    x, y = center(q, m)
                    ln(s, MUTED, (x - 4, y), (x + 4, y), 2)

    def distribution(self, g):
        if self.report_layer not in (1, 2):
            return
        deaths = Counter()
        for f in g.battle.result.frames:
            cells = {uid: q for uid, _, q, _ in f.before}
            for _, uid, _, dead in f.shots:
                if dead:
                    deaths[cells[uid]] += 1
            if self.report_layer == 2:
                for uid, _ in f.events:
                    dashed_route(g.s, g.battle.decision.team[uid][1], RED, True, g.metrics)
        if self.report_layer == 1:
            for q, n in deaths.items():
                self.mark(g, q, ORANGE, min(176, 80 + n * 16))
                x, y = center(q, g.metrics)
                draw_icon(g.s, "skull", x - 5, y, 15, GOLD)
                txt(g.s, n, x + 3, y, 12, INK, True)

    def index_events(self, g):
        if self.last_battle is g.battle:
            return
        from .highlights import summarize

        self.events, self.clips, self.awards = summarize(g)
        self.honors = tuple(self.awards)
        self.last_battle = g.battle

    def reel(self, g):
        self.index_events(g)
        if not self.clips:
            g.toast("本波没有关键交锋")
            return
        times = sorted(sorted(self.clips, key=lambda t: -self.clips[t].weight)[:3])
        g.start_play()
        self.excerpt = times
        g.frame = max(0, times[0] - 0.65)
        self.focus = True

    def advance_clip(self, g):
        if not self.excerpt or g.frame < min(self.excerpt[0] + 1.05, len(g.battle.result.frames)):
            return False
        self.excerpt.pop(0)
        if self.excerpt:
            g.frame = max(0, self.excerpt[0] - 0.65)
            g.vfx.reset()
            g._last_sound_tick = None
        else:
            g.report(g.index)
            self.finish_time = -10
        return True

    def tempo(self, g):
        if self.excerpt:
            return (0.52 if not self.reduced else 1) / g.speed
        if not self.director or self.reduced or g.speed != 1:
            return 1
        self.index_events(g)
        return 0.48 if int(g.frame) in self.clips else 1

    def draw(self, g):
        if g.prep:
            self.planning(g)
        else:
            self.index_events(g)
            if g.mode == "play":
                self.live(g)
            else:
                self.report(g)

    def planning(self, g):
        if g.tutorial and g.tutorial.active:
            return
        d = g.defense_map()
        message = ""
        if self.layer == 6:
            message = "   ".join(
                f"{r.gate_name}  {r.steps}步 / 暴露{r.exposure:.0f}" for r in d.safest_routes
            )
        elif self.layer == 7:
            message = (
                "   ".join(
                    f"{TOWERS[g.board[q]].name}{q} 每{TOWERS[g.board[q]].interval + 1}拍"
                    for q in sorted(d.jammed_towers)
                )
                or "本波无受干扰炮塔"
            )
        elif self.layer == 8:
            message = "各格历次基础射程覆盖次数" if g.history else "首波尚无历史布防记录"
        elif self.layer == 5:
            message = "幽影路线预估 · 可穿路障，不能穿越岩石与炮塔" + (
                " · 第3波解锁" if g.w < 2 else ""
            )
        elif self.layer:
            message = LAYERS[self.layer][2]
        p, k = g.cell, g.tool
        if (
            k in range(4)
            and p in g.terrain.buildable
            and p not in g.board
            and not g._hover_build_error(p, k)
        ):
            v = g.placement_preview(p, k)
            if v:
                amount = g.cash - TOWERS[k].cost
                message = f"余 {amount} 金    " + (
                    f"合计绕行 {v.route_step_delta:+d} 步    橙线原路 · 绿线试放 · 紫线穿障"
                    if k == 3
                    else f"新增覆盖 {v.new_covered} 格    范围内 {v.total_in_range} 格"
                )
                message += f"    最弱门暴露 {v.weakest_exposure_before:.0f} → {v.weakest_exposure_after:.0f}"
        if message:
            rect(g.s, "#131926", (16, 774, 716, 26))
            txt(g.s, message, 374, 787, 14, TEAL, True, "center", 700)
        if g.pending:
            for r in d.safest_routes:
                dashed_route(g.s, r.path, GOLD, False, g.metrics)
            draw_panel(g.s, (164, 378, 420, 84), style="panel", accent=GOLD)
            txt(g.s, "敌军正在推演", 374, 405, 20, GOLD, True, "center")
            txt(
                g.s,
                "检查进攻通路   /   选择编队   /   评估突破",
                374,
                438,
                14,
                INK,
                False,
                "center",
            )

    def cinema(self, g):
        s = pg.Surface((1280, 800))
        s.fill("#080d14")
        side = g.metrics.cell * g.metrics.size
        pad = 42 if side < 650 else 4
        crop = pg.Rect(g.metrics.x - pad, g.metrics.y - pad, side + 2 * pad, side + 2 * pad)
        clip = None
        if g.mode == "play" and (self.director or self.excerpt) and not self.reduced:
            self.index_events(g)
            clip = self.clips.get(int(g.frame))
            if clip:
                point = center(clip.cell, g.metrics)
                zoom = round(crop.w * 0.19 * math.sin(math.pi * (g.frame % 1)) ** 2)
                window = crop.inflate(-zoom, -zoom)
                window.center = point
                crop = window.clamp(crop)
        s.blit(pg.transform.scale(g.s.subsurface(crop), (800, 800)), (240, 0))
        if self.excerpt:
            info = self.clips[self.excerpt[0]]
            txt(s, "精彩回放", 118, 330, 16, CYAN, True, "center")
            txt(s, info.title, 118, 378, 24, GOLD, True, "center")
            for i, line in enumerate(info.detail.split(" · ")):
                txt(s, line, 118, 420 + 22 * i, 14, INK, True, "center", 216)
            txt(s, "点击返回战报", 1162, 400, 14, MUTED, True, "center")
        for x in (234, 1044):
            ln(s, "#544434", (x, 0), (x, 800), 2)
        return s

    def live(self, g):
        s = g.s
        b = g.battle
        frames = b.result.frames
        tick = int(g.frame)
        f = frames[tick]
        g.btn(
            864,
            89,
            98,
            36,
            "导演",
            "deck:director",
            "selected" if self.director else "normal",
            13,
            badge="D",
            tooltip="正常倍速下关键事件慢放",
        )
        g.btn(
            971,
            89,
            104,
            36,
            "下一事件",
            "deck:jump",
            n=13,
            badge="J",
            tooltip="暂停在下一处战术事件",
        )
        g.icon_btn(1084, 89, 42, 36, "eye", "deck:focus", tooltip="全景观战 [F9]")
        for t, labels in self.events.items():
            x = 766 + round(480 * t / max(1, len(frames) - 1))
            pg.draw.polygon(s, GOLD, [(x - 4, 298), (x + 4, 298), (x, 304)])
            if abs(g.mouse[0] - x) <= 6 and 291 <= g.mouse[1] <= 325:
                g._set_tooltip(f"第{t}拍 · " + " / ".join(labels), (x, 289))
        live = min(f.after.items(), key=lambda row: row[1][2], default=None)
        if live:
            uid, (_, hp, left) = live
            txt(
                s,
                f"最近  {UNITS[b.decision.team[uid][0]].name} · 余{left}步",
                1244,
                233,
                13,
                RED if left <= 3 else GOLD,
                True,
                "right",
            )
        if self.selected:
            tag, key = self.selected
            if tag == "tower" and key in b.board:
                k = b.board[key]
                shots = [hit for fr in frames[: tick + 1] for hit in fr.shots if hit[0] == key]
                delay = TOWERS[k].interval + int(key in g._play_field.jammed_towers)
                targets = [f"#{i + 1}" for q, i, _, _ in f.shots if q == key]
                detail = (
                    ("每" + str(delay) + "拍 · 本拍 " + (" / ".join(targets) or "未开火"))
                    if k != 3
                    else "人工路障 · 幽影可穿行"
                )
                info = f"{TOWERS[k].name} {key}   命中 {len(shots)}   击杀 {sum(int(v[3]) for v in shots)}   标称伤害 {sum(v[2] for v in shots)}"
                x, y = center(key, g.metrics)
                pg.draw.circle(s, GOLD, (x, y), 20, 2)
                for pos, i, _, _ in f.shots:
                    if pos == key and i in self.tracked:
                        ln(s, GOLD, (x, y), self.tracked[i], 2)
            else:
                uid = key
                unit = b.decision.team[uid]
                received = 0
                for fr in frames[: tick + 1]:
                    life = next((hp for i, _, _, hp in fr.before if i == uid), 0)
                    received += min(life, sum(h[2] for h in fr.shots if h[1] == uid))
                detail = "本拍未在场"
                cell = next((q for i, _, q, _ in f.before if i == uid), None)
                if cell:
                    guns = [
                        (p, k)
                        for p, k in b.board.items()
                        if k != 3
                        and dist(p, cell) <= g.current_modifier.effective_radius(TOWERS[k].radius)
                    ]
                    detail = (
                        "开火前覆盖 "
                        + str(len(guns))
                        + " 座  "
                        + " ".join(TOWERS[k].name for _, k in guns[:3])
                    )
                    for p, _ in guns:
                        pg.draw.circle(s, CYAN, center(p, g.metrics), 17, 1)
                state = "未入场"
                if uid in f.after:
                    _, life, left = f.after[uid]
                    status = dict(f.signals).get(uid, "集结" if uid in f.waiting else "")
                    state = f"{life} 血 · 余 {left} 步" + (f" · {status}" if status else "")
                    trail = unit[1][: len(unit[1]) - left]
                    if len(trail) > 1:
                        dashed_route(s, trail, CYAN, True, g.metrics)
                elif any(h[1] == uid and h[3] for fr in frames[: tick + 1] for h in fr.shots):
                    state = "已击杀"
                elif any(i == uid for fr in frames[: tick + 1] for i, _ in fr.events):
                    state = "已突破"
                info = f"{UNITS[unit[0]].name} #{uid + 1}   {state}   实际损血 {received}"
                if uid in self.tracked:
                    pg.draw.circle(s, CYAN, self.tracked[uid], 18, 2)
            rect(s, "#172435", (764, 432, 484, 52), 4)
            txt(s, info, 777, 448, 14, CYAN, True)
            txt(s, detail, 777, 472, 12, INK, False, "left", 350)
            txt(s, "右键取消追踪", 1236, 472, 12, MUTED, False, "right")
        if not self.selected:
            kills = Counter(q for fr in frames[: tick + 1] for q, i, _, dead in fr.shots if dead)
            entered = {i for fr in frames[: tick + 1] for i, *_ in fr.before}
            detail = f"入场 {len(entered)}   待命 {len(b.decision.team) - len(entered)}"
            if kills:
                detail += "     " + "   ".join(
                    f"{TOWERS[b.board[q]].name}{q} ×{n}" for q, n in kills.most_common(2)
                )
            txt(s, detail, 1006, 585, 12, INK, True, "center", 478)
        label = "  ·  ".join(self.events.get(tick, ()))
        if not label:
            label = "点选敌军或炮塔追踪   /   金色刻度为战术事件"
        txt(s, label, 1006, 672, 13, GOLD if tick in self.events else MUTED, True, "center", 476)
        from .highlights import callouts, spotlight

        if (
            self.director
            and g.speed == 1
            and not self.reduced
            and tick in self.clips
            and not g.paused
        ):
            spotlight(g, self.clips[tick])
        elif not self.reduced and 0.14 < g.frame % 1 < 0.72:
            callouts(g, tick, f)

    def report(self, g):
        s = g.s
        from .analytics import build_wave_analytics
        from .art import tower

        index = self.report_layer
        for n, name in enumerate(REPORTS[1:], 1):
            g.btn(
                764 + (n - 1) * 123,
                497,
                115,
                32,
                "返回路线" if n == index else name,
                f"deck:report{n}",
                "selected" if index == n else "normal",
                13,
                tooltip="实战与备选同步回放 [V]" if n == 4 else name,
            )
        elapsed = g._anim_phase - self.finish_time
        if not index and 0 <= elapsed < 2.6 and not self.reduced:
            from .ceremony import draw_ceremony

            draw_ceremony(g, elapsed)
        if index == 4:
            from .duel_view import draw_duel

            draw_duel(s, g.battle, g.terrain, g._anim_phase - self.compare_start)
            return
        if index in (1, 2):
            count = (
                g.battle.result.leaks
                if index == 2
                else sum(hit[3] for f in g.battle.result.frames for hit in f.shots)
            )
            rect(s, "#121821", (16, 774, 716, 26))
            txt(s, f"{REPORTS[index]}  ·  {count} 名敌军", 374, 787, 14, ORANGE, True, "center")
        ranks = build_wave_analytics(g.history, g.index).ranked_towers
        if index == 3:
            draw_panel(s, (58, 170, 632, 506), style="modal", accent=GOLD)
            draw_icon(s, "crown", 374, 210, 32, GOLD)
            txt(s, "守城功勋", 374, 251, 24, GOLD, True, "center")
            if not self.awards:
                txt(s, "本波尚未获得战勋", 374, 288, 14, MUTED, True, "center")
            for n, (title, hint) in enumerate(self.awards.items()):
                box = pg.Rect(79 + n % 6 * 99, 267 + n // 6 * 24, 94, 22)
                draw_card(s, box, accent=TEAL)
                txt(s, title, *box.center, 13, TEAL, True, "center")
                if box.collidepoint(g.mouse):
                    g._set_tooltip(hint, box.midtop)
            for j, row in enumerate([r for r in ranks if r.stat.damage][:4]):
                y = 321 + 66 * j
                st = row.stat
                draw_card(s, (90, y, 568, 60), accent=GOLD if not j else EDGE)
                tower(s, 129, y + 37, st.tower_id, 18, phase=g._anim_phase)
                txt(s, f"{TOWERS[st.tower_id].name}  {st.cell}", 168, y + 21, 15, INK, True)
                txt(
                    s,
                    f"标称伤害 {st.damage}   ·   击杀 {st.kills}",
                    632,
                    y + 21,
                    14,
                    GOLD if not j else MUTED,
                    True,
                    "right",
                )
                rect(s, EDGE, (168, y + 40, 464, 5), 2)
                rect(
                    s,
                    GOLD if not j else CYAN,
                    (168, y + 40, max(2, int(464 * row.bar_ratio)), 5),
                    2,
                )
            if not ranks or not ranks[0].stat.damage:
                txt(s, "本波炮塔没有造成伤害", 374, 420, 16, MUTED, False, "center")
            if ranks and ranks[0].stat.damage:
                best = ranks[0].stat
                groups = [
                    [v for v in fr.shots if v[0] == best.cell] for fr in g.battle.result.frames
                ]
                peak = max((sum(h[3] for h in group) for group in groups), default=0)
                splash = sum(max(0, len(group) - 1) for group in groups)
                txt(
                    s,
                    f"功勋塔   ·   命中 {sum(map(len, groups))}    溅射 {splash}    单次最高击杀 {peak}",
                    374,
                    615,
                    15,
                    GOLD,
                    True,
                    "center",
                )
            txt(s, "悬停查看战勋条件", 374, 648, 13, MUTED, False, "center")
        elif ranks and ranks[0].stat.damage:
            best = ranks[0].stat
            txt(
                s,
                f"本波最佳   {TOWERS[best.tower_id].name} {best.cell}    标称伤害 {best.damage}   ·   击杀 {best.kills}",
                1006,
                608,
                14,
                GOLD,
                True,
                "center",
            )
        if self.clips:
            clip = max(self.clips.values(), key=lambda c: c.weight)
            txt(s, f"▷  精彩回放   ·   {clip.title}    [J]", 1006, 671, 14, GOLD, True, "center")
        elif self.honors:
            txt(s, "  ·  ".join(self.honors[:3]), 1006, 671, 14, TEAL, True, "center")
