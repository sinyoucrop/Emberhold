"""独立的本地战报浏览器。档案和正在进行的对局各自拥有画布与回放状态。"""

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pygame as pg

if TYPE_CHECKING:
    from .almanac import AlmanacView

from .agent import AI_MODE_LABELS, validate_ai_mode
from .art import (
    BG,
    CYAN,
    EDGE,
    GOLD,
    INK,
    MUTED,
    ORANGE,
    RED,
    TEAL,
    H,
    W,
    background,
    grid_metrics,
    rect,
    txt,
)
from .career import CareerView
from .config import (
    ALL_MAP_SPECS,
    CLASSIC_SPEC,
    DEFAULT_DIFFICULTY,
    DIFFICULTIES,
    DIFFICULTY_LABELS,
    DIFFICULTY_SHORT_LABELS,
    HP,
    get_difficulty_profile,
    get_map_spec,
)
from .game import Game
from .reports import Battle, load, report_folder
from .sandbox import SandboxView
from .saves import AUTOSAVE_SLOT, apply_save, list_saves, load_match, save_match
from .settings import UserSettings, save_settings
from .terrain import build_map, default_map, generate_map
from .title_screen import TitleScreen
from .tutorial import TutorialGuide
from .ui_skin import (
    TYPO,
    draw_button,
    draw_card,
    draw_icon,
    draw_pager,
    draw_panel,
    draw_screen_header,
    draw_tooltip,
)

_DIFF_ACCENT_COLORS: dict[str, str] = {
    "teal": TEAL,
    "cyan": CYAN,
    "orange": ORANGE,
    "red": RED,
}
_DIFF_BTN_STYLES: dict[str, str] = {
    "teal": "selected",
    "cyan": "normal",
    "orange": "gold",
    "red": "danger",
}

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
    """桌面对局。统一托管主菜单、战报档案、生涯与攻防沙盒等独立视图。"""

    archive: "Archive | None" = None
    almanac_view: "AlmanacView | None" = None
    title_screen: TitleScreen | None = None
    career_view: CareerView | None = None
    sandbox_view: SandboxView | None = None
    quit_requested: bool = False

    def __init__(
        self,
        *,
        classic: bool = False,
        seed: int | None = None,
        map_key: str = CLASSIC_SPEC.key,
        ai_mode: str | None = None,
        difficulty: str = DEFAULT_DIFFICULTY,
        muted: bool = False,
        settings: UserSettings | None = None,
        settings_folder: Path | None = None,
        saves_folder: Path | None = None,
        persist_settings: bool = False,
        enable_title: bool = False,
    ):
        self._settings_folder: Path | None = settings_folder
        self._persist_settings: bool = bool(persist_settings)
        self.archive = None
        self.almanac_view = None
        self.title_screen = None
        self.career_view = None
        self.sandbox_view = None
        self.quit_requested = False
        self._return_to_title_after_modal: bool = False
        self._title_backdrop: TitleScreen | None = None
        super().__init__(
            classic=classic,
            seed=seed,
            map_key=map_key,
            ai_mode=ai_mode,
            difficulty=difficulty,
            muted=muted,
            settings=settings,
            saves_folder=saves_folder,
            blueprints_folder=settings_folder,
        )
        self.has_title = bool(enable_title)
        self._on_settings_change = self._persist_user_settings

    def _persist_user_settings(self, new_settings: UserSettings) -> None:
        if self._persist_settings:
            try:
                save_settings(new_settings, folder=self._settings_folder)
            except OSError:
                pass
        if self.title_screen is not None:
            self.title_screen.refresh(settings=new_settings)

    def _refresh_title_if_open(self) -> None:
        if self.title_screen is not None:
            self.title_screen.refresh(
                settings=self.settings,
                saves=list_saves(self._saves_folder),
            )

    @property
    def active(self):
        """返回当前接收输入的顶层视图。关闭子视图时自动恢复下层视图。"""
        if self.archive is not None:
            return self.archive
        if self.almanac_view is not None:
            return self.almanac_view
        if self.sandbox_view is not None:
            return self.sandbox_view
        if self.career_view is not None:
            return self.career_view
        if self.title_screen is not None:
            return self.title_screen
        return self

    def launch(self):
        """执行波次结算并在启用持久化/存档目录时静默刷新自动暂存。"""
        super().launch()
        if not self.end and (self._persist_settings or self._saves_folder is not None):
            self.autosave_if_active()

    def autosave_if_active(self) -> Path | None:
        """若当前有进行中的正式对局（存在布防或历史波次且未终局），写入自动暂存槽位。"""
        if self.end or (not self.board and not self.history):
            return None
        if self.tutorial is not None and self.tutorial.active:
            return None
        try:
            return save_match(self, slot=AUTOSAVE_SLOT, folder=self._saves_folder)
        except (OSError, ValueError):
            return None

    def continue_saved_game(self) -> bool:
        """读取最新有效存档（同时间戳优先自动暂存，其次手动槽位）并进入对局。"""
        valid = [
            item for item in list_saves(self._saves_folder) if item.exists and not item.corrupted
        ]
        if not valid:
            return False
        chosen = max(
            valid,
            key=lambda item: (
                item.saved_at or "",
                1 if item.slot == AUTOSAVE_SLOT else 0,
            ),
        )
        try:
            state = load_match(chosen.slot, folder=self._saves_folder)
        except (OSError, ValueError, FileNotFoundError):
            return False
        apply_save(self, state)
        self.title_screen = None
        self.tutorial = None
        self.toast(f"已继续进度（{self.spec.name} · 第 {self.w + 1} 波）")
        return True

    def open_title(self) -> TitleScreen:
        """打开 1200×808 主菜单；若当前对局有进展且已启用存档则先自动暂存。"""
        if self._persist_settings or self._saves_folder is not None:
            self.autosave_if_active()
        self.modal = ""
        self._settings_modal = None
        self._saves_modal = None
        self.advisor = None
        self._return_to_title_after_modal = False
        self._title_backdrop = None
        self.has_title = True
        self.title_screen = TitleScreen(
            settings=self.settings,
            saves=list_saves(self._saves_folder),
            on_action=self._handle_title_action,
        )
        return self.title_screen

    def open_career(self, folder: Path | None = None) -> CareerView:
        """打开生涯战绩与成就视图。"""
        target_folder = report_folder() if folder is None else folder

        def _close() -> None:
            self.career_view = None
            self._refresh_title_if_open()

        view = CareerView(folder=target_folder, on_close=_close)
        view.pending = False
        self.career_view = view
        return view

    def open_sandbox(self) -> SandboxView:
        """打开三档 AI 攻防沙盒视图。"""

        def _close() -> None:
            self.sandbox_view = None
            self._refresh_title_if_open()

        view = SandboxView(
            map_key=self.map_key,
            difficulty=self.difficulty,
            on_close=_close,
            muted=self.audio.muted,
        )
        view.audio.set_volume(self.settings.volume)
        view.pending = False
        self.sandbox_view = view
        return view

    def open_almanac(
        self,
        *,
        return_to_title: bool = False,
        initial_tab: str = "towers",
        initial_index: int = 0,
    ) -> "AlmanacView":
        """打开 PvZ 风格动态战术图鉴，支持从主菜单或对局内任意阶段进入并原路返回。"""
        from .almanac import AlmanacView

        def _close() -> None:
            self.almanac_view = None
            if return_to_title:
                if self.title_screen is None:
                    self.open_title()
                else:
                    self._refresh_title_if_open()

        view = AlmanacView(
            on_close=_close,
            audio=self.audio,
            initial_tab=initial_tab,
            initial_index=initial_index,
        )
        view.pending = False
        self.almanac_view = view
        return view

    def start_tutorial(self) -> TutorialGuide:
        """在经典灰壁关隘第 1 波启动 4 步可随时跳过的新手教程。"""
        self.reset(
            classic=True,
            map_key=CLASSIC_SPEC.key,
            difficulty=DEFAULT_DIFFICULTY,
            ai_mode=None,
        )
        self.overlay_mode = 0
        self.tool = 1
        self.title_screen = None
        self.modal = ""
        self._return_to_title_after_modal = False
        self._title_backdrop = None

        def _on_finish(skipped: bool) -> None:
            self.settings = replace(self.settings, tutorial_seen=True)
            self._persist_user_settings(self.settings)
            if skipped:
                self.toast("已跳过新手教程，可随时从主界面重新体验")
            else:
                self.toast("新手教程完成！可继续本局或点击「地图/重开」开始新征程")

        self.tutorial = TutorialGuide(on_finish=_on_finish)
        return self.tutorial

    def _handle_title_action(self, action: str) -> None:
        if action == "continue":
            self.continue_saved_game()
        elif action == "new_game":
            self._title_backdrop = self.title_screen
            self._return_to_title_after_modal = True
            self.title_screen = None
            self.tutorial = None
            self._modal_map_key = self.spec.key
            self._modal_difficulty = self.difficulty
            self._modal_ai_mode = self.ai_mode
            self.modal = "new"
        elif action == "tutorial":
            self.start_tutorial()
        elif action == "almanac":
            self.open_almanac(return_to_title=True)
        elif action == "sandbox":
            self.open_sandbox()
        elif action == "archive":
            self.archive = Archive(self, report_folder())
        elif action == "career":
            self.open_career()
        elif action == "settings":
            self._title_backdrop = self.title_screen
            self._return_to_title_after_modal = True
            self.title_screen = None
            self._open_settings_modal()
        elif action == "quit":
            self.quit_requested = True

    def _close_settings_modal(self) -> None:
        super()._close_settings_modal()
        if self._return_to_title_after_modal:
            self._return_to_title_after_modal = False
            self._title_backdrop = None
            self.open_title()

    def _restore_title_if_modal_cancelled(self) -> None:
        if self._return_to_title_after_modal and self.modal == "":
            self._return_to_title_after_modal = False
            self._title_backdrop = None
            self.open_title()

    def draw(self):
        if (
            self.modal == "settings"
            and self._return_to_title_after_modal
            and self._title_backdrop is not None
        ):
            self.s.blit(self._title_backdrop.draw(), (0, 0))
            if self._settings_modal is None:
                self._open_settings_modal()
            if self._settings_modal is not None:
                self._settings_modal.draw(self.s, self.mouse)
                self.buttons = list(self._settings_modal.buttons)
            return self.s
        if (
            self.modal == "new"
            and self._return_to_title_after_modal
            and self._title_backdrop is not None
        ):
            self.s.blit(self._title_backdrop.draw(), (0, 0))
            self.overlay()
            if self._hover_tooltip is not None:
                tip_text, tip_anchor = self._hover_tooltip
                draw_tooltip(self.s, tip_text, tip_anchor)
            return self.s
        return super().draw()

    def header(self):
        """在游戏标题旁加入档案入口（留足左右呼吸间距且不裁切文字），弹窗与推演期间禁用。"""
        super().header()
        self.btn(
            160,
            16,
            78,
            40,
            "档案",
            "archive",
            n=14,
            icon="archive",
            enabled=not self.pending,
            tooltip="本地战报档案 [F2]",
        )

    def action(self, a):
        """支持档案、动态图鉴（含直达条目）、主界面与对局规则的统一分发。"""
        if a in ("reset_random", "reset_classic") and self._return_to_title_after_modal:
            self._return_to_title_after_modal = False
            self._title_backdrop = None
            super().action(a)
            return
        if a == "archive":
            if not self.modal and not self.pending and not self.advisor:
                self.archive = Archive(self, report_folder())
        elif a == "almanac" or (isinstance(a, str) and a.startswith("almanac:")):
            if not self.pending and not self.advisor and self.modal in ("", "help"):
                self.modal = ""
                if isinstance(a, str) and a.startswith("almanac:"):
                    parts = a.split(":", 2)
                    view = self.open_almanac(return_to_title=False)
                    if len(parts) == 3:
                        view.select_entry(parts[1], parts[2])
                else:
                    idx = (
                        self.tool
                        if (self.prep and isinstance(self.tool, int) and 0 <= self.tool < 4)
                        else 0
                    )
                    self.open_almanac(
                        return_to_title=False, initial_tab="towers", initial_index=idx
                    )
        elif a == "title":
            if not self.modal and not self.pending and not self.advisor:
                self.open_title()
        else:
            super().action(a)
            self._restore_title_if_modal_cancelled()

    def click(self, button):
        super().click(button)
        self._restore_title_if_modal_cancelled()

    def key(self, k):
        """F2 打开档案。"""
        if k == pg.K_F2:
            self.action("archive")
        else:
            super().key(k)
            self._restore_title_if_modal_cancelled()


class Archive(Game):
    """借用 Game 的战报绘制和回放控件，只分发白名单内的查看操作。"""

    def __init__(self, live: DesktopGame, folder: Path):
        """扫描本地目录，缺失时显示空列表，单个无效战报不会阻止查看其余记录。"""
        super().__init__(
            classic=True,
            muted=live.audio.muted,
            ai_mode=live.ai_mode,
            difficulty=live.difficulty,
            settings=live.settings,
        )
        self.live = live
        self.audio = live.audio
        self.mode = "library"
        self.digits = ""
        self.error = ""
        self.target: tuple[bool, int | None] | None = None
        self._confirm_card_rect: pg.Rect | None = None
        self.target_map: str = live.map_key
        self.target_difficulty: str = live.difficulty
        self.target_ai_mode: str = live.ai_mode
        self.seed_map: str = live.map_key
        self.seed_difficulty: str = live.difficulty
        self.seed_ai_mode: str = live.ai_mode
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
        """按存档地图、难度、AI 档位与岩石重建底图，保留原始词条和帧，不从种子推测旧版地形。"""
        first, last = history[0], history[-1]
        spec = get_map_spec(first.map_key, first.difficulty)
        self.history = history
        self.hp = last.hp - last.result.damage
        self.seed = first.seed
        self.map_key = spec.key
        self.difficulty = spec.difficulty
        self.ai_mode = validate_ai_mode(first.ai_mode)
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
        difficulty = self.seed_difficulty if typed else self.difficulty
        ai_mode = self.seed_ai_mode if typed else self.ai_mode
        spec = get_map_spec(map_key, difficulty)
        if not typed and self.classic:
            self.target = (True, None)
            self.target_map = spec.key
            self.target_difficulty = spec.difficulty
            self.target_ai_mode = ai_mode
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
                self.target_ai_mode = ai_mode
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
                    ai_mode=self.target_ai_mode,
                )
                self.live.archive = None
                self.live.title_screen = None
                self.live.tutorial = None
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
            self.live._refresh_title_if_open()
        elif self.mode == "library":
            self.error = ""
            if a in ("older", "newer"):
                self._page(self.page + (1 if a == "older" else -1))
            elif a == "toggle_seed_map":
                keys = [spec.key for spec in ALL_MAP_SPECS]
                self.seed_map = keys[(keys.index(self.seed_map) + 1) % len(keys)]
            elif a == "toggle_seed_difficulty":
                self.seed_difficulty = DIFFICULTIES[
                    (DIFFICULTIES.index(self.seed_difficulty) + 1) % len(DIFFICULTIES)
                ]
                self.seed_ai_mode = get_difficulty_profile(self.seed_difficulty).ai_mode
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

    def wheel(self, delta: int) -> None:
        """响应鼠标滚轮翻页（正值向上翻新页，负值向下翻旧页）。"""
        if self.target is None and self.mode == "library":
            if delta > 0:
                self.action("newer")
            elif delta < 0:
                self.action("older")

    def click(self, button):
        """确认框和列表拦截底层棋盘、进度条点击；支持滚轮翻页与确认框外部点击关闭。"""
        if self.target is None and self.mode != "library":
            super().click(button)
        elif self.target is None and self.mode == "library" and button in (4, 5):
            self.wheel(1 if button == 4 else -1)
        elif button == 1:
            for area, key in self.buttons:
                if area.collidepoint(self.mouse):
                    self.action(key)
                    return
            if (
                self.target is not None
                and self._confirm_card_rect is not None
                and not self._confirm_card_rect.collidepoint(self.mouse)
            ):
                self.action("cancel")
        elif button == 3:
            self.key(pg.K_ESCAPE)

    def _is_allowed_btn(self, key) -> bool:
        return (
            key in PLAYBACK
            or (self.advisor and key in {"replan", "back", "forward"})
            or key in {"list", "challenge", "close", "cancel", "confirm"}
            or self.mode == "library"
        )

    def btn(
        self,
        x,
        y,
        w,
        h,
        title,
        key,
        style="normal",
        n=16,
        enabled=True,
        *,
        icon=None,
        badge=None,
        badge_color=None,
        selected=False,
        tooltip="",
    ):
        """复用现有触感按钮样式，隐藏对局编辑、重试和开战入口。"""
        if self._is_allowed_btn(key):
            super().btn(
                x,
                y,
                w,
                h,
                title,
                key,
                style,
                n,
                enabled,
                icon=icon,
                badge=badge,
                badge_color=badge_color,
                selected=selected,
                tooltip=tooltip,
            )

    def icon_btn(
        self,
        x,
        y,
        w,
        h,
        icon,
        key,
        *,
        style="normal",
        enabled=True,
        selected=False,
        badge=None,
        icon_size=None,
        tooltip="",
    ):
        """按只读白名单绘制图标按钮。"""
        if self._is_allowed_btn(key):
            super().icon_btn(
                x,
                y,
                w,
                h,
                icon,
                key,
                style=style,
                enabled=enabled,
                selected=selected,
                badge=badge,
                icon_size=icon_size,
                tooltip=tooltip,
            )

    def header(self):
        """沿用回放生命和金币，标明只读状态。"""
        super().header()
        txt(self.s, "只读回放", 916, 36, 16, GOLD, True, "center")
        if not self.advisor:
            self.btn(996, 16, 180, 40, "档案列表", "list", n=15, icon="archive", badge="Esc")

    def action_panel(self):
        """战报下方提供同图新局，保留逐拍播放及统计入口，以统一卡片样式覆盖状态条。"""
        super().action_panel()
        if self.mode == "report":
            # 旧战报只记录最终方案和推演总数，无法还原各个搜索阶段。
            draw_card(self.s, (758, 404, 404, 30), accent=TEAL, stripe=True, radius=8)
            txt(self.s, "历史记录 · 已核验实战与备选", 772, 419, TYPO["caption"], TEAL, True)
            if self.end and self.index == len(self.history) - 1:
                draw_card(self.s, (758, 626, 404, 42), accent=GOLD, stripe=True, radius=9)
                title = (
                    f"{self.spec.name} · 经典"
                    if self.classic
                    else f"{self.spec.name} #{self.seed}"
                    if self.seed is not None
                    else f"{self.spec.name} · 自定义"
                )
                txt(
                    self.s,
                    f"{title}  ·  历史战报",
                    960,
                    647,
                    TYPO["body"],
                    GOLD,
                    True,
                    "center",
                    380,
                    ellipsis=True,
                )
            self.btn(744, 716, 192, 68, "返回对局", "close", n=16, icon="home")
            self.btn(948, 716, 228, 68, "同图挑战", "challenge", "main", 18, icon="flag")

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
            self._hover_tooltip = None
            shade = pg.Surface((W, H), pg.SRCALPHA)
            shade.fill((4, 10, 17, 205))
            self.s.blit(shade, (0, 0))
            self._confirm_card_rect = draw_panel(
                self.s, (309, 266, 582, 266), style="modal", accent=GOLD
            )
            target_spec = get_map_spec(self.target_map, self.target_difficulty)
            name = (
                f"{target_spec.name}（经典图）"
                if self.target[0]
                else f"{target_spec.name} #{self.target[1]}"
            )
            txt(self.s, f"开始 {name}？", 600, 322, 24, INK, True, "center", 544)
            expected_ai = get_difficulty_profile(self.target_difficulty).ai_mode
            meta = DIFFICULTY_LABELS[self.target_difficulty]
            if self.target_ai_mode != expected_ai:
                meta += f"  ·  AI：{AI_MODE_LABELS[self.target_ai_mode]}"
            txt(self.s, meta, 600, 364, 16, GOLD, True, "center", 544)
            txt(self.s, "将替换当前对局，从第 1 波开始", 600, 400, 15, MUTED, False, "center", 544)
            self.btn(370, 444, 220, 52, "取消", "cancel", n=15, icon="close", badge="Esc")
            self.btn(610, 444, 220, 52, "开始挑战", "confirm", "main", 16, icon="flag")
        else:
            self._confirm_card_rect = None
        if self._hover_tooltip is not None:
            tip_text, tip_anchor = self._hover_tooltip
            draw_tooltip(self.s, tip_text, tip_anchor)
        return self.s

    def _library(self):
        """按文件名倒序列出本页战报：统一 72px 顶栏、整行可点、页码指示与滚轮翻页。"""
        s = self.s
        self.buttons = []
        self._hover_tooltip = None
        s.fill(BG)
        header_btns = draw_screen_header(
            s,
            "战报档案",
            chips=[(f"{len(self.files)} 份", GOLD)],
            mouse=self.mouse,
            height=72,
            back_action="close",
            back_label="返回",
            back_badge="Esc",
        )
        self.buttons.extend(header_btns)
        for x, title in [(68, "时间"), (348, "地图"), (560, "结果"), (705, "逐波炉心")]:
            txt(s, title, x, 106, TYPO["caption"], MUTED, True)
        if not self.files:
            draw_panel(s, (340, 248, 520, 164), style="card", accent=TEAL)
            draw_icon(s, "archive", 600, 302, 34, MUTED)
            txt(s, "暂无本地战报", 600, 356, TYPO["h1"] - 2, INK, True, "center")
        for i, (file, history) in enumerate(self.rows):
            y = 128 + i * 74
            row_rect = pg.Rect(44, y, 1112, 64)
            valid = bool(history)
            row_hover = valid and row_rect.collidepoint(self.mouse)
            draw_card(s, row_rect, hover=row_hover, enabled=valid, accent=TEAL, radius=10)
            try:
                name = datetime.strptime(file.stem, "%Y%m%d-%H%M%S-%f").strftime(
                    "%Y-%m-%d  %H:%M:%S"
                )
            except ValueError:
                name = file.stem
            txt(s, name, 68, y + 32, TYPO["body"], INK if valid else MUTED, maxw=255, ellipsis=True)
            if not valid:
                txt(s, "文件损坏", 348, y + 32, TYPO["body"], RED, True)
                continue
            self.buttons.append((row_rect, i))
            first, last = history[0], history[-1]
            spec = get_map_spec(first.map_key, first.difficulty)
            diff_tag = (
                f" · {DIFFICULTY_SHORT_LABELS[first.difficulty]}"
                if first.difficulty != DEFAULT_DIFFICULTY
                else ""
            )
            map_name = (
                f"{spec.name} · 经典{diff_tag}"
                if first.rocks is None
                else f"{spec.name} · 自定义{diff_tag}"
                if first.seed is None
                else f"{spec.name} #{first.seed}{diff_tag}"
            )
            txt(s, map_name, 348, y + 32, TYPO["body"] + 1, GOLD, True, maxw=200, ellipsis=True)
            hp = last.hp - last.result.damage
            result = "失守" if not hp else "通关" if len(history) == len(spec.budget) else "未完"
            txt(
                s,
                f"{result}  ·  {len(history)} 波",
                560,
                y + 32,
                TYPO["body"] + 1,
                RED if not hp else TEAL,
                True,
            )
            for j, b in enumerate(history):
                left = b.hp - b.result.damage
                x = 705 + j * 42
                txt(s, left, x + 16, y + 25, TYPO["body"] - 1, INK, True, "center")
                rect(s, EDGE, (x, y + 42, 32, 5), 2)
                hp_bar_col = TEAL if left > HP * 0.35 else (GOLD if left > 0 else RED)
                rect(s, hp_bar_col, (x, y + 42, round(32 * left / max(1, HP)), 5), 2)
            draw_button(
                s,
                (1024, y + 11, 114, 42),
                "回放",
                style="selected" if row_hover else "normal",
                hover=row_hover,
                icon="play",
                font_size=TYPO["body"],
            )
        total_pages = max(1, (len(self.files) + PAGE_SIZE - 1) // PAGE_SIZE)
        pager_btns = draw_pager(
            s,
            (44, 592, 344, 40),
            self.page,
            total_pages,
            mouse=self.mouse,
            prev_key="newer",
            next_key="older",
            prev_label="上页",
            next_label="下页",
        )
        self.buttons.extend(pager_btns)
        if self.error:
            txt(s, self.error, 1156, 612, TYPO["body"], RED, True, "right")
        draw_panel(s, (44, 658, 1112, 108), style="panel", accent=GOLD)
        draw_icon(s, "flag", 78, 712, 22, GOLD)
        txt(s, "种子挑战", 102, 712, TYPO["h2"] + 1, INK, True)
        seed_spec = get_map_spec(self.seed_map, self.seed_difficulty)
        self.btn(
            218,
            687,
            118,
            50,
            seed_spec.name[:2],
            "toggle_seed_map",
            n=15,
            icon="map",
            tooltip="点击切换挑战地图",
        )
        seed_profile = get_difficulty_profile(self.seed_difficulty)
        seed_accent = _DIFF_ACCENT_COLORS[seed_profile.accent]
        seed_idx = DIFFICULTIES.index(self.seed_difficulty)
        self.btn(
            346,
            687,
            132,
            50,
            DIFFICULTY_SHORT_LABELS[self.seed_difficulty],
            "toggle_seed_difficulty",
            _DIFF_BTN_STYLES[seed_profile.accent],
            n=15,
            icon="sword",
            tooltip=f"点击循环切换难度：{seed_profile.label}（{AI_MODE_LABELS[seed_profile.ai_mode]}）",
        )
        # 按钮下方微型四档进度槽，与新局弹窗四档难度条视觉呼应
        rect(s, "#0d1621", (348, 742, 128, 4), 2)
        fill_w = round(128 * (seed_idx + 1) / len(DIFFICULTIES))
        rect(s, seed_accent, (348, 742, fill_w, 4), 2)
        rect(s, BG, (490, 687, 444, 50), 9)
        rect(s, GOLD if self.digits else EDGE, (490, 687, 444, 50), 9, 1)
        txt(
            s,
            f"#  {self.digits}" if self.digits else "直接键入 1–9 位种子",
            510,
            712,
            TYPO["body"] + 1,
            GOLD if self.digits else MUTED,
            bool(self.digits),
            maxw=408,
            ellipsis=True,
        )
        self.btn(
            946,
            687,
            190,
            50,
            "挑战",
            "seed",
            "main",
            16,
            icon="flag",
            badge="Enter",
            enabled=bool(self.digits),
            tooltip="按所选地图与难度发起种子新局",
        )
