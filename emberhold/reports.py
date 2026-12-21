"""战报持久化。回放帧保留在内存中，磁盘只保存复核决策需要的关键信息。"""

import json
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .agent import Decision
from .config import BUDGET, TOWERS, UNITS, Board, Team
from .rules import price
from .simulation import Result


@dataclass
class Battle:
    """锁定后的建筑、战前资源和战后结果。opening 另存本轮第一次建造前的状态。"""

    board: Board
    hp: int
    cash: int
    decision: Decision
    result: Result
    opening: tuple[Board, int]


def save(history: list[Battle], folder: Path | None = None) -> Path:
    """终局写入 UTF-8 文件。源码模式跟随仓库根目录，打包后跟随可执行文件。"""
    if folder is None:
        root = (
            Path(sys.executable).resolve().parent
            if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[1]
        )
        folder = root / "reports"
    folder.mkdir(parents=True, exist_ok=True)

    def orders(team: Team) -> list[dict]:
        """坐标元组由 JSON 编码为数组，使用兵种名便于脱离程序直接阅读。"""
        return [dict(unit=UNITS[k].name, path=p) for k, p in team]

    data = []
    for w, battle in enumerate(history):
        decision = battle.decision
        # 波次在文件里从 1 开始。记录预演和实战两栏，方便排查两者不一致的问题。
        data.append(
            dict(
                wave=w + 1,
                hp=battle.hp,
                coins=battle.cash,
                towers=[(p, TOWERS[k].name) for p, k in battle.board.items()],
                budget=BUDGET[w],
                orders=orders(decision.team),
                cost=price(decision.team),
                forecast=decision.forecast,
                actual=battle.result.damage,
                remaining=battle.hp - battle.result.damage,
                comparison=orders(decision.rival),
                comparison_damage=decision.alternative,
                evaluated=decision.count,
                paths=decision.paths,
                ms=decision.ms,
            )
        )
    output = folder / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    return output
