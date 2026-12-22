"""Load historical FINWIRE financial records into an isolated run database."""

import argparse
import re
import sys

from scripts.company_history import company_index, resolve_company
from scripts.finwire import (
    finwire_files, finwire_records, fixed_fields, parse_fixed_date,
)
from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql
from scripts.source_values import parse_number


FIN_WIDTHS = (4, 1, 8, 8, 17, 17, 12, 12, 12, 17, 17, 17, 13, 13)
NUMERIC_TYPES = ((15, 2), (15, 2), (10, 2), (10, 2), (10, 2),
                 (15, 2), (15, 2), (15, 2), (12, 0), (12, 0))


def read_financials(directory):
    """Read FIN records, checking format and exact target representability."""
    paths = finwire_files(directory)
    records = []
    prefix_length = 18 + sum(FIN_WIDTHS)
    for path, line_number, stamp, kind, line in finwire_records(paths):
        if kind != "FIN":
            continue
        try:
            if len(line) not in (prefix_length + 10, prefix_length + 60):
                raise ValueError(f"invalid FIN record length: {len(line)}")
            fields = fixed_fields(line, FIN_WIDTHS)
            year, quarter, start, posting = fields[:4]
            if not re.fullmatch(r"[0-9]{4}", year) or quarter not in ("1", "2", "3", "4"):
                raise ValueError("invalid FIN year or quarter")
            start_day = parse_fixed_date(start)
            parse_fixed_date(posting)
            numbers = tuple(
                parse_number(value, precision, scale)
                for value, (precision, scale) in zip(fields[4:], NUMERIC_TYPES)
            )
            reference = line[prefix_length:].rstrip(" ")
            if not reference or (re.fullmatch(r"[0-9]+", reference) and len(reference) != 10):
                raise ValueError(f"invalid FIN company reference: {reference!r}")
            records.append((path, line_number, stamp.date(), reference, int(year),
                            int(quarter), start_day, numbers))
        except ValueError as exc:
            raise ValueError(f"{path}: line {line_number}: {exc}") from exc
    return paths, records


def load_financials(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    paths, records = read_financials(directory / "Batch1")
    state = execute_sql(
        "SELECT (SELECT COUNT(*) FROM Financial), COUNT(*), COUNT(Value), COALESCE(SUM(Value),0) "
        "FROM Audit WHERE DataSet='Financial' AND BatchID=1 AND Attribute='FW_FIN';",
        database,
    ).strip().split("\t")
    if len(state) != 4 or not all(value.isdigit() for value in state):
        raise RuntimeError(f"invalid financial prerequisites in {database}: {state!r}")
    existing, audit_rows, audit_values, audit_total = map(int, state)
    if existing:
        raise ValueError(f"Financial in {database} is not empty (count: {existing})")
    if audit_rows != len(paths) or audit_values != len(paths) or audit_total != len(records):
        raise ValueError(f"FW_FIN audit inputs do not match {len(paths)} files and {len(records)} source records")
    index = company_index(database)
    rows = []
    for path, line_number, posting_date, reference, year, quarter, start, numbers in records:
        try:
            company = resolve_company(index, reference, posting_date)
        except ValueError as exc:
            raise ValueError(f"{path}: line {line_number}: {exc}") from exc
        values = [str(company), str(year), str(quarter), f"'{start.isoformat()}'"]
        values.extend(format(value, "f") for value in numbers)
        rows.append("(" + ",".join(values) + ")")
    statements = [
        "SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
        "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "START TRANSACTION;",
    ]
    for start in range(0, len(rows), 500):
        statements.append(
            "INSERT INTO Financial (SK_CompanyID,FI_YEAR,FI_QTR,FI_QTR_START_DATE,"
            "FI_REVENUE,FI_NET_EARN,FI_BASIC_EPS,FI_DILUT_EPS,FI_MARGIN,FI_INVENTORY,"
            "FI_ASSETS,FI_LIABILITY,FI_OUT_BASIC,FI_OUT_DILUT) VALUES\n"
            + ",\n".join(rows[start:start + 500]) + ";"
        )
    statements.append("COMMIT;")
    execute_sql("\n".join(statements), database)
    actual = execute_sql("SELECT COUNT(*) FROM Financial;", database).strip()
    if actual != str(len(rows)):
        raise RuntimeError(f"Financial count mismatch in {database}: expected {len(rows)}, found {actual}")
    return len(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        count = load_financials(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Financial load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {count} financial rows into {args.database}; the official audit has not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
