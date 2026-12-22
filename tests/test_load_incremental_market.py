import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.load_incremental_market import validate_market_events


class IncrementalMarketTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name) / "market.txt"

    def test_sorts_dates_and_preserves_input_order_within_a_day(self):
        self.source.write_text(
            "I|1|2020-01-02|SYM|8.00|9.00|3.00|2\n"
            "I|2|2020-01-01|SYM|8.00|9.00|3.00|2\n",
            encoding="utf-8",
        )
        rows = validate_market_events(self.source, date(2020, 1, 2))
        self.assertEqual([row[2] for row in rows], ["2020-01-01", "2020-01-02"])

    def test_rejects_duplicate_date_future_or_update(self):
        for content in (
            "I|1|2020-01-01|SYM|8.00|9.00|3.00|2\n"
            "I|2|2020-01-01|SYM|8.00|9.00|3.00|2\n",
            "I|1|2020-01-03|SYM|8.00|9.00|3.00|2\n",
            "U|1|2020-01-01|SYM|8.00|9.00|3.00|2\n",
        ):
            with self.subTest(content=content):
                self.source.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    validate_market_events(self.source, date(2020, 1, 2))


if __name__ == "__main__":
    unittest.main()
