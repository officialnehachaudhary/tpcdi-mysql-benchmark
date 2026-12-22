"""Apply incremental holding-history changes from completed trades."""

import argparse
import csv
import sys
import tempfile
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.load_holdings import _holdings_sql, validate_holding_fields
from scripts.load_incremental_customers import _cdc_rows
from scripts.mysql_runner import execute_sql, execute_sql_with_file


def prepare_holdings(path, stage):
    rows = _cdc_rows(path, 6)
    with Path(stage).open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output, delimiter="|", quoting=csv.QUOTE_NONE, lineterminator="\n")
        for number, row in enumerate(rows, 1):
            try:
                if row[0] != "I":
                    raise ValueError("holding changes must be inserts")
                validate_holding_fields(row[2:])
                writer.writerow(row[2:])
            except ValueError as exc:
                raise ValueError(f"{path}: line {number}: {exc}") from exc
    return len(rows)


def load_incremental_holdings(sf, database, batch_id):
    if sf not in SCALE_FACTORS or batch_id not in (2, 3):
        raise ValueError("unsupported scale factor or incremental batch")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    source = directory / f"Batch{batch_id}" / "HoldingHistory.txt"
    original = source.stat()
    with tempfile.TemporaryDirectory(prefix="tpcdi-incremental-holdings-") as temporary:
        stage = Path(temporary) / "holdings.txt"
        count = prepare_holdings(source, stage)
        audit = execute_sql(
            "SELECT Value FROM Audit WHERE DataSet='FactHoldings' "
            f"AND BatchID={batch_id} AND Attribute='HH_RECORDS';", database,
        ).splitlines()
        if len(audit) != 1 or not audit[0].isdigit() or int(audit[0]) != count:
            raise ValueError(f"incremental holding audit mismatch: {audit!r}, source count {count}")
        checked = source.stat()
        if (checked.st_size, checked.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
            raise RuntimeError(f"holding source changed during validation: {source}")
        result = execute_sql_with_file(_holdings_sql(count, batch_id), stage, database).strip()
        if result != str(count):
            raise RuntimeError(f"invalid incremental holding result: {result!r}")
        final = source.stat()
        if (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
            raise RuntimeError(f"holding source changed during loading: {source}")
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--batch", type=int, choices=(2, 3), required=True)
    parser.add_argument("--database", required=True, help="run database name")
    args = parser.parse_args(argv)
    try:
        count = load_incremental_holdings(args.sf, args.database, args.batch)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Incremental holding load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Batch {args.batch}: loaded {count} holding records.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
