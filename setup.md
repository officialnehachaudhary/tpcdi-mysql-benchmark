# Environment Setup & Data Generation Guide

This guide covers the prerequisites, local environment configuration, MySQL database preparation, and source data generation using the official TPC-DI `DIGen.jar` utility.

---

## 1. Prerequisites

Ensure the following tools are installed and available on your system:

* **Java Runtime Environment (JRE) / JDK 8+**: Required to run the TPC-DI data generator (`DIGen.jar`).
* **MySQL Server 8.0+**: Target data warehouse engine.
* **MySQL Client (`mysql`)**: Command-line utility for executing DDL/ETL SQL scripts.
* **Python 3.9+ / Bash** : Depending on the orchestration scripts in your `tools/` directory.
* **TPC-DI Official Kit**: Downloaded from [tpc.org](https://www.tpc.org/tpcdi/), containing `DIGen.jar` and the official audit verification scripts.

### Verify Installed Versions

```bash
java -version
mysql --version
```

---

## 2. Repository & Directory Structure

Organize your local workspace so the TPC-DI generator and output directories are cleanly separated from tracked source code (or properly ignored in `.gitignore`):

```text
tpcdi-mysql-benchmark/
├── tools/DIGen/            # Official TPC-DI kit files (DIGen.jar, audit scripts) 
├── tpcdi-kit/              # ETL scripts, DDL schemas, and helper [gitignored] utilities
├── data/                   # Generated source batches (Batch1, Batch2, Batch3) [gitignored]
├── README.md
└── setup.md
```

> **Tip:** Make sure `data/` and `tools/` are listed in `.gitignore` so large generated flat files and proprietary TPC kit binaries are not committed to Git.

---

## 3. MySQL Server Configuration

TPC-DI ingestion relies heavily on bulk loading (`LOAD DATA LOCAL INFILE`) and large analytical joins. Configure MySQL before running the loads:

1. **Enable `local_infile` on the MySQL server:**
   ```sql
   SET GLOBAL local_infile = 1;
   ```
   *(To persist this across restarts, add `local_infile=1` under `[mysqld]` and `[client]` in your `my.cnf` / `my.ini` file.)*

2. **Recommended MySQL Tuning (`my.cnf`):**
   ```ini
   [mysqld]
   local_infile = 1
   innodb_buffer_pool_size = 2G        # Adjust to ~50-70% of available RAM
   innodb_log_file_size = 512M
   max_allowed_packet = 256M
   sql_mode = STRICT_TRANS_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION
   ```

3. **Create the Target Database:**
   ```sql
   CREATE DATABASE IF NOT EXISTS tpcdi CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
   ```

---

## 4. Generating Source Data (`DIGen.jar`)

The TPC-DI data generator (`DIGen.jar`) produces deterministic datasets controlled by a **Scale Factor (`-sf`)**.

### Scale Factor Reference

| Scale Factor (`-sf`) | Approx. Disk Size | Recommended Use Case | 
Currently, executed for SF4, but will redo for SF10 after ETL pipeline is completed.

| :--- | :--- | :--- |
| `3` (Minimum) | ~300 MB | Local development, debugging, and fast iteration |
| `5` – `10` | ~500 MB – 1 GB | Integration testing and audit validation |
| `50`+ | ~5 GB+ | Performance benchmarking |

### Run the Data Generator

Navigate to the directory containing `DIGen.jar` and execute the generator, pointing the output (`-o`) to your `data/` directory:

```bash
cd tpcdi-kit/Tools
java -jar DIGen.jar -sf 4 -o ../../data
```

* **`-sf <N>`**: Sets the scale factor (minimum supported by TPC-DI is typically `3`).
* **`-o <path>`**: Output directory where `Batch1`, `Batch2`, and `Batch3` folders will be created.

### Verify Generated Output

Once `DIGen.jar` finishes, verify that all three batch directories and key source files exist:

```bash
ls -la ../../data/
```

Expected structure inside `data/`:

```text
data/
├── Batch1/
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
│   └── TradeType.txt
├── Batch2/
│   ├── Customer.txt
│   ├── Account.txt
│   ├── Prospect.csv
│   ├── Trade.txt
│   ├── CashTransaction.txt
│   ├── HoldingHistory.txt
│   ├── DailyMarket.txt
│   └── WatchHistory.txt
└── Batch3/
    └── ... (incremental delta files for Batch 3)
```

---

## 5. Next Steps

With the database configured and `Batch1`, `Batch2`, and `Batch3` generated:

1. Run the schema creation scripts in `tools/` to initialize all Dimension, Fact, Reference, and `DImessages` tables.
2. Execute the historical load pipeline against `data/Batch1`.
3. Execute the incremental load pipelines against `data/Batch2` and `data/Batch3`.
4. Run the official TPC-DI audit script to validate row counts, SCD Type 2 history, and `DImessages` alerts/warnings.
