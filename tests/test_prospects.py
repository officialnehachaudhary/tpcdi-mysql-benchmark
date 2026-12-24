import tempfile
import unittest
from pathlib import Path

from scripts.prospects import marketing_nameplate, match_key, read_prospects


class ProspectTests(unittest.TestCase):
    def test_marketing_thresholds_and_tag_order(self):
        row = dict(NetWorth=1000001, Income=49999, NumberChildren=4,
                   NumberCreditCards=8, Age=24, NumberCars=4, CreditRating=599)
        self.assertEqual(marketing_nameplate(row),
                         "HighValue+Expenses+MoneyAlert+Spender+Inherited")
        row.update(NetWorth=1000000, Income=50000, NumberChildren=3,
                   NumberCreditCards=5, Age=45, NumberCars=3, CreditRating=600)
        self.assertIsNone(marketing_nameplate(row))
        row.update(Age=46, Income=200001)
        self.assertEqual(marketing_nameplate(row), "HighValue+Boomer")

    def test_match_key_is_case_insensitive_and_null_aware(self):
        left = dict(LastName="Smith", FirstName="Ana", AddressLine1="Street",
                    AddressLine2=None, PostalCode="a1")
        right = dict(LastName="SMITH", FirstName="ANA", AddressLine1="STREET",
                     AddressLine2=None, PostalCode="A1")
        self.assertEqual(match_key(left), match_key(right))
        right["AddressLine2"] = "APT"
        self.assertNotEqual(match_key(left), match_key(right))

    def test_parses_nullable_values_and_rejects_bad_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "Prospect.csv"
            row = "ID,Last,First,,,Street,,ZIP,City,State,,,50000,,3,,45,600,,,5,100000\n"
            path.write_text(row, encoding="utf-8")
            result = read_prospects(path)
            self.assertEqual(result[0]["Income"], 50000)
            self.assertIsNone(result[0]["AddressLine2"])
            self.assertIsNone(result[0]["MarketingNameplate"])
            path.write_text(row + row, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate AgencyID"):
                read_prospects(path)
            path.write_text("ID,too,few\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "expected 22 fields"):
                read_prospects(path)


if __name__ == "__main__":
    unittest.main()
