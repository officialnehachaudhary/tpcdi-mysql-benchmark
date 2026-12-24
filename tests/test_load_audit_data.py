import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from scripts import load_audit_data


class AuditInputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "Batch1").mkdir()
        self.file = self.root / "Batch1" / "FINWIRE2020Q1_audit.csv"
        self.file.write_bytes((
            'DataSet, BatchID ,Date , Attribute , Value, DValue\r\n'
            '"Company, Inc",1,2020-01-02,Count,-3,1.25000\r\n'
            "Generator,,,,,\r\n"
        ).encode("utf-8"))

    def test_reads_csv_nulls_decimal_and_finwire_file(self):
        self.file.write_bytes((
            'DataSet, BatchID ,Date , Attribute , Value, DValue\r\n'
            '"Company, Inc",1,2020-01-02,Count,-3,1.25000\r\n'
            "Generator,,,Info,,\r\n"
        ).encode("utf-8"))
        files, rows = load_audit_data.read_audit_files(self.root)
        self.assertEqual(files, [self.file])
        self.assertEqual(rows[0][0], "Company, Inc")
        self.assertEqual(rows[0][1], 1)
        self.assertEqual(rows[0][4:], (-3, Decimal("1.25000")))
        self.assertEqual(rows[1][1:3], (None, None))
        self.assertEqual(rows[1][4:], (None, None))

    def test_invalid_required_fields_are_reported_with_file_and_line(self):
        with self.assertRaisesRegex(ValueError, r"FINWIRE2020Q1_audit.csv: line 3"):
            load_audit_data.read_audit_files(self.root)

    def test_invalid_numeric_and_header_are_rejected(self):
        self.file.write_text(
            "DataSet,BatchID,Date,Attribute,Value,DValue\nA,1,,B,1.5,\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "invalid integer"):
            load_audit_data.read_audit_files(self.root)
        self.file.write_text(
            "DataSet,BatchID,Date,Attribute,Value,DValue\nA,1,,B,,0.000001\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "more than five fractional digits"):
            load_audit_data.read_audit_files(self.root)
        self.file.write_text("wrong,header\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unexpected audit header"):
            load_audit_data.read_audit_files(self.root)

    def test_text_values_are_encoded_not_interpolated_into_sql(self):
        sql = load_audit_data._sql_row(("a'); DROP TABLE Audit;--", None, None, "O'Brien", None, Decimal("1.25")))
        self.assertNotIn("DROP TABLE", sql)
        self.assertNotIn("O'Brien", sql)
        self.assertIn("1.25", sql)

    def test_nonempty_table_is_not_modified(self):
        with patch.object(load_audit_data, "validate_dataset"), \
             patch.object(load_audit_data, "read_audit_files", return_value=([self.file], [("x", None, None, "y", None, None)])), \
             patch.object(load_audit_data, "execute_sql", return_value="1\n") as execute:
            with self.assertRaisesRegex(ValueError, "not empty"):
                load_audit_data.load_audit_data(3, "tpcdi_sf3_" + "a" * 32)
        self.assertEqual(execute.call_count, 1)

    def test_load_is_transactional_and_count_is_checked(self):
        row = ("x", 1, None, "y", 3, Decimal("1.25"))
        with patch.object(load_audit_data, "validate_dataset"), \
             patch.object(load_audit_data, "read_audit_files", return_value=([self.file], [row])), \
             patch.object(load_audit_data, "execute_sql", side_effect=["0\n", "", "1\n"]) as execute:
            self.assertEqual(load_audit_data.load_audit_data(3, "tpcdi_sf3_" + "a" * 32), (1, 1))
        sql = execute.call_args_list[1].args[0]
        self.assertIn("START TRANSACTION;", sql)
        self.assertIn("COMMIT;", sql)

    def test_count_mismatch_fails(self):
        row = ("x", 1, None, "y", 3, None)
        with patch.object(load_audit_data, "validate_dataset"), \
             patch.object(load_audit_data, "read_audit_files", return_value=([self.file], [row])), \
             patch.object(load_audit_data, "execute_sql", side_effect=["0\n", "", "0\n"]):
            with self.assertRaisesRegex(RuntimeError, "count mismatch"):
                load_audit_data.load_audit_data(3, "tpcdi_sf3_" + "a" * 32)


if __name__ == "__main__":
    unittest.main()
