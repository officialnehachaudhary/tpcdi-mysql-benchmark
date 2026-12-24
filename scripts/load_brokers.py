"""Load the historical broker snapshot from HR.csv into a run database."""

import argparse
import csv
import re
import sys
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql
from scripts.sql_literals import sql_text


def read_brokers(path):
    """Validate HR rows and return the broker fields in EmployeeID order."""
    path = Path(path)
    brokers = []
    previous_id = -1
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            for fields in reader:
                try:
                    if len(fields) != 9:
                        raise ValueError(f"expected 9 fields, found {len(fields)}")
                    employee, manager, first, last, middle, job, branch, office, phone = fields
                    for label, value in (("EmployeeID", employee), ("ManagerID", manager)):
                        if not re.fullmatch(r"[0-9]{1,11}", value):
                            raise ValueError(f"invalid {label}: {value!r}")
                    employee_id = int(employee)
                    if employee_id <= previous_id:
                        raise ValueError("EmployeeID values must be strictly increasing")
                    previous_id = employee_id
                    for label, value, limit, required in (
                        ("EmployeeFirstName", first, 30, True),
                        ("EmployeeLastName", last, 30, True),
                        ("EmployeeMI", middle, 1, False),
                        ("EmployeeBranch", branch, 30, False),
                        ("EmployeeOffice", office, 10, False),
                        ("EmployeePhone", phone, 14, False),
                    ):
                        if len(value) > limit or (required and not value):
                            raise ValueError(f"invalid {label}: {value!r}")
                    if job and not re.fullmatch(r"[0-9]{1,3}", job):
                        raise ValueError(f"invalid EmployeeJobCode: {job!r}")
                    if job and int(job) == 314:
                        brokers.append((employee_id, int(manager), first, last,
                                        middle, branch, office, phone))
                except ValueError as exc:
                    raise ValueError(f"line {reader.line_num}: {exc}") from exc
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if previous_id < 0:
        raise ValueError(f"{path}: HR file is empty")
    return brokers


def _broker_row(key, row):
    employee, manager, first, last, middle, branch, office, phone = row
    fields = [str(key), str(employee), str(manager), sql_text(first), sql_text(last)]
    fields.extend(sql_text(value) if value else "NULL" for value in (middle, branch, office, phone))
    fields.extend(("1", "1", "(SELECT MIN(DateValue) FROM DimDate)", "'9999-12-31'"))
    return "(" + ",".join(fields) + ")"


def load_brokers(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    brokers = read_brokers(directory / "Batch1" / "HR.csv")
    state = execute_sql(
        "SELECT (SELECT COUNT(*) FROM DimBroker), (SELECT COUNT(*) FROM DimDate);"
        "SELECT Value FROM Audit WHERE DataSet='DimBroker' AND BatchID=1 "
        "AND Attribute='HR_BROKERS';", database,
    ).splitlines()
    if len(state) != 2 or not re.fullmatch(r"[0-9]+\t[0-9]+", state[0]) or not state[1].isdigit():
        raise RuntimeError(f"missing or invalid broker prerequisites in {database}: {state!r}")
    existing, date_count = map(int, state[0].split("\t"))
    if existing:
        raise ValueError(f"DimBroker in {database} is not empty (count: {existing})")
    if not date_count:
        raise ValueError(f"DimDate in {database} is empty")
    if int(state[1]) != len(brokers):
        raise ValueError(f"HR_BROKERS audit count {state[1]} does not match source count {len(brokers)}")
    statements = [
        "SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
        "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "START TRANSACTION;",
    ]
    for start in range(0, len(brokers), 500):
        values = ",\n".join(
            _broker_row(index + 1, row)
            for index, row in enumerate(brokers[start:start + 500], start=start)
        )
        statements.append(
            "INSERT INTO DimBroker (SK_BrokerID, BrokerID, ManagerID, FirstName, LastName, "
            "MiddleInitial, Branch, Office, Phone, IsCurrent, BatchID, EffectiveDate, EndDate) VALUES\n"
            + values + ";"
        )
    statements.append("COMMIT;")
    execute_sql("\n".join(statements), database)
    actual = execute_sql("SELECT COUNT(*) FROM DimBroker;", database).strip()
    if actual != str(len(brokers)):
        raise RuntimeError(f"DimBroker count mismatch in {database}: expected {len(brokers)}, found {actual}")
    return len(brokers)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        count = load_brokers(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Broker load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {count} broker rows into {args.database}; the official audit has not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
