# Setup Guide

Detailed environment setup for running the benchmark on macOS with native
Homebrew MySQL. The short version and the benchmark command are in
[README.md](README.md).

## 1. Prerequisites

* **Python 3.12** with the packages in `requirements.txt`.
* **Java 8** to run the TPC-DI data generator (`DIGen.jar`, which uses PDGF from 2015).
* **MySQL 8.4 or later** (the final experiment used Homebrew MySQL 26.7.0).
* **TPC-DI kit (DIGen 1.1.0)** in `tools/DIGen/` (from [tpc.org](https://www.tpc.org/tpcdi/); TPC EULA applies).
  `DIGen.jar` already bundles Apache Commons CLI, so nothing else needs to be downloaded.

```bash
# Java 8. On Apple Silicon use Zulu: the temurin@8 cask is x86_64 only (needs Rosetta).
# The cask runs a .pkg installer, so it asks for your sudo password.
brew install --cask zulu@8
brew install mysql@8.4 python@3.12

/usr/libexec/java_home -v 1.8   # path of the Java 8 JDK
mysql --version
```

`scripts/generate_tpcdi_data.sh` selects the Java 8 JDK through
`/usr/libexec/java_home -v 1.8` even if a newer Java is the default; set
`JAVA_HOME` to override.

## 2. MySQL configuration

1. **Configure `my.cnf` once** (Homebrew: `/opt/homebrew/etc/my.cnf`). Keep the
   existing `bind-address` lines and add:
   ```ini
   [mysqld]
   local_infile = 1                    # server side of LOAD DATA LOCAL INFILE
   max_allowed_packet = 256M

   [mysql]
   local_infile = 1                    # client side; otherwise pass mysql --local-infile=1
   ```
   Put the client option under `[mysql]`, not `[client]`: `mysqladmin` and
   `mysqldump` also read `[client]` and fail with `unknown variable 'local_infile=1'`.
   The benchmark settings (6 GiB buffer pool, temporary-table and join buffers,
   `innodb_flush_log_at_trx_commit = 2`) are applied by the orchestrator at run
   time and restored afterwards, so they do not need to be in `my.cnf`.

2. **Start and stop MySQL only while you work on the project:**
   ```bash
   brew services run mysql@8.4    # start now, NOT registered to start at login
   brew services stop mysql@8.4   # stop when done
   brew services list             # "started" while running, "none" when stopped
   ```
   `brew services start` and `brew services restart` also register MySQL to
   launch at every login. The orchestrator uses `restart` for its cold starts,
   so run `brew services stop mysql@8.4` after a benchmark.

3. **Check the server:**
   ```bash
   mysql -u root -e "SELECT VERSION(), @@local_infile;"   # @@local_infile must be 1
   ```
   Homebrew's `root` user has no password by default. Otherwise set
   `MYSQL_USER` / `MYSQL_PASSWORD` (and `MYSQL_HOST` / `MYSQL_PORT`) before
   running the benchmark. Each run creates its own uniquely named database, so
   no database or schema needs to be created by hand.

## 3. Generating source data

From the repository root:

```bash
scripts/generate_tpcdi_data.sh 3              # writes data/tpcdi/sf3/
scripts/generate_tpcdi_data.sh 24 "-Xmx4g"    # optional JVM options for PDGF (default -Xmx1g)
```

The script checks Java, refuses to overwrite a non-empty output directory and
runs `java -jar DIGen.jar -sf <N> -o data/tpcdi/sf<N>` from inside
`tools/DIGen/`. PDGF asks you to accept the TPC EULA interactively. Do not edit
`digen_report.txt`: its row counts are used by the benchmark metric.

| SF | Raw size | Historical rows |
|---:|---:|---:|
| 3  | 267 MiB | 4.5 M |
| 6  | 564 MiB | 9.4 M |
| 12 | 1.1 GiB | 19.2 M |
| 24 | 2.3 GiB | 38.8 M |

> **Linux note:** DIGen looks for the PDGF directory as lowercase `pdgf`. This
> works on the case-insensitive macOS file system; on Linux add a symlink:
> `ln -s PDGF tools/DIGen/pdgf`.

Expected output (all files use CRLF line endings):

```text
data/tpcdi/sf3/
├── digen_report.txt
├── Batch1_audit.csv, Batch2_audit.csv, Batch3_audit.csv, Generator_audit.csv
├── Batch1/   CustomerMgmt.xml, HR.csv, Prospect.csv, FINWIRE*, Trade.txt, TradeHistory.txt,
│             CashTransaction.txt, HoldingHistory.txt, DailyMarket.txt, WatchHistory.txt,
│             Date.txt, Time.txt, Industry.txt, StatusType.txt, TaxRate.txt, TradeType.txt,
│             BatchDate.txt, *_audit.csv
├── Batch2/   Customer.txt, Account.txt, Prospect.csv, Trade.txt, CashTransaction.txt,
│             HoldingHistory.txt, DailyMarket.txt, WatchHistory.txt, BatchDate.txt, *_audit.csv
└── Batch3/   same files as Batch2
```

## 4. Running the benchmark

```bash
brew services run mysql@8.4
TPCDI_MYSQL_BREW_SERVICE=mysql@8.4 .venv/bin/python -u -m scripts.run_overnight_tpcdi --sf 3 6
brew services stop mysql@8.4
```

`TPCDI_MYSQL_BREW_SERVICE` must match the Homebrew service name (the default is
`mysql`). Useful options: `--skip-baseline`, `--skip-optimized`,
`--resume-from <dir>`, `--only-failed`, `--buffer-pool-gb 6`,
`--visibility-interval 240`; see `--help` for the full list.
Close memory-heavy applications and keep the laptop on AC power for long runs.

## Windows / Docker

On Windows, use WSL2 with Docker Desktop (enable WSL integration for your
distribution) and run the modular loaders against the Compose database:

```bash
docker compose up -d --wait db                 # MySQL 8.4; schema created on first start
docker compose --profile tools run --rm digen  # generates SF3 into data/tpcdi/sf3/
python -m scripts.run_main --sf 3
```

`docker compose stop` stops MySQL and keeps its data; `docker compose down -v`
also deletes the database volume. The orchestrator above
(`run_overnight_tpcdi`) assumes native Homebrew MySQL.
