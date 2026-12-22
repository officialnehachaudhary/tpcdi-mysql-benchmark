"""Load historical daily market facts with calendar-year price extremes."""

import argparse
import csv
import sqlite3
import sys
import tempfile
from collections import deque
from contextlib import closing
from datetime import date
from pathlib import Path

from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.mysql_runner import execute_sql, execute_sql_with_file
from scripts.source_values import parse_number


def _prior_year(day):
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def validate_market_fields(fields):
    if len(fields) != 6:
        raise ValueError(f"expected 6 fields, found {len(fields)}")
    day_text, symbol, close, high, low, volume = fields
    day = date.fromisoformat(day_text)
    if day.isoformat() != day_text or not symbol or len(symbol) > 15:
        raise ValueError("invalid market date or symbol")
    close_value = parse_number(close, 8, 2)
    high_value = parse_number(high, 8, 2)
    low_value = parse_number(low, 8, 2)
    volume_value = parse_number(volume, 12, 0)
    if min(close_value, high_value, low_value) <= 0 or volume_value < 0:
        raise ValueError("market prices must be positive and volume nonnegative")
    return high_value, low_value, volume_value


def prepare_market(path, database_path, output_path):
    """Validate, sort and annotate market rows with rolling price extremes."""
    records = 0
    try:
        with closing(sqlite3.connect(database_path)) as connection, connection:
            connection.execute(
                "CREATE TABLE market (symbol TEXT, day TEXT, close TEXT, high INTEGER, "
                "low INTEGER, volume INTEGER, PRIMARY KEY(symbol,day)) WITHOUT ROWID"
            )
            with Path(path).open(encoding="utf-8", newline="") as stream:
                reader = csv.reader(stream, delimiter="|", quoting=csv.QUOTE_NONE, strict=True)
                for fields in reader:
                    try:
                        high_value, low_value, volume_value = validate_market_fields(fields)
                        day_text, symbol, close, high, low, volume = fields
                        connection.execute(
                            "INSERT INTO market VALUES (?,?,?,?,?,?)",
                            (symbol, day_text, close, int(high_value * 100),
                             int(low_value * 100), int(volume_value)),
                        )
                        records += 1
                    except (ValueError, sqlite3.IntegrityError) as exc:
                        raise ValueError(f"line {reader.line_num}: {exc}") from exc
            if not records:
                raise ValueError("market input is empty")
            with Path(output_path).open("w", encoding="utf-8", newline="") as output:
                writer = csv.writer(output, delimiter="|", quoting=csv.QUOTE_NONE, lineterminator="\n")
                previous_symbol = None
                highs, lows = deque(), deque()
                for symbol, day_text, close, high, low, volume in connection.execute(
                    "SELECT symbol,day,close,high,low,volume FROM market ORDER BY symbol,day"
                ):
                    if symbol != previous_symbol:
                        highs.clear()
                        lows.clear()
                        previous_symbol = symbol
                    boundary = _prior_year(date.fromisoformat(day_text)).isoformat()
                    while highs and highs[0][0] <= boundary:
                        highs.popleft()
                    while lows and lows[0][0] <= boundary:
                        lows.popleft()
                    while highs and highs[-1][1] < high:
                        highs.pop()
                    while lows and lows[-1][1] > low:
                        lows.pop()
                    highs.append((day_text, high))
                    lows.append((day_text, low))
                    writer.writerow((
                        day_text, symbol, close, f"{high // 100}.{high % 100:02d}",
                        f"{low // 100}.{low % 100:02d}", volume,
                        f"{highs[0][1] // 100}.{highs[0][1] % 100:02d}", highs[0][0],
                        f"{lows[0][1] // 100}.{lows[0][1] % 100:02d}", lows[0][0],
                    ))
    except (OSError, UnicodeError, csv.Error, sqlite3.Error, ValueError) as exc:
        raise ValueError(f"invalid market input {path}: {exc}") from exc
    return records


def _market_sql(records):
    return r"""
SET SESSION sql_mode = 'STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION';
CREATE TEMPORARY TABLE market_assertion (
    input_ok TINYINT NOT NULL DEFAULT 1, source_ok TINYINT NOT NULL DEFAULT 1,
    financial_ok TINYINT NOT NULL DEFAULT 1, resolution_ok TINYINT NOT NULL DEFAULT 1,
    target_ok TINYINT NOT NULL DEFAULT 1,
    CONSTRAINT market_input_warning CHECK (input_ok=1),
    CONSTRAINT market_source_count CHECK (source_ok=1),
    CONSTRAINT market_financial_uniqueness CHECK (financial_ok=1),
    CONSTRAINT market_key_resolution CHECK (resolution_ok=1),
    CONSTRAINT market_target_count CHECK (target_ok=1)
);
CREATE TEMPORARY TABLE staged_market (
    DayValue DATE NOT NULL,Symbol VARCHAR(15) NOT NULL,ClosePrice DECIMAL(8,2) NOT NULL,
    DayHigh DECIMAL(8,2) NOT NULL,DayLow DECIMAL(8,2) NOT NULL,Volume DECIMAL(12,0) NOT NULL,
    YearHigh DECIMAL(8,2) NOT NULL,HighDate DATE NOT NULL,
    YearLow DECIMAL(8,2) NOT NULL,LowDate DATE NOT NULL,
    PRIMARY KEY (Symbol,DayValue)
);
LOAD DATA LOCAL INFILE '/dev/stdin' INTO TABLE staged_market
CHARACTER SET utf8mb4 FIELDS TERMINATED BY '|' ESCAPED BY '' LINES TERMINATED BY '\n'
(@day,@symbol,@close,@high,@low,@volume,@year_high,@high_date,@year_low,@low_date)
SET DayValue=@day,Symbol=@symbol,ClosePrice=@close,DayHigh=@high,DayLow=@low,Volume=@volume,
    YearHigh=@year_high,HighDate=@high_date,YearLow=@year_low,
    LowDate=TRIM(TRAILING '\r' FROM @low_date);
INSERT INTO market_assertion (input_ok) SELECT IF(@@warning_count=0,1,0);
INSERT INTO market_assertion (source_ok) SELECT IF(COUNT(*)=%d,1,0) FROM staged_market;
CREATE TEMPORARY TABLE financial_quarters AS
SELECT c.CompanyID,f.FI_QTR_START_DATE,f.FI_BASIC_EPS
FROM Financial f JOIN DimCompany c ON c.SK_CompanyID=f.SK_CompanyID;
INSERT INTO market_assertion (financial_ok)
SELECT IF(COUNT(*)=COUNT(DISTINCT CompanyID,FI_QTR_START_DATE)
          AND COUNT(*)=(SELECT COUNT(*) FROM Financial),1,0) FROM financial_quarters;
CREATE TEMPORARY TABLE eps_ranges AS
SELECT CompanyID, DATE_ADD(FI_QTR_START_DATE,INTERVAL 3 MONTH) AS ValidFrom,
       LEAD(DATE_ADD(FI_QTR_START_DATE,INTERVAL 3 MONTH))
           OVER (PARTITION BY CompanyID ORDER BY FI_QTR_START_DATE) AS ValidTo,
       SUM(FI_BASIC_EPS) OVER (PARTITION BY CompanyID ORDER BY FI_QTR_START_DATE
                               ROWS BETWEEN 3 PRECEDING AND CURRENT ROW) AS SumEPS
FROM financial_quarters;
ALTER TABLE eps_ranges ADD KEY idx_eps_range (CompanyID,ValidFrom,ValidTo);
CREATE TEMPORARY TABLE resolved_market AS
SELECT m.*,s.SK_SecurityID,s.SK_CompanyID,s.Dividend,d.SK_DateID,
       hd.SK_DateID AS HighDateID,ld.SK_DateID AS LowDateID,e.SumEPS
FROM staged_market m
JOIN DimSecurity s ON s.Symbol=m.Symbol AND s.EffectiveDate <= m.DayValue AND m.DayValue < s.EndDate
JOIN DimCompany c ON c.SK_CompanyID=s.SK_CompanyID
JOIN DimDate d ON d.DateValue=m.DayValue
JOIN DimDate hd ON hd.DateValue=m.HighDate
JOIN DimDate ld ON ld.DateValue=m.LowDate
LEFT JOIN eps_ranges e ON e.CompanyID=c.CompanyID AND e.ValidFrom <= m.DayValue
                       AND (e.ValidTo IS NULL OR m.DayValue < e.ValidTo);
INSERT INTO market_assertion (resolution_ok)
SELECT IF(COUNT(*)=%d AND COUNT(DISTINCT Symbol,DayValue)=%d,1,0) FROM resolved_market;
SELECT COALESCE(SUM(SumEPS IS NULL),0),COALESCE(SUM(SumEPS=0),0)
INTO @missing_earnings,@zero_earnings FROM resolved_market;
START TRANSACTION;
INSERT INTO FactMarketHistory
(SK_SecurityID,SK_CompanyID,SK_DateID,PERatio,Yield,FiftyTwoWeekHigh,
 SK_FiftyTwoWeekHighDate,FiftyTwoWeekLow,SK_FiftyTwoWeekLowDate,ClosePrice,DayHigh,DayLow,Volume,BatchID)
SELECT SK_SecurityID,SK_CompanyID,SK_DateID,ClosePrice / NULLIF(SumEPS,0),
       Dividend / ClosePrice * 100,YearHigh,HighDateID,YearLow,LowDateID,
       ClosePrice,DayHigh,DayLow,Volume,1 FROM resolved_market;
INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData)
SELECT CURRENT_TIMESTAMP(3),1,'FactMarketHistory','No earnings for company','Alert',
       CONCAT('DM_S_SYMB = ',Symbol) FROM resolved_market WHERE SumEPS IS NULL;
INSERT INTO DImessages (MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData)
SELECT CURRENT_TIMESTAMP(3),1,'FactMarketHistory','Zero earnings per share','Diagnostic',
       CONCAT('DM_S_SYMB = ',Symbol) FROM resolved_market WHERE SumEPS=0;
INSERT INTO market_assertion (target_ok) SELECT IF(COUNT(*)=%d,1,0) FROM FactMarketHistory;
COMMIT;
SELECT COUNT(*),@missing_earnings,@zero_earnings FROM FactMarketHistory;
""" % (records, records, records, records)


def load_market_history(sf, database):
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    validate_dataset(directory, sf)
    path = directory / "Batch1" / "DailyMarket.txt"
    original = path.stat()
    with tempfile.TemporaryDirectory(prefix="tpcdi-market-") as temporary:
        root = Path(temporary)
        staged = root / "market.txt"
        output = execute_sql(
            "SELECT (SELECT COUNT(*) FROM FactMarketHistory),Value FROM Audit "
            "WHERE DataSet='FactMarketHistory' AND BatchID=1 AND Attribute='DM_RECORDS';",
            database,
        ).splitlines()
        if len(output) != 1 or len(output[0].split("\t")) != 2 or not all(
            item.isdigit() for item in output[0].split("\t")
        ):
            raise RuntimeError(f"missing or invalid market audit input in {database}: {output!r}")
        existing, audit_count = map(int, output[0].split("\t"))
        if existing:
            raise ValueError(f"FactMarketHistory in {database} is not empty (count: {existing})")
        financial = execute_sql(
            "SELECT (SELECT COUNT(*) FROM Financial),COUNT(*),COUNT(Value),COALESCE(SUM(Value),0) "
            "FROM Audit WHERE DataSet='Financial' AND BatchID=1 AND Attribute='FW_FIN';",
            database,
        ).strip().split("\t")
        if len(financial) != 4 or not all(value.isdigit() for value in financial):
            raise RuntimeError(f"invalid financial prerequisites in {database}: {financial!r}")
        loaded, audit_rows, valued_rows, expected = map(int, financial)
        if audit_rows == 0 or audit_rows != valued_rows or loaded != expected:
            raise ValueError(
                f"Financial prerequisite in {database} has {loaded} rows; "
                f"the generated audit requires {expected} across {audit_rows} files"
            )
        records = prepare_market(path, root / "sort.sqlite", staged)
        if audit_count != records:
            raise ValueError(f"market audit count {audit_count} does not match source count {records}")
        checked = path.stat()
        if (checked.st_size, checked.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
            raise RuntimeError(f"market source changed during validation: {path}")
        result = execute_sql_with_file(_market_sql(records), staged, database).strip().split("\t")
        if len(result) != 3 or not all(value.isdigit() for value in result) or int(result[0]) != records:
            raise RuntimeError(f"invalid FactMarketHistory result in {database}: {result!r}")
        final = path.stat()
        if (final.st_size, final.st_mtime_ns) != (original.st_size, original.st_mtime_ns):
            raise RuntimeError(f"market source changed during loading: {path}")
    return tuple(map(int, result))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, default=3)
    parser.add_argument("--database", required=True, help="fresh run database name")
    args = parser.parse_args(argv)
    try:
        records, missing, zero = load_market_history(args.sf, args.database)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Market-history load failed: {exc}", file=sys.stderr)
        return 1
    print(f"Loaded {records} market records; {missing} missing-earnings alerts, {zero} zero-EPS diagnostics; official audit not run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
