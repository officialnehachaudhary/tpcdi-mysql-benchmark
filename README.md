# TPC-DI on MySQL

An implementation of the TPC-DI 1.1.0 data-integration benchmark on MySQL,
built for the Data Warehouses course (ULB). We compare a public reference
implementation ([qasimkhan5x/tpc-di](https://github.com/qasimkhan5x/tpc-di),
kept mainly unmodified (minor bug fixes were made to run) in `ref_repo/`) with our own optimised pipeline at scale
factors 3, 6, 12 and 24. This is an academic evaluation, **not an official
TPC result**.

## Quick start (Windows WSL2)

With Python 3.12 and Docker Desktop's WSL integration installed, run in WSL
from the repository root:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
mkdir -p data/tpcdi
docker compose up -d --wait db
.venv/bin/python -u -m scripts.run_main --sf 3
```

This runs the modular benchmark, not the macOS baseline-versus-optimised comparison.

## Results

Final run: all eight runs in one unbroken session on an Apple M5 Pro MacBook
(24 GB), native Homebrew MySQL, identical 6 GiB buffer pool for both pipelines.
Totals cover the historical load, both incremental updates and the audit-file load.

| SF | Raw data | Baseline total | Optimised total | Speedup | Audit OK (baseline / optimised) |
|---:|---:|---:|---:|---:|---|
| 3  | 267 MiB | 780.5 s   | 37.0 s  | 21.1× | 237 / **258** of 258 |
| 6  | 564 MiB | 1,572.8 s | 83.0 s  | 19.0× | 229 / **249** of 258 |
| 12 | 1.1 GiB | 3,326.3 s | 165.7 s | 20.1× | 235 / **256** of 258 |
| 24 | 2.3 GiB | 7,453.7 s | 351.2 s | 21.2× | 238 / **256** of 258 |

The remaining failures of the optimised pipeline come from known DIGen 1.1.0
anomalies (Batch 2/3 customer age-range audit values; phantom `WatchHistory`
symbols at SF6). Details and sustainability metrics are in
[BENCHMARK_OVERVIEW.md](BENCHMARK_OVERVIEW.md).

## Repository layout

| Path | Contents |
|---|---|
| `scripts/optimized_tpcdi.py` | Optimised ETL pipeline (bulk `LOAD DATA`, streaming parsers, interval lookups) |
| `scripts/run_overnight_tpcdi.py` | Orchestrator: runs baseline and optimised pipelines for all SFs, audit, telemetry |
| `scripts/run_ref_benchmark.py` | Runs the reference baseline from a staged, portability-patched copy |
| `scripts/visibility_worker.py`, `scripts/sustainability.py` | Concurrent visibility queries; CPU / I/O / energy telemetry |
| `scripts/load_*.py` | Modular, unit-tested loaders (reference for the transformation rules) |
| `scripts/generate_tpcdi_data.sh` | Runs DIGen for one scale factor |
| `sql/` | Warehouse schema and the official validation / visibility queries |
| `ref_repo/TPC-DI-main/` | Reference implementation (unmodified) and the official audit query |
| `tests/` | Unit and fixture tests |
| `tools/DIGen/` | TPC-DI data generator (TPC EULA applies) |
| `documentation/` | TPC-DI specification and decision log |

## Quick start (macOS)

Requirements: Python 3.12, Java 8, Homebrew MySQL 8.4+. See [setup.md](setup.md)
for installing Java and configuring MySQL (`local_infile`, start/stop).

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 1. Generate source data (asks you to accept the TPC EULA)
scripts/generate_tpcdi_data.sh 3          # -> data/tpcdi/sf3/

# 2. Start MySQL, then run the benchmark
brew services run mysql@8.4
TPCDI_MYSQL_BREW_SERVICE=mysql@8.4 .venv/bin/python -u -m scripts.run_overnight_tpcdi --sf 3
brew services stop mysql@8.4
```

Without `--sf`, all four scale factors are run (about four hours). Results are
written to `results/overnight_<timestamp>_<id>/`. The orchestrator restarts
MySQL before every run with `brew services restart` (which also registers
login autostart; stop the service afterwards as shown), applies the benchmark
settings and restores the original ones when it finishes.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests
```

Set `TPCDI_MYSQL_INTEGRATION=1` to also run the integration tests against a live MySQL server.

## Alternative: Docker

The modular loaders can also run against MySQL in Docker:

```bash
docker compose up -d --wait db
.venv/bin/python -m scripts.run_main --sf 3
```
