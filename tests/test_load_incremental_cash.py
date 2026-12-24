import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.load_incremental_cash import _cash_sql, prepare_cash
from scripts.mysql_runner import execute_sql, execute_sql_with_file, initialize_run_database


class IncrementalCashTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name) / "source.txt"
        self.stage = Path(self.temporary.name) / "stage.txt"

    def test_prepares_ordered_same_day_and_signed_transactions(self):
        self.source.write_text(
            "I|1|10|2020-01-02 10:00:00|5.00|Credit\n"
            "I|2|10|2020-01-02 11:00:00|-8.00|Debit\n",
            encoding="utf-8",
        )
        self.assertEqual(prepare_cash(self.source, self.stage, date(2020, 1, 2)), 2)
        self.assertEqual(self.stage.read_text(encoding="utf-8"), "10|5.00\n10|-8.00\n")

    def test_rejects_bad_flag_sequence_or_future_date(self):
        for content, message in (
            ("U|1|10|2020-01-02 10:00:00|5.00|Credit\n", "invalid insert"),
            ("I|2|10|2020-01-02 10:00:00|5.00|Credit\n"
             "I|1|10|2020-01-02 11:00:00|5.00|Credit\n", "unordered CDC"),
            ("I|1|10|2020-01-03 10:00:00|5.00|Credit\n", "after the batch date"),
        ):
            with self.subTest(message=message):
                self.source.write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, message):
                    prepare_cash(self.source, self.stage, date(2020, 1, 2))


@unittest.skipUnless(
    os.environ.get("TPCDI_MYSQL_INTEGRATION") == "1",
    "set TPCDI_MYSQL_INTEGRATION=1 to create a retained MySQL fixture database",
)
class IncrementalCashMySQLTests(unittest.TestCase):
    def test_prior_balance_across_versions_missing_account_and_replay(self):
        database = initialize_run_database(3)
        execute_sql(
            """
INSERT INTO DimDate VALUES
(1,'2017-01-01','day',2017,'year',20171,'quarter',201701,'month',201701,'week',1,'day',2017,'year',20171,'quarter',0),
(2,'2017-01-02','day',2017,'year',20171,'quarter',201701,'month',201701,'week',2,'day',2017,'year',20171,'quarter',0);
INSERT INTO DimAccount
(SK_AccountID,AccountID,SK_BrokerID,SK_CustomerID,Status,IsCurrent,BatchID,EffectiveDate,EndDate) VALUES
(1,10,1,1,'Active',0,1,'2010-01-01','2017-01-02'),
(2,10,1,2,'Active',1,2,'2017-01-02','9999-12-31');
INSERT INTO FactCashBalances VALUES (1,1,1,3.00,1);
""", database,
        )
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary) / "cash.txt"
            stage.write_text("999|1.00\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "inc_cash_key_resolution"):
                execute_sql_with_file(_cash_sql(1, date(2017, 1, 2), 2), stage, database)
            self.assertEqual(execute_sql("SELECT COUNT(*) FROM FactCashBalances;", database).strip(), "1")
            stage.write_text("10|5.00\n10|-15.00\n", encoding="utf-8")
            self.assertEqual(execute_sql_with_file(_cash_sql(2, date(2017, 1, 2), 2), stage, database).strip(), "1")
            self.assertEqual(
                execute_sql(
                    "SELECT SK_AccountID,SK_CustomerID,SK_DateID,Cash FROM FactCashBalances WHERE BatchID=2;",
                    database,
                ).strip(), "2\t2\t2\t-7.00",
            )
            with self.assertRaisesRegex(RuntimeError, "inc_cash_batch_state"):
                execute_sql_with_file(_cash_sql(2, date(2017, 1, 2), 2), stage, database)
            self.assertEqual(execute_sql("SELECT COUNT(*) FROM FactCashBalances;", database).strip(), "2")
            with self.assertRaisesRegex(RuntimeError, "inc_cash_future_balance"):
                execute_sql_with_file(_cash_sql(2, date(2017, 1, 2), 3), stage, database)
            self.assertEqual(execute_sql("SELECT COUNT(*) FROM FactCashBalances;", database).strip(), "2")


if __name__ == "__main__":
    unittest.main()
