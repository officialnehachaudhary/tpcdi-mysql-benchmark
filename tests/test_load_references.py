import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import load_references


class ReferenceInputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "reference.txt"

    def test_pipe_data_preserves_text_and_boolean_values(self):
        self.path.write_bytes("001|O'Brien|true\r\n002|Second|false\r\n".encode("utf-8"))
        rows = load_references.read_reference_file(self.path, "itb")
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0].startswith("(1,"))
        self.assertTrue(rows[0].endswith(",1)"))
        self.assertTrue(rows[1].endswith(",0)"))
        self.assertNotIn("O'Brien", rows[0])

    def test_bad_field_counts_and_boolean_fail_with_line(self):
        self.path.write_text("1|text|maybe\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "line 1: invalid boolean"):
            load_references.read_reference_file(self.path, "itb")
        self.path.write_text("1|text\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "expected 3 fields"):
            load_references.read_reference_file(self.path, "itb")

    def test_invalid_decimal_and_date_fail(self):
        self.path.write_text("0.123456|2020-01-02\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "more than five fractional digits"):
            load_references.read_reference_file(self.path, "nd")
        self.path.write_text("0.1|2020-02-31\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "line 1"):
            load_references.read_reference_file(self.path, "nd")

    def test_existing_rows_prevent_any_load(self):
        counts = {table: 0 for _, table, _, _ in load_references.REFERENCES}
        counts["DimDate"] = 1
        with patch.object(load_references, "validate_dataset"), \
             patch.object(load_references, "_table_counts", return_value=counts), \
             patch.object(load_references, "execute_sql") as execute:
            with self.assertRaisesRegex(ValueError, "not empty"):
                load_references.load_references(3, "tpcdi_sf3_" + "a" * 32)
        execute.assert_not_called()

    def test_count_query_requires_all_expected_tables(self):
        with patch.object(load_references, "execute_sql", return_value="DimDate\t0\n"):
            with self.assertRaisesRegex(RuntimeError, "every target table"):
                load_references._table_counts("tpcdi_sf3_" + "a" * 32)


if __name__ == "__main__":
    unittest.main()
