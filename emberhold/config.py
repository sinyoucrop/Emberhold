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


class FireGate(NamedTuple):
    """按指定塔的真实装填窗口放行。位置为路径下标，先锋与预备兵用编队编号。"""

    step: int
    towers: tuple[Cell, ...]
    lead: int
    reserve: int = -1
    window: int = 1
    timeout: int = 6


class Order(NamedTuple):
    """单个敌军单位的完整行动指令，兼容旧版 (kind, path) 二元组语义。"""

    kind: int
    path: Route
    delay: int = 0
    rally: int = 0
    gate: FireGate | tuple[()] = ()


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


DIFFICULTIES: tuple[str, ...] = ("novice", "standard", "hard", "extreme")
DEFAULT_DIFFICULTY = "standard"


@dataclass(frozen=True)
class DifficultyProfile:
    """统一难度档位配置：将敌军兵力预算档位与底层 AI 策略整合为单一可选难度。"""

    key: str
    label: str  # 简短中文名：新手 / 标准 / 困难 / 极难
    short_label: str  # 简短中文名（与 label 一致，供徽章/紧凑按钮使用）
    tagline: str  # 简明定位（给难度条详情卡展示）
    description: str  # 完整机制说明（供 tooltip 与详情卡展示）
    ai_mode: str  # 绑定的底层 AI 策略："basic" 或 "tactical"
    accent: str  # UI 主题强调色名："teal" / "cyan" / "orange" / "red"


_DIFFICULTY_PROFILE_LIST: tuple[DifficultyProfile, ...] = (
    DifficultyProfile(
        key="novice",
        label="新手",
        short_label="新手",
        tagline="宽松预算 · 基础直攻（地面最短路）",
        description=(
            "宽松兵力预算 + 基础直攻 AI（仅走地面最短路，不启用协同），适合新手上手与无协同对照组。"
        ),
        ai_mode="basic",
        accent="teal",
    ),
    DifficultyProfile(
        key="standard",
        label="标准",
        short_label="标准",
        tagline="标准预算 · 完整协同 AI",
        description=(
            "标准兵力预算 + 完整协同 AI（避火、穿障、遗传优化、分兵、错峰、诱射），推荐主力体验。"
        ),
        ai_mode="tactical",
        accent="cyan",
    ),
    DifficultyProfile(
        key="hard",
        label="困难",
        short_label="困难",
        tagline="进阶预算 · 完整协同 AI",
        description=(
            "进阶兵力预算 + 与标准档完全一致的完整协同 AI 及推演参数，仅提升预算使压迫感显著增强。"
        ),
        ai_mode="tactical",
        accent="orange",
    ),
    DifficultyProfile(
        key="extreme",
        label="极难",
        short_label="极难",
        tagline="高压预算 · 完整协同 AI",
        description=(
            "课堂展示高压预算 + 与标准档完全一致的完整协同 AI 及推演参数，需精密布局惊险守城。"
        ),
        ai_mode="tactical",
        accent="red",
    ),
)

DIFFICULTY_PROFILES: dict[str, DifficultyProfile] = {
    profile.key: profile for profile in _DIFFICULTY_PROFILE_LIST
}
DIFFICULTY_LABELS: dict[str, str] = {
    profile.key: profile.label for profile in _DIFFICULTY_PROFILE_LIST
}
DIFFICULTY_SHORT_LABELS: dict[str, str] = {
    profile.key: profile.short_label for profile in _DIFFICULTY_PROFILE_LIST
}
DIFFICULTY_DESCRIPTIONS: dict[str, str] = {
    profile.key: profile.description for profile in _DIFFICULTY_PROFILE_LIST
}


def validate_difficulty(difficulty: str) -> str:
    """校验并返回合法难度档位标识；非法类型或未知档位抛出 ValueError。"""
    if not isinstance(difficulty, str) or difficulty not in DIFFICULTY_PROFILES:
        raise ValueError(f"未知难度档位: {difficulty!r}，可选值为 {', '.join(DIFFICULTIES)}")
    return difficulty


def get_difficulty_profile(difficulty: str) -> DifficultyProfile:
    """按难度档位标识返回对应的 DifficultyProfile；未知档位或非字符串抛出 ValueError。"""
    return DIFFICULTY_PROFILES[validate_difficulty(difficulty)]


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
    novice_budget: tuple[int, ...] = ()
    hard_budget: tuple[int, ...] = ()
    extreme_budget: tuple[int, ...] = ()
    difficulty: str = DEFAULT_DIFFICULTY

    def budget_for(self, difficulty: str) -> tuple[int, ...]:
        """返回指定难度档位对应的每波兵力预算元组；未知档位抛出 ValueError。"""
        checked = validate_difficulty(difficulty)
        if checked == "novice":
            return self.novice_budget or self.budget
        if checked == "hard":
            return self.hard_budget or self.budget
        if checked == "extreme":
            return self.extreme_budget or self.hard_budget or self.budget
        base = MAP_SPECS.get(self.key)
        if self.difficulty != "standard" and base is not None:
            return base.budget
        return self.budget

    def with_difficulty(self, difficulty: str = DEFAULT_DIFFICULTY) -> "MapSpec":
        """返回应用指定难度后的地图规格，仅切换预算与难度标识。

        从 MAP_SPECS.get(self.key) 读取基准规格，避免连续切换时丢失原始标准预算；
        max_plans、start_cash、income、core_buffer 等其余字段保持不变。
        """
        checked = validate_difficulty(difficulty)
        if checked == self.difficulty:
            return self
        base = MAP_SPECS.get(self.key)
        if checked == "standard":
            target_budget = base.budget if base is not None else self.budget
        else:
            target_budget = self.budget_for(checked)
        return replace(self, budget=target_budget, difficulty=checked)


# 入口的顺序必须与下方的名称一一对应，供战报和界面共用。
N = 16
GATES = ((0, 2), (0, 8), (0, 13))
GATE_NAMES = ("北门", "中门", "南门")
CORE = (15, 8)
CORE_BUFFER = 2  # 炉心周围曼哈顿距离 <= 2 的格子划为护域，禁止建造建筑。
MAX_BARRICADES = 6  # 全图路障数量上限，防止无限堆叠迷宫。
MORTAR_SPLASH_RADIUS = 2  # 迫击炮溅射曼哈顿半径（含主目标同格，覆盖 13 格菱形清群区）。
MORTAR_SPLASH_RATIO = 0.65  # 溅射取整后再计算兵种抗性。
HEAVY_ARMOR = 9  # 重甲固定护甲减伤（非破甲伤害单次减免 9 点，保底 1 伤；机枪 5、迫击炮直击 33）。
SNIPER_PIERCES_ARMOR = True  # 狙击塔具备破甲特性，无视重甲护甲减伤。
SNIPER_HEAVY_BONUS = 26  # 狙击塔对重甲额外穿甲加成（13 + 26 = 39，3 枪 / 7 拍击杀 108 血重甲）。
MG_SHADOW_BONUS = 4  # 机枪塔高频锁影加成：对高速幽影额外 +4 伤（14 + 4 = 18，1 拍秒杀幽影）。
MG_MAGAZINE = 3
MG_RELOAD = 3
SHADOW_MORTAR_RESIST = (
    0.20  # 幽影灵动闪避重炮：受到迫击炮直击与溅射伤害按 0.20 倍结算（保底 1 伤）。
)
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
    Tower("机枪塔", 38, 4, 14, 1),
    Tower("狙击塔", 50, 7, 13, 3),
    Tower("迫击炮", 46, 5, 42, 4),
    Tower("路障", 12, 0, 0, 1),
)
UNITS = (Unit("斥候", 6, 14, 2), Unit("重甲", 22, 108, 7), Unit("幽影", 15, 18, 3))
NOVICE_BUDGET = (18, 24, 32, 40, 48, 56)  # 新手档每波攻城方独立预算。
BUDGET = (25, 36, 48, 57, 69, 84)  # 每波攻城方独立预算（标准档），剩余部分不结转。
HARD_BUDGET = (27, 39, 51, 63, 75, 90)  # 困难档每波独立预算。
EXTREME_BUDGET = (29, 41, 54, 74, 84, 96)  # 极难档每波独立预算。
HP = 20  # 炉心初始生命（更紧凑的高风险防线，漏兵代价鲜明）
START = 144  # 初始金币
INCOME = 46  # 仅成功守住非终局波次时发放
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
    bounty_bonus=14,
    budget=BUDGET,
    novice_budget=NOVICE_BUDGET,
    hard_budget=HARD_BUDGET,
    extreme_budget=EXTREME_BUDGET,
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
    start_cash=224,
    income=76,
    bounty_bonus=20,
    budget=(54, 72, 96, 110, 152, 174),
    novice_budget=(38, 50, 62, 76, 90, 106),
    hard_budget=(60, 80, 106, 130, 156, 186),
    extreme_budget=(66, 88, 114, 142, 172, 204),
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
