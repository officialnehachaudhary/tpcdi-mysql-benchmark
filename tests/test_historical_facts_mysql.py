import os
import tempfile
import unittest
from pathlib import Path

from scripts.load_holdings import _holdings_sql
from scripts.load_market_history import _market_sql, prepare_market
from scripts.load_trades import _trade_sql, prepare_trades
from scripts.load_incremental_trades import trade_sql
from scripts.load_incremental_watches import watch_sql
from scripts.load_incremental_market import market_sql
from scripts.mysql_runner import execute_sql, execute_sql_with_file, initialize_run_database


@unittest.skipUnless(
    os.environ.get("TPCDI_MYSQL_INTEGRATION") == "1",
    "set TPCDI_MYSQL_INTEGRATION=1 to create a retained MySQL fixture database",
)
class HistoricalFactsMySQLTests(unittest.TestCase):
    def test_temporal_facts_and_failure_paths(self):
        database = initialize_run_database(3)
        execute_sql(
            """
INSERT INTO DimDate VALUES
(1,'2016-09-01','day',2016,'year',20163,'quarter',201609,'month',201635,'week',4,'day',2016,'year',20163,'quarter',0),
(2,'2017-01-01','day',2017,'year',20171,'quarter',201701,'month',201701,'week',1,'day',2017,'year',20171,'quarter',0),
(3,'2017-01-02','day',2017,'year',20171,'quarter',201701,'month',201701,'week',2,'day',2017,'year',20171,'quarter',0),
(4,'2017-04-02','day',2017,'year',20172,'quarter',201704,'month',201713,'week',1,'day',2017,'year',20172,'quarter',0),
(5,'2017-04-03','day',2017,'year',20172,'quarter',201704,'month',201714,'week',2,'day',2017,'year',20172,'quarter',0);
INSERT INTO DimTime VALUES
(1,'10:00:00',10,'10',0,'10:00',0,'10:00:00',0,0),
(2,'12:00:00',12,'12',0,'12:00',0,'12:00:00',0,0);
INSERT INTO StatusType VALUES ('CMPT','Completed'),('SBMT','Submitted'),('PNDG','Pending');
INSERT INTO TradeType VALUES ('TLB','Limit Buy',0,0),('TMB','Market Buy',0,1);
INSERT INTO DimAccount
(SK_AccountID,AccountID,SK_BrokerID,SK_CustomerID,Status,IsCurrent,BatchID,EffectiveDate,EndDate) VALUES
(1,10,1,1,'ACTIVE',0,1,'2010-01-01','2017-01-02'),
(2,10,1,2,'ACTIVE',1,1,'2017-01-02','9999-12-31');
INSERT INTO DimCustomer
(SK_CustomerID,CustomerID,TaxID,Status,LastName,FirstName,DOB,AddressLine1,PostalCode,City,StateProv,IsCurrent,BatchID,EffectiveDate,EndDate) VALUES
(1,10,'tax','Active','Last','First','1980-01-01','Street','123','City','ST',0,1,'2010-01-01','2017-01-02'),
(2,10,'tax','Active','Last','First','1980-01-01','Street','123','City','ST',1,1,'2017-01-02','9999-12-31');
INSERT INTO DimCompany
(SK_CompanyID,CompanyID,Status,Name,Industry,CEO,PostalCode,City,StateProv,Description,IsCurrent,BatchID,EffectiveDate,EndDate) VALUES
(1,7,'ACTIVE','Company','Industry','CEO','10000','City','ST','Description',0,1,'2010-01-01','2017-01-02'),
(2,7,'ACTIVE','Company','Industry','CEO','10000','City','ST','Description',1,1,'2017-01-02','9999-12-31');
INSERT INTO DimSecurity
(SK_SecurityID,Symbol,Issue,Status,Name,ExchangeID,SK_CompanyID,SharesOutstanding,
 FirstTrade,FirstTradeOnExchange,Dividend,IsCurrent,BatchID,EffectiveDate,EndDate) VALUES
(1,'SYM','SH','ACTIVE','Security','NYSE',1,1,'2010-01-01','2010-01-01',1,0,1,'2010-01-01','2017-01-02'),
(2,'SYM','SH','ACTIVE','Security','NYSE',2,1,'2010-01-01','2010-01-01',1,1,1,'2017-01-02','9999-12-31');
INSERT INTO Financial VALUES
(1,2016,4,'2016-10-01',1,1,2.00,2,1,1,1,1,1,1),
(2,2017,1,'2017-01-01',1,1,-2.00,-2,1,1,1,1,1,1);
""",
            database,
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            trade, history, stage = root / "trade", root / "history", root / "stage"
            trade.write_text(
                "1|2017-01-02 12:00:00|CMPT|TLB|1|SYM|10|2.00|10|Name|2.00|100.00|50.00|0.00\n"
                "2|2017-01-02 10:00:00|SBMT|TMB|0|SYM|2|3.00|10|Name||||\n",
                encoding="utf-8",
            )
            history.write_text(
                "1|2017-01-01 10:00:00|PNDG\n1|2017-01-02 12:00:00|CMPT\n"
                "2|2017-01-02 10:00:00|SBMT\n",
                encoding="utf-8",
            )
            self.assertEqual(prepare_trades(trade, history, stage), (2, 3))
            self.assertEqual(execute_sql_with_file(_trade_sql(2, 1, 1), stage, database).strip(), "2")
            self.assertEqual(
                execute_sql(
                    "SELECT TradeID,SK_AccountID,SK_CustomerID,SK_SecurityID,SK_CompanyID,"
                    "SK_CreateTimeID,SK_CloseTimeID FROM DimTrade ORDER BY TradeID;",
                    database,
                ).splitlines(),
                ["1\t1\t1\t1\t1\t1\t2", "2\t2\t2\t2\t2\t1\tNULL"],
            )
            self.assertEqual(
                execute_sql(
                    "SELECT MessageText,MessageData FROM DImessages "
                    "WHERE MessageSource='DimTrade' ORDER BY MessageText;",
                    database,
                ).splitlines(),
                ["Invalid trade commission\tT_ID = 1, T_COMM = 50.00",
                 "Invalid trade fee\tT_ID = 1, T_CHRG = 100.00"],
            )

            for value in ("99|1|0|1\n", "1|2|0|1\n"):
                stage.write_text(value, encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "holding_key_resolution"):
                    execute_sql_with_file(_holdings_sql(1), stage, database)
                self.assertEqual(execute_sql("SELECT COUNT(*) FROM FactHoldings;", database).strip(), "0")
            stage.write_text("1|1|0|-5\n1|1|10|3\n", encoding="utf-8")
            self.assertEqual(execute_sql_with_file(_holdings_sql(2), stage, database).strip(), "2")
            self.assertEqual(
                execute_sql(
                    "SELECT CurrentTradeID,SK_AccountID,CurrentPrice,CurrentHolding "
                    "FROM FactHoldings ORDER BY CurrentHolding;", database,
                ).splitlines(),
                ["1\t1\t2.00\t-5", "1\t1\t2.00\t3"],
            )
            stage.write_text("99|1|0|1\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "holding_key_resolution"):
                execute_sql_with_file(_holdings_sql(1, 2), stage, database)
            self.assertEqual(execute_sql("SELECT COUNT(*) FROM FactHoldings WHERE BatchID=2;", database).strip(), "0")
            stage.write_text("1|1|3|-1\n1|1|-1|2\n", encoding="utf-8")
            self.assertEqual(execute_sql_with_file(_holdings_sql(2, 2), stage, database).strip(), "2")
            with self.assertRaisesRegex(RuntimeError, "holding_batch_state"):
                execute_sql_with_file(_holdings_sql(2, 2), stage, database)
            self.assertEqual(execute_sql("SELECT COUNT(*) FROM FactHoldings WHERE BatchID=2;", database).strip(), "2")

            market = root / "market"
            market.write_text(
                "2017-04-02|SYM|10.00|12.00|4.00|10\n2017-01-02|SYM|10.00|12.00|4.00|10\n"
                "2016-09-01|SYM|10.00|12.00|4.00|10\n2017-01-01|SYM|10.00|12.00|4.00|10\n",
                encoding="utf-8",
            )
            self.assertEqual(prepare_market(market, root / "sort.sqlite", stage), 4)
            self.assertEqual(execute_sql_with_file(_market_sql(4), stage, database).strip(), "4\t1\t1")
            self.assertEqual(
                execute_sql(
                    "SELECT f.SK_DateID,f.SK_SecurityID,f.PERatio,f.Yield,"
                    "f.SK_FiftyTwoWeekHighDate,f.SK_FiftyTwoWeekLowDate "
                    "FROM FactMarketHistory f ORDER BY f.SK_DateID;", database,
                ).splitlines(),
                ["1\t1\tNULL\t10.00\t1\t1", "2\t1\t5.00\t10.00\t1\t1",
                 "3\t2\t5.00\t10.00\t1\t1", "4\t2\tNULL\t10.00\t1\t1"],
            )
            self.assertEqual(
                execute_sql(
                    "SELECT MessageText,MessageType,MessageData FROM DImessages "
                    "WHERE MessageSource='FactMarketHistory' ORDER BY MessageText;", database,
                ).splitlines(),
                ["No earnings for company\tAlert\tDM_S_SYMB = SYM",
                 "Zero earnings per share\tDiagnostic\tDM_S_SYMB = SYM"],
            )
            insert = "I|1|3|2017-01-02 10:00:00|PNDG|TLB|1|SYM|10|2.00|10|Name||||".split("|")
            missing = "U|2|99|2017-01-02 12:00:00|SBMT|TLB|1|SYM|10|2.00|10|Name||||".split("|")
            with self.assertRaisesRegex(RuntimeError, "inc_trade_state"):
                execute_sql(trade_sql([insert, missing], 2), database)
            self.assertEqual(execute_sql("SELECT COUNT(*) FROM DimTrade WHERE TradeID=3;", database).strip(), "0")
            close = "U|2|3|2017-01-02 12:00:00|CMPT|TLB|1|SYM|10|2.00|10|Name|2.00|50.00|40.00|0.00".split("|")
            update = "U|3|2|2017-01-02 12:00:00|CMPT|TMB|0|SYM|2|3.00|10|Name|3.00|1.00|1.00|0.00".split("|")
            execute_sql(trade_sql([insert, close, update], 2), database)
            self.assertEqual(
                execute_sql(
                    "SELECT TradeID,SK_AccountID,SK_CustomerID,SK_SecurityID,SK_CompanyID,"
                    "SK_CloseTimeID,BatchID FROM DimTrade WHERE TradeID IN (2,3) ORDER BY TradeID;",
                    database,
                ).splitlines(),
                ["2\t2\t2\t2\t2\t2\t1", "3\t2\t2\t2\t2\t2\t2"],
            )
            self.assertEqual(
                execute_sql(
                    "SELECT MessageText,MessageData FROM DImessages WHERE MessageSource='DimTrade' "
                    "AND BatchID=2 AND MessageType='Alert' ORDER BY MessageText;", database,
                ).splitlines(),
                ["Invalid trade commission\tT_ID = 3, T_COMM = 40.00",
                 "Invalid trade fee\tT_ID = 3, T_CHRG = 50.00"],
            )
            with self.assertRaisesRegex(RuntimeError, "inc_trade_batch_state"):
                execute_sql(trade_sql([insert, close, update], 2), database)
            execute_sql("INSERT INTO FactWatches VALUES (1,1,2,NULL,1);", database)
            cancel = "I|1|10|SYM|2017-01-02 10:00:00|CNCL".split("|")
            activate = "I|2|10|SYM|2017-01-02 10:00:00|ACTV".split("|")
            invalid = "I|3|10|SYM|2017-01-02 10:00:00|ACTV".split("|")
            with self.assertRaisesRegex(RuntimeError, "inc_watch_event_state"):
                execute_sql(watch_sql([cancel, activate, invalid], 2), database)
            self.assertEqual(
                execute_sql("SELECT COUNT(*) FROM FactWatches WHERE SK_DateID_DateRemoved IS NULL;", database).strip(),
                "1",
            )
            execute_sql(watch_sql([cancel, activate, cancel], 2), database)
            self.assertEqual(
                execute_sql(
                    "SELECT SK_CustomerID,SK_SecurityID,SK_DateID_DatePlaced,SK_DateID_DateRemoved,BatchID "
                    "FROM FactWatches ORDER BY SK_CustomerID;", database,
                ).splitlines(),
                ["1\t1\t2\t3\t2", "2\t2\t3\t3\t2"],
            )
            with self.assertRaisesRegex(RuntimeError, "inc_watch_batch_state"):
                execute_sql(watch_sql([cancel, activate, cancel], 2), database)
            execute_sql(
                """
INSERT INTO DimCompany
(SK_CompanyID,CompanyID,Status,Name,Industry,CEO,PostalCode,City,StateProv,Description,IsCurrent,BatchID,EffectiveDate,EndDate)
VALUES (3,8,'ACTIVE','Other','Industry','CEO','10000','City','ST','Description',1,1,'2010-01-01','9999-12-31');
INSERT INTO DimSecurity
(SK_SecurityID,Symbol,Issue,Status,Name,ExchangeID,SK_CompanyID,SharesOutstanding,
 FirstTrade,FirstTradeOnExchange,Dividend,IsCurrent,BatchID,EffectiveDate,EndDate)
VALUES (3,'NOEPS','SH','ACTIVE','Security','NYSE',3,1,'2010-01-01','2010-01-01',1,1,1,'2010-01-01','9999-12-31');
""", database,
            )
            market_row = "I|1|2017-04-03|SYM|10.00|11.00|5.00|10".split("|")
            missing = "I|2|2017-04-03|MISSING|10.00|11.00|5.00|10".split("|")
            with self.assertRaisesRegex(RuntimeError, "inc_market_reference"):
                execute_sql(market_sql([market_row, missing], 2), database)
            self.assertEqual(execute_sql("SELECT COUNT(*) FROM FactMarketHistory WHERE BatchID=2;", database).strip(), "0")
            no_eps = "I|2|2017-04-03|NOEPS|10.00|11.00|5.00|10".split("|")
            execute_sql(market_sql([market_row, no_eps], 2), database)
            self.assertEqual(
                execute_sql(
                    "SELECT SK_SecurityID,PERatio,Yield,FiftyTwoWeekHigh,SK_FiftyTwoWeekHighDate,"
                    "FiftyTwoWeekLow,SK_FiftyTwoWeekLowDate FROM FactMarketHistory "
                    "WHERE BatchID=2 ORDER BY SK_SecurityID;", database,
                ).splitlines(),
                ["2\tNULL\t10.00\t12.00\t1\t4.00\t1", "3\tNULL\t10.00\t11.00\t5\t5.00\t5"],
            )
            self.assertEqual(
                execute_sql(
                    "SELECT MessageText,MessageType FROM DImessages WHERE MessageSource='FactMarketHistory' "
                    "AND BatchID=2 AND MessageType IN ('Alert','Diagnostic') ORDER BY MessageText;", database,
                ).splitlines(),
                ["No earnings for company\tAlert", "Zero earnings per share\tDiagnostic"],
            )
            with self.assertRaisesRegex(RuntimeError, "inc_market_batch_state"):
                execute_sql(market_sql([market_row, no_eps], 2), database)


if __name__ == "__main__":
    unittest.main()
