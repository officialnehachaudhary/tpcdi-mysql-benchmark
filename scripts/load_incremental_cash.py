"""Apply incremental cash transactions to daily account balances."""

import argparse
import csv
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.load_incremental_customers import _cdc_rows
from scripts.mysql_runner import execute_sql, execute_sql_with_file
from scripts.source_values import parse_number, parse_timestamp


def prepare_cash(path, stage, batch_day):
    rows = _cdc_rows(path, 6)
    with Path(stage).open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, delimiter="|", quoting=csv.QUOTE_NONE, lineterminator="\n")
        for number, (flag, _, account, timestamp, amount, description) in enumerate(rows, 1):
            try:
                if flag != "I" or not re.fullmatch(r"[0-9]{1,11}", account):
                    raise ValueError("invalid insert flag or account ID")
                if parse_timestamp(timestamp).date() > batch_day:
                    raise ValueError("cash transaction is after the batch date")
                parse_number(amount, 10, 2)
                if not description or len(description) > 100:
                    raise ValueError("invalid transaction description")
                writer.writerow((account, amount))
            except ValueError as exc:
                raise ValueError(f"{path}: line {number}: {exc}") from exc
    return len(rows)


def _cash_sql(records, batch_day, batch_id):
    day = batch_day.isoformat()
    return r"""
SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';
CREATE TEMPORARY TABLE inc_cash_assertion (
    input_ok TINYINT NOT NULL DEFAULT 1, source_ok TINYINT NOT NULL DEFAULT 1,
    batch_ok TINYINT NOT NULL DEFAULT 1, resolution_ok TINYINT NOT NULL DEFAULT 1,
    prior_ok TINYINT NOT NULL DEFAULT 1, future_ok TINYINT NOT NULL DEFAULT 1,
    target_ok TINYINT NOT NULL DEFAULT 1,
    CONSTRAINT inc_cash_input_warning CHECK (input_ok=1),
    CONSTRAINT inc_cash_source_count CHECK (source_ok=1),
    CONSTRAINT inc_cash_batch_state CHECK (batch_ok=1),
    CONSTRAINT inc_cash_key_resolution CHECK (resolution_ok=1),
    CONSTRAINT inc_cash_prior_balance CHECK (prior_ok=1),
    CONSTRAINT inc_cash_future_balance CHECK (future_ok=1),
    CONSTRAINT inc_cash_target_count CHECK (target_ok=1)
);
CREATE TEMPORARY TABLE inc_staged_cash (AccountID DECIMAL(11,0) NOT NULL,Amount DECIMAL(10,2) NOT NULL);
LOAD DATA LOCAL INFILE '/dev/stdin' INTO TABLE inc_staged_cash
CHARACTER SET utf8mb4 FIELDS TERMINATED BY '|' ESCAPED BY '' LINES TERMINATED BY '\n'
(@account,@amount) SET AccountID=@account,Amount=TRIM(TRAILING '\r' FROM @amount);
INSERT INTO inc_cash_assertion (input_ok) SELECT IF(@@warning_count=0,1,0);
INSERT INTO inc_cash_assertion (source_ok) SELECT IF(COUNT(*)=%d,1,0) FROM inc_staged_cash;
INSERT INTO inc_cash_assertion (batch_ok)
SELECT IF(COUNT(*)=0,1,0) FROM FactCashBalances WHERE BatchID >= %d;
CREATE TEMPORARY TABLE inc_daily_cash AS SELECT AccountID,SUM(Amount) Delta FROM inc_staged_cash GROUP BY AccountID;
SET @inc_cash_accounts=(SELECT COUNT(*) FROM inc_daily_cash);
INSERT INTO inc_cash_assertion (future_ok)
SELECT IF(COUNT(*)=0,1,0) FROM FactCashBalances f
JOIN DimAccount a ON a.SK_AccountID=f.SK_AccountID
JOIN DimDate d ON d.SK_DateID=f.SK_DateID
JOIN inc_daily_cash i ON i.AccountID=a.AccountID
WHERE d.DateValue >= '%s';
CREATE TEMPORARY TABLE inc_cash_prior AS
SELECT a.AccountID,d.DateValue,f.Cash,
       ROW_NUMBER() OVER (PARTITION BY a.AccountID ORDER BY d.DateValue DESC) AS position,
       COUNT(*) OVER (PARTITION BY a.AccountID,d.DateValue) AS same_day
FROM FactCashBalances f
JOIN DimAccount a ON a.SK_AccountID=f.SK_AccountID
JOIN DimDate d ON d.SK_DateID=f.SK_DateID
JOIN inc_daily_cash i ON i.AccountID=a.AccountID
WHERE d.DateValue < '%s';
INSERT INTO inc_cash_assertion (prior_ok)
SELECT IF(COUNT(*)=0,1,0) FROM inc_cash_prior WHERE position=1 AND same_day<>1;
CREATE TEMPORARY TABLE inc_resolved_cash AS
SELECT i.AccountID,a.SK_AccountID,a.SK_CustomerID,d.SK_DateID,
       i.Delta+COALESCE(p.Cash,0) AS Cash
FROM inc_daily_cash i
JOIN DimAccount a ON a.AccountID=i.AccountID AND a.IsCurrent=1
JOIN DimDate d ON d.DateValue='%s'
LEFT JOIN inc_cash_prior p ON p.AccountID=i.AccountID AND p.position=1;
INSERT INTO inc_cash_assertion (resolution_ok)
SELECT IF(COUNT(*)=@inc_cash_accounts AND COUNT(DISTINCT AccountID)=@inc_cash_accounts,1,0)
FROM inc_resolved_cash;
START TRANSACTION;
INSERT INTO FactCashBalances (SK_CustomerID,SK_AccountID,SK_DateID,Cash,BatchID)
SELECT SK_CustomerID,SK_AccountID,SK_DateID,Cash,%d FROM inc_resolved_cash;
INSERT INTO inc_cash_assertion (target_ok)
SELECT IF(COUNT(*)=@inc_cash_accounts,1,0) FROM FactCashBalances WHERE BatchID=%d;
COMMIT;
SELECT COUNT(*) FROM FactCashBalances WHERE BatchID=%d;
""" % (records, batch_id, day, day, day, batch_id, batch_id, batch_id)


def load_incremental_cash(sf, database, batch_id):
    if sf not in SCALE_FACTORS or batch_id not in (2, 3):
        raise ValueError("unsupported scale factor or incremental batch")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    batch = directory / f"Batch{batch_id}"
    batch_day = date.fromisoformat((batch / "BatchDate.txt").read_text(encoding="utf-8").strip())
    source = batch / "CashTransaction.txt"
    original = source.stat()
    with tempfile.TemporaryDirectory(prefix="tpcdi-incremental-cash-") as temporary:
        stage = Path(temporary) / "cash.txt"
        count = prepare_cash(source, stage, batch_day)
        audit = execute_sql(
            "SELECT Value FROM Audit WHERE DataSet='DimTradeHistory' "
            f"AND BatchID={batch_id} AND Attribute='CT_Records';", database,
        ).splitlines()
        if len(audit) != 1 or not audit[0].isdigit() or int(audit[0]) != count:
            raise ValueError(f"incremental cash audit mismatch: {audit!r}, source count {count}")
        checked = source.stat()
        if (checked.st_size, checked.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
            raise RuntimeError(f"cash source changed during validation: {source}")
        result = execute_sql_with_file(_cash_sql(count, batch_day, batch_id), stage, database).strip()
        if not result.isdigit():
            raise RuntimeError(f"invalid incremental cash result: {result!r}")
        final = source.stat()
        if (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
            raise RuntimeError(f"cash source changed during loading: {source}")
    return count, int(result)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--batch", type=int, choices=(2, 3), required=True)
    parser.add_argument("--database", required=True, help="run database name")
    args = parser.parse_args(argv)
    try:
        records, balances = load_incremental_cash(args.sf, args.database, args.batch)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Incremental cash load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Batch {args.batch}: loaded {balances} daily cash balances from {records} transactions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
