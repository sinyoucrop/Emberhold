"""可复现随机波次词条（战场事件）模块。零 pygame 依赖，供模拟、智能体与界面共用。"""

import random
from dataclasses import dataclass

from .config import BUDGET, CLASSIC_SPEC, UNITS, MapSpec


@dataclass(frozen=True)
class WaveModifier:
    """单波战场词条配置。所有数值影响均在开战前锁定，保证预演与实战严格一致。"""

    key: str
    name: str
    summary: str
    range_delta: int = 0
    emp_count: int = 0
    hp_scale: float = 1.0
    budget_scale: float = 1.0
    shadow_discount: int = 0
    bonus_income: int = 0
    min_wave: int = 0

    @property
    def is_none(self) -> bool:
        """是否为无效果的常规波次。"""
        return self.key == "none"

    @property
    def is_positive(self) -> bool:
        """是否为对防守方有利的正收益词条。"""
        return self.bonus_income > 0

    def effective_budget(
        self,
        wave: int,
        base_budget: tuple[int, ...] = BUDGET,
    ) -> int:
        """返回本波应用词条后的攻城总预算（向下取整）。"""
        if type(wave) is not int or not 0 <= wave < len(base_budget):
            raise ValueError(f"波次索引无效: {wave!r}")
        if self.budget_scale == 1.0:
            return base_budget[wave]
        return int(base_budget[wave] * self.budget_scale)

    def effective_bonus_income(self, spec: MapSpec = CLASSIC_SPEC) -> int:
        """返回本波词条在指定地图规格下的守城额外悬赏金币。"""
        if not self.bonus_income:
            return 0
        return spec.bounty_bonus

    def effective_emp_count(self, spec: MapSpec = CLASSIC_SPEC) -> int:
        """返回本波词条在指定地图规格下受电磁干扰的攻击塔数量。"""
        if self.emp_count <= 0:
            return 0
        return spec.emp_targets

    def summary_for(self, spec: MapSpec = CLASSIC_SPEC) -> str:
        """返回适配指定地图规格的词条说明文案。"""
        if self.bonus_income:
            return f"守住本波额外奖励 +{spec.bounty_bonus} 金币"
        if self.emp_count > 0:
            return f"离炉心最近的 {self.effective_emp_count(spec)} 座攻击塔开火间隔 +1"
        return self.summary

    def unit_cost(self, kind: int) -> int:
        """返回指定兵种在本波词条下的有效造价。"""
        if type(kind) is not int or not 0 <= kind < len(UNITS):
            raise ValueError(f"兵种编号无效: {kind!r}")
        cost = UNITS[kind].cost
        if kind == 2 and self.shadow_discount:
            return max(1, cost - self.shadow_discount)
        return cost

    def unit_health(self, kind: int) -> int:
        """返回指定兵种在本波词条下的有效初始生命值。"""
        if type(kind) is not int or not 0 <= kind < len(UNITS):
            raise ValueError(f"兵种编号无效: {kind!r}")
        base = UNITS[kind].health
        if self.hp_scale == 1.0:
            return base
        return max(1, round(base * self.hp_scale))

    def effective_radius(self, base_radius: int) -> int:
        """返回攻击塔应用词条后的有效射程；路障（射程 0）始终保持 0。"""
        if base_radius <= 0:
            return 0
        return max(1, base_radius + self.range_delta)


NONE_MODIFIER = WaveModifier(
    key="none",
    name="常规攻势",
    summary="无特殊战场变化",
)

ALL_MODIFIERS: tuple[WaveModifier, ...] = (
    NONE_MODIFIER,
    WaveModifier(
        key="fog",
        name="浓雾笼罩",
        summary="全部攻击塔射程 -1（最低 1）",
        range_delta=-1,
        min_wave=1,
    ),
    WaveModifier(
        key="emp",
        name="电磁干扰",
        summary="离炉心最近的 1 座攻击塔开火间隔 +1",
        emp_count=1,
        min_wave=1,
    ),
    WaveModifier(
        key="armored",
        name="重甲强化",
        summary="本波敌军初始生命 +20%",
        hp_scale=1.2,
        min_wave=1,
    ),
    WaveModifier(
        key="surge",
        name="强袭增援",
        summary="本波攻城兵力预算 +15%",
        budget_scale=1.15,
        min_wave=1,
    ),
    WaveModifier(
        key="shadow_raid",
        name="暗影突袭",
        summary="本波幽影造价 -3（可穿路障突防）",
        shadow_discount=3,
        min_wave=2,
    ),
    WaveModifier(
        key="bounty",
        name="余烬悬赏",
        summary="守住本波额外奖励 +14 金币",
        bonus_income=14,
        min_wave=1,
    ),
)

MODIFIERS: dict[str, WaveModifier] = {mod.key: mod for mod in ALL_MODIFIERS}
ACTIVE_MODIFIERS: tuple[WaveModifier, ...] = tuple(mod for mod in ALL_MODIFIERS if not mod.is_none)


def get_modifier(key: str) -> WaveModifier:
    """按词条标识查找对应 WaveModifier。未知标识或非字符串时抛出 ValueError。"""
    if not isinstance(key, str) or key not in MODIFIERS:
        raise ValueError(f"未知波次词条标识: {key!r}")
    return MODIFIERS[key]


def roll_modifiers(seed: int, waves: int = len(BUDGET)) -> tuple[WaveModifier, ...]:
    """按固定整数种子确定性抽取整局波次词条序列。

    规则依据与边界条件：
    - 第 1 波（索引 0）固定为常规攻势（NONE_MODIFIER），降低首波开局门槛。
    - 第 2 波起从符合解锁波次条件的词条中抽取，禁止连续两波抽到同一词条。
    - 正收益词条（余烬悬赏）仅在非终局波次出现，整局最多 1 次。
    - seed 或 waves 类型/范围非法时抛出 ValueError。
    """
    if type(seed) is not int:
        raise ValueError(f"随机种子必须是整数，实际为 {seed!r}")
    if type(waves) is not int or not 1 <= waves <= len(BUDGET):
        raise ValueError(f"波次数量超出合法范围 [1, {len(BUDGET)}]: {waves!r}")

    rng = random.Random((seed * 2654435761) ^ 0x5A179E37)
    result: list[WaveModifier] = []
    bounty_used = False

    for wave_idx in range(waves):
        if wave_idx == 0:
            result.append(NONE_MODIFIER)
            continue
        prev_key = result[-1].key
        pool = [
            mod
            for mod in ACTIVE_MODIFIERS
            if wave_idx >= mod.min_wave
            and mod.key != prev_key
            and not (bounty_used and mod.is_positive)
        ]
        chosen = rng.choice(pool)
        # 只重抽原本落在末波的悬赏，保留其他种子的抽签结果及短序列前缀。
        if wave_idx == len(BUDGET) - 1 and chosen.is_positive:
            chosen = rng.choice([mod for mod in pool if not mod.is_positive])
        if chosen.is_positive:
            bounty_used = True
        result.append(chosen)

    return tuple(result)
