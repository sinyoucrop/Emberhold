"""整局单波词条配对评测的边界与回归。"""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from emberhold.config import HP
from scripts.modifier_impact import Pair, compare, main, summarize


class ModifierImpactTests(unittest.TestCase):
    def test_only_reached_waves(self):
        rows, reason = compare(1000, "空地", 16)
        self.assertFalse(reason)
        self.assertEqual([r.wave for r in rows], [2, 3])
        self.assertEqual(sum(rows[0].original), HP)
        self.assertEqual(compare(1000, "空地", 16)[0], rows)

    def test_bounty_carries_forward(self):
        rows, _ = compare(1015, "精密联防")
        row = next(r for r in rows if r.modifier == "bounty")
        self.assertEqual(row.original[: row.wave], row.without[: row.wave])
        self.assertLess(sum(row.original), sum(row.without))

    def test_repeat_modifier_and_flips(self):
        rows = [
            Pair(1, "机枪", 2, "fog", [HP], [HP - 10]),
            Pair(2, "机枪", 3, "fog", [HP - 4], [HP]),
            Pair(2, "机枪", 5, "fog", [HP - 4], [HP - 4]),
        ]
        (result,) = summarize(rows)
        self.assertEqual(result["samples"], 3)
        self.assertEqual(result["win_to_loss"], 1)
        self.assertEqual(result["loss_to_win"], 1)
        self.assertEqual(result["hp_delta"], -2)

    def test_skips_and_exclusive_output(self):
        with tempfile.TemporaryDirectory() as temp, redirect_stdout(io.StringIO()):
            path = Path(temp) / "pairs.json"
            args = ["--layouts", "双狙", "--seeds", "1", "--json", str(path)]
            main(args)
            raw = path.read_bytes()
            data = json.loads(raw)
            self.assertIn("(11, 6)", data["skipped"][0]["reason"])
            self.assertEqual(data["summary"], [])
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main(args)
            self.assertEqual(path.read_bytes(), raw)

    def test_bad_inputs(self):
        for args in [(1, "未知"), (True, "空地"), (1, "机枪", 0)]:
            with self.assertRaises(ValueError):
                compare(*args)
