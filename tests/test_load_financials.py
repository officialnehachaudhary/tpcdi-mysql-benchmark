import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from scripts import load_financials


def fin_line(stamp, reference, revenue="100.00"):
    values = ("2020", "1", "20200101", "20200401", revenue, "-5.00", "1.25",
              "1.00", "0.15", "10.00", "20.00", "2.00", "100", "110")
    fixed = "".join(
        value.rjust(width) for value, width in zip(values, load_financials.FIN_WIDTHS)
    )
    tail = reference if reference.isdigit() else reference.ljust(60)
    return stamp + "FIN" + fixed + tail + "\n"


class FinancialTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.path = self.directory / "FINWIRE2020Q1"

    def test_reads_cik_and_name_references_and_exact_numbers(self):
        self.path.write_text(fin_line("20200101-010000", "0000000042") +
                             fin_line("20200102-010000", "Company"), encoding="utf-8")
        files, records = load_financials.read_financials(self.directory)
        self.assertEqual(len(files), 1)
        self.assertEqual([row[3] for row in records], ["0000000042", "Company"])
        self.assertEqual(records[0][7][:2], (Decimal("100.00"), Decimal("-5.00")))

    def test_rejects_unrepresentable_amount_and_bad_length(self):
        self.path.write_text(fin_line("20200101-010000", "Company", "1.234"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "cannot be represented"):
            load_financials.read_financials(self.directory)
        self.path.write_text("20200101-010000FINshort\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "invalid FIN record length"):
            load_financials.read_financials(self.directory)

    def test_temporal_lookup_uses_half_open_intervals_and_rejects_ambiguity(self):
        index = {
            ("cik", 42): [(date(2020, 1, 1), date(2020, 2, 1), 1),
                          (date(2020, 2, 1), date(9999, 12, 31), 2)],
            ("name", "Company"): [(date(2020, 1, 1), date(2020, 3, 1), 3),
                                  (date(2020, 2, 1), date(2020, 4, 1), 4)],
        }
        self.assertEqual(load_financials.resolve_company(index, "0000000042", date(2020, 2, 1)), 2)
        with self.assertRaisesRegex(ValueError, "has 2 matches"):
            load_financials.resolve_company(index, "Company", date(2020, 2, 1))
        with self.assertRaisesRegex(ValueError, "has 0 matches"):
            load_financials.resolve_company(index, "Company", date(2019, 1, 1))

    def test_mismatched_audit_stops_before_inserting(self):
        database = "tpcdi_sf3_" + "a" * 32
        self.path.write_text(fin_line("20200101-010000", "Company"), encoding="utf-8")
        parsed = load_financials.read_financials(self.directory)
        with patch.object(load_financials, "validate_dataset"), \
             patch.object(load_financials, "read_financials", return_value=parsed), \
             patch.object(load_financials, "execute_sql", return_value="0\t1\t1\t2\n") as execute:
            with self.assertRaisesRegex(ValueError, "FW_FIN audit inputs do not match"):
                load_financials.load_financials(3, database)
            self.assertEqual(execute.call_count, 1)


if __name__ == "__main__":
    unittest.main()
