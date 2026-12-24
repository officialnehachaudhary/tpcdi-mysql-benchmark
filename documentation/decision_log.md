# Decision log

This is a living record. Before each implementation phase, read its relevant
files and specification sections, refine the phase plan, and add decisions
with context, alternatives, consequences, and verification. Record changes to
earlier decisions rather than silently replacing them.

## D41: Final unbroken SF3--SF24 run supersedes the stitched D40 numbers

- **Context:** D40's SF12/SF24 baseline totals were stitched from separate
  runs. A later full sweep with the D39/D40 fixes ran in a single
  invocation (`results/overnight_20261223_154450_546e1b97`, 23 Dec 2026,
  ~4 h): baseline SF3, SF6, SF12, SF24, then optimized at the same SFs. All
  eight runs completed (return code 0), 0 deadlocks / 0 retries.
- **Decision:** This run is the canonical result for the README,
  `BENCHMARK_OVERVIEW.md` and the report. D40's numbers remain as history.
- **Results (total = hist + inc + audit load):** SF3 `780.50 -> 36.98 s`
  (`21.11x`), SF6 `1,572.84 -> 82.98 s` (`18.96x`), SF12 `3,326.27 -> 165.65 s`
  (`20.08x`), SF24 `7,453.65 -> 351.23 s` (`21.22x`); historical speedup
  `26.88x--30.48x`. Audit OK baseline `229--238/258`, optimized `258/258`
  (SF3), `249/258` (SF6), `256/258` (SF12, SF24); remaining failures are the
  DIGen anomalies documented in D39. Sustainability is now paired for all four
  SFs: CPU `11.71x--14.52x` lower, InnoDB data written `6.03x--6.60x` lower,
  modeled energy `-92.33%` to `-93.64%`.
- **Cleanup:** Removed the superseded SQL-only pipeline (`sql/02`--`05`,
  `scripts/load_audit.sh`), `ROADMAP.md`, the old `documentation/report.tex`
  and template, the outdated `documentation/project_plan.md` and
  `instruction.md`, and the unused `tools/DIGen/commons-cli-1.11.0/`,
  `DIGen_Build.zip`, `DIGen.asp` and `Note.txt`; merged `requirements-ref.txt`
  into `requirements.txt`.

## D40: Completed SF3--SF24 comparison (speedup + correctness + sustainability)

- **Context:** After fixing a `NameError` (`stripped = line.strip()`) introduced
  in `scripts/run_ref_benchmark.py:_run_phase_subprocess` (verified with a
  `symtable` zero-undefined-globals check across all 6 scripts plus a subprocess
  parser smoke test), the resumed sweep
  (`results/overnight_20261223_100318_0744c71c`) completed baseline SF6 end-to-end,
  baseline SF12 historical, and all 4 optimized SFs (SF3 resumed; SF6, SF12, SF24
  fresh). Both baseline SF12 and SF24 finished Batch 1 and Batch 2 cleanly, then
  crashed at Batch 3 on a copy-paste bug in `ref_repo/scripts/incremental.py`
  lines 791--799 (`invalid_dobs["MessageData"]` referenced dropped
  `invalid_tiers` columns).
- **Completion (`results/baseline_b3_completion_20261223`):**
  1. Patched `invalid_tiers` -> `invalid_dobs` in the staged patch layer of
     `scripts/run_ref_benchmark.py` (`ref_repo/` remains completely unmodified).
  2. Verified `tpcdi_ref_sf12_552d71b1` and `tpcdi_ref_sf24_3798f079` had clean
     Batch 1 + Batch 2 data and zero `BatchID >= 3` rows across all dimension and
     fact tables, cleared partial Batch 3 `DImessages`, and completed Batch 3 +
     `scripts.audit` + post-timing audit indexes + `tpcdi_audit.sql` under the
     shared 6 GiB pool with `VisibilityWorker` ON (MySQL cleanly restored).
  3. Saved the consolidated SF3--SF24 CSV and charts to
     `results/final_complete_sf3_sf24/` (explicitly tagging SF12/SF24 baseline as
     stitched `hist + B2 + B3` while leaving raw run directories untouched).
- **Complete SF3--SF24 results (shared 6 GiB pool, 0 deadlocks / 0 retries everywhere):**
  - **SF3:** Base `691.04 s` (`643.80 + 46.71 + 0.53`, `237/258`) vs Opt
    **`36.52 s`** (`23.32 + 13.12 + 0.04`, **`258/258`**) = **`18.92x`**
    (`27.61x` hist, `3.56x` inc).
  - **SF6** (kept per decision; DIGen SF6 anomalies documented): Base
    `1,514.85 s` (`1,406.83 + 107.49 + 0.53`, `229/258`) vs Opt **`81.85 s`**
    (`52.30 + 29.51 + 0.03`, `249/258`) = **`18.51x`** (`26.90x` hist, `3.64x` inc).
  - **SF12:** Base `3,266.80 s` (`3,059.20 + 207.03 + 0.57`, `235/258`) vs Opt
    **`164.42 s`** (`113.81 + 50.56 + 0.03`, **`256/258`**) = **`19.87x`**
    (`26.88x` hist, `4.09x` inc).
  - **SF24:** Base `7,492.67 s` (`6,974.49 + 517.60 + 0.58`, `238/258`) vs Opt
    **`354.22 s`** (`252.17 + 101.98 + 0.03`, **`256/258`**) = **`21.15x`**
    (`27.66x` hist, `5.08x` inc).
- **Paired sustainability (single unbroken runs; SF12/SF24 baseline stitched so omitted):**
  - **SF3:** CPU `710.46 -> 51.15 s` (`13.89x`), RAM `5,260.83 -> 131.34 GiB·s`
    (`40.06x`), SSD write `10,252.11 -> 1,825.07 MiB` (`5.62x`), redo
    `3,492.63 -> 568.58 MiB`, modeled energy `14.11 -> 0.95 kJ` (`-93.27%`,
    `0.5488 -> 0.0369 gCO2e`).
  - **SF6:** CPU `1,558.70 -> 143.51 s` (`10.86x`), RAM `9,804.38 -> 362.62 GiB·s`
    (`27.04x`), SSD write `25,590.16 -> 4,217.46 MiB` (`6.07x`), redo
    `7,220.00 -> 1,198.07 MiB`, modeled energy `30.95 -> 2.56 kJ` (`-91.72%`,
    `1.2038 -> 0.0996 gCO2e`).
- **Interpretation:** Report explicitly acknowledges **both** runtime/sustainability
  improvements and correctness gains (`229--238/258` + silent `FactCashBalances`
  overwrite bug on reference baseline vs `258/258` SF3, `256/258` SF12/24, and
  `249/258` SF6 with documented DIGen 1.1.0 anomalies).

## D39: Baseline correctness audit, overnight failure triage, and resume/rerun-failed CLI

- **Context:** The first full overnight run (`results/overnight_20261222_233807_11b178f5`,
  23:38--02:30, MySQL cleanly restored to `COMPILED` defaults) completed SF3
  end-to-end (`691.04 s` baseline vs `36.52 s` optimized = **`18.92x`**,
  `27.61x` historical, `3.56x` incremental; `0` deadlocks and `0` retries across
  all 6 `VisibilityWorker` runs), completed SF6/SF24 baseline historical
  (`1,388.09 s` / `6,974.49 s`), and completed SF12/SF24 optimized
  (`161.33 s` / `355.16 s`, `28.08x` SF24 historical speedup). However, baseline
  SF6/SF12/SF24 and optimized SF6 failed, and optimized SF12/SF24 scored
  `255/258`. Before fixing, we verified whether `ref_repo/TPC-DI-main` produces
  correct TPC-DI results.
- **Findings -- Is the reference baseline correct? NO.**
  Verified against `tpcdi_audit.sql`, raw source files, and this repo's own
  `scripts/load_*.py` loaders:
  1. `tpcdi_audit.sql` SF3: baseline `237/258` OK (`21` failures) vs optimized
     `258/258` OK.
  2. **Hidden `FactCashBalances` corruption in `ref_repo` (missed by
     `tpcdi_audit.sql`):** Batch 1 matches exactly (`-124,220,160,422.06`), but
     after Batches 2--3 baseline `SUM(Cash)` diverges by `$119.49M`
     (`-124,217,665,960.28` vs `-124,337,152,372.49`). Spot-checking Account 39:
     Batch 1 source sum = `-1,355,860.06`, Batch 2 delta = `-4,718.88`, expected
     = `-1,360,578.94` (exact match in `optimized_tpcdi.py`), whereas `ref_repo`
     overwrote the balance with `-4,718.88`.
  3. Structural differences vs `optimized_tpcdi.py` and `scripts/load_*.py`:
     missing SCD2 propagation (`DimAccount` `12,935` vs `16,211`; `DimSecurity`
     `2,400` vs `3,147`), duplicated `FactMarketHistory` (`1,309,036` vs
     `1,286,344`), and `Prospect.IsCustomer` (`3,422` vs `3,402`). Exact matches
     on all 6 reference tables, `DimBroker`, `DimCompany`, `Financial`,
     `DimTrade`, `FactHoldings`, and `FactWatches` on SF3.
- **Root causes & fixes applied (`ref_repo/` kept untouched):**
  1. **Bug in `scripts/optimized_tpcdi.py`:** Removed `or cur_st["Status"] != "ACTIVE"`
     when propagating changed `Prospect` demographics to `DimCustomer` (now
     matches both `tpcdi_audit.sql` line 497 and `scripts/load_incremental_customers.py`
     lines 202--215 while keeping `Prospect.IsCustomer` active-only).
  2. **DIGen 1.1.0 SF6 phantom `WatchHistory` symbols:** SF6 `FINWIRE*` has
     `4,398` securities (`max = AAAAAAAAAAAAGND`), `DailyMarket.txt` and
     `Trade.txt` stay `<= AAAAAAAAAAAAGMI`, but `WatchHistory.txt` references
     `GNE..GNN` (`10` B1 + `4` B2 + `13` B3 = `27` rows). Added opt-in
     `--skip-missing-watch-symbols` to `optimized_tpcdi.py` (enabled by default
     in `run_overnight_tpcdi.py`, override with `--strict-watch-symbols`) and a
     `pd.isna` skip in staged `ref_repo` `incremental.py:update_or_insert`, both
     emitting loud `WARNING|FactWatches|...` lines (`0` skipped on SF3/SF12/SF24).
  3. **DIGen 1.1.0 Batch 2/3 `C_DOB_TO` audit bug (documented, NOT gamed):**
     Batch 1 matches exact 100-year cutoff on every SF (`SF3: 8/8`, `SF12: 30/30`,
     `SF24: 85/85`), matching `scripts/load_incremental_customers.py`. In
     Batches 2--3 (`BatchDate = 2017-07-08/09`), DIGen's `Customer_audit.csv`
     flags DOBs up to `1918-08-22` (98.9 yr old) while ignoring `1918-11-29`.
     Both loaders retain the spec-compliant 100-year cutoff.
  4. **Staged `ref_repo` portability patches (`portability.diff`):**
     `df_cmp["SPrating"].fillna("")` in `historical.py:674` (SF12 `TypeError`
     on `NaN`), SQL apostrophe escaping in `incremental.py:697-710` (SF24
     `O'HEARN` syntax crash; `address2 = address1.upper()` bug left intact), and
     `pd.isna` skip on `FactWatches` (SF6 `nan` crash).
  5. **Rerun flexibility in `scripts/run_overnight_tpcdi.py`:** Added
     `--baseline-sf`, `--opt-sf`, `--resume-from`, `--only-failed`, and
     `--reuse-baseline-db SF=DBNAME` (validating `BatchID >= 2` row count is 0
     and clearing stale visibility rows before incremental reuse). Confirmed
     `tpcdi_ref_sf24_3798f079` is clean Batch-1-only; `tpcdi_ref_sf6_74a03635`
     is dirty (half-loaded Batch 2) and must rerun from scratch.
- **Verification:**
  - All 3 new `ref_repo` patches apply and compile cleanly; `ref_repo/` clean;
    `98/98` unit tests pass (`skipped=4`); CLI parsing checks pass.
  - Live optimized SF6 (`results/overnight_20261223_093159_2ee8aa7e`,
    `tpcdi_opt_sf6_82fa8e0e`): completed in **`84.59 s`** (`54.71 s` hist,
    `29.78 s` inc, `0.04 s` audit load; `661.0 MB` py RSS, `2,929.2 MB` `mysqld`
    RSS; `136.07` CPU-s, `4,226.15 MiB` SSD, modeled `2.464 kJ` / `0.0958 gCO2e`;
    `3` vis queries, **`0` deadlocks, `0` retries**). Skipped exact `10 + 4 + 13`
    phantom symbols. Audit: **`249/258` OK** (`DimCustomer demographic fields` =
    **OK**; 9 non-OK = 2 DIGen `C_DOB_TO` B2/3 + 6 `FactWatches` row/active count
    mismatches from the 27 skipped phantom rows + `FactWatches SK_SecurityID`
    because 541 SF6 `WatchHistory` rows across 60 securities `GKT..GND` predate
    their security's `FINWIRE` `EffectiveDate`, causing `bisect_right - 1 == -1`
    wraparound — a second SF6 DIGen anomaly absent on SF3/SF12/SF24). MySQL
    restored cleanly.

## D38: Unlimited overnight timeouts, second runtime-reduction pass, and colleague overview

- **Context:** To obtain actual completion times across the overnight SF3--SF24
  comparison (without capping slow baseline phases or `tpcdi_audit.sql`), we
  removed default timeouts, pursued additional CPU/query optimizations in
  `scripts/optimized_tpcdi.py`, and created a concise `BENCHMARK_OVERVIEW.md`
  for colleagues.
- **Decisions:**
  1. **Unlimited default timeouts (`0` = no timeout):** Set
     `--baseline-timeout-sec`, `--opt-timeout-sec`, and `--audit-timeout-sec`
     defaults to `0` in `scripts/run_overnight_tpcdi.py`, and `timeout_sec=0` /
     `query_timeout_sec=0` defaults in `run_tpcdi_audit()` and
     `VisibilityWorker`, mapping `0` to `None` / MySQL `max_execution_time = 0`.
  2. **Additional `scripts/optimized_tpcdi.py` optimizations (preserving exact
     semantics):**
     - Replaced per-row `Decimal` math in `FactMarketHistory` (`PERatio`,
       `Yield`) and `DimTrade` (commission/fee alerts) with exact integer
       fixed-point cents arithmetic (`_div_round_half_up`, tie-away-from-zero
       matching `Decimal` `ROUND_HALF_UP`).
     - Added per-key interval lookup caches (`last_sec`, `last_acct`,
       `last_cust`, `last_eps`), monotonic cursor walk in `FactCashBalances`,
       `time_sk` `HH:MM:SS` aliases, and buffered 25,000-row TSV writes.
     - Reused live Batch 1 state across Batches 2 and 3 via `state_cache`
       (`broker_sk`, `cust_cur`, `acct_cur`, `accts_by_cid`, `old_prospects`,
       `sec_cur`, `eps_ranges`, and trailing 52-week `highs`/`lows` deques),
       keeping SQL fallbacks when `_run_incremental_batch` is invoked standalone.
     - **Caught and fixed regression during live SF3 verification:** An initial
       `STRAIGHT_JOIN` across `DimCustomer` and `DimSecurity` without a join
       predicate created a cartesian product (`|touched_cids| x |touched_symbs|`)
       and stalled Batch 2 `FactWatches`. Replaced it with a compact
       `TempWatchKeys` temporary table containing only distinct external
       `(CustomerID, Symbol)` cancellation pairs, driving index lookups through
       `idx_customer_history`, `idx_security_history`, and `idx_watch_placement`.
     - Rewrote `UNION` to `UNION ALL` in memory when executing
       `sql/tpcdi_validation.sql` (all 24 branches are distinct; the SQL file on
       disk stays untouched) and split FK/index timing from validation timings.
  3. **Colleague summary:** Added `BENCHMARK_OVERVIEW.md` at repo root.
- **Verification (SF3, `results/overnight_20261222_225945_30def092`):**
  - `py_compile` clean; `98/98` unit tests pass (`skipped=4`); `ref_repo/` clean.
  - Optimized SF3 (`tpcdi_opt_sf3_10422590`, shared 6 GiB pool, 2 s visibility,
    unlimited timeouts): **`24.45 s`** historical (`DimTrade` `2.74 s`,
    `FactWatches` `2.76 s`, `FactMarketHistory` `6.99 s`,
    `batched_FKs_and_indexes` `3.25 s`, `validation_b1` `3.23 s`), **`14.31 s`**
    incremental (`7.73 s` B2 = `1.45 s` ETL + `6.28 s` validation; `6.59 s` B3 =
    `1.14 s` ETL + `5.45 s` validation; `FactMarketHistory` inc `0.080 s` +
    `0.038 s` vs `2.17 s` + `1.54 s`; `FactWatches` inc `0.58 s` + `0.42 s` vs
    `1.08 s` + `0.86 s`), `0.04 s` audit load = **`38.84 s` total** (`-10.0%` vs
    `43.16 s`; **`~18.2x`** vs `707.58 s` reference smoke run).
  - Exact parity vs `tpcdi_opt_sf3_40769598`: **`0` mismatches** across all 12
    warehouse tables (including rounded `PERatio`, `Yield`, 52-week extrema/SKs,
    `DimTrade` amounts/BatchIDs) and all `DImessages` alert/diagnostic/status rows.
  - Audit: **`258/258` OK** (0 non-OK). Visibility: `7` queries, **`0` deadlocks,
    `0` retries** (max gap `5.38 s`).
  - Peak RSS: `381.8 MB` Python (`-14.0%`), `1,943.2 MB` `mysqld`.
  - Sustainability: **`57.71` CPU-s** (`-21.6%`, `79,351` rows/CPU-s),
    `79.59` GiB·s RAM (`-7.6%`), `1,650.91 MiB` SSD written (`-9.2%`,
    `377.99` B/row), `571.85 MiB` redo, modeled `1.0599 kJ` (`0.0412 gCO2e`,
    `-19.7%`).
  - MySQL restored cleanly to compiled defaults.

## D37: Deadlock-safe visibility, shared 6 GiB buffer pool, 258/258 audit, and sustainability metrics

- **Context:** Following review of the reference repo's future work items
  (deadlock-free visibility queries during incremental updates; passing all
  audit checks), SF24 RAM overspill concerns, and a request for sustainability
  metrics across both runs, we hardened the overnight benchmark suite without
  altering `ref_repo/TPC-DI-main` ETL logic.
- **Decisions:**
  1. **Deadlock-safe concurrent `VisibilityWorker` (`scripts/visibility_worker.py`):**
     Naive `INSERT INTO DImessages SELECT ...` under MySQL's default
     `REPEATABLE READ` holds shared next-key/gap locks across fact and dimension
     tables, deadlocking with concurrent incremental DML. The worker instead
     uses a dedicated connection with `READ COMMITTED` isolation and executes
     each count/join `SELECT` inside `START TRANSACTION READ ONLY` (pure MVCC
     snapshot, zero row/gap locks on warehouse tables), commits the read-only
     snapshot, appends the compact rows to `DImessages` in a separate short
     transaction, and retries MySQL errors `1213`/`1205` with exponential
     backoff. It runs during incremental updates for **both** baseline
     (`scripts.incremental`) and optimized (`PHASE|INCREMENTAL_START..END`).
  2. **Shared `6 GiB` buffer pool (scientific validity):** Lowered the default
     `innodb_buffer_pool_size` in `scripts/benchmark_env.py` from `14 GiB` to
     `6 GiB` (matching `TPC-DS_report.tex` Group A), along with `512 MiB` temp
     tables and `128 MiB` join buffer, applied **identically** to both baseline
     and optimized runs. Increasing the buffer pool only for the optimized run
     would confound software optimization with hardware/RAM allocation and is
     avoided for the primary comparison.
  3. **Audit alignment (`258/258` OK on optimized SF3):** Updated
     `scripts/optimized_tpcdi.py` to match the generator `Audit` table and
     official `tpcdi_audit.sql`:
     - `DimCustomer` Batch 1 `Invalid customer tier` (251) and
       `DOB out of range` (8) alerts are emitted on `NEW` actions only
       (verified against `CustomerMgmt.xml`: `UPDCUST` changed/unchanged and
       `INACT` accounted for the extra 95 tier and 1 DOB alert).
     - `DimTrade.BatchID` is updated to the closing/updating batch (matching
       `ref_repo` and `tpcdi_audit.sql` `DimTrade date check`). This is an
       **explicitly documented deviation** from Clause 4.6.7.2 line 3735,
       which states `BatchID` is set at initial creation.
     - For the reference baseline, added post-timing `ensure_audit_indexes()`
       (invoked **only after** baseline ETL timings and I/O deltas are recorded)
       so `tpcdi_audit.sql` finishes without altering baseline ETL logic or
       timings. Reference baseline bugs remain intentionally unfixed.
  4. **Sustainability telemetry (`scripts/sustainability.py`):** Records both
     directly **measured** metrics (`python_cpu_seconds`, `mysqld_cpu_seconds`,
     `total_cpu_seconds`, `ram_gib_seconds`, InnoDB `Innodb_data_written`,
     `Innodb_data_read`, `Innodb_os_log_written`, `Created_tmp_disk_tables`,
     `rows_per_cpu_second`, `ssd_write_bytes_per_row`, auxiliary `ioreg`
     battery context) and transparently **modeled** estimates (`est_energy_kj`,
     `est_energy_wh`, `est_co2e_g`, `rows_per_est_joule`) using configurable
     assumptions (`5.0 W` idle base matching observed MacBook `SystemLoad`,
     `15.0 W` active CPU marginal draw, `140 gCO2e/kWh` illustrative Belgium
     grid intensity). Outputs `sustainability_comparison.csv` and
     `comparison_sustainability.png`.
- **Verification (SF3, `results/overnight_20261222_223548_59cbbc65`):**
  - `run_overnight_tpcdi.py --skip-baseline --sf 3 --visibility-interval 2`
    completed in `43.16s` ETL (`24.96s` historical, `9.83s` + `8.31s`
    incremental, `0.03s` audit load) under the shared `6 GiB` buffer pool
    (`443.6 MB` Python RSS, `1,968.0 MB` `mysqld` RSS, `8,210.4 MB` free RAM).
  - Concurrent `VisibilityWorker`: **`9` queries, `0` deadlocks, `0` retries**,
    max gap `4.39s`.
  - Adapted `tpcdi_audit.sql`: **`258 / 258` OK (0 non-OK)**, including all 22
    visibility row-count and joined row-count checks.
  - Post-timing baseline audit (`tpcdi_ref_sf3_5bb3aff2`, `ensure_audit_indexes`
    in `0.64s`): completed in `29.89s` with **`215 / 236` OK (`21` non-OK)**,
    exposing the reference repo's genuine SCD2/join/row-count/nameplate bugs
    (left unfixed to preserve the baseline).
  - Measured sustainability (SF3 optimized): `73.62` CPU-s (`62,204`
    rows/CPU-s), `86.09` GiB·s RAM, `1,818.27 MiB` SSD written (`416.31`
    bytes/row), `572.0 MiB` redo written; modeled `1.3201 kJ` (`0.0513 gCO2e`).
  - Note: `information_schema.TABLES.DATA_LENGTH` reported `356.17 MB` here
    versus `64.73 MB` earlier because InnoDB updates cached table-size
    estimates asynchronously without `ANALYZE TABLE`.
  - Compile checks and 98/98 unit tests pass; MySQL defaults restored cleanly.

## D36: Verified SF3 optimized results, audit adaptation, and overnight readiness

- **Context:** Validated the unified overnight runner
  (`scripts/run_overnight_tpcdi.py`), the optimized pipeline
  (`scripts/optimized_tpcdi.py`), and the MySQL-adapted automated audit
  (`_prepare_mysql_audit_sql()` in `scripts/run_ref_benchmark.py`) end-to-end on
  SF3 before handing off the overnight SF3/SF6/SF12/SF24 run to the user.
- **Audit adaptation findings (`validation/tpcdi_audit.sql`):**
  1. Even after adding `DImessages` and `Audit` indexes, raw
     `tpcdi_audit.sql` timed out because it uses DB2 `Date-1 day` arithmetic
     and drives 10+ full-table date-range checks from
     `from Audit a where BatchID in (1, 2, 3)` (re-scanning fact tables once
     per `Audit` row — 1,402× at SF3!).
  2. `_prepare_mysql_audit_sql()` leaves `ref_repo/` untouched, rewrites
     `Date-1 day` to `DATE_SUB(Date, INTERVAL 1 DAY)`, and materializes the
     batch-ID driver tables (`1,2,3`, `2,3`, `1`, and distinct `DImessages`
     batches). This cut `tpcdi_audit.sql` execution from `>5,317s` (hang) to
     `29.56s` on the SF3 optimized database.
- **Verified SF3 comparison (preliminary smoke baseline vs overnight-runner optimized):**
  - Reference smoke baseline (`tpcdi_ref_sf3_5bb3aff2` + verified patched
    `incremental.py` + `audit.py`): `666.84s` historical (`563.34s` in `fk.sql`),
    `40.30s` incremental (`21.38s` + `18.48s`), `0.45s` audit load = **`707.58s`
    total** (note: `incremental.py` ran separately after fixing the silent
    `read_sql_table("prospect")` thread crash; peak RSS `1,833.5 MB` Python,
    `6,972.0 MB` `mysqld`).
  - Optimized via `run_overnight_tpcdi.py --skip-baseline --sf 3`
    (`results/overnight_20261222_213326_fb64ab3a`, `tpcdi_opt_sf3_0ef13bd4`):
    `24.77s` historical (`6.49s` batched FKs + indexes + validation, `6.84s`
    `FactMarketHistory`, `3.45s` `DimTrade`, `2.91s` `FactWatches`, `1.27s`
    `FINWIRE_Comp_Fin_Sec`, `0.75s` `Cust_Acct_Prospect`), `16.17s` incremental
    (`8.11s` + `8.05s`), `0.03s` audit load = **`40.99s` total** (**~17.3×
    faster** than the smoke baseline; `1,421` derived rps vs `330` preliminary
    Docker run; peak RSS `455.1 MB` Python, `2,656.3 MB` `mysqld`).
- **Audit and data-quality verification (SF3):**
  - Row counts and aggregate checksums match the reference SF3 database exactly
    for `DimBroker` (4,293), `DimCompany` (1,500), `Financial` (98,576),
    `FactCashBalances` Batch 1 (330,461), `FactHoldings` Batch 1 (362,342), and
    `FactWatches` Batch 1 (719,875).
  - Differences vs `ref_repo` correspond to spec bugs in `ref_repo`: missing
    company-to-security and customer-to-account SCD2 propagation, 258 dropped
    Batch 1 `DimTrade` rows, 22,692 duplicated Batch 1 `FactMarketHistory` rows,
    and overwritten `Prospect.BatchID` on unchanged rows.
  - Adapted `tpcdi_audit.sql` on `tpcdi_opt_sf3_0ef13bd4` scored **`232 / 236`
    OK**. Three earlier failures in `optimized_tpcdi.py` were caught and fixed
    (`Prospect.SK_RecordDateID`/`SK_UpdateDateID` ordering per Clause 4.6.14,
    and clearing `DimCustomer.AgencyID`/demographics on non-match during
    `UPDCUST`). The remaining 4 non-OK checks are documented spec-vs-audit
    discrepancies:
    - `DimCustomer` Batch 1 alert counts (9 vs 8 DOB, 346 vs 251 tier): alerts
      emitted on `UPDCUST`/`INACT` per Clauses 4.5.4.4–4.5.4.5, whereas `Audit`
      counts `NEW` actions only.
    - `DimTrade date check` (Batch 1 & 2): Clause 4.6.7.2 requires retaining
      the initial `BatchID` on updates, whereas `tpcdi_audit.sql` checks
      `SK_CloseDateID` against the creating batch's window.
- **Overnight readiness and limits:** Full SF3–SF24 baseline sweep is NOT run
  yet (deferred to the user's overnight execution). Expected baseline risks:
  `fk.sql` and unindexed incremental `FactWatches` scale superlinearly (default
  per-phase baseline timeout set to `14,400s` = 4h), and pandas `ref_repo` on
  SF24 may create heavy RAM/swap pressure on 24 GiB unified memory — close
  browsers and heavy GUI apps before launching. `scripts/run_overnight_tpcdi.py`
  uses `caffeinate -dimsu`, backs up and restores MySQL vars automatically,
  writes CSVs incrementally after each SF, and bounds `tpcdi_audit.sql` via
  `max_execution_time`.

## D35: Reference-repo SF3 smoke-test bugs, hang prevention, and optimized ETL design

- **Context:** Ran an SF3 smoke test (`ref_smoke_sf3`) via `scripts/run_ref_benchmark.py`
  to verify the reference implementation can run unattended overnight across
  SF 3, 6, 12, and 24 without crashing or hanging.
- **Evidence (overnight-killer bugs caught and fixed):**
  1. `restore_mysql_settings` failed because `restart_mysql` asserted
     `local_infile == 1` even after restoring its compiled default (`0`).
     Fixed via `require_local_infile=False` during restore.
  2. `ref_repo/scripts/historical.py:load_financial()` crashed with pandas
     `InvalidIndexError` when one FINWIRE file matched multiple SCD2 company
     versions; unlike `load_security()`, it omitted
     `sk_id_map = sk_id_map[~sk_id_map.index.duplicated(keep="last")]` (and same
     for `sk_name_map`). Added to the runtime patch layer (`portability.diff`).
  3. Pandas `2.2.3` turns `parse_dates` columns into stringified epoch
     nanoseconds when `dtype={"col": "str"}` is also set (`"1341619354000000000"`),
     causing `OutOfBoundsDatetime` on `Trade.txt`. Fixed by stripping redundant
     `"str"` dtype entries on `parse_dates` columns in the runtime patch layer.
  4. `ref_repo/scripts/incremental.py` failed on
     `pd.read_sql_table("prospect", con=engine)` (SQLAlchemy reflection is
     case-sensitive on macOS `lower_case_table_names=2` when created as
     `Prospect`) **inside a background thread**, exiting with code `0` and
     falsely reporting incremental complete in `0.86s`. Fixed by replacing with
     `pd.read_sql_query("SELECT * FROM Prospect", con=engine)`, re-raising thread
     exceptions, and failing any subprocess phase emitting `"Exception in thread"`
     or `"Traceback (most recent call last)"`.
  5. `validation/tpcdi_audit.sql` hung for `5,317s` (~1h28m) because it has
     unindexed correlated subqueries and joins against 249k+ `DImessages` rows.
     Added `SET SESSION max_execution_time` guard (verified cutoff cleanly at
     `60.09s`, MySQL error `3024`).
- **Measured SF3 reference smoke bottlenecks:**
  - Historical total: `666.84s` (of which `scripts/fk.sql` alone was `563.34s`
    = **84.5%** because each of ~28 FKs runs a separate `ALTER TABLE` full-table
    `COPY`; `FactMarketHistory`: `41.82s`; `DimTrade`: `12.89s`; `Financial`:
    `8.50s`; `DimAccount`: `7.24s`; `FactWatches`: `6.48s`; `DimCustomer`:
    `5.43s`; `DimCompany`: `5.31s`; `DimSecurity`: `4.93s`; `FactCashBalances`:
    `3.24s`; `FactHoldings`: `1.21s`).
  - Incremental (patched, verified on loaded SF3 DB): `40.30s` total (`21.38s`
    Batch 2 + `18.48s` Batch 3), dominated by `FactWatches` (`12.30s` + `9.44s`
    from per-row unindexed lookups).
  - Audit CSV load: `0.45s`.
- **Decision (optimization architecture in `scripts/optimized_tpcdi.py`):**
  1. Single persistent MySQL connection + 100% `LOAD DATA LOCAL INFILE` via TSV
     staging (zero `to_sql()`, zero `iterrows()`, zero per-row SQL/commits).
  2. Single-pass FINWIRE reader with `bisect` temporal lookup dicts in memory.
  3. C-speed `lxml.etree.iterparse` streaming for `CustomerMgmt.xml`.
  4. Verified globally date-ordered `DailyMarket.txt` across SF3/6/12/24
     (`out_of_order_dates=0`), enabling single-pass O(1)-amortized monotonic
     `deque`s per symbol for 52-week high/low with earliest-date ties.
  5. Batched indexes (`DImessages` indexes) and FK creation (one `ALTER TABLE`
     per table with `FOREIGN_KEY_CHECKS=0` during DDL, avoiding repeated table
     copies while retaining the full FK schema).
  6. Set-based incremental batches (targeted natural-key open-watch queries and
     temp-table `UPDATE ... JOIN` statements).
- **Decision (unified overnight script):** Per user direction, do not run the
  full SF3-SF24 baseline right now; package both the fixed reference baseline
  and the optimized pipeline into one overnight orchestrator
  (`scripts/run_overnight_tpcdi.py`) sharing the TPC-DS experimental setup.
- **Verification:** `task-216` verified patched `incremental.py` finishes SF3
  cleanly in `40.30s`; `task-239` verified `max_execution_time` cleanly aborts
  hung `tpcdi_audit.sql` at `60.09s`. Next: verify `scripts/optimized_tpcdi.py`
  on SF3 and compare row counts/audit checks against the baseline DB.

## D34: Scale factors 3/6/12/24, native macOS MySQL, and TPC-DS experimental setup

- **Context:** User requested ignoring prior scale-factor instructions in both
  the roadmap and reference repo and running at SF3 (~269 MB) and doubling for
  each subsequent size (`SF3`, `SF6`, `SF12`, `SF24`), running on native
  Homebrew MySQL (instead of Docker, which is not running on this MacBook),
  using a local Python virtual environment (`.venv`), and matching the
  experimental methodology from the adjacent `TPC-DS-MySQL` project (RAM
  allocation, `caffeinate`, app-interference checks, and clean error handling).
- **Evidence:** Existing datasets `data/tpcdi/sf3` (269 MB) and `sf8` (792 MB)
  scale at roughly 90-100 MB raw per SF. Native Homebrew MySQL `26.7.0` is
  running with compiled default `innodb_buffer_pool_size = 128 MiB`,
  `innodb_flush_log_at_trx_commit = 1`, `innodb_io_capacity = 10000/20000`,
  and non-persisted `local_infile = ON`. Existing databases (`tpcdi`,
  `tpcdi_stage`, `tpcds*`) must remain untouched. The reference repo
  `ref_repo/TPC-DI-main/` also contains `validation/tpcdi_audit.sql` (1,342
  lines), which was absent when D31/Phase 2 noted the official audit query as
  unavailable; it uses `||` string concatenation in six places, requiring
  `PIPES_AS_CONCAT` on the audit MySQL session.
- **Decisions:**
  1. Update `SCALE_FACTORS` to `(3, 6, 12, 24)` in `scripts/generate_data.py`
     and `scripts/mysql_runner.py` (with corresponding unit-test updates); add
     native mode support via `TPCDI_GENERATOR_MODE=native` and
     `TPCDI_MYSQL_MODE=native` while keeping Docker defaults intact. Retain
     existing `data/tpcdi/sf3` and untouched `sf8`.
  2. Generate `sf6`, `sf12`, and `sf24` natively with Azul Zulu Java 8
     (`-Xmx4g` for SF6/12, `-Xmx8g` for SF24), checking logs for uncaught Java
     thread exceptions and validating structurally with `validate_dataset`.
  3. Create `.venv` (Python 3.12) and install `requirements-ref.txt`
     (`matplotlib==3.10.8`, `pandas 2.2.3`, `numpy 1.26.4`, `lxml 6.2.1`,
     `sqlalchemy 2.0.59`, `mysql-connector-python 26.10.0`, `tqdm 4.70.2`,
     `psutil 7.2.2`).
  4. Mirror `TPC-DS-MySQL/scripts/run_overnight_benchmark.py` MySQL tuning via
     `SET PERSIST` in `scripts/benchmark_env.py` (14 GiB InnoDB buffer pool,
     1 GiB temp tables, 256 MiB join buffer, 64 MiB sort buffer, 8/16 MiB read
     buffers, `innodb_io_capacity = 4000/8000`, `innodb_flush_log_at_trx_commit = 2`,
     plus `local_infile = 1`), saving original variable values/sources and
     restoring them in `finally`. Note that MySQL `26.7.0` defaults I/O
     capacity higher (`10000/20000`) than the TPC-DS script (`4000/8000`).
  5. Restart Homebrew MySQL (`brew services restart mysql`) before each scale
     factor to flush InnoDB buffer pool, dirty pages, redo/undo state, and
     adaptive hash state so every SF starts identically cold. Document that
     macOS OS page cache is not purged (requires `sudo purge`).
  6. Wrap benchmark execution in `caffeinate -dimsu -w <pid>`. Detect, log, and
     warn about heavy running GUI apps rather than silently killing user apps
     (explicit `--quit-apps` allowlist protects critical apps such as Finder,
     Terminal, and Antigravity).
  7. Leave `ref_repo/TPC-DI-main/` unmodified; `scripts/run_ref_benchmark.py`
     copies it into `<run_dir>/ref_patched/`, applies minimal portability patches
     (env DB config, POSIX paths, CRLF `HoldingHistory.txt` line terminator,
     and lightweight step timers), saves `portability.diff`, and runs
     `historical`, `incremental`, `audit`, and `validation/tpcdi_audit.sql`.
     Visibility queries remain disabled in the reference baseline as shipped.
- **Alternatives:** Running on Docker MySQL 8.4 (daemon stopped, `docker` off
  PATH); editing `ref_repo/` in place (destroys clean baseline provenance);
  auto-killing all user apps (risks data loss and kills this session).
- **Consequences:** All benchmark runs target unique fresh databases
  (`tpcdi_ref_sf*`, `tpcdi_opt_sf*`). Dataset generation succeeded cleanly:
  SF3 (269 MB, 4.58M rows), SF6 (574 MB, 9.52M rows), SF12 (1.2 GB, 19.40M
  rows), SF24 (2.3 GB, 39.17M rows), zero Java thread exceptions.
- **Verification:** All four datasets passed `validate_dataset`. Next: run unit
  tests and execute an SF3 reference baseline smoke run before the full
  SF3/6/12/24 sweep.

## D31: Incremental market reconciliation and benchmark boundary

- **Evidence:** SF3 incremental batches 2 and 3 loaded 1,788 rows each in
  `tpcdi_sf3_770bdbfbe200440a914ad0c56639cf90`. Independent replay checked
  all 3,576 inputs, prices, volumes, yearly extrema and tie dates, EPS, yield,
  batch IDs and current dimension keys. No market alert or diagnostic was
  emitted; fixtures separately exercise missing and zero earnings.
- **Decision:** retain the existing preloaded audit inputs for loader count
  guards and make the divergence from clause 7.2.6 explicit. Do not equate
  count checks with the unavailable official audit.
- **Alternative:** redesign every loader to read audit counts without using
  the warehouse Audit table, then load it only during the audit phase.
- **Consequence:** orchestration can produce reproducible academic measurements
  but not a conforming benchmark run without that redesign and qualification.
- **Verification:** include audit availability and this deviation in output and
  report only measured results; independently verify PCRs and visibility.
- **Regression:** 82 tests passed with `TPCDI_MYSQL_INTEGRATION=1`, including
  all three opt-in integration fixtures; the default run passed with those
  three skipped.

## D32: Generator background-thread failure

- **Evidence:** SF5 generation emitted a Java `BufferOverflowException` from
  the cash-transaction writer. This can occur in a background thread, so the
  process exit status alone is not reliable evidence of complete output.
- **Decision:** retain the SF5 output and mark it untrusted; preflight refuses
  to reuse a dataset with a generation-failure marker. New generation keeps
  a marker until the process exits, no uncaught thread exception was reported,
  and structural validation succeeds.
- **Alternative:** delete the output and retry automatically.
- **Consequence:** incomplete or failed datasets require explicit inspection
  and a separately authorized recovery, not an automatic overwrite.
- **Verification:** unit tests exercise the thread-exception/successful-exit
  case, marker persistence, and preflight refusal.
- **Recovery:** the task-owned stuck SF5 generator container was stopped; its
  files and failure marker remain. A later SF10 generation completed and passed
  structural preflight (15,980,433, 67,451 and 67,381 reported rows). A fresh
  SF3 end-to-end attempt was started while that generator was active, so its
  timings cannot be interpreted as isolated measurements.

## D33: Measurement and cleanup orchestration

- **Decision:** run a single shared load per scale into a retained fresh
  database. Capture PCR-derived timings, visibility starts and cadence,
  generator report and hash, software/database settings, per-scale failures,
  CSV and PNG in unique result directories. Explicitly label the audit
  unavailable and the result unofficial.
- **Alternative:** load separately for validation and benchmark, or overwrite
  one shared result file and database.
- **Consequence:** interrupted records remain in progress and require
  inspection; source data and databases are not removed by result cleanup.
  The visibility worker uses independent MySQL client sessions.
- **Provenance update:** later runs hash every input before and after the load
  and record hashes for Python, SQL, Compose and requirements files. The
  initial SF3 run began before this feature and before subsequent orchestration
  edits, so it lacks those fingerprints and is preliminary. Pre-run hashing
  can warm filesystem caches and affect performance.
- **Verification:** 94 Python/MySQL tests passed; additional targeted tests
  checked successful and failed result persistence, actual PNG output, selected
  cleanup and separate-session visibility. A full SF3 run remains in progress.

## D01: Academic scope and claims

- **Decision:** implement and evaluate a reproducible TPC-DI-based MySQL
  warehouse for the course; do not claim official TPC certification without
  demonstrating every applicable requirement.
- **Alternative:** aim for a formally published TPC result.
- **Consequence:** report actual evidence and deviations, including limitations
  of durability, pricing, independent audit, or reference comparison.
- **Verification:** review every claim against captured results and the
  specification before handoff.

## D02: Implementation architecture

- **Decision:** use Python for orchestration and format parsing and MySQL SQL
  for relational staging and transformations.
- **Alternative:** shell/SQL with a separate XML parser.
- **Consequence:** declare and document a reproducible Python environment;
  test parsing and SQL independently and together.
- **Verification:** small input fixtures and MySQL integration tests.

## D03: Scale factors and input reuse

- **Decision:** support SF3, SF4, SF5, SF6 and SF10; default to SF3. Validate
  and reuse existing complete matching generated data; fail without overwriting
  incomplete or conflicting data.
- **Alternative:** fail for every existing nonempty input directory.
- **Consequence:** completeness checks and generator/version provenance are
  required before reuse.
- **Verification:** tests for complete, incomplete, mismatched and missing data.

## D04: Database isolation and loading

- **Decision:** use a fresh, uniquely named database per run. Benchmarking
  invokes the shared load pipeline once; the main command does not load twice.
- **Alternative:** reuse one mutable warehouse, or run a separate validation
  load before each benchmark.
- **Consequence:** retain run databases for inspection; do not silently drop or
  reset them. Database cleanup is outside result cleanup and requires separate
  explicit approval.
- **Verification:** tests for name collisions, call count and clean-run state.

## D05: Results, cleanup, and reports

- **Decision:** save per-run evidence, CSV result tables and PNG charts.
  Result cleanup is scoped, previewed, explicitly confirmed, and does not
  remove datasets, databases, volumes or the toolkit. Keep separate LaTeX
  template and report sources, using placeholders for unverified findings.
- **Alternative:** overwrite previous outputs or automatically purge all
  databases and generated data.
- **Consequence:** document result storage and retained database lifecycle;
  never treat missing results as successful measurements.
- **Verification:** scoped cleanup tests and inspection of report claims and
  result artifacts. Do not compile LaTeX or install a compiler.

## Phase 0: Documentation baseline

- **Context:** implementation status and documentation differ; the audit loader
  combines shell syntax with a SQL input path, and the loaders contain
  machine-specific paths.
- **Decision:** document these as unverified or incomplete and use
  [project_plan.md](project_plan.md) as the phase and acceptance-gate reference.
- **Alternatives:** present the repository as a finished benchmark or discard
  the existing work without assessing it.
- **Consequences:** each subsequent phase must reread the current code and
  applicable specification before its detailed plan and implementation.
- **Verification:** documentation review; execution evidence is still required.

## Phase 1: Generation entry point

- **Context:** the existing Bash script supports one SF and refuses every
  nonempty output directory; Compose already runs that script using Java 8.
  Windows has the Python launcher and Docker, while `python` and the MySQL
  client are not available directly on PATH in the inspected environment.
- **Decision:** add a standard-library Python entry point that selects one or
  more SFs and invokes the existing Compose generator only for absent data.
  Validate the report, expected files and audit pairs before reusing data.
- **Alternative:** duplicate generator execution logic or replace the existing
  working Bash/Compose integration.
- **Consequences:** Docker is needed to generate new inputs; existing input is
  never replaced. Structural preflight is not a content audit. Run database
  isolation remains a separate implementation task.
- **Verification:** focused temporary-directory tests plus a read-only check of
  the existing SF3 input; do not regenerate or delete existing data. Seven
  focused tests passed, and the existing SF3 passed structural preflight.
  The Windows launcher can execute the module as
  `py -m scripts.generate_data`; direct `python` is not available on PATH.
  The absent-data invocation was tested with a mock, not with a new DIGen run.

## Phase 1: Isolated MySQL initialization

- **Context:** Compose currently creates a fixed database on first volume
  initialization. That database may contain existing user data and cannot serve
  as the clean warehouse for a new run.
- **Decision:** generate a unique run database name, create it without
  `IF NOT EXISTS`, and execute the warehouse DDL against that name. Connect via
  the MySQL client in the running Compose container and do not pass its password
  as a command argument. Retain even partially initialized databases for
  inspection; never drop them automatically.
- **Alternative:** reuse, truncate, or recreate the Compose default database.
- **Consequences:** the Compose database service must already be running, and
  failures can leave a named partial database; initialization reports the name.
  Input loading and benchmark orchestration are separate work.
- **Verification:** test name validation, command construction and error
  propagation. Six focused tests passed, and a fresh database
  `tpcdi_sf3_73e174ba18a2439796308aee0738d31e` was initialized on the running
  MySQL service with 20 warehouse tables. It is retained for inspection.
  This does not verify transformation correctness or an end-to-end load.

## Phase 1: Generator standard input

- **Context:** an actual noninteractive SF4 generation received immediate EOF
  on standard input. PDGF repeatedly interpreted EOF as an invalid command and
  aborted. The incomplete SF4 directory is retained and must not be reused.
- **Decision:** keep the generator's input pipe open during execution, without
  sending answers or accepting a license on the user's behalf. Preserve the
  existing incomplete-data refusal.
- **Alternative:** feed responses to the generator or silently replace
  incomplete data.
- **Consequences:** generation still reports its license notice; incomplete
  inputs require explicit human handling. SF4 cannot be generated in place
  while its incomplete directory remains.
- **Verification:** SF6 generation completed and passed structural preflight
  with the input pipe held open. SF3 and SF6 reuse passed; the incomplete SF4
  was explicitly rejected without modification. All eight generator tests and
  six database initialization tests pass.

## Phase 2: Audit input loading

- **Context:** the existing shell loader sends a file containing zsh syntax to
  MySQL. Audit CSV data includes root, batch, and per-FINWIRE files; the
  specification's Appendix A refers to a separate `tpcdi_audit.sql` file that
  is not present in the project SQL directory.
- **Decision:** load audit CSVs with a strict Python parser and a transactional
  SQL insert into a fresh run database; check the inserted row count. Repair the
  legacy shell entry point without presenting the load itself as an audit.
- **Alternatives:** continue piping the mixed shell/SQL file, or declare audit
  success from the existence of generated CSVs.
- **Consequences:** malformed files and nonempty audit tables fail explicitly;
  actual audit comparisons and reference loading remain separate work.
- **Verification:** focused CSV tests and a fresh MySQL integration run using
  SF3, including checks for all FINWIRE audit files and NULL/decimal fields.

## Phase 2: Audit decimal representation

- **Context:** DIGen SF3 contains the audit value `31557600000`; the original
  MySQL `DECIMAL(15,5)` column cannot represent eleven integer digits.
- **Decision:** widen `Audit.DValue` to `DECIMAL(20,5)`, retaining five
  fractional digits while allowing up to fifteen integer digits.
- **Alternative:** truncate/round the value or silently omit its audit record.
- **Consequences:** MySQL permits a wider numeric range than the specified
  logical type; this implementation detail must be disclosed. The loader
  rejects values that cannot be represented exactly at five fractional digits.
- **Verification:** rerun the source-count reconciliation on a new database;
  retain the previously created database rather than resetting it. The fresh
  run database `tpcdi_sf3_a4a9fba53296440eba5f1099b3026dbf` loaded 1,402 rows
  from 238 audit files; all loaded rows matched the generated source, including
  the large decimal. Audit checks themselves have not run.

## Phase 2: Portable reference loading

- **Context:** the existing reference SQL embeds a personal absolute path and
  assumes CRLF. The six reference inputs are pipe-delimited; Date and Time
  contain textual boolean values.
- **Decision:** parse input files with explicit field mappings and types, then
  send bounded inserts in a transaction to the isolated run database. Require
  empty target tables and reconcile row counts; preserve all source files.
- **Alternative:** load hard-coded local paths or copy files into the running
  shared database container.
- **Consequences:** Python performs parsing within the load; benchmark timing
  must include it. Strict errors stop a run rather than silently coercing bad
  input. Performance requires measurement.
- **Verification:** focused malformed-input/boolean tests and SF3 reference
  values against MySQL. Every generated SF3 row matched its target row:
  25,933 dates, 86,400 times, 102 industries, 6 statuses, 320 tax rates and
  5 trade types. The load was performed in the retained test database named
  in the preceding entry.

## Phase 2: Message timestamp precision

- **Context:** the specification defines warehouse DATETIME values to
  millisecond precision and requires timing to 0.1 second; the existing
  `DImessages` column and phase queries used whole seconds.
- **Decision:** use MySQL `DATETIME(3)` and `CURRENT_TIMESTAMP(3)` in the
  validation and visibility queries.
- **Alternative:** retain second-resolution timestamps and compute timings
  from them.
- **Consequences:** record the MySQL-specific timestamp adaptation and use
  fresh databases for the new DDL; existing databases are not altered.
- **Verification:** fresh database
  `tpcdi_sf3_ec63619aa0944474b78f5f9c697c3465` stored `.123` as 123000
  microseconds and executed the validation and visibility queries, yielding
  one initialization PCR and 40 visibility messages. This verifies SQL
  execution, not concurrent visibility behavior.

## Phase 2: Official audit query availability

- **Context:** neither the project SQL directory nor the local DIGen build
  archive contains the separate `tpcdi_audit.sql` named in the specification.
  The official TPC-DI tools download requires the user to register and agree
  to the license before receiving a download link.
- **Decision:** retain the missing audit as an explicit limitation and do not
  register, accept terms, or substitute audit-input counts for an audit pass.
- **Alternative:** treat source-to-Audit ingestion reconciliation as the full
  warehouse audit.
- **Consequences:** an official audit remains blocked on a properly obtained
  query and its MySQL adaptation; other independent implementation can proceed.
- **Verification:** inspected the local archive entry names and the
  [official download page](https://www.tpc.org/TPC_Documents_Current_Versions/download_programs/tools-download-request5.asp?bm_type=TPC-DI&bm_vers=1.1.0&mode=CURRENT-ONLY).

## Phase 3: Historical broker snapshot

- **Context:** the existing broker SQL uses a developer-specific path and
  shared staging/database names. SF3 has 15,000 HR rows, including 4,293
  brokers; its generated `HR_BROKERS` audit value is 4,293.
- **Decision:** implement a portable CSV parser and transactional broker load
  into the isolated run database, following the reference and audit loads.
  Assign deterministic surrogate keys in source EmployeeID order and compare
  the broker count with the generated audit input.
- **Alternative:** reuse the hard-coded loader and shared staging database.
- **Consequences:** the loader requires an empty target, nonempty DimDate, and
  the loaded broker audit value. This count check is not the official audit.
- **Verification:** 30 focused tests passed. The retained SF3 database
  `tpcdi_sf3_a4a9fba53296440eba5f1099b3026dbf` contains 4,293 broker rows;
  every field reconciled with HR.csv and the earliest DimDate, accounting for
  MySQL CHAR retrieval's trailing-space semantics. The count equals the
  generated `HR_BROKERS` value, not an official audit pass.

## Phase 3: Historical company records

- **Context:** the existing company SQL has hard-coded database and file paths.
  SF3 contains 203 FINWIRE files and 1,500 CMP records. Company SCD2 change
  detection must distinguish changes in source values even if invalid ratings
  transform to NULL.
- **Decision:** parse ordered fixed-width CMP records, collapse changes by
  company/day, omit unchanged daily records, then insert history with reference
  lookups and required invalid-rating alerts in a transaction.
- **Alternative:** reuse the shared staging table and hash of transformed
  values in the legacy SQL.
- **Consequences:** the initial loader requires reference and audit inputs,
  retains all source files, and does not implement company-to-security
  propagation. It checks CMP source counts but does not execute the official
  audit.
- **Verification:** SF3 produced 1,500 versions and 154 alerts in retained
  database `tpcdi_sf3_a4a9fba53296440eba5f1099b3026dbf`; every target field
  and alert matched FINWIRE and reference sources, and the CMP count matched
  the generated audit inputs. Synthetic same-day, unchanged, invalid-rating,
  and SCD2 boundary cases passed against separate retained database
  `tpcdi_sf3_b9d0d4df9dd24482b5cfc0e353025bc3`. The initial MySQL attempt
  exposed a reference-comparison collation mismatch; it rolled back, and the
  explicit MySQL collation adaptation passed on retry.

## Phase 3: Historical financial records

- **Context:** FINWIRE financial records reference companies by either numeric
  CIK or company name and must resolve the company version effective at PTS.
  SF3 contains 98,576 FIN records of both reference widths.
- **Decision:** validate fixed-width fields and exact decimals, resolve
  temporal company keys from the loaded dimension, and transactionally insert
  Financial rows after checking `FW_FIN` input counts.
- **Alternative:** match only current companies or silently select one
  ambiguous historical match.
- **Consequences:** missing or ambiguous company matches fail the load; the
  count comparison is not the official audit. Exact name matching follows the
  generated FINWIRE source rather than relying on a case-insensitive database
  collation.
- **Verification:** SF3 loaded 98,576 Financial rows into the retained
  `tpcdi_sf3_a4a9fba53296440eba5f1099b3026dbf` database; every field and
  posting-date company reference matched FINWIRE and company history. The
  source count matched `FW_FIN`. CIK/name resolution across an SCD2 boundary
  was also verified on MySQL in
  `tpcdi_sf3_b9d0d4df9dd24482b5cfc0e353025bc3`; fixtures cover missing or
  ambiguous matches and invalid numeric precision.

## Phase 3: Historical security and company propagation

- **Context:** security records refer to company history, so a company update
  requires a corresponding security version even without a new SEC record.
  SF3 contains 2,400 SEC records for 1,998 distinct symbols.
- **Decision:** resolve each SEC reference to the company's natural identity
  at posting time, then merge daily SEC events with all company-version
  boundaries while the security is associated with that company.
- **Alternative:** load only SEC events or join every security to the current
  company record.
- **Consequences:** multiple changes on the same day produce one security
  version; historical lookups use half-open date intervals. Source audit
  counts remain distinct from an official audit.
- **Verification:** SF3 loaded 3,147 security versions for 1,998 symbols from
  2,400 SEC records into `tpcdi_sf3_a4a9fba53296440eba5f1099b3026dbf`.
  Independent checks covered every source event, target field, SCD2 boundary
  and company key; source count matched `FW_SEC`. The company-only and
  same-day change fixtures also passed on MySQL in
  `tpcdi_sf3_b9d0d4df9dd24482b5cfc0e353025bc3`.

## Phase 3: Historical customer, account and prospect dependency

- **Context:** historical customer versions need current demographic data from
  Prospect.csv, while Prospect.IsCustomer depends on the final active customer
  state. The XML omits unchanged fields and uses empty elements to clear
  values. SF3 has 4,728 NEW customer actions and 14,982 prospect rows.
- **Decision:** parse prospect input before processing XML; derive customer
  and account daily histories together; finalize prospect customer flags after
  the customer history is known. Match prospect attributes case-insensitively
  with corresponding NULLs treated alike.
- **Alternative:** load prospect flags before customers, overwrite missing
  XML fields with NULL, or treat customer updates independently of accounts.
- **Consequences:** customer/account/prospect loading must be coordinated and
  verified as a unit; early prospect parsing is not a completed table load.
- **Verification:** fixtures for absent versus empty fields, same-day updates,
  account propagation, demographic matching, alert boundaries, and source
  audit counts, followed by SF3 integration checks. Initial prospect parsing
  passed threshold and NULL-matching fixtures and parsed all 14,982 SF3
  records; there were no duplicate match keys. Subsequent SF3 integration
  loaded 6,440 customer versions, 16,110 account versions and 14,982 prospects
  into `tpcdi_sf3_a4a9fba53296440eba5f1099b3026dbf`. Fields, history keys,
  active-customer flags and 355 alert messages were reconciled against the
  parsed source; source counts matched selected audit inputs.
- **Interpretations needing qualification comparison:** missing gender remains
  NULL and nonempty invalid gender becomes `U`; a NULL or invalid tier causes
  an alert on each processed customer change. The source audit reports 251
  invalid tiers among NEW records, including missing tiers. The official
  comparison tool has not verified these interpretations or message counts.

## Phase 3: SF6 fresh-database integration

- **Context:** SF3 source reconciliation alone does not demonstrate that the
  loaders work at another requested scale.
- **Decision:** run the implemented historical dimensions against existing
  structurally validated SF6 inputs in a new retained run database.
- **Alternative:** extrapolate correctness from SF3.
- **Consequences:** this exercises a larger dataset but does not establish a
  complete benchmark, clean-machine reproduction or official qualification.
- **Verification:** database `tpcdi_sf6_ebeb9fd339704268b5c0274ecfe834c6`
  contains 8,559 brokers, 3,000 company versions, 258,055 financial rows,
  5,528 security versions, 13,074 customer versions, 33,782 account versions
  and 29,964 prospects. SQL checks found zero broken account/customer or
  security/company date ranges and zero gaps in account or security histories.

## Phase 4: Historical watch events and scalable staging

- **Context:** SF3 WatchHistory has 900,042 chronologically ordered events,
  including 720,710 activations and 179,332 cancellations. Cancellations must
  refer to the original placement even after dimension surrogate keys change.
- **Decision:** validate source event sequences, stream the source through
  client-local MySQL input into a temporary staging table, pair events by
  customer and symbol, and resolve placement-date dimension keys. Add
  natural-key/date lookup indexes to newly created warehouse schemas.
- **Alternative:** load all events into Python memory, issue one database
  command per record, or resolve cancellations using only current keys.
- **Consequences:** the Compose MySQL service must permit LOCAL INFILE for
  this loader. SQL errors and missing joins fail the transaction; no existing
  databases or files are removed. Staging and index creation are part of the
  measured pipeline if used in a benchmark.
- **Verification:** SF3 fresh database
  `tpcdi_sf3_f3ff95eaee0c48c9a986c923f5870cd0` loaded 720,710 placements from
  900,042 events, including 179,332 cancellations and 541,378 open watches.
  SQL checks found zero missing keys, invalid placement-date dimension ranges,
  backwards cancellation dates or wrong batch IDs. Separate fixture databases
  exercised same-day reactivation, cancellation across dimension changes,
  missing joins and conversion warnings without partial target rows.

## Phase 4: Watch placement grain

- **Context:** the existing `FactWatches` primary key excludes the possibility
  of removing and re-adding the same customer/security watch on the same day.
  The specification does not prohibit that sequence and stores only dates.
- **Decision:** retain a nonunique lookup index instead of enforcing the
  proposed unique key in newly created schemas.
- **Alternative:** reject otherwise valid event sequences or merge distinct
  same-day watches.
- **Consequences:** identical-looking fact rows are possible when separate
  same-day placements have the same date keys. Existing databases remain
  unchanged unless explicitly adapted for the isolated integration test.
- **Verification:** two same-day placements with different cancellation dates
  were stored in fresh MySQL fixture database
  `tpcdi_sf3_dcdb83b21a484cf1aa132aa96dd02192`.

## Phase 4: Historical daily cash balances

- **Context:** historical cash inputs are not necessarily ordered, and an
  account's surrogate key can change while its cumulative cash continues.
  SF3 contains 361,856 cash transactions.
- **Decision:** validate and stream source data into temporary staging, group
  by natural account/day, apply a cumulative sum across that natural account,
  and resolve the account/customer/date keys valid on each transaction day.
- **Alternative:** accumulate independently per surrogate key or depend on
  input ordering.
- **Consequences:** add a natural-account/date index to fresh schemas; strict
  checks reject missing or ambiguous dimension joins and nonrepresentable
  values without committing target rows.
- **Verification:** a MySQL fixture with unordered transactions checked
  same-day netting, negative balances and an account/customer surrogate-key
  change. Separate missing-join and conversion-warning fixtures failed
  explicitly without inserting rows. In retained SF3 database
  `tpcdi_sf3_f3ff95eaee0c48c9a986c923f5870cd0`, 361,856 input transactions
  produced 330,461 daily balances. An independent source calculation matched
  every balance and checked the account/customer temporal keys and batch IDs.
  All 54 unit tests passed after extracting shared numeric/timestamp parsing.
  The opt-in integration fixture can be rerun in PowerShell with
  `$env:TPCDI_MYSQL_INTEGRATION='1'; py -m unittest discover -s tests -p 'test_load_cash_balances.py' -v`.
  It creates and retains a new fixture database, including
  `tpcdi_sf3_06110b8af478414c92a71fe0c9ca77d0` from this run. These checks do
  not constitute the official audit.

## Phase 4: Historical trade loading plan

- **Context:** clauses 4.5.8.1--4.5.8.4 require one trade record with creation
  and optional closure dates, while security and account keys must remain those
  of the earliest encountered history event. The historical sources are ordered
  by trade ID, and the Time dimension lookup needs an index for a set-based load.
- **Decision:** validate and merge both streams by ID into a temporary local
  file; resolve keys using the earliest event and write trades and alerts in
  the same transaction. Add a time-value lookup index to newly created schemas.
- **Alternative:** load at closure-time dimension keys or issue per-row queries.
- **Consequences:** temporary disk space is required; unmatched or ambiguous
  history, reference, date, time or dimension joins fail explicitly. Existing
  warehouses are not modified except a task-owned fixture used for testing.
- **Verification:** paired-source unit tests cover ordering, unmatched IDs,
  numeric errors and invalid event sequences. MySQL fixtures checked open and
  closed trades spanning dimension versions, exact alert messages, missing
  keys and input warnings. Retained SF3 warehouse
  `tpcdi_sf3_f3ff95eaee0c48c9a986c923f5870cd0` loaded 390,978 trades from
  982,180 history events. An independent comparison checked every trade's
  source fields, event timestamps and temporal dimension keys; 38 commission
  alerts and 25 fee alerts match the generated audit counts. Qualification
  and the official audit remain pending.

## Phase 4: Historical holdings plan and grain

- **Context:** clauses 2.2.2.9 and 4.5.10 derive a holding fact for each
  holding-history record and do not require the current trade ID to be unique.
  The existing primary key on CurrentTradeID imposes an unsupported limit;
  SF3 happens to contain 362,342 distinct current trade IDs.
- **Decision:** preserve each source record and replace that primary key with
  a nonunique current-trade lookup index in new schemas. Resolve the current
  trade's close keys and price, and require the original trade to exist too.
- **Alternative:** reject or collapse valid records sharing a current trade.
- **Consequences:** duplicate-looking fact rows are possible; loading needs
  explicit source/target count checks and missing-trade detection.
- **Verification:** MySQL fixtures covered multiple holdings for one current
  trade, negative holdings and missing/incomplete trades. SF3 warehouse
  `tpcdi_sf3_f3ff95eaee0c48c9a986c923f5870cd0` loaded 362,342 records;
  independent comparison matched every source trade pair and quantity and
  checked all current-trade keys, prices and batch IDs.

## Phase 4: Historical market history plan

- **Context:** clauses 4.5.11.1--4.5.11.3 require calendar-year extremes
  across security versions, earliest-date ties, four-quarter EPS across company
  versions and an alert when no earnings exist. Historical DailyMarket ordering
  is not guaranteed. The Financial target stores quarter start but not the FIN
  posting date.
- **Decision:** sort validated market input locally by symbol/date and compute
  exact rolling extremes; join temporal dimensions in MySQL. Interpret the
  previous four quarters as the latest four financial quarters completed by the
  market date, using quarter start plus three months; use any available subset.
  A zero EPS sum yields NULL P/E with a diagnostic distinct from the specified
  missing-earnings alert. This interpretation needs qualification comparison.
- **Alternative:** assume file order, compare only identical surrogate keys, or
  silently divide by zero. The absent posting date cannot support a reliable
  announcement-availability calculation from Financial alone.
- **Consequences:** temporary disk and indexes are needed; missing joins and
  duplicates fail explicitly, and earnings availability is an explicit
  implementation assumption rather than a certification claim.
- **Verification:** hand-check ties, year boundaries, missing/zero EPS and
  cross-version lookups, then compare SF3 against independent calculations.
  An initial load into `tpcdi_sf3_f3ff95eaee0c48c9a986c923f5870cd0` exposed
  that its Financial table was empty: every market row was incorrectly
  classified as missing earnings. Those market facts and alerts are invalid,
  retained for diagnosis, and must not be used as evidence. The loader now
  requires Financial row counts to match the FINWIRE audit inputs before
  proceeding. A new isolated database
  `tpcdi_sf3_3bf022e44f844bab944a29e89fdd1d4e` was populated from the checked
  SF3 historical tables, including all 98,576 Financial rows; company-key
  mappings were checked before the copy. The corrected load produced 1,282,768
  market rows, with zero missing-earnings alerts and zero zero-EPS diagnostics.
  Per-day source counts, price sums and volume sums all matched, with no
  temporal invariant violations. An independent calculation verified 3,660
  rows across five securities, including extrema, earnings and yield.
  MySQL fixtures exercised missing earnings, zero EPS, changing dimension keys,
  exact messages and missing joins. The reproducible opt-in fixture runs with
  `$env:TPCDI_MYSQL_INTEGRATION='1'; py -m unittest discover -s tests -p 'test_historical_facts_mysql.py' -v`
  and retains its generated database. These results do not resolve the
  interpretation or demonstrate official qualification.

## Open schema question: trade identifier width

- **Context:** clause 2.2.1 defines source `TRADE_T` as NUM(15), whereas the
  DimTrade and FactHoldings field tables describe their trade identifiers as
  `IDENT_T`, NUM(11). The current schema and loaders enforce eleven digits.
- **Decision:** retain the declared target width for now and reject identifiers
  that exceed it explicitly; do not silently truncate them.
- **Consequence:** larger generated inputs must be checked before declaring all
  requested scale factors supported. Resolve the specification discrepancy
  against the licensed toolkit or qualification data before changing the DDL.

## Phase 5: Incremental customer, account and prospect plan

- **Context:** clauses 4.4.1 and 4.6.1/4.6.4/4.6.14 require one daily
  customer/account version per changed key, prospect-driven customer updates,
  propagation of customer keys and inactive status to accounts, and three
  prospect status messages. Customer and account CDC inputs are DSN-ordered.
- **Decision:** load the existing current snapshots, merge the incoming
  prospect snapshot and ordered CDC changes, calculate the final batch state,
  and apply expiration/insertion and prospect changes atomically. Use current
  broker, tax, status and date references and validate insert/update flags.
- **Alternative:** apply each CDC record directly, which could create multiple
  same-day dimension versions and miss prospect-driven propagation.
- **Consequences:** temporary in-memory state scales with current dimensions and
  prospects. Event-level alerts and final-state records must be distinguished;
  batch failures must leave no partial dimension/prospect changes.
- **Verification:** small repeated-update/propagation/unchanged-prospect
  fixtures, then Batch2 and Batch3 SF3 checks against generated audit counts,
  temporal invariants and required status messages.
  In `tpcdi_sf3_39aceaffea894e73b6b2b0db8d3e321c`, Batch2 created 19 customer
  and 44 account versions; Batch3 created 22 and 57. Each processed 14,982
  prospect rows, including 18 inserts and 27 changed rows. Selected CDC and
  prospect source counts matched their audit inputs; checks found no history
  gaps, duplicate natural-key/day versions, or invalid customer/account date
  ranges. Prospect messages and Batch2's one invalid-tier alert were checked.
  These checks do not constitute a qualification or official audit.

## Phase 5: Incremental cash plan

- **Context:** clause 4.6.8 uses the batch date and current account/customer
  keys, while the previous balance must be found across account versions.
- **Decision:** validate insert-only ordered CDC input and audited source count,
  aggregate by natural account, and add each delta to the latest earlier
  balance for that account. Resolve current keys and batch date unambiguously,
  and insert facts atomically with explicit duplicate/future-date rejection.
- **Alternative:** add to balances independently by surrogate account key.
- **Verification:** test same-day netting, negative changes, key changes,
  missing joins and repeat-batch refusal; reconcile both SF3 batches.
  The opt-in fixture
  `$env:TPCDI_MYSQL_INTEGRATION='1'; py -m unittest discover -s tests -p 'test_load_incremental_cash.py' -v`
  verified netting, a negative balance, an account-version change, missing
  joins, nonempty-batch replay and future-balance refusal. In SF3 warehouse
  `tpcdi_sf3_2f067dfd37b64c8d80da32e12bf5e421`, Batch2 produced 199 daily
  balances from 199 transactions and Batch3 produced 184 from 188. An
  independent source calculation matched every balance and temporal key.
  The final loader repeated both batches in
  `tpcdi_sf3_5061ac3293054d558a28092afb89e778` with no differences from the
  independently reconciled results. These are not official audit results.

## Phase 5: Incremental holdings plan

- **Context:** clauses 4.6.9 and 2.2.2.9 describe insert-only, DSN-ordered
  holding changes whose keys and price come from the current DimTrade record.
- **Decision:** reuse historical holding-field validation and temporal trade
  resolution for incremental inserts, preserving each source event and using
  the current batch ID. Refuse missing/incomplete trades and nonempty replay.
- **Verification:** MySQL fixtures for repeated current trades, negative
  holdings and rollback; SF3 Batch2/3 source reconciliation is dependent on
  the not-yet-implemented incremental trade loader.
  Unit tests and an opt-in MySQL fixture now pass, including source-order
  validation, repeated current trades, negative holdings, missing trades and
  replay rejection. The SF3 incremental warehouse
  `tpcdi_sf3_9866df2f63764f87af93d6595f954ae4` loaded 218 Batch2 and 208
  Batch3 holding events. All source identifiers and quantities matched, and
  checks found no differences from the corresponding trade keys and prices.

## Phase 5: Incremental trade plan

- **Context:** clause 4.6.7 requires DSN-ordered inserts and updates, original
  account/security keys and BatchID retained on updates, closure timestamps,
  and commission/fee alerts.
- **Decision:** apply validated events in source order in one MySQL
  transaction. Use current dimensions for new trades, retain prior keys for
  updates, and add an operational `LoadMarker` message to reject replay.
- **Alternative:** apply only the final source row, losing intermediate alert
  conditions or processing updates before their insert.
- **Consequences:** one SQL update per event may be slower at larger scales;
  timings must measure this. The additional nonstandard message type is
  permitted by clause 3.2.8 and is not an official audit result.
- **Verification:** fixture insert/update/close sequences, changed dimension
  versions, missing references, exact alerts and rollback; then SF3 Batch2/3.
  MySQL fixtures verified insert/update/close sequencing, preservation of
  preexisting keys and BatchID, exact alert text, missing-trade rollback and
  replay rejection. SF3 Batch2 applied 570 events, including 214 inserts;
  Batch3 applied 546 events, including 214 inserts. Independent comparison
  checked final source fields, create/close times and retained historical keys
  for all 686 affected trade IDs. These checks are not an official audit.

## Phase 5: Incremental watch plan

- **Context:** clause 4.6.11 requires active watches to use current dimension
  keys, while cancellation locates the original placement across changed keys
  and updates its date and BatchID. Multiple actions may occur on one day.
- **Decision:** apply validated DSN-ordered actions transactionally, require
  exactly zero or one open placement as appropriate, and identify open rows
  using natural customer/symbol values across dimension versions. Record a
  distinct operational load marker to detect repeated batches.
- **Alternative:** cancel using current surrogate keys or collapse all events
  for a day, losing valid reactivations.
- **Verification:** fixtures covering same-day reactivation, dimension-key
  changes, missing/duplicate open watches, rollback and replay, followed by
  independent SF3 batch comparisons.
  MySQL fixtures exercised cross-version cancellation, same-day reactivation,
  invalid event rollback and replay refusal. Each SF3 batch applied 2,098
  events, including 1,679 activations, in isolated warehouse
  `tpcdi_sf3_9cdcaf455b454ce08dfdaa365073fec4`. Independent replay checked
  all 4,196 events across 4,193 natural keys, including placements, removals,
  batch IDs and dimension keys. These checks are not an official audit.

## Phase 5: Incremental market-history plan

- **Context:** clause 4.6.10 requires current security keys and one-year
  extrema across security versions; prior fact rows are necessary to calculate
  the new values. The previous-four-quarters interpretation remains unresolved
  against qualification data as documented in the historical market decision.
- **Decision:** validate source and prior batch counts, then process dates
  chronologically inside a transaction, computing extrema from existing
  warehouse facts plus each incoming price. Retain the historical earnings
  interpretation and emit the specified missing-earnings alert; use a distinct
  diagnostic for zero EPS. Reject duplicate or earlier-than-existing source
  facts and replay using a load marker.
- **Alternative:** calculate extrema using only the incremental file, or
  overwrite previously loaded facts without recalculating their windows.
- **Consequences:** per-row historical lookups may be slower at larger scales;
  the limitation and the unqualified EPS interpretation must be measured and
  reported. Earlier dated late arrivals are explicitly rejected.
- **Verification:** fixtures for prior security versions, tie dates, missing
  and zero earnings, duplicate dates and rollback; independent SF3 batch
  comparisons against source and historical price windows.
