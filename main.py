"""桌面启动入口。在仓库根目录运行 python main.py。"""

import ctypes
import os
import sys
import traceback

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
import pygame as pg

from emberhold.archive import DesktopGame
from emberhold.art import BG, H, W, emblem


def main():
    """创建窗口并驱动事件循环。每秒最多绘制 60 帧，战斗逻辑与帧率无关。"""
    # 在创建窗口前声明 DPI 感知，避免系统缩放与游戏缩放叠加。
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except OSError:
            pass
    pg.display.init()
    pg.font.init()
    pg.display.set_caption("余烬要塞   Emberhold   /   16 × 16")
    icon = pg.Surface((64, 64), pg.SRCALPHA)
    emblem(icon, 32, 31, 30)
    pg.display.set_icon(icon)
    dw, dh = pg.display.get_desktop_sizes()[0]
    ratio = min(1, (dw - 40) / W, (dh - 98) / H)
    size = (int(W * ratio), int(H * ratio))
    screen = pg.display.set_mode(size, pg.RESIZABLE)
    full = False
    clock = pg.time.Clock()
    desktop = DesktopGame()
    game = desktop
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
                return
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
        main()
    except Exception:
        error = traceback.format_exc()
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            ctypes.windll.user32.MessageBoxW(None, error, "Emberhold", 16)
        else:
            raise
