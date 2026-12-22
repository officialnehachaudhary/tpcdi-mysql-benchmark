"""Load historical daily cash balances across account history changes."""

import argparse
import csv
import re
import sys
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql, execute_sql_with_file
from scripts.source_values import parse_number, parse_timestamp


def validate_cash_transactions(path):
    path = Path(path)
    records = 0
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, delimiter="|", quoting=csv.QUOTE_NONE, strict=True)
            for fields in reader:
                try:
                    if len(fields) != 4:
                        raise ValueError(f"expected 4 fields, found {len(fields)}")
                    account, timestamp, amount, description = fields
                    if not re.fullmatch(r"[0-9]{1,11}", account):
                        raise ValueError(f"invalid account ID: {account!r}")
                    parse_timestamp(timestamp)
                    parse_number(amount, 10, 2)
                    if not description or len(description) > 100:
                        raise ValueError("invalid cash transaction description")
                    records += 1
                except ValueError as exc:
                    raise ValueError(f"line {reader.line_num}: {exc}") from exc
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not records:
        raise ValueError(f"{path}: cash transaction file is empty")
    return records


def _cash_sql(records):
    return r"""
SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';
CREATE TEMPORARY TABLE cash_assertion (
    input_ok TINYINT NOT NULL DEFAULT 1,
    source_ok TINYINT NOT NULL DEFAULT 1,
    resolution_ok TINYINT NOT NULL DEFAULT 1,
    target_ok TINYINT NOT NULL DEFAULT 1,
    CONSTRAINT cash_input_warning CHECK (input_ok = 1),
    CONSTRAINT cash_source_count CHECK (source_ok = 1),
    CONSTRAINT cash_key_resolution CHECK (resolution_ok = 1),
    CONSTRAINT cash_target_count CHECK (target_ok = 1)
);
CREATE TEMPORARY TABLE staged_cash (
    AccountID DECIMAL(11,0) NOT NULL,
    EventTime DATETIME(3) NOT NULL,
    Amount DECIMAL(10,2) NOT NULL,
    KEY idx_cash_day (AccountID, EventTime)
);
LOAD DATA LOCAL INFILE '/dev/stdin' INTO TABLE staged_cash
CHARACTER SET utf8mb4 FIELDS TERMINATED BY '|' ESCAPED BY ''
LINES TERMINATED BY '\n' (@account,@event_time,@amount,@description)
SET AccountID=@account, EventTime=@event_time, Amount=@amount;
INSERT INTO cash_assertion (input_ok) SELECT IF(@@warning_count = 0, 1, 0);
INSERT INTO cash_assertion (source_ok) SELECT IF(COUNT(*) = %d, 1, 0) FROM staged_cash;
CREATE TEMPORARY TABLE daily_cash AS
SELECT AccountID, DATE(EventTime) AS DayValue, SUM(Amount) AS DailyAmount
FROM staged_cash GROUP BY AccountID, DATE(EventTime);
SET @expected_cash_days = (SELECT COUNT(*) FROM daily_cash);
CREATE TEMPORARY TABLE running_cash AS
SELECT AccountID, DayValue,
       SUM(DailyAmount) OVER (PARTITION BY AccountID ORDER BY DayValue ROWS UNBOUNDED PRECEDING) AS CashBalance
FROM daily_cash;
CREATE TEMPORARY TABLE resolved_cash AS
SELECT r.AccountID, r.DayValue, a.SK_CustomerID, a.SK_AccountID,
       d.SK_DateID, r.CashBalance
FROM running_cash r
JOIN DimAccount a ON a.AccountID=r.AccountID
    AND a.EffectiveDate <= r.DayValue AND r.DayValue < a.EndDate
JOIN DimDate d ON d.DateValue=r.DayValue;
INSERT INTO cash_assertion (resolution_ok)
SELECT IF(COUNT(*) = @expected_cash_days
          AND COUNT(DISTINCT AccountID, DayValue) = @expected_cash_days, 1, 0)
FROM resolved_cash;
START TRANSACTION;
INSERT INTO FactCashBalances (SK_CustomerID,SK_AccountID,SK_DateID,Cash,BatchID)
SELECT SK_CustomerID,SK_AccountID,SK_DateID,CashBalance,1 FROM resolved_cash;
INSERT INTO cash_assertion (target_ok)
SELECT IF((SELECT COUNT(*) FROM FactCashBalances) = @expected_cash_days, 1, 0);
COMMIT;
SELECT COUNT(*) FROM FactCashBalances;
""" % records


def load_cash_balances(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    path = directory / "Batch1" / "CashTransaction.txt"
    original = path.stat()
    records = validate_cash_transactions(path)
    result = execute_sql(
        "SELECT (SELECT COUNT(*) FROM FactCashBalances),Value FROM Audit "
        "WHERE DataSet='DimTradeHistory' AND BatchID=1 AND Attribute='CT_Records';",
        database,
    ).splitlines()
    if len(result) != 1 or not re.fullmatch(r"[0-9]+\t[0-9]+", result[0]):
        raise RuntimeError(f"missing or invalid cash audit input in {database}: {result!r}")
    existing, audit_count = map(int, result[0].split("\t"))
    if existing:
        raise ValueError(f"FactCashBalances in {database} is not empty (count: {existing})")
    if audit_count != records:
        raise ValueError(f"cash audit count {audit_count} does not match source count {records}")
    after_validation = path.stat()
    if (after_validation.st_size, after_validation.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"cash source changed during validation: {path}")
    actual = execute_sql_with_file(_cash_sql(records), path, database).strip()
    if not actual.isdigit():
        raise RuntimeError(f"invalid FactCashBalances count in {database}: {actual!r}")
    final = path.stat()
    if (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"cash source changed during loading: {path}")
    return records, int(actual)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        records, balances = load_cash_balances(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Cash-balance load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {balances} daily cash balances from {records} transactions; official audit not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
