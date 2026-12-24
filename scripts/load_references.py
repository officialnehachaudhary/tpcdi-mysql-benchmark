"""Load historical TPC-DI reference tables into an empty run database."""

import argparse
import csv
import re
import sys
from datetime import date, time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql
from scripts.sql_literals import sql_text


REFERENCES = (
    (
        "Date.txt", "DimDate",
        ("SK_DateID", "DateValue", "DateDesc", "CalendarYearID", "CalendarYearDesc",
         "CalendarQtrID", "CalendarQtrDesc", "CalendarMonthID", "CalendarMonthDesc",
         "CalendarWeekID", "CalendarWeekDesc", "DayOfWeekNum", "DayOfWeekDesc",
         "FiscalYearID", "FiscalYearDesc", "FiscalQtrID", "FiscalQtrDesc", "HolidayFlag"),
        "idtitititititititb",
    ),
    (
        "Time.txt", "DimTime",
        ("SK_TimeID", "TimeValue", "HourID", "HourDesc", "MinuteID", "MinuteDesc",
         "SecondID", "SecondDesc", "MarketHoursFlag", "OfficeHoursFlag"),
        "imitititbb",
    ),
    ("Industry.txt", "Industry", ("IN_ID", "IN_NAME", "IN_SC_ID"), "ttt"),
    ("StatusType.txt", "StatusType", ("ST_ID", "ST_NAME"), "tt"),
    ("TaxRate.txt", "TaxRate", ("TX_ID", "TX_NAME", "TX_RATE"), "ttn"),
    ("TradeType.txt", "TradeType", ("TT_ID", "TT_NAME", "TT_IS_SELL", "TT_IS_MRKT"), "ttii"),
)


def _literal(value, kind):
    if kind == "b":
        if not value:
            return "NULL"
        if value.lower() not in ("true", "false"):
            raise ValueError(f"invalid boolean: {value!r}")
        return "1" if value.lower() == "true" else "0"
    if not value:
        raise ValueError("required field is empty")
    if kind == "t":
        return sql_text(value)
    if kind == "i":
        if not re.fullmatch(r"[0-9]+", value):
            raise ValueError(f"invalid unsigned integer: {value!r}")
        return str(int(value))
    if kind == "d":
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError(f"invalid date: {value!r}")
        return f"'{value}'"
    if kind == "m":
        parsed = time.fromisoformat(value)
        if parsed.tzinfo is not None or parsed.microsecond % 1000:
            raise ValueError(f"invalid time: {value!r}")
        return sql_text(value)
    if kind == "n":
        number = Decimal(value)
        if not number.is_finite() or not 0 <= number < 10:
            raise ValueError(f"invalid tax rate: {value!r}")
        scaled = number.scaleb(5)
        if scaled != scaled.to_integral_value():
            raise ValueError(f"tax rate has more than five fractional digits: {value!r}")
        return format(number, "f")
    raise ValueError(f"unsupported reference field type: {kind!r}")


def read_reference_file(path, kinds):
    """Validate a pipe-delimited source and return SQL row literals."""
    path = Path(path)
    rows = []
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, delimiter="|", quoting=csv.QUOTE_NONE, strict=True)
            for fields in reader:
                try:
                    if len(fields) != len(kinds):
                        raise ValueError(f"expected {len(kinds)} fields, found {len(fields)}")
                    rows.append("(" + ",".join(_literal(value, kind) for value, kind in zip(fields, kinds)) + ")")
                except (ValueError, InvalidOperation) as exc:
                    raise ValueError(f"line {reader.line_num}: {exc}") from exc
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not rows:
        raise ValueError(f"{path}: reference file is empty")
    return rows


def _table_counts(database):
    sql = " UNION ALL ".join(
        f"SELECT '{table}', COUNT(*) FROM {table}" for _, table, _, _ in REFERENCES
    ) + ";"
    output = execute_sql(sql, database)
    counts = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 2 or not fields[1].isdigit() or fields[0] in counts:
            raise RuntimeError(f"unexpected reference count result: {line!r}")
        counts[fields[0]] = int(fields[1])
    if set(counts) != {table for _, table, _, _ in REFERENCES}:
        raise RuntimeError("reference count query did not return every target table")
    return counts


def load_references(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    current = _table_counts(database)
    occupied = [table for table, count in current.items() if count]
    if occupied:
        raise ValueError(f"reference tables are not empty in {database}: {', '.join(occupied)}")
    statements = [
        "SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
        "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "START TRANSACTION;",
    ]
    expected = {}
    for filename, table, columns, kinds in REFERENCES:
        if len(columns) != len(kinds):
            raise RuntimeError(f"invalid reference mapping for {table}")
        rows = read_reference_file(directory / "Batch1" / filename, kinds)
        expected[table] = len(rows)
        for start in range(0, len(rows), 500):
            statements.append(
                f"INSERT INTO {table} ({', '.join(columns)}) VALUES\n"
                + ",\n".join(rows[start:start + 500]) + ";"
            )
    statements.append("COMMIT;")
    execute_sql("\n".join(statements), database)
    actual = _table_counts(database)
    if actual != expected:
        raise RuntimeError(f"reference row count mismatch in {database}: expected {expected}, found {actual}")
    return expected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        counts = load_references(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Reference load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded reference tables into {args.database}: {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
