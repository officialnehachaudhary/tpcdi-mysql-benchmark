"""Apply ordered incremental watch activations and cancellations."""

import argparse
import re
import sys
from collections import Counter

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.load_incremental_customers import _cdc_rows
from scripts.mysql_runner import execute_sql
from scripts.source_values import parse_timestamp
from scripts.sql_literals import sql_text


def validate_watch_events(path):
    rows = _cdc_rows(path, 6)
    counts = Counter()
    for number, (flag, _, customer, symbol, timestamp, action) in enumerate(rows, 1):
        try:
            if flag != "I" or not re.fullmatch(r"[0-9]{1,11}", customer):
                raise ValueError("invalid insert flag or customer ID")
            if not symbol or len(symbol) > 15 or action not in ("ACTV", "CNCL"):
                raise ValueError("invalid watch symbol or action")
            parse_timestamp(timestamp)
            counts["WH_RECORDS"] += 1
            counts["WH_ACTIVE"] += action == "ACTV"
        except ValueError as exc:
            raise ValueError(f"{path}: line {number}: {exc}") from exc
    return rows, counts


def watch_sql(rows, batch_id):
    if batch_id not in (2, 3):
        raise ValueError(f"unsupported batch: {batch_id}")
    statements = [
        "SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "CREATE TEMPORARY TABLE inc_watch_assertion ("
        "batch_ok TINYINT NOT NULL DEFAULT 1,ref_ok TINYINT NOT NULL DEFAULT 1,"
        "state_ok TINYINT NOT NULL DEFAULT 1,"
        "CONSTRAINT inc_watch_batch_state CHECK (batch_ok=1),"
        "CONSTRAINT inc_watch_reference CHECK (ref_ok=1),"
        "CONSTRAINT inc_watch_event_state CHECK (state_ok=1));",
        "START TRANSACTION;",
        "INSERT INTO inc_watch_assertion (batch_ok) SELECT IF(COUNT(*)=0,1,0) "
        f"FROM DImessages WHERE BatchID={batch_id} AND MessageSource='FactWatches' "
        "AND MessageType='LoadMarker' AND MessageText='Incremental batch applied';",
    ]
    for _, _, customer, symbol, timestamp, action in rows:
        customer_id = int(customer)
        symbol_sql = f"{sql_text(symbol)} COLLATE utf8mb4_unicode_ci"
        day = timestamp[:10]
        statements.append(
            "INSERT INTO inc_watch_assertion (state_ok) SELECT IF(COUNT(*)=" +
            ("0" if action == "ACTV" else "1") +
            ",1,0) FROM FactWatches f JOIN DimCustomer c ON c.SK_CustomerID=f.SK_CustomerID "
            "JOIN DimSecurity s ON s.SK_SecurityID=f.SK_SecurityID "
            f"WHERE c.CustomerID={customer_id} AND s.Symbol={symbol_sql} AND f.SK_DateID_DateRemoved IS NULL;"
        )
        if action == "ACTV":
            statements.extend((
                "INSERT INTO FactWatches (SK_CustomerID,SK_SecurityID,SK_DateID_DatePlaced,SK_DateID_DateRemoved,BatchID) "
                f"SELECT c.SK_CustomerID,s.SK_SecurityID,d.SK_DateID,NULL,{batch_id} FROM DimCustomer c "
                f"JOIN DimSecurity s ON s.Symbol={symbol_sql} AND s.IsCurrent=1 "
                f"JOIN DimDate d ON d.DateValue='{day}' WHERE c.CustomerID={customer_id} AND c.IsCurrent=1;",
                "INSERT INTO inc_watch_assertion (ref_ok) SELECT IF(ROW_COUNT()=1,1,0);",
            ))
        else:
            statements.extend((
                "UPDATE FactWatches f JOIN DimCustomer c ON c.SK_CustomerID=f.SK_CustomerID "
                "JOIN DimSecurity s ON s.SK_SecurityID=f.SK_SecurityID "
                "JOIN DimDate placed ON placed.SK_DateID=f.SK_DateID_DatePlaced "
                f"JOIN DimDate removed ON removed.DateValue='{day}' "
                f"SET f.SK_DateID_DateRemoved=removed.SK_DateID,f.BatchID={batch_id} "
                f"WHERE c.CustomerID={customer_id} AND s.Symbol={symbol_sql} "
                "AND f.SK_DateID_DateRemoved IS NULL AND placed.DateValue<=removed.DateValue;",
                "INSERT INTO inc_watch_assertion (ref_ok) SELECT IF(ROW_COUNT()=1,1,0);",
            ))
    statements.extend((
        "INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData) "
        f"VALUES (CURRENT_TIMESTAMP(3),{batch_id},'FactWatches','Incremental batch applied','LoadMarker',{sql_text(str(len(rows)))});",
        "COMMIT;",
    ))
    return "\n".join(statements)


def load_incremental_watches(sf, database, batch_id):
    if sf not in SCALE_FACTORS or batch_id not in (2, 3):
        raise ValueError("unsupported scale factor or incremental batch")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    source = directory / f"Batch{batch_id}" / "WatchHistory.txt"
    original = source.stat()
    rows, counts = validate_watch_events(source)
    output = execute_sql(
        "SELECT Attribute,Value FROM Audit WHERE DataSet='FactWatches' "
        f"AND BatchID={batch_id} AND Attribute IN ('WH_RECORDS','WH_ACTIVE');", database,
    )
    audit = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 2 or not fields[1].isdigit() or fields[0] in audit:
            raise RuntimeError(f"invalid incremental watch audit: {line!r}")
        audit[fields[0]] = int(fields[1])
    expected = {key: counts[key] for key in ("WH_RECORDS", "WH_ACTIVE")}
    if audit != expected:
        raise ValueError(f"incremental watch audit mismatch: {audit!r} != {expected!r}")
    checked = source.stat()
    if (checked.st_size, checked.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"watch source changed during validation: {source}")
    execute_sql(watch_sql(rows, batch_id), database)
    final = source.stat()
    if (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"watch source changed during loading: {source}")
    return counts["WH_RECORDS"], counts["WH_ACTIVE"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--batch", type=int, choices=(2, 3), required=True)
    parser.add_argument("--database", required=True, help="run database name")
    args = parser.parse_args(argv)
    try:
        records, activations = load_incremental_watches(args.sf, args.database, args.batch)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Incremental watch load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Batch {args.batch}: applied {records} watch events, including {activations} activations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
