import unittest
from datetime import date
from unittest.mock import patch

from scripts import load_customer_data


class CustomerLoadTests(unittest.TestCase):
    def test_account_version_must_follow_customer_history(self):
        first, second = date(2020, 1, 1), date(2020, 2, 1)
        customers = {1: [(first, {}), (second, {})]}
        keys = {(1, first): 11, (1, second): 12}
        account = {"CustomerID": 1, "SK_BrokerID": 5, "Status": "ACTIVE",
                   "AccountDesc": None, "TaxStatus": 1}
        with self.assertRaisesRegex(ValueError, "missing customer propagation"):
            load_customer_data._account_rows({7: [(first, account)]}, customers, keys)
        rows = load_customer_data._account_rows({7: [(first, account), (second, account)]}, customers, keys)
        self.assertIn("(1,7,5,11,", rows[0])
        self.assertIn("(2,7,5,12,", rows[1])

    def test_audit_lookup_rejects_duplicate_values(self):
        with patch.object(load_customer_data, "execute_sql",
                          return_value="Prospect\tP_NEW\t1\nProspect\tP_NEW\t1\n"):
            with self.assertRaisesRegex(RuntimeError, "invalid customer/prospect audit row"):
                load_customer_data._audit_counts("tpcdi_sf3_" + "a" * 32)


if __name__ == "__main__":
    unittest.main()
