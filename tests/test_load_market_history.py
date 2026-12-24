import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import load_market_history
from scripts.load_market_history import prepare_market


class MarketInputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.source = root / "DailyMarket.txt"
        self.database = root / "sort.sqlite"
        self.stage = root / "stage.txt"

    def test_sorts_and_preserves_earliest_tie_then_expires_year_boundary(self):
        self.source.write_text(
            "2021-01-02|SYM|8.00|9.00|3.00|2\n"
            "2020-01-02|SYM|8.00|10.00|2.00|2\n"
            "2020-01-03|SYM|8.00|10.00|2.00|2\n"
            "2020-02-29|SYM|8.00|9.00|3.00|2\n",
            encoding="utf-8",
        )
        self.assertEqual(prepare_market(self.source, self.database, self.stage), 4)
        with self.stage.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream, delimiter="|"))
        self.assertEqual(rows[1][6:], ["10.00", "2020-01-02", "2.00", "2020-01-02"])
        self.assertEqual(rows[-1][6:], ["10.00", "2020-01-03", "2.00", "2020-01-03"])

    def test_rejects_duplicate_days_and_invalid_amounts(self):
        self.source.write_text(
            "2020-01-01|SYM|1.00|2.00|1.00|4\n2020-01-01|SYM|1.00|2.00|1.00|4\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "UNIQUE constraint"):
            prepare_market(self.source, self.database, self.stage)

    def test_rejects_zero_closing_price(self):
        self.source.write_text("2020-01-01|SYM|0.00|2.00|1.00|4\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "must be positive"):
            prepare_market(self.source, self.database, self.stage)

    def test_leap_day_excludes_february_28_previous_year(self):
        self.source.write_text(
            "2019-02-28|SYM|5.00|10.00|1.00|1\n"
            "2019-03-01|SYM|5.00|9.00|2.00|1\n"
            "2020-02-29|SYM|5.00|8.00|3.00|1\n",
            encoding="utf-8",
        )
        prepare_market(self.source, self.database, self.stage)
        with self.stage.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream, delimiter="|"))
        self.assertEqual(rows[-1][6:], ["9.00", "2019-03-01", "2.00", "2019-03-01"])

    def test_missing_financial_rows_stop_before_market_load(self):
        self.source.write_text("2020-01-01|SYM|1.00|2.00|1.00|4\n", encoding="utf-8")
        stat = self.source.stat()
        database = "tpcdi_sf3_" + "a" * 32
        with patch.object(load_market_history, "ROOT", self.source.parent), \
             patch.object(load_market_history, "validate_dataset"), \
             patch.object(load_market_history, "prepare_market") as prepare, \
             patch.object(Path, "stat", return_value=stat), \
             patch.object(load_market_history, "execute_sql", side_effect=["0\t1\n", "0\t2\t2\t5\n"]), \
             patch.object(load_market_history, "execute_sql_with_file") as execute:
            with self.assertRaisesRegex(ValueError, "Financial prerequisite"):
                load_market_history.load_market_history(3, database)
            prepare.assert_not_called()
            execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
