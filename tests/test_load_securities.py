import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from scripts import load_securities


def sec_line(stamp, reference, name="Security"):
    fields = ("SYM", "COMMON", "ACTV", name, "NYSE", "100", "20200101", "20200101", "0.25")
    fixed = "".join(
        value.ljust(width) if index < 5 else value.rjust(width)
        for index, (value, width) in enumerate(zip(fields, load_securities.SEC_WIDTHS))
    )
    tail = reference if reference.isdigit() else reference.ljust(60)
    return stamp + "SEC" + fixed + tail + "\n"


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.path = self.directory / "FINWIRE2020Q1"
        self.history = [
            (date(2020, 1, 1), date(2020, 1, 2), 1),
            (date(2020, 1, 2), date(2020, 1, 4), 2),
            (date(2020, 1, 4), date(2020, 1, 5), 3),
            (date(2020, 1, 5), date(9999, 12, 31), 4),
        ]
        self.index = {("cik", 42): self.history, ("name", "Company"): self.history}

    def test_company_updates_and_same_day_security_updates_merge(self):
        self.path.write_text(
            sec_line("20200101-010000", "0000000042") +
            sec_line("20200102-010000", "Company", "Intermediate") +
            sec_line("20200102-020000", "Company", "Latest"),
            encoding="utf-8",
        )
        files, records = load_securities.read_securities(self.directory)
        versions = load_securities.security_versions(records, self.index)
        self.assertEqual(len(files), 1)
        self.assertEqual([(a.isoformat(), b.isoformat(), sk, rec[3][3]) for a, b, sk, rec in versions],
                         [("2020-01-01", "2020-01-02", 1, "Security"),
                          ("2020-01-02", "2020-01-04", 2, "Latest"),
                          ("2020-01-04", "2020-01-05", 3, "Latest"),
                          ("2020-01-05", "9999-12-31", 4, "Latest")])

    def test_rejects_bad_record_and_overlapping_company_history(self):
        self.path.write_text("20200101-010000SECshort\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "invalid SEC record length"):
            load_securities.read_securities(self.directory)
        self.index[("cik", 42)] = self.history + [(date(2020, 1, 3), date(2020, 1, 6), 5)]
        with self.assertRaisesRegex(ValueError, "overlapping versions"):
            load_securities.security_versions([], self.index)

    def test_mismatched_audit_stops_before_inserting(self):
        database = "tpcdi_sf3_" + "a" * 32
        self.path.write_text(sec_line("20200101-010000", "Company"), encoding="utf-8")
        parsed = load_securities.read_securities(self.directory)
        with patch.object(load_securities, "validate_dataset"), \
             patch.object(load_securities, "read_securities", return_value=parsed), \
             patch.object(load_securities, "execute_sql", return_value="0\t1\t1\t1\t2\n") as execute:
            with self.assertRaisesRegex(ValueError, "FW_SEC audit inputs do not match"):
                load_securities.load_securities(3, database)
            self.assertEqual(execute.call_count, 1)


if __name__ == "__main__":
    unittest.main()
