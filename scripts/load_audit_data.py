"""Load generated TPC-DI audit CSV files into an empty run database."""

import argparse
import csv
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql
from scripts.sql_literals import sql_text


HEADER = ["DataSet", "BatchID", "Date", "Attribute", "Value", "DValue"]


def _integer(value):
    value = value.strip()
    if not value:
        return None
    number = Decimal(value)
    if not number.is_finite() or abs(number) >= 10**15 or number != number.to_integral_value():
        raise ValueError(f"invalid integer: {value!r}")
    return int(number)


def _decimal(value):
    value = value.strip()
    if not value:
        return None
    number = Decimal(value)
    if not number.is_finite() or abs(number) >= 10**15:
        raise ValueError(f"invalid decimal: {value!r}")
    scaled = number.scaleb(5)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"decimal has more than five fractional digits: {value!r}")
    return number


def _date(value):
    value = value.strip()
    if not value:
        return None
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"invalid date: {value!r}")
    return parsed


def read_audit_files(directory):
    """Read all generated audit files, checking their headers and values."""
    directory = Path(directory)
    files = sorted(directory.glob("*_audit.csv"))
    files.extend(sorted(directory.glob("Batch[123]/*_audit.csv")))
    if not files:
        raise ValueError(f"no audit files found in {directory}")
    rows = []
    for path in files:
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                reader = csv.reader(stream, strict=True)
                header = next(reader, None)
                if header is None or [field.strip() for field in header] != HEADER:
                    raise ValueError("unexpected audit header")
                for fields in reader:
                    try:
                        if len(fields) != 6:
                            raise ValueError(f"expected 6 fields, found {len(fields)}")
                        dataset, batch, day, attribute, value, decimal_value = fields
                        if not dataset.strip() or not attribute.strip():
                            raise ValueError("DataSet and Attribute must not be empty")
                        batch_number = _integer(batch)
                        if batch_number is not None and not 0 <= batch_number <= 99999:
                            raise ValueError(f"invalid BatchID: {batch!r}")
                        rows.append((
                            dataset, batch_number, _date(day), attribute,
                            _integer(value), _decimal(decimal_value),
                        ))
                    except (ValueError, InvalidOperation) as exc:
                        raise ValueError(f"line {reader.line_num}: {exc}") from exc
        except (OSError, UnicodeError, csv.Error, ValueError) as exc:
            raise ValueError(f"{path}: {exc}") from exc
    if not rows:
        raise ValueError(f"no audit records found in {directory}")
    return files, rows


def _sql_row(row):
    dataset, batch, day, attribute, value, decimal_value = row
    return "(" + ",".join((
        sql_text(dataset),
        "NULL" if batch is None else str(batch),
        "NULL" if day is None else f"'{day.isoformat()}'",
        sql_text(attribute),
        "NULL" if value is None else str(value),
        "NULL" if decimal_value is None else format(decimal_value, "f"),
    )) + ")"


def load_audit_data(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    files, rows = read_audit_files(directory)
    existing = execute_sql("SELECT COUNT(*) FROM Audit;", database).strip()
    if existing != "0":
        raise ValueError(f"Audit table in {database} is not empty (count: {existing})")
    statements = [
        "SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
        "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "START TRANSACTION;",
    ]
    for start in range(0, len(rows), 500):
        values = ",\n".join(_sql_row(row) for row in rows[start:start + 500])
        statements.append(
            "INSERT INTO Audit (DataSet, BatchID, `Date`, Attribute, Value, DValue) VALUES\n"
            + values + ";"
        )
    statements.append("COMMIT;")
    execute_sql("\n".join(statements), database)
    count = execute_sql("SELECT COUNT(*) FROM Audit;", database).strip()
    if count != str(len(rows)):
        raise RuntimeError(f"Audit count mismatch in {database}: expected {len(rows)}, found {count}")
    return len(files), len(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        files, rows = load_audit_data(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Audit data load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {rows} audit rows from {files} files into {args.database}; audit checks have not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
