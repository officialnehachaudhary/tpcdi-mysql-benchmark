# TPC-DI-based MySQL warehouse

This master's project implements a brokerage data warehouse and measures
historical and incremental data integration using MySQL 8.4. It is an academic
TPC-DI-based implementation, **not an official TPC result**. The official audit
query and SF5 qualification comparison have not been performed.

## Status

Historical and incremental loaders have been implemented and individually
checked with SF3 source reconciliation and MySQL fixtures. End-to-end
orchestration and multi-scale experiments are still being verified. The
[project plan](documentation/project_plan.md) and
[decision log](documentation/decision_log.md) record evidence, open issues,
interpretations and limitations.

The loaders use generated audit inputs as source-count guards before the
automated audit phase, unlike the specified audit-phase ordering. A matching
count is not an official audit pass. Financial quarter availability and some
customer data-quality interpretations also require qualification comparison.

## Prerequisites

- Python 3.10 or later, Docker and Docker Compose.
- The TPC-DI 1.1.0 toolkit obtained under its license from
  <https://www.tpc.org/tpcdi/>. Place `DIGen.jar` and `PDGF` under
  `tools/DIGen/`; do not redistribute the toolkit.
- Sufficient disk and memory for generated datasets and retained databases.
  Compose supplies MySQL 8.4 and Java 8; do not use a production MySQL instance.

From PowerShell at the repository root:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d --wait db
.\.venv\Scripts\python.exe -m scripts.run_main
```

`run_main` generates or validates the data and invokes the shared load once
per selected scale factor. The default is SF3; every script below accepts
`--sf 3 5` for selected scales or `--all` for SF3, SF4, SF5, SF6 and SF10.
An existing incomplete dataset causes a failure rather than being overwritten.
SF4 is incomplete, and SF5 is marked untrusted after a generator writer
exception; both require explicit investigation rather than automatic removal.
Generated input and the toolkit are excluded from the code package.

```powershell
.\.venv\Scripts\python.exe -m scripts.generate_data --sf 3 5
.\.venv\Scripts\python.exe -m scripts.load_data --sf 3
.\.venv\Scripts\python.exe -m scripts.run_benchmark --sf 3 5
.\.venv\Scripts\python.exe -m scripts.run_main --all
.\.venv\Scripts\python.exe -m scripts.clear_results --all
.\.venv\Scripts\python.exe -m scripts.clear_results --all --yes
```

The standalone loading and benchmark commands require existing valid inputs.
Benchmark runs retain a uniquely named MySQL database and write per-scale JSON,
a CSV summary and, when metrics exist, PNG charts under `results/`. Results
mark the official audit unavailable; failed and unfinished runs are not
successes. Input files are hashed before and after each load; the pre-run read
can warm filesystem caches and influence timings. Cleanup previews managed
results unless `--yes` is given and never
deletes datasets, databases, Docker volumes or unrelated files. A separate,
explicit decision is required to remove retained databases.

Run Python tests with `.\.venv\Scripts\python.exe -m unittest discover -s tests`.
Set `TPCDI_MYSQL_INTEGRATION=1` to include integration fixtures that create
additional retained databases.

The course requires a PDF report for submission; this repository contains
the requested text-only [report source](documentation/report.tex) and
[template](documentation/report_template.tex). Their results sections must
be updated from verified experiments. See [setup.md](setup.md) for additional
setup context and [ROADMAP.md](ROADMAP.md) for the workload overview.
