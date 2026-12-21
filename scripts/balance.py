"""按固定顺序购买建筑，比较不同布防在六波内的表现。"""

from emberhold.agent import plan
from emberhold.config import BUDGET, HP, INCOME, START, TOWERS
from emberhold.rules import build_error
from emberhold.simulation import Field

# 每个三元组依次为建筑编号、列、行。编号从 0 开始，对应配置表中的顺序。
LAYOUTS = {
    "空地": [],
    "中场": [(1, 6, 5), (1, 6, 10), (2, 10, 8), (0, 11, 9), (1, 9, 7), (1, 13, 9)],
    "双狙": [(1, 11, 6), (1, 11, 10), (2, 13, 8), (0, 14, 7), (1, 8, 8), (1, 8, 11)],
    "机枪": [
        (0, 13, 7),
        (0, 13, 9),
        (0, 10, 8),
        (0, 14, 6),
        (0, 14, 10),
        (0, 11, 5),
        (0, 9, 8),
        (0, 11, 11),
    ],
    "火炮": [(2, 13, 6), (2, 13, 10), (2, 10, 8), (2, 11, 8), (2, 13, 8)],
    "前置": [(1, 3, 3), (1, 3, 12), (0, 3, 8), (2, 8, 7), (1, 10, 9), (1, 13, 7)],
    "远程": [(1, 13, 7), (1, 13, 9), (1, 11, 9), (1, 11, 7), (1, 10, 8), (1, 14, 8)],
    "路障": [(3, 15, 9), (1, 11, 6), (1, 11, 10), (2, 13, 8), (0, 14, 7), (1, 8, 8), (1, 8, 11)],
    "混合": [(1, 12, 6), (0, 13, 9), (0, 14, 7), (2, 10, 8), (1, 12, 10), (2, 13, 5), (0, 11, 9)],
}


def evaluate_layout(spec):
    """返回终局剩余生命和逐波摘要。只复制购买队列，原始布防可重复使用。"""
    board = {}
    cash = START
    hp = HP
    queue = list(spec)
    pattern = []
    for w in range(len(BUDGET)):
        # 买不起下一件就存钱，不能跳过它购买后面的建筑。
        while queue and cash >= TOWERS[queue[0][0]].cost:
            k, x, y = queue.pop(0)
            error = build_error(board, cash, (x, y), k)
            if error:
                raise ValueError((x, y, error))
            board[x, y] = k
            cash -= TOWERS[k].cost
        d = plan(board, w, hp)
        out = Field(board).simulate(d.team, True, hp)
        assert out.damage == d.forecast and d.forecast >= d.alternative
        # 记录本波损血和兵种编号，便于定位某一波的难度变化。
        pattern.append(f"{out.damage}:" + "".join(str(k) for k, p in d.team))
        hp -= out.damage
        if not hp:
            break
        cash += INCOME
    return hp, pattern


if __name__ == "__main__":
    for name, spec in LAYOUTS.items():
        print(name, *evaluate_layout(spec))
