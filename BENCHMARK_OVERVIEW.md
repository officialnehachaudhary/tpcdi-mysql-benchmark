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

## Complete SF3–SF24 Results (`results/final_complete_sf3_sf24/`)

| SF | Baseline Hist / Inc / Total | Optimized Hist / Inc / Total | Speedup (Total / Hist / Inc) | Audit (Base / Opt) | Deadlocks |
|---|---:|---:|---:|---|---:|
| **3** | 643.80 / 46.71 / **691.04 s** | 23.32 / 13.12 / **36.52 s** | **18.92×** (27.61× / 3.56×) | 237/258 / **258/258** | **0 / 0** |
| **6**\* | 1,406.83 / 107.49 / **1,514.85 s** | 52.30 / 29.51 / **81.85 s** | **18.51×** (26.90× / 3.64×) | 229/258 / 249/258 | **0 / 0** |
| **12**† | 3,059.20 / 207.03 / **3,266.80 s** | 113.81 / 50.56 / **164.42 s** | **19.87×** (26.88× / 4.09×) | 235/258 / **256/258** | **0 / 0** |
| **24**† | 6,974.49 / 517.60 / **7,492.67 s** | 252.17 / 101.98 / **354.22 s** | **21.15×** (27.66× / 5.08×) | 238/258 / **256/258** | **0 / 0** |

**Paired sustainability (unbroken single-session comparisons):**
- **SF3:** CPU-s `710.46` → **`51.15 s`** (`13.89×`); RAM `5,260.83` → **`131.34 GiB·s`** (`40.06×`); SSD written `10,252.11` → **`1,825.07 MiB`** (`5.62×`); redo `3,492.63` → **`568.58 MiB`**; modeled energy `14.11` → **`0.95 kJ`** (`-93.27%`, `0.5488` → `0.0369 gCO2e`).
- **SF6:** CPU-s `1,558.70` → **`143.51 s`** (`10.86×`); RAM `9,804.38` → **`362.62 GiB·s`** (`27.04×`); SSD written `25,590.16` → **`4,217.46 MiB`** (`6.07×`); redo `7,220.00` → **`1,198.07 MiB`**; modeled energy `30.95` → **`2.56 kJ`** (`-91.72%`, `1.2038` → `0.0996 gCO2e`).
- **Optimized SF12 / SF24:** `261.11 / 555.63 CPU-s`, `810.54 / 2,156.45 GiB·s`, `10,310.87 / 25,922.57 MiB` SSD writes, modeled `4.74 / 10.11 kJ` (`0.1843 / 0.3930 gCO2e`).

*\*SF6 is retained to preserve the 2× doubling series; DIGen 1.1.0 emits 27 phantom `WatchHistory.txt` rows (`GNE..GNN` absent from `FINWIRE`: 10 B1, 4 B2, 13 B3, skipped with warnings in both pipelines) plus 541 rows across `GKT..GND` predating their security's `EffectiveDate` (absent on SF3/12/24).*
*†SF12/SF24 baseline totals stitch verified Batch 1 + Batch 2 runs (`overnight_20261223_100318_0744c71c` / `overnight_20261222_233807_11b178f5`) with the Batch 3 completion run (`baseline_b3_completion_20261223`) after patching a copy-paste `invalid_tiers`/`invalid_dobs` crash in staged `incremental.py`. The only 2 non-OK rows on SF12/SF24 optimized are DIGen 1.1.0's Batch 2/3 `C_DOB_TO` audit bug (flags DOBs up to `1918-08-22` despite `BatchDate = 2017-07-08/09`).*

*Speedup + correctness note:* `ref_repo/TPC-DI-main` is **not** semantically exact as shipped (`229–238/258` audit OK plus a hidden `$119.49M` `FactCashBalances` Batch 2/3 overwrite bug missed by `tpcdi_audit.sql`, verified on Account 39). Results therefore report **both** runtime/sustainability gains and correctness gains; `ref_repo/` remains completely untouched on disk (`portability.diff` holds only crash-preventing compatibility patches).

## Reproducing From Scratch

Close heavy GUI apps and plug into AC power first, then run:
```bash
.venv/bin/python -u -m scripts.run_overnight_tpcdi
```
Optional flags: `--sf 3 6`, `--baseline-sf ...`, `--opt-sf ...`, `--resume-from <dir>`, `--only-failed`, `--reuse-baseline-db SF=DBNAME`, `--skip-baseline`, `--skip-optimized`, `--strict-watch-symbols`, `--buffer-pool-gb 6`, `--visibility-interval 240`, `--drop-temp-db`.
