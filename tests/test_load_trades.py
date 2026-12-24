import tempfile
import unittest
from pathlib import Path

from scripts.load_trades import prepare_trades


class TradeInputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.trades = root / "Trade.txt"
        self.history = root / "TradeHistory.txt"
        self.stage = root / "stage.txt"

    def test_prepares_open_and_closed_trades_using_earliest_event(self):
        self.trades.write_text(
            "1|2020-01-02 12:00:00|CMPT|TLB|1|SYM|10|2.00|9|Name|2.00|1.00|3.00|0.00\n"
            "2|2020-01-03 10:00:00|SBMT|TMB|0|SYM|2|3.00|9|Name||||\n",
            encoding="utf-8",
        )
        self.history.write_text(
            "1|2020-01-02 12:00:00|CMPT\n1|2020-01-01 10:00:00|PNDG\n"
            "2|2020-01-03 10:00:00|SBMT\n",
            encoding="utf-8",
        )
        self.assertEqual(prepare_trades(self.trades, self.history, self.stage), (2, 3))
        lines = self.stage.read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].endswith(
            "|2020-01-01 10:00:00|2020-01-01 10:00:00|2020-01-02 12:00:00"
        ))
        self.assertTrue(lines[1].endswith("|2020-01-03 10:00:00|2020-01-03 10:00:00|"))

    def test_rejects_mismatched_history_and_invalid_numeric_values(self):
        self.trades.write_text(
            "1|2020-01-01 10:00:00|PNDG|TLB|1|SYM|10|2.00|9|Name||||\n",
            encoding="utf-8",
        )
        self.history.write_text("2|2020-01-01 10:00:00|PNDG\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "does not match"):
            prepare_trades(self.trades, self.history, self.stage)
        self.trades.write_text(
            "1|2020-01-01 10:00:00|PNDG|TLB|1|SYM|10|2.001|9|Name||||\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "cannot be represented"):
            prepare_trades(self.trades, self.history, self.stage)

    def test_rejects_duplicate_creation_and_close_before_creation(self):
        self.trades.write_text(
            "1|2020-01-01 10:00:00|CMPT|TLB|1|SYM|10|2.00|9|Name|2.00|1.00|1.00|0.00\n",
            encoding="utf-8",
        )
        self.history.write_text(
            "1|2020-01-01 10:00:00|PNDG\n1|2020-01-01 11:00:00|PNDG\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "invalid create/close"):
            prepare_trades(self.trades, self.history, self.stage)
        self.history.write_text(
            "1|2020-01-01 10:00:00|PNDG\n1|2019-12-31 11:00:00|CMPT\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "closes before"):
            prepare_trades(self.trades, self.history, self.stage)

    def test_rejects_completed_trades_without_price(self):
        self.trades.write_text(
            "1|2020-01-01 10:00:00|CMPT|TLB|1|SYM|10|2.00|9|Name||1.00|1.00|0.00\n",
            encoding="utf-8",
        )
        self.history.write_text("1|2020-01-01 10:00:00|PNDG\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing an amount"):
            prepare_trades(self.trades, self.history, self.stage)


if __name__ == "__main__":
    unittest.main()
