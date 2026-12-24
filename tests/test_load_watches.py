import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import load_watches


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "WatchHistory.txt"

    def test_allows_same_day_reactivation_and_preserves_event_order(self):
        self.path.write_bytes(
            b"1|SYM|2020-01-01 10:00:00|ACTV\r\n"
            b"1|SYM|2020-01-01 11:00:00|CNCL\r\n"
            b"1|SYM|2020-01-01 11:00:00|ACTV\r\n"
        )
        self.assertEqual(load_watches.validate_watch_history(self.path), (3, 2))

    def test_rejects_bad_sequences_and_unsorted_timestamps(self):
        self.path.write_text("1|SYM|2020-01-01 10:00:00|CNCL\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "watch is not active"):
            load_watches.validate_watch_history(self.path)
        self.path.write_text(
            "1|SYM|2020-01-02 10:00:00|ACTV\n1|SYM|2020-01-01 10:00:00|CNCL\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "out of timestamp order"):
            load_watches.validate_watch_history(self.path)

    def test_mismatched_audit_stops_before_streaming(self):
        database = "tpcdi_sf3_" + "a" * 32
        self.path.write_text("1|SYM|2020-01-01 10:00:00|ACTV\n", encoding="utf-8")
        with patch.object(load_watches, "validate_dataset"), \
             patch.object(load_watches, "ROOT", self.path.parent), \
             patch.object(load_watches, "validate_watch_history", return_value=(1, 1)), \
             patch.object(Path, "stat", return_value=self.path.stat()), \
             patch.object(load_watches, "execute_sql", return_value="0\tWH_RECORDS\t2\n0\tWH_ACTIVE\t1\n"), \
             patch.object(load_watches, "execute_sql_with_file") as execute:
            with self.assertRaisesRegex(ValueError, "audit counts do not match"):
                load_watches.load_watches(3, database)
            execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
