"""Load historical holding changes using their current trade's keys."""

import argparse
import csv
import re
import sys
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql, execute_sql_with_file
from scripts.source_values import parse_number


def validate_holding_fields(fields):
    if len(fields) != 4:
        raise ValueError(f"expected 4 fields, found {len(fields)}")
    original, current, before, after = fields
    if not re.fullmatch(r"[0-9]{1,11}", original) or not re.fullmatch(r"[0-9]{1,11}", current):
        raise ValueError("invalid holding trade ID")
    parse_number(before, 6, 0)
    parse_number(after, 6, 0)


def validate_holdings(path):
    path = Path(path)
    records = 0
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, delimiter="|", quoting=csv.QUOTE_NONE, strict=True)
            for fields in reader:
                try:
                    validate_holding_fields(fields)
                    records += 1
                except ValueError as exc:
                    raise ValueError(f"line {reader.line_num}: {exc}") from exc
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not records:
        raise ValueError(f"{path}: holding history is empty")
    return records


def _holdings_sql(records, batch_id=1):
    if batch_id not in (1, 2, 3):
        raise ValueError(f"unsupported batch: {batch_id}")
    return r"""
SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';
CREATE TEMPORARY TABLE holding_assertion (
    input_ok TINYINT NOT NULL DEFAULT 1, source_ok TINYINT NOT NULL DEFAULT 1,
    resolution_ok TINYINT NOT NULL DEFAULT 1, batch_ok TINYINT NOT NULL DEFAULT 1,
    target_ok TINYINT NOT NULL DEFAULT 1,
    CONSTRAINT holding_input_warning CHECK (input_ok=1),
    CONSTRAINT holding_source_count CHECK (source_ok=1),
    CONSTRAINT holding_key_resolution CHECK (resolution_ok=1),
    CONSTRAINT holding_batch_state CHECK (batch_ok=1),
    CONSTRAINT holding_target_count CHECK (target_ok=1)
);
CREATE TEMPORARY TABLE staged_holding (
    seq BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    OriginalTradeID DECIMAL(11,0) NOT NULL, CurrentTradeID DECIMAL(11,0) NOT NULL,
    BeforeQuantity DECIMAL(6,0) NOT NULL, AfterQuantity DECIMAL(6,0) NOT NULL
);
LOAD DATA LOCAL INFILE '/dev/stdin' INTO TABLE staged_holding
CHARACTER SET utf8mb4 FIELDS TERMINATED BY '|' ESCAPED BY '' LINES TERMINATED BY '\n'
(@original,@current,@before,@after)
SET OriginalTradeID=@original, CurrentTradeID=@current, BeforeQuantity=@before,
    AfterQuantity=TRIM(TRAILING '\r' FROM @after);
INSERT INTO holding_assertion (input_ok) SELECT IF(@@warning_count=0,1,0);
INSERT INTO holding_assertion (source_ok) SELECT IF(COUNT(*)=%d,1,0) FROM staged_holding;
INSERT INTO holding_assertion (batch_ok)
SELECT IF(COUNT(*)=0,1,0) FROM FactHoldings WHERE BatchID >= %d;
CREATE TEMPORARY TABLE resolved_holding AS
SELECT h.seq,h.OriginalTradeID,h.CurrentTradeID,h.AfterQuantity,
       t.SK_CustomerID,t.SK_AccountID,t.SK_SecurityID,t.SK_CompanyID,
       t.SK_CloseDateID,t.SK_CloseTimeID,t.TradePrice
FROM staged_holding h
JOIN DimTrade original ON original.TradeID=h.OriginalTradeID
JOIN DimTrade t ON t.TradeID=h.CurrentTradeID
WHERE t.SK_CloseDateID IS NOT NULL AND t.SK_CloseTimeID IS NOT NULL AND t.TradePrice > 0;
INSERT INTO holding_assertion (resolution_ok)
SELECT IF(COUNT(*)=%d AND COUNT(DISTINCT seq)=%d,1,0) FROM resolved_holding;
START TRANSACTION;
INSERT INTO FactHoldings
(TradeID,CurrentTradeID,SK_CustomerID,SK_AccountID,SK_SecurityID,SK_CompanyID,
 SK_DateID,SK_TimeID,CurrentPrice,CurrentHolding,BatchID)
SELECT OriginalTradeID,CurrentTradeID,SK_CustomerID,SK_AccountID,SK_SecurityID,SK_CompanyID,
 SK_CloseDateID,SK_CloseTimeID,TradePrice,AfterQuantity,%d FROM resolved_holding;
INSERT INTO holding_assertion (target_ok) SELECT IF(COUNT(*)=%d,1,0) FROM FactHoldings WHERE BatchID=%d;
COMMIT;
SELECT COUNT(*) FROM FactHoldings WHERE BatchID=%d;
""" % (records, batch_id, records, records, batch_id, records, batch_id, batch_id)


def load_holdings(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    path = directory / "Batch1" / "HoldingHistory.txt"
    original = path.stat()
    records = validate_holdings(path)
    output = execute_sql(
        "SELECT (SELECT COUNT(*) FROM FactHoldings),Value FROM Audit "
        "WHERE DataSet='FactHoldings' AND BatchID=1 AND Attribute='HH_RECORDS';",
        database,
    ).splitlines()
    if len(output) != 1 or not re.fullmatch(r"[0-9]+\t[0-9]+", output[0]):
        raise RuntimeError(f"missing or invalid holding audit input in {database}: {output!r}")
    existing, audit_count = map(int, output[0].split("\t"))
    if existing:
        raise ValueError(f"FactHoldings in {database} is not empty (count: {existing})")
    if audit_count != records:
        raise ValueError(f"holding audit count {audit_count} does not match source count {records}")
    after_validation = path.stat()
    if (after_validation.st_size, after_validation.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"holding source changed during validation: {path}")
    actual = execute_sql_with_file(_holdings_sql(records), path, database).strip()
    if actual != str(records):
        raise RuntimeError(f"FactHoldings count mismatch in {database}: {actual!r}")
    final = path.stat()
    if (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"holding source changed during loading: {path}")
    return records


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        records = load_holdings(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Holding load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {records} historical holding records; official audit not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
