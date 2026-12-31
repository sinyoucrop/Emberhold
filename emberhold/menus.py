"""极简触感风格的系统设置与存档管理弹窗（基于 Kenney CC0 皮肤与悬停提示）。"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, is_dataclass, replace
from typing import Any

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
    txt,
)
from .config import CLASSIC_SPEC, HP, get_difficulty_profile, get_map_spec
from .ui_skin import (
    TYPO,
    draw_badge,
    draw_button,
    draw_card,
    draw_icon,
    draw_icon_button,
    draw_modal_shell,
    draw_panel,
    draw_slider,
    draw_toggle,
    draw_tooltip,
    slider_value_from_x,
)

try:
    from .saves import AUTOSAVE_SLOT, MANUAL_SLOTS
except ImportError:
    AUTOSAVE_SLOT = "autosave"
    MANUAL_SLOTS = ("slot_1", "slot_2", "slot_3")

ALL_SLOTS: tuple[str, ...] = (AUTOSAVE_SLOT, *MANUAL_SLOTS)
SLOT_TITLES: dict[str, str] = {
    AUTOSAVE_SLOT: "自动暂存",
    MANUAL_SLOTS[0]: "存档位 1",
    MANUAL_SLOTS[1]: "存档位 2",
    MANUAL_SLOTS[2]: "存档位 3",
}
_SHORT_MAP_NAMES: dict[str, str] = {
    CLASSIC_SPEC.key: "灰壁",
    "citadel": "中庭",
}
_DIFF_ACCENT_COLORS: dict[str, str] = {
    "teal": TEAL,
    "cyan": CYAN,
    "orange": ORANGE,
    "red": RED,
}
_SHORT_AI_NAMES: dict[str, str] = {
    "basic": "基础AI",
    "standard": "标准AI",
    "tactical": "协同AI",
}

SPEED_OPTIONS: tuple[tuple[float, str], ...] = (
    (0.5, "0.5×"),
    (1.0, "1×"),
    (2.0, "2×"),
    (4.0, "4×"),
)
OVERLAY_OPTIONS: tuple[tuple[int, str], ...] = (
    (0, "关闭"),
    (1, "热力图"),
    (2, "热力+路"),
)
TOGGLE_ROWS: tuple[tuple[str, str, str, str], ...] = (
    ("show_damage_numbers", "浮动伤害", "sword", "命中敌军时显示跳字伤害"),
    ("show_coords", "坐标标尺", "map", "棋盘边缘突出行列编号"),
    ("high_contrast", "高对比轮廓", "shield", "增强防塔、敌军与射程边缘"),
)


@dataclass
class _FallbackSettings:
    """当 emberhold.settings 尚未落盘时使用的契约等价默认设置结构。"""

    volume: float = 0.8
    muted: bool = False
    default_speed: float = 1.0
    default_overlay_mode: int = 0
    show_damage_numbers: bool = True
    show_coords: bool = False
    high_contrast: bool = False
    tutorial_seen: bool = False


def _make_default_settings() -> Any:
    """优先实例化正式 UserSettings，缺失时回退至契约等价对象。"""
    try:
        from .settings import UserSettings

        return UserSettings()
    except ImportError:
        return _FallbackSettings()


def _update_settings(settings: Any, **changes: Any) -> Any:
    """兼容可变/不可变 dataclass 与普通 duck-typed 设置对象的更新器。"""
    if is_dataclass(settings):
        return replace(settings, **changes)
    for key, value in changes.items():
        setattr(settings, key, value)
    return settings


def _clamp_volume(value: float) -> float:
    return round(max(0.0, min(1.0, float(value))), 2)


def _format_saved_at(raw: str) -> str:
    """将 ISO 存档时间戳格式化为易读短格式（YYYY-MM-DD HH:MM），去除字面 T 与秒数。"""
    text = str(raw or "").strip().replace("T", " ")
    if len(text) >= 16 and text[4:5] == "-" and text[10:11] == " ":
        return text[:16]
    return text


class SettingsModal:
    """系统设置居中弹窗：滑条音量、倍速/态势切换与悬停说明的极简开关。"""

    def __init__(
        self,
        settings: Any | None = None,
        *,
        on_change: Callable[[Any], None] | None = None,
        on_close: Callable[[], None] | None = None,
    ):
        self.settings = _make_default_settings() if settings is None else settings
        self.on_change = on_change
        self.on_close = on_close
        self.mouse: tuple[int, int] = (-1, -1)
        self.buttons: list[tuple[pg.Rect, str]] = []
        self.volume_bar_rect: pg.Rect | None = None
        self.card_rect: pg.Rect | None = None
        self._dragging_volume: bool = False
        self.closed = False

    def _apply(self, **changes: Any) -> None:
        self.settings = _update_settings(self.settings, **changes)
        if self.on_change is not None:
            self.on_change(self.settings)

    def _close(self) -> None:
        self._dragging_volume = False
        self.closed = True
        if self.on_close is not None:
            self.on_close()

    def action(self, act: str) -> bool:
        """执行设置项修改或关闭动作；修改项后立即回调 on_change(settings)。"""
        if act == "close":
            self._close()
            return True
        if act == "vol_down":
            cur = float(getattr(self.settings, "volume", 0.8))
            self._apply(volume=_clamp_volume(cur - 0.1))
            return True
        if act == "vol_up":
            cur = float(getattr(self.settings, "volume", 0.8))
            self._apply(volume=_clamp_volume(cur + 0.1))
            return True
        if act == "toggle_mute":
            cur = bool(getattr(self.settings, "muted", False))
            self._apply(muted=not cur)
            return True
        if act.startswith("speed:"):
            val = float(act.split(":", 1)[1])
            self._apply(default_speed=val)
            return True
        if act.startswith("overlay:"):
            val = int(act.split(":", 1)[1])
            self._apply(default_overlay_mode=max(0, min(2, val)))
            return True
        if act.startswith("toggle:"):
            field_name = act.split(":", 1)[1]
            if field_name in {"show_damage_numbers", "show_coords", "high_contrast"}:
                cur = bool(getattr(self.settings, field_name, False))
                self._apply(**{field_name: not cur})
                return True
        if act == "reset_defaults":
            defaults = _make_default_settings()
            self._apply(
                volume=float(getattr(defaults, "volume", 0.8)),
                muted=bool(getattr(defaults, "muted", False)),
                default_speed=float(getattr(defaults, "default_speed", 1.0)),
                default_overlay_mode=int(getattr(defaults, "default_overlay_mode", 0)),
                show_damage_numbers=bool(getattr(defaults, "show_damage_numbers", True)),
                show_coords=bool(getattr(defaults, "show_coords", False)),
                high_contrast=bool(getattr(defaults, "high_contrast", False)),
            )
            return True
        return False

    def drag(self, pos: tuple[int, int]) -> bool:
        """响应音量滑条拖拽（可由事件循环主动调用）。"""
        self.mouse = pos
        if self._dragging_volume and self.volume_bar_rect is not None:
            self._apply(volume=_clamp_volume(slider_value_from_x(self.volume_bar_rect, pos[0])))
            return True
        return False

    def release(self, button: int = 1) -> None:
        """释放鼠标左键时结束音量条拖拽态。"""
        if button == 1:
            self._dragging_volume = False

    def click(self, button: int, pos: tuple[int, int] | None = None) -> bool:
        """处理鼠标点击：左键响应控件、滑条拖拽或点击外部遮罩关闭，右键关闭弹窗。"""
        if pos is not None:
            self.mouse = pos
        if button == 3:
            self._close()
            return True
        if button != 1:
            return False
        for area, act in reversed(self.buttons):
            if area.collidepoint(self.mouse):
                self._dragging_volume = False
                return self.action(act)
        if self.volume_bar_rect is not None and self.volume_bar_rect.collidepoint(self.mouse):
            self._dragging_volume = True
            self._apply(
                volume=_clamp_volume(slider_value_from_x(self.volume_bar_rect, self.mouse[0]))
            )
            return True
        if self.card_rect is not None and not self.card_rect.collidepoint(self.mouse):
            self._close()
            return True
        return False

    def key(self, k: int) -> bool:
        """支持 Esc 关闭弹窗、M 切换静音、左右键微调音量。"""
        if k == pg.K_ESCAPE:
            return self.action("close")
        if k == pg.K_m:
            return self.action("toggle_mute")
        if k == pg.K_LEFT:
            return self.action("vol_down")
        if k == pg.K_RIGHT:
            return self.action("vol_up")
        return False

    def draw(self, surface: pg.Surface, mouse: tuple[int, int] | None = None) -> pg.Surface:
        """在目标 1200×808 画布上绘制半透明遮罩与极简居中设置弹窗。"""
        if mouse is not None:
            self.mouse = mouse
        if self._dragging_volume and self.volume_bar_rect is not None:
            if pg.display.get_surface() is not None and pg.mouse.get_pressed()[0]:
                new_vol = _clamp_volume(slider_value_from_x(self.volume_bar_rect, self.mouse[0]))
                if abs(new_vol - float(getattr(self.settings, "volume", 0.8))) >= 0.01:
                    self._apply(volume=new_vol)
            elif pg.display.get_surface() is not None:
                self._dragging_volume = False

        self.buttons = []
        footer_hint = "点击外部空白或按 Esc 返回"

        self.card_rect, _, shell_btns = draw_modal_shell(
            surface,
            (268, 112, 664, 584),
            "系统设置",
            icon="settings",
            accent=TEAL,
            mouse=self.mouse,
            show_close=False,
        )
        self.buttons.extend(shell_btns)

        # 区块 1：音量滑条 + 静音图标按钮
        draw_panel(surface, (296, 198, 608, 78), style="card", radius=12)
        vol = _clamp_volume(float(getattr(self.settings, "volume", 0.8)))
        muted = bool(getattr(self.settings, "muted", False))
        vol_pct = round(vol * 100)

        mute_rect = pg.Rect(312, 217, 46, 40)
        mute_hover = mute_rect.collidepoint(self.mouse)
        self.buttons.append((mute_rect, "toggle_mute"))
        draw_icon_button(
            surface,
            mute_rect,
            "audio_off" if muted else "audio_on",
            style="danger" if muted else "selected",
            hover=mute_hover,
            icon_size=22,
        )
        if mute_hover:
            footer_hint = "取消静音 [M]" if muted else "切换静音 [M]"

        down_rect = pg.Rect(370, 220, 56, 34)
        down_en = vol > 0.0
        down_hover = down_en and down_rect.collidepoint(self.mouse)
        if down_en:
            self.buttons.append((down_rect, "vol_down"))
        draw_button(
            surface,
            down_rect,
            "-10%",
            style="ghost",
            hover=down_hover,
            enabled=down_en,
            font_size=TYPO["caption"],
        )

        self.volume_bar_rect = pg.Rect(438, 221, 318, 32)
        draw_slider(surface, self.volume_bar_rect, vol, muted=muted, accent=TEAL)
        if self.volume_bar_rect.collidepoint(self.mouse):
            footer_hint = "点击或拖动滑块调节主音量"

        up_rect = pg.Rect(768, 220, 56, 34)
        up_en = vol < 1.0
        up_hover = up_en and up_rect.collidepoint(self.mouse)
        if up_en:
            self.buttons.append((up_rect, "vol_up"))
        draw_button(
            surface,
            up_rect,
            "+10%",
            style="ghost",
            hover=up_hover,
            enabled=up_en,
            font_size=TYPO["caption"],
        )

        txt(
            surface,
            f"{vol_pct}%",
            888,
            237,
            TYPO["h2"] - 1,
            ORANGE if muted else GOLD,
            True,
            "right",
        )

        # 区块 2：默认倍速 + 默认布防态势
        draw_panel(surface, (296, 290, 608, 122), style="card", radius=12)

        cur_speed = float(getattr(self.settings, "default_speed", 1.0))
        draw_icon(surface, "speed", 324, 324, size=20, color=CYAN)
        txt(surface, "默认倍速", 344, 324, TYPO["body"], INK, True)
        for idx, (speed_val, speed_label) in enumerate(SPEED_OPTIONS):
            box = pg.Rect(460 + idx * 108, 306, 98, 36)
            sel = abs(cur_speed - speed_val) < 1e-6
            hover = box.collidepoint(self.mouse)
            self.buttons.append((box, f"speed:{speed_val}"))
            draw_button(
                surface,
                box,
                speed_label,
                style="normal",
                hover=hover,
                selected=sel,
                font_size=TYPO["body"] - 1,
            )

        cur_overlay = int(getattr(self.settings, "default_overlay_mode", 0))
        draw_icon(surface, "heatmap", 324, 378, size=20, color=TEAL)
        txt(surface, "默认态势", 344, 378, TYPO["body"], INK, True)
        for idx, (ov_val, ov_label) in enumerate(OVERLAY_OPTIONS):
            box = pg.Rect(460 + idx * 144, 360, 134, 36)
            sel = cur_overlay == ov_val
            hover = box.collidepoint(self.mouse)
            self.buttons.append((box, f"overlay:{ov_val}"))
            draw_button(
                surface,
                box,
                ov_label,
                style="normal",
                hover=hover,
                selected=sel,
                font_size=TYPO["body"] - 1,
            )

        # 区块 3：三项整行可点击显示开关（短说明直接行内呈现，绝不弹出遮挡边框的浮条）
        draw_panel(surface, (296, 426, 608, 174), style="card", radius=12)
        for idx, (field_name, title, icon_name, tip_text) in enumerate(TOGGLE_ROWS):
            ry = 440 + idx * 52
            row_rect = pg.Rect(312, ry, 576, 42)
            row_hover = row_rect.collidepoint(self.mouse)
            enabled_val = bool(getattr(self.settings, field_name, False))
            self.buttons.append((row_rect, f"toggle:{field_name}"))
            draw_card(
                surface,
                row_rect,
                selected=False,
                hover=row_hover,
                accent=TEAL,
                radius=9,
            )
            draw_icon(
                surface, icon_name, 334, ry + 21, size=18, color=TEAL if enabled_val else MUTED
            )
            txt(surface, title, 356, ry + 21, TYPO["body"], INK, True)
            txt(
                surface,
                tip_text,
                466,
                ry + 21,
                TYPO["caption"],
                INK if row_hover else MUTED,
                False,
                "left",
                292,
                ellipsis=True,
            )
            txt(
                surface,
                "开启" if enabled_val else "关闭",
                812,
                ry + 21,
                TYPO["caption"],
                TEAL if enabled_val else MUTED,
                True,
                "right",
            )
            draw_toggle(
                surface,
                (824, ry + 9, 48, 24),
                enabled_val,
                hover=row_hover,
                accent=TEAL,
            )

        # 底栏：恢复默认 + 居中轻提示 + 唯一完成按钮
        reset_rect = pg.Rect(296, 622, 148, 46)
        reset_hover = reset_rect.collidepoint(self.mouse)
        self.buttons.append((reset_rect, "reset_defaults"))
        draw_button(
            surface,
            reset_rect,
            "恢复默认",
            style="ghost",
            hover=reset_hover,
            icon="retry",
            icon_size=16,
            font_size=TYPO["body"] - 1,
        )
        if reset_hover:
            footer_hint = "重置音量、倍速与开关（保留教程记录）"

        txt(
            surface,
            footer_hint,
            591,
            645,
            TYPO["caption"],
            MUTED,
            False,
            "center",
            274,
            ellipsis=True,
        )

        done_rect = pg.Rect(738, 622, 166, 46)
        done_hover = done_rect.collidepoint(self.mouse)
        self.buttons.append((done_rect, "close"))
        draw_button(
            surface,
            done_rect,
            "完成",
            style="main",
            hover=done_hover,
            icon="check",
            icon_size=18,
            badge="Esc",
            font_size=TYPO["body"],
        )

        return surface


class SaveLoadModal:
    """存档管理居中弹窗：紧凑进度芯片 + 图标化保存/读取/行内确认删除。"""

    def __init__(
        self,
        saves: Sequence[Any] = (),
        *,
        allow_save: bool = True,
        on_save: Callable[[str], None] | None = None,
        on_load: Callable[[str], None] | None = None,
        on_delete: Callable[[str], None] | None = None,
        on_close: Callable[[], None] | None = None,
    ):
        self.allow_save = allow_save
        self.on_save = on_save
        self.on_load = on_load
        self.on_delete = on_delete
        self.on_close = on_close
        self.mouse: tuple[int, int] = (-1, -1)
        self.buttons: list[tuple[pg.Rect, str]] = []
        self.card_rect: pg.Rect | None = None
        self.confirm_delete_slot: str | None = None
        self.status_message: str = ""
        self.closed = False
        self._by_slot: dict[str, Any] = {}
        self.set_saves(saves)

    def set_saves(self, saves: Sequence[Any]) -> None:
        """刷新存档摘要映射表；若正在确认删除的槽位已不存在则自动清除确认态。"""
        self._by_slot = {str(getattr(item, "slot", "")): item for item in saves}
        if self.confirm_delete_slot is not None:
            summary = self._by_slot.get(self.confirm_delete_slot)
            if summary is None or not getattr(summary, "exists", False):
                self.confirm_delete_slot = None

    def _summary(self, slot: str) -> Any | None:
        return self._by_slot.get(slot)

    def _close(self) -> None:
        self.confirm_delete_slot = None
        self.closed = True
        if self.on_close is not None:
            self.on_close()

    def action(self, act: str) -> bool:
        """执行保存、读取、行内删除确认或关闭操作。"""
        if act == "close":
            self._close()
            return True
        if act == "cancel_delete":
            self.confirm_delete_slot = None
            return True
        if act.startswith("save:"):
            slot = act.split(":", 1)[1]
            if self.allow_save and slot in MANUAL_SLOTS:
                self.confirm_delete_slot = None
                self.status_message = f"已保存 {SLOT_TITLES.get(slot, slot)}"
                if self.on_save is not None:
                    self.on_save(slot)
                return True
            return False
        if act.startswith("load:"):
            slot = act.split(":", 1)[1]
            summary = self._summary(slot)
            if (
                summary is not None
                and getattr(summary, "exists", False)
                and not getattr(summary, "corrupted", False)
            ):
                self.confirm_delete_slot = None
                self.status_message = f"读取 {SLOT_TITLES.get(slot, slot)}"
                if self.on_load is not None:
                    self.on_load(slot)
                return True
            return False
        if act.startswith("ask_delete:"):
            slot = act.split(":", 1)[1]
            summary = self._summary(slot)
            if summary is not None and getattr(summary, "exists", False):
                self.confirm_delete_slot = slot
                return True
            return False
        if act.startswith("confirm_delete:"):
            slot = act.split(":", 1)[1]
            self.confirm_delete_slot = None
            self.status_message = f"已删除 {SLOT_TITLES.get(slot, slot)}"
            if self.on_delete is not None:
                self.on_delete(slot)
            return True
        return False

    def click(self, button: int, pos: tuple[int, int] | None = None) -> bool:
        """左键响应按钮或点击外部遮罩关闭；右键优先取消删除确认，其次关闭弹窗。"""
        if pos is not None:
            self.mouse = pos
        if button == 3:
            if self.confirm_delete_slot is not None:
                self.confirm_delete_slot = None
                return True
            self._close()
            return True
        if button != 1:
            return False
        for area, act in reversed(self.buttons):
            if area.collidepoint(self.mouse):
                return self.action(act)
        if self.card_rect is not None and not self.card_rect.collidepoint(self.mouse):
            self._close()
            return True
        return False

    def key(self, k: int) -> bool:
        """Esc 优先退出行内删除确认，否则关闭弹窗。"""
        if k == pg.K_ESCAPE:
            if self.confirm_delete_slot is not None:
                self.confirm_delete_slot = None
                return True
            return self.action("close")
        return False

    def _format_chips(self, summary: Any) -> tuple[str, tuple[tuple[str, str], ...], str]:
        """格式化紧凑主标题芯片与标签组（例：灰壁 · W3 · 24HP · 118金）。"""
        map_key = str(getattr(summary, "map_key", "pass") or "pass")
        short_map = _SHORT_MAP_NAMES.get(map_key)
        if short_map is None:
            try:
                short_map = get_map_spec(map_key).name
            except ValueError:
                short_map = map_key
        wave = max(1, int(getattr(summary, "wave", 1) or 1))
        hp = max(0, int(getattr(summary, "hp", HP)))
        cash = int(getattr(summary, "cash", 0))
        headline = f"{short_map} · W{wave} · {hp}HP · {cash}金"

        classic = bool(getattr(summary, "classic", False))
        seed = getattr(summary, "seed", None)
        terrain_tag = "经典" if classic else (f"#{seed}" if seed is not None else "自定义")
        diff_key = str(getattr(summary, "difficulty", "standard") or "standard")
        try:
            diff_profile = get_difficulty_profile(diff_key)
            diff_tag = diff_profile.short_label
            diff_col = _DIFF_ACCENT_COLORS.get(diff_profile.accent, CYAN)
            expected_ai = diff_profile.ai_mode
        except ValueError:
            diff_tag = diff_key
            diff_col = MUTED
            expected_ai = ""
        ai_key = str(
            getattr(summary, "ai_mode", expected_ai or "tactical") or expected_ai or "tactical"
        )
        chip_list = [
            (terrain_tag, CYAN if classic else GOLD),
            (diff_tag, diff_col),
        ]
        if expected_ai and ai_key != expected_ai:
            ai_tag = _SHORT_AI_NAMES.get(ai_key, ai_key)
            chip_list.append((ai_tag, MUTED if ai_key == "basic" else TEAL))
        chips = tuple(chip_list)
        saved_at = _format_saved_at(str(getattr(summary, "saved_at", "") or ""))
        return headline, chips, saved_at

    def draw(self, surface: pg.Surface, mouse: tuple[int, int] | None = None) -> pg.Surface:
        """在 1200×808 画布上绘制居中存档弹窗（清晰文字操作键 + 单一关闭按钮）。"""
        if mouse is not None:
            self.mouse = mouse
        self.buttons = []
        hovered_tip: str | None = None

        self.card_rect, _, shell_btns = draw_modal_shell(
            surface,
            (176, 102, 848, 594),
            "存档管理",
            icon="save",
            accent=GOLD,
            mouse=self.mouse,
            close_action="close",
            show_close=True,
        )
        self.buttons.extend(shell_btns)
        if shell_btns and shell_btns[0][0].collidepoint(self.mouse):
            hovered_tip = "关闭 [Esc]"

        for idx, slot in enumerate(ALL_SLOTS):
            ry = 188 + idx * 108
            row = pg.Rect(202, ry, 796, 94)
            summary = self._summary(slot)
            exists = bool(summary is not None and getattr(summary, "exists", False))
            corrupted = bool(summary is not None and getattr(summary, "corrupted", False))
            valid = exists and not corrupted
            is_auto = slot == AUTOSAVE_SLOT
            confirming = self.confirm_delete_slot == slot

            border_col = (
                RED
                if (corrupted or confirming)
                else (CYAN if (valid and is_auto) else TEAL if valid else EDGE)
            )
            draw_card(
                surface,
                row,
                selected=confirming,
                hover=False,
                enabled=True,
                accent=border_col,
                stripe=True,
                radius=12,
            )

            title = SLOT_TITLES.get(slot, slot)
            txt(
                surface,
                title,
                row.x + 20,
                row.y + 28,
                TYPO["h2"] - 1,
                INK if valid else MUTED,
                True,
            )

            if corrupted:
                err_msg = str(getattr(summary, "error", "") or "存档 JSON 损坏")
                draw_badge(surface, row.x + 112, row.y + 17, "已损坏", color=RED, font_size=12)
                txt(
                    surface,
                    err_msg,
                    row.x + 20,
                    row.y + 64,
                    TYPO["caption"],
                    RED,
                    False,
                    maxw=470,
                    ellipsis=True,
                )
                if row.collidepoint(self.mouse):
                    hovered_tip = f"存档损坏：{err_msg}（可删除后重写）"
            elif not exists:
                draw_badge(surface, row.x + 112, row.y + 17, "空位", color="#6c8498", font_size=12)
                txt(surface, "暂无存档", row.x + 20, row.y + 64, TYPO["caption"], "#6c8498")
            else:
                headline, chips, saved_at = self._format_chips(summary)
                txt(
                    surface,
                    headline,
                    row.x + 116,
                    row.y + 28,
                    TYPO["body"],
                    GOLD if is_auto else TEAL,
                    True,
                    maxw=388,
                    ellipsis=True,
                )
                cx = row.x + 20
                for chip_text, chip_col in chips:
                    badge_r = draw_badge(
                        surface, cx, row.y + 54, chip_text, color=chip_col, font_size=12, height=22
                    )
                    cx = badge_r.right + 8
                if saved_at:
                    txt(
                        surface,
                        saved_at,
                        cx + 4,
                        row.y + 65,
                        TYPO["caption"],
                        MUTED,
                        maxw=max(80, row.right - 274 - cx),
                        ellipsis=True,
                    )

            # 右侧清晰带标签的操作按钮组（或行内删除二次确认）
            if confirming:
                cancel_r = pg.Rect(row.right - 210, row.y + 27, 88, 40)
                confirm_r = pg.Rect(row.right - 114, row.y + 27, 98, 40)
                self.buttons.append((cancel_r, "cancel_delete"))
                self.buttons.append((confirm_r, f"confirm_delete:{slot}"))
                draw_button(
                    surface,
                    cancel_r,
                    "取消",
                    style="ghost",
                    hover=cancel_r.collidepoint(self.mouse),
                    font_size=TYPO["caption"],
                )
                draw_button(
                    surface,
                    confirm_r,
                    "确认删除",
                    style="danger",
                    hover=confirm_r.collidepoint(self.mouse),
                    font_size=TYPO["caption"],
                )
            elif is_auto:
                load_r = pg.Rect(row.right - 180, row.y + 27, 80, 40)
                del_r = pg.Rect(row.right - 92, row.y + 27, 76, 40)
                if valid:
                    self.buttons.append((load_r, f"load:{slot}"))
                if exists:
                    self.buttons.append((del_r, f"ask_delete:{slot}"))
                draw_button(
                    surface,
                    load_r,
                    "读取",
                    style="main" if valid else "disabled",
                    hover=valid and load_r.collidepoint(self.mouse),
                    enabled=valid,
                    icon="load",
                    icon_size=15,
                    font_size=TYPO["caption"],
                )
                draw_button(
                    surface,
                    del_r,
                    "删除",
                    style="ghost" if exists else "disabled",
                    hover=exists and del_r.collidepoint(self.mouse),
                    enabled=exists,
                    icon="clear",
                    icon_size=14,
                    font_size=TYPO["caption"],
                )
            else:
                save_r = pg.Rect(row.right - 266, row.y + 27, 78, 40)
                load_r = pg.Rect(row.right - 180, row.y + 27, 80, 40)
                del_r = pg.Rect(row.right - 92, row.y + 27, 76, 40)
                if self.allow_save:
                    self.buttons.append((save_r, f"save:{slot}"))
                if valid:
                    self.buttons.append((load_r, f"load:{slot}"))
                if exists:
                    self.buttons.append((del_r, f"ask_delete:{slot}"))
                draw_button(
                    surface,
                    save_r,
                    "保存",
                    style="gold" if self.allow_save else "disabled",
                    hover=self.allow_save and save_r.collidepoint(self.mouse),
                    enabled=self.allow_save,
                    icon="save",
                    icon_size=15,
                    font_size=TYPO["caption"],
                )
                draw_button(
                    surface,
                    load_r,
                    "读取",
                    style="main" if valid else "disabled",
                    hover=valid and load_r.collidepoint(self.mouse),
                    enabled=valid,
                    icon="load",
                    icon_size=15,
                    font_size=TYPO["caption"],
                )
                draw_button(
                    surface,
                    del_r,
                    "删除",
                    style="ghost" if exists else "disabled",
                    hover=exists and del_r.collidepoint(self.mouse),
                    enabled=exists,
                    icon="clear",
                    icon_size=14,
                    font_size=TYPO["caption"],
                )

        # 底栏仅显示操作反馈或简洁操作提示（无重复关闭按钮）
        if self.status_message:
            txt(
                surface,
                self.status_message,
                204,
                656,
                TYPO["body"] - 1,
                GOLD,
                True,
                maxw=780,
                ellipsis=True,
            )
        else:
            txt(
                surface,
                "点击外部空白或按 Esc 返回",
                600,
                656,
                TYPO["caption"],
                MUTED,
                False,
                "center",
            )

        if hovered_tip:
            draw_tooltip(surface, hovered_tip, self.mouse, accent=GOLD)
        return surface
