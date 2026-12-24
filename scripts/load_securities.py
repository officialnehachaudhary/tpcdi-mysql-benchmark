"""Load historical FINWIRE securities, propagating company history."""

import argparse
import re
import sys
from datetime import date
from itertools import groupby

from scripts.company_history import company_index, resolve_company
from scripts.finwire import (
    finwire_files, finwire_records, fixed_fields, parse_fixed_date,
)
from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql
from scripts.source_values import parse_number
from scripts.sql_literals import sql_text


SEC_WIDTHS = (15, 6, 4, 70, 6, 13, 8, 8, 12)
END_OF_TIME = date(9999, 12, 31)


def read_securities(directory):
    paths = finwire_files(directory)
    records = []
    prefix_length = 18 + sum(SEC_WIDTHS)
    for path, line_number, stamp, kind, line in finwire_records(paths):
        if kind != "SEC":
            continue
        try:
            if len(line) not in (prefix_length + 10, prefix_length + 60):
                raise ValueError(f"invalid SEC record length: {len(line)}")
            fields = fixed_fields(line, SEC_WIDTHS)
            if any(not fields[index] for index in (0, 1, 2, 3, 4)):
                raise ValueError("required SEC text field is empty")
            shares = parse_number(fields[5], 12, 0)
            first_trade = parse_fixed_date(fields[6])
            first_exchange = parse_fixed_date(fields[7])
            dividend = parse_number(fields[8], 10, 2)
            reference = line[prefix_length:].rstrip(" ")
            if not reference or (re.fullmatch(r"[0-9]+", reference) and len(reference) != 10):
                raise ValueError(f"invalid SEC company reference: {reference!r}")
            records.append((path, line_number, stamp, tuple(fields[:5]),
                            shares, first_trade, first_exchange, dividend, reference))
        except ValueError as exc:
            raise ValueError(f"{path}: line {line_number}: {exc}") from exc
    return paths, records


def security_versions(records, index):
    """Combine daily SEC updates with associated company-version boundaries."""
    for (kind, cik), history in index.items():
        if kind == "cik":
            ordered_history = sorted(history)
            for previous, current in zip(ordered_history, ordered_history[1:]):
                if previous[1] > current[0]:
                    raise ValueError(f"company {cik} has overlapping versions")
    natural_by_sk = {
        sk: cik for (kind, cik), history in index.items() if kind == "cik"
        for _, _, sk in history
    }
    ordered = sorted(records, key=lambda row: (row[3][0], row[2]))
    result = []
    for _, symbol_records in groupby(ordered, key=lambda row: row[3][0]):
        events = []
        for day, daily in groupby(symbol_records, key=lambda row: row[2].date()):
            record = list(daily)[-1]
            try:
                company_sk = resolve_company(index, record[8], day)
            except ValueError as exc:
                raise ValueError(f"{record[0]}: line {record[1]}: {exc}") from exc
            events.append((day, record, natural_by_sk[company_sk]))
        for position, (start, record, cik) in enumerate(events):
            stop = events[position + 1][0] if position + 1 < len(events) else END_OF_TIME
            current = start
            while current < stop:
                matches = [(end, sk) for begin, end, sk in index[("cik", cik)]
                           if begin <= current < end]
                if len(matches) != 1:
                    raise ValueError(f"company {cik} at {current} has {len(matches)} versions")
                company_end, company_sk = matches[0]
                end = min(company_end, stop)
                result.append((current, end, company_sk, record))
                current = end
    return result


def _security_row(key, version):
    start, end, company_sk, record = version
    _, _, _, fields, shares, first_trade, first_exchange, dividend, _ = record
    symbol, issue, status, name, exchange = fields
    values = (
        str(key), sql_text(symbol), sql_text(issue),
        f"(SELECT ST_NAME FROM StatusType WHERE ST_ID={sql_text(status)} COLLATE utf8mb4_unicode_ci)",
        sql_text(name), sql_text(exchange), str(company_sk), format(shares, "f"),
        f"'{first_trade.isoformat()}'", f"'{first_exchange.isoformat()}'",
        format(dividend, "f"), "1" if end == END_OF_TIME else "0",
        "1", f"'{start.isoformat()}'", f"'{end.isoformat()}'",
    )
    return "(" + ",".join(values) + ")"


def load_securities(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    paths, records = read_securities(directory / "Batch1")
    state = execute_sql(
        "SELECT (SELECT COUNT(*) FROM DimSecurity), (SELECT COUNT(*) FROM StatusType), "
        "COUNT(*), COUNT(Value), COALESCE(SUM(Value),0) FROM Audit "
        "WHERE DataSet='DimSecurity' AND BatchID=1 AND Attribute='FW_SEC';",
        database,
    ).strip().split("\t")
    if len(state) != 5 or not all(value.isdigit() for value in state):
        raise RuntimeError(f"invalid security prerequisites in {database}: {state!r}")
    existing, statuses, audit_rows, audit_values, audit_total = map(int, state)
    if existing:
        raise ValueError(f"DimSecurity in {database} is not empty (count: {existing})")
    if not statuses:
        raise ValueError(f"StatusType in {database} is empty")
    if audit_rows != len(paths) or audit_values != len(paths) or audit_total != len(records):
        raise ValueError(f"FW_SEC audit inputs do not match {len(paths)} files and {len(records)} source records")
    versions = security_versions(records, company_index(database))
    statements = [
        "SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
        "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "START TRANSACTION;",
    ]
    for start in range(0, len(versions), 500):
        values = ",\n".join(
            _security_row(index + 1, row)
            for index, row in enumerate(versions[start:start + 500], start=start)
        )
        statements.append(
            "INSERT INTO DimSecurity (SK_SecurityID,Symbol,Issue,Status,Name,ExchangeID,"
            "SK_CompanyID,SharesOutstanding,FirstTrade,FirstTradeOnExchange,Dividend,"
            "IsCurrent,BatchID,EffectiveDate,EndDate) VALUES\n" + values + ";"
        )
    statements.append("COMMIT;")
    execute_sql("\n".join(statements), database)
    actual = execute_sql("SELECT COUNT(*) FROM DimSecurity;", database).strip()
    if actual != str(len(versions)):
        raise RuntimeError(f"DimSecurity count mismatch in {database}: expected {len(versions)}, found {actual}")
    return len(records), len(versions)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        count, versions = load_securities(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Security load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {versions} security versions from {count} SEC records; official audit not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
