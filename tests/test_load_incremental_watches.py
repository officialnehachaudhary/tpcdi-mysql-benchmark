import tempfile
import unittest
from pathlib import Path

from scripts.load_incremental_watches import validate_watch_events


class IncrementalWatchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name) / "watch.txt"

    def test_counts_ordered_same_day_actions(self):
        self.source.write_text(
            "I|1|10|SYM|2020-01-01 10:00:00|CNCL\n"
            "I|2|10|SYM|2020-01-01 11:00:00|ACTV\n",
            encoding="utf-8",
        )
        rows, counts = validate_watch_events(self.source)
        self.assertEqual((len(rows), counts["WH_RECORDS"], counts["WH_ACTIVE"]), (2, 2, 1))

    def test_rejects_bad_action_and_order(self):
        for content in (
            "U|1|10|SYM|2020-01-01 10:00:00|ACTV\n",
            "I|1|10|SYM|2020-01-01 10:00:00|BAD\n",
            "I|2|10|SYM|2020-01-01 10:00:00|ACTV\n"
            "I|1|10|SYM|2020-01-01 11:00:00|CNCL\n",
        ):
            with self.subTest(content=content):
                self.source.write_text(content, encoding="utf-8")
                with self.assertRaises(ValueError):
                    validate_watch_events(self.source)


if __name__ == "__main__":
    unittest.main()
