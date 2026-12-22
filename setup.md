# Environment Setup & Data Generation Guide

This guide covers the prerequisites, local environment configuration, MySQL database preparation, and source data generation using the official TPC-DI `DIGen.jar` utility.

For the supported Python orchestration, current status, and safe cleanup
instructions, use [README.md](README.md). Manual examples below are historical
context and do not establish an end-to-end audit.

---

## Windows: WSL2 and Docker Desktop

The macOS/Homebrew instructions below remain unchanged. On Windows, use WSL2 for the Linux shell and Docker Desktop for the MySQL and Java containers; Java and MySQL do not need to be installed in Windows.

### 1. Enable WSL2

In PowerShell, install or update WSL and check that the Ubuntu distribution uses version 2. Restart Windows if the installer requests it, then finish the Ubuntu first-run setup:

```powershell
wsl --install -d Ubuntu
wsl --update
wsl --list --verbose
```

If the listed Ubuntu version is `1`, switch it with `wsl --set-version Ubuntu 2`.

### 2. Enable Docker Desktop integration

In Docker Desktop settings, enable **Use the WSL 2 based engine**, then enable **Resources > WSL Integration > Ubuntu**. Start Docker Desktop. In the Ubuntu terminal, verify the integration:

```bash
docker version
docker compose version
```

### 3. Start the project

From PowerShell with the current directory set to the repository root, launch Ubuntu at that directory:

```powershell
$RepoPath = (Get-Location).Path
wsl.exe --distribution Ubuntu --cd "$RepoPath"
```

Then start MySQL and generate the requested supported smoke-test dataset:

```bash
docker compose up -d --wait db
docker compose --profile tools run --rm digen
```

The database schema is initialized automatically when the named MySQL volume is created for the first time. The generator is fixed to SF3 in Compose; DIGen v1.1.0 does not support SF1. The generator will refuse to overwrite a non-empty `data/tpcdi/sf3/` directory.

Verify the result and database:

```bash
test -s data/tpcdi/sf3/digen_report.txt
for batch in Batch1 Batch2 Batch3; do test -d "data/tpcdi/sf3/$batch" || exit 1; done
docker compose exec db mysql -uroot -plocal_tpcdi_root -e "SELECT VERSION(), @@local_infile; SHOW TABLES FROM tpcdi;"
```

To stop MySQL without deleting its data, run `docker compose stop`. Do not use `docker compose down -v` unless you intend to remove the named database volume.

---

## 1. Prerequisites

Ensure the following tools are installed and available on your system:

* **Java 8 (JDK or JRE)**: Required to run the TPC-DI data generator (`DIGen.jar`, which runs PDGF from 2015).
* **MySQL Server 8.0+**: Target data warehouse engine (developed against 8.4).
* **MySQL Client (`mysql`)**: Command-line utility for executing DDL/ETL SQL scripts.
* **TPC-DI Official Kit (DIGen v1.1.0)**: Downloaded from [tpc.org](https://www.tpc.org/tpcdi/), unzipped into `tools/DIGen/`.
  `DIGen.jar` already bundles Apache Commons CLI 1.2, so no separate Commons CLI download is needed.

### Installing on macOS (Homebrew)

```bash
# Java 8. On Apple Silicon use Zulu: the temurin@8 cask is x86_64 only (needs Rosetta).
# The cask runs a .pkg installer, so it asks for your sudo password.
brew install --cask zulu@8

# MySQL (configured and started in section 3; not registered to start at login)
brew install mysql@8.4
```

### Verify Installed Versions

```bash
/usr/libexec/java_home -v 1.8   # macOS: path of the Java 8 JDK
java -version                   # should report 1.8.x
mysql --version
```

`scripts/generate_tpcdi_data.sh` picks the Java 8 JDK through `/usr/libexec/java_home -v 1.8` even if a newer Java is the default; set `JAVA_HOME` to override.

---

## 2. Repository & Directory Structure

```text
tpcdi-mysql-benchmark/
├── tools/DIGen/            # Official TPC-DI kit (DIGen.jar, PDGF/) — TPC EULA, do not redistribute
├── scripts/
│   ├── generate_tpcdi_data.sh   # run DIGen for one scale factor
│   └── load_audit.sh            # load all *_audit.csv into the Audit table
├── sql/
│   ├── 01_create_schema.sql     # warehouse tables, DImessages and Audit
│   ├── 02_validation_queries.sql# ordered dumps of every table (result comparison)
│   ├── 03_Audit_queries.sql     # legacy zsh snippet, not an executable SQL query
│   ├── 04_load_references.sql   # legacy reference loader with machine-specific paths
│   ├── tpcdi_visibility_1.sql   # official visibility query 1 (TPC-DI kit)
│   ├── tpcdi_visibility_2.sql   # official visibility query 2 (TPC-DI kit)
│   └── tpcdi_validation.sql     # official validation query + phase complete record
├── data/tpcdi/sf<N>/       # Generated source data per scale factor [gitignored]
├── README.md
├── ROADMAP.md
└── setup.md
```

---

## 3. MySQL Server Configuration

TPC-DI ingestion relies heavily on bulk loading (`LOAD DATA LOCAL INFILE`) and large analytical joins.

1. **Configure `my.cnf` (once, before the first start).**
   Homebrew: `/opt/homebrew/etc/my.cnf`. Keep the existing `bind-address` lines and add:
   ```ini
   [mysqld]
   local_infile = 1                    # server side of LOAD DATA LOCAL INFILE
   innodb_buffer_pool_size = 8G        # ~1/3 of RAM on a 24 GB laptop; ~50-70% on a dedicated server
   innodb_redo_log_capacity = 2G       # MySQL 8.0.30+ (replaces innodb_log_file_size)
   max_allowed_packet = 256M
   sql_mode = STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION

   [mysql]
   local_infile = 1                    # client side; otherwise pass mysql --local-infile=1
   ```
   Put the client option under `[mysql]`, not `[client]`: `[client]` is also read by `mysqladmin`/`mysqldump`, which fail with `unknown variable 'local_infile=1'`.
   `my.cnf` is only read at server start: after editing it, stop and start MySQL again.
   Values saved with `SET PERSIST` (stored in `<datadir>/mysqld-auto.cnf`) override `my.cnf`; check with
   `SELECT VARIABLE_NAME, VARIABLE_SOURCE FROM performance_schema.variables_info WHERE VARIABLE_NAME = 'innodb_buffer_pool_size';`

2. **Start / stop MySQL only while working on the project.**
   ```bash
   brew services run mysql@8.4    # start now, NOT registered to start at login
   brew services stop mysql@8.4   # stop when done
   brew services list             # mysql@8.4 shows "started" while running, "none" when stopped
   ```
   Do not use `brew services start` or `brew services restart`: both also register MySQL to launch at every login.
   To apply `my.cnf` changes, run `stop` and then `run`.

3. **Check the server and create the target database** (Homebrew's root user has no password by default):
   ```bash
   mysql -u root -e "SELECT VERSION(), @@local_infile, @@innodb_buffer_pool_size/1024/1024/1024 AS buffer_pool_gb;"
   mysql -u root -e "CREATE DATABASE IF NOT EXISTS tpcdi CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
   ```
   `@@local_infile` must be `1`; if it is `0`, `my.cnf` was not picked up.

4. **Create the warehouse tables** in an empty database (from the repository root):
   ```bash
   mysql -u root tpcdi < sql/01_create_schema.sql
   mysql -u root tpcdi -e "SHOW TABLES;"   # 20 tables
   ```

---

## 4. Generating Source Data (`DIGen.jar`)

The TPC-DI data generator (`DIGen.jar`) produces deterministic datasets controlled by a **Scale Factor (`-sf`)**.

### Scale Factor Reference

| Scale Factor (`-sf`) | Approx. Disk Size | Recommended Use Case |
| :--- | :--- | :--- |
| `3` (Minimum) | ~300 MB | Local development, debugging, and fast iteration |
| `5` – `10` | ~500 MB – 1 GB | Integration testing and audit validation |
| `50`+ | ~5 GB+ | Performance benchmarking |

Currently SF 4 is used during development; SF 10 will be generated once the ETL pipeline is complete.

### Run the Data Generator

From the repository root:

```bash
scripts/generate_tpcdi_data.sh 4              # writes data/tpcdi/sf4/
scripts/generate_tpcdi_data.sh 50 "-Xmx4g"    # optional: JVM options for PDGF (default -Xmx1g)
```

The script checks Java, refuses to overwrite a non-empty output directory, and runs
`java -jar DIGen.jar -sf <N> -o data/tpcdi/sf<N>` from inside `tools/DIGen/` (DIGen looks for `PDGF/` relative to the working directory).
PDGF asks you to accept the TPC EULA interactively before generating.

> **Linux note:** DIGen looks for the PDGF directory as lowercase `pdgf`. That works on the case-insensitive macOS file system; on Linux add a symlink: `ln -s PDGF tools/DIGen/pdgf`.

Do not edit `digen_report.txt`: its row counts are needed for the benchmark metric.

### Verify Generated Output

```text
data/tpcdi/sf4/
├── digen_report.txt
├── Batch1_audit.csv, Batch2_audit.csv, Batch3_audit.csv, Generator_audit.csv
├── Batch1/
│   ├── BatchDate.txt
│   ├── CustomerMgmt.xml
│   ├── HR.csv
│   ├── Prospect.csv
│   ├── FINWIRE1967Q1 ... FINWIRE*
│   ├── Trade.txt
│   ├── TradeHistory.txt
│   ├── CashTransaction.txt
│   ├── HoldingHistory.txt
│   ├── DailyMarket.txt
│   ├── WatchHistory.txt
│   ├── Date.txt
│   ├── Time.txt
│   ├── Industry.txt
│   ├── StatusType.txt
│   ├── TaxRate.txt
│   ├── TradeType.txt
│   └── *_audit.csv
├── Batch2/
│   ├── BatchDate.txt
│   ├── Customer.txt
│   ├── Account.txt
│   ├── Prospect.csv
│   ├── Trade.txt
│   ├── CashTransaction.txt
│   ├── HoldingHistory.txt
│   ├── DailyMarket.txt
│   ├── WatchHistory.txt
│   └── *_audit.csv
└── Batch3/
    └── ... (same files as Batch2)
```

---

## 5. Next Steps

The legacy `sql/04_load_references.sql` contains machine-specific paths and is
not the portable loader. The Python modules `scripts.load_references` and
`scripts.load_audit_data` accept `--sf` and a fresh run `--database`; they load
data but do not perform the official audit. Their shared MySQL runner uses the
running Compose `db` service.

```bash
# 1. Warehouse schema (requires an empty database)
mysql -u root tpcdi < sql/01_create_schema.sql

# 2. Expected audit values: all *_audit.csv -> Audit
scripts/load_audit.sh 4 -u root tpcdi    # args after the SF go to the mysql client

# 3. Historical and incremental transformations are still being implemented.
```

Then:

1. Execute the historical load pipeline against `data/tpcdi/sf<N>/Batch1`.
2. Execute the incremental load pipelines against `Batch2` and `Batch3`.
3. Run `sql/tpcdi_visibility_1.sql` / `sql/tpcdi_visibility_2.sql` during the incremental runs and `sql/tpcdi_validation.sql` after each batch (it writes the row counts and the "Phase Complete Record" into `DImessages`).
4. Run the TPC-DI audit checks against `Audit` and `DImessages`, and dump the tables with `sql/02_validation_queries.sql` to compare results.
