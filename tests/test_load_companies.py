import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import load_companies


def cmp_line(stamp, rating="AAA", name="Company"):
    fields = (name, "0000000042", "ACTV", "01", rating, "20000101", "Address",
              "", "12345", "City", "State", "Country", "CEO", "Description")
    return stamp + "CMP" + "".join(
        value.ljust(width) for value, width in zip(fields, load_companies.CMP_WIDTHS)
    ) + "\n"


class CompanyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.path = self.directory / "FINWIRE2020Q1"

    def test_daily_last_wins_unchanged_days_are_skipped_and_boundaries_close(self):
        self.path.write_text(
            cmp_line("20200101-010000") +
            cmp_line("20200102-010000", "BBB") +
            cmp_line("20200102-010000", "AA") +
            cmp_line("20200103-010000", "AA") +
            cmp_line("20200104-010000", "BAD") +
            cmp_line("20200105-010000", "ERR"),
            encoding="utf-8",
        )
        files, records = load_companies.read_companies(self.directory)
        versions = load_companies.company_versions(records)
        self.assertEqual(len(files), 1)
        self.assertEqual(
            [(start, end, values[4]) for start, end, values in versions],
            [("2020-01-01", "2020-01-02", "AAA"),
             ("2020-01-02", "2020-01-04", "AA"),
             ("2020-01-04", "2020-01-05", "BAD"),
             ("2020-01-05", "9999-12-31", "ERR")],
        )
        self.assertIn(",NULL,NULL,", load_companies._company_row(3, versions[2]))

    def test_rejects_bad_record_and_unsorted_timestamps(self):
        self.path.write_text(cmp_line("20200102-010000") + cmp_line("20200101-010000"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "line 2: posting timestamps are out of order"):
            load_companies.read_companies(self.directory)
        self.path.write_text("20200101-010000CMPshort\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "invalid CMP record length"):
            load_companies.read_companies(self.directory)

    def test_requires_matching_audit_and_empty_target(self):
        database = "tpcdi_sf3_" + "a" * 32
        self.path.write_text(cmp_line("20200101-010000"), encoding="utf-8")
        files, records = load_companies.read_companies(self.directory)
        with patch.object(load_companies, "validate_dataset"), \
             patch.object(load_companies, "read_companies", return_value=(files, records)), \
             patch.object(load_companies, "execute_sql", return_value="0\t1\t1\t1\t1\t2\n") as execute:
            with self.assertRaisesRegex(ValueError, "FW_CMP audit inputs do not match"):
                load_companies.load_companies(3, database)
            self.assertEqual(execute.call_count, 1)
        with patch.object(load_companies, "validate_dataset"), \
             patch.object(load_companies, "read_companies", return_value=(files, records)), \
             patch.object(load_companies, "execute_sql", return_value="1\t1\t1\t1\t1\t1\n"):
            with self.assertRaisesRegex(ValueError, "not empty"):
                load_companies.load_companies(3, database)


if __name__ == "__main__":
    unittest.main()
