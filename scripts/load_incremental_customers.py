"""Apply one incremental batch of prospect, customer and account changes."""

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.load_customer_data import (
    ACCOUNT_COLUMNS, CUSTOMER_COLUMNS, END_OF_TIME, PROSPECT_COLUMNS,
    _insert_statements, _literal, _load_lookups,
)
from scripts.mysql_runner import execute_sql
from scripts.prospects import FIELDS as PROSPECT_FIELDS, match_key, read_prospects
from scripts.sql_literals import sql_text


def _read_rows(database, table, columns, where=""):
    expressions = [f"`{column}`+0" if column in ("IsCurrent", "IsCustomer") else f"`{column}`"
                   for column in columns]
    output = execute_sql(
        f"SELECT HEX(JSON_ARRAY({','.join(expressions)})) FROM `{table}` {where};", database,
    )
    rows = []
    for line in output.splitlines():
        try:
            values = json.loads(bytes.fromhex(line).decode("utf-8"), parse_float=Decimal)
            if not isinstance(values, list) or len(values) != len(columns):
                raise ValueError("unexpected columns")
            rows.append(dict(zip(columns, values)))
        except (ValueError, UnicodeError) as exc:
            raise RuntimeError(f"invalid {table} lookup row") from exc
    return rows


def _cdc_rows(path, width):
    rows, previous = [], -1
    try:
        with Path(path).open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, delimiter="|", quoting=csv.QUOTE_NONE, strict=True)
            for fields in reader:
                if len(fields) != width or fields[0] not in ("I", "U"):
                    raise ValueError(f"line {reader.line_num}: invalid CDC fields")
                if not re.fullmatch(r"[0-9]{1,12}", fields[1]) or int(fields[1]) <= previous:
                    raise ValueError(f"line {reader.line_num}: invalid or unordered CDC sequence")
                previous = int(fields[1])
                rows.append(fields)
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return rows


def _identifier(value):
    if not re.fullmatch(r"[0-9]{1,11}", value):
        raise ValueError(f"invalid identifier: {value!r}")
    return int(value)


def _phone(parts):
    country, area, local, extension = (part or None for part in parts)
    if not local:
        return None
    prefix = f"+{country} ({area}) " if country and area else f"({area}) " if area else ""
    return prefix + local + (extension or "")


def _customer_state(fields, taxes, statuses):
    if fields[4] not in statuses:
        raise ValueError(f"unknown customer status: {fields[4]!r}")
    customer_id = _identifier(fields[2])
    gender = fields[8].upper() if fields[8] else None
    if gender is not None and gender not in ("M", "F"):
        gender = "U"
    tier = fields[9]
    if tier and not re.fullmatch(r"[0-9]", tier):
        raise ValueError(f"invalid customer tier: {tier!r}")
    dob = date.fromisoformat(fields[10])
    if dob.isoformat() != fields[10]:
        raise ValueError(f"invalid customer date of birth: {fields[10]!r}")
    required = (fields[3], fields[5], fields[6], fields[11], fields[13], fields[14], fields[15])
    if not all(required):
        raise ValueError(f"customer {customer_id} has missing required fields")
    local, national = fields[31:33]
    if local not in taxes or national not in taxes:
        raise ValueError(f"unknown customer tax rate: {local!r}, {national!r}")
    local_desc, local_rate = taxes[local]
    national_desc, national_rate = taxes[national]
    return {
        "CustomerID": customer_id, "TaxID": fields[3], "Status": statuses[fields[4]],
        "LastName": fields[5], "FirstName": fields[6], "MiddleInitial": fields[7] or None,
        "Gender": gender, "Tier": int(tier) if tier else None, "DOB": dob.isoformat(),
        "AddressLine1": fields[11], "AddressLine2": fields[12] or None,
        "PostalCode": fields[13], "City": fields[14], "StateProv": fields[15],
        "Country": fields[16] or None, "Phone1": _phone(fields[17:21]),
        "Phone2": _phone(fields[21:25]), "Phone3": _phone(fields[25:29]),
        "Email1": fields[29] or None, "Email2": fields[30] or None,
        "NationalTaxRateDesc": national_desc, "NationalTaxRate": national_rate,
        "LocalTaxRateDesc": local_desc, "LocalTaxRate": local_rate,
    }


def _account_state(fields, brokers, statuses):
    account, broker, customer = map(_identifier, fields[2:5])
    if broker not in brokers or fields[7] not in statuses:
        raise ValueError(f"missing broker or status for account {account}")
    if fields[6] not in ("", "0", "1", "2"):
        raise ValueError(f"invalid tax status for account {account}")
    if len(fields[5]) > 50:
        raise ValueError(f"account name too long for account {account}")
    return {
        "AccountID": account, "CustomerID": customer, "SK_BrokerID": brokers[broker],
        "Status": statuses[fields[7]], "AccountDesc": fields[5] or None,
        "TaxStatus": int(fields[6]) if fields[6] else None,
    }


def build_batch(customers, accounts, previous_prospects, incoming_prospects,
                customer_cdc, account_cdc, brokers, taxes, statuses, batch_day, batch_id, date_key,
                next_customer_key, next_account_key):
    """Derive final daily versions and prospect rows without mutating the inputs."""
    old_customers = {row["CustomerID"]: row for row in customers}
    old_accounts = {row["AccountID"]: row for row in accounts}
    if len(old_customers) != len(customers) or len(old_accounts) != len(accounts):
        raise ValueError("duplicate current customer or account")
    customers_by_key = {row["SK_CustomerID"]: row["CustomerID"] for row in customers}
    current_customers = {key: row.copy() for key, row in old_customers.items()}
    current_accounts = {}
    for key, row in old_accounts.items():
        if row["SK_CustomerID"] not in customers_by_key:
            raise ValueError(f"account {key} has no current customer")
        current_accounts[key] = dict(row, CustomerID=customers_by_key[row["SK_CustomerID"]])
    previous_prospects_by_id = {row["AgencyID"]: row for row in previous_prospects}
    prospects = {key: row.copy() for key, row in previous_prospects_by_id.items()}
    if len(prospects) != len(previous_prospects):
        raise ValueError("duplicate existing prospect agency")
    new_prospects = changed_prospects = 0
    incoming_ids = set()
    for incoming in incoming_prospects:
        agency = incoming["AgencyID"]
        if agency in incoming_ids:
            raise ValueError(f"duplicate incoming prospect: {agency}")
        incoming_ids.add(agency)
        old = prospects.get(agency)
        changed = old is None or any(old[field] != incoming[field] for field in PROSPECT_FIELDS)
        new_prospects += old is None
        changed_prospects += old is not None and changed
        row = dict(incoming)
        row.update(
            SK_RecordDateID=date_key,
            SK_UpdateDateID=date_key if changed else old["SK_UpdateDateID"],
            BatchID=batch_id,
            IsCustomer=0,
        )
        prospects[agency] = row
    prospect_index = {}
    for row in prospects.values():
        key = match_key(row)
        if key in prospect_index:
            raise ValueError(f"ambiguous prospect match key: {key!r}")
        prospect_index[key] = row
    customer_touched, account_touched = set(), set()
    counts, alerts = Counter(), []
    try:
        cutoff = batch_day.replace(year=batch_day.year - 100)
    except ValueError:
        cutoff = batch_day.replace(year=batch_day.year - 100, day=28)
    for fields in customer_cdc:
        state = _customer_state(fields, taxes, statuses)
        key = state["CustomerID"]
        exists = key in current_customers
        if (fields[0] == "I") == exists:
            raise ValueError(f"customer CDC flag conflicts with existing customer {key}")
        old = current_customers.get(key, {})
        current_customers[key] = dict(old, **state)
        customer_touched.add(key)
        counts["C_NEW" if fields[0] == "I" else "C_INACT" if fields[4] == "INAC" else "C_UPDCUST"] += 1
        if state["Tier"] not in (1, 2, 3):
            tier = "" if state["Tier"] is None else str(state["Tier"])
            alerts.append(("Invalid customer tier", f"C_ID = {key}, C_TIER = {tier}"))
        dob = date.fromisoformat(state["DOB"])
        if dob < cutoff or dob > batch_day:
            alerts.append(("DOB out of range", f"C_ID = {key}, C_DOB = {dob.isoformat()}"))
    for fields in account_cdc:
        state = _account_state(fields, brokers, statuses)
        key = state["AccountID"]
        exists = key in current_accounts
        if (fields[0] == "I") == exists:
            raise ValueError(f"account CDC flag conflicts with existing account {key}")
        if state["CustomerID"] not in current_customers:
            raise ValueError(f"account {key} has unknown customer {state['CustomerID']}")
        current_accounts[key] = dict(current_accounts.get(key, {}), **state)
        account_touched.add(key)
        counts["CA_ADDACCT" if fields[0] == "I" else "CA_CLOSEACCT" if fields[7] == "INAC" else "CA_UPDACCT"] += 1

    customer_versions = []
    for key in sorted(current_customers):
        row = current_customers[key]
        prospect = prospect_index.get(match_key(row))
        demographics = {
            "AgencyID": prospect["AgencyID"] if prospect else None,
            "CreditRating": prospect["CreditRating"] if prospect else None,
            "NetWorth": prospect["NetWorth"] if prospect else None,
            "MarketingNameplate": prospect["MarketingNameplate"] if prospect else None,
        }
        old = old_customers.get(key)
        if old is None or any(old[field] != value for field, value in demographics.items()):
            customer_touched.add(key)
        row.update(demographics)
        if key in customer_touched:
            if old and date.fromisoformat(old["EffectiveDate"]) >= batch_day:
                raise ValueError(f"customer {key} already has a version on or after batch date")
            row.update(SK_CustomerID=next_customer_key, IsCurrent=1, BatchID=batch_id,
                       EffectiveDate=batch_day.isoformat(), EndDate=END_OF_TIME.isoformat())
            next_customer_key += 1
            customer_versions.append(row)

    account_versions = []
    for key in sorted(current_accounts):
        row = current_accounts[key]
        customer = current_customers[row["CustomerID"]]
        if row["CustomerID"] in customer_touched:
            account_touched.add(key)
        if customer["Status"].upper() == "INACTIVE":
            row["Status"] = "Inactive"
        row["SK_CustomerID"] = customer["SK_CustomerID"]
        if key in account_touched:
            old = old_accounts.get(key)
            if old and date.fromisoformat(old["EffectiveDate"]) >= batch_day:
                raise ValueError(f"account {key} already has a version on or after batch date")
            row.update(SK_AccountID=next_account_key, IsCurrent=1, BatchID=batch_id,
                       EffectiveDate=batch_day.isoformat(), EndDate=END_OF_TIME.isoformat())
            next_account_key += 1
            account_versions.append(row)

    active_matches = {match_key(row) for row in current_customers.values() if row["Status"].upper() == "ACTIVE"}
    changed_rows = []
    for agency, row in prospects.items():
        is_customer = int(match_key(row) in active_matches)
        row["IsCustomer"] = is_customer
        if agency in incoming_ids:
            changed_rows.append(row)
        else:
            old_row = previous_prospects_by_id.get(agency)
            if old_row is not None and int(old_row["IsCustomer"]) != is_customer:
                row["BatchID"] = batch_id
                changed_rows.append(row)
    counts.update(P_RECORDS=len(incoming_prospects), P_NEW=new_prospects, P_UPDATED=changed_prospects)
    return customer_versions, account_versions, changed_rows, alerts, counts


def load_incremental_customers(sf, database, batch_id):
    if sf not in SCALE_FACTORS or batch_id not in (2, 3):
        raise ValueError("unsupported scale factor or incremental batch")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    batch = directory / f"Batch{batch_id}"
    batch_day = date.fromisoformat((batch / "BatchDate.txt").read_text(encoding="utf-8").strip())
    brokers, taxes, date_key = _load_lookups(database, batch_day)
    statuses = {row["ST_ID"]: row["ST_NAME"] for row in
                _read_rows(database, "StatusType", ("ST_ID", "ST_NAME"))}
    customers = _read_rows(database, "DimCustomer", CUSTOMER_COLUMNS, "WHERE IsCurrent=1")
    accounts = _read_rows(database, "DimAccount", ACCOUNT_COLUMNS, "WHERE IsCurrent=1")
    old_prospects = _read_rows(database, "Prospect", PROSPECT_COLUMNS)
    new_prospects = read_prospects(batch / "Prospect.csv")
    customer_cdc = _cdc_rows(batch / "Customer.txt", 33)
    account_cdc = _cdc_rows(batch / "Account.txt", 8)
    keys = execute_sql(
        "SELECT COALESCE(MAX(SK_CustomerID),0),"
        "(SELECT COALESCE(MAX(SK_AccountID),0) FROM DimAccount) FROM DimCustomer;", database,
    ).strip().split("\t")
    if len(keys) != 2 or not all(value.isdigit() for value in keys):
        raise RuntimeError(f"invalid incremental surrogate key state: {keys!r}")
    customer_versions, account_versions, prospect_rows, alerts, counts = build_batch(
        customers, accounts, old_prospects, new_prospects, customer_cdc, account_cdc,
        brokers, taxes, statuses, batch_day, batch_id, date_key, int(keys[0]) + 1, int(keys[1]) + 1,
    )
    audit_output = execute_sql(
        f"SELECT DataSet,Attribute,Value FROM Audit WHERE BatchID={batch_id} AND "
        "((DataSet='DimCustomer' AND Attribute IN ('C_NEW','C_UPDCUST','C_INACT')) OR "
        "(DataSet='DimAccount' AND Attribute IN ('CA_ADDACCT','CA_UPDACCT','CA_CLOSEACCT')) OR "
        "(DataSet='Prospect' AND Attribute IN ('P_RECORDS','P_NEW')));", database,
    )
    audit = {}
    for line in audit_output.splitlines():
        parts = line.split("\t")
        if len(parts) != 3 or not parts[2].isdigit() or parts[1] in audit:
            raise RuntimeError(f"invalid incremental dimension audit row: {line!r}")
        audit[parts[1]] = int(parts[2])
    expected = {key: counts[key] for key in (
        "C_NEW", "C_UPDCUST", "C_INACT", "CA_ADDACCT", "CA_UPDACCT",
        "CA_CLOSEACCT", "P_RECORDS", "P_NEW",
    )}
    if audit != expected:
        raise ValueError(f"incremental dimension audit mismatch: {audit!r} != {expected!r}")
    statements = ["SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
                  "START TRANSACTION;"]
    for table, natural, versions in (
        ("DimCustomer", "CustomerID", customer_versions), ("DimAccount", "AccountID", account_versions),
    ):
        for offset in range(0, len(versions), 500):
            ids = ",".join(str(row[natural]) for row in versions[offset:offset + 500])
            statements.append(f"UPDATE {table} SET IsCurrent=0,EndDate='{batch_day.isoformat()}' "
                              f"WHERE IsCurrent=1 AND {natural} IN ({ids});")
    for table, columns, versions in (
        ("DimCustomer", CUSTOMER_COLUMNS, customer_versions),
        ("DimAccount", ACCOUNT_COLUMNS, account_versions),
    ):
        rows = ["(" + ",".join(_literal(row[column]) for column in columns) + ")" for row in versions]
        statements.extend(_insert_statements(table, columns, rows))
    for offset in range(0, len(prospect_rows), 500):
        rows = prospect_rows[offset:offset + 500]
        values = ",\n".join("(" + ",".join(_literal(row[column]) for column in PROSPECT_COLUMNS) + ")" for row in rows)
        updates = ",".join(f"`{column}`=VALUES(`{column}`)" for column in PROSPECT_COLUMNS if column != "AgencyID")
        statements.append(f"INSERT INTO Prospect ({','.join(PROSPECT_COLUMNS)}) VALUES\n{values} "
                          f"ON DUPLICATE KEY UPDATE {updates};")
    for text, data in alerts:
        statements.append("INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData) "
                          f"VALUES (CURRENT_TIMESTAMP(3),{batch_id},'DimCustomer',{sql_text(text)},'Alert',{sql_text(data)});")
    for text, value in (("Source rows", counts["P_RECORDS"]), ("Inserted rows", counts["P_NEW"]),
                        ("Updated rows", counts["P_UPDATED"])):
        statements.append("INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData) "
                          f"VALUES (CURRENT_TIMESTAMP(3),{batch_id},'Prospect',{sql_text(text)},'Status',{sql_text(str(value))});")
    statements.append("COMMIT;")
    execute_sql("\n".join(statements), database)
    return len(customer_versions), len(account_versions), counts["P_RECORDS"], counts["P_NEW"], counts["P_UPDATED"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--batch", type=int, choices=(2, 3), required=True)
    parser.add_argument("--database", required=True, help="run database name")
    args = parser.parse_args(argv)
    try:
        result = load_incremental_customers(args.sf, args.database, args.batch)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Incremental customer/account/prospect load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Batch {args.batch}: customer versions, account versions, prospects, inserted, updated: {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
