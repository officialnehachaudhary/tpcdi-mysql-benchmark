# TPC-DI MySQL Benchmark Overview

Short summary of the overnight benchmark comparing the reference TPC-DI repository (`ref_repo/TPC-DI-main`) against the optimized pipeline (`scripts/optimized_tpcdi.py`).

## What Is Being Run

One unified command runs **both** pipelines sequentially across scale factors **SF3, SF6, SF12, and SF24** (doubling from SF3 ≈ 267 MiB raw):

```bash
.venv/bin/python -u -m scripts.run_overnight_tpcdi
```

| Setting | Value |
|---|---|
| Scale factors | `SF3` (267 MiB), `SF6` (564 MiB), `SF12` (1.1 GiB), `SF24` (2.3 GiB) |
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

## Final SF3–SF24 Results (`results/overnight_20261223_154450_546e1b97/`)

All eight runs (baseline SF3→SF24, then optimized SF3→SF24) completed in one unbroken invocation on 23 Dec 2026 (~4 h). Totals = historical + both incremental updates + audit-file load.

| SF | Baseline Hist / Inc / Total | Optimized Hist / Inc / Total | Speedup (Total / Hist / Inc) | Audit (Base / Opt) | Deadlocks |
|---|---:|---:|---:|---|---:|
| **3** | 723.62 / 56.25 / **780.50 s** | 23.74 / 13.19 / **36.98 s** | **21.11×** (30.48× / 4.26×) | 237/258 / **258/258** | **0 / 0** |
| **6**\* | 1,467.74 / 104.58 / **1,572.84 s** | 53.21 / 29.70 / **82.98 s** | **18.96×** (27.58× / 3.52×) | 229/258 / 249/258 | **0 / 0** |
| **12** | 3,101.58 / 224.18 / **3,326.27 s** | 115.40 / 50.18 / **165.65 s** | **20.08×** (26.88× / 4.47×) | 235/258 / **256/258** | **0 / 0** |
| **24** | 6,913.65 / 539.49 / **7,453.65 s** | 251.77 / 99.40 / **351.23 s** | **21.22×** (27.46× / 5.43×) | 238/258 / **256/258** | **0 / 0** |

Historical throughput: baseline 5,618–6,434 rows/s vs optimized 154,282–191,205 rows/s.

**Sustainability (baseline → optimized):**

| SF | CPU time (s) | RAM·time (GiB·s) | InnoDB data written (MiB) | Modeled energy (kJ) |
|---|---:|---:|---:|---:|
| 3 | 798.4 → **60.7** (13.16×) | 4,095.6 → **132.5** (30.92×) | 10,595.7 → **1,729.9** (6.13×) | 15.88 → **1.10** (−93.10%) |
| 6 | 1,612.5 → **118.8** (13.58×) | 8,462.5 → **287.0** (29.49×) | 26,031.0 → **4,201.6** (6.20×) | 32.05 → **2.20** (−93.15%) |
| 12 | 3,440.4 → **293.8** (11.71×) | 19,442.4 → **777.9** (24.99×) | 65,277.1 → **9,889.8** (6.60×) | 68.24 → **5.23** (−92.33%) |
| 24 | 7,780.9 → **535.7** (14.52×) | 46,934.1 → **2,363.0** (19.86×) | 173,784.1 → **28,843.1** (6.03×) | 153.98 → **9.79** (−93.64%) |

*\*SF6 is retained to preserve the 2× doubling series; DIGen 1.1.0 emits 27 phantom `WatchHistory.txt` rows (`GNE..GNN` absent from `FINWIRE`: 10 B1, 4 B2, 13 B3, skipped with warnings in both pipelines) plus 541 rows across `GKT..GND` predating their security's `EffectiveDate` (absent on SF3/12/24). The 2 non-OK checks of the optimized pipeline at SF6/12/24 are DIGen 1.1.0's Batch 2/3 `C_DOB_TO` audit bug (flags DOBs up to `1918-08-22` despite `BatchDate = 2017-07-08/09`); both pipelines keep the spec-compliant 100-year cutoff.*

*Speedup + correctness note:* `ref_repo/TPC-DI-main` is **not** semantically exact as shipped (`229–238/258` audit OK plus a hidden `$119.49M` `FactCashBalances` Batch 2/3 overwrite bug missed by `tpcdi_audit.sql`, verified on Account 39). Results therefore report **both** runtime/sustainability gains and correctness gains; `ref_repo/` remains completely untouched on disk (`portability.diff` holds only crash-preventing compatibility patches).

## Reproducing From Scratch

Close heavy GUI apps and plug into AC power first, then run (set `TPCDI_MYSQL_BREW_SERVICE` to your Homebrew service name, e.g. `mysql@8.4`; default `mysql`):
```bash
TPCDI_MYSQL_BREW_SERVICE=mysql@8.4 .venv/bin/python -u -m scripts.run_overnight_tpcdi
```
Optional flags: `--sf 3 6`, `--baseline-sf ...`, `--opt-sf ...`, `--resume-from <dir>`, `--only-failed`, `--reuse-baseline-db SF=DBNAME`, `--skip-baseline`, `--skip-optimized`, `--strict-watch-symbols`, `--buffer-pool-gb 6`, `--visibility-interval 240`, `--drop-temp-db`.
