import os
import tempfile
import unittest
from pathlib import Path

from scripts.load_holdings import _holdings_sql
from scripts.load_market_history import _market_sql, prepare_market
from scripts.load_trades import _trade_sql, prepare_trades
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
(4,'2017-04-02','day',2017,'year',20172,'quarter',201704,'month',201713,'week',1,'day',2017,'year',20172,'quarter',0);
INSERT INTO DimTime VALUES
(1,'10:00:00',10,'10',0,'10:00',0,'10:00:00',0,0),
(2,'12:00:00',12,'12',0,'12:00',0,'12:00:00',0,0);
INSERT INTO StatusType VALUES ('CMPT','Completed'),('SBMT','Submitted');
INSERT INTO TradeType VALUES ('TLB','Limit Buy',0,0),('TMB','Market Buy',0,1);
INSERT INTO DimAccount
(SK_AccountID,AccountID,SK_BrokerID,SK_CustomerID,Status,IsCurrent,BatchID,EffectiveDate,EndDate) VALUES
(1,10,1,1,'ACTIVE',0,1,'2010-01-01','2017-01-02'),
(2,10,1,2,'ACTIVE',1,1,'2017-01-02','9999-12-31');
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


if __name__ == "__main__":
    unittest.main()
