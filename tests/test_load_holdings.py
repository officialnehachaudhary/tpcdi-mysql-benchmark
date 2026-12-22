import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import load_holdings


class HoldingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "HoldingHistory.txt"

    def test_accepts_signed_quantities_and_repeated_current_trade(self):
        self.path.write_bytes(b"1|3|10|-5\r\n2|3|-1|0\r\n")
        self.assertEqual(load_holdings.validate_holdings(self.path), 2)

    def test_rejects_bad_identifiers_and_quantities(self):
        for value in ("bad|3|0|1\n", "1|3|0|1000000\n", "1|3|0|1.5\n"):
            with self.subTest(value=value):
                self.path.write_text(value, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_holdings.validate_holdings(self.path)

    def test_audit_mismatch_prevents_loading(self):
        database = "tpcdi_sf3_" + "a" * 32
        self.path.write_text("1|3|0|1\n", encoding="utf-8")
        with patch.object(load_holdings, "validate_dataset"), \
             patch.object(load_holdings, "ROOT", self.path.parent), \
             patch.object(load_holdings, "validate_holdings", return_value=1), \
             patch.object(Path, "stat", return_value=self.path.stat()), \
             patch.object(load_holdings, "execute_sql", return_value="0\t2\n"), \
             patch.object(load_holdings, "execute_sql_with_file") as execute:
            with self.assertRaisesRegex(ValueError, "does not match source"):
                load_holdings.load_holdings(3, database)
            execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
