"""Load historical trades and their specified alerts."""

import argparse
import csv
import re
import sys
import tempfile
from itertools import groupby, zip_longest
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql, execute_sql_with_file
from scripts.source_values import parse_number, parse_timestamp


def _id(value):
    if not re.fullmatch(r"[0-9]{1,11}", value):
        raise ValueError(f"invalid identifier: {value!r}")
    return int(value)


def _trade_fields(fields):
    if len(fields) != 14:
        raise ValueError(f"expected 14 trade fields, found {len(fields)}")
    trade, timestamp, status, trade_type, cash, symbol, quantity, bid, account, name, *amounts = fields
    trade_id = _id(trade)
    _id(account)
    parse_timestamp(timestamp)
    if status not in ("PNDG", "SBMT", "CMPT", "CNCL"):
        raise ValueError(f"invalid trade status: {status!r}")
    if trade_type not in ("TMB", "TMS", "TLB", "TLS", "TSL"):
        raise ValueError(f"invalid trade type: {trade_type!r}")
    if cash not in ("0", "1") or not symbol or len(symbol) > 15 or not name or len(name) > 49:
        raise ValueError("invalid cash flag, symbol or execution name")
    if not re.fullmatch(r"[0-9]{1,6}", quantity) or int(quantity) <= 0:
        raise ValueError(f"invalid trade quantity: {quantity!r}")
    if parse_number(bid, 8, 2) <= 0:
        raise ValueError(f"invalid bid price: {bid!r}")
    if status == "CMPT" and not all(amounts):
        raise ValueError("completed trade is missing an amount")
    if status != "CMPT" and any(amounts):
        raise ValueError("non-completed trade has a completed-trade amount")
    for index, value in enumerate(amounts):
        if value:
            amount = parse_number(value, 8 if index == 0 else 10, 2)
            if amount < 0 or (index == 0 and amount == 0):
                raise ValueError(f"invalid trade amount: {value!r}")
    return trade_id


def prepare_trades(trade_path, history_path, output_path):
    """Validate ordered sources and write one temporary staging row per trade."""
    count = history_count = 0
    previous_id = -1
    try:
        with Path(trade_path).open(encoding="utf-8", newline="") as trades, \
             Path(history_path).open(encoding="utf-8", newline="") as histories, \
             Path(output_path).open("w", encoding="utf-8", newline="") as output:
            trade_reader = csv.reader(trades, delimiter="|", quoting=csv.QUOTE_NONE, strict=True)
            history_reader = csv.reader(histories, delimiter="|", quoting=csv.QUOTE_NONE, strict=True)
            groups = groupby(history_reader, key=lambda row: row[0] if row else "")
            writer = csv.writer(output, delimiter="|", quoting=csv.QUOTE_NONE, lineterminator="\n")
            for trade, history_group in zip_longest(trade_reader, groups):
                if trade is None or history_group is None:
                    raise ValueError("trade and history IDs do not match")
                trade_id = _trade_fields(trade)
                if trade_id <= previous_id:
                    raise ValueError(f"trade IDs are not strictly increasing: {trade_id}")
                previous_id = trade_id
                history_id, rows = history_group
                if _id(history_id) != trade_id:
                    raise ValueError(f"history ID {history_id!r} does not match trade {trade_id}")
                events = []
                for row in rows:
                    if len(row) != 3 or _id(row[0]) != trade_id:
                        raise ValueError(f"invalid history record for trade {trade_id}: {row!r}")
                    timestamp = parse_timestamp(row[1])
                    if row[2] not in ("PNDG", "SBMT", "CMPT", "CNCL"):
                        raise ValueError(f"invalid history status: {row[2]!r}")
                    events.append((timestamp, row[2]))
                    history_count += 1
                starts = [time for time, status in events if status == "PNDG"
                          or (status == "SBMT" and trade[3] in ("TMB", "TMS"))]
                closes = [time for time, status in events if status in ("CMPT", "CNCL")]
                if len(starts) != 1 or len(closes) > 1:
                    raise ValueError(f"invalid create/close events for trade {trade_id}")
                if closes and closes[0] < starts[0]:
                    raise ValueError(f"trade {trade_id} closes before creation")
                writer.writerow(trade + [
                    min(time for time, _ in events).isoformat(sep=" "),
                    starts[0].isoformat(sep=" "),
                    closes[0].isoformat(sep=" ") if closes else "",
                ])
                count += 1
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        raise ValueError(f"invalid trade inputs ({trade_path}, {history_path}): {exc}") from exc
    if not count:
        raise ValueError("trade input is empty")
    return count, history_count


def _trade_sql(records, commissions, fees):
    return r"""
SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';
CREATE TEMPORARY TABLE trade_assertion (
    input_ok TINYINT NOT NULL DEFAULT 1, source_ok TINYINT NOT NULL DEFAULT 1,
    resolution_ok TINYINT NOT NULL DEFAULT 1, alerts_ok TINYINT NOT NULL DEFAULT 1,
    target_ok TINYINT NOT NULL DEFAULT 1,
    CONSTRAINT trade_input_warning CHECK (input_ok=1),
    CONSTRAINT trade_source_count CHECK (source_ok=1),
    CONSTRAINT trade_key_resolution CHECK (resolution_ok=1),
    CONSTRAINT trade_alert_count CHECK (alerts_ok=1),
    CONSTRAINT trade_target_count CHECK (target_ok=1)
);
CREATE TEMPORARY TABLE staged_trade (
    TradeID DECIMAL(11,0) NOT NULL PRIMARY KEY, TradeTime DATETIME NOT NULL,
    StatusID CHAR(4) NOT NULL, TypeID CHAR(3) NOT NULL, CashFlag TINYINT NOT NULL,
    Symbol VARCHAR(15) NOT NULL, Quantity DECIMAL(6,0) NOT NULL,
    BidPrice DECIMAL(8,2) NOT NULL, AccountID DECIMAL(11,0) NOT NULL,
    ExecutedBy VARCHAR(49) NOT NULL, TradePrice DECIMAL(8,2) NULL,
    Fee DECIMAL(10,2) NULL, Commission DECIMAL(10,2) NULL, Tax DECIMAL(10,2) NULL,
    FirstTime DATETIME NOT NULL, CreateTime DATETIME NOT NULL, CloseTime DATETIME NULL
);
LOAD DATA LOCAL INFILE '/dev/stdin' INTO TABLE staged_trade
CHARACTER SET utf8mb4 FIELDS TERMINATED BY '|' ESCAPED BY '' LINES TERMINATED BY '\n'
(@id,@time,@status,@type,@cash,@symbol,@quantity,@bid,@account,@name,@price,@fee,@commission,@tax,@first,@create,@close)
SET TradeID=@id,TradeTime=@time,StatusID=@status,TypeID=@type,CashFlag=@cash,
    Symbol=@symbol,Quantity=@quantity,BidPrice=@bid,AccountID=@account,ExecutedBy=@name,
    TradePrice=NULLIF(@price,''),Fee=NULLIF(@fee,''),Commission=NULLIF(@commission,''),
    Tax=NULLIF(@tax,''),FirstTime=@first,CreateTime=@create,
    CloseTime=NULLIF(TRIM(TRAILING '\r' FROM @close),'');
INSERT INTO trade_assertion (input_ok) SELECT IF(@@warning_count=0,1,0);
INSERT INTO trade_assertion (source_ok) SELECT IF(COUNT(*)=%d,1,0) FROM staged_trade;
CREATE TEMPORARY TABLE resolved_trade AS
SELECT t.*,st.ST_NAME AS StatusName,tt.TT_NAME AS TypeName,
       a.SK_BrokerID,a.SK_AccountID,a.SK_CustomerID,s.SK_SecurityID,s.SK_CompanyID,
       cd.SK_DateID AS CreateDateID,ct.SK_TimeID AS CreateTimeID,
       xd.SK_DateID AS CloseDateID,xt.SK_TimeID AS CloseTimeID
FROM staged_trade t
JOIN StatusType st ON st.ST_ID=t.StatusID
JOIN TradeType tt ON tt.TT_ID=t.TypeID
JOIN DimAccount a ON a.AccountID=t.AccountID
    AND a.EffectiveDate <= DATE(t.FirstTime) AND DATE(t.FirstTime) < a.EndDate
JOIN DimSecurity s ON s.Symbol=t.Symbol
    AND s.EffectiveDate <= DATE(t.FirstTime) AND DATE(t.FirstTime) < s.EndDate
JOIN DimDate cd ON cd.DateValue=DATE(t.CreateTime)
JOIN DimTime ct ON ct.TimeValue=TIME(t.CreateTime)
LEFT JOIN DimDate xd ON xd.DateValue=DATE(t.CloseTime)
LEFT JOIN DimTime xt ON xt.TimeValue=TIME(t.CloseTime)
WHERE t.CloseTime IS NULL OR (xd.SK_DateID IS NOT NULL AND xt.SK_TimeID IS NOT NULL);
INSERT INTO trade_assertion (resolution_ok)
SELECT IF(COUNT(*)=%d AND COUNT(DISTINCT TradeID)=%d,1,0) FROM resolved_trade;
INSERT INTO trade_assertion (alerts_ok)
SELECT IF(COALESCE(SUM(Commission > TradePrice * Quantity),0)=%d
      AND COALESCE(SUM(Fee > TradePrice * Quantity),0)=%d,1,0) FROM resolved_trade;
START TRANSACTION;
INSERT INTO DimTrade
(TradeID,SK_BrokerID,SK_CreateDateID,SK_CreateTimeID,SK_CloseDateID,SK_CloseTimeID,
 Status,Type,CashFlag,SK_SecurityID,SK_CompanyID,Quantity,BidPrice,SK_CustomerID,
 SK_AccountID,ExecutedBy,TradePrice,Fee,Commission,Tax,BatchID)
SELECT TradeID,SK_BrokerID,CreateDateID,CreateTimeID,CloseDateID,CloseTimeID,
 StatusName,TypeName,CashFlag,SK_SecurityID,SK_CompanyID,Quantity,BidPrice,SK_CustomerID,
 SK_AccountID,ExecutedBy,TradePrice,Fee,Commission,Tax,1 FROM resolved_trade;
INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData)
SELECT CURRENT_TIMESTAMP(3),1,'DimTrade','Invalid trade commission','Alert',
       CONCAT('T_ID = ',TradeID,', T_COMM = ',Commission)
FROM resolved_trade WHERE Commission > TradePrice * Quantity;
INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData)
SELECT CURRENT_TIMESTAMP(3),1,'DimTrade','Invalid trade fee','Alert',
       CONCAT('T_ID = ',TradeID,', T_CHRG = ',Fee)
FROM resolved_trade WHERE Fee > TradePrice * Quantity;
INSERT INTO trade_assertion (target_ok) SELECT IF(COUNT(*)=%d,1,0) FROM DimTrade;
COMMIT;
SELECT COUNT(*) FROM DimTrade;
""" % (records, records, records, commissions, fees, records)


def load_trades(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    paths = [directory / "Batch1" / name for name in ("Trade.txt", "TradeHistory.txt")]
    original = [(path.stat().st_size, path.stat().st_mtime_ns) for path in paths]
    with tempfile.TemporaryDirectory(prefix="tpcdi-trades-") as temporary:
        stage = Path(temporary) / "trades.txt"
        records, histories = prepare_trades(*paths, stage)
        output = execute_sql(
            "SELECT (SELECT COUNT(*) FROM DimTrade),DataSet,Attribute,Value FROM Audit "
            "WHERE BatchID=1 AND ((DataSet='DimTrade' AND Attribute IN "
            "('T_Records','T_InvalidCommision','T_InvalidCharge')) OR "
            "(DataSet='DimTradeHistory' AND Attribute='TH_Records'));",
            database,
        )
        audit = {}
        existing = set()
        for line in output.splitlines():
            fields = line.split("\t")
            if len(fields) != 4 or not fields[0].isdigit() or not fields[3].isdigit():
                raise RuntimeError(f"invalid trade audit input: {line!r}")
            key = (fields[1], fields[2])
            if key in audit:
                raise RuntimeError(f"duplicate trade audit input: {key!r}")
            existing.add(int(fields[0]))
            audit[key] = int(fields[3])
        required = {("DimTrade", "T_Records"), ("DimTrade", "T_InvalidCommision"),
                    ("DimTrade", "T_InvalidCharge"), ("DimTradeHistory", "TH_Records")}
        if existing != {0} or set(audit) != required:
            raise ValueError(f"trade target is not empty or audit data is missing: {audit!r}")
        if audit[("DimTrade", "T_Records")] != records or audit[("DimTradeHistory", "TH_Records")] != histories:
            raise ValueError(f"trade audit counts do not match source: {audit!r}")
        if [(path.stat().st_size, path.stat().st_mtime_ns) for path in paths] != original:
            raise RuntimeError("trade input changed during validation")
        actual = execute_sql_with_file(
            _trade_sql(records, audit[("DimTrade", "T_InvalidCommision")],
                       audit[("DimTrade", "T_InvalidCharge")]), stage, database,
        ).strip()
        if actual != str(records):
            raise RuntimeError(f"DimTrade count mismatch in {database}: {actual!r}")
        if [(path.stat().st_size, path.stat().st_mtime_ns) for path in paths] != original:
            raise RuntimeError("trade input changed during loading")
    return records, histories


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        trades, histories = load_trades(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Trade load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {trades} trades from {histories} history records; official audit not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
