"""建造和行军的合法性检查。任何试放都不会直接扣除玩家金币。"""

from collections import deque

from .config import (
    ADJ,
    BUDGET,
    BUILDABLE,
    CORE,
    GATES,
    GROUND,
    TOWERS,
    UNITS,
    Board,
    Cell,
    Team,
    dist,
)


def connected(blocks: set[Cell]) -> bool:
    """检查是否还存在两条除炉心外不共用格子的通路。

    先找一条从炉心到任意入口的路。任何能切断全部路线的格子必定在这条
    路上，所以只需逐个排除这条路上的格子，无须遍历整张地图逐格试验。
    """
    cells = GROUND - set(blocks)

    def bfs(excluded: Cell | None) -> list[Cell]:
        """反向广度优先搜索，沿前驱回溯，返回不包含炉心的路径。"""
        todo = deque([CORE])
        previous = {CORE: None}
        while todo:
            current = todo.popleft()
            if current in GATES:
                path = []
                while current != CORE:
                    path.append(current)
                    current = previous[current]
                return path
            for neighbor in ADJ[current]:
                if neighbor in cells and neighbor != excluded and neighbor not in previous:
                    previous[neighbor] = current
                    todo.append(neighbor)
        return []

    path = bfs(None)
    return bool(path) and all(bfs(cell) for cell in path)


def build_error(board: Board, cash: int, p: Cell, k: int) -> str:
    """返回用户能读懂的失败原因。空字符串代表试放通过。"""
    if p not in BUILDABLE or p in board:
        return "此处无法建造"
    if cash < TOWERS[k].cost:
        return "金币不足，试试更便宜的建筑"
    if not connected(set(board) | {p}):
        return "请保留两条互不重合的通路"
    return ""


def price(team: Team) -> int:
    """按实际兵种重新计价，不依赖智能体提供的总价。"""
    return sum(UNITS[k].cost for k, _ in team)


def validate(board: Board, w: int, team: Team) -> None:
    """核验编队。内部波次从 0 开始，因此幽影在 w 等于 2 时首次出现。"""
    if not 0 <= w < len(BUDGET) or not team:
        raise ValueError("波次无效或编队为空")
    cells = GROUND - set(board)
    for k, path in team:
        if k not in range(2 + (w >= 2)) or not path or path[0] not in GATES or path[-1] != CORE:
            raise ValueError("兵种未解锁或路线端点无效")
        # 幽影一拍可走两步，但路径本身仍须逐格连续，不能穿墙。
        if len(set(path)) != len(path) or set(path) - cells:
            raise ValueError("路线绕圈或穿过障碍物")
        if any(dist(a, b) != 1 for a, b in zip(path, path[1:])):
            raise ValueError("路线存在跳格或斜走")
    if price(team) > BUDGET[w]:
        raise ValueError("编队超出预算")
