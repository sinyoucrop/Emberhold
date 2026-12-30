"""独立的本地战报浏览器。档案和正在进行的对局各自拥有画布与回放状态。"""

from datetime import datetime
from pathlib import Path

import pygame as pg

from .art import (
    BG,
    EDGE,
    GOLD,
    INK,
    MUTED,
    PANEL,
    RED,
    TEAL,
    H,
    W,
    background,
    emblem,
    grid_metrics,
    rect,
    txt,
)
from .config import ALL_MAP_SPECS, DEFAULT_DIFFICULTY, DIFFICULTY_LABELS, HP, get_map_spec
from .game import Game
from .reports import Battle, load, report_folder
from .terrain import build_map, default_map, generate_map

PAGE_SIZE = 6
DIGITS = {pg.K_0 + i: str(i) for i in range(10)}
DIGITS.update({getattr(pg, f"K_KP{i}"): str(i) for i in range(10)})
PLAYBACK = {
    "advisor",
    "stats",
    "prev",
    "next",
    "quitmodal",
    "compare",
    "replay",
    "pause",
    "speed",
    "skip",
    "left",
    "right",
    "mute",
}


class DesktopGame(Game):
    """桌面对局。打开档案时将事件和时间推进交给独立视图。"""

    archive: "Archive | None" = None

    @property
    def active(self) -> Game:
        """返回当前接收输入的视图。关闭档案时恢复原局。"""
        return self.archive or self

    def header(self):
        """在游戏标题旁加入档案入口，弹窗与推演期间禁用。"""
        super().header()
        self.btn(193, 16, 64, 40, "档案 F2", "archive", n=13, enabled=not self.pending)

    def action(self, a):
        """从非弹窗状态打开档案，其他操作沿用对局规则。"""
        if a == "archive":
            if not self.modal and not self.pending:
                self.archive = Archive(self, report_folder())
        else:
            super().action(a)

    def key(self, k):
        """F2 打开档案。"""
        if k == pg.K_F2:
            self.action("archive")
        else:
            super().key(k)


class Archive(Game):
    """借用 Game 的战报绘制和回放控件，只分发白名单内的查看操作。"""

    def __init__(self, live: DesktopGame, folder: Path):
        """扫描本地目录，缺失时显示空列表，单个无效战报不会阻止查看其余记录。"""
        super().__init__(classic=True, muted=live.audio.muted)
        self.live = live
        self.audio = live.audio
        self.mode = "library"
        self.digits = ""
        self.error = ""
        self.target: tuple[bool, int | None] | None = None
        self.target_map: str = live.map_key
        self.target_difficulty: str = live.difficulty
        self.seed_map: str = live.map_key
        try:
            self.files = sorted(
                (p for p in folder.glob("*.json") if p.is_file() and not p.is_symlink()),
                reverse=True,
            )
        except OSError:
            self.files = []
            self.error = "无法访问战报目录"
        self.page = 0
        self.rows: list[tuple[Path, list[Battle]]] = []
        self._page(0)

    def _page(self, page: int):
        """仅校验当前页的文件，避免每帧读取磁盘。"""
        self.page = max(0, min(page, (len(self.files) - 1) // PAGE_SIZE))
        start = self.page * PAGE_SIZE
        self.rows = []
        for file in self.files[start : start + PAGE_SIZE]:
            try:
                history = load(file)
            except (OSError, ValueError, RecursionError):
                history = []
            self.rows.append((file, history))

    def _open(self, history: list[Battle]):
        """按存档地图、难度与岩石重建底图，保留原始词条和帧，不从种子推测旧版地形。"""
        first, last = history[0], history[-1]
        spec = get_map_spec(first.map_key, first.difficulty)
        self.history = history
        self.hp = last.hp - last.result.damage
        self.seed = first.seed
        self.map_key = spec.key
        self.difficulty = spec.difficulty
        self.classic = first.rocks is None
        self.terrain = (
            default_map(spec) if self.classic else build_map(first.rocks, seed=self.seed, spec=spec)
        )
        self.metrics = grid_metrics(spec.size)
        self.bg = background(self.terrain)
        self.report(len(history) - 1)

    def _challenge(self, *, typed: bool = False):
        """先验证当前生成器能否还原地形。失败时保留原局，旧版自定义地图仍可查看。"""
        map_key = self.seed_map if typed else self.map_key
        difficulty = self.live.difficulty if typed else self.difficulty
        spec = get_map_spec(map_key, difficulty)
        if not typed and self.classic:
            self.target = (True, None)
            self.target_map = spec.key
            self.target_difficulty = spec.difficulty
            return
        seed = int(self.digits) if typed else self.seed
        if seed is not None:
            try:
                terrain = generate_map(seed, spec=spec)
            except ValueError:
                self.error = "此种子无法生成合法地图"
                self.mode = "library"
                return
            if typed or terrain.rocks == self.terrain.rocks:
                self.target = (False, seed)
                self.target_map = spec.key
                self.target_difficulty = spec.difficulty
                return
        self.error = "此战报的地图无法用当前种子还原，仅支持回放"
        self.mode = "library"

    def launch(self):
        """禁止档案视图启动战斗或写入战报。"""
        raise RuntimeError("历史战报仅供回放")

    def action(self, a):
        """只在确认新局时重置原局。其他操作仅影响档案视图。"""
        if self.target is not None:
            if a == "cancel":
                self.target = None
            elif a == "confirm":
                classic, seed = self.target
                self.live.reset(
                    classic=classic,
                    seed=seed,
                    map_key=self.target_map,
                    difficulty=self.target_difficulty,
                )
                self.live.archive = None
            return
        if self.advisor:
            # 复盘面板的 close 只返回战报，不能直接关闭档案或触发同图挑战。
            self.advisor_action(a)
            return
        if self.modal:
            if a in {"stats", "prev", "next", "quitmodal"}:
                super().action(a)
            return
        if a == "close":
            self.live.archive = None
        elif self.mode == "library":
            self.error = ""
            if a in ("older", "newer"):
                self._page(self.page + (1 if a == "older" else -1))
            elif a == "toggle_seed_map":
                keys = [spec.key for spec in ALL_MAP_SPECS]
                self.seed_map = keys[(keys.index(self.seed_map) + 1) % len(keys)]
            elif isinstance(a, int) and 0 <= a < len(self.rows) and self.rows[a][1]:
                self._open(self.rows[a][1])
            elif a == "seed" and self.digits:
                self._challenge(typed=True)
        elif a == "list":
            self.mode = "library"
        elif a == "challenge":
            self._challenge()
        elif a in PLAYBACK:
            super().action(a)

    def key(self, k):
        """列表可直接输入数字，确认框用回车或 Esc。回放按 Esc 返回列表。"""
        if self.target is not None:
            if k == pg.K_ESCAPE:
                self.action("cancel")
            elif k in (pg.K_RETURN, pg.K_KP_ENTER):
                self.action("confirm")
        elif self.modal:
            super().key(k)
        elif k == pg.K_F2:
            self.action("close")
        elif k == pg.K_ESCAPE:
            self.action("close" if self.mode == "library" else "list")
        elif self.mode == "library":
            if k in DIGITS and len(self.digits) < 9:
                self.digits += DIGITS[k]
            elif k == pg.K_BACKSPACE:
                self.digits = self.digits[:-1]
            elif k in (pg.K_RETURN, pg.K_KP_ENTER):
                self.action("seed")
            elif k in (pg.K_LEFT, pg.K_RIGHT):
                self.action("newer" if k == pg.K_LEFT else "older")
        elif k == pg.K_SPACE and self.mode == "report":
            self.action("replay")
        else:
            super().key(k)

    def click(self, button):
        """确认框和列表拦截底层棋盘、进度条点击。"""
        if self.target is None and self.mode != "library":
            super().click(button)
        elif button == 1:
            for area, key in self.buttons:
                if area.collidepoint(self.mouse):
                    self.action(key)
                    break
        elif button == 3:
            self.key(pg.K_ESCAPE)

    def btn(self, x, y, w, h, title, key, style="normal", n=16, enabled=True):
        """复用现有按钮样式，隐藏对局编辑、重试和开战入口。"""
        if (
            key in PLAYBACK
            or (self.advisor and key in {"replan", "back", "forward"})
            or key in {"list", "challenge", "close", "cancel", "confirm"}
            or self.mode == "library"
        ):
            super().btn(x, y, w, h, title, key, style, n, enabled)

    def header(self):
        """沿用回放生命和金币，标明只读状态。"""
        super().header()
        txt(self.s, "只读回放", 915, 36, 17, GOLD, True, "center")
        if not self.advisor:
            self.btn(993, 16, 183, 40, "档案列表   Esc", "list")

    def action_panel(self):
        """战报下方提供同图新局，保留逐拍播放及统计入口。"""
        super().action_panel()
        if self.mode == "report":
            # 旧战报只记录最终方案和推演总数，无法还原各个搜索阶段。
            rect(self.s, PANEL, (759, 416, 401, 26))
            txt(self.s, "历史记录   /   已核验实战与备选伤害", 766, 429, 14, TEAL)
            if self.end and self.index == len(self.history) - 1:
                rect(self.s, PANEL, (758, 630, 402, 44))
                title = (
                    f"{self.spec.name}·经典"
                    if self.classic
                    else f"{self.spec.name} #{self.seed}"
                    if self.seed is not None
                    else f"{self.spec.name}·自定义"
                )
                txt(self.s, f"{title}    ·    历史战报", 960, 652, 16, GOLD, True, "center", 382)
            self.btn(744, 718, 192, 66, "返回当前对局", "close")
            self.btn(948, 718, 228, 66, "同图挑战", "challenge", "main", 18)

    def update(self, dt):
        """确认期间暂停回放计时。"""
        if self.target is None:
            super().update(dt)

    def draw(self):
        """绘制列表或只读回放，并将确认框设为唯一可交互层。"""
        if self.mode == "library":
            self._library()
        else:
            super().draw()
        if self.target is not None:
            self.buttons = []
            shade = pg.Surface((W, H), pg.SRCALPHA)
            shade.fill((4, 10, 17, 205))
            self.s.blit(shade, (0, 0))
            rect(self.s, PANEL, (309, 275, 582, 258), 18)
            target_spec = get_map_spec(self.target_map)
            name = (
                f"{target_spec.name}（经典图）"
                if self.target[0]
                else f"{target_spec.name} #{self.target[1]}"
            )
            txt(self.s, f"在{name}开始新局？", 600, 337, 25, INK, True, "center")
            txt(
                self.s,
                "当前对局将被替换。按现行规则从第一波开始。",
                600,
                391,
                17,
                MUTED,
                False,
                "center",
            )
            self.btn(370, 438, 220, 52, "取消   Esc", "cancel")
            self.btn(610, 438, 220, 52, "开始挑战", "confirm", "main")
        return self.s

    def _library(self):
        """按文件名倒序列出本页战报，生命条显示各波结算后的剩余生命。"""
        s = self.s
        self.buttons = []
        s.fill(BG)
        emblem(s, 67, 59, 31)
        txt(s, "战报档案", 118, 47, 29, INK, True)
        txt(s, f"本地记录  /  {len(self.files)} 份", 119, 80, 15, MUTED)
        self.btn(970, 35, 186, 48, "返回当前对局   F2", "close")
        for x, title in [(68, "保存时间"), (355, "地图"), (548, "结果"), (705, "逐波剩余生命")]:
            txt(s, title, x, 131, 15, MUTED, True)
        if not self.files:
            txt(s, "暂无本地战报", 600, 325, 26, INK, True, "center")
            txt(s, "完成一局后，战报会自动出现在这里。", 600, 370, 17, MUTED, False, "center")
        for i, (file, history) in enumerate(self.rows):
            y = 158 + i * 72
            rect(s, PANEL, (44, y, 1112, 64), 10)
            try:
                name = datetime.strptime(file.stem, "%Y%m%d-%H%M%S-%f").strftime(
                    "%Y-%m-%d   %H:%M:%S"
                )
            except ValueError:
                name = file.stem
            txt(s, name, 68, y + 32, 17, INK, maxw=255)
            if not history:
                txt(s, "文件损坏或版本不兼容", 355, y + 32, 16, RED)
                continue
            first, last = history[0], history[-1]
            spec = get_map_spec(first.map_key, first.difficulty)
            diff_tag = (
                f"·{DIFFICULTY_LABELS[first.difficulty][:2]}"
                if first.difficulty != DEFAULT_DIFFICULTY
                else ""
            )
            name = (
                f"{spec.name}·经典{diff_tag}"
                if first.rocks is None
                else f"{spec.name}·自定义{diff_tag}"
                if first.seed is None
                else f"{spec.name} #{first.seed}{diff_tag}"
            )
            txt(s, name, 355, y + 32, 17, GOLD, True, maxw=185)
            hp = last.hp - last.result.damage
            result = "失守" if not hp else "通关" if len(history) == len(spec.budget) else "未完"
            txt(
                s, f"{result}  ·  {len(history)} 波", 548, y + 32, 17, RED if not hp else TEAL, True
            )
            for j, b in enumerate(history):
                left = b.hp - b.result.damage
                x = 705 + j * 42
                txt(s, left, x + 16, y + 25, 15, INK, True, "center")
                rect(s, EDGE, (x, y + 42, 32, 5), 2)
                rect(s, TEAL if left > 10 else GOLD, (x, y + 42, round(32 * left / HP), 5), 2)
            self.btn(1000, y + 11, 134, 42, "查看战报", i)
        self.btn(44, 607, 112, 40, "上一页  ←", "newer", n=14, enabled=self.page > 0)
        self.btn(
            168,
            607,
            112,
            40,
            "下一页  →",
            "older",
            n=14,
            enabled=(self.page + 1) * PAGE_SIZE < len(self.files),
        )
        txt(
            s,
            self.error or "只读回放不会影响当前对局",
            1156,
            627,
            16,
            RED if self.error else MUTED,
            False,
            "right",
        )
        rect(s, PANEL, (44, 676, 1112, 94), 12)
        txt(s, "种子挑战", 68, 711, 21, INK, True)
        txt(s, "直接键入数字，按退格键修改。", 68, 741, 15, MUTED)
        seed_spec = get_map_spec(self.seed_map)
        self.btn(390, 698, 176, 50, f"地图：{seed_spec.name}", "toggle_seed_map", n=15)
        rect(s, BG, (582, 698, 341, 50), 8)
        txt(
            s,
            f"#  {self.digits}" if self.digits else "输入地图种子（最多 9 位）",
            603,
            723,
            17,
            GOLD if self.digits else MUTED,
        )
        self.btn(940, 698, 194, 50, "新局挑战   Enter", "seed", "main", enabled=bool(self.digits))
