"""Load coordinated historical customer, account and prospect data."""

import argparse
import sys
from bisect import bisect_right
from datetime import date
from decimal import Decimal

from scripts.customer_history import build_histories
from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql
from scripts.prospects import FIELDS as PROSPECT_FIELDS, read_prospects
from scripts.sql_literals import sql_text


END_OF_TIME = date(9999, 12, 31)
CUSTOMER_COLUMNS = (
    "SK_CustomerID", "CustomerID", "TaxID", "Status", "LastName", "FirstName",
    "MiddleInitial", "Gender", "Tier", "DOB", "AddressLine1", "AddressLine2",
    "PostalCode", "City", "StateProv", "Country", "Phone1", "Phone2", "Phone3",
    "Email1", "Email2", "NationalTaxRateDesc", "NationalTaxRate",
    "LocalTaxRateDesc", "LocalTaxRate", "AgencyID", "CreditRating", "NetWorth",
    "MarketingNameplate", "IsCurrent", "BatchID", "EffectiveDate", "EndDate",
)
ACCOUNT_COLUMNS = (
    "SK_AccountID", "AccountID", "SK_BrokerID", "SK_CustomerID", "Status",
    "AccountDesc", "TaxStatus", "IsCurrent", "BatchID", "EffectiveDate", "EndDate",
)
PROSPECT_COLUMNS = ("AgencyID", "SK_RecordDateID", "SK_UpdateDateID", "BatchID",
                    "IsCustomer") + PROSPECT_FIELDS[1:] + ("MarketingNameplate",)


def _literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return sql_text(value)
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, date):
        return f"'{value.isoformat()}'"
    raise TypeError(f"unsupported SQL value: {type(value).__name__}")


def _load_lookups(database, batch_date):
    output = execute_sql(
        "SELECT BrokerID,SK_BrokerID FROM DimBroker WHERE IsCurrent=1;", database,
    )
    brokers = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 2 or not all(value.isdigit() for value in fields):
            raise RuntimeError(f"invalid broker lookup row: {line!r}")
        broker, key = map(int, fields)
        if broker in brokers:
            raise RuntimeError(f"multiple current versions for broker {broker}")
        brokers[broker] = key
    taxes = {}
    output = execute_sql("SELECT HEX(TX_ID),HEX(TX_NAME),TX_RATE FROM TaxRate;", database)
    for line in output.splitlines():
        fields = line.split("\t")
        try:
            if len(fields) != 3:
                raise ValueError("unexpected tax columns")
            identifier = bytes.fromhex(fields[0]).decode("utf-8")
            description = bytes.fromhex(fields[1]).decode("utf-8")
            rate = Decimal(fields[2])
            if not rate.is_finite() or identifier in taxes:
                raise ValueError("invalid or duplicate tax rate")
            taxes[identifier] = (description, rate)
        except (ValueError, UnicodeError) as exc:
            raise RuntimeError(f"invalid tax lookup row: {line!r}") from exc
    output = execute_sql(
        f"SELECT SK_DateID FROM DimDate WHERE DateValue='{batch_date.isoformat()}';", database,
    ).splitlines()
    if not brokers or not taxes or len(output) != 1 or not output[0].isdigit():
        raise ValueError(f"missing broker, tax or batch-date lookup in {database}")
    return brokers, taxes, int(output[0])


def _audit_counts(database):
    output = execute_sql(
        "SELECT DataSet,Attribute,Value FROM Audit WHERE BatchID=1 AND "
        "((DataSet='DimCustomer' AND Attribute IN ('C_NEW','C_UPDCUST','C_INACT')) OR "
        "(DataSet='DimAccount' AND Attribute IN ('CA_ADDACCT','CA_UPDACCT','CA_CLOSEACCT')) OR "
        "(DataSet='Prospect' AND Attribute IN ('P_RECORDS','P_NEW')));",
        database,
    )
    result = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 3 or not fields[2].isdigit() or (fields[0], fields[1]) in result:
            raise RuntimeError(f"invalid customer/prospect audit row: {line!r}")
        result[(fields[0], fields[1])] = int(fields[2])
    return result


def _customer_rows(histories):
    rows, keys = [], {}
    for customer_id in sorted(histories):
        entries = histories[customer_id]
        for index, (day, state) in enumerate(entries):
            end = entries[index + 1][0] if index + 1 < len(entries) else END_OF_TIME
            key = len(rows) + 1
            keys[(customer_id, day)] = key
            values = [key] + [
                (end == END_OF_TIME) if column == "IsCurrent" else
                1 if column == "BatchID" else day if column == "EffectiveDate" else
                end if column == "EndDate" else state[column]
                for column in CUSTOMER_COLUMNS[1:]
            ]
            rows.append("(" + ",".join(map(_literal, values)) + ")")
    return rows, keys


def _account_rows(histories, customers, customer_keys):
    rows = []
    for account_id in sorted(histories):
        entries = histories[account_id]
        for index, (day, state) in enumerate(entries):
            end = entries[index + 1][0] if index + 1 < len(entries) else END_OF_TIME
            customer_entries = customers[state["CustomerID"]]
            days = [entry[0] for entry in customer_entries]
            position = bisect_right(days, day) - 1
            if position < 0:
                raise ValueError(f"account {account_id} precedes its customer")
            customer_end = customer_entries[position + 1][0] if position + 1 < len(customer_entries) else END_OF_TIME
            if end > customer_end:
                raise ValueError(f"account {account_id} is missing customer propagation at {customer_end}")
            customer_key = customer_keys[(state["CustomerID"], days[position])]
            values = (len(rows) + 1, account_id, state["SK_BrokerID"], customer_key,
                      state["Status"], state["AccountDesc"], state["TaxStatus"],
                      end == END_OF_TIME, 1, day, end)
            rows.append("(" + ",".join(map(_literal, values)) + ")")
    return rows


def _prospect_rows(prospects, customers, matches, date_key):
    active_agencies = {
        agency for customer_id, agency in matches.items()
        if customers[customer_id][-1][1]["Status"] == "ACTIVE"
    }
    rows = []
    for prospect in prospects:
        values = [prospect["AgencyID"], date_key, date_key, 1, prospect["AgencyID"] in active_agencies]
        values.extend(prospect[column] for column in PROSPECT_FIELDS[1:])
        values.append(prospect["MarketingNameplate"])
        rows.append("(" + ",".join(map(_literal, values)) + ")")
    return rows


def _insert_statements(table, columns, rows):
    return [
        f"INSERT INTO {table} ({','.join(columns)}) VALUES\n" + ",\n".join(rows[start:start + 500]) + ";"
        for start in range(0, len(rows), 500)
    ]


def load_customer_data(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    batch = directory / "Batch1"
    batch_date = date.fromisoformat((batch / "BatchDate.txt").read_text(encoding="utf-8").strip())
    state = execute_sql(
        "SELECT (SELECT COUNT(*) FROM DimCustomer),(SELECT COUNT(*) FROM DimAccount),"
        "(SELECT COUNT(*) FROM Prospect);", database,
    ).strip().split("\t")
    if len(state) != 3 or not all(value.isdigit() for value in state):
        raise RuntimeError(f"invalid customer target counts: {state!r}")
    if any(int(value) for value in state):
        raise ValueError(f"customer, account or prospect target is not empty in {database}")
    brokers, taxes, date_key = _load_lookups(database, batch_date)
    prospects = read_prospects(batch / "Prospect.csv")
    customers, accounts, alerts, counts, matches = build_histories(
        batch / "CustomerMgmt.xml", brokers, taxes, prospects, batch_date,
    )
    expected_audit = {
        ("DimCustomer", "C_NEW"): counts["NEW"],
        ("DimCustomer", "C_UPDCUST"): counts["UPDCUST"],
        ("DimCustomer", "C_INACT"): counts["INACT"],
        ("DimAccount", "CA_ADDACCT"): counts["ACCOUNT_ADDACCT"],
        ("DimAccount", "CA_UPDACCT"): counts["ACCOUNT_UPDACCT"],
        ("DimAccount", "CA_CLOSEACCT"): counts["ACCOUNT_CLOSEACCT"],
        ("Prospect", "P_RECORDS"): len(prospects),
        ("Prospect", "P_NEW"): len(prospects),
    }
    actual_audit = _audit_counts(database)
    if actual_audit != expected_audit:
        raise ValueError(f"customer/prospect audit inputs do not match source counts: {actual_audit!r} != {expected_audit!r}")
    customer_rows, keys = _customer_rows(customers)
    account_rows = _account_rows(accounts, customers, keys)
    prospect_rows = _prospect_rows(prospects, customers, matches, date_key)
    statements = [
        "SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,"
        "ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "START TRANSACTION;",
    ]
    for table, columns, rows in (
        ("DimCustomer", CUSTOMER_COLUMNS, customer_rows),
        ("DimAccount", ACCOUNT_COLUMNS, account_rows),
        ("Prospect", PROSPECT_COLUMNS, prospect_rows),
    ):
        statements.extend(_insert_statements(table, columns, rows))
    for start in range(0, len(alerts), 500):
        values = ",\n".join(
            "(CURRENT_TIMESTAMP(3),1,'DimCustomer'," + sql_text(message) +
            ",'Alert'," + sql_text(data) + ")" for message, data in alerts[start:start + 500]
        )
        statements.append(
            "INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,"
            "MessageType,MessageData) VALUES\n" + values + ";"
        )
    statements.append(
        "INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,"
        "MessageType,MessageData) VALUES (CURRENT_TIMESTAMP(3),1,'Prospect','Inserted rows',"
        f"'Status','{len(prospects)}');"
    )
    statements.append("COMMIT;")
    execute_sql("\n".join(statements), database)
    actual = execute_sql(
        "SELECT (SELECT COUNT(*) FROM DimCustomer),(SELECT COUNT(*) FROM DimAccount),"
        "(SELECT COUNT(*) FROM Prospect);", database,
    ).strip()
    expected = "\t".join(map(str, (len(customer_rows), len(account_rows), len(prospect_rows))))
    if actual != expected:
        raise RuntimeError(f"customer/prospect count mismatch in {database}: expected {expected!r}, found {actual!r}")
    return len(customer_rows), len(account_rows), len(prospect_rows), len(alerts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        customers, accounts, prospects, alerts = load_customer_data(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Customer/account/prospect load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {customers} customer versions, {accounts} account versions, {prospects} prospects "
          f"and {alerts} alerts; official audit not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
