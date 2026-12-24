"""Apply incremental market records using prior warehouse price history."""

import argparse
import sys
from datetime import date

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.load_incremental_customers import _cdc_rows
from scripts.load_market_history import validate_market_fields
from scripts.mysql_runner import execute_sql
from scripts.sql_literals import sql_text


def validate_market_events(path, batch_day):
    rows = _cdc_rows(path, 8)
    keys = set()
    for number, row in enumerate(rows, 1):
        try:
            if row[0] != "I":
                raise ValueError("market changes must be inserts")
            validate_market_fields(row[2:])
            if date.fromisoformat(row[2]) > batch_day:
                raise ValueError("market date is after the batch date")
            key = (row[2], row[3])
            if key in keys:
                raise ValueError(f"duplicate market date and symbol: {key!r}")
            keys.add(key)
        except ValueError as exc:
            raise ValueError(f"{path}: line {number}: {exc}") from exc
    return sorted(rows, key=lambda row: (row[2], int(row[1])))


def market_sql(rows, batch_id):
    if batch_id not in (2, 3):
        raise ValueError(f"unsupported batch: {batch_id}")
    statements = [
        "SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';",
        "CREATE TEMPORARY TABLE inc_market_assertion ("
        "batch_ok TINYINT NOT NULL DEFAULT 1,ref_ok TINYINT NOT NULL DEFAULT 1,"
        "date_ok TINYINT NOT NULL DEFAULT 1,"
        "CONSTRAINT inc_market_batch_state CHECK (batch_ok=1),"
        "CONSTRAINT inc_market_reference CHECK (ref_ok=1),"
        "CONSTRAINT inc_market_date_order CHECK (date_ok=1));",
        "START TRANSACTION;",
        "INSERT INTO inc_market_assertion (batch_ok) SELECT IF(COUNT(*)=0,1,0) "
        f"FROM DImessages WHERE BatchID={batch_id} AND MessageSource='FactMarketHistory' "
        "AND MessageType='LoadMarker' AND MessageText='Incremental batch applied';",
    ]
    for _, _, day, symbol, close, high, low, volume in rows:
        symbol_sql = f"{sql_text(symbol)} COLLATE utf8mb4_unicode_ci"
        statements.extend((
            "INSERT INTO inc_market_assertion (ref_ok) SELECT IF(COUNT(*)=1,1,0) "
            "FROM DimSecurity s JOIN DimCompany c ON c.SK_CompanyID=s.SK_CompanyID "
            f"JOIN DimDate d ON d.DateValue='{day}' WHERE s.Symbol={symbol_sql} AND s.IsCurrent=1;",
            "SELECT s.SK_SecurityID,s.SK_CompanyID,s.Dividend,c.CompanyID,d.SK_DateID "
            "INTO @market_security,@market_company,@market_dividend,@market_company_id,@market_date "
            "FROM DimSecurity s JOIN DimCompany c ON c.SK_CompanyID=s.SK_CompanyID "
            f"JOIN DimDate d ON d.DateValue='{day}' WHERE s.Symbol={symbol_sql} AND s.IsCurrent=1;",
            "INSERT INTO inc_market_assertion (date_ok) SELECT IF(COUNT(*)=0,1,0) "
            "FROM FactMarketHistory f JOIN DimSecurity s ON s.SK_SecurityID=f.SK_SecurityID "
            "JOIN DimDate d ON d.SK_DateID=f.SK_DateID "
            f"WHERE s.Symbol={symbol_sql} AND d.DateValue >= '{day}';",
        ))
        for column, incoming, variable, direction in (
            ("DayHigh", high, "high", "DESC"),
            ("DayLow", low, "low", "ASC"),
        ):
            statements.append(
                f"SELECT p.Price,p.DateKey INTO @market_{variable},@market_{variable}_date FROM ("
                f"SELECT f.{column} AS Price,d.DateValue,d.SK_DateID AS DateKey FROM FactMarketHistory f "
                "JOIN DimSecurity s ON s.SK_SecurityID=f.SK_SecurityID "
                "JOIN DimDate d ON d.SK_DateID=f.SK_DateID "
                f"WHERE s.Symbol={symbol_sql} AND d.DateValue > DATE_SUB('{day}',INTERVAL 1 YEAR) "
                f"AND d.DateValue <= '{day}' UNION ALL SELECT {incoming},DATE('{day}'),@market_date"
                f") p ORDER BY p.Price {direction},p.DateValue ASC LIMIT 1;"
            )
        statements.extend((
            "SET @market_eps=(SELECT SUM(q.EPS) FROM ("
            "SELECT f.FI_BASIC_EPS AS EPS FROM Financial f "
            "JOIN DimCompany c ON c.SK_CompanyID=f.SK_CompanyID "
            "WHERE c.CompanyID=@market_company_id "
            f"AND DATE_ADD(f.FI_QTR_START_DATE,INTERVAL 3 MONTH)<='{day}' "
            "ORDER BY f.FI_QTR_START_DATE DESC LIMIT 4) q);",
            "INSERT INTO FactMarketHistory "
            "(SK_SecurityID,SK_CompanyID,SK_DateID,PERatio,Yield,FiftyTwoWeekHigh,"
            "SK_FiftyTwoWeekHighDate,FiftyTwoWeekLow,SK_FiftyTwoWeekLowDate,ClosePrice,DayHigh,DayLow,Volume,BatchID) "
            f"VALUES (@market_security,@market_company,@market_date,{close}/NULLIF(@market_eps,0),"
            f"@market_dividend/{close}*100,@market_high,@market_high_date,@market_low,@market_low_date,"
            f"{close},{high},{low},{volume},{batch_id});",
            "INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData) "
            f"SELECT CURRENT_TIMESTAMP(3),{batch_id},'FactMarketHistory','No earnings for company','Alert',"
            f"CONCAT('DM_S_SYMB = ',{sql_text(symbol)}) WHERE @market_eps IS NULL;",
            "INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData) "
            f"SELECT CURRENT_TIMESTAMP(3),{batch_id},'FactMarketHistory','Zero earnings per share','Diagnostic',"
            f"CONCAT('DM_S_SYMB = ',{sql_text(symbol)}) WHERE @market_eps=0;",
        ))
    statements.extend((
        "INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData) "
        f"VALUES (CURRENT_TIMESTAMP(3),{batch_id},'FactMarketHistory','Incremental batch applied','LoadMarker',{sql_text(str(len(rows)))});",
        "COMMIT;",
    ))
    return "\n".join(statements)


def load_incremental_market(sf, database, batch_id):
    if sf not in SCALE_FACTORS or batch_id not in (2, 3):
        raise ValueError("unsupported scale factor or incremental batch")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    batch = directory / f"Batch{batch_id}"
    batch_day = date.fromisoformat((batch / "BatchDate.txt").read_text(encoding="utf-8").strip())
    source = batch / "DailyMarket.txt"
    original = source.stat()
    rows = validate_market_events(source, batch_day)
    output = execute_sql(
        "SELECT BatchID,Value FROM Audit WHERE DataSet='FactMarketHistory' "
        f"AND BatchID BETWEEN 1 AND {batch_id} AND Attribute='DM_RECORDS';", database,
    )
    audit = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 2 or not all(value.isdigit() for value in fields) or int(fields[0]) in audit:
            raise RuntimeError(f"invalid incremental market audit: {line!r}")
        audit[int(fields[0])] = int(fields[1])
    if set(audit) != set(range(1, batch_id + 1)) or audit[batch_id] != len(rows):
        raise ValueError(f"incremental market audit mismatch: {audit!r}, source count {len(rows)}")
    output = execute_sql(
        "SELECT BatchID,COUNT(*) FROM FactMarketHistory GROUP BY BatchID;", database,
    )
    prior = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 2 or not all(value.isdigit() for value in fields):
            raise RuntimeError(f"invalid prior market count: {line!r}")
        prior[int(fields[0])] = int(fields[1])
    if any(prior.get(batch, 0) != audit[batch] for batch in range(1, batch_id)) or any(
        batch >= batch_id for batch in prior
    ):
        raise ValueError(f"prior market batches do not match audit counts or batch already loaded: {prior!r}")
    financial = execute_sql(
        "SELECT (SELECT COUNT(*) FROM Financial),COUNT(*),COUNT(Value),COALESCE(SUM(Value),0) "
        "FROM Audit WHERE DataSet='Financial' AND BatchID=1 AND Attribute='FW_FIN';", database,
    ).strip().split("\t")
    if len(financial) != 4 or not all(value.isdigit() for value in financial):
        raise RuntimeError(f"invalid financial prerequisites: {financial!r}")
    loaded, audit_rows, valued_rows, expected = map(int, financial)
    if audit_rows == 0 or audit_rows != valued_rows or loaded != expected:
        raise ValueError(f"financial prerequisite mismatch: loaded {loaded}, expected {expected}")
    checked = source.stat()
    if (checked.st_size, checked.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"market source changed during validation: {source}")
    execute_sql(market_sql(rows, batch_id), database)
    final = source.stat()
    if (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
        raise RuntimeError(f"market source changed during loading: {source}")
    return len(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--batch", type=int, choices=(2, 3), required=True)
    parser.add_argument("--database", required=True, help="run database name")
    args = parser.parse_args(argv)
    try:
        count = load_incremental_market(args.sf, args.database, args.batch)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Incremental market load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Batch {args.batch}: loaded {count} market records.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
