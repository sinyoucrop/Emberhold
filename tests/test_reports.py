"""战报读取与校验回归测试。所有临时文件均写入系统临时目录。"""

import copy
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from emberhold.agent import plan
from emberhold.config import BUDGET, CLASSIC_SPEC, CORE, GATES, HP, INCOME, ROCKS, START, TOWERS
from emberhold.reports import Battle, load, save
from emberhold.simulation import Field
from scripts.balance import LAYOUTS

EXPECTED_KEYS = {
    "wave",
    "hp",
    "coins",
    "towers",
    "budget",
    "orders",
    "cost",
    "forecast",
    "actual",
    "remaining",
    "comparison",
    "comparison_damage",
    "evaluated",
    "paths",
    "ms",
}


def _build_match(spec: list[tuple[int, int, int]]) -> list[Battle]:
    """按固定购买顺序模拟整局战斗，生成可用于存读往返测试的 Battle 列表。"""
    board: dict[tuple[int, int], int] = {}
    cash = START
    hp = HP
    queue = list(spec)
    history: list[Battle] = []
    for w in range(len(BUDGET)):
        opening = (dict(board), cash)
        while queue and cash >= TOWERS[queue[0][0]].cost:
            kind, x, y = queue.pop(0)
            board[x, y] = kind
            cash -= TOWERS[kind].cost
        decision = plan(board, w, hp)
        result = Field(board).simulate(decision.team, True, hp)
        history.append(Battle(dict(board), hp, cash, decision, result, opening))
        hp -= result.damage
        if not hp:
            break
        cash += INCOME
    return history


def _write_json(folder: Path, data: object, name: str = "sample.json") -> Path:
    """将测试数据以 UTF-8 JSON 写入临时目录。"""
    target = folder / name
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
    return target


class ReportLoaderTests(unittest.TestCase):
    """覆盖 reports.load 的正常往返、结构/类型校验、规则校验与重算一致性校验。"""

    def _single_wave_data(self) -> list[dict]:
        """生成一份单波空地合法战报 JSON 数据，便于用例就地拷贝篡改。"""
        decision = plan({}, 0, HP)
        result = Field({}).simulate(decision.team, True, HP)
        battle = Battle({}, HP, START, decision, result, ({}, START))
        with tempfile.TemporaryDirectory() as folder:
            output = save([battle], Path(folder))
            return json.loads(output.read_text(encoding="utf8"))

    def test_roundtrip_partial_and_full_matches(self):
        """单波局部、六波获胜和提前失守战报均可完整往返，且不改变原有存档字段。"""
        decision = plan({}, 0, HP)
        result = Field({}).simulate(decision.team, True, HP)
        single = [Battle({}, HP, START, decision, result, ({}, START))]
        cases = [
            ("单波空地", single),
            ("双狙通关", _build_match(LAYOUTS["双狙"])),
            ("空地失守", _build_match(LAYOUTS["空地"])),
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for label, history in cases:
                with self.subTest(case=label):
                    output = save(history, root)
                    raw = json.loads(output.read_text(encoding="utf8"))
                    self.assertTrue(all(set(item) == EXPECTED_KEYS for item in raw))
                    loaded = load(str(output) if label == "单波空地" else output)
                    self.assertEqual(len(loaded), len(history))
                    for expected, actual in zip(history, loaded):
                        self.assertEqual(actual.board, expected.board)
                        self.assertEqual(actual.hp, expected.hp)
                        self.assertEqual(actual.cash, expected.cash)
                        self.assertEqual(actual.decision, expected.decision)
                        self.assertEqual(actual.result, expected.result)
                        self.assertEqual(actual.opening, (expected.board, expected.cash))
                        actual.opening[0][(0, 0)] = 3
                        self.assertNotIn((0, 0), actual.board)

    def test_missing_file_and_invalid_json_envelope(self):
        """缺失文件抛出 FileNotFoundError；坏编码、坏 JSON、空/超长/缺字段抛出 ValueError。"""
        base = self._single_wave_data()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(FileNotFoundError):
                load(root / "missing.json")

            bad_utf8 = root / "bad_utf8.json"
            bad_utf8.write_bytes(b"\xff\xfe\x00")
            with self.assertRaises(UnicodeDecodeError):
                load(bad_utf8)

            bad_json = root / "bad.json"
            bad_json.write_text("{not-json", encoding="utf8")
            with self.assertRaises(ValueError):
                load(bad_json)

            for label, payload in [
                ("dict", {}),
                ("empty", []),
                ("too_many_waves", base * (len(BUDGET) + 1)),
                ("non_dict_entry", [123]),
            ]:
                with self.subTest(envelope=label):
                    with self.assertRaises(ValueError):
                        load(_write_json(root, payload, f"{label}.json"))

            for key in sorted(EXPECTED_KEYS):
                with self.subTest(missing_key=key):
                    tampered = copy.deepcopy(base)
                    del tampered[0][key]
                    with self.assertRaises(ValueError):
                        load(_write_json(root, tampered, f"miss_{key}.json"))

            extended = copy.deepcopy(base)
            extended[0]["future_note"] = "ignored"
            self.assertEqual(len(load(_write_json(root, extended, "extended.json"))), 1)

    def test_rejects_bad_types_and_wave_chain(self):
        """拒绝 bool/float 冒充整数，以及波次不连续、生命链断裂或归零后追加波次。"""
        base = self._single_wave_data()
        bad_single_cases = [
            ("bool_wave", "wave", True),
            ("bool_hp", "hp", True),
            ("bool_ms", "ms", False),
            ("bool_evaluated", "evaluated", True),
            ("bool_paths", "paths", True),
            ("bool_coins", "coins", False),
            ("float_coins", "coins", 12.0),
            ("float_hp", "hp", float(HP)),
            ("float_ms", "ms", 0.0),
            ("wrong_wave", "wave", 2),
            ("zero_hp", "hp", 0),
            ("over_hp", "hp", HP + 1),
            ("wrong_budget", "budget", BUDGET[0] + 1),
            ("negative_coins", "coins", -1),
            ("zero_evaluated", "evaluated", 0),
            ("zero_paths", "paths", 0),
            ("negative_ms", "ms", -1),
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for label, key, value in bad_single_cases:
                with self.subTest(case=label):
                    tampered = copy.deepcopy(base)
                    tampered[0][key] = value
                    with self.assertRaises(ValueError):
                        load(_write_json(root, tampered, f"{label}.json"))

            bool_tower = copy.deepcopy(base)
            bool_tower[0]["towers"] = [[[True, 6], "狙击塔"]]
            with self.assertRaises(ValueError):
                load(_write_json(root, bool_tower, "bool_tower.json"))

            bool_path = copy.deepcopy(base)
            bool_path[0]["orders"][0]["path"][0] = [False, 2]
            with self.assertRaises(ValueError):
                load(_write_json(root, bool_path, "bool_path.json"))

            win_path = save(_build_match(LAYOUTS["双狙"]), root)
            win_data = json.loads(win_path.read_text(encoding="utf8"))
            broken_hp = copy.deepcopy(win_data)
            broken_hp[1]["hp"] = broken_hp[0]["remaining"] - 1
            with self.assertRaises(ValueError):
                load(_write_json(root, broken_hp, "broken_hp.json"))

            defeat_path = save(_build_match(LAYOUTS["空地"]), root)
            defeat_data = json.loads(defeat_path.read_text(encoding="utf8"))
            extra = copy.deepcopy(defeat_data[0])
            extra["wave"] = len(defeat_data) + 1
            extra["budget"] = BUDGET[len(defeat_data)]
            defeat_data.append(extra)
            with self.assertRaises(ValueError):
                load(_write_json(root, defeat_data, "after_zero.json"))

    def test_rejects_invalid_board_and_teams(self):
        """非法建筑、断路防线以及 orders/comparison 中的非法兵种和路径均须拒绝。"""
        base = self._single_wave_data()
        rock = next(iter(sorted(ROCKS)))
        bad_boards = [
            ("not_list", {}),
            ("bad_item", [[[4, 6]]]),
            ("bad_cell_shape", [[[4], "狙击塔"]]),
            ("unknown_tower", [[[4, 6], "激光塔"]]),
            ("non_str_tower", [[[4, 6], 1]]),
            ("out_of_bounds", [[[16, 0], "路障"]]),
            ("rock_cell", [[list(rock), "路障"]]),
            ("gate_cell", [[list(GATES[0]), "路障"]]),
            ("core_cell", [[list(CORE), "路障"]]),
            ("duplicate_cell", [[[4, 6], "路障"], [[4, 6], "机枪塔"]]),
            ("disconnected", [[[15, 7], "路障"], [[15, 9], "路障"]]),
        ]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for label, towers in bad_boards:
                with self.subTest(board=label):
                    tampered = copy.deepcopy(base)
                    tampered[0]["towers"] = towers
                    with self.assertRaises(ValueError):
                        load(_write_json(root, tampered, f"board_{label}.json"))

            for field_name in ("orders", "comparison"):
                sample_path = base[0][field_name][0]["path"]
                blocked_cell = sample_path[1]
                bad_teams = [
                    ("not_list", {}, []),
                    ("empty_list", [], []),
                    ("non_dict_order", ["bad"], []),
                    ("unknown_unit", [{"unit": "飞龙", "path": sample_path}], []),
                    ("non_str_unit", [{"unit": 0, "path": sample_path}], []),
                    ("empty_path", [{"unit": "斥候", "path": []}], []),
                    ("non_list_path", [{"unit": "斥候", "path": "bad"}], []),
                    ("bad_path_cell", [{"unit": "斥候", "path": [[0]]}], []),
                    ("locked_unit", [{"unit": "幽影", "path": sample_path}], []),
                    ("jump_path", [{"unit": "斥候", "path": [list(GATES[0]), list(CORE)]}], []),
                    (
                        "tower_collision",
                        [{"unit": "斥候", "path": sample_path}],
                        [[blocked_cell, "路障"]],
                    ),
                ]
                for label, team, towers in bad_teams:
                    with self.subTest(field=field_name, team=label):
                        tampered = copy.deepcopy(base)
                        tampered[0][field_name] = team
                        tampered[0]["towers"] = towers
                        with self.assertRaises(ValueError):
                            load(_write_json(root, tampered, f"{field_name}_{label}.json"))

    def test_rejects_tampered_damage_and_metrics(self):
        """即使篡改后的字段彼此自洽，只要与造价或确定性重算不符仍须抛出 ValueError。"""
        base = self._single_wave_data()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cost_bad = copy.deepcopy(base)
            cost_bad[0]["cost"] -= 1
            with self.assertRaises(ValueError):
                load(_write_json(root, cost_bad, "cost_bad.json"))

            remaining_bad = copy.deepcopy(base)
            remaining_bad[0]["remaining"] -= 1
            with self.assertRaises(ValueError):
                load(_write_json(root, remaining_bad, "remaining_bad.json"))

            forecast_bad = copy.deepcopy(base)
            forecast_bad[0]["forecast"] -= 1
            with self.assertRaises(ValueError):
                load(_write_json(root, forecast_bad, "forecast_bad.json"))

            alt_higher = copy.deepcopy(base)
            alt_higher[0]["comparison_damage"] = alt_higher[0]["forecast"] + 1
            with self.assertRaises(ValueError):
                load(_write_json(root, alt_higher, "alt_higher.json"))

            # 同步篡改 actual / forecast / remaining，测试确定性模拟兜底校验。
            replay_bad = copy.deepcopy(base)
            replay_bad[0]["actual"] -= 1
            replay_bad[0]["forecast"] -= 1
            replay_bad[0]["remaining"] += 1
            with self.assertRaises(ValueError):
                load(_write_json(root, replay_bad, "replay_bad.json"))

            # 篡改攻击塔 8 邻紧贴（含斜邻）须被拒绝。
            adj_towers = copy.deepcopy(base)
            adj_towers[0]["towers"] = [[[5, 5], "机枪塔"], [[6, 6], "狙击塔"]]
            with self.assertRaisesRegex(ValueError, "8 邻禁贴"):
                load(_write_json(root, adj_towers, "adj_towers.json"))

            # 仍满足 comparison_damage <= forecast，但与备选方案重算结果不一致。
            alt_replay_bad = copy.deepcopy(base)
            self.assertGreater(alt_replay_bad[0]["comparison_damage"], 0)
            alt_replay_bad[0]["comparison_damage"] -= 1
            with self.assertRaises(ValueError):
                load(_write_json(root, alt_replay_bad, "alt_replay_bad.json"))

    def test_load_uses_spec_budget_length(self):
        """reports.load 按战报地图规格的 budget 长度校验波数上限。"""
        short_spec = dataclasses.replace(CLASSIC_SPEC, budget=BUDGET[:2])
        win_history = _build_match(LAYOUTS["双狙"])
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            two_wave = save(win_history[:2], root)
            three_wave = save(win_history[:3], root)
            with (
                patch("emberhold.reports.get_map_spec", return_value=short_spec),
                patch("emberhold.terrain.DEFAULT_MAPS", {}),
            ):
                self.assertEqual(len(load(two_wave)), 2)
                with self.assertRaises(ValueError):
                    load(three_wave)


if __name__ == "__main__":
    unittest.main()
