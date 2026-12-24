import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.customer_history import build_histories


class CustomerHistoryTests(unittest.TestCase):
    def test_partial_updates_daily_collapse_propagation_and_prospect(self):
        xml = """<?xml version="1.0"?>
<TPCDI:Actions xmlns:TPCDI="http://www.tpc.org/tpc-di">
  <TPCDI:Action ActionType="NEW" ActionTS="2020-01-01T01:00:00">
    <Customer C_ID="1" C_TAX_ID="T1" C_GNDR="f" C_TIER="1" C_DOB="1990-01-01">
      <Name><C_L_NAME>Last</C_L_NAME><C_F_NAME>First</C_F_NAME></Name>
      <Address><C_ADLINE1>Street</C_ADLINE1><C_ADLINE2>Apt</C_ADLINE2>
        <C_ZIPCODE>ZIP</C_ZIPCODE><C_CITY>City</C_CITY><C_STATE_PROV>State</C_STATE_PROV></Address>
      <ContactInfo><C_ALT_EMAIL>a@example.invalid</C_ALT_EMAIL>
        <C_PHONE_1><C_AREA_CODE>123</C_AREA_CODE><C_LOCAL>456</C_LOCAL><C_EXT>99</C_EXT></C_PHONE_1>
      </ContactInfo>
      <TaxInfo><C_NAT_TX_ID>N</C_NAT_TX_ID></TaxInfo>
      <Account CA_ID="10" CA_TAX_ST="1"><CA_B_ID>5</CA_B_ID><CA_NAME>Name</CA_NAME></Account>
    </Customer>
  </TPCDI:Action>
  <TPCDI:Action ActionType="UPDCUST" ActionTS="2020-01-02T01:00:00">
    <Customer C_ID="1"><Address><C_ADLINE2 /></Address>
      <ContactInfo><C_ALT_EMAIL /></ContactInfo></Customer>
  </TPCDI:Action>
  <TPCDI:Action ActionType="UPDACCT" ActionTS="2020-01-02T02:00:00">
    <Customer C_ID="1"><Account CA_ID="10"><CA_NAME /></Account></Customer>
  </TPCDI:Action>
  <TPCDI:Action ActionType="UPDCUST" ActionTS="2020-01-02T03:00:00">
    <Customer C_ID="1"><Address><C_CITY>New City</C_CITY></Address></Customer>
  </TPCDI:Action>
  <TPCDI:Action ActionType="INACT" ActionTS="2020-01-03T01:00:00">
    <Customer C_ID="1" />
  </TPCDI:Action>
</TPCDI:Actions>"""
        prospect = dict(LastName="LAST", FirstName="FIRST", AddressLine1="STREET",
                        AddressLine2=None, PostalCode="zip", AgencyID="A1",
                        CreditRating=700, NetWorth=500, MarketingNameplate=None)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "CustomerMgmt.xml"
            path.write_text(xml, encoding="utf-8")
            customers, accounts, alerts, counts, matches = build_histories(
                path, {5: 55}, {"N": ("National", "0.1")}, [prospect], date(2020, 1, 4))
        self.assertEqual([str(day) for day, _ in customers[1]], ["2020-01-01", "2020-01-02", "2020-01-03"])
        self.assertEqual([str(day) for day, _ in accounts[10]], ["2020-01-01", "2020-01-02", "2020-01-03"])
        self.assertEqual(customers[1][0][1]["Phone1"], "(123) 45699")
        self.assertEqual(customers[1][1][1]["AddressLine1"], "Street")
        self.assertIsNone(customers[1][1][1]["AddressLine2"])
        self.assertIsNone(customers[1][1][1]["Email2"])
        self.assertIsNone(customers[1][0][1]["AgencyID"])
        self.assertEqual(customers[1][-1][1]["AgencyID"], "A1")
        self.assertEqual(accounts[10][1][1]["TaxStatus"], 1)
        self.assertIsNone(accounts[10][1][1]["AccountDesc"])
        self.assertEqual(accounts[10][-1][1]["Status"], "INACTIVE")
        self.assertEqual(matches, {1: "A1"})
        self.assertFalse(alerts)
        self.assertEqual(counts["UPDCUST"], 2)

    def test_invalid_tier_and_date_alerts_and_missing_fields(self):
        xml = """<TPCDI:Actions xmlns:TPCDI="http://www.tpc.org/tpc-di">
<TPCDI:Action ActionType="NEW" ActionTS="2020-01-01T01:00:00">
<Customer C_ID="1" C_TAX_ID="T" C_TIER="9" C_DOB="1919-12-31">
<Name><C_L_NAME>L</C_L_NAME><C_F_NAME>F</C_F_NAME></Name>
<Address><C_ADLINE1>A</C_ADLINE1><C_ZIPCODE>Z</C_ZIPCODE><C_CITY>C</C_CITY><C_STATE_PROV>S</C_STATE_PROV></Address>
<Account CA_ID="1"><CA_B_ID>5</CA_B_ID></Account></Customer></TPCDI:Action>
</TPCDI:Actions>"""
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "CustomerMgmt.xml"
            path.write_text(xml, encoding="utf-8")
            customers, _, alerts, _, _ = build_histories(path, {5: 5}, {}, [], date(2020, 1, 1))
            self.assertIsNone(customers[1][0][1]["Gender"])
            self.assertEqual([message for message, _ in alerts], ["Invalid customer tier", "DOB out of range"])
            path.write_text(xml.replace("<C_CITY>C</C_CITY>", ""), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing required fields"):
                build_histories(path, {5: 5}, {}, [], date(2020, 1, 1))


if __name__ == "__main__":
    unittest.main()
