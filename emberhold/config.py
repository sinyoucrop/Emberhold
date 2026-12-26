"""地图、经济和兵种参数。所有格子均用 (列, 行) 表示，左上角为 (0, 0)。"""

from typing import NamedTuple

Cell = tuple[int, int]
Board = dict[Cell, int]  # 建筑格 -> 建筑编号；空地不写入字典。
Route = tuple[Cell, ...]  # 同时包含入口、沿途格子和炉心。
Team = tuple[tuple[int, Route], ...]  # 编队顺序决定单位编号，可用作稳定的平局判据。


class Tower(NamedTuple):
    """建筑配置。间隔单位为逻辑拍；路障占格，但不进入射击队列。"""

    name: str
    cost: int
    radius: int
    damage: int
    interval: int


class Unit(NamedTuple):
    """敌军配置。生命值用于承伤，突破伤害只在到达炉心时扣除一次。"""

    name: str
    cost: int
    health: int
    damage: int


# 入口的顺序必须与下方的名称一一对应，供战报和界面共用。
N = 16
GATES = ((0, 2), (0, 8), (0, 13))
GATE_NAMES = ("北门", "中门", "南门")
CORE = (15, 8)
CORE_BUFFER = 2  # 炉心周围曼哈顿距离 <= 2 的格子划为护域，禁止建造建筑。
MAX_BARRICADES = 6  # 全图路障数量上限，防止无限堆叠迷宫。
MORTAR_SPLASH_RADIUS = 1  # 迫击炮溅射曼哈顿半径（含主目标同格）。
MORTAR_SPLASH_RATIO = 0.5  # 迫击炮溅射伤害系数（向下取整）。
ROCKS = {
    (2, 4),
    (3, 4),
    (3, 5),
    (2, 11),
    (3, 11),
    (4, 10),
    (4, 11),
    (5, 1),
    (5, 2),
    (6, 2),
    (6, 7),
    (6, 8),
    (7, 8),
    (6, 13),
    (7, 13),
    (7, 14),
    (9, 4),
    (10, 4),
    (10, 5),
    (9, 10),
    (9, 11),
    (10, 11),
    (11, 1),
    (12, 7),
    (12, 8),
    (12, 13),
    (13, 13),
    (14, 3),
    (14, 11),
}
GROUND = {(x, y) for x in range(N) for y in range(N)} - ROCKS


def dist(p: Cell, q: Cell) -> int:
    """四邻网格的曼哈顿距离。塔的射程不受岩石遮挡。"""
    return abs(p[0] - q[0]) + abs(p[1] - q[1])


CORE_ZONE = {p for p in GROUND if p != CORE and dist(p, CORE) <= CORE_BUFFER}
BUILDABLE = GROUND - set(GATES) - {CORE} - CORE_ZONE

# 编号由元组下标决定。快捷键、图标和预设布防都依赖这个顺序。
TOWERS = (
    Tower("机枪塔", 38, 5, 12, 1),
    Tower("狙击塔", 48, 8, 22, 2),
    Tower("迫击炮", 55, 6, 34, 3),
    Tower("路障", 14, 0, 0, 1),
)
UNITS = (Unit("斥候", 12, 30, 3), Unit("重甲", 26, 125, 7), Unit("幽影", 20, 24, 4))
BUDGET = (36, 44, 54, 64, 76, 90)  # 每波攻城方独立预算，剩余部分不结转。
HP = 30  # 炉心初始生命
START = 120  # 初始金币
INCOME = 35  # 仅成功守住非终局波次时发放
BEAM_WIDTH = 12
MAX_PLANS = 400

# 静态邻接表只计算一次。固定顺序让代价相等的路线也可复现。
ADJ = {p: tuple(sorted(q for q in GROUND if dist(p, q) == 1)) for p in GROUND}

# 从第 3 波开始为遗传优化预留部分推演额度，总上限仍由 MAX_PLANS 控制。
GA_POPULATION = 12
GA_GENERATIONS = 4
GA_MUTATION_RATE = 0.5
