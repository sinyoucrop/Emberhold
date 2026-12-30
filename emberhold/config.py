"""地图、经济和兵种参数。所有格子均用 (列, 行) 表示，左上角为 (0, 0)。"""

from dataclasses import dataclass, replace
from typing import NamedTuple

Cell = tuple[int, int]
Board = dict[Cell, int]  # 建筑格 -> 建筑编号；空地不写入字典。
Route = tuple[Cell, ...]  # 同时包含入口、沿途格子和炉心。

# 个体出生延迟与射程外集结的安全上限，防止非法超长等待或模拟死锁。
MAX_SPAWN_DELAY = 60
MAX_RALLY_GROUPS = 8
MAX_RALLY_WAIT_FACTOR = 2


class Order(NamedTuple):
    """单个敌军单位的完整行动指令，兼容旧版 (kind, path) 二元组语义。"""

    kind: int
    path: Route
    delay: int = 0
    rally: int = 0


OrderLike = Order | tuple[int, Route]
Team = tuple[OrderLike, ...]  # 编队顺序决定单位编号，可用作稳定的平局判据。


def normalize_order(item: OrderLike) -> Order:
    """将旧版 (kind, path) 二元组或 Order 统一规范为 Order。

    规则依据与边界条件：
    - 二元组自动补全 delay=0、rally=0。
    - 非法长度或类型原样抛出 ValueError，供上层校验捕获。
    """
    if isinstance(item, Order):
        return item
    if isinstance(item, tuple):
        if len(item) == 2:
            return Order(item[0], item[1], 0, 0)
        if len(item) == 4:
            return Order(item[0], item[1], item[2], item[3])
    raise ValueError(f"非法的单位指令格式: {item!r}")


def compact_order(kind: int, path: Route, delay: int = 0, rally: int = 0) -> OrderLike:
    """无延迟且无集结时返回紧凑二元组 (kind, path)，否则返回完整 Order。"""
    if delay == 0 and rally == 0:
        return (kind, path)
    return Order(kind, path, delay, rally)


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


DIFFICULTIES: tuple[str, ...] = ("standard", "hard")
DEFAULT_DIFFICULTY = "standard"
DIFFICULTY_LABELS: dict[str, str] = {
    "standard": "标准攻势",
    "hard": "高压攻势",
}
DIFFICULTY_DESCRIPTIONS: dict[str, str] = {
    "standard": "默认大波次节奏，均衡混搭稳健通关。",
    "hard": "每波攻城预算更高，高密度强压挑战。",
}


def validate_difficulty(difficulty: str) -> str:
    """校验并返回合法难度档位标识；非法类型或未知档位抛出 ValueError。"""
    if not isinstance(difficulty, str) or difficulty not in DIFFICULTY_LABELS:
        raise ValueError(f"未知难度档位: {difficulty!r}，可选值为 {', '.join(DIFFICULTIES)}")
    return difficulty


@dataclass(frozen=True)
class MapSpec:
    """单张地图的几何、防围城规则与经济基线，供经典图与新增大图共用。"""

    key: str
    name: str
    subtitle: str
    size: int
    core: Cell
    core_buffer: int
    gates: tuple[Cell, ...]
    gate_names: tuple[str, ...]
    max_barricades: int
    start_cash: int
    income: int
    bounty_bonus: int
    budget: tuple[int, ...]
    classic_rocks: frozenset[Cell]
    random_rock_count: int
    step_range: tuple[int, int]
    max_plans: int
    min_disjoint_paths: int = 2
    emp_targets: int = 1
    hard_budget: tuple[int, ...] = ()
    difficulty: str = DEFAULT_DIFFICULTY

    def with_difficulty(self, difficulty: str = DEFAULT_DIFFICULTY) -> "MapSpec":
        """返回应用指定难度后的地图规格；standard 保持默认预算，hard 切换至高压预算。"""
        checked = validate_difficulty(difficulty)
        if checked == self.difficulty:
            return self
        if checked == "hard":
            return replace(self, budget=self.hard_budget or self.budget, difficulty="hard")
        base = MAP_SPECS.get(self.key)
        return base if base is not None else replace(self, difficulty="standard")


# 入口的顺序必须与下方的名称一一对应，供战报和界面共用。
N = 16
GATES = ((0, 2), (0, 8), (0, 13))
GATE_NAMES = ("北门", "中门", "南门")
CORE = (15, 8)
CORE_BUFFER = 2  # 炉心周围曼哈顿距离 <= 2 的格子划为护域，禁止建造建筑。
MAX_BARRICADES = 6  # 全图路障数量上限，防止无限堆叠迷宫。
MORTAR_SPLASH_RADIUS = 2  # 迫击炮溅射曼哈顿半径（含主目标同格，大范围清群）。
MORTAR_SPLASH_RATIO = 0.70  # 迫击炮溅射伤害系数（向下取整，30 伤 -> 21 溅射伤）。
HEAVY_ARMOR = 8  # 重甲固定护甲减伤（非破甲伤害单次减免 8 点，保底 1 伤；轻机枪打上去仅刮痧）。
SNIPER_PIERCES_ARMOR = True  # 狙击塔具备破甲特性，无视重甲护甲减伤。
SNIPER_HEAVY_BONUS = 18  # 狙击塔对重甲额外穿甲重创加成（24 + 18 = 42，两枪蒸发重甲）。
SNIPER_CORE_SAVE_STEPS = 3  # 狙击塔默认优先点杀重甲；若有敌军距炉心 <= 3 格则优先救核。
MG_SHADOW_BONUS = 6  # 机枪塔高频锁影加成：对高速幽影额外 +6 伤（12 + 6 = 18，一发秒杀）。
SHADOW_MORTAR_RESIST = 0.50  # 幽影灵动闪避重炮：受到迫击炮直击与溅射伤害减半（保底 1 伤）。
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
    Tower("机枪塔", 36, 5, 12, 1),
    Tower("狙击塔", 48, 7, 24, 2),
    Tower("迫击炮", 52, 5, 30, 3),
    Tower("路障", 10, 0, 0, 1),
)
UNITS = (Unit("斥候", 5, 10, 2), Unit("重甲", 22, 84, 7), Unit("幽影", 15, 14, 4))
BUDGET = (28, 36, 46, 54, 62, 72)  # 每波攻城方独立预算（标准攻势），剩余部分不结转。
HARD_BUDGET = (34, 42, 52, 60, 70, 80)  # 高压攻势每波独立预算。
HP = 20  # 炉心初始生命（更紧凑的高风险防线，漏兵代价鲜明）
START = 160  # 初始金币
INCOME = 52  # 仅成功守住非终局波次时发放
BEAM_WIDTH = 12
MAX_PLANS = 400

# 静态邻接表只计算一次。固定顺序让代价相等的路线也可复现。
ADJ = {p: tuple(sorted(q for q in GROUND if dist(p, q) == 1)) for p in GROUND}

# 从第 3 波开始为遗传优化预留部分推演额度，总上限仍由 MAX_PLANS 控制。
GA_POPULATION = 12
GA_GENERATIONS = 4
GA_MUTATION_RATE = 0.5


def _rotate_quadrants(size: int, seed_cells: tuple[Cell, ...]) -> frozenset[Cell]:
    """将单象限预设岩石按 90 度四重旋转生成对称中心图布局。"""
    cells: set[Cell] = set()
    last = size - 1
    for x, y in seed_cells:
        cx, cy = x, y
        for _ in range(4):
            cells.add((cx, cy))
            cx, cy = last - cy, cx
    return frozenset(cells)


CITADEL_N = 21
CITADEL_CORE: Cell = (10, 10)
CITADEL_GATES: tuple[Cell, ...] = ((10, 0), (20, 10), (10, 20), (0, 10))
CITADEL_GATE_NAMES: tuple[str, ...] = ("北门", "东门", "南门", "西门")
# 四门前方各设 3 格天然石屏引导分流，四角配内环斜墩与外围岩簇（总计 48 格）。
CITADEL_ROCKS: frozenset[Cell] = _rotate_quadrants(
    CITADEL_N,
    (
        (9, 4),
        (10, 4),
        (11, 4),
        (6, 6),
        (7, 6),
        (6, 7),
        (2, 3),
        (3, 3),
        (3, 4),
        (5, 2),
        (6, 2),
        (2, 6),
    ),
)

CLASSIC_SPEC = MapSpec(
    key="pass",
    name="灰壁关隘",
    subtitle="Ashwall Pass",
    size=N,
    core=CORE,
    core_buffer=CORE_BUFFER,
    gates=GATES,
    gate_names=GATE_NAMES,
    max_barricades=MAX_BARRICADES,
    start_cash=START,
    income=INCOME,
    bounty_bonus=16,
    budget=BUDGET,
    hard_budget=HARD_BUDGET,
    classic_rocks=frozenset(ROCKS),
    random_rock_count=26,
    step_range=(14, 28),
    max_plans=MAX_PLANS,
    min_disjoint_paths=2,
    emp_targets=1,
)

CITADEL_SPEC = MapSpec(
    key="citadel",
    name="余烬中庭",
    subtitle="Ember Citadel",
    size=CITADEL_N,
    core=CITADEL_CORE,
    core_buffer=3,
    gates=CITADEL_GATES,
    gate_names=CITADEL_GATE_NAMES,
    max_barricades=12,
    start_cash=240,
    income=82,
    bounty_bonus=24,
    budget=(56, 72, 90, 108, 128, 148),
    hard_budget=(78, 98, 122, 150, 180, 214),
    classic_rocks=CITADEL_ROCKS,
    random_rock_count=48,
    step_range=(10, 22),
    max_plans=600,
    min_disjoint_paths=3,
    emp_targets=2,
)

ALL_MAP_SPECS: tuple[MapSpec, ...] = (CLASSIC_SPEC, CITADEL_SPEC)
MAP_SPECS: dict[str, MapSpec] = {spec.key: spec for spec in ALL_MAP_SPECS}


def get_map_spec(key: str, difficulty: str = DEFAULT_DIFFICULTY) -> MapSpec:
    """按地图标识与难度档位查找对应的 MapSpec。未知标识、难度或非字符串时抛出 ValueError。"""
    if not isinstance(key, str) or key not in MAP_SPECS:
        raise ValueError(f"未知地图标识: {key!r}")
    return MAP_SPECS[key].with_difficulty(difficulty)
