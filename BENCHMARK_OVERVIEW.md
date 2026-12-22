# TPC-DI MySQL Benchmark Overview

Short summary of the overnight benchmark comparing the reference TPC-DI repository (`ref_repo/TPC-DI-main`) against the optimized pipeline (`scripts/optimized_tpcdi.py`).

## What Is Being Run

One unified command runs **both** pipelines sequentially across scale factors **SF3, SF6, SF12, and SF24** (doubling from SF3 ≈ 269 MB raw):

```bash
.venv/bin/python -u -m scripts.run_overnight_tpcdi
```

| Setting | Value |
|---|---|
| Scale factors | `SF3` (269 MB), `SF6` (574 MB), `SF12` (1.2 GB), `SF24` (2.3 GB) |
| Database engine | Native Homebrew MySQL `26.7.0` (Python `3.12` `.venv`) |
| Shared MySQL tuning | **6 GiB** InnoDB buffer pool (identical for both pipelines), `512 MiB` tmp tables, `128 MiB` join buffer, `innodb_flush_log_at_trx_commit = 2`, `local_infile = 1` (original defaults backed up & restored on exit) |
| Isolation / power | Cold MySQL restart before every `(pipeline, SF)` run; `caffeinate -dimsu` sleep guard; warns on heavy GUI apps without force-closing them |
| Timeouts | **None (`0` = unlimited)** by default for ETL phases, visibility queries, and `tpcdi_audit.sql` so overnight runs record actual completion times |
| Concurrent queries | Deadlock-safe `VisibilityWorker` active during incremental updates (Batches 2 & 3) for **both** pipelines |
| Audit & telemetry | Runs `tpcdi_audit.sql` (adapted for MySQL syntax & fan-out) after every run; records CPU, RAM, InnoDB I/O, and modeled energy/CO₂e |

Outputs are written incrementally to `results/overnight_<timestamp>_<id>/` (`baseline/`, `optimized/`, `comparison_baseline_vs_optimized.csv`, `sustainability_comparison.csv`, `manifest.json`, `portability.diff`, and 3 PNG charts).

## Key Improvements Made

### 1. Reference Baseline Portability & Fairness (`scripts/run_ref_benchmark.py`)
`ref_repo/TPC-DI-main/` is kept **completely unmodified**. Minimal runtime fixes are applied to a staged copy and saved in `portability.diff`:
- POSIX paths, `~/.my.cnf` auth, CRLF endings for `HoldingHistory.txt`, and `pandas 2.2` date-parsing compatibility.
- Fixes `load_financial()` duplicate-index crash, macOS `lower_case_table_names=2` case mismatch on `Prospect`, and silent background-thread exceptions in `incremental.py`.
- Adds **post-timing** audit indexes (`ensure_audit_indexes()`) after baseline timings & I/O deltas finish, so `tpcdi_audit.sql` completes without changing baseline ETL logic or timings. Genuine baseline ETL defects remain intentionally unfixed.

### 2. Deadlock-Safe Visibility Queries (`scripts/visibility_worker.py`)
Addresses `ref_repo`'s future work item without touching ETL code: runs `Visibility_1` and periodic `Visibility_2` on a separate `READ COMMITTED` connection inside `START TRANSACTION READ ONLY` (MVCC snapshot, zero row/gap locks on warehouse tables), writes results to `DImessages` in a separate short transaction, and retries MySQL `1213`/`1205` with exponential backoff.

### 3. Optimized ETL Pipeline (`scripts/optimized_tpcdi.py`)
- Single persistent connection + 100% `LOAD DATA LOCAL INFILE` via chunked buffered TSV staging (eliminates `pandas.to_sql()`, `iterrows()`, and per-row SQL loops).
- Single-pass `FINWIRE` parsing with in-memory `bisect` temporal lookups + C-speed `lxml.etree.iterparse` XML streaming.
- Single-pass O(1) monotonic deques over date-ordered `DailyMarket.txt` (verified zero out-of-order dates across SF3–SF24).
- Exact integer fixed-point cents arithmetic (`_div_round_half_up`, matching `Decimal` `ROUND_HALF_UP`), per-key interval lookup caches, and zero-copy Batch 1 → 2 → 3 reuse of live dimension snapshots, `old_prospects`, `sec_cur`, `eps_ranges`, and trailing 52-week deques.
- Batched indexes (`DImessages`, `Audit`) + **one `ALTER TABLE` per table** for foreign keys (vs 28 separate table copies in `ref_repo/scripts/fk.sql`).
- Set-based incremental updates, including a compact `TempWatchKeys` table holding only distinct external `(CustomerID, Symbol)` cancellation pairs so `FactWatches` hits `idx_customer_history`, `idx_security_history`, and `idx_watch_placement` without full scans or cartesian joins.
- Rewrites `UNION` → `UNION ALL` in memory when running `tpcdi_validation.sql` (leaves `sql/tpcdi_validation.sql` untouched on disk).

### 4. Sustainability Telemetry (`scripts/sustainability.py`)
Separates **directly measured** metrics (`psutil` Python + `mysqld` CPU seconds, `ram_gib_seconds`, InnoDB `Innodb_data_written`/`Innodb_data_read`/`Innodb_os_log_written` deltas, `rows_per_cpu_second`, `ssd_write_bytes_per_row`) from transparently **modeled** estimates (`5.0 W` idle + `15.0 W` active CPU, `140 gCO2e/kWh` illustrative Belgium grid intensity).

## Verified SF3 Results (Overnight SF6–SF24 Pending)

| Metric | Reference Baseline Smoke (SF3)$^*$ | Optimized Pass 1 (SF3) | Optimized Pass 2 / Latest (SF3) |
|---|---:|---:|---:|
| Historical load (s) | 666.84 | 24.96 | **24.45** |
| Incremental load B2 + B3 (s) | 40.30 | 18.14 | **14.31** |
| Audit load (s) | 0.45 | 0.03 | **0.04** |
| **Total load (s)** | **707.58** | **43.16** | **38.84** (~18.2× vs smoke) |
| Peak Python / `mysqld` RSS (MB) | 1,833.5 / 6,972.0 | 443.6 / 1,968.0 | **381.8 / 1,943.2** |
| Visibility deadlocks / retries | N/A (off) | 0 / 0 (9 queries) | **0 / 0** (7 queries) |
| `tpcdi_audit.sql` | 215 / 236 OK (21 bugs) | **258 / 258 OK** | **258 / 258 OK** |
| Total CPU-s (`rows/CPU-s`) | [pending overnight] | 73.62 (62,204) | **57.71** (79,351) |
| SSD written (MiB, `B/row`) | [pending overnight] | 1,818.27 (416.31) | **1,650.91** (377.99) |
| Modeled energy / CO₂e (est.) | [pending overnight] | 1.3201 kJ / 0.0513 g | **1.0599 kJ / 0.0412 g** |

$^*$Baseline smoke numbers combine the earlier 14 GiB SF3 historical run (`tpcdi_ref_sf3_5bb3aff2`) with separately verified patched `incremental.py` and `audit.py` without `VisibilityWorker`. The Pass 2 database (`tpcdi_opt_sf3_10422590`) matched Pass 1 (`tpcdi_opt_sf3_40769598`) with **0 mismatches** across all 12 warehouse tables and all `DImessages` alerts.

*Note on remaining SF3 time:* `tpcdi_validation.sql` (including all 4 full fact-table joins) accounts for `14.95 s` (`3.23 s` B1, `6.28 s` B2, `5.45 s` B3) of `38.84 s` — actual incremental ETL work without validation is **`1.45 s` (B2)** and **`1.14 s` (B3)**. B2/B3 validation runs slower than B1 because `VisibilityWorker` scans the same tables concurrently.

*Documented spec-vs-audit deviations:* (1) `DimCustomer` Batch 1 tier/DOB alerts fire on `NEW` actions only to match `Audit`/`tpcdi_audit.sql`; (2) `DimTrade.BatchID` updates to the closing/updating batch to match `tpcdi_audit.sql` `DimTrade date check` (deviation from Clause 4.6.7.2).

## Running Overnight

1. Close heavy GUI apps (Chrome, Safari, Firefox, WhatsApp, etc.) to keep RAM free for SF24.
2. Connect the MacBook to AC power.
3. Run:
   ```bash
   .venv/bin/python -u -m scripts.run_overnight_tpcdi
   ```
   Optional flags: `--sf 3 6`, `--skip-baseline`, `--skip-optimized`, `--buffer-pool-gb 6`, `--visibility-interval 240`, `--drop-temp-db`.
