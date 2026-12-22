import tempfile
import unittest
from pathlib import Path

from scripts.load_incremental_trades import validate_trade_events


class IncrementalTradeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name) / "trade.txt"

    def test_counts_new_closed_and_each_alert(self):
        self.source.write_text(
            "I|1|3|2020-01-01 10:00:00|PNDG|TLB|1|SYM|10|2.00|9|Name||||\n"
            "U|2|3|2020-01-01 11:00:00|CMPT|TLB|1|SYM|10|2.00|9|Name|2.00|50.00|40.00|0.00\n",
            encoding="utf-8",
        )
        rows, counts = validate_trade_events(self.source)
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            (counts["T_Records"], counts["T_NEW"], counts["T_InvalidCommision"], counts["T_InvalidCharge"]),
            (2, 1, 1, 1),
        )

    def test_rejects_closed_insert_and_bad_order(self):
        for content in (
            "I|1|3|2020-01-01 10:00:00|CMPT|TLB|1|SYM|10|2.00|9|Name|2.00|1.00|1.00|0.00\n",
            "I|2|3|2020-01-01 10:00:00|PNDG|TLB|1|SYM|10|2.00|9|Name||||\n"
            "U|1|3|2020-01-01 11:00:00|SBMT|TLB|1|SYM|10|2.00|9|Name||||\n",
        ):
            with self.subTest(content=content):
                self.source.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    validate_trade_events(self.source)


if __name__ == "__main__":
    unittest.main()
