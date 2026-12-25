"""防围城规则、迫击炮溅射、幽影穿障与波次词条机制的无窗口单元测试。"""

import unittest

from emberhold.agent import Decision, plan
from emberhold.config import (
    BUDGET,
    CORE,
    CORE_ZONE,
    GATES,
    HP,
    INCOME,
    MAX_BARRICADES,
    START,
    TOWERS,
    UNITS,
    dist,
)
from emberhold.modifiers import ACTIVE_MODIFIERS, MODIFIERS, NONE_MODIFIER
from emberhold.reports import Battle
from emberhold.rules import build_error, connected, price, validate
from emberhold.runner import run_match
from emberhold.simulation import Field
from emberhold.stats import summarize_wave


class AntiTurtlingAndMechanicsTests(unittest.TestCase):
    """覆盖炉心护域、三门全连通、路障上限、幽影穿障、迫击炮溅射与全部波次词条。"""

    def test_core_buffer_zone_forbids_all_buildings(self):
        """炉心周围曼哈顿距离 <= 2 的 8 个格禁止放置任何防御塔与路障。"""
        self.assertEqual(len(CORE_ZONE), 8)
        for cell in sorted(CORE_ZONE):
            self.assertLessEqual(dist(cell, CORE), 2)
            for kind in range(len(TOWERS)):
                with self.subTest(cell=cell, kind=kind):
                    err = build_error({}, 999, cell, kind)
                    self.assertIn("炉心护域", err)

    def test_gate_sealing_and_two_disjoint_paths_rejected(self):
        """封死北门、中门或南门任一入口，或破坏双不共格通路，均须被拒绝。"""
        gate_seals = [
            ("北门", [(0, 1), (0, 3)], (1, 2)),
            ("中门", [(0, 7), (0, 9)], (1, 8)),
            ("南门", [(0, 12), (0, 14)], (1, 13)),
        ]
        for label, pre_cells, last_cell in gate_seals:
            with self.subTest(gate=label):
                board = {cell: 3 for cell in pre_cells}
                self.assertTrue(connected(set(board)))
                self.assertFalse(connected(set(board) | {last_cell}))
                err = build_error(board, 999, last_cell, 3)
                self.assertIn("不能封死", err)

        # 三门仍各自可达，但若只剩单格咽喉则仍因双通路不足被拦截。
        self.assertFalse(connected({(15, 7), (15, 9)}))

    def test_barricade_cap_enforced(self):
        """全图路障最多建造 MAX_BARRICADES 座，达到上限后拒绝继续放路障但不影响攻击塔。"""
        cells = [(2, 2), (2, 3), (2, 6), (2, 7), (2, 8), (2, 9)]
        self.assertEqual(len(cells), MAX_BARRICADES)
        board = {cell: 3 for cell in cells}
        self.assertIn("上限", build_error(board, 999, (2, 10), 3))
        self.assertEqual(build_error(board, 999, (2, 10), 0), "")
        del board[cells[0]]
        self.assertEqual(build_error(board, 999, (2, 10), 3), "")

    def test_shadow_passes_barricades_but_not_attack_towers(self):
        """第 3 波解锁的幽影可穿过路障格缩短路径，但仍不得穿过攻击塔或岩石；地面兵种须绕行。"""
        barricade_wall = {(4, 7): 3, (4, 8): 3, (4, 9): 3}
        field = Field(barricade_wall)
        ground_routes = field.routes(pass_barricades=False)
        shadow_routes = field.routes(pass_barricades=True)

        self.assertTrue(all(not (set(r) & set(barricade_wall)) for r in ground_routes))
        bypass_routes = [r for r in shadow_routes if set(r) & set(barricade_wall)]
        self.assertTrue(bypass_routes)
        self.assertLess(
            min(len(r) for r in shadow_routes),
            min(len(r) for r in ground_routes),
        )

        # 幽影走穿障路线通过校验，斥候/重甲走同路线被拒绝。
        bypass = bypass_routes[0]
        validate(barricade_wall, 2, ((2, bypass),))
        with self.assertRaises(ValueError):
            validate(barricade_wall, 2, ((0, bypass),))
        with self.assertRaises(ValueError):
            validate(barricade_wall, 2, ((1, bypass),))

        # 幽影站在路障格上仍会遭到覆盖该格的防御塔攻击，且不可穿过攻击塔。
        crossed = next(iter(set(bypass) & set(barricade_wall)))
        tower_and_barricade = {crossed: 3, (4, 6): 0}
        validate(tower_and_barricade, 2, ((2, bypass),))
        res = Field(tower_and_barricade).simulate(((2, bypass),), record=True)
        self.assertEqual(res.damage, 0)
        with self.assertRaises(ValueError):
            validate({crossed: 0}, 2, ((2, bypass),))

    def test_mortar_splash_hits_radius_one_and_records_stats(self):
        """迫击炮主目标 34 伤，距主目标 <= 1 格敌军受 17 点溅射，>= 2 格不受溅射。"""
        routes = Field({}).routes()
        mid_route = next(p for p in routes if p[0] == GATES[1])
        north_route = next(p for p in routes if p[0] == GATES[0])
        board = {(2, 8): 2}
        # 两名同格斥候在中门 (0,8)，另加一名在北门 (0,2)（距 (0,8) 曼哈顿距离 6）。
        team = ((0, mid_route), (0, mid_route), (0, north_route))
        result = Field(board).simulate(team, record=True)
        first_shots = result.frames[0].shots
        self.assertEqual(len(first_shots), 2)
        self.assertEqual(first_shots[0], ((2, 8), 0, 34, True))
        self.assertEqual(first_shots[1], ((2, 8), 1, 17, False))

        # 汇总统计应准确计入迫击炮的溅射伤害与总击杀。
        decision = Decision(team, result.damage, team, result.damage, 1, len(routes), 1)
        battle = Battle(board, HP, START, decision, result, (dict(board), START))
        summary = summarize_wave(battle, 0)
        mortar_stat = summary.towers[0]
        self.assertEqual(mortar_stat.name, "迫击炮")
        self.assertGreaterEqual(mortar_stat.damage, 51)
        self.assertEqual(mortar_stat.kills, summary.kills)

    def test_all_wave_modifiers_affect_simulation_and_match_forecast(self):
        """验证全部 6 类波次词条的规则语义，以及智能体预演与实战损血严格一致。"""
        board = {(11, 6): 1, (11, 10): 0, (12, 9): 2}

        # 1. 浓雾笼罩：所有攻击塔有效射程 -1。
        fog_field = Field(board, modifier=MODIFIERS["fog"])
        for (_, base_t), (_, fog_t) in zip(Field(board).towers, fog_field.towers, strict=True):
            self.assertEqual(fog_t.radius, base_t.radius - 1)

        # 2. 电磁干扰：仅离炉心最近的 1 座攻击塔（此处为 (12, 9)，距 (15,8) 为 4）间隔 +1。
        emp_field = Field(board, modifier=MODIFIERS["emp"])
        self.assertEqual(emp_field.jammed_towers, frozenset({(12, 9)}))
        for pos, tower in emp_field.towers:
            expected_interval = TOWERS[board[pos]].interval + (1 if pos == (12, 9) else 0)
            self.assertEqual(tower.interval, expected_interval)

        # 3. 重甲强化：初始生命 +20%。
        armored = MODIFIERS["armored"]
        self.assertEqual(armored.unit_health(0), round(UNITS[0].health * 1.2))
        self.assertEqual(armored.unit_health(1), round(UNITS[1].health * 1.2))

        # 4. 强袭增援：预算 +15%（向下取整）。
        surge = MODIFIERS["surge"]
        self.assertEqual(surge.effective_budget(3), int(BUDGET[3] * 1.15))

        # 5. 暗影突袭：幽影造价 -4，其余兵种不变。
        raid = MODIFIERS["shadow_raid"]
        self.assertEqual(raid.unit_cost(2), UNITS[2].cost - 4)
        self.assertEqual(raid.unit_cost(0), UNITS[0].cost)
        self.assertEqual(price(((2, Field(board).routes()[0]),), raid), UNITS[2].cost - 4)

        # 6. 余烬悬赏：守住非终局波次额外发放 +12 金币。
        bounty = MODIFIERS["bounty"]
        mods = (NONE_MODIFIER, bounty, NONE_MODIFIER, NONE_MODIFIER, NONE_MODIFIER, NONE_MODIFIER)
        history = run_match([(1, 11, 6), (1, 11, 10)], modifiers=mods)
        self.assertGreaterEqual(len(history), 3)
        self.assertEqual(history[2].cash, history[1].cash + INCOME + bounty.bonus_income)

        # 全部词条下智能体推演与正式模拟损血严格相等。
        for mod in ACTIVE_MODIFIERS:
            wave_idx = max(2, mod.min_wave)
            with self.subTest(modifier=mod.key):
                d = plan(board, wave_idx, HP, limit=80, modifier=mod)
                out = Field(board, modifier=mod).simulate(d.team, record=True, hp=HP)
                self.assertEqual(out.damage, d.forecast)
                self.assertGreaterEqual(d.forecast, d.alternative)


if __name__ == "__main__":
    unittest.main()
