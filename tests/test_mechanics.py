"""防围城规则、迫击炮溅射、幽影穿障与波次词条机制的无窗口单元测试。"""

import unittest

from emberhold.agent import Decision, plan
from emberhold.config import (
    BUDGET,
    CITADEL_SPEC,
    CLASSIC_SPEC,
    CORE,
    CORE_ZONE,
    GATES,
    HEAVY_ARMOR,
    HP,
    INCOME,
    MAX_BARRICADES,
    MG_SHADOW_BONUS,
    MORTAR_SPLASH_RADIUS,
    MORTAR_SPLASH_RATIO,
    SHADOW_MORTAR_RESIST,
    SNIPER_HEAVY_BONUS,
    START,
    TOWERS,
    UNITS,
    dist,
)
from emberhold.modifiers import ACTIVE_MODIFIERS, MODIFIERS, NONE_MODIFIER
from emberhold.reports import Battle
from emberhold.rules import (
    build_error,
    connected,
    has_adjacent_attack_tower,
    price,
    valid_tower_spacing,
    validate,
)
from emberhold.runner import run_match
from emberhold.simulation import Field, effective_damage
from emberhold.stats import summarize_wave
from emberhold.terrain import CITADEL_MAP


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

    def test_mortar_splash_hits_radius_two_and_records_stats(self):
        """迫击炮半径 2 格 75% 溅射清群斥候；幽影对迫击炮伤害按 0.50 倍结算。"""
        routes = Field({}).routes()
        mid_route = next(p for p in routes if p[0] == GATES[1])
        north_route = next(p for p in routes if p[0] == GATES[0])
        board = {(2, 8): 2}
        # 两名同格斥候在中门 (0,8)，另加一名在北门 (0,2)（距 (0,8) 曼哈顿距离 6 > 溅射半径）。
        team = ((0, mid_route), (0, mid_route), (0, north_route))
        result = Field(board).simulate(team, record=True)
        first_shots = result.frames[0].shots
        expected_direct = TOWERS[2].damage
        expected_splash = int(expected_direct * MORTAR_SPLASH_RATIO)
        self.assertEqual(MORTAR_SPLASH_RADIUS, 2)
        self.assertEqual(len(first_shots), 2)
        self.assertEqual(first_shots[0], ((2, 8), 0, expected_direct, True))
        # 斥候 12 血被迫击炮 75%（16 点）溅射一发清群；幽影 18 血按 0.50 系数受炮火伤害后均存活。
        self.assertEqual(first_shots[1], ((2, 8), 1, expected_splash, True))
        shadow_res = Field(board).simulate(((2, mid_route), (2, mid_route)), record=True)
        expected_shadow_direct = max(1, int(expected_direct * SHADOW_MORTAR_RESIST))
        expected_shadow_splash = max(1, int(expected_splash * SHADOW_MORTAR_RESIST))
        self.assertEqual(shadow_res.frames[0].shots[0], ((2, 8), 0, expected_shadow_direct, False))
        self.assertEqual(shadow_res.frames[0].shots[1], ((2, 8), 1, expected_shadow_splash, False))

        # 距离主目标恰好 2 格的单位也会吃到溅射伤害，距离 3 格则不受波及。
        from emberhold.config import Order

        # 迫击炮置于 (6, 8)（偶数拍开火）：第 2 拍时 0 号斥候位于 (2,8)，delay=2 的 1 号斥候刚入 (0,8)，恰好相距 2 格。
        boundary_team = (Order(0, mid_route, delay=0), Order(0, mid_route, delay=2))
        boundary_res = Field({(6, 8): 2}).simulate(boundary_team, record=True)
        self.assertEqual(boundary_res.splash_hits, 1)
        far_team = (Order(0, mid_route, delay=0), Order(0, mid_route, delay=3))
        far_res = Field({(6, 8): 2}).simulate(far_team, record=True)
        self.assertEqual(far_res.splash_hits, 0)

        # 汇总统计应准确计入迫击炮的溅射伤害与总击杀。
        decision = Decision(team, result.damage, team, result.damage, 1, len(routes), 1)
        battle = Battle(board, HP, START, decision, result, (dict(board), START))
        summary = summarize_wave(battle, 0)
        mortar_stat = summary.towers[0]
        self.assertEqual(mortar_stat.name, "迫击炮")
        self.assertGreaterEqual(mortar_stat.damage, expected_direct + expected_splash)
        self.assertEqual(mortar_stat.kills, summary.kills)

    def test_attack_tower_8_neighbor_spacing_and_barricade_exemption(self):
        """攻击塔 8 邻（含正交与斜邻）均禁止再建攻击塔；路障不受限制且不阻挡邻格建攻击塔。"""
        center_cell = (5, 5)
        board = {center_cell: 0}
        self.assertTrue(valid_tower_spacing(board))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                cell = (center_cell[0] + dx, center_cell[1] + dy)
                with self.subTest(neighbor=cell):
                    self.assertTrue(has_adjacent_attack_tower(board, cell))
                    for attack_kind in (0, 1, 2):
                        err = build_error(board, 999, cell, attack_kind)
                        self.assertIn("攻击塔不能紧贴相邻", err)
                    # 路障允许紧贴攻击塔建造。
                    self.assertEqual(build_error(board, 999, cell, 3), "")

        # 切比雪夫距离为 2 的格子允许建攻击塔；路障贴邻攻击塔仍保持整板合法。
        self.assertEqual(build_error(board, 999, (7, 5), 1), "")
        self.assertEqual(build_error(board, 999, (7, 7), 2), "")
        self.assertTrue(valid_tower_spacing({(5, 5): 0, (6, 5): 3, (6, 6): 3, (7, 5): 1}))
        self.assertFalse(valid_tower_spacing({(5, 5): 0, (6, 6): 1}))

    def test_heavy_armor_and_sniper_piercing_mechanics(self):
        """重甲高甲抗机枪/迫击炮；狙击破甲重创重甲；机枪高频锁影一拍击杀幽影。"""
        self.assertEqual(effective_damage(12, 0, 0), 12)
        self.assertEqual(effective_damage(12, 0, 1), 12 - HEAVY_ARMOR)
        self.assertEqual(effective_damage(12, 0, 2), 12 + MG_SHADOW_BONUS)
        self.assertEqual(effective_damage(23, 1, 1), 23 + SNIPER_HEAVY_BONUS)
        self.assertEqual(effective_damage(22, 2, 1), 22 - HEAVY_ARMOR)
        self.assertEqual(effective_damage(22, 2, 2), int(22 * SHADOW_MORTAR_RESIST))
        self.assertEqual(effective_damage(2, 0, 1), 1)
        self.assertEqual(effective_damage(0, 0, 1), 0)

        # 实战模拟校验：机枪打重甲仅 3 伤刮痧、打幽影高频锁影一拍秒杀（12+6=18 >= 18）；狙击穿甲重创重甲（23+16=39）。
        mid_route = next(p for p in Field({}).routes() if p[0] == GATES[1])
        mg_res = Field({(2, 8): 0}).simulate(((1, mid_route),), record=True)
        self.assertEqual(mg_res.frames[0].shots[0][2], TOWERS[0].damage - HEAVY_ARMOR)

        mg_shadow = Field({(2, 8): 0}).simulate(((2, mid_route),), record=True)
        self.assertEqual(mg_shadow.frames[0].shots[0][2], TOWERS[0].damage + MG_SHADOW_BONUS)
        self.assertTrue(mg_shadow.frames[0].shots[0][3])
        self.assertEqual(mg_shadow.damage, 0)

        sniper_res = Field({(2, 8): 1}).simulate(((1, mid_route),), record=True)
        self.assertEqual(sniper_res.frames[0].shots[0][2], TOWERS[1].damage + SNIPER_HEAVY_BONUS)

        mortar_res = Field({(2, 8): 2}).simulate(((1, mid_route), (1, mid_route)), record=True)
        self.assertEqual(mortar_res.frames[0].shots[0][2], TOWERS[2].damage - HEAVY_ARMOR)
        self.assertEqual(
            mortar_res.frames[0].shots[1][2],
            max(1, (int(TOWERS[2].damage * MORTAR_SPLASH_RATIO) - HEAVY_ARMOR) // 3),
        )

    def test_all_towers_target_nearest_to_tower(self):
        """机枪、狙击、迫击炮均严格锁定距塔本身最近的目标（同距依次比剩余步数、低生命与小编号）。"""
        # (0, 6) 距北门 (0, 2) 为 4、距中门 (0, 8) 为 2，第 0 拍两门单位均在三类塔射程内。
        tower_pos = (0, 6)
        for tower_kind in (0, 1, 2):
            with self.subTest(tower_kind=tower_kind):
                field = Field({tower_pos: tower_kind})
                routes = field.routes()
                north_route = next(p for p in routes if p[0] == GATES[0])
                mid_route = next(p for p in routes if p[0] == GATES[1])
                # 斥候在中门（距塔 2），重甲在北门（距塔 4）：全部塔（含狙击塔）必须先打近距斥候。
                team_scout_near = ((1, north_route), (0, mid_route))
                res_scout = field.simulate(team_scout_near, record=True)
                self.assertEqual(res_scout.frames[0].shots[0][1], 1)

                # 重甲在中门（距塔 2），幽影在北门（距塔 4）：全部塔必须先打近距重甲。
                team_heavy_near = ((1, mid_route), (2, north_route))
                res_heavy = field.simulate(team_heavy_near, record=True)
                self.assertEqual(res_heavy.frames[0].shots[0][1], 0)

    def test_citadel_emp_scales_to_two_towers(self):
        """电磁干扰在灰壁关隘干扰 1 座最近塔，在余烬中庭干扰 2 座最近塔，并同步更新文案。"""
        emp = MODIFIERS["emp"]
        self.assertEqual(emp.effective_emp_count(CLASSIC_SPEC), 1)
        self.assertEqual(emp.effective_emp_count(CITADEL_SPEC), 2)
        self.assertIn("1 座", emp.summary_for(CLASSIC_SPEC))
        self.assertIn("2 座", emp.summary_for(CITADEL_SPEC))

        citadel_board = {(8, 8): 1, (12, 8): 1, (12, 12): 2, (8, 5): 0}
        emp_field = Field(citadel_board, terrain=CITADEL_MAP, modifier=emp)
        self.assertEqual(len(emp_field.jammed_towers), 2)
        self.assertEqual(emp_field.jammed_towers, frozenset({(8, 8), (12, 8)}))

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

        # 5. 暗影突袭：幽影造价 -2，其余兵种不变。
        raid = MODIFIERS["shadow_raid"]
        self.assertEqual(raid.unit_cost(2), UNITS[2].cost - raid.shadow_discount)
        self.assertEqual(raid.unit_cost(0), UNITS[0].cost)
        self.assertEqual(
            price(((2, Field(board).routes()[0]),), raid), UNITS[2].cost - raid.shadow_discount
        )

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
