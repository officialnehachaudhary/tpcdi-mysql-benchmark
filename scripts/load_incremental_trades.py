"""Apply ordered incremental trade events without replacing original keys."""

import argparse
import sys
from collections import Counter
from decimal import Decimal

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.load_incremental_customers import _cdc_rows
from scripts.load_trades import _trade_fields
from scripts.mysql_runner import execute_sql
from scripts.sql_literals import sql_text


def validate_trade_events(path):
    rows = _cdc_rows(path, 16)
    counts = Counter()
    for number, row in enumerate(rows, 1):
        try:
            _trade_fields(row[2:])
            if row[0] == "I" and row[4] in ("CMPT", "CNCL"):
                raise ValueError("inserted trade cannot already be closed")
            counts["T_Records"] += 1
            counts["T_NEW"] += row[0] == "I"
            counts["T_CanceledTrades"] += row[4] == "CNCL"
            price, fee, commission = row[12:15]
            if price:
                total = Decimal(price) * int(row[8])
                counts["T_InvalidCommision"] += bool(commission) and Decimal(commission) > total
                counts["T_InvalidCharge"] += bool(fee) and Decimal(fee) > total
        except ValueError as exc:
            raise ValueError(f"{path}: line {number}: {exc}") from exc
    return rows, counts


def _nullable(value):
    return value if value else "NULL"


def trade_sql(rows, batch_id):
    if batch_id not in (2, 3):
        raise ValueError(f"unsupported batch: {batch_id}")
    statements = [
        "SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "CREATE TEMPORARY TABLE inc_trade_assertion ("
        "batch_ok TINYINT NOT NULL DEFAULT 1,ref_ok TINYINT NOT NULL DEFAULT 1,"
        "state_ok TINYINT NOT NULL DEFAULT 1,"
        "CONSTRAINT inc_trade_batch_state CHECK (batch_ok=1),"
        "CONSTRAINT inc_trade_reference CHECK (ref_ok=1),"
        "CONSTRAINT inc_trade_state CHECK (state_ok=1));",
        "START TRANSACTION;",
        "INSERT INTO inc_trade_assertion (batch_ok) SELECT IF(COUNT(*)=0,1,0) "
        f"FROM DImessages WHERE BatchID={batch_id} AND MessageSource='DimTrade' "
        "AND MessageType='LoadMarker' AND MessageText='Incremental batch applied';",
    ]
    for row in rows:
        flag, _, trade, timestamp, status, trade_type, cash, symbol, quantity, bid, account, name, price, fee, commission, tax = row
        trade_id = int(trade)
        status_sql, type_sql, symbol_sql = (
            f"{sql_text(value)} COLLATE utf8mb4_unicode_ci"
            for value in (status, trade_type, symbol)
        )
        name_sql = sql_text(name)
        day, time = timestamp.split(" ")
        statements.append(
            "INSERT INTO inc_trade_assertion (ref_ok) SELECT IF(COUNT(*)=1,1,0) "
            "FROM StatusType st JOIN TradeType tt ON tt.TT_ID=" + type_sql +
            f" JOIN DimDate d ON d.DateValue='{day}' JOIN DimTime tm ON tm.TimeValue='{time}' "
            "WHERE st.ST_ID=" + status_sql + ";"
        )
        statements.append(
            "INSERT INTO inc_trade_assertion (state_ok) SELECT IF(COUNT(*)=" +
            ("0" if flag == "I" else "1") +
            f",1,0) FROM DimTrade WHERE TradeID={trade_id};"
        )
        if flag == "I":
            statements.extend((
                "INSERT INTO DimTrade (TradeID,SK_BrokerID,SK_CreateDateID,SK_CreateTimeID,"
                "SK_CloseDateID,SK_CloseTimeID,Status,Type,CashFlag,SK_SecurityID,SK_CompanyID,"
                "Quantity,BidPrice,SK_CustomerID,SK_AccountID,ExecutedBy,TradePrice,Fee,Commission,Tax,BatchID) "
                f"SELECT {trade_id},a.SK_BrokerID,d.SK_DateID,tm.SK_TimeID,NULL,NULL,st.ST_NAME,tt.TT_NAME,"
                f"{int(cash)},s.SK_SecurityID,s.SK_CompanyID,{int(quantity)},{bid},a.SK_CustomerID,"
                f"a.SK_AccountID,{name_sql},{_nullable(price)},{_nullable(fee)},{_nullable(commission)},"
                f"{_nullable(tax)},{batch_id} FROM DimAccount a JOIN DimSecurity s ON s.Symbol={symbol_sql} AND s.IsCurrent=1 "
                f"JOIN DimDate d ON d.DateValue='{day}' JOIN DimTime tm ON tm.TimeValue='{time}' "
                f"JOIN StatusType st ON st.ST_ID={status_sql} JOIN TradeType tt ON tt.TT_ID={type_sql} "
                f"WHERE a.AccountID={int(account)} AND a.IsCurrent=1;",
                "INSERT INTO inc_trade_assertion (ref_ok) SELECT IF(ROW_COUNT()=1,1,0);",
            ))
        else:
            close = ""
            if status in ("CMPT", "CNCL"):
                close = (
                    f",SK_CloseDateID=(SELECT SK_DateID FROM DimDate WHERE DateValue='{day}')"
                    f",SK_CloseTimeID=(SELECT SK_TimeID FROM DimTime WHERE TimeValue='{time}')"
                )
            statements.append(
                f"UPDATE DimTrade SET Status=(SELECT ST_NAME FROM StatusType WHERE ST_ID={status_sql}),"
                f"Type=(SELECT TT_NAME FROM TradeType WHERE TT_ID={type_sql}),CashFlag={int(cash)},"
                f"Quantity={int(quantity)},BidPrice={bid},ExecutedBy={name_sql},"
                f"TradePrice={_nullable(price)},Fee={_nullable(fee)},Commission={_nullable(commission)},"
                f"Tax={_nullable(tax)}{close} WHERE TradeID={trade_id};"
            )
        if price:
            total = Decimal(price) * int(quantity)
            for value, label, text in (
                (commission, "T_COMM", "Invalid trade commission"),
                (fee, "T_CHRG", "Invalid trade fee"),
            ):
                if value and Decimal(value) > total:
                    data = f"T_ID = {trade_id}, {label} = {Decimal(value):.2f}"
                    statements.append(
                        "INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData) "
                        f"VALUES (CURRENT_TIMESTAMP(3),{batch_id},'DimTrade',{sql_text(text)},'Alert',{sql_text(data)});"
                    )
    statements.extend((
        "INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData) "
        f"VALUES (CURRENT_TIMESTAMP(3),{batch_id},'DimTrade','Incremental batch applied','LoadMarker',{sql_text(str(len(rows)))});",
        "COMMIT;",
    ))
    return "\n".join(statements)


def load_incremental_trades(sf, database, batch_id):
    if sf not in SCALE_FACTORS or batch_id not in (2, 3):
        raise ValueError("unsupported scale factor or incremental batch")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    source = directory / f"Batch{batch_id}" / "Trade.txt"
    original = source.stat()
    rows, counts = validate_trade_events(source)
    audit_rows = execute_sql(
        "SELECT Attribute,Value FROM Audit WHERE DataSet='DimTrade' "
        f"AND BatchID={batch_id} AND Attribute IN "
        "('T_Records','T_NEW','T_CanceledTrades','T_InvalidCommision','T_InvalidCharge');",
        database,
    ).splitlines()
    audit = {}
    for line in audit_rows:
        fields = line.split("\t")
        if len(fields) != 2 or not fields[1].isdigit() or fields[0] in audit:
            raise RuntimeError(f"invalid incremental trade audit: {line!r}")
        audit[fields[0]] = int(fields[1])
    expected = {key: counts[key] for key in
                ("T_Records", "T_NEW", "T_CanceledTrades", "T_InvalidCommision", "T_InvalidCharge")}
    if audit != expected:
        raise ValueError(f"incremental trade audit mismatch: {audit!r} != {expected!r}")
    checked = source.stat()
    if (checked.st_size, checked.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"trade source changed during validation: {source}")
    execute_sql(trade_sql(rows, batch_id), database)
    final = source.stat()
    if (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"trade source changed during loading: {source}")
    return counts["T_Records"], counts["T_NEW"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--batch", type=int, choices=(2, 3), required=True)
    parser.add_argument("--database", required=True, help="run database name")
    args = parser.parse_args(argv)
    try:
        records, inserted = load_incremental_trades(args.sf, args.database, args.batch)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Incremental trade load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Batch {args.batch}: applied {records} trade events, including {inserted} new trades.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
