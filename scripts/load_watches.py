"""Load historical watch events with placement-date dimension keys."""

import argparse
import csv
import re
import sys
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql, execute_sql_with_file
from scripts.source_values import parse_timestamp


def validate_watch_history(path):
    """Validate chronological add/remove events without modifying the source."""
    path = Path(path)
    active = set()
    previous = None
    records = activations = 0
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, delimiter="|", quoting=csv.QUOTE_NONE, strict=True)
            for fields in reader:
                try:
                    if len(fields) != 4:
                        raise ValueError(f"expected 4 fields, found {len(fields)}")
                    customer, symbol, timestamp, action = fields
                    if not re.fullmatch(r"[0-9]{1,11}", customer):
                        raise ValueError(f"invalid customer ID: {customer!r}")
                    if not symbol or len(symbol) > 15:
                        raise ValueError(f"invalid security symbol: {symbol!r}")
                    parsed = parse_timestamp(timestamp)
                    if previous is not None and parsed < previous:
                        raise ValueError("watch events are out of timestamp order")
                    previous = parsed
                    key = (int(customer), symbol)
                    if action == "ACTV":
                        if key in active:
                            raise ValueError(f"watch already active: {key!r}")
                        active.add(key)
                        activations += 1
                    elif action == "CNCL":
                        if key not in active:
                            raise ValueError(f"watch is not active: {key!r}")
                        active.remove(key)
                    else:
                        raise ValueError(f"invalid watch action: {action!r}")
                    records += 1
                except ValueError as exc:
                    raise ValueError(f"line {reader.line_num}: {exc}") from exc
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not records:
        raise ValueError(f"{path}: watch history is empty")
    return records, activations


def _watch_sql(records, activations):
    return r"""
SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';
CREATE TEMPORARY TABLE watch_assertion (
    input_ok TINYINT NOT NULL DEFAULT 1,
    source_ok TINYINT NOT NULL DEFAULT 1,
    resolution_ok TINYINT NOT NULL DEFAULT 1,
    target_ok TINYINT NOT NULL DEFAULT 1,
    CONSTRAINT watch_input_warning CHECK (input_ok = 1),
    CONSTRAINT watch_source_count CHECK (source_ok = 1),
    CONSTRAINT watch_key_resolution CHECK (resolution_ok = 1),
    CONSTRAINT watch_target_count CHECK (target_ok = 1)
);
CREATE TEMPORARY TABLE staged_watch (
    seq BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
    CustomerID DECIMAL(11,0) NOT NULL,
    Symbol VARCHAR(15) NOT NULL,
    EventTime DATETIME(3) NOT NULL,
    EventAction CHAR(4) NOT NULL,
    KEY idx_watch_events (CustomerID, Symbol, EventTime, seq)
);
LOAD DATA LOCAL INFILE '/dev/stdin' INTO TABLE staged_watch
CHARACTER SET utf8mb4 FIELDS TERMINATED BY '|' ESCAPED BY ''
LINES TERMINATED BY '\n'
(@customer, @symbol, @event_time, @action)
SET CustomerID=@customer, Symbol=@symbol, EventTime=@event_time,
    EventAction=TRIM(TRAILING '\r' FROM @action);
INSERT INTO watch_assertion (input_ok) SELECT IF(@@warning_count = 0, 1, 0);
INSERT INTO watch_assertion (source_ok) SELECT IF(COUNT(*) = %d, 1, 0) FROM staged_watch;
CREATE TEMPORARY TABLE paired_watch AS
SELECT seq, CustomerID, Symbol, EventTime, EventAction,
       LEAD(EventTime) OVER (PARTITION BY CustomerID, Symbol ORDER BY EventTime, seq) AS NextEventTime
FROM staged_watch;
CREATE TEMPORARY TABLE resolved_watch AS
SELECT e.seq, c.SK_CustomerID, s.SK_SecurityID, placed.SK_DateID AS PlacedID,
       removed.SK_DateID AS RemovedID
FROM paired_watch e
JOIN DimCustomer c ON c.CustomerID=e.CustomerID
    AND c.EffectiveDate <= DATE(e.EventTime) AND DATE(e.EventTime) < c.EndDate
JOIN DimSecurity s ON s.Symbol=e.Symbol
    AND s.EffectiveDate <= DATE(e.EventTime) AND DATE(e.EventTime) < s.EndDate
JOIN DimDate placed ON placed.DateValue=DATE(e.EventTime)
LEFT JOIN DimDate removed ON removed.DateValue=DATE(e.NextEventTime)
WHERE e.EventAction='ACTV' AND (e.NextEventTime IS NULL OR removed.SK_DateID IS NOT NULL);
INSERT INTO watch_assertion (resolution_ok)
SELECT IF(COUNT(*) = %d AND COUNT(DISTINCT seq) = %d, 1, 0) FROM resolved_watch;
START TRANSACTION;
INSERT INTO FactWatches (SK_CustomerID,SK_SecurityID,SK_DateID_DatePlaced,SK_DateID_DateRemoved,BatchID)
SELECT SK_CustomerID,SK_SecurityID,PlacedID,RemovedID,1 FROM resolved_watch;
INSERT INTO watch_assertion (target_ok) SELECT IF(COUNT(*) = %d, 1, 0) FROM FactWatches;
COMMIT;
SELECT COUNT(*) FROM FactWatches;
""" % (records, activations, activations, activations)


def load_watches(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    path = directory / "Batch1" / "WatchHistory.txt"
    original = path.stat()
    records, activations = validate_watch_history(path)
    output = execute_sql(
        "SELECT (SELECT COUNT(*) FROM FactWatches),Attribute,Value FROM Audit "
        "WHERE DataSet='FactWatches' AND BatchID=1 AND Attribute IN ('WH_RECORDS','WH_ACTIVE');",
        database,
    )
    audit = {}
    existing_counts = set()
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 3 or not fields[0].isdigit() or not fields[2].isdigit() or fields[1] in audit:
            raise RuntimeError(f"invalid watch audit or target count: {line!r}")
        existing_counts.add(int(fields[0]))
        audit[fields[1]] = int(fields[2])
    if existing_counts != {0}:
        raise ValueError(f"FactWatches is not empty or audit data is missing in {database}")
    if audit != {"WH_RECORDS": records, "WH_ACTIVE": activations}:
        raise ValueError(f"watch audit counts do not match source: {audit!r}")
    after_validation = path.stat()
    if (after_validation.st_size, after_validation.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"watch source changed during validation: {path}")
    actual = execute_sql_with_file(_watch_sql(records, activations), path, database).strip()
    if actual != str(activations):
        raise RuntimeError(f"FactWatches count mismatch in {database}: expected {activations}, found {actual!r}")
    final = path.stat()
    if (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"watch source changed during loading: {path}")
    return records, activations


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        records, activations = load_watches(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Watch load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {activations} watch placements from {records} events; official audit not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
