"""Load historical FINWIRE company records into an isolated run database."""

import argparse
import re
import sys
from datetime import datetime
from itertools import groupby

from scripts.finwire import finwire_files, finwire_records, fixed_fields
from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql
from scripts.sql_literals import sql_text


CMP_WIDTHS = (60, 10, 4, 2, 4, 8, 80, 80, 12, 25, 20, 24, 46, 150)
VALID_RATINGS = frozenset(
    ("AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-",
     "BB+", "BB", "BB-", "B+", "B", "B-", "CCC+", "CCC", "CCC-", "CC", "C", "D")
)


def read_companies(directory):
    """Read CMP records, preserving file order for equal timestamps."""
    paths = finwire_files(directory)
    records = []
    for path, line_number, stamp, kind, line in finwire_records(paths):
        if kind != "CMP":
            continue
        try:
            if len(line) != 18 + sum(CMP_WIDTHS):
                raise ValueError(f"invalid CMP record length: {len(line)}")
            values = fixed_fields(line, CMP_WIDTHS)
            if not re.fullmatch(r"[0-9]{10}", values[1]):
                raise ValueError(f"invalid CIK: {values[1]!r}")
            if values[5]:
                parsed = datetime.strptime(values[5], "%Y%m%d")
                if parsed.strftime("%Y%m%d") != values[5]:
                    raise ValueError(f"invalid founding date: {values[5]!r}")
            records.append((stamp, tuple(values)))
        except ValueError as exc:
            raise ValueError(f"{path}: line {line_number}: {exc}") from exc
    return paths, records


def company_versions(records):
    """Collapse each company/day to its last input and omit unchanged days."""
    ordered = sorted(records, key=lambda record: (record[1][1], record[0]))
    versions = []
    for _, company in groupby(ordered, key=lambda record: record[1][1]):
        previous = None
        company_rows = []
        for day, daily in groupby(company, key=lambda record: record[0].date()):
            last = list(daily)[-1][1]
            if last != previous:
                company_rows.append((day, last))
                previous = last
        for index, (day, values) in enumerate(company_rows):
            end = company_rows[index + 1][0].isoformat() if index + 1 < len(company_rows) else "9999-12-31"
            versions.append((day.isoformat(), end, values))
    return versions


def _nullable(value):
    return sql_text(value) if value else "NULL"


def _company_row(key, version):
    effective, end, values = version
    (name, cik, status, industry, rating, founding, addr1, addr2, postal,
     city, state, country, ceo, description) = values
    rating_value = _nullable(rating) if rating in VALID_RATINGS else "NULL"
    low_grade = ("0" if rating.startswith(("A", "BBB")) else "1") if rating in VALID_RATINGS else "NULL"
    founding_date = f"'{datetime.strptime(founding, '%Y%m%d').date().isoformat()}'" if founding else "NULL"
    fields = (
        str(key), str(int(cik)),
        f"(SELECT ST_NAME FROM StatusType WHERE ST_ID={sql_text(status)} COLLATE utf8mb4_unicode_ci)",
        _nullable(name),
        f"(SELECT IN_NAME FROM Industry WHERE IN_ID={sql_text(industry)} COLLATE utf8mb4_unicode_ci)",
        rating_value, low_grade, _nullable(ceo), _nullable(addr1), _nullable(addr2),
        _nullable(postal), _nullable(city), _nullable(state), _nullable(country),
        _nullable(description), founding_date, "1" if end == "9999-12-31" else "0",
        "1", f"'{effective}'", f"'{end}'",
    )
    return "(" + ",".join(fields) + ")"


def load_companies(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    paths, records = read_companies(directory / "Batch1")
    versions = company_versions(records)
    state = execute_sql(
        "SELECT (SELECT COUNT(*) FROM DimCompany), (SELECT COUNT(*) FROM Industry), "
        "(SELECT COUNT(*) FROM StatusType), COUNT(*), COUNT(Value), COALESCE(SUM(Value),0) "
        "FROM Audit WHERE DataSet='DimCompany' AND BatchID=1 AND Attribute='FW_CMP';",
        database,
    ).strip().split("\t")
    if len(state) != 6 or not all(value.isdigit() for value in state):
        raise RuntimeError(f"invalid company prerequisites in {database}: {state!r}")
    existing, industries, statuses, audit_rows, audit_values, audit_total = map(int, state)
    if existing:
        raise ValueError(f"DimCompany in {database} is not empty (count: {existing})")
    if not industries or not statuses:
        raise ValueError(f"company reference tables in {database} are empty")
    if audit_rows != len(paths) or audit_values != len(paths) or audit_total != len(records):
        raise ValueError(f"FW_CMP audit inputs do not match {len(paths)} files and {len(records)} source records")
    statements = [
        "SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
        "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "START TRANSACTION;",
    ]
    for start in range(0, len(versions), 500):
        values = ",\n".join(
            _company_row(index + 1, row)
            for index, row in enumerate(versions[start:start + 500], start=start)
        )
        statements.append(
            "INSERT INTO DimCompany (SK_CompanyID, CompanyID, Status, Name, Industry, "
            "SPrating, isLowGrade, CEO, AddressLine1, AddressLine2, PostalCode, City, "
            "StateProv, Country, Description, FoundingDate, IsCurrent, BatchID, "
            "EffectiveDate, EndDate) VALUES\n" + values + ";"
        )
    alerts = [
        "CO_ID = " + str(int(values[1])) + ", CO_SP_RATE = " + values[4]
        for _, values in records if values[4] not in VALID_RATINGS
    ]
    for start in range(0, len(alerts), 500):
        values = ",\n".join(
            "(CURRENT_TIMESTAMP(3),1,'DimCompany','Invalid SPRating','Alert',"
            + sql_text(message) + ")" for message in alerts[start:start + 500]
        )
        statements.append(
            "INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,"
            "MessageType,MessageData) VALUES\n" + values + ";"
        )
    statements.append("COMMIT;")
    execute_sql("\n".join(statements), database)
    actual = execute_sql("SELECT COUNT(*) FROM DimCompany;", database).strip()
    if actual != str(len(versions)):
        raise RuntimeError(f"DimCompany count mismatch in {database}: expected {len(versions)}, found {actual}")
    return len(records), len(versions), len(alerts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        count, versions, alerts = load_companies(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Company load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {versions} company versions from {count} CMP records, with {alerts} alerts; official audit not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
