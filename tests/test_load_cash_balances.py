import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import load_cash_balances
from scripts.mysql_runner import execute_sql, execute_sql_with_file, initialize_run_database


class CashTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "CashTransaction.txt"

    def test_accepts_unsorted_and_signed_transactions(self):
        self.path.write_bytes(
            b"2|2020-01-02 10:00:00|-10.00|Debit\r\n"
            b"1|2020-01-01 10:00:00|5.00|Credit\r\n"
        )
        self.assertEqual(load_cash_balances.validate_cash_transactions(self.path), 2)

    def test_rejects_bad_amount_and_field_count(self):
        self.path.write_text("1|2020-01-01 10:00:00|1.234|Bad\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "cannot be represented"):
            load_cash_balances.validate_cash_transactions(self.path)
        self.path.write_text("1|2020-01-01 10:00:00|1.00\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "expected 4 fields"):
            load_cash_balances.validate_cash_transactions(self.path)

    def test_mismatched_audit_stops_before_streaming(self):
        database = "tpcdi_sf3_" + "a" * 32
        self.path.write_text("1|2020-01-01 10:00:00|1.00|Credit\n", encoding="utf-8")
        with patch.object(load_cash_balances, "validate_dataset"), \
             patch.object(load_cash_balances, "ROOT", self.path.parent), \
             patch.object(load_cash_balances, "validate_cash_transactions", return_value=1), \
             patch.object(Path, "stat", return_value=self.path.stat()), \
             patch.object(load_cash_balances, "execute_sql", return_value="0\t2\n"), \
             patch.object(load_cash_balances, "execute_sql_with_file") as execute:
            with self.assertRaisesRegex(ValueError, "does not match source"):
                load_cash_balances.load_cash_balances(3, database)
            execute.assert_not_called()


@unittest.skipUnless(
    os.environ.get("TPCDI_MYSQL_INTEGRATION") == "1",
    "set TPCDI_MYSQL_INTEGRATION=1 to create a retained MySQL fixture database",
)
class CashMySQLTests(unittest.TestCase):
    def test_daily_balances_and_atomic_failures(self):
        database = initialize_run_database(3)
        execute_sql(
            """
INSERT INTO DimDate VALUES
(1,'2017-01-01','day',2017,'year',20171,'quarter',201701,'month',
 201701,'week',1,'day',2017,'year',20171,'quarter',0),
(2,'2017-01-02','day',2017,'year',20171,'quarter',201701,'month',
 201701,'week',2,'day',2017,'year',20171,'quarter',0);
INSERT INTO DimAccount
(SK_AccountID,AccountID,SK_BrokerID,SK_CustomerID,Status,IsCurrent,
 BatchID,EffectiveDate,EndDate) VALUES
(1,10,1,1,'ACTIVE',0,1,'2010-01-01','2017-01-02'),
(2,10,1,2,'ACTIVE',1,1,'2017-01-02','9999-12-31');
""",
            database,
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cash.txt"
            for content, expected in (
                ("999|2017-01-01 10:00:00|1.00|Test\n", "cash_key_resolution"),
                ("bad|2017-01-01 10:00:00|1.00|Test\n", "cash_input_warning"),
            ):
                with self.subTest(expected=expected):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(RuntimeError, expected):
                        execute_sql_with_file(load_cash_balances._cash_sql(1), path, database)
                    self.assertEqual(
                        execute_sql("SELECT COUNT(*) FROM FactCashBalances;", database).strip(),
                        "0",
                    )

            path.write_bytes(
                b"10|2017-01-02 12:00:00|-10.00|Debit\r\n"
                b"10|2017-01-01 11:00:00|5.00|Credit\r\n"
                b"10|2017-01-01 12:00:00|-2.00|Debit\r\n"
            )
            self.assertEqual(
                execute_sql_with_file(load_cash_balances._cash_sql(3), path, database).strip(),
                "2",
            )
        self.assertEqual(
            execute_sql(
                "SELECT SK_AccountID,SK_CustomerID,SK_DateID,Cash "
                "FROM FactCashBalances ORDER BY SK_DateID;",
                database,
            ).splitlines(),
            ["1\t1\t1\t3.00", "2\t2\t2\t-7.00"],
        )


if __name__ == "__main__":
    unittest.main()
