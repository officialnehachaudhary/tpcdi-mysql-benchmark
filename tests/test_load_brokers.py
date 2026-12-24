import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import load_brokers


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "HR.csv"

    def test_selects_brokers_and_preserves_nulls_and_quoted_text(self):
        self.path.write_text(
            '0,5,Other,Person,,111,,,\n'
            '1,5,"O\'Brien, Jr",Person,,314,Branch,,555\n',
            encoding="utf-8",
        )
        rows = load_brokers.read_brokers(self.path)
        self.assertEqual(rows, [(1, 5, "O'Brien, Jr", "Person", "", "Branch", "", "555")])
        literal = load_brokers._broker_row(1, rows[0])
        self.assertIn(",NULL,", literal)
        self.assertNotIn("O'Brien", literal)

    def test_rejects_bad_fields_and_nonincreasing_ids(self):
        self.path.write_text("0,5,First,Last,,314,,,\n0,5,First,Last,,314,,,\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "line 2: EmployeeID values must be strictly increasing"):
            load_brokers.read_brokers(self.path)
        self.path.write_text("0,5,First\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "line 1: expected 9 fields"):
            load_brokers.read_brokers(self.path)

    def test_requires_matching_audit_and_empty_target(self):
        row = (1, 5, "First", "Last", "", "", "", "")
        database = "tpcdi_sf3_" + "a" * 32
        with patch.object(load_brokers, "validate_dataset"), \
             patch.object(load_brokers, "read_brokers", return_value=[row]), \
             patch.object(load_brokers, "execute_sql", return_value="0\t1\n2\n") as execute:
            with self.assertRaisesRegex(ValueError, "does not match source"):
                load_brokers.load_brokers(3, database)
            self.assertEqual(execute.call_count, 1)
        with patch.object(load_brokers, "validate_dataset"), \
             patch.object(load_brokers, "read_brokers", return_value=[row]), \
             patch.object(load_brokers, "execute_sql", return_value="1\t1\n1\n"):
            with self.assertRaisesRegex(ValueError, "not empty"):
                load_brokers.load_brokers(3, database)

    def test_missing_audit_and_empty_date_fail(self):
        database = "tpcdi_sf3_" + "a" * 32
        with patch.object(load_brokers, "validate_dataset"), \
             patch.object(load_brokers, "read_brokers", return_value=[]), \
             patch.object(load_brokers, "execute_sql", return_value="0\t1\n"):
            with self.assertRaisesRegex(RuntimeError, "missing or invalid"):
                load_brokers.load_brokers(3, database)
        with patch.object(load_brokers, "validate_dataset"), \
             patch.object(load_brokers, "read_brokers", return_value=[]), \
             patch.object(load_brokers, "execute_sql", return_value="0\t0\n0\n"):
            with self.assertRaisesRegex(ValueError, "DimDate .* is empty"):
                load_brokers.load_brokers(3, database)


if __name__ == "__main__":
    unittest.main()
