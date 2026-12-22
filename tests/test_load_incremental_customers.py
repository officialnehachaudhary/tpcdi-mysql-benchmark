import unittest
from datetime import date
from decimal import Decimal

from scripts.load_incremental_customers import build_batch
from scripts.prospects import FIELDS


def customer_input(flag="U", status="ACTV", last="Last", sequence="1"):
    return [
        flag, sequence, "1", "tax", status, last, "First", "", "M", "2",
        "1980-01-01", "Street", "", "123", "City", "ST", "", "", "", "555",
        "", "", "", "", "", "", "", "", "", "", "", "LOCAL", "NATIONAL",
    ]


def prospect():
    row = {field: None for field in FIELDS}
    row.update(
        AgencyID="A", LastName="Last", FirstName="First", AddressLine1="Street",
        PostalCode="123", City="City", State="ST", Income=100,
        CreditRating=700, NetWorth=200, MarketingNameplate=None,
        SK_RecordDateID=1, SK_UpdateDateID=1, BatchID=1, IsCustomer=1,
    )
    return row


class IncrementalCustomerTests(unittest.TestCase):
    def setUp(self):
        self.customer = {
            "SK_CustomerID": 10, "CustomerID": 1, "Status": "Active",
            "FirstName": "First", "LastName": "Last", "AddressLine1": "Street",
            "AddressLine2": None, "PostalCode": "123", "EffectiveDate": "2019-01-01",
            "AgencyID": "A", "CreditRating": 700, "NetWorth": 200, "MarketingNameplate": None,
        }
        self.account = {
            "SK_AccountID": 20, "AccountID": 9, "SK_CustomerID": 10, "SK_BrokerID": 4,
            "Status": "Active", "AccountDesc": "Old", "TaxStatus": 1,
            "EffectiveDate": "2019-01-01",
        }
        self.taxes = {"LOCAL": ("Local", Decimal("0.1")), "NATIONAL": ("National", Decimal("0.2"))}
        self.statuses = {"ACTV": "Active", "INAC": "Inactive"}

    def run_batch(self, customers, accounts, incoming):
        return build_batch(
            [self.customer], [self.account], [prospect()], incoming, customers, accounts,
            {7: 4}, self.taxes, self.statuses, date(2020, 1, 1), 2, 2, 11, 21,
        )

    def test_collapses_repeated_updates_and_propagates_customer_key(self):
        changed = prospect()
        changed["CreditRating"] = 710
        account = ["U", "4", "9", "7", "1", "New", "1", "ACTV"]
        customers, accounts, prospects, alerts, counts = self.run_batch(
            [customer_input(sequence="1"), customer_input(sequence="2")], [account], [changed],
        )
        self.assertEqual(len(customers), 1)
        self.assertEqual(len(accounts), 1)
        self.assertEqual((customers[0]["SK_CustomerID"], customers[0]["CreditRating"]), (11, 710))
        self.assertEqual((accounts[0]["SK_CustomerID"], accounts[0]["AccountDesc"]), (11, "New"))
        self.assertEqual((prospects[0]["SK_RecordDateID"], prospects[0]["SK_UpdateDateID"]), (2, 2))
        self.assertEqual((counts["C_UPDCUST"], counts["P_UPDATED"], alerts), (2, 1, []))

    def test_inactive_customer_propagates_and_unchanged_prospect_keeps_update_date(self):
        customers, accounts, prospects, _, counts = self.run_batch(
            [customer_input(status="INAC")], [], [prospect()],
        )
        self.assertEqual(customers[0]["Status"], "Inactive")
        self.assertEqual(accounts[0]["Status"], "Inactive")
        self.assertEqual(prospects[0]["IsCustomer"], 0)
        self.assertEqual(prospects[0]["SK_UpdateDateID"], 1)
        self.assertEqual(counts["P_UPDATED"], 0)

    def test_rejects_insert_of_existing_customer(self):
        with self.assertRaisesRegex(ValueError, "CDC flag conflicts"):
            self.run_batch([customer_input(flag="I")], [], [prospect()])


if __name__ == "__main__":
    unittest.main()
