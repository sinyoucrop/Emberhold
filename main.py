"""桌面启动入口。在仓库根目录运行 python main.py，也支持 --map/--difficulty/--seed/--classic/--replay/--mute。"""

import argparse
import ctypes
import os
import sys
import traceback
from collections.abc import Sequence
from pathlib import Path

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.archive import Archive, DesktopGame
from emberhold.art import BG, H, W, emblem
from emberhold.config import ALL_MAP_SPECS, CLASSIC_SPEC, DEFAULT_DIFFICULTY, DIFFICULTIES
from emberhold.reports import load as load_report


def _non_negative_int(value: str) -> int:
    """校验命令行传入的随机种子必须是非负整数。"""
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"种子必须是非负整数，实际为 {value!r}") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError(f"种子不能为负数，实际为 {parsed}")
    return parsed


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """解析桌面端启动参数。无参时与原行为一致（默认随机灰壁关隘）。"""
    parser = argparse.ArgumentParser(
        prog="emberhold",
        description="余烬要塞（Emberhold）逆塔防桌面演示入口。",
    )
    parser.add_argument(
        "--map",
        choices=[spec.key for spec in ALL_MAP_SPECS],
        default=CLASSIC_SPEC.key,
        help="选择地图（默认 pass）",
    )
    parser.add_argument(
        "--difficulty",
        choices=list(DIFFICULTIES),
        default=DEFAULT_DIFFICULTY,
        help="选择难度档位：standard（标准攻势，默认）或 hard（高压攻势）",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--seed",
        type=_non_negative_int,
        default=None,
        help="指定非负随机地形与词条种子（与 --classic 互斥）",
    )
    mode_group.add_argument(
        "--classic",
        action="store_true",
        help="使用经典固定地形且无波次词条（与 --seed 互斥）",
    )
    parser.add_argument(
        "--replay",
        type=str,
        default=None,
        metavar="PATH",
        help="读取指定战报 JSON 并直接进入只读战报复盘",
    )
    parser.add_argument(
        "--mute",
        action="store_true",
        help="启动时默认静音",
    )
    return parser.parse_args(argv)


def build_desktop_game(args: argparse.Namespace) -> DesktopGame:
    """根据已解析的命令行参数创建桌面对局或直接挂载指定战报的只读档案视图。

    当指定 --replay 且文件不存在或校验失败时，抛出带清晰中文说明的 ValueError。
    """
    if args.replay is not None:
        replay_path = Path(args.replay)
        try:
            history = load_report(replay_path)
        except FileNotFoundError as exc:
            raise ValueError(f"战报文件不存在：{replay_path}") from exc
        except (OSError, ValueError, RecursionError) as exc:
            raise ValueError(f"战报文件读取或校验失败（{replay_path}）：{exc}") from exc
        desktop = DesktopGame(muted=args.mute)
        archive = Archive(desktop, replay_path.parent)
        archive._open(history)
        desktop.archive = archive
        return desktop
    return DesktopGame(
        classic=args.classic,
        seed=args.seed,
        map_key=args.map,
        difficulty=args.difficulty,
        muted=args.mute,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """创建窗口并驱动事件循环。每秒最多绘制 60 帧，战斗逻辑与帧率无关。"""
    args = parse_args(argv)
    # 在创建窗口前声明 DPI 感知，避免系统缩放与游戏缩放叠加。
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except OSError:
            pass
    pg.font.init()
    try:
        desktop = build_desktop_game(args)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        pg.quit()
        return 1
    pg.display.init()
    pg.display.set_caption("余烬要塞   Emberhold")
    icon = pg.Surface((64, 64), pg.SRCALPHA)
    emblem(icon, 32, 31, 30)
    pg.display.set_icon(icon)
    dw, dh = pg.display.get_desktop_sizes()[0]
    ratio = min(1, (dw - 40) / W, (dh - 98) / H)
    size = (int(W * ratio), int(H * ratio))
    screen = pg.display.set_mode(size, pg.RESIZABLE)
    full = False
    clock = pg.time.Clock()
    game = desktop.active
    game.draw()
    while True:
        dt = min(0.1, clock.tick(60) / 1000)
        sw, sh = screen.get_size()
        # 保持宽高比；留白放在窗口两侧或上下方，鼠标坐标也要扣除留白。
        scale = min(sw / W, sh / H)
        ww, hh = max(1, int(W * scale)), max(1, int(H * scale))
        ox, oy = (sw - ww) // 2, (sh - hh) // 2

        def point(pos):
            """把窗口像素逆变换为固定画布坐标，与按钮热区使用同一坐标系。"""
            return ((pos[0] - ox) * W // ww, (pos[1] - oy) * H // hh)

        game.mouse = point(pg.mouse.get_pos())
        for e in pg.event.get():
            if e.type == pg.QUIT:
                pg.quit()
                return 0
            if e.type == pg.KEYDOWN:
                if e.key == pg.K_F11:
                    full = not full
                    screen = pg.display.set_mode(
                        (dw, dh) if full else size, pg.FULLSCREEN if full else pg.RESIZABLE
                    )
                else:
                    game.key(e.key)
                game = desktop.active
                game.draw()
            if e.type == pg.MOUSEBUTTONDOWN:
                game.mouse = point(e.pos)
                game.click(e.button)
                game = desktop.active
                game.draw()
        game.update(dt)
        frame = game.draw()
        screen.fill(BG)
        screen.blit(
            frame if (ww, hh) == (W, H) else pg.transform.smoothscale(frame, (ww, hh)), (ox, oy)
        )
        pg.display.flip()
        # 先让玩家看到正在推演的提示，再执行同步搜索。重置时钟可避免动画跳帧。
        if game.pending:
            game.launch()
            game.draw()
            clock.tick()


if __name__ == "__main__":
    try:
        exit_code = main()
        if exit_code:
            sys.exit(exit_code)
    except Exception:
        error = traceback.format_exc()
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            ctypes.windll.user32.MessageBoxW(None, error, "Emberhold", 16)
        else:
            raise
