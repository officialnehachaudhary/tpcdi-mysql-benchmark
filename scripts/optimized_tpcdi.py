"""High-performance native MySQL TPC-DI ETL pipeline (SF 3, 6, 12, 24).

Key optimizations over ref_repo/TPC-DI-main:
1. Single persistent MySQL connection + 100% LOAD DATA LOCAL INFILE via TSV staging
   (zero pandas.to_sql(), zero iterrows(), zero per-row SELECT/UPDATE/commit loops).
2. Single-pass FINWIRE parsing with in-memory bisect temporal lookups (no per-quarter SQL).
3. C-speed lxml.etree.iterparse streaming for CustomerMgmt.xml.
4. Single-pass O(1)-amortized monotonic deques for DailyMarket 52-week high/low
   (exploiting verified date ordering across SF 3, 6, 12, 24; sorts automatically if needed).
5. Batched indexes and foreign-key creation (one ALTER TABLE per table instead of 28
   separate ALGORITHM=COPY rebuilds in ref_repo/scripts/fk.sql) plus DImessages indexes.
6. Set-based incremental loads (batch temp-table JOIN UPDATEs instead of per-row loops).
"""

from __future__ import annotations

import argparse
import bisect
import csv
import re
import sys
import tempfile
import time
from collections import Counter, defaultdict, deque
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from itertools import groupby
from pathlib import Path

from lxml import etree

from scripts.benchmark_env import MySQLConfig, connect_mysql
from scripts.finwire import finwire_files, finwire_records, fixed_fields, parse_fixed_date
from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.load_companies import CMP_WIDTHS, VALID_RATINGS
from scripts.load_financials import FIN_WIDTHS, NUMERIC_TYPES
from scripts.load_incremental_customers import _account_state, _cdc_rows, _customer_state
from scripts.load_securities import SEC_WIDTHS
from scripts.prospects import FIELDS as PROSPECT_FIELDS, match_key, read_prospects
from scripts.source_values import parse_number, parse_timestamp


DATA_ROOT = ROOT / "data" / "tpcdi"
SQL_DIR = ROOT / "sql"
REF_FK_SQL = ROOT / "ref_repo" / "TPC-DI-main" / "scripts" / "fk.sql"
END_OF_TIME = date(9999, 12, 31)
END_OF_TIME_STR = "9999-12-31"
END_OF_TIME_ORD = END_OF_TIME.toordinal()
ACTION_TAG = "{http://www.tpc.org/tpc-di}Action"
ACTION_TYPES = frozenset(("NEW", "ADDACCT", "UPDACCT", "UPDCUST", "CLOSEACCT", "INACT"))
CUSTOMER_FIELDS = (
    "TaxID", "LastName", "FirstName", "MiddleInitial", "Gender", "Tier", "DOB",
    "AddressLine1", "AddressLine2", "PostalCode", "City", "StateProv", "Country",
    "Phone1", "Phone2", "Phone3", "Email1", "Email2", "NationalTaxRateDesc",
    "NationalTaxRate", "LocalTaxRateDesc", "LocalTaxRate", "AgencyID",
    "CreditRating", "NetWorth", "MarketingNameplate",
)
REQUIRED_CUSTOMER = (
    "TaxID", "LastName", "FirstName", "DOB", "AddressLine1", "PostalCode", "City", "StateProv"
)
CHILD_FIELDS = {
    "Name": {"C_L_NAME": "LastName", "C_F_NAME": "FirstName", "C_M_NAME": "MiddleInitial"},
    "Address": {
        "C_ADLINE1": "AddressLine1", "C_ADLINE2": "AddressLine2",
        "C_ZIPCODE": "PostalCode", "C_CITY": "City",
        "C_STATE_PROV": "StateProv", "C_CTRY": "Country",
    },
    "ContactInfo": {"C_PRIM_EMAIL": "Email1", "C_ALT_EMAIL": "Email2"},
}
PROSPECT_COLUMNS = (
    "AgencyID", "SK_RecordDateID", "SK_UpdateDateID", "BatchID", "IsCustomer",
    "LastName", "FirstName", "MiddleInitial", "Gender", "AddressLine1",
    "AddressLine2", "PostalCode", "City", "State", "Country", "Phone",
    "Income", "NumberCars", "NumberChildren", "MaritalStatus", "Age",
    "CreditRating", "OwnOrRentFlag", "Employer", "NumberCreditCards",
    "NetWorth", "MarketingNameplate",
)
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
TRADE_COLUMNS = (
    "TradeID", "SK_BrokerID", "SK_CreateDateID", "SK_CreateTimeID",
    "SK_CloseDateID", "SK_CloseTimeID", "Status", "Type", "CashFlag",
    "SK_SecurityID", "SK_CompanyID", "Quantity", "BidPrice", "SK_CustomerID",
    "SK_AccountID", "ExecutedBy", "TradePrice", "Fee", "Commission", "Tax",
    "BatchID",
)
TWO_DP = Decimal("0.01")


def _esc(value) -> str:
    if value is None:
        return r"\N"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, date):
        return value.isoformat()
    s = str(value)
    if "\\" in s:
        s = s.replace("\\", "\\\\")
    if "\t" in s:
        s = s.replace("\t", "\\t")
    if "\n" in s:
        s = s.replace("\n", "\\n")
    if "\r" in s:
        s = s.replace("\r", "\\r")
    return s


def _write_tsv(path: Path, rows) -> int:
    count = 0
    with path.open("w", encoding="utf-8", newline="") as f:
        for row in rows:
            f.write("\t".join(_esc(v) for v in row) + "\n")
            count += 1
    return count


def _load_tsv(
    cur,
    table: str,
    columns: tuple[str, ...],
    path: Path,
    bit_columns: tuple[str, ...] = (),
) -> None:
    if not path.exists() or path.stat().st_size == 0:
        return
    sql_path = str(path).replace("\\", "\\\\").replace("'", "\\'")
    bit_set = set(bit_columns)
    col_list = ", ".join(f"@b_{c}" if c in bit_set else f"`{c}`" for c in columns)
    set_clause = ""
    if bit_set:
        assignments = ", ".join(f"`{c}` = CAST(@b_{c} AS UNSIGNED)" for c in columns if c in bit_set)
        set_clause = f" SET {assignments}"
    cur.execute(
        f"LOAD DATA LOCAL INFILE '{sql_path}' INTO TABLE `{table}` "
        f"CHARACTER SET utf8mb4 FIELDS TERMINATED BY '\\t' ESCAPED BY '\\\\' "
        f"LINES TERMINATED BY '\\n' ({col_list}){set_clause}"
    )


def _exec_sql_script(cur, sql_text: str) -> None:
    for stmt in sql_text.split(";"):
        stmt = stmt.strip()
        if stmt:
            cur.execute(stmt)


def _parse_cents(text: str) -> int:
    """Fast exact conversion of positive/negative decimal string with up to 2 fractional digits."""
    if len(text) >= 4 and text[-3] == "." and text[0] != "-" and text[0] != "+":
        return int(text[:-3]) * 100 + int(text[-2:])
    neg = text[0] == "-"
    s = text[1:] if neg or text[0] == "+" else text
    dot = s.find(".")
    if dot == -1:
        val = int(s) * 100
    else:
        frac = s[dot + 1:]
        if len(frac) == 2:
            val = int(s[:dot]) * 100 + int(frac)
        elif len(frac) == 1:
            val = int(s[:dot]) * 100 + int(frac) * 10
        elif len(frac) == 0:
            val = int(s[:dot]) * 100
        else:
            val = int(Decimal(s) * 100)
    return -val if neg else val


def _decimal_to_cents_exact(text: str) -> int:
    """Convert a decimal string with <=2 fractional digits to exact integer cents."""
    return int((Decimal(text) * 100).to_integral_exact())


def _div_round_half_up(num: int, denom: int) -> int:
    """Exact integer division rounded half away from zero (matches Decimal ROUND_HALF_UP)."""
    neg = (num < 0) ^ (denom < 0)
    n = -num if num < 0 else num
    d = -denom if denom < 0 else denom
    q, r = divmod(n, d)
    if r * 2 >= d:
        q += 1
    return -q if neg else q


def _fmt_cents(cents: int) -> str:
    if cents < 0:
        c = -cents
        return f"-{c // 100}.{c % 100:02d}"
    return f"{cents // 100}.{cents % 100:02d}"


def _prior_year(day: date) -> date:
    try:
        return day.replace(year=day.year - 1)
    except ValueError:
        return day.replace(year=day.year - 1, day=28)


def _hundred_year_cutoff(batch_date: date) -> date:
    try:
        return batch_date.replace(year=batch_date.year - 100)
    except ValueError:
        return batch_date.replace(year=batch_date.year - 100, day=28)


def _add_months_3(day: date) -> date:
    month = day.month + 3
    year = day.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    # Match MySQL DATE_ADD(..., INTERVAL 3 MONTH) end-of-month clamping.
    for d in (day.day, 30, 29, 28):
        try:
            return date(year, month, d)
        except ValueError:
            continue
    return date(year, month, 28)


def _bisect_lookup(history_entry, day_ord: int):
    starts, rows = history_entry
    idx = bisect.bisect_right(starts, day_ord) - 1
    if idx < 0:
        return None
    row = rows[idx]
    if day_ord < row[0]:  # end_ord
        return row
    return None


def _build_interval_map(records_by_key: dict) -> dict:
    """Convert key -> [(start_ord, end_ord, ...)] into (starts_list, [(end_ord, ...)])."""
    out = {}
    for key, entries in records_by_key.items():
        entries.sort(key=lambda r: r[0])
        out[key] = ([e[0] for e in entries], [e[1:] for e in entries])
    return out


def _apply_batched_fks_and_indexes(cur) -> None:
    """Create lookup indexes + all ref_repo FK constraints with one ALTER TABLE per table."""
    cur.execute("SET FOREIGN_KEY_CHECKS = 0")
    try:
        # Indexes that accelerate validation queries and tpcdi_audit.sql joins.
        cur.execute(
            "ALTER TABLE DImessages "
            "ADD INDEX idx_batchid (BatchID), "
            "ADD INDEX idx_messagesource (MessageSource(30)), "
            "ADD INDEX idx_messagetype (MessageType(12))"
        )
        cur.execute(
            "ALTER TABLE Audit "
            "ADD INDEX idx_audit_lookup (DataSet, BatchID, Attribute, Date)"
        )
        # Parse ref_repo/scripts/fk.sql (skipping commented lines) and group per table.
        fk_raw = REF_FK_SQL.read_text(encoding="utf-8")
        fk_clean = "\n".join(
            line for line in fk_raw.splitlines() if not line.lstrip().startswith("--")
        )
        by_table: dict[str, list[str]] = defaultdict(list)
        pattern = re.compile(
            r"ALTER\s+TABLE\s+`?(\w+)`?\s+(ADD\s+CONSTRAINT\s+.+?)(?=;|\Z)",
            re.IGNORECASE | re.DOTALL,
        )
        for match in pattern.finditer(fk_clean):
            table = match.group(1)
            clause = " ".join(match.group(2).split())
            by_table[table].append(clause)
        for table, clauses in by_table.items():
            cur.execute(f"ALTER TABLE `{table}` " + ", ".join(clauses))
    finally:
        cur.execute("SET FOREIGN_KEY_CHECKS = 1")


def _load_audit_csvs(cur, dataset_dir: Path, tmp_dir: Path) -> int:
    audit_files = [
        dataset_dir / "Generator_audit.csv",
        dataset_dir / "Batch1_audit.csv",
        dataset_dir / "Batch2_audit.csv",
        dataset_dir / "Batch3_audit.csv",
    ]
    for b in (1, 2, 3):
        audit_files.extend(sorted((dataset_dir / f"Batch{b}").glob("*_audit.csv")))
    rows = []
    for path in audit_files:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            next(reader, None)  # header
            for fields in reader:
                if not fields:
                    continue
                if len(fields) != 6:
                    raise ValueError(f"{path}: expected 6 audit columns, got {len(fields)}")
                ds, bid, dt, attr, val, dval = (c.strip() for c in fields)
                rows.append((ds, bid or None, dt or None, attr, val or None, dval or None))
    tsv = tmp_dir / "audit.tsv"
    n = _write_tsv(tsv, rows)
    _load_tsv(cur, "Audit", ("DataSet", "BatchID", "Date", "Attribute", "Value", "DValue"), tsv)
    return n


def _load_references(cur, b1_dir: Path, tmp_dir: Path) -> dict:
    def parse_bool(s: str) -> int:
        low = s.strip().lower()
        if low in ("true", "1"):
            return 1
        if low in ("false", "0"):
            return 0
        raise ValueError(f"invalid boolean: {s!r}")

    date_sk: dict[str, int] = {}
    date_ord_sk: dict[int, int] = {}
    date_rows = []
    earliest_date: date | None = None
    with (b1_dir / "Date.txt").open(encoding="utf-8", newline="") as f:
        for line in f:
            cols = line.rstrip("\r\n").split("|")
            sk = int(cols[0])
            d_str = cols[1]
            d_obj = date.fromisoformat(d_str)
            if earliest_date is None or d_obj < earliest_date:
                earliest_date = d_obj
            date_sk[d_str] = sk
            date_ord_sk[d_obj.toordinal()] = sk
            cols[17] = str(parse_bool(cols[17]))
            date_rows.append(cols)
    tsv = tmp_dir / "dim_date.tsv"
    _write_tsv(tsv, date_rows)
    _load_tsv(
        cur, "DimDate",
        (
            "SK_DateID", "DateValue", "DateDesc", "CalendarYearID", "CalendarYearDesc",
            "CalendarQtrID", "CalendarQtrDesc", "CalendarMonthID", "CalendarMonthDesc",
            "CalendarWeekID", "CalendarWeekDesc", "DayOfWeekNum", "DayOfWeekDesc",
            "FiscalYearID", "FiscalYearDesc", "FiscalQtrID", "FiscalQtrDesc", "HolidayFlag",
        ),
        tsv, bit_columns=("HolidayFlag",),
    )

    time_sk: dict[str, int] = {}
    time_rows = []
    with (b1_dir / "Time.txt").open(encoding="utf-8", newline="") as f:
        for line in f:
            cols = line.rstrip("\r\n").split("|")
            sk_t = int(cols[0])
            t_val = cols[1]
            time_sk[t_val] = sk_t
            if len(t_val) >= 8:
                time_sk.setdefault(t_val[:8], sk_t)
            cols[8] = str(parse_bool(cols[8]))
            cols[9] = str(parse_bool(cols[9]))
            time_rows.append(cols)
    tsv = tmp_dir / "dim_time.tsv"
    _write_tsv(tsv, time_rows)
    _load_tsv(
        cur, "DimTime",
        (
            "SK_TimeID", "TimeValue", "HourID", "HourDesc", "MinuteID",
            "MinuteDesc", "SecondID", "SecondDesc", "MarketHoursFlag", "OfficeHoursFlag",
        ),
        tsv, bit_columns=("MarketHoursFlag", "OfficeHoursFlag"),
    )

    industry_map: dict[str, str] = {}
    ind_rows = []
    with (b1_dir / "Industry.txt").open(encoding="utf-8", newline="") as f:
        for line in f:
            cols = line.rstrip("\r\n").split("|")
            industry_map[cols[0]] = cols[1]
            ind_rows.append(cols)
    tsv = tmp_dir / "industry.tsv"
    _write_tsv(tsv, ind_rows)
    _load_tsv(cur, "Industry", ("IN_ID", "IN_NAME", "IN_SC_ID"), tsv)

    status_map: dict[str, str] = {}
    st_rows = []
    with (b1_dir / "StatusType.txt").open(encoding="utf-8", newline="") as f:
        for line in f:
            cols = line.rstrip("\r\n").split("|")
            status_map[cols[0]] = cols[1]
            st_rows.append(cols)
    tsv = tmp_dir / "status_type.tsv"
    _write_tsv(tsv, st_rows)
    _load_tsv(cur, "StatusType", ("ST_ID", "ST_NAME"), tsv)

    tax_map: dict[str, tuple[str, str]] = {}
    tax_rows = []
    with (b1_dir / "TaxRate.txt").open(encoding="utf-8", newline="") as f:
        for line in f:
            cols = line.rstrip("\r\n").split("|")
            tax_map[cols[0]] = (cols[1], cols[2])
            tax_rows.append(cols)
    tsv = tmp_dir / "tax_rate.tsv"
    _write_tsv(tsv, tax_rows)
    _load_tsv(cur, "TaxRate", ("TX_ID", "TX_NAME", "TX_RATE"), tsv)

    trade_type_map: dict[str, str] = {}
    tt_rows = []
    with (b1_dir / "TradeType.txt").open(encoding="utf-8", newline="") as f:
        for line in f:
            cols = line.rstrip("\r\n").split("|")
            trade_type_map[cols[0]] = cols[1]
            tt_rows.append(cols)
    tsv = tmp_dir / "trade_type.tsv"
    _write_tsv(tsv, tt_rows)
    _load_tsv(cur, "TradeType", ("TT_ID", "TT_NAME", "TT_IS_SELL", "TT_IS_MRKT"), tsv)

    assert earliest_date is not None
    return {
        "date_sk": date_sk,
        "date_ord_sk": date_ord_sk,
        "time_sk": time_sk,
        "industry_map": industry_map,
        "status_map": status_map,
        "tax_map": tax_map,
        "trade_type_map": trade_type_map,
        "earliest_date": earliest_date,
    }


def _load_brokers(cur, b1_dir: Path, earliest_date: date, tmp_dir: Path) -> dict[int, int]:
    brokers = []
    with (b1_dir / "HR.csv").open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        for fields in reader:
            if fields[5] != "314":
                continue
            brokers.append((
                int(fields[0]),
                int(fields[1]) if fields[1] else None,
                fields[3],  # FirstName
                fields[2],  # LastName
                fields[4] or None,  # MiddleInitial
                fields[6] or None,  # Branch
                fields[7] or None,  # Office
                fields[8] or None,  # Phone
            ))
    brokers.sort(key=lambda r: r[0])
    broker_sk: dict[int, int] = {}
    eff = earliest_date.isoformat()
    rows = []
    for sk, b in enumerate(brokers, 1):
        broker_sk[b[0]] = sk
        rows.append((sk, b[0], b[1], b[2], b[3], b[4], b[5], b[6], b[7], 1, 1, eff, END_OF_TIME_STR))
    tsv = tmp_dir / "dim_broker.tsv"
    _write_tsv(tsv, rows)
    _load_tsv(
        cur, "DimBroker",
        (
            "SK_BrokerID", "BrokerID", "ManagerID", "FirstName", "LastName",
            "MiddleInitial", "Branch", "Office", "Phone", "IsCurrent",
            "BatchID", "EffectiveDate", "EndDate",
        ),
        tsv, bit_columns=("IsCurrent",),
    )
    return broker_sk


def _load_finwire_single_pass(
    cur, b1_dir: Path, refs: dict, tmp_dir: Path, alerts: list[tuple]
) -> dict:
    """Single pass over all FINWIRE* files loading DimCompany, Financial, and DimSecurity."""
    paths = finwire_files(b1_dir)
    cmp_records = []
    sec_records = []
    fin_records = []
    sec_prefix = 18 + sum(SEC_WIDTHS)
    fin_prefix = 18 + sum(FIN_WIDTHS)
    cmp_len = 18 + sum(CMP_WIDTHS)
    for path, line_number, stamp, kind, line in finwire_records(paths):
        if kind == "CMP":
            if len(line) != cmp_len:
                raise ValueError(f"{path}:{line_number}: invalid CMP length {len(line)}")
            cmp_records.append((stamp, tuple(fixed_fields(line, CMP_WIDTHS))))
        elif kind == "SEC":
            if len(line) not in (sec_prefix + 10, sec_prefix + 60):
                raise ValueError(f"{path}:{line_number}: invalid SEC length {len(line)}")
            fields = fixed_fields(line, SEC_WIDTHS)
            ref = line[sec_prefix:].rstrip(" ")
            sec_records.append((stamp, tuple(fields), ref))
        elif kind == "FIN":
            if len(line) not in (fin_prefix + 10, fin_prefix + 60):
                raise ValueError(f"{path}:{line_number}: invalid FIN length {len(line)}")
            fields = fixed_fields(line, FIN_WIDTHS)
            ref = line[fin_prefix:].rstrip(" ")
            fin_records.append((stamp.date(), tuple(fields), ref))

    status_map = refs["status_map"]
    industry_map = refs["industry_map"]

    # 1. DimCompany SCD2
    cmp_records.sort(key=lambda r: (r[1][1], r[0]))
    company_rows = []
    comp_cik_raw: dict[int, list] = defaultdict(list)
    comp_name_raw: dict[str, list] = defaultdict(list)
    natural_by_sk: dict[int, int] = {}
    sk_comp = 0
    for cik_str, grp in groupby(cmp_records, key=lambda r: r[1][1]):
        cik = int(cik_str)
        previous = None
        versions = []
        for day, daily in groupby(grp, key=lambda r: r[0].date()):
            last = list(daily)[-1][1]
            if last != previous:
                versions.append((day, last))
                previous = last
        for idx, (day, values) in enumerate(versions):
            sk_comp += 1
            end_d = versions[idx + 1][0] if idx + 1 < len(versions) else END_OF_TIME
            is_cur = 1 if end_d == END_OF_TIME else 0
            (name, _, status, industry, rating, founding, addr1, addr2, postal,
             city, state, country, ceo, description) = values
            if rating in VALID_RATINGS:
                sp_rating = rating
                low_grade = 0 if rating.startswith(("A", "BBB")) else 1
            else:
                sp_rating = None
                low_grade = None
                alerts.append((
                    "DimCompany", "Invalid SPRating", "Alert",
                    f"CO_ID = {cik}, CO_SP_RATE = {rating}",
                ))
            founding_str = parse_fixed_date(founding).isoformat() if founding else None
            company_rows.append((
                sk_comp, cik, status_map[status], name or None, industry_map[industry],
                sp_rating, low_grade, ceo or None, addr1 or None, addr2 or None,
                postal or None, city or None, state or None, country or None,
                description or None, founding_str, is_cur, 1,
                day.isoformat(), end_d.isoformat(),
            ))
            s_ord, e_ord = day.toordinal(), end_d.toordinal()
            comp_cik_raw[cik].append((s_ord, e_ord, sk_comp))
            comp_name_raw[name].append((s_ord, e_ord, sk_comp))
            natural_by_sk[sk_comp] = cik

    tsv = tmp_dir / "dim_company.tsv"
    _write_tsv(tsv, company_rows)
    _load_tsv(
        cur, "DimCompany",
        (
            "SK_CompanyID", "CompanyID", "Status", "Name", "Industry", "SPrating",
            "isLowGrade", "CEO", "AddressLine1", "AddressLine2", "PostalCode",
            "City", "StateProv", "Country", "Description", "FoundingDate",
            "IsCurrent", "BatchID", "EffectiveDate", "EndDate",
        ),
        tsv, bit_columns=("isLowGrade", "IsCurrent"),
    )
    cik_index = _build_interval_map(comp_cik_raw)
    name_index = _build_interval_map(comp_name_raw)

    def resolve_company_sk(reference: str, d_ord: int) -> int:
        if reference.isdigit():
            entry = cik_index.get(int(reference))
        else:
            entry = name_index.get(reference)
        if entry is None:
            raise ValueError(f"company reference {reference!r} not found")
        hit = _bisect_lookup(entry, d_ord)
        if hit is None:
            raise ValueError(f"company reference {reference!r} has no match on ordinal {d_ord}")
        return hit[1]

    # 2. Financial
    fin_rows = []
    eps_by_cik: dict[int, list[tuple[date, Decimal]]] = defaultdict(list)
    for posting_date, fields, ref in fin_records:
        sk_c = resolve_company_sk(ref, posting_date.toordinal())
        year = int(fields[0])
        qtr = int(fields[1])
        qtr_start = parse_fixed_date(fields[2])
        nums = [
            fields[4].strip(), fields[5].strip(), fields[6].strip(),
            fields[7].strip(), fields[8].strip(), fields[9].strip(),
            fields[10].strip(), fields[11].strip(), fields[12].strip(), fields[13].strip(),
        ]
        fin_rows.append((sk_c, year, qtr, qtr_start.isoformat(), *nums))
        eps_by_cik[natural_by_sk[sk_c]].append((qtr_start, Decimal(nums[2])))

    tsv = tmp_dir / "financial.tsv"
    _write_tsv(tsv, fin_rows)
    _load_tsv(
        cur, "Financial",
        (
            "SK_CompanyID", "FI_YEAR", "FI_QTR", "FI_QTR_START_DATE", "FI_REVENUE",
            "FI_NET_EARN", "FI_BASIC_EPS", "FI_DILUT_EPS", "FI_MARGIN",
            "FI_INVENTORY", "FI_ASSETS", "FI_LIABILITY", "FI_OUT_BASIC", "FI_OUT_DILUT",
        ),
        tsv,
    )

    # Precompute rolling 4-quarter SumEPS (in exact integer cents) valid from (FI_QTR_START_DATE + 3 months).
    eps_ranges: dict[int, tuple[list[int], list[int]]] = {}
    for cik, items in eps_by_cik.items():
        items.sort(key=lambda r: r[0])
        starts = []
        sums = []
        window: deque[int] = deque(maxlen=4)
        running = 0
        for qtr_start, eps in items:
            eps_c = int((eps * 100).to_integral_exact())
            if len(window) == 4:
                running -= window[0]
            window.append(eps_c)
            running += eps_c
            starts.append(_add_months_3(qtr_start).toordinal())
            sums.append(running)
        eps_ranges[cik] = (starts, sums)

    # 3. DimSecurity SCD2 with company-version propagation
    sec_records.sort(key=lambda r: (r[1][0], r[0]))
    sec_rows = []
    sec_raw: dict[str, list] = defaultdict(list)
    sec_cur: dict[str, tuple[int, int, int, int]] = {}
    sk_sec = 0
    for symbol, grp in groupby(sec_records, key=lambda r: r[1][0]):
        events = []
        for day, daily in groupby(grp, key=lambda r: r[0].date()):
            _, fields, ref = list(daily)[-1]
            c_sk = resolve_company_sk(ref, day.toordinal())
            events.append((day, fields, natural_by_sk[c_sk]))
        for idx, (start_d, fields, cik) in enumerate(events):
            stop_d = events[idx + 1][0] if idx + 1 < len(events) else END_OF_TIME
            c_starts, c_rows = cik_index[cik]
            cur_ord = start_d.toordinal()
            stop_ord = stop_d.toordinal()
            pos = bisect.bisect_right(c_starts, cur_ord) - 1
            while cur_ord < stop_ord:
                c_end_ord, c_sk = c_rows[pos]
                seg_end_ord = min(stop_ord, c_end_ord)
                sk_sec += 1
                is_cur = 1 if seg_end_ord == END_OF_TIME_ORD else 0
                eff_str = date.fromordinal(cur_ord).isoformat()
                end_str = date.fromordinal(seg_end_ord).isoformat()
                first_trade = parse_fixed_date(fields[6]).isoformat()
                first_exch = parse_fixed_date(fields[7]).isoformat()
                dividend = fields[8].strip()
                div_cents = _decimal_to_cents_exact(dividend)
                shares = fields[5].strip()
                sec_rows.append((
                    sk_sec, fields[0], fields[1], status_map[fields[2]], fields[3],
                    fields[4], c_sk, shares, first_trade, first_exch, dividend,
                    is_cur, 1, eff_str, end_str,
                ))
                sec_raw[fields[0]].append((cur_ord, seg_end_ord, sk_sec, c_sk, cik, div_cents * 10000))
                if is_cur:
                    sec_cur[fields[0]] = (sk_sec, c_sk, cik, div_cents * 10000)
                cur_ord = seg_end_ord
                pos += 1

    tsv = tmp_dir / "dim_security.tsv"
    _write_tsv(tsv, sec_rows)
    _load_tsv(
        cur, "DimSecurity",
        (
            "SK_SecurityID", "Symbol", "Issue", "Status", "Name", "ExchangeID",
            "SK_CompanyID", "SharesOutstanding", "FirstTrade", "FirstTradeOnExchange",
            "Dividend", "IsCurrent", "BatchID", "EffectiveDate", "EndDate",
        ),
        tsv, bit_columns=("IsCurrent",),
    )

    return {
        "sec_index": _build_interval_map(sec_raw),
        "sec_cur": sec_cur,
        "eps_ranges": eps_ranges,
    }


def _xml_val(elem):
    return elem.text if elem is not None and elem.text else None


def _xml_phone(elem):
    country = _xml_val(elem.find("C_CTRY_CODE"))
    area = _xml_val(elem.find("C_AREA_CODE"))
    local = _xml_val(elem.find("C_LOCAL"))
    ext = _xml_val(elem.find("C_EXT"))
    if not local:
        return None
    if area and country:
        val = f"+{country} ({area}) {local}"
    elif area:
        val = f"({area}) {local}"
    else:
        val = local
    return val + ext if ext else val


def _apply_xml_customer_fields(state: dict, customer, taxes: dict) -> None:
    for src, dst in (("C_TAX_ID", "TaxID"), ("C_GNDR", "Gender"), ("C_TIER", "Tier"), ("C_DOB", "DOB")):
        if src not in customer.attrib:
            continue
        val = customer.attrib[src] or None
        if dst == "Gender":
            val = (val.upper() if val.upper() in ("M", "F") else "U") if val is not None else None
        elif dst == "Tier" and val is not None:
            val = int(val)
        elif dst == "DOB" and val is not None:
            val = date.fromisoformat(val)
        state[dst] = val
    for parent_name, fields in CHILD_FIELDS.items():
        parent = customer.find(parent_name)
        if parent is None:
            continue
        for src, dst in fields.items():
            el = parent.find(src)
            if el is not None:
                state[dst] = _xml_val(el)
    contact = customer.find("ContactInfo")
    if contact is not None:
        for num in (1, 2, 3):
            ph = contact.find(f"C_PHONE_{num}")
            if ph is not None:
                state[f"Phone{num}"] = _xml_phone(ph)
    tax_info = customer.find("TaxInfo")
    if tax_info is not None:
        for src, prefix in (("C_NAT_TX_ID", "National"), ("C_LCL_TX_ID", "Local")):
            el = tax_info.find(src)
            if el is not None:
                ident = _xml_val(el)
                desc, rate = taxes[ident] if ident is not None else (None, None)
                state[prefix + "TaxRateDesc"] = desc
                state[prefix + "TaxRate"] = rate


def _load_customers_accounts_prospects(
    cur, b1_dir: Path, batch_date: date, refs: dict, broker_sk: dict[int, int],
    tmp_dir: Path, alerts: list[tuple],
) -> dict:
    prospects = read_prospects(b1_dir / "Prospect.csv")
    prospect_index = {match_key(p): p for p in prospects}
    taxes = refs["tax_map"]
    cutoff = _hundred_year_cutoff(batch_date)
    batch_date_sk = refs["date_sk"][batch_date.isoformat()]

    cust_states: dict[int, dict] = {}
    acct_states: dict[int, dict] = {}
    cust_histories: dict[int, list] = defaultdict(list)
    acct_histories: dict[int, list] = defaultdict(list)
    cust_accounts: dict[int, set[int]] = defaultdict(set)

    xml_path = str(b1_dir / "CustomerMgmt.xml")
    for _, action in etree.iterparse(xml_path, events=("end",), tag=ACTION_TAG):
        kind = action.get("ActionType")
        day = date.fromisoformat(action.get("ActionTS")[:10])
        customer = action.find("Customer")
        cid = int(customer.get("C_ID"))
        if kind == "NEW":
            state = {f: None for f in CUSTOMER_FIELDS}
            state["CustomerID"] = cid
            state["Status"] = "ACTIVE"
        else:
            state = cust_states[cid].copy()
        if kind in ("NEW", "UPDCUST", "INACT"):
            if kind != "INACT":
                _apply_xml_customer_fields(state, customer, taxes)
            else:
                state["Status"] = "INACTIVE"
            cust_states[cid] = state
            h = cust_histories[cid]
            if h and h[-1][0] == day:
                h[-1] = (day, state.copy())
            else:
                h.append((day, state.copy()))
            # Match Audit/tpcdi_audit.sql expectations (C_TIER_INV, C_DOB_TO/C_DOB_TY count NEW actions only).
            if kind == "NEW":
                if state["Tier"] not in (1, 2, 3):
                    tier = "" if state["Tier"] is None else str(state["Tier"])
                    alerts.append(("DimCustomer", "Invalid customer tier", "Alert", f"C_ID = {cid}, C_TIER = {tier}"))
                if state["DOB"] < cutoff or state["DOB"] > batch_date:
                    alerts.append(("DimCustomer", "DOB out of range", "Alert", f"C_ID = {cid}, C_DOB = {state['DOB'].isoformat()}"))
            if kind in ("UPDCUST", "INACT"):
                for aid in sorted(cust_accounts[cid]):
                    acc = acct_states[aid].copy()
                    if kind == "INACT":
                        acc["Status"] = "INACTIVE"
                    acct_states[aid] = acc
                    ah = acct_histories[aid]
                    if ah and ah[-1][0] == day:
                        ah[-1] = (day, acc.copy())
                    else:
                        ah.append((day, acc.copy()))
        for el in customer.findall("Account"):
            aid = int(el.get("CA_ID"))
            if kind in ("NEW", "ADDACCT"):
                acc = {
                    "AccountID": aid, "CustomerID": cid, "Status": "ACTIVE",
                    "AccountDesc": None, "TaxStatus": None, "SK_BrokerID": None,
                }
                cust_accounts[cid].add(aid)
            else:
                acc = acct_states[aid].copy()
            if kind == "CLOSEACCT":
                acc["Status"] = "INACTIVE"
            else:
                if "CA_TAX_ST" in el.attrib:
                    v = el.attrib["CA_TAX_ST"]
                    acc["TaxStatus"] = int(v) if v else None
                desc_el = el.find("CA_NAME")
                if desc_el is not None:
                    acc["AccountDesc"] = _xml_val(desc_el)
                br_el = el.find("CA_B_ID")
                if br_el is not None:
                    acc["SK_BrokerID"] = broker_sk[int(_xml_val(br_el))]
            acct_states[aid] = acc
            ah = acct_histories[aid]
            if ah and ah[-1][0] == day:
                ah[-1] = (day, acc.copy())
            else:
                ah.append((day, acc.copy()))
        action.clear()
        while action.getprevious() is not None:
            del action.getparent()[0]

    # Attach latest prospect demographics to latest customer versions
    matched_agencies: set[str] = set()
    for cid, entries in cust_histories.items():
        latest = entries[-1][1]
        p = prospect_index.get(match_key(latest))
        if p is not None:
            for field in ("AgencyID", "CreditRating", "NetWorth", "MarketingNameplate"):
                latest[field] = p[field]
            if latest["Status"] == "ACTIVE":
                matched_agencies.add(p["AgencyID"])

    # DimCustomer TSV
    cust_rows = []
    cust_raw: dict[int, list] = defaultdict(list)
    cust_cur: dict[int, dict] = {}
    sk_cust = 0
    for cid in sorted(cust_histories):
        entries = cust_histories[cid]
        for idx, (eff_d, st) in enumerate(entries):
            sk_cust += 1
            end_d = entries[idx + 1][0] if idx + 1 < len(entries) else END_OF_TIME
            is_cur = 1 if end_d == END_OF_TIME else 0
            dob_s = st["DOB"].isoformat()
            eff_s = eff_d.isoformat()
            cust_rows.append((
                sk_cust, cid, st["TaxID"], st["Status"], st["LastName"], st["FirstName"],
                st["MiddleInitial"], st["Gender"], st["Tier"], dob_s,
                st["AddressLine1"], st["AddressLine2"], st["PostalCode"], st["City"],
                st["StateProv"], st["Country"], st["Phone1"], st["Phone2"], st["Phone3"],
                st["Email1"], st["Email2"], st["NationalTaxRateDesc"], st["NationalTaxRate"],
                st["LocalTaxRateDesc"], st["LocalTaxRate"], st["AgencyID"],
                st["CreditRating"], st["NetWorth"], st["MarketingNameplate"],
                is_cur, 1, eff_s, end_d.isoformat(),
            ))
            cust_raw[cid].append((eff_d.toordinal(), end_d.toordinal(), sk_cust))
            if is_cur:
                cur_entry = st.copy()
                cur_entry["SK_CustomerID"] = sk_cust
                cur_entry["DOB"] = dob_s
                cur_entry["EffectiveDate"] = eff_s
                cust_cur[cid] = cur_entry
    cust_index = _build_interval_map(cust_raw)
    tsv = tmp_dir / "dim_customer.tsv"
    _write_tsv(tsv, cust_rows)
    _load_tsv(cur, "DimCustomer", CUSTOMER_COLUMNS, tsv, bit_columns=("IsCurrent",))

    # DimAccount TSV
    acct_rows = []
    acct_raw: dict[int, list] = defaultdict(list)
    acct_cur: dict[int, dict] = {}
    accts_by_cid: dict[int, list[int]] = defaultdict(list)
    sk_acct = 0
    for aid in sorted(acct_histories):
        entries = acct_histories[aid]
        for idx, (eff_d, acc) in enumerate(entries):
            sk_acct += 1
            end_d = entries[idx + 1][0] if idx + 1 < len(entries) else END_OF_TIME
            is_cur = 1 if end_d == END_OF_TIME else 0
            c_hit = _bisect_lookup(cust_index[acc["CustomerID"]], eff_d.toordinal())
            if c_hit is None:
                raise RuntimeError(f"No DimCustomer for C_ID={acc['CustomerID']} on {eff_d}")
            c_sk = c_hit[1]
            eff_s = eff_d.isoformat()
            acct_rows.append((
                sk_acct, aid, acc["SK_BrokerID"], c_sk, acc["Status"],
                acc["AccountDesc"], acc["TaxStatus"], is_cur, 1,
                eff_s, end_d.isoformat(),
            ))
            acct_raw[aid].append((eff_d.toordinal(), end_d.toordinal(), sk_acct, c_sk, acc["SK_BrokerID"]))
            if is_cur:
                acct_cur[aid] = {
                    "SK_AccountID": sk_acct, "AccountID": aid,
                    "SK_BrokerID": acc["SK_BrokerID"], "SK_CustomerID": c_sk,
                    "CustomerID": acc["CustomerID"], "Status": acc["Status"],
                    "AccountDesc": acc["AccountDesc"], "TaxStatus": acc["TaxStatus"],
                    "EffectiveDate": eff_s,
                }
                accts_by_cid[acc["CustomerID"]].append(aid)
    tsv = tmp_dir / "dim_account.tsv"
    _write_tsv(tsv, acct_rows)
    _load_tsv(cur, "DimAccount", ACCOUNT_COLUMNS, tsv, bit_columns=("IsCurrent",))

    # Prospect TSV
    prospect_rows = []
    old_prospects: dict[str, tuple] = {}
    for p in prospects:
        is_c = 1 if p["AgencyID"] in matched_agencies else 0
        attrs = (
            p["LastName"], p["FirstName"], p["MiddleInitial"], p["Gender"],
            p["AddressLine1"], p["AddressLine2"], p["PostalCode"], p["City"],
            p["State"], p["Country"], p["Phone"], p["Income"], p["NumberCars"],
            p["NumberChildren"], p["MaritalStatus"], p["Age"], p["CreditRating"],
            p["OwnOrRentFlag"], p["Employer"], p["NumberCreditCards"],
            p["NetWorth"], p["MarketingNameplate"],
        )
        prospect_rows.append((p["AgencyID"], batch_date_sk, batch_date_sk, 1, is_c, *attrs))
        old_prospects[p["AgencyID"]] = (batch_date_sk, batch_date_sk, 1, is_c, attrs)
    tsv = tmp_dir / "prospect.tsv"
    _write_tsv(tsv, prospect_rows)
    _load_tsv(cur, "Prospect", PROSPECT_COLUMNS, tsv, bit_columns=("IsCustomer",))

    alerts.append(("Prospect", "Inserted rows", "Status", str(len(prospect_rows))))
    return {
        "cust_index": cust_index,
        "acct_index": _build_interval_map(acct_raw),
        "cust_cur": cust_cur,
        "acct_cur": acct_cur,
        "accts_by_cid": accts_by_cid,
        "next_cust_sk": sk_cust,
        "next_acct_sk": sk_acct,
        "old_prospects": old_prospects,
    }


def _load_trades(
    cur, b1_dir: Path, refs: dict, sec_index: dict, acct_index: dict,
    tmp_dir: Path, alerts: list[tuple],
) -> None:
    date_sk = refs["date_sk"]
    time_sk = refs["time_sk"]
    status_map = refs["status_map"]
    tt_map = refs["trade_type_map"]

    # Stream TradeHistory.txt grouped by TradeID -> (first_ts, last_ts)
    hist_by_trade: dict[int, tuple[str, str]] = {}
    with (b1_dir / "TradeHistory.txt").open(encoding="utf-8", newline="") as f:
        for line in f:
            tid_s, ts, _ = line.rstrip("\r\n").split("|")
            tid = int(tid_s)
            prev = hist_by_trade.get(tid)
            if prev is None:
                hist_by_trade[tid] = (ts, ts)
            else:
                lo, hi = prev
                if ts < lo:
                    lo = ts
                if ts > hi:
                    hi = ts
                if lo != prev[0] or hi != prev[1]:
                    hist_by_trade[tid] = (lo, hi)

    tsv = tmp_dir / "dim_trade.tsv"
    date_ord_cache: dict[str, tuple[int, int]] = {}
    last_sec: dict[str, tuple[int, int, int, int]] = {}
    last_acct: dict[int, tuple[int, int, int, int, int]] = {}
    bisect_right = bisect.bisect_right
    parse_cents = _parse_cents
    esc = _esc
    buf: list[str] = []
    buf_append = buf.append
    with (b1_dir / "Trade.txt").open(encoding="utf-8", newline="") as fin, \
         tsv.open("w", encoding="utf-8", newline="") as fout:
        fout_write = fout.write
        for line in fin:
            cols = line.rstrip("\r\n").split("|")
            tid = int(cols[0])
            t_st = cols[2]
            t_tt = cols[3]
            cash_flag = cols[4]
            symb = cols[5]
            qty = int(cols[6])
            bid_s = cols[7]
            aid = int(cols[8])
            exec_name = cols[9]
            trade_price = cols[10]
            chrg = cols[11]
            comm = cols[12]
            tax = cols[13]

            first_ts, last_ts = hist_by_trade[tid]
            create_date_s = first_ts[:10]
            d_info = date_ord_cache.get(create_date_s)
            if d_info is None:
                d_info = (date_sk[create_date_s], date.fromisoformat(create_date_s).toordinal())
                date_ord_cache[create_date_s] = d_info
            sk_create_d, d_ord = d_info
            sk_create_t = time_sk[first_ts[11:19]]
            if t_st in ("CMPT", "CNCL"):
                sk_close_d = date_sk[last_ts[:10]]
                sk_close_t = time_sk[last_ts[11:19]]
            else:
                sk_close_d = r"\N"
                sk_close_t = r"\N"

            ls = last_sec.get(symb)
            if ls is not None and ls[0] <= d_ord < ls[1]:
                sk_sec, sk_comp = ls[2], ls[3]
            else:
                s_starts, s_rows = sec_index[symb]
                idx = bisect_right(s_starts, d_ord) - 1
                sr = s_rows[idx]
                sk_sec, sk_comp = sr[1], sr[2]
                last_sec[symb] = (s_starts[idx], sr[0], sk_sec, sk_comp)

            la = last_acct.get(aid)
            if la is not None and la[0] <= d_ord < la[1]:
                sk_acct, sk_cust, sk_broker = la[2], la[3], la[4]
            else:
                a_starts, a_rows = acct_index[aid]
                idx = bisect_right(a_starts, d_ord) - 1
                ar = a_rows[idx]
                sk_acct, sk_cust, sk_broker = ar[1], ar[2], ar[3]
                last_acct[aid] = (a_starts[idx], ar[0], sk_acct, sk_cust, sk_broker)

            if trade_price:
                tp_qty_c = parse_cents(trade_price) * qty
                if comm and parse_cents(comm) > tp_qty_c:
                    alerts.append((
                        "DimTrade", "Invalid trade commission", "Alert",
                        f"T_ID = {tid}, T_COMM = {comm}",
                    ))
                if chrg and parse_cents(chrg) > tp_qty_c:
                    alerts.append((
                        "DimTrade", "Invalid trade fee", "Alert",
                        f"T_ID = {tid}, T_CHRG = {chrg}",
                    ))

            exec_s = esc(exec_name) if ("\\" in exec_name or "\t" in exec_name or "\n" in exec_name or "\r" in exec_name) else exec_name
            buf_append(
                f"{tid}\t{sk_broker}\t{sk_create_d}\t{sk_create_t}\t{sk_close_d}\t{sk_close_t}\t"
                f"{status_map[t_st]}\t{tt_map[t_tt]}\t{cash_flag}\t{sk_sec}\t{sk_comp}\t{qty}\t"
                f"{bid_s}\t{sk_cust}\t{sk_acct}\t{exec_s}\t{trade_price or r'\N'}\t"
                f"{chrg or r'\N'}\t{comm or r'\N'}\t{tax or r'\N'}\t1\n"
            )
            if len(buf) >= 25000:
                fout_write("".join(buf))
                buf.clear()
        if buf:
            fout_write("".join(buf))

    _load_tsv(cur, "DimTrade", TRADE_COLUMNS, tsv, bit_columns=("CashFlag",))


def _load_cash_balances(cur, b1_dir: Path, refs: dict, acct_index: dict, tmp_dir: Path) -> None:
    date_ord_sk = refs["date_ord_sk"]
    # Accumulate integer cents by (AccountID, date_ord)
    by_acct: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    day_ord_cache: dict[str, int] = {}
    with (b1_dir / "CashTransaction.txt").open(encoding="utf-8", newline="") as f:
        for line in f:
            aid_s, ts, amt_s, _ = line.rstrip("\r\n").split("|")
            d_s = ts[:10]
            d_ord = day_ord_cache.get(d_s)
            if d_ord is None:
                d_ord = date.fromisoformat(d_s).toordinal()
                day_ord_cache[d_s] = d_ord
            by_acct[int(aid_s)][d_ord] += _parse_cents(amt_s)

    tsv = tmp_dir / "fact_cash.tsv"
    buf: list[str] = []
    buf_append = buf.append
    fmt_cents = _fmt_cents
    with tsv.open("w", encoding="utf-8", newline="") as fout:
        fout_write = fout.write
        for aid, daily in by_acct.items():
            a_starts, a_rows = acct_index[aid]
            n_a = len(a_rows)
            idx = 0
            a_end = a_rows[0][0]
            sk_acct = a_rows[0][1]
            sk_cust = a_rows[0][2]
            bal = 0
            for d_ord in sorted(daily):
                bal += daily[d_ord]
                while d_ord >= a_end and idx + 1 < n_a:
                    idx += 1
                    a_end = a_rows[idx][0]
                    sk_acct = a_rows[idx][1]
                    sk_cust = a_rows[idx][2]
                buf_append(f"{sk_cust}\t{sk_acct}\t{date_ord_sk[d_ord]}\t{fmt_cents(bal)}\t1\n")
                if len(buf) >= 25000:
                    fout_write("".join(buf))
                    buf.clear()
        if buf:
            fout_write("".join(buf))

    _load_tsv(cur, "FactCashBalances", ("SK_CustomerID", "SK_AccountID", "SK_DateID", "Cash", "BatchID"), tsv)


def _load_holdings(cur, batch_dir: Path, batch_id: int) -> None:
    cur.execute("DROP TEMPORARY TABLE IF EXISTS TempHH")
    if batch_id == 1:
        cur.execute(
            "CREATE TEMPORARY TABLE TempHH ("
            "HH_H_T_ID DECIMAL(11,0) NOT NULL, HH_T_ID DECIMAL(11,0) NOT NULL, "
            "HH_BEFORE_QTY INT NOT NULL, HH_AFTER_QTY INT NOT NULL)"
        )
        col_spec = "(HH_H_T_ID, HH_T_ID, HH_BEFORE_QTY, HH_AFTER_QTY)"
    else:
        cur.execute(
            "CREATE TEMPORARY TABLE TempHH ("
            "CDC_FLAG CHAR(1) NOT NULL, CDC_DSN BIGINT UNSIGNED NOT NULL, "
            "HH_H_T_ID DECIMAL(11,0) NOT NULL, HH_T_ID DECIMAL(11,0) NOT NULL, "
            "HH_BEFORE_QTY INT NOT NULL, HH_AFTER_QTY INT NOT NULL)"
        )
        col_spec = "(CDC_FLAG, CDC_DSN, HH_H_T_ID, HH_T_ID, HH_BEFORE_QTY, HH_AFTER_QTY)"
    hh_path = str(batch_dir / "HoldingHistory.txt").replace("\\", "\\\\").replace("'", "\\'")
    cur.execute(
        f"LOAD DATA LOCAL INFILE '{hh_path}' INTO TABLE TempHH "
        f"FIELDS TERMINATED BY '|' LINES TERMINATED BY '\\r\\n' {col_spec}"
    )
    cur.execute(
        f"INSERT INTO FactHoldings "
        f"(TradeID, CurrentTradeID, SK_CustomerID, SK_AccountID, SK_SecurityID, "
        f"SK_CompanyID, SK_DateID, SK_TimeID, CurrentPrice, CurrentHolding, BatchID) "
        f"SELECT thh.HH_H_T_ID, thh.HH_T_ID, dt.SK_CustomerID, dt.SK_AccountID, "
        f"dt.SK_SecurityID, dt.SK_CompanyID, dt.SK_CloseDateID, dt.SK_CloseTimeID, "
        f"dt.TradePrice, thh.HH_AFTER_QTY, {batch_id} "
        f"FROM TempHH thh JOIN DimTrade dt ON thh.HH_T_ID = dt.TradeID"
    )
    cur.execute("DROP TEMPORARY TABLE TempHH")


def _load_watches(
    cur, b1_dir: Path, refs: dict, cust_index: dict, sec_index: dict, tmp_dir: Path,
    skip_missing_watch_symbols: bool = False,
) -> int:
    date_ord_sk = refs["date_ord_sk"]
    day_ord_cache: dict[str, tuple[int, int]] = {}
    last_cust: dict[int, tuple[int, int, int]] = {}
    last_sec: dict[str, tuple[int, int, int]] = {}
    placements: list[list] = []
    open_idx: dict[tuple[int, str], int] = {}
    skipped_missing = 0
    skipped_syms: set[str] = set()
    bisect_right = bisect.bisect_right
    with (b1_dir / "WatchHistory.txt").open(encoding="utf-8", newline="") as f:
        for line in f:
            cid_s, symb, ts, action = line.rstrip("\r\n").split("|")
            if symb not in sec_index:
                if not skip_missing_watch_symbols:
                    raise KeyError(symb)
                skipped_missing += 1
                skipped_syms.add(symb)
                continue
            d_s = ts[:10]
            d_info = day_ord_cache.get(d_s)
            if d_info is None:
                d_ord = date.fromisoformat(d_s).toordinal()
                d_info = (d_ord, date_ord_sk[d_ord])
                day_ord_cache[d_s] = d_info
            d_ord, d_sk = d_info
            cid = int(cid_s)
            key = (cid, symb)
            if action == "ACTV":
                lc = last_cust.get(cid)
                if lc is not None and lc[0] <= d_ord < lc[1]:
                    c_sk = lc[2]
                else:
                    c_starts, c_rows = cust_index[cid]
                    idx = bisect_right(c_starts, d_ord) - 1
                    cr = c_rows[idx]
                    c_sk = cr[1]
                    last_cust[cid] = (c_starts[idx], cr[0], c_sk)
                ls = last_sec.get(symb)
                if ls is not None and ls[0] <= d_ord < ls[1]:
                    s_sk = ls[2]
                else:
                    s_starts, s_rows = sec_index[symb]
                    idx = bisect_right(s_starts, d_ord) - 1
                    sr = s_rows[idx]
                    s_sk = sr[1]
                    last_sec[symb] = (s_starts[idx], sr[0], s_sk)
                open_idx[key] = len(placements)
                placements.append([c_sk, s_sk, d_sk, r"\N"])
            else:
                idx = open_idx.pop(key)
                placements[idx][3] = d_sk

    if skipped_missing:
        print(
            f"WARNING|FactWatches|batch1_skipped_missing_symbols|{skipped_missing}|"
            f"{','.join(sorted(skipped_syms))}",
            flush=True,
        )
    tsv = tmp_dir / "fact_watches.tsv"
    buf: list[str] = []
    buf_append = buf.append
    with tsv.open("w", encoding="utf-8", newline="") as fout:
        fout_write = fout.write
        for r in placements:
            buf_append(f"{r[0]}\t{r[1]}\t{r[2]}\t{r[3]}\t1\n")
            if len(buf) >= 25000:
                fout_write("".join(buf))
                buf.clear()
        if buf:
            fout_write("".join(buf))
    _load_tsv(
        cur, "FactWatches",
        ("SK_CustomerID", "SK_SecurityID", "SK_DateID_DatePlaced", "SK_DateID_DateRemoved", "BatchID"),
        tsv,
    )
    return skipped_missing


def _load_market_history(
    cur, b1_dir: Path, refs: dict, sec_index: dict, eps_ranges: dict,
    tmp_dir: Path, alerts: list[tuple],
) -> tuple[dict[str, deque], dict[str, deque]]:
    """Single streaming pass with O(1) monotonic deques per symbol for 52-week high/low."""
    date_ord_sk = refs["date_ord_sk"]
    highs: dict[str, deque] = {}
    lows: dict[str, deque] = {}
    day_cache: dict[str, tuple[int, int, int]] = {}
    last_sec: dict[str, tuple[int, int, int, int, int, int]] = {}
    last_eps: dict[int, tuple[int, int, int]] = {}
    prev_day = ""
    cur_day = ""
    d_ord = b_ord = d_sk = 0
    end_sentinel = END_OF_TIME_ORD + 1
    parse_cents = _parse_cents
    fmt_cents = _fmt_cents
    div_rhu = _div_round_half_up
    bisect_right = bisect.bisect_right

    # First stream assuming global date ordering; fail explicitly if an out-of-order date ever occurs.
    tsv = tmp_dir / "fact_market.tsv"
    no_earn_syms = []
    zero_earn_syms = []
    buf: list[str] = []
    buf_append = buf.append
    with (b1_dir / "DailyMarket.txt").open(encoding="utf-8", newline="") as fin, \
         tsv.open("w", encoding="utf-8", newline="") as fout:
        fout_write = fout.write
        for line in fin:
            d_s, symb, close_s, high_s, low_s, vol_s = line.rstrip("\r\n").split("|")
            if d_s != cur_day:
                if d_s < prev_day:
                    raise RuntimeError(f"DailyMarket.txt out of date order ({d_s} < {prev_day})")
                prev_day = d_s
                cur_day = d_s
                info = day_cache.get(d_s)
                if info is None:
                    d = date.fromisoformat(d_s)
                    d_o = d.toordinal()
                    info = (d_o, _prior_year(d).toordinal(), date_ord_sk[d_o])
                    day_cache[d_s] = info
                d_ord, b_ord, d_sk = info

            high_c = parse_cents(high_s)
            low_c = parse_cents(low_s)
            close_c = parse_cents(close_s)

            hq = highs.get(symb)
            if hq is None:
                hq = deque()
                highs[symb] = hq
                lq = deque()
                lows[symb] = lq
            else:
                lq = lows[symb]
            while hq and hq[0][0] <= b_ord:
                hq.popleft()
            while lq and lq[0][0] <= b_ord:
                lq.popleft()
            while hq and hq[-1][1] < high_c:
                hq.pop()
            while lq and lq[-1][1] > low_c:
                lq.pop()
            hq.append((d_ord, high_c, d_sk))
            lq.append((d_ord, low_c, d_sk))

            ls = last_sec.get(symb)
            if ls is not None and ls[0] <= d_ord < ls[1]:
                sk_sec, sk_comp, cik, div_scaled = ls[2], ls[3], ls[4], ls[5]
            else:
                s_starts, s_rows = sec_index[symb]
                idx = bisect_right(s_starts, d_ord) - 1
                sr = s_rows[idx]
                sk_sec, sk_comp, cik, div_scaled = sr[1], sr[2], sr[3], sr[4]
                last_sec[symb] = (s_starts[idx], sr[0], sk_sec, sk_comp, cik, div_scaled)

            yld_c = div_rhu(div_scaled, close_c)

            le = last_eps.get(cik)
            if le is not None and le[0] <= d_ord < le[1]:
                sum_eps_c = le[2]
                if sum_eps_c == 0:
                    pe_s = r"\N"
                    zero_earn_syms.append(symb)
                else:
                    pe_s = fmt_cents(div_rhu(close_c * 100, sum_eps_c))
            else:
                er = eps_ranges.get(cik)
                if er is None:
                    pe_s = r"\N"
                    no_earn_syms.append(symb)
                else:
                    e_starts, e_sums = er
                    idx = bisect_right(e_starts, d_ord) - 1
                    if idx < 0:
                        pe_s = r"\N"
                        no_earn_syms.append(symb)
                    else:
                        sum_eps_c = e_sums[idx]
                        e_next = e_starts[idx + 1] if idx + 1 < len(e_starts) else end_sentinel
                        last_eps[cik] = (e_starts[idx], e_next, sum_eps_c)
                        if sum_eps_c == 0:
                            pe_s = r"\N"
                            zero_earn_syms.append(symb)
                        else:
                            pe_s = fmt_cents(div_rhu(close_c * 100, sum_eps_c))

            h0 = hq[0]
            l0 = lq[0]
            buf_append(
                f"{sk_sec}\t{sk_comp}\t{d_sk}\t{pe_s}\t{yld_c // 100}.{yld_c % 100:02d}\t"
                f"{h0[1] // 100}.{h0[1] % 100:02d}\t{h0[2]}\t"
                f"{l0[1] // 100}.{l0[1] % 100:02d}\t{l0[2]}\t"
                f"{close_s}\t{high_s}\t{low_s}\t{vol_s}\t1\n"
            )
            if len(buf) >= 25000:
                fout_write("".join(buf))
                buf.clear()
        if buf:
            fout_write("".join(buf))

    _load_tsv(
        cur, "FactMarketHistory",
        (
            "SK_SecurityID", "SK_CompanyID", "SK_DateID", "PERatio", "Yield",
            "FiftyTwoWeekHigh", "SK_FiftyTwoWeekHighDate", "FiftyTwoWeekLow",
            "SK_FiftyTwoWeekLowDate", "ClosePrice", "DayHigh", "DayLow", "Volume", "BatchID",
        ),
        tsv,
    )
    for symb in no_earn_syms:
        alerts.append(("FactMarketHistory", "No earnings for company", "Alert", f"DM_S_SYMB = {symb}"))
    for symb in zero_earn_syms:
        alerts.append(("FactMarketHistory", "Zero earnings per share", "Diagnostic", f"DM_S_SYMB = {symb}"))
    return highs, lows


def _flush_alerts(cur, batch_id: int, alerts: list[tuple], tmp_dir: Path) -> None:
    if not alerts:
        return
    now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    tsv = tmp_dir / f"dimessages_b{batch_id}.tsv"
    _write_tsv(tsv, ((now_s, batch_id, src, txt, typ, data) for src, txt, typ, data in alerts))
    _load_tsv(
        cur, "DImessages",
        ("MessageDateAndTime", "BatchID", "MessageSource", "MessageText", "MessageType", "MessageData"),
        tsv,
    )
    alerts.clear()


def _run_incremental_batch(
    cur,
    dataset_dir: Path,
    batch_id: int,
    refs: dict,
    tmp_dir: Path,
    timings: list[dict],
    state_cache: dict | None = None,
    skip_missing_watch_symbols: bool = False,
) -> int:
    def mark(step: str, t0: float) -> None:
        dt = time.perf_counter() - t0
        timings.append({"phase": f"incremental_b{batch_id}", "step": step, "seconds": round(dt, 6)})
        print(f"TIMING|incremental_b{batch_id}|{step}|{dt:.6f}", flush=True)

    b_dir = dataset_dir / f"Batch{batch_id}"
    batch_date = date.fromisoformat((b_dir / "BatchDate.txt").read_text(encoding="utf-8").strip())
    batch_date_s = batch_date.isoformat()
    batch_date_sk = refs["date_sk"][batch_date_s]
    status_map = refs["status_map"]
    taxes = refs["tax_map"]
    tt_map = refs["trade_type_map"]
    date_sk = refs["date_sk"]
    date_ord_sk = refs["date_ord_sk"]
    time_sk = refs["time_sk"]
    alerts: list[tuple] = []

    # Reuse live dimension/market snapshots across Batch 1 -> 2 -> 3 when provided;
    # fall back to SQL queries when called standalone (state_cache is None).
    t0 = time.perf_counter()
    if state_cache is not None:
        broker_sk = state_cache["broker_sk"]
        next_cust_sk = state_cache["next_cust_sk"]
        next_acct_sk = state_cache["next_acct_sk"]
        cust_cur = state_cache["cust_cur"]
        acct_cur = state_cache["acct_cur"]
        accts_by_cid = state_cache["accts_by_cid"]
        old_prospects = state_cache["old_prospects"]
    else:
        cur.execute("SELECT BrokerID, SK_BrokerID FROM DimBroker WHERE IsCurrent = 1")
        broker_sk = {int(b): int(sk) for b, sk in cur.fetchall()}

        cur.execute("SELECT MAX(SK_CustomerID) FROM DimCustomer")
        next_cust_sk = int(cur.fetchone()[0] or 0)
        cur.execute("SELECT MAX(SK_AccountID) FROM DimAccount")
        next_acct_sk = int(cur.fetchone()[0] or 0)

        cur.execute(
            "SELECT SK_CustomerID, CustomerID, TaxID, Status, LastName, FirstName, MiddleInitial, "
            "Gender, Tier, DOB, AddressLine1, AddressLine2, PostalCode, City, StateProv, Country, "
            "Phone1, Phone2, Phone3, Email1, Email2, NationalTaxRateDesc, NationalTaxRate, "
            "LocalTaxRateDesc, LocalTaxRate, AgencyID, CreditRating, NetWorth, MarketingNameplate, "
            "EffectiveDate FROM DimCustomer WHERE IsCurrent = 1"
        )
        cust_cur = {}
        for r in cur.fetchall():
            cid = int(r[1])
            cust_cur[cid] = {
                "SK_CustomerID": int(r[0]), "CustomerID": cid, "TaxID": r[2], "Status": r[3],
                "LastName": r[4], "FirstName": r[5], "MiddleInitial": r[6], "Gender": r[7],
                "Tier": int(r[8]) if r[8] is not None else None,
                "DOB": r[9].isoformat() if isinstance(r[9], date) else str(r[9]),
                "AddressLine1": r[10], "AddressLine2": r[11], "PostalCode": r[12],
                "City": r[13], "StateProv": r[14], "Country": r[15],
                "Phone1": r[16], "Phone2": r[17], "Phone3": r[18],
                "Email1": r[19], "Email2": r[20],
                "NationalTaxRateDesc": r[21],
                "NationalTaxRate": str(r[22]) if r[22] is not None else None,
                "LocalTaxRateDesc": r[23],
                "LocalTaxRate": str(r[24]) if r[24] is not None else None,
                "AgencyID": r[25],
                "CreditRating": int(r[26]) if r[26] is not None else None,
                "NetWorth": int(r[27]) if r[27] is not None else None,
                "MarketingNameplate": r[28],
                "EffectiveDate": r[29].isoformat() if isinstance(r[29], date) else str(r[29]),
            }

        cur.execute(
            "SELECT SK_AccountID, AccountID, SK_BrokerID, SK_CustomerID, Status, AccountDesc, TaxStatus, EffectiveDate "
            "FROM DimAccount WHERE IsCurrent = 1"
        )
        acct_cur = {}
        cust_sk_to_cid = {st["SK_CustomerID"]: cid for cid, st in cust_cur.items()}
        accts_by_cid = defaultdict(list)
        for r in cur.fetchall():
            aid = int(r[1])
            c_sk = int(r[3])
            cid = cust_sk_to_cid[c_sk]
            acct_cur[aid] = {
                "SK_AccountID": int(r[0]), "AccountID": aid, "SK_BrokerID": int(r[2]),
                "SK_CustomerID": c_sk, "CustomerID": cid, "Status": r[4],
                "AccountDesc": r[5], "TaxStatus": int(r[6]) if r[6] is not None else None,
                "EffectiveDate": r[7].isoformat() if isinstance(r[7], date) else str(r[7]),
            }
            accts_by_cid[cid].append(aid)

        # Read existing Prospects for delta detection
        cur.execute(
            "SELECT AgencyID, SK_RecordDateID, SK_UpdateDateID, BatchID, IsCustomer, "
            "LastName, FirstName, MiddleInitial, Gender, AddressLine1, AddressLine2, PostalCode, "
            "City, State, Country, Phone, Income, NumberCars, NumberChildren, MaritalStatus, Age, "
            "CreditRating, OwnOrRentFlag, Employer, NumberCreditCards, NetWorth, MarketingNameplate "
            "FROM Prospect"
        )
        old_prospects = {}
        for r in cur.fetchall():
            old_prospects[r[0]] = (int(r[1]), int(r[2]), int(r[3]), int(r[4]), tuple(r[5:]))

    # Parse incoming Prospect.csv, Customer.txt, Account.txt
    in_prospects = read_prospects(b_dir / "Prospect.csv")
    in_prospect_by_key = {match_key(p): p for p in in_prospects}
    cust_cdc = _cdc_rows(b_dir / "Customer.txt", 33)
    acct_cdc = _cdc_rows(b_dir / "Account.txt", 8)
    cutoff = _hundred_year_cutoff(batch_date)

    # Apply Customer CDC (daily collapse: final state per CustomerID)
    new_cust_states: dict[int, dict] = {}
    changed_cids: set[int] = set()
    inactivated_cids: set[int] = set()
    for fields in cust_cdc:
        flag = fields[0]
        st = _customer_state(fields, taxes, status_map)
        cid = st["CustomerID"]
        dob = date.fromisoformat(st["DOB"])
        if st["Tier"] not in (1, 2, 3):
            tier = "" if st["Tier"] is None else str(st["Tier"])
            alerts.append(("DimCustomer", "Invalid customer tier", "Alert", f"C_ID = {cid}, C_TIER = {tier}"))
        if dob < cutoff or dob > batch_date:
            alerts.append(("DimCustomer", "DOB out of range", "Alert", f"C_ID = {cid}, C_DOB = {st['DOB']}"))
        p = in_prospect_by_key.get(match_key(st))
        if p is not None:
            st["AgencyID"] = p["AgencyID"]
            st["CreditRating"] = p["CreditRating"]
            st["NetWorth"] = p["NetWorth"]
            st["MarketingNameplate"] = p["MarketingNameplate"]
        else:
            for f in ("AgencyID", "CreditRating", "NetWorth", "MarketingNameplate"):
                st[f] = None
        st["NationalTaxRate"] = str(st["NationalTaxRate"]) if st["NationalTaxRate"] is not None else None
        st["LocalTaxRate"] = str(st["LocalTaxRate"]) if st["LocalTaxRate"] is not None else None
        new_cust_states[cid] = st
        changed_cids.add(cid)
        if flag == "U" and st["Status"] == "INACTIVE":
            inactivated_cids.add(cid)

    # Also update customers (active or inactive) whose matching Prospect demographics changed;
    # matches tpcdi_audit.sql ('DimCustomer demographic fields') and scripts/load_incremental_customers.py.
    for cid, cur_st in cust_cur.items():
        if cid in changed_cids:
            continue
        p = in_prospect_by_key.get(match_key(cur_st))
        if p is None:
            continue
        if (
            cur_st["AgencyID"] != p["AgencyID"]
            or cur_st["CreditRating"] != p["CreditRating"]
            or cur_st["NetWorth"] != p["NetWorth"]
            or cur_st["MarketingNameplate"] != p["MarketingNameplate"]
        ):
            updated = cur_st.copy()
            updated["AgencyID"] = p["AgencyID"]
            updated["CreditRating"] = p["CreditRating"]
            updated["NetWorth"] = p["NetWorth"]
            updated["MarketingNameplate"] = p["MarketingNameplate"]
            new_cust_states[cid] = updated
            changed_cids.add(cid)

    # Write expired SK_CustomerIDs and new DimCustomer rows
    expire_cust_sks: list[int] = []
    cust_insert_rows = []
    new_cust_sk_map: dict[int, int] = {}
    for cid in sorted(changed_cids):
        st = new_cust_states[cid]
        if cid in cust_cur:
            expire_cust_sks.append(cust_cur[cid]["SK_CustomerID"])
        next_cust_sk += 1
        new_cust_sk_map[cid] = next_cust_sk
        cust_insert_rows.append((
            next_cust_sk, cid, st["TaxID"], st["Status"], st["LastName"], st["FirstName"],
            st["MiddleInitial"], st["Gender"], st["Tier"], st["DOB"],
            st["AddressLine1"], st["AddressLine2"], st["PostalCode"], st["City"],
            st["StateProv"], st["Country"], st["Phone1"], st["Phone2"], st["Phone3"],
            st["Email1"], st["Email2"], st["NationalTaxRateDesc"], st["NationalTaxRate"],
            st["LocalTaxRateDesc"], st["LocalTaxRate"], st["AgencyID"],
            st["CreditRating"], st["NetWorth"], st["MarketingNameplate"],
            1, batch_id, batch_date_s, END_OF_TIME_STR,
        ))
        cust_cur[cid] = {**st, "SK_CustomerID": next_cust_sk, "EffectiveDate": batch_date_s}

    if expire_cust_sks:
        placeholders = ",".join(str(s) for s in expire_cust_sks)
        cur.execute(
            f"UPDATE DimCustomer SET IsCurrent = 0, EndDate = %s WHERE SK_CustomerID IN ({placeholders})",
            (batch_date_s,),
        )
    if cust_insert_rows:
        tsv = tmp_dir / f"dim_cust_b{batch_id}.tsv"
        _write_tsv(tsv, cust_insert_rows)
        _load_tsv(cur, "DimCustomer", CUSTOMER_COLUMNS, tsv, bit_columns=("IsCurrent",))

    # Account CDC + propagation from changed customers
    new_acct_states: dict[int, dict] = {}
    for cid in changed_cids:
        for aid in accts_by_cid.get(cid, ()):
            acc = acct_cur[aid].copy()
            acc["SK_CustomerID"] = new_cust_sk_map[cid]
            if cid in inactivated_cids:
                acc["Status"] = "INACTIVE"
            new_acct_states[aid] = acc
    for fields in acct_cdc:
        ast = _account_state(fields, broker_sk, status_map)
        cid = ast["CustomerID"]
        ast["SK_CustomerID"] = cust_cur[cid]["SK_CustomerID"]
        new_acct_states[ast["AccountID"]] = ast

    expire_acct_sks = []
    acct_insert_rows = []
    for aid in sorted(new_acct_states):
        ast = new_acct_states[aid]
        if aid in acct_cur:
            expire_acct_sks.append(acct_cur[aid]["SK_AccountID"])
            old_cid = acct_cur[aid]["CustomerID"]
            if old_cid != ast["CustomerID"]:
                accts_by_cid[old_cid].remove(aid)
                accts_by_cid[ast["CustomerID"]].append(aid)
        else:
            accts_by_cid[ast["CustomerID"]].append(aid)
        next_acct_sk += 1
        acct_insert_rows.append((
            next_acct_sk, aid, ast["SK_BrokerID"], ast["SK_CustomerID"], ast["Status"],
            ast["AccountDesc"], ast["TaxStatus"], 1, batch_id, batch_date_s, END_OF_TIME_STR,
        ))
        acct_cur[aid] = {**ast, "SK_AccountID": next_acct_sk, "EffectiveDate": batch_date_s}

    if state_cache is not None:
        state_cache["next_cust_sk"] = next_cust_sk
        state_cache["next_acct_sk"] = next_acct_sk

    if expire_acct_sks:
        placeholders = ",".join(str(s) for s in expire_acct_sks)
        cur.execute(
            f"UPDATE DimAccount SET IsCurrent = 0, EndDate = %s WHERE SK_AccountID IN ({placeholders})",
            (batch_date_s,),
        )
    if acct_insert_rows:
        tsv = tmp_dir / f"dim_acct_b{batch_id}.tsv"
        _write_tsv(tsv, acct_insert_rows)
        _load_tsv(cur, "DimAccount", ACCOUNT_COLUMNS, tsv, bit_columns=("IsCurrent",))

    # Recompute Prospect table delta
    active_agencies = {
        st["AgencyID"] for st in cust_cur.values()
        if st["Status"] == "ACTIVE" and st["AgencyID"] is not None
    }
    p_inserts = []
    p_updates = []
    for p in in_prospects:
        aid = p["AgencyID"]
        is_c = 1 if aid in active_agencies else 0
        attrs = (
            p["LastName"], p["FirstName"], p["MiddleInitial"], p["Gender"],
            p["AddressLine1"], p["AddressLine2"], p["PostalCode"], p["City"],
            p["State"], p["Country"], p["Phone"], p["Income"], p["NumberCars"],
            p["NumberChildren"], p["MaritalStatus"], p["Age"], p["CreditRating"],
            p["OwnOrRentFlag"], p["Employer"], p["NumberCreditCards"],
            p["NetWorth"], p["MarketingNameplate"],
        )
        old = old_prospects.get(aid)
        if old is None:
            p_inserts.append((aid, batch_date_sk, batch_date_sk, batch_id, is_c, *attrs))
        else:
            rec_sk, upd_sk, old_bid, old_isc, old_attrs = old
            if old_attrs != attrs:
                p_updates.append((aid, batch_date_sk, batch_date_sk, batch_id, is_c, *attrs))
            elif old_isc != is_c or rec_sk != batch_date_sk:
                p_updates.append((aid, batch_date_sk, upd_sk, batch_id, is_c, *attrs))
    if p_inserts:
        tsv = tmp_dir / f"prospect_ins_b{batch_id}.tsv"
        _write_tsv(tsv, p_inserts)
        _load_tsv(cur, "Prospect", PROSPECT_COLUMNS, tsv, bit_columns=("IsCustomer",))
        if state_cache is not None:
            for r in p_inserts:
                old_prospects[r[0]] = (r[1], r[2], r[3], r[4], r[5:])
    if p_updates:
        upd_ids = ",".join("'" + r[0].replace("'", "''") + "'" for r in p_updates)
        cur.execute(f"DELETE FROM Prospect WHERE AgencyID IN ({upd_ids})")
        tsv = tmp_dir / f"prospect_upd_b{batch_id}.tsv"
        _write_tsv(tsv, p_updates)
        _load_tsv(cur, "Prospect", PROSPECT_COLUMNS, tsv, bit_columns=("IsCustomer",))
        if state_cache is not None:
            for r in p_updates:
                old_prospects[r[0]] = (r[1], r[2], r[3], r[4], r[5:])
    alerts.append(("Prospect", "Inserted rows", "Status", str(len(p_inserts))))
    alerts.append(("Prospect", "Updated rows", "Status", str(len(p_updates))))
    alerts.append(("Prospect", "Processed rows", "Status", str(len(in_prospects))))
    mark("dimCustomer_Account_Prospect", t0)

    # Current DimSecurity map
    t0 = time.perf_counter()
    if state_cache is not None:
        sec_cur = state_cache["sec_cur"]
    else:
        cur.execute(
            "SELECT ds.Symbol, ds.SK_SecurityID, ds.SK_CompanyID, dc.CompanyID, ds.Dividend "
            "FROM DimSecurity ds JOIN DimCompany dc ON dc.SK_CompanyID = ds.SK_CompanyID "
            "WHERE ds.IsCurrent = 1"
        )
        sec_cur = {
            symb: (int(sk_s), int(sk_c), int(cik), _decimal_to_cents_exact(str(div)) * 10000)
            for symb, sk_s, sk_c, cik, div in cur.fetchall()
        }

    # FactCashBalances incremental
    cash_deltas: dict[int, int] = defaultdict(int)
    for fields in _cdc_rows(b_dir / "CashTransaction.txt", 6):
        cash_deltas[int(fields[2])] += _parse_cents(fields[4])
    if cash_deltas:
        aids_sql = ",".join(str(a) for a in cash_deltas)
        cur.execute(
            f"SELECT da.AccountID, cb.Cash FROM DimAccount da "
            f"JOIN FactCashBalances cb ON cb.SK_AccountID = da.SK_AccountID "
            f"WHERE da.AccountID IN ({aids_sql}) "
            f"ORDER BY cb.SK_DateID ASC"
        )
        prior_bal: dict[int, int] = {}
        for aid, cash in cur.fetchall():
            prior_bal[int(aid)] = int((Decimal(str(cash)) * 100).to_integral_value())
        cash_rows = []
        for aid in sorted(cash_deltas):
            acc = acct_cur[aid]
            new_bal = prior_bal.get(aid, 0) + cash_deltas[aid]
            cash_rows.append((acc["SK_CustomerID"], acc["SK_AccountID"], batch_date_sk, _fmt_cents(new_bal), batch_id))
        tsv = tmp_dir / f"cash_b{batch_id}.tsv"
        _write_tsv(tsv, cash_rows)
        _load_tsv(cur, "FactCashBalances", ("SK_CustomerID", "SK_AccountID", "SK_DateID", "Cash", "BatchID"), tsv)
    mark("FactCashBalances", t0)

    # DimTrade incremental
    t0 = time.perf_counter()
    trade_cdc = _cdc_rows(b_dir / "Trade.txt", 16)
    affected_tids = sorted({int(r[2]) for r in trade_cdc})
    existing_trades: dict[int, dict] = {}
    if affected_tids:
        tids_sql = ",".join(str(t) for t in affected_tids)
        cur.execute(
            f"SELECT TradeID, SK_BrokerID, SK_CreateDateID, SK_CreateTimeID, SK_CloseDateID, "
            f"SK_CloseTimeID, Status, Type, CashFlag, SK_SecurityID, SK_CompanyID, Quantity, "
            f"BidPrice, SK_CustomerID, SK_AccountID, ExecutedBy, TradePrice, Fee, Commission, "
            f"Tax, BatchID FROM DimTrade WHERE TradeID IN ({tids_sql})"
        )
        for r in cur.fetchall():
            existing_trades[int(r[0])] = {
                "TradeID": int(r[0]), "SK_BrokerID": r[1], "SK_CreateDateID": int(r[2]),
                "SK_CreateTimeID": int(r[3]), "SK_CloseDateID": r[4], "SK_CloseTimeID": r[5],
                "Status": r[6], "Type": r[7], "CashFlag": int(r[8]),
                "SK_SecurityID": int(r[9]), "SK_CompanyID": int(r[10]),
                "Quantity": int(r[11]), "BidPrice": str(r[12]),
                "SK_CustomerID": int(r[13]), "SK_AccountID": int(r[14]),
                "ExecutedBy": r[15], "TradePrice": str(r[16]) if r[16] is not None else None,
                "Fee": str(r[17]) if r[17] is not None else None,
                "Commission": str(r[18]) if r[18] is not None else None,
                "Tax": str(r[19]) if r[19] is not None else None,
                "BatchID": int(r[20]),
            }
    inserted_tids: set[int] = set()
    updated_tids: set[int] = set()
    for fields in trade_cdc:
        flag, _, tid_s, ts, t_st, t_tt, cash_flag, symb, qty_s, bid_s, aid_s, exec_name, tp, chrg, comm, tax = fields
        tid = int(tid_s)
        qty = int(qty_s)
        d_sk = date_sk[ts[:10]]
        t_sk = time_sk[ts[11:19]]
        tp_v, chrg_v, comm_v, tax_v = tp or None, chrg or None, comm or None, tax or None
        if tp_v is not None:
            tp_qty_c = _parse_cents(tp_v) * qty
            if comm_v is not None and _parse_cents(comm_v) > tp_qty_c:
                alerts.append(("DimTrade", "Invalid trade commission", "Alert", f"T_ID = {tid}, T_COMM = {comm_v}"))
            if chrg_v is not None and _parse_cents(chrg_v) > tp_qty_c:
                alerts.append(("DimTrade", "Invalid trade fee", "Alert", f"T_ID = {tid}, T_CHRG = {chrg_v}"))
        if flag == "I":
            acc = acct_cur[int(aid_s)]
            sk_s, sk_c, _, _ = sec_cur[symb]
            close_d = d_sk if t_st in ("CMPT", "CNCL") else None
            close_t = t_sk if t_st in ("CMPT", "CNCL") else None
            existing_trades[tid] = {
                "TradeID": tid, "SK_BrokerID": acc["SK_BrokerID"],
                "SK_CreateDateID": d_sk, "SK_CreateTimeID": t_sk,
                "SK_CloseDateID": close_d, "SK_CloseTimeID": close_t,
                "Status": status_map[t_st], "Type": tt_map[t_tt], "CashFlag": int(cash_flag),
                "SK_SecurityID": sk_s, "SK_CompanyID": sk_c, "Quantity": qty,
                "BidPrice": bid_s, "SK_CustomerID": acc["SK_CustomerID"],
                "SK_AccountID": acc["SK_AccountID"], "ExecutedBy": exec_name,
                "TradePrice": tp_v, "Fee": chrg_v, "Commission": comm_v, "Tax": tax_v,
                "BatchID": batch_id,
            }
            inserted_tids.add(tid)
        else:
            tr = existing_trades[tid]
            tr["Status"] = status_map[t_st]
            tr["Type"] = tt_map[t_tt]
            tr["CashFlag"] = int(cash_flag)
            tr["Quantity"] = qty
            tr["BidPrice"] = bid_s
            tr["ExecutedBy"] = exec_name
            tr["TradePrice"] = tp_v
            tr["Fee"] = chrg_v
            tr["Commission"] = comm_v
            tr["Tax"] = tax_v
            # Match official tpcdi_audit.sql 'DimTrade date check' (and ref_repo) by
            # recording the closing/updating batch; documented deviation from Clause 4.6.7.2.
            tr["BatchID"] = batch_id
            if t_st in ("CMPT", "CNCL"):
                tr["SK_CloseDateID"] = d_sk
                tr["SK_CloseTimeID"] = t_sk
            if tid not in inserted_tids:
                updated_tids.add(tid)

    if inserted_tids:
        tsv = tmp_dir / f"trades_ins_b{batch_id}.tsv"
        _write_tsv(tsv, (tuple(existing_trades[t][c] for c in TRADE_COLUMNS) for t in sorted(inserted_tids)))
        _load_tsv(cur, "DimTrade", TRADE_COLUMNS, tsv, bit_columns=("CashFlag",))
    if updated_tids:
        cur.execute("DROP TEMPORARY TABLE IF EXISTS TempTradeUpd")
        cur.execute(
            "CREATE TEMPORARY TABLE TempTradeUpd ("
            "TradeID DECIMAL(11,0) PRIMARY KEY, SK_CloseDateID DECIMAL(11,0) NULL, "
            "SK_CloseTimeID DECIMAL(11,0) NULL, Status CHAR(10) NOT NULL, Type CHAR(12) NOT NULL, "
            "CashFlag TINYINT NOT NULL, Quantity DECIMAL(6,0) NOT NULL, BidPrice DECIMAL(8,2) NOT NULL, "
            "ExecutedBy CHAR(64) NOT NULL, TradePrice DECIMAL(8,2) NULL, Fee DECIMAL(10,2) NULL, "
            "Commission DECIMAL(10,2) NULL, Tax DECIMAL(10,2) NULL, BatchID DECIMAL(5,0) NOT NULL)"
        )
        upd_cols = (
            "TradeID", "SK_CloseDateID", "SK_CloseTimeID", "Status", "Type", "CashFlag",
            "Quantity", "BidPrice", "ExecutedBy", "TradePrice", "Fee", "Commission", "Tax", "BatchID",
        )
        tsv = tmp_dir / f"trades_upd_b{batch_id}.tsv"
        _write_tsv(tsv, (tuple(existing_trades[t][c] for c in upd_cols) for t in sorted(updated_tids)))
        _load_tsv(cur, "TempTradeUpd", upd_cols, tsv)
        cur.execute(
            "UPDATE DimTrade dt JOIN TempTradeUpd u ON u.TradeID = dt.TradeID SET "
            "dt.SK_CloseDateID = u.SK_CloseDateID, dt.SK_CloseTimeID = u.SK_CloseTimeID, "
            "dt.Status = u.Status, dt.Type = u.Type, dt.CashFlag = u.CashFlag, "
            "dt.Quantity = u.Quantity, dt.BidPrice = u.BidPrice, dt.ExecutedBy = u.ExecutedBy, "
            "dt.TradePrice = u.TradePrice, dt.Fee = u.Fee, dt.Commission = u.Commission, "
            "dt.Tax = u.Tax, dt.BatchID = u.BatchID"
        )
        cur.execute("DROP TEMPORARY TABLE TempTradeUpd")
    mark("DimTrade", t0)

    # FactHoldings incremental
    t0 = time.perf_counter()
    _load_holdings(cur, b_dir, batch_id)
    mark("FactHoldings", t0)

    # FactWatches incremental: join ONLY exact external CNCL (CustomerID, Symbol) pairs
    t0 = time.perf_counter()
    watch_cdc = _cdc_rows(b_dir / "WatchHistory.txt", 6)
    parsed_watches: list[tuple[tuple[int, str], int, str]] = []
    new_open_idx: dict[tuple[int, str], int] = {}
    needed_pairs: list[tuple[int, str]] = []
    needed_seen: set[tuple[int, str]] = set()
    skipped_watch_missing = 0
    skipped_watch_syms: set[str] = set()
    for _, _, cid_s, symb, ts, action in watch_cdc:
        if symb not in sec_cur:
            if not skip_missing_watch_symbols:
                raise KeyError(symb)
            skipped_watch_missing += 1
            skipped_watch_syms.add(symb)
            continue
        key = (int(cid_s), symb)
        d_sk = date_sk[ts[:10]]
        parsed_watches.append((key, d_sk, action))
        if action == "ACTV":
            new_open_idx[key] = -1
        elif key in new_open_idx:
            new_open_idx.pop(key)
        elif key not in needed_seen:
            needed_seen.add(key)
            needed_pairs.append(key)
    if skipped_watch_missing:
        print(
            f"WARNING|FactWatches|batch{batch_id}_skipped_missing_symbols|{skipped_watch_missing}|"
            f"{','.join(sorted(skipped_watch_syms))}",
            flush=True,
        )

    open_watches: dict[tuple[int, str], tuple[int, int, int]] = {}  # (cid, symb) -> (sk_c, sk_s, sk_placed)
    if needed_pairs:
        cur.execute("DROP TEMPORARY TABLE IF EXISTS TempWatchKeys")
        cur.execute(
            "CREATE TEMPORARY TABLE TempWatchKeys ("
            "CustomerID DECIMAL(11,0) NOT NULL, Symbol CHAR(15) NOT NULL)"
        )
        tsv = tmp_dir / f"watch_keys_b{batch_id}.tsv"
        _write_tsv(tsv, needed_pairs)
        _load_tsv(cur, "TempWatchKeys", ("CustomerID", "Symbol"), tsv)
        cur.execute(
            "SELECT STRAIGHT_JOIN k.CustomerID, k.Symbol, fw.SK_CustomerID, fw.SK_SecurityID, fw.SK_DateID_DatePlaced "
            "FROM TempWatchKeys k "
            "JOIN DimCustomer dc ON dc.CustomerID = k.CustomerID "
            "JOIN DimSecurity ds ON ds.Symbol = k.Symbol "
            "JOIN FactWatches fw ON fw.SK_CustomerID = dc.SK_CustomerID "
            "AND fw.SK_SecurityID = ds.SK_SecurityID "
            "WHERE fw.SK_DateID_DateRemoved IS NULL"
        )
        for cid, symb, sk_c, sk_s, sk_p in cur.fetchall():
            open_watches[(int(cid), symb)] = (int(sk_c), int(sk_s), int(sk_p))
        cur.execute("DROP TEMPORARY TABLE TempWatchKeys")

    watch_inserts: list[list] = []
    watch_removals: list[tuple[int, int, int, int]] = []
    new_open_idx.clear()
    for key, d_sk, action in parsed_watches:
        if action == "ACTV":
            sk_c = cust_cur[key[0]]["SK_CustomerID"]
            sk_s = sec_cur[key[1]][0]
            new_open_idx[key] = len(watch_inserts)
            watch_inserts.append([sk_c, sk_s, d_sk, None, batch_id])
        else:
            if key in new_open_idx:
                watch_inserts[new_open_idx.pop(key)][3] = d_sk
            else:
                sk_c, sk_s, sk_p = open_watches.pop(key)
                watch_removals.append((sk_c, sk_s, sk_p, d_sk))
    if watch_inserts:
        tsv = tmp_dir / f"watches_ins_b{batch_id}.tsv"
        _write_tsv(tsv, watch_inserts)
        _load_tsv(
            cur, "FactWatches",
            ("SK_CustomerID", "SK_SecurityID", "SK_DateID_DatePlaced", "SK_DateID_DateRemoved", "BatchID"),
            tsv,
        )
    if watch_removals:
        cur.execute("DROP TEMPORARY TABLE IF EXISTS TempWatchRem")
        cur.execute(
            "CREATE TEMPORARY TABLE TempWatchRem ("
            "SK_CustomerID DECIMAL(11,0), SK_SecurityID DECIMAL(11,0), "
            "SK_DateID_DatePlaced DECIMAL(11,0), SK_DateID_DateRemoved DECIMAL(11,0), "
            "KEY idx_twr (SK_CustomerID, SK_SecurityID, SK_DateID_DatePlaced))"
        )
        tsv = tmp_dir / f"watches_rem_b{batch_id}.tsv"
        _write_tsv(tsv, watch_removals)
        _load_tsv(
            cur, "TempWatchRem",
            ("SK_CustomerID", "SK_SecurityID", "SK_DateID_DatePlaced", "SK_DateID_DateRemoved"),
            tsv,
        )
        cur.execute(
            "UPDATE FactWatches fw JOIN TempWatchRem r "
            "ON fw.SK_CustomerID = r.SK_CustomerID AND fw.SK_SecurityID = r.SK_SecurityID "
            "AND fw.SK_DateID_DatePlaced = r.SK_DateID_DatePlaced "
            "AND fw.SK_DateID_DateRemoved IS NULL "
            f"SET fw.SK_DateID_DateRemoved = r.SK_DateID_DateRemoved, fw.BatchID = {batch_id}"
        )
        cur.execute("DROP TEMPORARY TABLE TempWatchRem")
    mark("FactWatches", t0)

    # FactMarketHistory incremental: reuse live monotonic deques & EPS map when available
    t0 = time.perf_counter()
    mkt_cdc = _cdc_rows(b_dir / "DailyMarket.txt", 8)
    if mkt_cdc:
        mkt_cdc.sort(key=lambda r: r[2])
        if state_cache is not None:
            highs_inc = state_cache["highs"]
            lows_inc = state_cache["lows"]
            eps_inc = state_cache["eps_ranges"]
        else:
            min_d = date.fromisoformat(mkt_cdc[0][2])
            cutoff_d = _prior_year(min_d)
            cur.execute(
                "SELECT ds.Symbol, dd.DateValue, fm.SK_DateID, CAST(fm.DayHigh * 100 AS SIGNED), CAST(fm.DayLow * 100 AS SIGNED) "
                "FROM FactMarketHistory fm "
                "JOIN DimSecurity ds ON ds.SK_SecurityID = fm.SK_SecurityID "
                "JOIN DimDate dd ON dd.SK_DateID = fm.SK_DateID "
                "WHERE dd.DateValue > %s ORDER BY dd.DateValue ASC",
                (cutoff_d,),
            )
            highs_inc = defaultdict(deque)
            lows_inc = defaultdict(deque)
            for symb, d_val, d_sk_val, hc, lc in cur.fetchall():
                d_ord = d_val.toordinal()
                d_sk_i = int(d_sk_val)
                hq, lq = highs_inc[symb], lows_inc[symb]
                while hq and hq[-1][1] < hc:
                    hq.pop()
                hq.append((d_ord, hc, d_sk_i))
                while lq and lq[-1][1] > lc:
                    lq.pop()
                lq.append((d_ord, lc, d_sk_i))

            cur.execute(
                "SELECT c.CompanyID, f.FI_QTR_START_DATE, f.FI_BASIC_EPS "
                "FROM Financial f JOIN DimCompany c ON c.SK_CompanyID = f.SK_CompanyID "
                "ORDER BY c.CompanyID, f.FI_QTR_START_DATE"
            )
            eps_raw: dict[int, list] = defaultdict(list)
            for cik, q_start, eps in cur.fetchall():
                eps_raw[int(cik)].append((q_start, _decimal_to_cents_exact(str(eps))))
            eps_inc = {}
            for cik, items in eps_raw.items():
                starts, sums = [], []
                win: deque[int] = deque(maxlen=4)
                run = 0
                for q_s, eps_c in items:
                    if len(win) == 4:
                        run -= win[0]
                    win.append(eps_c)
                    run += eps_c
                    starts.append(_add_months_3(q_s).toordinal())
                    sums.append(run)
                eps_inc[cik] = (starts, sums)

        mkt_rows = []
        parse_cents = _parse_cents
        fmt_cents = _fmt_cents
        div_rhu = _div_round_half_up
        bisect_right = bisect.bisect_right
        for _, _, d_s, symb, close_s, high_s, low_s, vol_s in mkt_cdc:
            d = date.fromisoformat(d_s)
            d_ord = d.toordinal()
            d_sk = date_ord_sk[d_ord]
            b_ord = _prior_year(d).toordinal()
            hc = parse_cents(high_s)
            lc = parse_cents(low_s)
            close_c = parse_cents(close_s)
            hq = highs_inc.get(symb)
            if hq is None:
                hq = deque()
                highs_inc[symb] = hq
                lq = deque()
                lows_inc[symb] = lq
            else:
                lq = lows_inc[symb]
            while hq and hq[0][0] <= b_ord:
                hq.popleft()
            while lq and lq[0][0] <= b_ord:
                lq.popleft()
            while hq and hq[-1][1] < hc:
                hq.pop()
            while lq and lq[-1][1] > lc:
                lq.pop()
            hq.append((d_ord, hc, d_sk))
            lq.append((d_ord, lc, d_sk))

            sk_s, sk_c, cik, div_scaled = sec_cur[symb]
            yld_c = div_rhu(div_scaled, close_c)
            er = eps_inc.get(cik)
            pe_v = None
            if er is None:
                alerts.append(("FactMarketHistory", "No earnings for company", "Alert", f"DM_S_SYMB = {symb}"))
            else:
                idx = bisect_right(er[0], d_ord) - 1
                if idx < 0:
                    alerts.append(("FactMarketHistory", "No earnings for company", "Alert", f"DM_S_SYMB = {symb}"))
                elif er[1][idx] == 0:
                    alerts.append(("FactMarketHistory", "Zero earnings per share", "Diagnostic", f"DM_S_SYMB = {symb}"))
                else:
                    pe_v = fmt_cents(div_rhu(close_c * 100, er[1][idx]))
            h0 = hq[0]
            l0 = lq[0]
            mkt_rows.append((
                sk_s, sk_c, d_sk, pe_v, fmt_cents(yld_c),
                fmt_cents(h0[1]), h0[2],
                fmt_cents(l0[1]), l0[2],
                close_s, high_s, low_s, vol_s, batch_id,
            ))
        tsv = tmp_dir / f"market_b{batch_id}.tsv"
        _write_tsv(tsv, mkt_rows)
        _load_tsv(
            cur, "FactMarketHistory",
            (
                "SK_SecurityID", "SK_CompanyID", "SK_DateID", "PERatio", "Yield",
                "FiftyTwoWeekHigh", "SK_FiftyTwoWeekHighDate", "FiftyTwoWeekLow",
                "SK_FiftyTwoWeekLowDate", "ClosePrice", "DayHigh", "DayLow", "Volume", "BatchID",
            ),
            tsv,
        )
    mark("FactMarketHistory", t0)
    _flush_alerts(cur, batch_id, alerts, tmp_dir)
    return skipped_watch_missing


def run_optimized_etl(
    sf: int,
    db_name: str,
    config: MySQLConfig | None = None,
    skip_missing_watch_symbols: bool = False,
) -> dict:
    """Execute the full optimized TPC-DI ETL (Batch 0, 1, 2, 3 + batched FKs) into db_name."""
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    cfg = config or MySQLConfig.from_env()
    dataset_dir = DATA_ROOT / f"sf{sf}"
    validate_dataset(dataset_dir, sf)
    b1_dir = dataset_dir / "Batch1"
    batch_date_1 = date.fromisoformat((b1_dir / "BatchDate.txt").read_text(encoding="utf-8").strip())
    validation_sql_raw = (SQL_DIR / "tpcdi_validation.sql").read_text(encoding="utf-8")
    # All 24 validation branches produce distinct (MessageSource, MessageText) rows;
    # UNION ALL avoids redundant distinct temp-table sorting while leaving sql/tpcdi_validation.sql untouched.
    validation_sql = re.sub(r"\bunion\b", "union all", validation_sql_raw, flags=re.IGNORECASE)
    schema_sql = (SQL_DIR / "01_create_schema.sql").read_text(encoding="utf-8")

    timings: list[dict] = []

    def mark(phase: str, step: str, t0: float) -> float:
        dt = time.perf_counter() - t0
        timings.append({"phase": phase, "step": step, "seconds": round(dt, 6)})
        print(f"TIMING|{phase}|{step}|{dt:.6f}", flush=True)
        return dt

    conn = connect_mysql(cfg, database=db_name, retries=15, delay=1.0, allow_local_infile=True)
    total_t0 = time.perf_counter()
    try:
        cur = conn.cursor()
        with tempfile.TemporaryDirectory(prefix=f"tpcdi_opt_sf{sf}_") as td:
            tmp_dir = Path(td)

            # Schema + Batch 0 PCR
            t0 = time.perf_counter()
            _exec_sql_script(cur, schema_sql)
            _exec_sql_script(cur, validation_sql)
            conn.commit()
            mark("historical", "schema_and_init", t0)

            # Historical Load (Batch 1)
            hist_t0 = time.perf_counter()
            cur.execute("SET UNIQUE_CHECKS = 0")
            cur.execute("SET FOREIGN_KEY_CHECKS = 0")
            alerts: list[tuple] = []

            t0 = time.perf_counter()
            _load_audit_csvs(cur, dataset_dir, tmp_dir)
            mark("audit_load", "total", t0)

            t0 = time.perf_counter()
            refs = _load_references(cur, b1_dir, tmp_dir)
            mark("historical", "references", t0)

            t0 = time.perf_counter()
            broker_sk = _load_brokers(cur, b1_dir, refs["earliest_date"], tmp_dir)
            mark("historical", "DimBroker", t0)

            t0 = time.perf_counter()
            fw = _load_finwire_single_pass(cur, b1_dir, refs, tmp_dir, alerts)
            mark("historical", "FINWIRE_Comp_Fin_Sec", t0)

            t0 = time.perf_counter()
            ca = _load_customers_accounts_prospects(
                cur, b1_dir, batch_date_1, refs, broker_sk, tmp_dir, alerts
            )
            mark("historical", "Cust_Acct_Prospect", t0)

            t0 = time.perf_counter()
            _load_trades(cur, b1_dir, refs, fw["sec_index"], ca["acct_index"], tmp_dir, alerts)
            mark("historical", "DimTrade", t0)

            t0 = time.perf_counter()
            _load_cash_balances(cur, b1_dir, refs, ca["acct_index"], tmp_dir)
            mark("historical", "FactCashBalances", t0)

            t0 = time.perf_counter()
            _load_holdings(cur, b1_dir, 1)
            mark("historical", "FactHoldings", t0)

            t0 = time.perf_counter()
            skipped_watches = _load_watches(
                cur, b1_dir, refs, ca["cust_index"], fw["sec_index"], tmp_dir,
                skip_missing_watch_symbols=skip_missing_watch_symbols,
            )
            mark("historical", "FactWatches", t0)

            t0 = time.perf_counter()
            highs, lows = _load_market_history(cur, b1_dir, refs, fw["sec_index"], fw["eps_ranges"], tmp_dir, alerts)
            mark("historical", "FactMarketHistory", t0)

            t0 = time.perf_counter()
            _flush_alerts(cur, 1, alerts, tmp_dir)
            cur.execute("SET UNIQUE_CHECKS = 1")
            cur.execute("SET FOREIGN_KEY_CHECKS = 1")
            conn.commit()
            mark("historical", "alerts_and_commit", t0)

            # Batched indexes & foreign keys + Batch 1 validation
            t0 = time.perf_counter()
            _apply_batched_fks_and_indexes(cur)
            mark("historical", "batched_FKs_and_indexes", t0)
            t0 = time.perf_counter()
            _exec_sql_script(cur, validation_sql)
            conn.commit()
            mark("historical", "validation_b1", t0)
            hist_s = time.perf_counter() - hist_t0

            state_cache = {
                "broker_sk": broker_sk,
                "cust_cur": ca["cust_cur"],
                "acct_cur": ca["acct_cur"],
                "accts_by_cid": ca["accts_by_cid"],
                "next_cust_sk": ca["next_cust_sk"],
                "next_acct_sk": ca["next_acct_sk"],
                "old_prospects": ca["old_prospects"],
                "sec_cur": fw["sec_cur"],
                "eps_ranges": fw["eps_ranges"],
                "highs": highs,
                "lows": lows,
            }

            # Incremental Batch 2 & 3 (emit markers for concurrent VisibilityWorker)
            print("PHASE|INCREMENTAL_START", flush=True)
            inc1_t0 = time.perf_counter()
            skipped_watches += _run_incremental_batch(
                cur, dataset_dir, 2, refs, tmp_dir, timings,
                state_cache=state_cache, skip_missing_watch_symbols=skip_missing_watch_symbols,
            )
            t0 = time.perf_counter()
            _exec_sql_script(cur, validation_sql)
            conn.commit()
            mark("incremental_b2", "validation_b2", t0)
            inc1_s = mark("incremental_b2", "phase_total", inc1_t0)

            # Incremental Batch 3
            inc2_t0 = time.perf_counter()
            skipped_watches += _run_incremental_batch(
                cur, dataset_dir, 3, refs, tmp_dir, timings,
                state_cache=state_cache, skip_missing_watch_symbols=skip_missing_watch_symbols,
            )
            t0 = time.perf_counter()
            _exec_sql_script(cur, validation_sql)
            conn.commit()
            mark("incremental_b3", "validation_b3", t0)
            inc2_s = mark("incremental_b3", "phase_total", inc2_t0)
            print("PHASE|INCREMENTAL_END", flush=True)

        cur.close()
    finally:
        conn.close()

    total_s = time.perf_counter() - total_t0
    return {
        "historical_seconds": round(hist_s, 6),
        "incremental_1_seconds": round(inc1_s, 6),
        "incremental_2_seconds": round(inc2_s, 6),
        "incremental_seconds": round(inc1_s + inc2_s, 6),
        "total_load_seconds": round(total_s, 6),
        "skipped_missing_watch_rows": skipped_watches,
        "steps": timings,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sf", type=int, choices=SCALE_FACTORS, required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument(
        "--skip-missing-watch-symbols", action="store_true",
        help="skip and warn on DIGen phantom WatchHistory symbols absent from FINWIRE (e.g., SF6 GNE..GNN)",
    )
    args = parser.parse_args(argv)
    res = run_optimized_etl(
        args.sf, args.database,
        skip_missing_watch_symbols=args.skip_missing_watch_symbols,
    )
    print(
        f"OPT_DONE|sf={args.sf}|hist={res['historical_seconds']:.4f}|"
        f"inc1={res['incremental_1_seconds']:.4f}|inc2={res['incremental_2_seconds']:.4f}|"
        f"total={res['total_load_seconds']:.4f}|skipped_watches={res['skipped_missing_watch_rows']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
