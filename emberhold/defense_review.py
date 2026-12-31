"""战报的单建筑移除实验。固定原指令和允许敌方重新规划是两个不同的问题。"""

from collections.abc import Sequence
from dataclasses import dataclass

from .agent import Decision, plan, validate_ai_mode
from .config import Board, Cell, Team, get_difficulty_profile
from .defense_memory import prefer_less_covered
from .modifiers import WaveModifier, get_modifier
from .reports import Battle
from .simulation import Field
from .terrain import MapLayout


def plan_wave(
    board: Board,
    hp: int,
    previous: Sequence[Battle],
    terrain: MapLayout,
    modifier: WaveModifier,
    seed: int | None,
    *,
    ai_mode: str | None = None,
) -> Decision:
    """正式进攻与战后重算共用同一入口，只允许用本波之前的防线破平局。

    ai_mode 为 None 时按 terrain.spec.difficulty 绑定策略自动解析；显式传入时严格遵循。
    """
    resolved_ai_mode = (
        get_difficulty_profile(terrain.spec.difficulty).ai_mode
        if ai_mode is None
        else validate_ai_mode(ai_mode)
    )
    wave = len(previous)
    decision = plan(
        board,
        wave,
        hp,
        terrain=terrain,
        modifier=modifier,
        seed=seed,
        ai_mode=resolved_ai_mode,
    )
    if wave and not terrain.is_classic and resolved_ai_mode != "basic":
        decision = prefer_less_covered(decision, (b.board for b in previous))
    return decision


@dataclass(frozen=True)
class Outcome:
    """从同一战前生命开始，直至本波自然结束或炉心耗尽。"""

    team: Team
    damage: int
    leaks: int


@dataclass(frozen=True)
class Removal:
    """损血差为正表示移除后更差。不要把多座建筑的差值相加。"""

    cell: Cell
    kind: int
    actual: Outcome
    fixed: Outcome

    @property
    def delta(self) -> int:
        return self.fixed.damage - self.actual.damage


class DefenseReview:
    """逐座移除一栋建筑，其他格保持原样。没有出售、退款或下一波收入。"""

    def __init__(self, history: Sequence[Battle], index: int, terrain: MapLayout):
        if not 0 <= index < len(history):
            raise ValueError("请选择已结算的波次")
        battle = history[index]
        rocks = terrain.spec.classic_rocks if battle.rocks is None else frozenset(battle.rocks)
        if (
            battle.map_key != terrain.spec.key
            or battle.difficulty != terrain.spec.difficulty
            or rocks != terrain.rocks
        ):
            raise ValueError("战报与地图不匹配")
        self.terrain = terrain
        self.modifier = get_modifier(battle.modifier)
        self.ai_mode = validate_ai_mode(battle.ai_mode)
        self.hp = battle.hp
        self.seed = battle.seed
        self.previous = history[:index]
        self.board = dict(battle.board)
        self.actual = Outcome(battle.decision.team, battle.result.damage, battle.result.leaks)
        self._replanned: dict[Cell, Outcome] = {}
        self.rows = tuple(
            sorted(
                (self._remove(p) for p in self.board),
                key=lambda row: (-row.delta, -row.fixed.leaks, row.cell),
            )
        )

    def _without(self, cell: Cell) -> Board:
        if cell not in self.board:
            raise ValueError("该位置在本波没有建筑")
        board = self.board.copy()
        del board[cell]
        return board

    def _simulate(self, board: Board, team: Team) -> Outcome:
        field = Field(board, terrain=self.terrain, modifier=self.modifier)
        result = field.simulate(team, hp=self.hp)
        return Outcome(team, result.damage, result.leaks)

    def _remove(self, cell: Cell) -> Removal:
        """拆除只会开放格子，原路径仍合法。集结点、干扰目标与开火按新防线重算。"""
        fixed = self._simulate(self._without(cell), self.actual.team)
        return Removal(cell, self.board[cell], self.actual, fixed)

    def cached(self, cell: Cell) -> Outcome | None:
        return self._replanned.get(cell)

    def replan(self, cell: Cell) -> Outcome:
        """按需重新选兵和选路，每格仅搜索一次。保留搜索变差的结果，不截断差值。"""
        if cell not in self._replanned:
            board = self._without(cell)
            decision = plan_wave(
                board,
                self.hp,
                self.previous,
                self.terrain,
                self.modifier,
                self.seed,
                ai_mode=self.ai_mode,
            )
            result = self._simulate(board, decision.team)
            if result.damage != decision.forecast:
                raise RuntimeError("战后试算与推演伤害不一致")
            self._replanned[cell] = result
        return self._replanned[cell]
