"""Unified overnight TPC-DI benchmark runner: reference baseline vs optimized pipeline.

Runs BOTH:
  1. Reference baseline (ref_repo/TPC-DI-main with minimal portability fixes; untouched repo)
  2. Optimized pipeline (scripts/optimized_tpcdi.py)
across SF 3, 6, 12, and 24 on native Homebrew MySQL with identical experimental controls:
  - caffeinate -dimsu sleep guard
  - Shared 6 GiB InnoDB buffer pool (matching TPC-DS Group A) + 512 MiB tmp tables,
    flush_log=2, local_infile=1 (original MySQL variables backed up and restored on exit)
  - Heavy GUI app check/warning (never force-quits protected apps)
  - Clean Homebrew MySQL restart before every (pipeline, SF) run for cold InnoDB state
  - Deadlock-safe concurrent VisibilityWorker (READ COMMITTED + READ ONLY snapshot)
    active during incremental updates for BOTH baseline and optimized runs
  - Post-timing audit indexes on baseline DBs so tpcdi_audit.sql completes without altering
    baseline ETL logic or timings
  - Measured + modeled sustainability telemetry (CPU-s, RAM GiB-s, InnoDB SSD writes/reads,
    redo bytes, auxiliary battery context, estimated energy kJ/Wh and CO2e)
  - Incremental CSV writes + side-by-side comparison & sustainability CSVs + PNG charts
"""

from __future__ import annotations

import argparse
import csv
import importlib.metadata
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from scripts.benchmark_env import (
    DEFAULT_BACKUP_PATH,
    DEFAULT_BUFFER_POOL_GIB,
    MySQLConfig,
    ResourceMonitor,
    apply_tpcds_mysql_settings,
    caffeinate_guard,
    check_and_optionally_quit_apps,
    collect_machine_metadata,
    create_empty_database,
    database_stats,
    drop_database_if_exists,
    query_server_metadata,
    restart_mysql,
    restore_mysql_settings,
)
from scripts.generate_data import ROOT, SCALE_FACTORS, validate_dataset
from scripts.run_ref_benchmark import (
    DATA_ROOT,
    RESULTS_ROOT,
    TIMING_RE,
    _dir_size_mb,
    _patch_reference_repo,
    _pcr_elapsed,
    _run_phase_subprocess,
    _source_counts,
    _write_steps_csv,
    _write_summary_csv,
    ensure_audit_indexes,
    run_tpcdi_audit,
)
from scripts.sustainability import (
    DEFAULT_CARBON_GCO2_PER_KWH,
    DEFAULT_CPU_ACTIVE_WATTS,
    DEFAULT_IDLE_WATTS,
    SustainabilityParams,
    compute_sustainability_metrics,
    diff_mysql_status,
    snapshot_host_power,
    snapshot_mysql_status,
)
from scripts.visibility_worker import VisibilityWorker


def _apply_sust_fields(rec: dict, sust: dict) -> None:
    for k in (
        "total_cpu_seconds", "python_cpu_seconds", "mysqld_cpu_seconds",
        "ram_gib_seconds", "ssd_mb_written", "ssd_mb_read", "redo_mb_written",
        "ssd_write_bytes_per_row", "rows_per_cpu_second",
        "est_energy_kj", "est_energy_wh", "est_co2e_g", "rows_per_est_joule",
    ):
        rec[k] = sust.get(k, "")


def _apply_vis_fields(rec: dict, vis: dict | None) -> None:
    if not vis:
        rec["visibility_queries"] = 0
        rec["visibility_deadlocks"] = 0
        rec["visibility_retries"] = 0
        rec["visibility_max_gap_s"] = ""
        rec["visibility_errors"] = ""
        return
    rec["visibility_queries"] = vis["queries_completed"]
    rec["visibility_deadlocks"] = vis["deadlocks_caught"]
    rec["visibility_retries"] = vis["retries"]
    rec["visibility_max_gap_s"] = vis["max_gap_seconds"] if vis["max_gap_seconds"] is not None else ""
    rec["visibility_errors"] = "; ".join(vis["errors"])


def _load_summary_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as f:
        rows = []
        for row in csv.DictReader(f):
            if row.get("sf"):
                row["sf"] = int(row["sf"])
            rows.append(row)
        return rows


def _parse_reuse_db_map(entries: list[str] | None) -> dict[int, str]:
    out: dict[int, str] = {}
    for item in entries or ():
        if "=" not in item:
            raise ValueError(f"Expected SF=DBNAME for --reuse-baseline-db, got {item!r}")
        sf_s, db_name = item.split("=", 1)
        sf = int(sf_s)
        if sf not in SCALE_FACTORS or not db_name.strip():
            raise ValueError(f"Invalid --reuse-baseline-db entry: {item!r}")
        out[sf] = db_name.strip()
    return out


def _prepare_reused_baseline_db(config: MySQLConfig, db_name: str) -> None:
    """Verify a reused baseline DB contains clean Batch 1 data only, and drop stale visibility rows."""
    from scripts.benchmark_env import connect_mysql
    conn = connect_mysql(config, database=db_name, retries=5, delay=1.0)
    try:
        cur = conn.cursor()
        for tbl in (
            "DimCustomer", "DimAccount", "DimTrade",
            "FactCashBalances", "FactHoldings", "FactWatches", "FactMarketHistory",
        ):
            cur.execute(f"SELECT COUNT(*) FROM `{tbl}` WHERE BatchID >= 2")
            cnt = int(cur.fetchone()[0])
            if cnt > 0:
                raise RuntimeError(
                    f"Cannot reuse {db_name}: table {tbl} already contains {cnt} Batch>=2 rows"
                )
        cur.execute("DELETE FROM DImessages WHERE MessageType IN ('Visibility_1', 'Visibility_2')")
        conn.commit()
        cur.close()
    finally:
        conn.close()


def _run_optimized_subprocess(
    sf: int,
    db_name: str,
    config: MySQLConfig,
    log_path: Path,
    timeout_sec: int,
    visibility_worker: VisibilityWorker | None = None,
    skip_missing_watch_symbols: bool = True,
) -> dict:
    cmd = [sys.executable, "-u", "-m", "scripts.optimized_tpcdi", "--sf", str(sf), "--database", db_name]
    if skip_missing_watch_symbols:
        cmd.append("--skip-missing-watch-symbols")
    env = os.environ.copy()
    env.update({
        "MYSQL_HOST": config.host,
        "MYSQL_PORT": str(config.port),
        "MYSQL_USER": config.user,
        "MYSQL_PASSWORD": config.password,
        "PYTHONUNBUFFERED": "1",
    })
    log_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    steps: list[dict] = []
    status = "completed"
    error = ""
    returncode = None
    saw_traceback = False
    summary_line: dict[str, float] = {}
    vis_started = False
    vis_summary = None
    with log_path.open("w", encoding="utf-8") as lf:
        proc = subprocess.Popen(
            cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace",
        )
        monitor = ResourceMonitor(target_pid=proc.pid, interval=0.5)
        monitor.start()
        try:
            assert proc.stdout is not None
            deadline = (time.monotonic() + timeout_sec) if timeout_sec > 0 else None
            for line in proc.stdout:
                lf.write(line)
                lf.flush()
                stripped = line.strip()
                if stripped == "PHASE|INCREMENTAL_START" and visibility_worker is not None and not vis_started:
                    vis_started = True
                    visibility_worker.start(wait_initial=True)
                elif stripped == "PHASE|INCREMENTAL_END" and visibility_worker is not None and vis_started:
                    vis_summary = visibility_worker.stop(run_final_v1=True)
                    vis_started = False
                if "Exception in thread" in stripped or "Traceback (most recent call last)" in stripped:
                    saw_traceback = True
                m = TIMING_RE.match(stripped)
                if m:
                    steps.append({
                        "phase": m.group(1),
                        "step": m.group(2),
                        "seconds": float(m.group(3)),
                    })
                elif stripped.startswith("WARNING|"):
                    print(f"    [OPT] {stripped}", flush=True)
                elif stripped.startswith("OPT_DONE|"):
                    for token in stripped.split("|")[1:]:
                        if "=" in token:
                            k, v = token.split("=", 1)
                            summary_line[k] = float(v)
                if deadline is not None and time.monotonic() > deadline:
                    proc.kill()
                    raise subprocess.TimeoutExpired(cmd, timeout_sec)
            wait_left = max(1, int(deadline - time.monotonic())) if deadline is not None else None
            returncode = proc.wait(timeout=wait_left)
            if returncode != 0:
                status = "failed"
                error = f"optimized_tpcdi exited with status {returncode}; see {log_path.name}"
            elif saw_traceback:
                status = "failed"
                error = f"optimized_tpcdi emitted an unhandled traceback; see {log_path.name}"
        except subprocess.TimeoutExpired:
            status = "timeout"
            error = f"optimized_tpcdi exceeded timeout ({timeout_sec}s); see {log_path.name}"
            proc.kill()
            proc.wait(timeout=10)
        except Exception as exc:
            status = "failed"
            error = f"optimized_tpcdi raised {type(exc).__name__}: {exc}"
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        finally:
            if visibility_worker is not None and vis_started:
                vis_summary = visibility_worker.stop(run_final_v1=True)
            res = monitor.stop()
    return {
        "status": status,
        "returncode": returncode,
        "elapsed_seconds": round(time.perf_counter() - t0, 6),
        "error": error,
        "resources": res,
        "steps": steps,
        "summary": summary_line,
        "visibility": vis_summary,
    }


def _safe_ratio(base, opt) -> str:
    try:
        b, o = float(base), float(opt)
        if b > 0 and o > 0:
            return f"{b / o:.2f}"
    except (TypeError, ValueError):
        pass
    return ""


def _safe_pct_reduction(base, opt) -> str:
    try:
        b, o = float(base), float(opt)
        if b > 0:
            return f"{(1.0 - o / b) * 100.0:.2f}"
    except (TypeError, ValueError):
        pass
    return ""


def _write_comparison_csv(path: Path, base_recs: list[dict], opt_recs: list[dict]) -> list[dict]:
    base_by_sf = {r["sf"]: r for r in base_recs}
    opt_by_sf = {r["sf"]: r for r in opt_recs}
    sfs = sorted(set(base_by_sf) | set(opt_by_sf))
    fields = (
        "sf", "dataset_size_mb", "batch1_rows", "batch2_rows", "batch3_rows",
        "baseline_status", "optimized_status",
        "baseline_historical_s", "optimized_historical_s", "historical_speedup_x",
        "baseline_incremental_s", "optimized_incremental_s", "incremental_speedup_x",
        "baseline_audit_load_s", "optimized_audit_load_s",
        "baseline_total_s", "optimized_total_s", "total_speedup_x",
        "baseline_peak_py_rss_mb", "optimized_peak_py_rss_mb",
        "baseline_db_mb", "optimized_db_mb",
        "baseline_vis_deadlocks", "optimized_vis_deadlocks",
        "baseline_audit_ok", "baseline_audit_total",
        "optimized_audit_ok", "optimized_audit_total",
        "baseline_error", "optimized_error",
    )
    rows = []
    for sf in sfs:
        b = base_by_sf.get(sf, {})
        o = opt_by_sf.get(sf, {})
        rows.append({
            "sf": sf,
            "dataset_size_mb": b.get("dataset_size_mb") or o.get("dataset_size_mb", ""),
            "batch1_rows": b.get("batch1_rows") or o.get("batch1_rows", ""),
            "batch2_rows": b.get("batch2_rows") or o.get("batch2_rows", ""),
            "batch3_rows": b.get("batch3_rows") or o.get("batch3_rows", ""),
            "baseline_status": b.get("status", "skipped"),
            "optimized_status": o.get("status", "skipped"),
            "baseline_historical_s": b.get("historical_seconds", ""),
            "optimized_historical_s": o.get("historical_seconds", ""),
            "historical_speedup_x": _safe_ratio(b.get("historical_seconds"), o.get("historical_seconds")),
            "baseline_incremental_s": b.get("incremental_seconds", ""),
            "optimized_incremental_s": o.get("incremental_seconds", ""),
            "incremental_speedup_x": _safe_ratio(b.get("incremental_seconds"), o.get("incremental_seconds")),
            "baseline_audit_load_s": b.get("audit_load_seconds", ""),
            "optimized_audit_load_s": o.get("audit_load_seconds", ""),
            "baseline_total_s": b.get("total_load_seconds", ""),
            "optimized_total_s": o.get("total_load_seconds", ""),
            "total_speedup_x": _safe_ratio(b.get("total_load_seconds"), o.get("total_load_seconds")),
            "baseline_peak_py_rss_mb": b.get("peak_python_rss_mb", ""),
            "optimized_peak_py_rss_mb": o.get("peak_python_rss_mb", ""),
            "baseline_db_mb": b.get("db_total_mb", ""),
            "optimized_db_mb": o.get("db_total_mb", ""),
            "baseline_vis_deadlocks": b.get("visibility_deadlocks", ""),
            "optimized_vis_deadlocks": o.get("visibility_deadlocks", ""),
            "baseline_audit_ok": b.get("audit_ok", ""),
            "baseline_audit_total": b.get("audit_total", ""),
            "optimized_audit_ok": o.get("audit_ok", ""),
            "optimized_audit_total": o.get("audit_total", ""),
            "baseline_error": b.get("error", ""),
            "optimized_error": o.get("error", ""),
        })
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def _write_sustainability_csv(path: Path, base_recs: list[dict], opt_recs: list[dict]) -> list[dict]:
    base_by_sf = {r["sf"]: r for r in base_recs}
    opt_by_sf = {r["sf"]: r for r in opt_recs}
    sfs = sorted(set(base_by_sf) | set(opt_by_sf))
    fields = (
        "sf",
        "baseline_total_cpu_s", "optimized_total_cpu_s", "cpu_reduction_x",
        "baseline_ram_gib_s", "optimized_ram_gib_s", "ram_time_reduction_x",
        "baseline_ssd_mb_written", "optimized_ssd_mb_written", "ssd_write_reduction_x",
        "baseline_redo_mb_written", "optimized_redo_mb_written",
        "baseline_ssd_bytes_per_row", "optimized_ssd_bytes_per_row",
        "baseline_rows_per_cpu_s", "optimized_rows_per_cpu_s",
        "baseline_est_energy_kj", "optimized_est_energy_kj", "est_energy_saving_pct",
        "baseline_est_co2e_g", "optimized_est_co2e_g", "est_co2e_saved_g",
        "baseline_rows_per_est_joule", "optimized_rows_per_est_joule",
    )
    rows = []
    for sf in sfs:
        b = base_by_sf.get(sf, {})
        o = opt_by_sf.get(sf, {})
        co2_saved = ""
        try:
            if b.get("est_co2e_g", "") != "" and o.get("est_co2e_g", "") != "":
                co2_saved = f"{float(b['est_co2e_g']) - float(o['est_co2e_g']):.6f}"
        except (TypeError, ValueError):
            pass
        rows.append({
            "sf": sf,
            "baseline_total_cpu_s": b.get("total_cpu_seconds", ""),
            "optimized_total_cpu_s": o.get("total_cpu_seconds", ""),
            "cpu_reduction_x": _safe_ratio(b.get("total_cpu_seconds"), o.get("total_cpu_seconds")),
            "baseline_ram_gib_s": b.get("ram_gib_seconds", ""),
            "optimized_ram_gib_s": o.get("ram_gib_seconds", ""),
            "ram_time_reduction_x": _safe_ratio(b.get("ram_gib_seconds"), o.get("ram_gib_seconds")),
            "baseline_ssd_mb_written": b.get("ssd_mb_written", ""),
            "optimized_ssd_mb_written": o.get("ssd_mb_written", ""),
            "ssd_write_reduction_x": _safe_ratio(b.get("ssd_mb_written"), o.get("ssd_mb_written")),
            "baseline_redo_mb_written": b.get("redo_mb_written", ""),
            "optimized_redo_mb_written": o.get("redo_mb_written", ""),
            "baseline_ssd_bytes_per_row": b.get("ssd_write_bytes_per_row", ""),
            "optimized_ssd_bytes_per_row": o.get("ssd_write_bytes_per_row", ""),
            "baseline_rows_per_cpu_s": b.get("rows_per_cpu_second", ""),
            "optimized_rows_per_cpu_s": o.get("rows_per_cpu_second", ""),
            "baseline_est_energy_kj": b.get("est_energy_kj", ""),
            "optimized_est_energy_kj": o.get("est_energy_kj", ""),
            "est_energy_saving_pct": _safe_pct_reduction(b.get("est_energy_kj"), o.get("est_energy_kj")),
            "baseline_est_co2e_g": b.get("est_co2e_g", ""),
            "optimized_est_co2e_g": o.get("est_co2e_g", ""),
            "est_co2e_saved_g": co2_saved,
            "baseline_rows_per_est_joule": b.get("rows_per_est_joule", ""),
            "optimized_rows_per_est_joule": o.get("rows_per_est_joule", ""),
        })
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return rows


def _generate_charts(run_dir: Path, comp_rows: list[dict], sust_rows: list[dict]) -> None:
    try:
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
    except ImportError:
        return

    any_ok = [
        r for r in comp_rows
        if (r["baseline_status"] == "completed" and r["baseline_total_s"] != "")
        or (r["optimized_status"] == "completed" and r["optimized_total_s"] != "")
    ]
    if any_ok:
        labels = [f"SF{r['sf']}" for r in any_ok]
        x = list(range(len(any_ok)))
        w = 0.35
        fig, ax = plt.subplots(figsize=(8, 4.8))
        b_vals = [float(r["baseline_total_s"]) if r["baseline_total_s"] != "" else 0.0 for r in any_ok]
        o_vals = [float(r["optimized_total_s"]) if r["optimized_total_s"] != "" else 0.0 for r in any_ok]
        ax.bar([i - w / 2 for i in x], b_vals, w, label="Reference Baseline")
        ax.bar([i + w / 2 for i in x], o_vals, w, label="Optimized Pipeline")
        ax.set_xticks(x, labels)
        ax.set_ylabel("Total ETL Load Time (s)")
        ax.set_title("TPC-DI Native MySQL: Total Load Time (SF 3–24)")
        ax.legend()
        fig.tight_layout()
        fig.savefig(run_dir / "comparison_total_runtime.png", dpi=150)
        plt.close(fig)

    both_ok = [
        r for r in comp_rows
        if r["baseline_status"] == "completed" and r["optimized_status"] == "completed"
        and r["total_speedup_x"] != ""
    ]
    if both_ok:
        labels = [f"SF{r['sf']}" for r in both_ok]
        speedups = [float(r["total_speedup_x"]) for r in both_ok]
        fig, ax = plt.subplots(figsize=(7.5, 4.5))
        bars = ax.bar(labels, speedups)
        for bar, val in zip(bars, speedups):
            ax.text(bar.get_x() + bar.get_width() / 2, val, f"{val:.1f}x", ha="center", va="bottom")
        ax.set_ylabel("Speedup Factor (Baseline / Optimized)")
        ax.set_title("TPC-DI Pipeline Speedup Across Scale Factors")
        fig.tight_layout()
        fig.savefig(run_dir / "comparison_speedup.png", dpi=150)
        plt.close(fig)

    sust_ok = [
        r for r in sust_rows
        if r["baseline_ssd_mb_written"] != "" or r["optimized_ssd_mb_written"] != ""
    ]
    if sust_ok:
        labels = [f"SF{r['sf']}" for r in sust_ok]
        x = list(range(len(sust_ok)))
        w = 0.35
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.5))
        b_ssd = [float(r["baseline_ssd_mb_written"]) if r["baseline_ssd_mb_written"] != "" else 0.0 for r in sust_ok]
        o_ssd = [float(r["optimized_ssd_mb_written"]) if r["optimized_ssd_mb_written"] != "" else 0.0 for r in sust_ok]
        ax1.bar([i - w / 2 for i in x], b_ssd, w, label="Baseline")
        ax1.bar([i + w / 2 for i in x], o_ssd, w, label="Optimized")
        ax1.set_xticks(x, labels)
        ax1.set_ylabel("InnoDB Data Written (MiB)")
        ax1.set_title("Measured SSD Write Footprint")
        ax1.legend()

        b_en = [float(r["baseline_est_energy_kj"]) if r["baseline_est_energy_kj"] != "" else 0.0 for r in sust_ok]
        o_en = [float(r["optimized_est_energy_kj"]) if r["optimized_est_energy_kj"] != "" else 0.0 for r in sust_ok]
        ax2.bar([i - w / 2 for i in x], b_en, w, label="Baseline")
        ax2.bar([i + w / 2 for i in x], o_en, w, label="Optimized")
        ax2.set_xticks(x, labels)
        ax2.set_ylabel("Estimated Energy (kJ, modeled)")
        ax2.set_title("Estimated Energy Consumption")
        ax2.legend()

        fig.tight_layout()
        fig.savefig(run_dir / "comparison_sustainability.png", dpi=150)
        plt.close(fig)


def _run_baseline_suite(
    args,
    config: MySQLConfig,
    out_dir: Path,
    params: SustainabilityParams,
    comp_cb,
    target_sfs: list[int],
    initial_records: list[dict] | None = None,
    reuse_db_map: dict[int, str] | None = None,
) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    logs_dir = out_dir / "logs"
    logs_dir.mkdir(exist_ok=True)
    staged_dir = out_dir / "ref_patched"
    diff_text = _patch_reference_repo(staged_dir)
    (out_dir / "portability.diff").write_text(diff_text, encoding="utf-8")

    summary_csv = out_dir / "baseline_summary.csv"
    by_sf: dict[int, dict] = {r["sf"]: r for r in (initial_records or [])}
    reuse_map = reuse_db_map or {}
    for sf in target_sfs:
        print(f"\n[BASELINE] ========== SF{sf} ==========", flush=True)
        rec: dict = {"sf": sf, "pipeline": "ref_baseline", "status": "in_progress", "database": ""}
        by_sf[sf] = rec
        try:
            dataset_dir = DATA_ROOT / f"sf{sf}"
            validate_dataset(dataset_dir, sf)
            counts = _source_counts(sf)
            total_rows = counts[1] + counts[2] + counts[3]
            rec["dataset_size_mb"] = _dir_size_mb(dataset_dir)
            rec["batch1_rows"], rec["batch2_rows"], rec["batch3_rows"] = counts[1], counts[2], counts[3]

            restart_sec = 0.0
            if not args.no_restart:
                print(f"[BASELINE] Restarting MySQL before SF{sf}...", flush=True)
                restart_sec = restart_mysql(config)
                print(f"    MySQL ready in {restart_sec:.2f}s", flush=True)
            rec["mysql_restart_seconds"] = round(restart_sec, 3)

            reused_db = reuse_map.get(sf)
            if reused_db:
                _prepare_reused_baseline_db(config, reused_db)
                db_name = reused_db
                print(
                    f"[BASELINE] SF{sf}: reusing clean Batch-1 DB {db_name} "
                    f"(skipping scripts.historical; clearing stale visibility rows)",
                    flush=True,
                )
                phases = (("incremental", "scripts.incremental"), ("audit_load", "scripts.audit"))
            else:
                db_name = f"tpcdi_ref_sf{sf}_{uuid4().hex[:8]}"
                create_empty_database(config, db_name)
                phases = (
                    ("historical", "scripts.historical"),
                    ("incremental", "scripts.incremental"),
                    ("audit_load", "scripts.audit"),
                )
            rec["database"] = db_name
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

            io_before = snapshot_mysql_status(config)
            pwr_before = snapshot_host_power()

            all_steps: list[dict] = []
            phase_results: dict[str, dict] = {}
            vis_summary = None
            for phase_name, module_name in phases:
                vis_worker = None
                if phase_name == "incremental" and not args.no_visibility:
                    vis_worker = VisibilityWorker(
                        config, db_name, interval_seconds=args.visibility_interval,
                    )
                print(f"[BASELINE] SF{sf}: running {module_name}...", flush=True)
                res = _run_phase_subprocess(
                    module_name, staged_dir, sub_env,
                    logs_dir / f"sf{sf}_{phase_name}.log",
                    args.baseline_timeout_sec,
                    visibility_worker=vis_worker,
                )
                phase_results[phase_name] = res
                all_steps.extend(res["steps"])
                if res.get("visibility"):
                    vis_summary = res["visibility"]
                    print(
                        f"    -> visibility: {vis_summary['queries_completed']} queries, "
                        f"{vis_summary['deadlocks_caught']} deadlocks, {vis_summary['retries']} retries",
                        flush=True,
                    )
                print(
                    f"    -> {phase_name}: {res['status']} in {res['elapsed_seconds']:.2f}s "
                    f"(py RSS {res['resources']['peak_python_rss_mb']:.1f} MB, "
                    f"mysqld RSS {res['resources']['peak_mysqld_rss_mb']:.1f} MB)",
                    flush=True,
                )
                if res["status"] != "completed":
                    raise RuntimeError(res["error"])

            io_after = snapshot_mysql_status(config)
            pwr_after = snapshot_host_power()

            _write_steps_csv(out_dir / f"baseline_sf{sf}.csv", all_steps)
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
            rec["incremental_seconds"] = round(inc_s, 4)
            rec["incremental_1_seconds"] = round(inc1_s, 4) if isinstance(inc1_s, float) else ""
            rec["incremental_2_seconds"] = round(inc2_s, 4) if isinstance(inc2_s, float) else ""
            rec["audit_load_seconds"] = round(audit_s, 4)
            if "historical" in phase_results:
                hist_s = phase_results["historical"]["elapsed_seconds"]
                total_s = hist_s + inc_s + audit_s
                rec["historical_seconds"] = round(hist_s, 4)
                rec["total_load_seconds"] = round(total_s, 4)
                if isinstance(inc1_s, float) and isinstance(inc2_s, float) and hist_s > 0:
                    t_h = counts[1] / hist_s
                    t_i1 = counts[2] / max(inc1_s, 1800.0)
                    t_i2 = counts[3] / max(inc2_s, 1800.0)
                    rec["derived_rps"] = math.trunc(math.sqrt(t_h * min(t_i1, t_i2)))
            else:
                total_s = inc_s + audit_s
                rec["historical_seconds"] = ""
                rec["total_load_seconds"] = ""
                rec["error"] = f"reused_batch1_db={db_name}"

            rec["peak_python_rss_mb"] = max(r["resources"]["peak_python_rss_mb"] for r in phase_results.values())
            rec["peak_mysqld_rss_mb"] = max(r["resources"]["peak_mysqld_rss_mb"] for r in phase_results.values())
            min_rams = [r["resources"]["min_available_ram_mb"] for r in phase_results.values() if r["resources"]["min_available_ram_mb"] is not None]
            rec["min_available_ram_mb"] = min(min_rams) if min_rams else ""
            rec["avg_system_cpu_pct"] = round(sum(r["resources"]["avg_system_cpu_pct"] for r in phase_results.values()) / len(phase_results), 2)
            _apply_vis_fields(rec, vis_summary)

            py_cpu_s = sum(r["resources"].get("python_cpu_seconds", 0.0) for r in phase_results.values())
            my_cpu_s = sum(r["resources"].get("mysqld_cpu_seconds", 0.0) for r in phase_results.values())
            ram_gib_s = sum(r["resources"].get("ram_gib_seconds", 0.0) for r in phase_results.values())
            sust_rows = total_rows if "historical" in phase_results else (counts[2] + counts[3])
            sust = compute_sustainability_metrics(
                wall_seconds=total_s, total_rows=sust_rows,
                python_cpu_seconds=py_cpu_s, mysqld_cpu_seconds=my_cpu_s,
                ram_gib_seconds=ram_gib_s,
                mysql_io_delta=diff_mysql_status(io_before, io_after),
                params=params, power_before=pwr_before, power_after=pwr_after,
            )
            _apply_sust_fields(rec, sust)

            stats = database_stats(config, db_name)
            rec["db_total_mb"] = stats["total_db_mb"]
            pcr = _pcr_elapsed(config, db_name)
            (out_dir / f"baseline_sf{sf}_details.json").write_text(
                json.dumps(
                    {"phases": phase_results, "db_stats": stats, "pcr": pcr, "sustainability": sust, "visibility": vis_summary},
                    indent=2, default=str,
                ) + "\n",
                encoding="utf-8",
            )

            print(
                f"[BASELINE] SF{sf}: adding post-timing audit indexes and running tpcdi_audit.sql "
                f"(timeout {'none' if args.audit_timeout_sec <= 0 else f'{args.audit_timeout_sec}s'})...",
                flush=True,
            )
            try:
                ensure_audit_indexes(config, db_name)
                ares = run_tpcdi_audit(config, db_name, out_dir / f"baseline_audit_sf{sf}.csv", timeout_sec=args.audit_timeout_sec)
                rec["audit_total"], rec["audit_ok"], rec["audit_failed"] = ares["total"], ares["ok"], ares["failed"]
                print(f"    -> Audit: {ares['ok']}/{ares['total']} OK ({ares['failed']} non-OK)", flush=True)
            except Exception as exc:
                rec["error"] = f"audit_sql_error: {exc}"
                print(f"    [WARN] tpcdi_audit.sql stopped/failed: {exc}", flush=True)

            rec["status"] = "completed"
            if args.drop_temp_db:
                drop_database_if_exists(config, db_name)
        except Exception as exc:
            rec["status"] = "failed"
            rec["error"] = str(exc)
            print(f"[BASELINE ERROR] SF{sf}: {exc}", file=sys.stderr, flush=True)
        finally:
            ordered = [by_sf[k] for k in sorted(by_sf)]
            _write_summary_csv(summary_csv, ordered)
            comp_cb(ordered, None)
    return [by_sf[k] for k in sorted(by_sf)]


def _run_optimized_suite(
    args,
    config: MySQLConfig,
    out_dir: Path,
    base_records: list[dict],
    params: SustainabilityParams,
    comp_cb,
    target_sfs: list[int],
    initial_records: list[dict] | None = None,
) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    logs_dir = out_dir / "logs"
    logs_dir.mkdir(exist_ok=True)
    summary_csv = out_dir / "optimized_summary.csv"
    by_sf: dict[int, dict] = {r["sf"]: r for r in (initial_records or [])}
    for sf in target_sfs:
        print(f"\n[OPTIMIZED] ========== SF{sf} ==========", flush=True)
        rec: dict = {"sf": sf, "pipeline": "optimized", "status": "in_progress", "database": ""}
        by_sf[sf] = rec
        try:
            dataset_dir = DATA_ROOT / f"sf{sf}"
            validate_dataset(dataset_dir, sf)
            counts = _source_counts(sf)
            total_rows = counts[1] + counts[2] + counts[3]
            rec["dataset_size_mb"] = _dir_size_mb(dataset_dir)
            rec["batch1_rows"], rec["batch2_rows"], rec["batch3_rows"] = counts[1], counts[2], counts[3]

            restart_sec = 0.0
            if not args.no_restart:
                print(f"[OPTIMIZED] Restarting MySQL before SF{sf}...", flush=True)
                restart_sec = restart_mysql(config)
                print(f"    MySQL ready in {restart_sec:.2f}s", flush=True)
            rec["mysql_restart_seconds"] = round(restart_sec, 3)

            db_name = f"tpcdi_opt_sf{sf}_{uuid4().hex[:8]}"
            create_empty_database(config, db_name)
            rec["database"] = db_name

            io_before = snapshot_mysql_status(config)
            pwr_before = snapshot_host_power()

            vis_worker = (
                VisibilityWorker(config, db_name, interval_seconds=args.visibility_interval)
                if not args.no_visibility else None
            )
            print(f"[OPTIMIZED] SF{sf}: running scripts.optimized_tpcdi...", flush=True)
            res = _run_optimized_subprocess(
                sf, db_name, config, logs_dir / f"sf{sf}_optimized.log",
                args.opt_timeout_sec, visibility_worker=vis_worker,
                skip_missing_watch_symbols=not args.strict_watch_symbols,
            )
            io_after = snapshot_mysql_status(config)
            pwr_after = snapshot_host_power()

            vis_summary = res.get("visibility")
            if vis_summary:
                print(
                    f"    -> visibility: {vis_summary['queries_completed']} queries, "
                    f"{vis_summary['deadlocks_caught']} deadlocks, {vis_summary['retries']} retries",
                    flush=True,
                )
            print(
                f"    -> optimized: {res['status']} in {res['elapsed_seconds']:.2f}s "
                f"(py RSS {res['resources']['peak_python_rss_mb']:.1f} MB, "
                f"mysqld RSS {res['resources']['peak_mysqld_rss_mb']:.1f} MB)",
                flush=True,
            )
            if res["status"] != "completed":
                raise RuntimeError(res["error"])

            steps = res["steps"]
            _write_steps_csv(out_dir / f"optimized_sf{sf}.csv", steps)
            smap = res["summary"]
            hist_s = smap.get("hist", 0.0)
            inc1_s = smap.get("inc1", 0.0)
            inc2_s = smap.get("inc2", 0.0)
            audit_s = next((s["seconds"] for s in steps if s["phase"] == "audit_load" and s["step"] == "total"), 0.0)
            total_s = smap.get("total", res["elapsed_seconds"])

            rec["historical_seconds"] = round(hist_s, 4)
            rec["incremental_1_seconds"] = round(inc1_s, 4)
            rec["incremental_2_seconds"] = round(inc2_s, 4)
            rec["incremental_seconds"] = round(inc1_s + inc2_s, 4)
            rec["audit_load_seconds"] = round(audit_s, 4)
            rec["total_load_seconds"] = round(total_s, 4)
            if hist_s > 0:
                t_h = counts[1] / hist_s
                t_i1 = counts[2] / max(inc1_s, 1800.0)
                t_i2 = counts[3] / max(inc2_s, 1800.0)
                rec["derived_rps"] = math.trunc(math.sqrt(t_h * min(t_i1, t_i2)))

            rec["peak_python_rss_mb"] = res["resources"]["peak_python_rss_mb"]
            rec["peak_mysqld_rss_mb"] = res["resources"]["peak_mysqld_rss_mb"]
            rec["min_available_ram_mb"] = res["resources"]["min_available_ram_mb"] or ""
            rec["avg_system_cpu_pct"] = res["resources"]["avg_system_cpu_pct"]
            _apply_vis_fields(rec, vis_summary)

            sust = compute_sustainability_metrics(
                wall_seconds=total_s, total_rows=total_rows,
                python_cpu_seconds=res["resources"].get("python_cpu_seconds", 0.0),
                mysqld_cpu_seconds=res["resources"].get("mysqld_cpu_seconds", 0.0),
                ram_gib_seconds=res["resources"].get("ram_gib_seconds", 0.0),
                mysql_io_delta=diff_mysql_status(io_before, io_after),
                params=params, power_before=pwr_before, power_after=pwr_after,
            )
            _apply_sust_fields(rec, sust)

            stats = database_stats(config, db_name)
            rec["db_total_mb"] = stats["total_db_mb"]
            pcr = _pcr_elapsed(config, db_name)
            (out_dir / f"optimized_sf{sf}_details.json").write_text(
                json.dumps(
                    {"run": res, "db_stats": stats, "pcr": pcr, "sustainability": sust, "visibility": vis_summary},
                    indent=2, default=str,
                ) + "\n",
                encoding="utf-8",
            )

            print(
                f"[OPTIMIZED] SF{sf}: running tpcdi_audit.sql "
                f"(timeout {'none' if args.audit_timeout_sec <= 0 else f'{args.audit_timeout_sec}s'})...",
                flush=True,
            )
            try:
                ares = run_tpcdi_audit(config, db_name, out_dir / f"optimized_audit_sf{sf}.csv", timeout_sec=args.audit_timeout_sec)
                rec["audit_total"], rec["audit_ok"], rec["audit_failed"] = ares["total"], ares["ok"], ares["failed"]
                print(f"    -> Audit: {ares['ok']}/{ares['total']} OK ({ares['failed']} non-OK)", flush=True)
            except Exception as exc:
                rec["error"] = f"audit_sql_error: {exc}"
                print(f"    [WARN] tpcdi_audit.sql stopped/failed: {exc}", flush=True)

            rec["status"] = "completed"
            if args.drop_temp_db:
                drop_database_if_exists(config, db_name)
        except Exception as exc:
            rec["status"] = "failed"
            rec["error"] = str(exc)
            print(f"[OPTIMIZED ERROR] SF{sf}: {exc}", file=sys.stderr, flush=True)
        finally:
            ordered = [by_sf[k] for k in sorted(by_sf)]
            _write_summary_csv(summary_csv, ordered)
            comp_cb(base_records, ordered)
    return [by_sf[k] for k in sorted(by_sf)]


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--sf", type=int, nargs="+", choices=SCALE_FACTORS, default=list(SCALE_FACTORS),
        help="scale factors to run (default: 3 6 12 24)",
    )
    parser.add_argument(
        "--baseline-sf", type=int, nargs="+", choices=SCALE_FACTORS, default=None,
        help="override scale factors for baseline only (defaults to --sf, or failed/missing with --only-failed)",
    )
    parser.add_argument(
        "--opt-sf", type=int, nargs="+", choices=SCALE_FACTORS, default=None,
        help="override scale factors for optimized only (defaults to --sf, or failed/missing with --only-failed)",
    )
    parser.add_argument(
        "--resume-from", type=Path, default=None,
        help="copy completed rows from a prior results dir into the new run dir (prior dir stays untouched)",
    )
    parser.add_argument(
        "--only-failed", action="store_true",
        help="with --resume-from, rerun only scale factors whose prior status != completed",
    )
    parser.add_argument(
        "--reuse-baseline-db", action="append", default=None, metavar="SF=DBNAME",
        help="reuse a verified Batch-1-only baseline DB (skip scripts.historical; repeatable)",
    )
    parser.add_argument(
        "--strict-watch-symbols", action="store_true",
        help="fail instead of skipping DIGen phantom WatchHistory symbols absent from FINWIRE (e.g., SF6)",
    )
    parser.add_argument(
        "--buffer-pool-gb", type=float, default=DEFAULT_BUFFER_POOL_GIB,
        help="shared InnoDB buffer pool size in GiB for BOTH baseline and optimized (default: 6)",
    )
    parser.add_argument("--baseline-timeout-sec", type=int, default=0, help="per-phase baseline timeout in seconds (0 = unlimited, default)")
    parser.add_argument("--opt-timeout-sec", type=int, default=0, help="optimized ETL timeout in seconds (0 = unlimited, default)")
    parser.add_argument("--audit-timeout-sec", type=int, default=0, help="tpcdi_audit.sql timeout in seconds (0 = unlimited, default)")
    parser.add_argument("--visibility-interval", type=float, default=240.0, help="Visibility_2 interval in seconds (default: 240)")
    parser.add_argument("--no-visibility", action="store_true", help="disable concurrent VisibilityWorker")
    parser.add_argument("--idle-watts", type=float, default=DEFAULT_IDLE_WATTS, help="modeled idle host power in W (default: 5.0)")
    parser.add_argument("--cpu-active-watts", type=float, default=DEFAULT_CPU_ACTIVE_WATTS, help="modeled active CPU power in W (default: 15.0)")
    parser.add_argument("--carbon-intensity", type=float, default=DEFAULT_CARBON_GCO2_PER_KWH, help="grid intensity gCO2e/kWh (default: 140.0)")
    parser.add_argument("--skip-baseline", action="store_true")
    parser.add_argument("--skip-optimized", action="store_true")
    parser.add_argument("--no-restart", action="store_true")
    parser.add_argument("--no-mysql-tuning", action="store_true")
    parser.add_argument("--keep-mysql-tuning", action="store_true")
    parser.add_argument("--no-caffeinate", action="store_true")
    parser.add_argument("--drop-temp-db", action="store_true")
    parser.add_argument("--quit-apps", nargs="*", default=None, help="allowlist of non-protected GUI apps to quit")
    parser.add_argument("--output-dir", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.skip_baseline and args.skip_optimized:
        print("Nothing to run: both --skip-baseline and --skip-optimized were set.", file=sys.stderr)
        return 2
    config = MySQLConfig.from_env()
    params = SustainabilityParams(
        idle_watts=args.idle_watts,
        cpu_active_watts=args.cpu_active_watts,
        carbon_gco2_per_kwh=args.carbon_intensity,
    )
    run_dir = args.output_dir or (RESULTS_ROOT / f"overnight_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:8]}")
    run_dir.mkdir(parents=True, exist_ok=True)
    comp_csv = run_dir / "comparison_baseline_vs_optimized.csv"
    sust_csv = run_dir / "sustainability_comparison.csv"

    print("=== TPC-DI Overnight Benchmark (Baseline + Optimized) ===", flush=True)
    print(f"Scale factors:      {args.sf}", flush=True)
    print(f"Shared buffer pool: {args.buffer_pool_gb:g} GiB (identical for baseline & optimized)", flush=True)
    print(f"Visibility worker:  {'OFF' if args.no_visibility else f'ON (READ COMMITTED + READ ONLY, {args.visibility_interval:g}s interval)'}", flush=True)
    print(f"Output dir:         {run_dir}", flush=True)
    app_info = check_and_optionally_quit_apps(args.quit_apps)
    if app_info["heavy_apps_detected"]:
        print(
            f"[WARN] Heavy GUI apps currently running (close them manually before sleeping): "
            f"{', '.join(app_info['heavy_apps_detected'])}",
            flush=True,
        )

    manifest = {
        "kind": "tpcdi-overnight-comparison-v2",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "scale_factors": args.sf,
        "buffer_pool_gib": args.buffer_pool_gb,
        "skip_baseline": args.skip_baseline,
        "skip_optimized": args.skip_optimized,
        "visibility_enabled": not args.no_visibility,
        "visibility_interval_seconds": args.visibility_interval,
        "sustainability_model": {
            "idle_watts": params.idle_watts,
            "cpu_active_watts": params.cpu_active_watts,
            "carbon_gco2_per_kwh": params.carbon_gco2_per_kwh,
        },
        "machine": collect_machine_metadata(),
        "apps": app_info,
        "python_packages": sorted(f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions()),
        "mysql_restart_between_runs": not args.no_restart,
        "tpcds_mysql_tuning": not args.no_mysql_tuning,
        "audit_timeout_sec": args.audit_timeout_sec,
        "baseline_timeout_sec": args.baseline_timeout_sec,
        "opt_timeout_sec": args.opt_timeout_sec,
        "notes": [
            "Both baseline and optimized pipelines share identical MySQL RAM/InnoDB limits (6 GiB buffer pool default) and cold restarts.",
            "Changing buffer pool size only for the optimized run would confound software vs hardware effects.",
            "Deadlock-safe VisibilityWorker runs READ COMMITTED + START TRANSACTION READ ONLY snapshots during incremental updates for both pipelines.",
            "Post-timing audit indexes are added on baseline DBs solely to let tpcdi_audit.sql complete without modifying baseline ETL logic or timings.",
            "macOS OS page cache is not purged (requires sudo purge).",
            "Estimated energy/CO2e values use a parameterized software model; CPU-s, RAM GiB-s, and InnoDB SSD/redo bytes are directly measured.",
        ],
    }

    base_records: list[dict] = []
    opt_records: list[dict] = []
    reuse_db_map = _parse_reuse_db_map(args.reuse_baseline_db)
    if args.resume_from is not None:
        base_records = [
            r for r in _load_summary_csv(args.resume_from / "baseline" / "baseline_summary.csv")
            if r.get("status") == "completed"
        ]
        opt_records = [
            r for r in _load_summary_csv(args.resume_from / "optimized" / "optimized_summary.csv")
            if r.get("status") == "completed"
        ]
        print(
            f"Resumed completed:  baseline={[r['sf'] for r in base_records]}, "
            f"optimized={[r['sf'] for r in opt_records]} (from {args.resume_from})",
            flush=True,
        )
    base_done = {r["sf"] for r in base_records}
    opt_done = {r["sf"] for r in opt_records}
    baseline_sfs = (
        args.baseline_sf if args.baseline_sf is not None
        else ([sf for sf in args.sf if sf not in base_done] if args.only_failed else list(args.sf))
    )
    opt_sfs = (
        args.opt_sf if args.opt_sf is not None
        else ([sf for sf in args.sf if sf not in opt_done] if args.only_failed else list(args.sf))
    )
    if args.skip_baseline:
        baseline_sfs = []
    if args.skip_optimized:
        opt_sfs = []
    print(f"Target baseline SFs: {baseline_sfs} (reuse DBs: {reuse_db_map or 'none'})", flush=True)
    print(f"Target opt SFs:      {opt_sfs}", flush=True)
    manifest["baseline_target_sfs"] = baseline_sfs
    manifest["optimized_target_sfs"] = opt_sfs
    manifest["resume_from"] = str(args.resume_from) if args.resume_from else None
    manifest["reuse_baseline_db"] = {str(k): v for k, v in reuse_db_map.items()}
    manifest["skip_missing_watch_symbols"] = not args.strict_watch_symbols

    def update_outputs(b_list, o_list):
        b = b_list if b_list is not None else base_records
        o = o_list if o_list is not None else opt_records
        comp_rows = _write_comparison_csv(comp_csv, b, o)
        sust_rows = _write_sustainability_csv(sust_csv, b, o)
        _generate_charts(run_dir, comp_rows, sust_rows)

    with caffeinate_guard(enabled=not args.no_caffeinate) as caff:
        manifest["caffeinate"] = caff
        try:
            if not args.no_mysql_tuning:
                print(f"[*] Applying shared {args.buffer_pool_gb:g} GiB MySQL settings via SET PERSIST...", flush=True)
                orig, applied = apply_tpcds_mysql_settings(
                    config, DEFAULT_BACKUP_PATH, buffer_pool_gib=args.buffer_pool_gb
                )
                manifest["mysql_vars_original"] = orig
                manifest["mysql_vars_applied"] = applied
                if args.no_restart:
                    restart_mysql(config)
            manifest["mysql_vars_active"] = query_server_metadata(config)
            (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")

            if baseline_sfs:
                base_records = _run_baseline_suite(
                    args, config, run_dir / "baseline", params, update_outputs,
                    target_sfs=baseline_sfs, initial_records=base_records, reuse_db_map=reuse_db_map,
                )
            elif base_records:
                (run_dir / "baseline").mkdir(parents=True, exist_ok=True)
                _write_summary_csv(run_dir / "baseline" / "baseline_summary.csv", base_records)
            if opt_sfs:
                opt_records = _run_optimized_suite(
                    args, config, run_dir / "optimized", base_records, params, update_outputs,
                    target_sfs=opt_sfs, initial_records=opt_records,
                )
            elif opt_records:
                (run_dir / "optimized").mkdir(parents=True, exist_ok=True)
                _write_summary_csv(run_dir / "optimized" / "optimized_summary.csv", opt_records)
            update_outputs(base_records, opt_records)
        finally:
            if not args.no_mysql_tuning and not args.keep_mysql_tuning:
                print("\n[*] Restoring original MySQL settings...", flush=True)
                manifest["mysql_vars_restored"] = restore_mysql_settings(config, DEFAULT_BACKUP_PATH, restart=True)
            manifest["finished_utc"] = datetime.now(timezone.utc).isoformat()
            (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")

    print(f"\nOvernight comparison CSV:    {comp_csv}", flush=True)
    print(f"Sustainability summary CSV:  {sust_csv}", flush=True)
    all_recs = base_records + opt_records
    return int(any(r.get("status") != "completed" for r in all_recs))


if __name__ == "__main__":
    raise SystemExit(main())
