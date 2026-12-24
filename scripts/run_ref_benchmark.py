"""Run the reference TPC-DI implementation across SF 3, 6, 12, 24 on native MySQL.

Leaves ref_repo/TPC-DI-main untouched by copying it to a per-run staging directory,
applying only minimal portability patches (paths, env credentials, timing hooks),
saving the exact unified diff, and recording CSV/JSON evidence plus tpcdi_audit.sql.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import hashlib
import importlib.metadata
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from scripts.benchmark_env import (
    DEFAULT_BACKUP_PATH,
    MySQLConfig,
    ResourceMonitor,
    apply_tpcds_mysql_settings,
    caffeinate_guard,
    check_and_optionally_quit_apps,
    collect_machine_metadata,
    connect_mysql,
    create_empty_database,
    database_stats,
    drop_database_if_exists,
    query_server_metadata,
    restart_mysql,
    restore_mysql_settings,
)
from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset


REF_REPO = ROOT / "ref_repo" / "TPC-DI-main"
DATA_ROOT = ROOT / "data" / "tpcdi"
RESULTS_ROOT = ROOT / "results"
TIMING_RE = re.compile(r"^TIMING\|([^|]+)\|([^|]+)\|([0-9.]+)\s*$")
REF_PRINT_TIME_RE = re.compile(r"^Time taken for ([^:]+):\s*([0-9.]+)\s*$")

CONNECTION_HEADER_PATTERN = re.compile(
    r"# Database connection details\n"
    r'host = "localhost"\n'
    r'user = "root"\n'
    r'password = "password"\n'
    r"(?:sf = 5\n)?"
    r'database = f?"tpcdi_sf(?:\{sf\}|5)"\n',
    re.MULTILINE,
)

CONNECTION_HEADER_REPLACEMENT = '''# Database connection details (injected by run_ref_benchmark.py)
import os as _os
from pathlib import Path as _Path
from urllib.parse import quote_plus as _quote_plus
host = _os.environ.get("MYSQL_HOST", "localhost")
port = int(_os.environ.get("MYSQL_PORT", "3306"))
user = _os.environ.get("MYSQL_USER", "root")
password = _os.environ.get("MYSQL_PASSWORD", "")
sf = int(_os.environ["TPCDI_SF"])
database = _os.environ["TPCDI_DB_NAME"]
_auth = _quote_plus(user) + (":" + _quote_plus(password) if password else "")
_sqla_url = f"mysql+mysqlconnector://{_auth}@{host}:{port}/{database}?allow_local_infile=true"
_my_cnf = _Path.home() / ".my.cnf"
_sqla_connect_args = {"allow_local_infile": True}
if not password and _my_cnf.is_file():
    _sqla_connect_args["option_files"] = str(_my_cnf)
'''


def _inject_step_timers(source: str, phase: str, markers: list[tuple[str, str]]) -> str:
    """Insert wall-clock timing markers around top-level section headers without altering logic."""
    helper = (
        "\nimport time as _bench_time\n"
        "_bench_step = None\n"
        "_bench_step_t0 = None\n"
        "def _bench_mark(name):\n"
        "    global _bench_step, _bench_step_t0\n"
        "    now = _bench_time.perf_counter()\n"
        "    if _bench_step is not None and _bench_step_t0 is not None:\n"
        f'        print(f"TIMING|{phase}|{{_bench_step}}|{{now - _bench_step_t0:.6f}}", flush=True)\n'
        "    _bench_step = name\n"
        "    _bench_step_t0 = now\n\n"
    )
    source = source.replace("# ## Historical Load\n", helper + "# ## Historical Load\n", 1)
    for literal, label in markers:
        if literal in source:
            source = source.replace(literal, f'_bench_mark("{label}")\n{literal}', 1)
    return source + '\n_bench_mark(None)\n'


def _patch_reference_repo(staged_dir: Path) -> str:
    """Copy REF_REPO into staged_dir and apply minimal portability patches; return unified diff."""
    if staged_dir.exists():
        shutil.rmtree(staged_dir)
    shutil.copytree(REF_REPO, staged_dir)

    diffs: list[str] = []

    def apply(rel_path: str, transform) -> None:
        target = staged_dir / rel_path
        before = target.read_text(encoding="utf-8")
        after = transform(before)
        if before == after:
            return
        target.write_text(after, encoding="utf-8")
        diffs.extend(
            difflib.unified_diff(
                before.splitlines(keepends=True),
                after.splitlines(keepends=True),
                fromfile=f"ref_repo/{rel_path}",
                tofile=f"patched/{rel_path}",
            )
        )

    def patch_util(src: str) -> str:
        return (
            "import os\n" + src.replace(
                'filepath = r"validation\\tpcdi_validation.sql"',
                'filepath = os.path.join("validation", "tpcdi_validation.sql")',
            )
        )

    def patch_audit(src: str) -> str:
        out, count = CONNECTION_HEADER_PATTERN.subn(CONNECTION_HEADER_REPLACEMENT, src, count=1)
        if count != 1:
            raise RuntimeError("Failed to patch connection header in audit.py")
        out = out.replace(
            'f"mysql+mysqlconnector://{user}:{password}@{host}/{database}?allow_local_infile=true"\n)',
            '_sqla_url,\n    connect_args=_sqla_connect_args,\n)',
        )
        out = out.replace(
            'BATCH_DIRS = [\n'
            '    "data\\\\sf5\\\\Batch1\\\\",\n'
            '    "data\\\\sf5\\\\Batch2\\\\",\n'
            '    "data\\\\sf5\\\\Batch3\\\\",\n'
            ']',
            '_data_dir = _os.path.join(_os.environ["TPCDI_DATA_ROOT"], f"sf{sf}")\n'
            'BATCH_DIRS = [\n'
            '    _os.path.join(_data_dir, f"Batch{b}") + _os.sep for b in (1, 2, 3)\n'
            ']',
        )
        out = out.replace(
            'BATCH_FILES = [\n'
            '    "data\\\\sf5\\\\Batch1_audit.csv",\n'
            '    "data\\\\sf5\\\\Batch2_audit.csv",\n'
            '    "data\\\\sf5\\\\Batch3_audit.csv",\n'
            ']',
            'BATCH_FILES = [\n'
            '    _os.path.join(_data_dir, f"Batch{b}_audit.csv") for b in (1, 2, 3)\n'
            ']',
        )
        out = out.replace(
            'r"data\\sf5\\Generator_audit.csv"',
            '_os.path.join(_data_dir, "Generator_audit.csv")',
        )
        return (
            "import time as _bench_time\n_t0 = _bench_time.perf_counter()\n"
            + out
            + '\nprint(f"TIMING|audit_load|total|{_bench_time.perf_counter() - _t0:.6f}", flush=True)\n'
        )

    def patch_historical(src: str) -> str:
        out, count = CONNECTION_HEADER_PATTERN.subn(CONNECTION_HEADER_REPLACEMENT, src, count=1)
        if count != 1:
            raise RuntimeError("Failed to patch connection header in historical.py")
        out = out.replace(
            'f"mysql+mysqlconnector://{user}:{password}@{host}/{database}?allow_local_infile=true"\n)',
            '_sqla_url,\n    connect_args=_sqla_connect_args,\n)',
        )
        out = out.replace(
            'with open("scripts\\\\preparation.sql") as f:',
            'with open(_os.path.join("scripts", "preparation.sql")) as f:',
        )
        out = out.replace(
            'DATA_DIR = f"data\\\\sf{sf}\\\\Batch{BATCH_ID}\\\\"',
            'DATA_DIR = _os.path.join(_os.environ["TPCDI_DATA_ROOT"], f"sf{sf}", f"Batch{BATCH_ID}") + _os.sep',
        )
        out = out.replace(
            "LOAD DATA LOCAL INFILE 'E:\\\\\\\\Documents\\\\\\\\BDMA\\\\\\\\ULB\\\\\\\\Data Warehouses\\\\\\\\tpc-di\\\\\\\\TPC-DI\\\\\\\\data\\\\\\\\sf{sf}\\\\\\\\Batch1\\\\\\\\HoldingHistory.txt'",
            "LOAD DATA LOCAL INFILE '{DATA_DIR}HoldingHistory.txt'",
        )
        out = out.replace(
            'filepath = r"scripts\\fk.sql"',
            'filepath = _os.path.join("scripts", "fk.sql")',
        )
        out = out.replace(
            "    LINES TERMINATED BY '\\n'\n    (HH_H_T_ID, HH_T_ID, HH_BEFORE_QTY, HH_AFTER_QTY)",
            "    LINES TERMINATED BY '\\r\\n'\n    (HH_H_T_ID, HH_T_ID, HH_BEFORE_QTY, HH_AFTER_QTY)",
        )
        # pandas 2.2 compat: combining dtype="str" with parse_dates turns timestamps
        # into stringified epoch nanoseconds; drop redundant str dtype entries.
        for col in ("T_DTS", "TH_DTS", "CT_DTS", "DM_DATE", "W_DTS"):
            out = re.sub(rf'"{col}":\s*"str",\s*', "", out)
        # pandas 2.2 compat: NULL SPrating produces float NaN in str.startswith(),
        # causing unary ~ to raise TypeError on SF12; line below resets invalid rows to pd.NA.
        out = out.replace(
            'dimCompany["isLowGrade"] = ~df_cmp["SPrating"].str.startswith(("A", "BBB"))',
            'dimCompany["isLowGrade"] = ~df_cmp["SPrating"].fillna("").str.startswith(("A", "BBB"))',
        )
        # Bug fix in reference load_financial(): mirror load_security()'s deduplication
        # when one FINWIRE file matches multiple SCD2 versions of a company.
        out = out.replace(
            '            sk_id_map = pd.read_sql_query(query_id, engine).set_index("CompanyID")[\n'
            '                "SK_CompanyID"\n'
            '            ]\n'
            '            financial_df.loc[df_fin_id.index, "SK_CompanyID"] = (',
            '            sk_id_map = pd.read_sql_query(query_id, engine).set_index("CompanyID")[\n'
            '                "SK_CompanyID"\n'
            '            ]\n'
            '            sk_id_map = sk_id_map[~sk_id_map.index.duplicated(keep="last")]\n'
            '            financial_df.loc[df_fin_id.index, "SK_CompanyID"] = (',
        )
        out = out.replace(
            '            sk_name_map = pd.read_sql_query(query_name, engine).set_index("Name")[\n'
            '                "SK_CompanyID"\n'
            '            ]\n'
            '            financial_df.loc[df_fin_name.index, "SK_CompanyID"] = df_fin_name[',
            '            sk_name_map = pd.read_sql_query(query_name, engine).set_index("Name")[\n'
            '                "SK_CompanyID"\n'
            '            ]\n'
            '            sk_name_map = sk_name_map[~sk_name_map.index.duplicated(keep="last")]\n'
            '            financial_df.loc[df_fin_name.index, "SK_CompanyID"] = df_fin_name[',
        )
        markers = [
            ("# ### dimDate", "dimDate"),
            ("# ### dimTime", "dimTime"),
            ("# ### Industry", "Industry"),
            ("# ### StatusType", "StatusType"),
            ("# ### TradeType", "TradeType"),
            ("# ### TaxRate", "TaxRate"),
            ("# ### dimBroker", "dimBroker"),
            ("# ### dimCompany", "dimCompany"),
            ("# ### Financial", "Financial"),
            ("# ### dimSecurity", "dimSecurity"),
            ("# ### Prospect", "Prospect"),
            ("# ### dimCustomer", "dimCustomer"),
            ("# ### dimAccount", "dimAccount"),
            ("# ### dimTrade", "dimTrade"),
            ("# ### FactCashBalances", "FactCashBalances"),
            ("# ### FactHoldings", "FactHoldings"),
            ("# ### FactMarketHistory", "FactMarketHistory"),
            ("# ### FactWatches", "FactWatches"),
            ("# ### Batch Validation", "ForeignKeys_and_BatchValidation"),
        ]
        out = _inject_step_timers(out, "historical", markers)
        return out

    def patch_incremental(src: str) -> str:
        out, count = CONNECTION_HEADER_PATTERN.subn(CONNECTION_HEADER_REPLACEMENT, src, count=1)
        if count != 1:
            raise RuntimeError("Failed to patch connection header in incremental.py")
        out = out.replace(
            'f"mysql+mysqlconnector://{user}:{password}@{host}/{database}?allow_local_infile=true"\n)',
            '_sqla_url,\n    connect_args=_sqla_connect_args,\n)',
        )
        out = out.replace(
            'DATA_DIR = f"data\\\\sf{sf}\\\\Batch{BATCH_ID}\\\\"',
            'DATA_DIR = _os.path.join(_os.environ["TPCDI_DATA_ROOT"], f"sf{sf}", f"Batch{BATCH_ID}") + _os.sep',
        )
        out = out.replace(
            "LOAD DATA LOCAL INFILE 'E:\\\\\\\\Documents\\\\\\\\BDMA\\\\\\\\ULB\\\\\\\\Data Warehouses\\\\\\\\tpc-di\\\\\\\\TPC-DI\\\\\\\\data\\\\\\\\sf{sf}\\\\\\\\Batch{BATCH_ID}\\\\\\\\HoldingHistory.txt'",
            "LOAD DATA LOCAL INFILE '{DATA_DIR}HoldingHistory.txt'",
        )
        out = out.replace(
            "    LINES TERMINATED BY '\\n'\n        (CDC_FLAG, CDC_DSN, HH_H_T_ID, HH_T_ID, HH_BEFORE_QTY, HH_AFTER_QTY)",
            "    LINES TERMINATED BY '\\r\\n'\n        (CDC_FLAG, CDC_DSN, HH_H_T_ID, HH_T_ID, HH_BEFORE_QTY, HH_AFTER_QTY)",
        )
        # Case-sensitivity compat on macOS lower_case_table_names=2: SQLAlchemy
        # reflect(only=["prospect"]) fails when the table was created as Prospect.
        out = out.replace(
            'prospect_df = pd.read_sql_table("prospect", con=engine)',
            'prospect_df = pd.read_sql_query("SELECT * FROM Prospect", con=engine)',
        )
        # Portability fix for apostrophes in customer/address strings (e.g., SF24 "O'HEARN").
        # Leaves reference address2 = address1.upper() bug untouched.
        out = out.replace(
            "        query = f\"\"\"SELECT AgencyID, CreditRating, NetWorth, MarketingNameplate FROM Prospect\n"
            "        WHERE UPPER(FirstName) = '{first_name}' AND UPPER(LastName) = '{last_name}'\"\"\"\n"
            "        if pd.isna(row[\"AddressLine1\"]):\n"
            "            query += \" AND AddressLine1 IS NULL\"\n"
            "        else:\n"
            "            query += f\" AND UPPER(AddressLine1) = '{address1}'\"\n"
            "        if pd.isna(row[\"AddressLine2\"]):\n"
            "            query += \" AND AddressLine2 IS NULL\"\n"
            "        else:\n"
            "            query += f\" AND UPPER(AddressLine2) = '{address2}'\"\n"
            "        if pd.isna(row[\"PostalCode\"]):\n"
            "            query += \" AND PostalCode IS NULL;\"\n"
            "        else:\n"
            "            query += f\" AND UPPER(PostalCode) = '{postcode}';\"",
            "        _fn_q = first_name.replace(\"'\", \"''\")\n"
            "        _ln_q = last_name.replace(\"'\", \"''\")\n"
            "        _a1_q = address1.replace(\"'\", \"''\") if not pd.isna(address1) else address1\n"
            "        _a2_q = address2.replace(\"'\", \"''\") if not pd.isna(address2) else address2\n"
            "        _pc_q = postcode.replace(\"'\", \"''\") if not pd.isna(postcode) else postcode\n"
            "        query = f\"\"\"SELECT AgencyID, CreditRating, NetWorth, MarketingNameplate FROM Prospect\n"
            "        WHERE UPPER(FirstName) = '{_fn_q}' AND UPPER(LastName) = '{_ln_q}'\"\"\"\n"
            "        if pd.isna(row[\"AddressLine1\"]):\n"
            "            query += \" AND AddressLine1 IS NULL\"\n"
            "        else:\n"
            "            query += f\" AND UPPER(AddressLine1) = '{_a1_q}'\"\n"
            "        if pd.isna(row[\"AddressLine2\"]):\n"
            "            query += \" AND AddressLine2 IS NULL\"\n"
            "        else:\n"
            "            query += f\" AND UPPER(AddressLine2) = '{_a2_q}'\"\n"
            "        if pd.isna(row[\"PostalCode\"]):\n"
            "            query += \" AND PostalCode IS NULL;\"\n"
            "        else:\n"
            "            query += f\" AND UPPER(PostalCode) = '{_pc_q}';\"",
        )
        # DIGen 1.1.0 SF6 emits phantom WatchHistory symbols absent from FINWIRE (GNE..GNN),
        # causing NaN SK_SecurityID to be interpolated as SQL identifier `nan`.
        out = out.replace(
            "    def update_or_insert(row):\n"
            "        with engine.connect() as connection:\n",
            "    def update_or_insert(row):\n"
            "        if pd.isna(row[\"SK_SecurityID\"]) or pd.isna(row[\"SK_CustomerID\"]):\n"
            "            print(f\"WARNING|FactWatches|skipped_missing_sk|C_ID={row['W_C_ID']}|SYMB={row['W_S_SYMB']}\", flush=True)\n"
            "            return\n"
            "        with engine.connect() as connection:\n",
            1,
        )
        # Copy-paste crash fix in reference incremental.py: invalid_dobs block referenced
        # invalid_tiers (whose CustomerID column was already dropped), crashing SF12/SF24 B3.
        out = out.replace(
            '        invalid_dobs["MessageData"] = (\n'
            '            "C_ID = "\n'
            '            + invalid_tiers["CustomerID"].astype(str)\n'
            '            + ", C_DOB = "\n'
            '            + invalid_tiers["DOB"].astype(str)\n'
            '        )',
            '        invalid_dobs["MessageData"] = (\n'
            '            "C_ID = "\n'
            '            + invalid_dobs["CustomerID"].astype(str)\n'
            '            + ", C_DOB = "\n'
            '            + invalid_dobs["DOB"].astype(str)\n'
            '        )',
        )
        # Ensure thread exceptions propagate as a nonzero exit code instead of silently exiting 0.
        out = out.replace(
            "    # Create threads for both tasks\n"
            "    load_thread = threading.Thread(target=run_incremental_phase)",
            "    _thread_errors = []\n"
            "    def _run_incremental_checked():\n"
            "        try:\n"
            "            run_incremental_phase()\n"
            "        except BaseException as _exc:\n"
            "            _thread_errors.append(_exc)\n"
            "            raise\n"
            "    # Create threads for both tasks\n"
            "    load_thread = threading.Thread(target=_run_incremental_checked)",
            1,
        )
        out = out.replace(
            "    # Wait for the threads to finish\n"
            "    load_thread.join()",
            "    # Wait for the threads to finish\n"
            "    load_thread.join()\n"
            "    if _thread_errors:\n"
            "        raise _thread_errors[0]",
            1,
        )
        # pandas 2.2 compat: drop redundant str dtype entries on parse_dates columns.
        for col in ("C_DOB", "T_DTS", "CT_DTS", "W_DTS", "DM_DATE"):
            out = re.sub(rf'"{col}":\s*"str",\s*', "", out)
        helper = (
            "    import time as _bt\n"
            "    _bs = [None, None]\n"
            "    def _bm(name):\n"
            "        now = _bt.perf_counter()\n"
            "        if _bs[0] is not None:\n"
            '            print(f"TIMING|incremental_b{BATCH_ID}|{_bs[0]}|{now - _bs[1]:.6f}", flush=True)\n'
            "        _bs[0], _bs[1] = name, now\n"
        )
        anchor = "    # ### dimCustomer & Prospect\n"
        if anchor not in out:
            raise RuntimeError("Anchor not found in incremental.py")
        out = out.replace(anchor, helper + anchor, 1)
        inc_markers = [
            ("    # #### dimCustomer", "dimCustomer_parse"),
            ("    # #### Prospect", "Prospect_parse"),
            ("    # #### Update Both", "dimCustomer_Prospect_load"),
            ("    # ### dimAccount", "dimAccount"),
            ("    # ### dimTrade", "dimTrade"),
            ("    # ### FactCashBalances", "FactCashBalances"),
            ("    # ### FactHoldings", "FactHoldings"),
            ("    # ### FactWatches", "FactWatches"),
            ("    # ### FactMarketHistory", "FactMarketHistory"),
        ]
        for literal, label in inc_markers:
            if literal in out:
                out = out.replace(literal, f'    _bm("{label}")\n{literal}', 1)
        end_anchor = "def run_incremental_phase():"
        out = out.replace(end_anchor, "    _bm(None)\n\n\n" + end_anchor, 1)
        # Ensure scripts/util import works cleanly and flush output.
        out = out.replace(
            '        "Finished incremental load 1 at {}. Took {} seconds".format(',
            '        "TIMING|incremental_b2|phase_total|{:.6f}".format((end_time - start_time).total_seconds()),\n'
            '        flush=True,\n    )\n'
            '    print(\n'
            '        "Finished incremental load 1 at {}. Took {} seconds".format(',
            1,
        )
        out = out.replace(
            '        "Finished incremental load 2 at {}. Took {} seconds".format(',
            '        "TIMING|incremental_b3|phase_total|{:.6f}".format((end_time - start_time).total_seconds()),\n'
            '        flush=True,\n    )\n'
            '    print(\n'
            '        "Finished incremental load 2 at {}. Took {} seconds".format(',
            1,
        )
        return out

    apply("scripts/util.py", patch_util)
    apply("scripts/audit.py", patch_audit)
    apply("scripts/historical.py", patch_historical)
    apply("scripts/incremental.py", patch_incremental)
    return "".join(diffs)


def _source_counts(sf: int) -> dict[int, int]:
    report = (DATA_ROOT / f"sf{sf}" / "digen_report.txt").read_text(encoding="utf-8")
    counts = {}
    for batch, count in re.findall(
        r"^.*TotalRecords for Batch([123]):\s*([0-9]+)\s*$", report, re.MULTILINE
    ):
        counts[int(batch)] = int(count)
    if set(counts) != {1, 2, 3}:
        raise ValueError(f"SF{sf}: invalid digen_report.txt totals: {counts}")
    return counts


def _run_phase_subprocess(
    module: str,
    cwd: Path,
    env: dict[str, str],
    log_path: Path,
    timeout_sec: int,
    visibility_worker=None,
) -> dict:
    cmd = [sys.executable, "-u", "-m", module]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    step_timings: list[dict] = []
    status = "completed"
    error = ""
    returncode = None
    saw_traceback = False
    vis_summary = None
    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        monitor = ResourceMonitor(target_pid=proc.pid, interval=0.5)
        monitor.start()
        if visibility_worker is not None:
            visibility_worker.start(wait_initial=False)
        try:
            assert proc.stdout is not None
            deadline = (time.monotonic() + timeout_sec) if timeout_sec > 0 else None
            for line in proc.stdout:
                log_file.write(line)
                log_file.flush()
                stripped = line.strip()
                if "Exception in thread" in line or "Traceback (most recent call last)" in line:
                    saw_traceback = True
                m = TIMING_RE.match(stripped)
                if m:
                    step_timings.append({
                        "phase": m.group(1),
                        "step": m.group(2),
                        "seconds": float(m.group(3)),
                    })
                elif stripped.startswith("WARNING|"):
                    print(f"    [{module}] {stripped}", flush=True)
                elif REF_PRINT_TIME_RE.match(stripped):
                    m2 = REF_PRINT_TIME_RE.match(stripped)
                    assert m2 is not None
                    print(f"    [{module}] {m2.group(1)}: {float(m2.group(2)):.2f}s", flush=True)
                if deadline is not None and time.monotonic() > deadline:
                    proc.kill()
                    raise subprocess.TimeoutExpired(cmd, timeout_sec)
            wait_left = max(1, int(deadline - time.monotonic())) if deadline is not None else None
            returncode = proc.wait(timeout=wait_left)
            if returncode != 0:
                status = "failed"
                error = f"{module} exited with status {returncode}; see {log_path.name}"
            elif saw_traceback:
                status = "failed"
                error = f"{module} emitted an unhandled traceback/thread exception; see {log_path.name}"
        except subprocess.TimeoutExpired:
            status = "timeout"
            error = f"{module} exceeded timeout ({timeout_sec}s); see {log_path.name}"
            proc.kill()
            proc.wait(timeout=10)
        except Exception as exc:
            status = "failed"
            error = f"{module} raised {type(exc).__name__}: {exc}"
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        finally:
            if visibility_worker is not None:
                vis_summary = visibility_worker.stop(run_final_v1=True)
            res = monitor.stop()
    elapsed = time.perf_counter() - t0
    return {
        "module": module,
        "status": status,
        "returncode": returncode,
        "elapsed_seconds": round(elapsed, 6),
        "error": error,
        "resources": res,
        "steps": step_timings,
        "visibility": vis_summary,
    }


def _prepare_mysql_audit_sql(audit_sql: str) -> str:
    """Adapt DB2-isms and MySQL correlated-subquery fan-out in tpcdi_audit.sql.

    1. Fix DB2 `Date-1 day` -> `DATE_SUB(Date, INTERVAL 1 DAY)`.
    2. Materialize `from Audit a where BatchID in (...)` and `FROM Audit a JOIN ...`
       as distinct batch IDs so MySQL does not re-execute full table scans once per
       Audit row (1,402x!).
    3. Use a clean batch set (0,1,2,3) for the DImessages validation report count check.
    """
    out = audit_sql.replace("Date-1 day", "DATE_SUB(Date, INTERVAL 1 DAY)")
    out = re.sub(
        r"from\s+Audit\s+a\s+where\s+BatchID\s+in\s*\(\s*1\s*,\s*2\s*,\s*3\s*\)",
        "from (select 1 as BatchID union all select 2 union all select 3) a",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"from\s+Audit\s+a\s+where\s+BatchID\s+in\s*\(\s*2\s*,\s*3\s*\)",
        "from (select 2 as BatchID union all select 3) a",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"from\s+Audit\s+a\s+where\s+BatchID\s+in\s*\(\s*1\s*\)",
        "from (select 1 as BatchID) a",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"FROM\s+Audit\s+a(\s+(?:LEFT|RIGHT)?\s*JOIN\b)",
        r"FROM (SELECT 1 AS BatchID UNION ALL SELECT 2 UNION ALL SELECT 3) a\1",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"from\s+DImessages\s+a\b",
        "from (select distinct BatchID from DImessages) a",
        out,
        flags=re.IGNORECASE,
    )
    return out


def run_tpcdi_audit(
    config: MySQLConfig,
    db_name: str,
    out_csv: Path,
    timeout_sec: int = 0,
) -> dict:
    """Execute validation/tpcdi_audit.sql with MySQL portability transforms (0 = no timeout)."""
    raw_sql = (REF_REPO / "validation" / "tpcdi_audit.sql").read_text(encoding="utf-8")
    audit_sql = _prepare_mysql_audit_sql(raw_sql)
    conn = connect_mysql(config, database=db_name, retries=10, delay=1.0)
    try:
        cur = conn.cursor()
        cur.execute("SET SESSION sql_mode = CONCAT(@@sql_mode, ',PIPES_AS_CONCAT')")
        max_ms = int(timeout_sec * 1000) if timeout_sec > 0 else 0
        cur.execute(f"SET SESSION max_execution_time = {max_ms}")
        cur.execute(audit_sql)
        headers = [desc[0] for desc in cur.description] if cur.description else []
        rows = cur.fetchall()
        cur.close()
    finally:
        conn.close()

    with out_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)

    result_idx = headers.index("Result") if "Result" in headers else 2
    ok = sum(1 for r in rows if str(r[result_idx]).strip().upper() == "OK")
    failed = len(rows) - ok
    return {"total": len(rows), "ok": ok, "failed": failed, "csv": str(out_csv.name)}


def _pcr_elapsed(config: MySQLConfig, db_name: str) -> dict:
    conn = connect_mysql(config, database=db_name, retries=5, delay=1.0)
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT BatchID, MessageDateAndTime FROM DImessages "
            "WHERE MessageType = 'PCR' ORDER BY BatchID, MessageDateAndTime"
        )
        rows = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    ts = {int(b): dt for b, dt in rows}
    if not {0, 1, 2, 3}.issubset(ts):
        return {"pcr_available": False, "raw": [(int(b), str(dt)) for b, dt in rows]}
    e_h = (ts[1] - ts[0]).total_seconds()
    e_i1 = (ts[2] - ts[1]).total_seconds()
    e_i2 = (ts[3] - ts[2]).total_seconds()
    return {
        "pcr_available": True,
        "timestamps": {str(k): v.isoformat() for k, v in sorted(ts.items())},
        "pcr_hist_sec": e_h,
        "pcr_inc1_sec": e_i1,
        "pcr_inc2_sec": e_i2,
    }


def ensure_audit_indexes(config: MySQLConfig, db_name: str) -> None:
    """Post-timing helper: index DImessages and Audit so tpcdi_audit.sql completes on baseline DBs."""
    conn = connect_mysql(config, database=db_name, retries=5, delay=1.0)
    try:
        cur = conn.cursor()
        for table, idx_name, ddl in (
            ("DImessages", "idx_batchid", "ALTER TABLE DImessages ADD INDEX idx_batchid (BatchID)"),
            ("DImessages", "idx_messagesource", "ALTER TABLE DImessages ADD INDEX idx_messagesource (MessageSource(30))"),
            ("DImessages", "idx_messagetype", "ALTER TABLE DImessages ADD INDEX idx_messagetype (MessageType(12))"),
            ("Audit", "idx_audit_lookup", "ALTER TABLE Audit ADD INDEX idx_audit_lookup (DataSet, BatchID, Attribute, Date)"),
        ):
            cur.execute(
                "SELECT COUNT(*) FROM information_schema.STATISTICS "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND INDEX_NAME = %s",
                (db_name, table, idx_name),
            )
            if int(cur.fetchone()[0]) == 0:
                cur.execute(ddl)
        conn.commit()
        cur.close()
    finally:
        conn.close()


def _write_summary_csv(path: Path, records: list[dict]) -> None:
    fields = (
        "sf", "pipeline", "status", "database",
        "dataset_size_mb", "db_total_mb",
        "batch1_rows", "batch2_rows", "batch3_rows",
        "historical_seconds", "incremental_seconds",
        "incremental_1_seconds", "incremental_2_seconds",
        "audit_load_seconds", "total_load_seconds",
        "derived_rps", "peak_python_rss_mb", "peak_mysqld_rss_mb",
        "min_available_ram_mb", "avg_system_cpu_pct",
        "mysql_restart_seconds",
        "visibility_queries", "visibility_deadlocks", "visibility_retries",
        "visibility_max_gap_s", "visibility_errors",
        "total_cpu_seconds", "python_cpu_seconds", "mysqld_cpu_seconds",
        "ram_gib_seconds", "ssd_mb_written", "ssd_mb_read", "redo_mb_written",
        "ssd_write_bytes_per_row", "rows_per_cpu_second",
        "est_energy_kj", "est_energy_wh", "est_co2e_g", "rows_per_est_joule",
        "audit_total", "audit_ok", "audit_failed",
        "error",
    )
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for rec in records:
            writer.writerow({k: rec.get(k, "") for k in fields})


def _write_steps_csv(path: Path, steps: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=("phase", "step", "seconds"))
        writer.writeheader()
        writer.writerows(steps)


def _dir_size_mb(path: Path) -> float:
    total = sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return round(total / (1024**2), 2)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sf", type=int, nargs="+", choices=SCALE_FACTORS, default=list(SCALE_FACTORS),
        help="scale factors to benchmark (default: 3 6 12 24)",
    )
    parser.add_argument("--tag", default="ref_baseline", help="label prefix for outputs")
    parser.add_argument("--timeout-sec", type=int, default=7200, help="per-phase timeout (seconds)")
    parser.add_argument("--no-restart", action="store_true", help="skip restarting MySQL before each SF")
    parser.add_argument("--no-mysql-tuning", action="store_true", help="skip applying TPC-DS SET PERSIST tuning")
    parser.add_argument("--keep-mysql-tuning", action="store_true", help="do not restore MySQL vars on exit")
    parser.add_argument("--no-caffeinate", action="store_true", help="disable caffeinate sleep guard")
    parser.add_argument("--drop-temp-db", action="store_true", help="drop benchmark DB after audit/stats")
    parser.add_argument(
        "--quit-apps", nargs="*", default=None,
        help="optional allowlist of non-protected GUI apps to quit before benchmarking",
    )
    parser.add_argument("--output-dir", type=Path, default=None, help="override results directory")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    config = MySQLConfig.from_env()
    run_dir = args.output_dir or (RESULTS_ROOT / f"{args.tag}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}")
    run_dir.mkdir(parents=True, exist_ok=True)
    logs_dir = run_dir / "logs"
    logs_dir.mkdir(exist_ok=True)
    staged_dir = run_dir / "ref_patched"

    print(f"=== Reference TPC-DI Benchmark ({args.tag}) ===", flush=True)
    print(f"Scale factors: {args.sf}", flush=True)
    print(f"Results dir:   {run_dir}", flush=True)

    diff_text = _patch_reference_repo(staged_dir)
    (run_dir / "portability.diff").write_text(diff_text, encoding="utf-8")

    app_info = check_and_optionally_quit_apps(args.quit_apps)
    if app_info["heavy_apps_detected"]:
        print(
            f"[WARN] Heavy GUI apps currently running (close them manually for cleaner timings): "
            f"{', '.join(app_info['heavy_apps_detected'])}",
            flush=True,
        )

    orig_vars = {}
    applied_vars = []
    manifest = {
        "kind": "tpcdi-ref-baseline-v1",
        "tag": args.tag,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "scale_factors": args.sf,
        "machine": collect_machine_metadata(),
        "apps": app_info,
        "python_packages": sorted(
            f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions()
        ),
        "mysql_restart_between_sf": not args.no_restart,
        "tpcds_mysql_tuning": not args.no_mysql_tuning,
        "visibility_queries_enabled": False,
        "notes": [
            "ref_repo/TPC-DI-main kept unmodified; portability.diff records runtime patches.",
            "MySQL restarted between scale factors to flush InnoDB buffer pool and undo/redo state.",
            "macOS OS page cache is not purged (requires sudo purge); documented as a limitation.",
            "Visibility queries remain commented out in incremental.py as shipped.",
        ],
    }

    records: list[dict] = []
    summary_csv = run_dir / f"{args.tag}_summary.csv"

    with caffeinate_guard(enabled=not args.no_caffeinate) as caff:
        manifest["caffeinate"] = caff
        try:
            if not args.no_mysql_tuning:
                print("[*] Applying TPC-DS MySQL RAM/InnoDB settings via SET PERSIST...", flush=True)
                orig_vars, applied_vars = apply_tpcds_mysql_settings(config, DEFAULT_BACKUP_PATH)
                manifest["mysql_vars_original"] = orig_vars
                manifest["mysql_vars_applied"] = applied_vars
                if args.no_restart:
                    restart_mysql(config)
            manifest["mysql_vars_active"] = query_server_metadata(config)
            (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")

            for sf in args.sf:
                print(f"\n========== SF{sf} ==========", flush=True)
                rec: dict = {
                    "sf": sf,
                    "pipeline": args.tag,
                    "status": "in_progress",
                    "database": "",
                }
                records.append(rec)
                try:
                    dataset_dir = DATA_ROOT / f"sf{sf}"
                    validate_dataset(dataset_dir, sf)
                    counts = _source_counts(sf)
                    rec["dataset_size_mb"] = _dir_size_mb(dataset_dir)
                    rec["batch1_rows"] = counts[1]
                    rec["batch2_rows"] = counts[2]
                    rec["batch3_rows"] = counts[3]

                    restart_sec = 0.0
                    if not args.no_restart:
                        print(f"[*] Restarting Homebrew MySQL for cold cache before SF{sf}...", flush=True)
                        restart_sec = restart_mysql(config)
                        print(f"    MySQL ready in {restart_sec:.2f}s", flush=True)
                    rec["mysql_restart_seconds"] = round(restart_sec, 3)

                    db_name = f"tpcdi_ref_sf{sf}_{uuid4().hex[:8]}"
                    create_empty_database(config, db_name)
                    rec["database"] = db_name
                    print(f"[*] Created fresh database: {db_name}", flush=True)

                    sub_env = os.environ.copy()
                    sub_env.update({
                        "MYSQL_HOST": config.host,
                        "MYSQL_PORT": str(config.port),
                        "MYSQL_USER": config.user,
                        "MYSQL_PASSWORD": config.password,
                        "TPCDI_SF": str(sf),
                        "TPCDI_DB_NAME": db_name,
                        "TPCDI_DATA_ROOT": str(DATA_ROOT),
                        "PYTHONUNBUFFERED": "1",
                        "TQDM_DISABLE": "1",
                    })

                    all_steps: list[dict] = []
                    phase_results: dict[str, dict] = {}
                    for phase_name, module_name in (
                        ("historical", "scripts.historical"),
                        ("incremental", "scripts.incremental"),
                        ("audit_load", "scripts.audit"),
                    ):
                        print(f"[*] Running {module_name} for SF{sf}...", flush=True)
                        res = _run_phase_subprocess(
                            module_name,
                            staged_dir,
                            sub_env,
                            logs_dir / f"sf{sf}_{phase_name}.log",
                            args.timeout_sec,
                        )
                        phase_results[phase_name] = res
                        all_steps.extend(res["steps"])
                        print(
                            f"    -> {phase_name}: {res['status']} in {res['elapsed_seconds']:.2f}s "
                            f"(py RSS {res['resources']['peak_python_rss_mb']:.1f} MB, "
                            f"mysqld RSS {res['resources']['peak_mysqld_rss_mb']:.1f} MB)",
                            flush=True,
                        )
                        if res["status"] != "completed":
                            raise RuntimeError(res["error"])

                    _write_steps_csv(run_dir / f"{args.tag}_sf{sf}.csv", all_steps)

                    hist_s = phase_results["historical"]["elapsed_seconds"]
                    inc_s = phase_results["incremental"]["elapsed_seconds"]
                    audit_s = phase_results["audit_load"]["elapsed_seconds"]
                    inc1_s = next(
                        (s["seconds"] for s in all_steps if s["phase"] == "incremental_b2" and s["step"] == "phase_total"),
                        "",
                    )
                    inc2_s = next(
                        (s["seconds"] for s in all_steps if s["phase"] == "incremental_b3" and s["step"] == "phase_total"),
                        "",
                    )
                    rec["historical_seconds"] = round(hist_s, 4)
                    rec["incremental_seconds"] = round(inc_s, 4)
                    rec["incremental_1_seconds"] = round(inc1_s, 4) if isinstance(inc1_s, float) else ""
                    rec["incremental_2_seconds"] = round(inc2_s, 4) if isinstance(inc2_s, float) else ""
                    rec["audit_load_seconds"] = round(audit_s, 4)
                    rec["total_load_seconds"] = round(hist_s + inc_s + audit_s, 4)

                    if isinstance(inc1_s, float) and isinstance(inc2_s, float) and hist_s > 0:
                        t_h = counts[1] / hist_s
                        t_i1 = counts[2] / max(inc1_s, 1800.0)
                        t_i2 = counts[3] / max(inc2_s, 1800.0)
                        rec["derived_rps"] = math.trunc(math.sqrt(t_h * min(t_i1, t_i2)))

                    rec["peak_python_rss_mb"] = max(r["resources"]["peak_python_rss_mb"] for r in phase_results.values())
                    rec["peak_mysqld_rss_mb"] = max(r["resources"]["peak_mysqld_rss_mb"] for r in phase_results.values())
                    min_rams = [
                        r["resources"]["min_available_ram_mb"]
                        for r in phase_results.values()
                        if r["resources"]["min_available_ram_mb"] is not None
                    ]
                    rec["min_available_ram_mb"] = min(min_rams) if min_rams else ""
                    rec["avg_system_cpu_pct"] = round(
                        sum(r["resources"]["avg_system_cpu_pct"] for r in phase_results.values()) / len(phase_results), 2
                    )

                    stats = database_stats(config, db_name)
                    rec["db_total_mb"] = stats["total_db_mb"]
                    pcr = _pcr_elapsed(config, db_name)
                    (run_dir / f"{args.tag}_sf{sf}_details.json").write_text(
                        json.dumps({"phases": phase_results, "db_stats": stats, "pcr": pcr}, indent=2, default=str) + "\n",
                        encoding="utf-8",
                    )

                    print(f"[*] Running validation/tpcdi_audit.sql on {db_name}...", flush=True)
                    try:
                        audit_res = run_tpcdi_audit(
                            config, db_name, run_dir / f"{args.tag}_audit_sf{sf}.csv"
                        )
                        rec["audit_total"] = audit_res["total"]
                        rec["audit_ok"] = audit_res["ok"]
                        rec["audit_failed"] = audit_res["failed"]
                        print(f"    -> Audit: {audit_res['ok']}/{audit_res['total']} OK ({audit_res['failed']} non-OK)", flush=True)
                    except Exception as exc:
                        rec["audit_total"] = ""
                        rec["audit_ok"] = ""
                        rec["audit_failed"] = ""
                        rec["error"] = f"audit_sql_error: {exc}"
                        print(f"    [WARN] tpcdi_audit.sql failed: {exc}", flush=True)

                    rec["status"] = "completed"
                    if args.drop_temp_db:
                        drop_database_if_exists(config, db_name)
                        print(f"[*] Dropped temp DB: {db_name}", flush=True)
                except Exception as exc:
                    rec["status"] = "failed"
                    rec["error"] = str(exc)
                    print(f"[ERROR] SF{sf} failed: {exc}", file=sys.stderr, flush=True)
                finally:
                    _write_summary_csv(summary_csv, records)
        finally:
            if not args.no_mysql_tuning and not args.keep_mysql_tuning:
                print("\n[*] Restoring original MySQL settings...", flush=True)
                restored = restore_mysql_settings(config, DEFAULT_BACKUP_PATH, restart=True)
                manifest["mysql_vars_restored"] = restored
            manifest["finished_utc"] = datetime.now(timezone.utc).isoformat()
            (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")

    print(f"\nSummary CSV: {summary_csv}", flush=True)
    return int(any(r["status"] != "completed" for r in records))


if __name__ == "__main__":
    raise SystemExit(main())
