# TPC-DI on MySQL (INFO-H-419, Part II)

An implementation of the [TPC-DI](https://www.tpc.org/tpcdi/) data integration benchmark on MySQL 8.4.
The intended pipeline generates source data for a fictitious brokerage firm
(XML, CSV, fixed-width and pipe-delimited files), loads a dimensional warehouse
and checks the result against TPC-DI rules. The end-to-end pipeline and official
audit are not yet complete; see [documentation/project_plan.md](documentation/project_plan.md).

- Project overview, source formats and warehouse schema: [ROADMAP.md](ROADMAP.md)
- Full environment setup and data generation guide: [setup.md](setup.md)

## Status
- [x] DIGen generates data
- [x] Warehouse schema
- [ ] Batch 1 (historical) load
    - [ ] Clause 4.5.1
    - [x] Clause 4.5.2 (SF3 broker snapshot verified)
    - [x] Clause 4.5.3 (SF3 company history verified)
    - [ ] Clause 4.5.4
    - [x] Clause 4.5.5
    - [x] Clause 4.5.6 (SF3 security history verified)
    - [x] Clause 4.5.7
    - [ ] Clause 4.5.8
    - [ ] Clause 4.5.9
    - [ ] Clause 4.5.10
    - [ ] Clause 4.5.11
    - [ ] Clause 4.5.12
- [ ] Batch 2/3 (incremental) load
    - [ ] Clause 4.6
- [ ] Benchmark at 4 scale factors
- [ ] Report

## Requirements
- Java 8 (for DIGen; on Apple Silicon: `brew install --cask zulu@8`)
- MySQL 8.0+ with `local_infile` enabled (see [setup.md](setup.md#3-mysql-server-configuration))
- TPC-DI tools (DIGen v1.1.0) from tpc.org, unzipped into `tools/DIGen/`
- Windows users can use WSL2 with Docker Desktop; see [Windows setup](setup.md#windows-wsl2-and-docker-desktop).

## Quick start
For structural preflight of existing SF3 input, or generation through Docker
Compose when it is absent, run `py -m scripts.generate_data` on Windows or
`python3 -m scripts.generate_data` on Linux/macOS. Use `--sf 3 4` to select
specific scale factors or `--all` for 3, 4, 5, 6, and 10. Existing incomplete
input is reported rather than overwritten. These checks do not replace the
TPC-DI audit.

After creating a fresh run database and loading its audit and reference inputs,
`py -m scripts.load_brokers --database <run_database>` loads the SF3 broker
snapshot; use `--sf` to select another supported dataset. The loader compares
the source count with `HR_BROKERS`, but this is not the official audit.
`py -m scripts.load_companies --database <run_database>` loads historical
company versions after audit and reference loading; its CMP count check also
does not replace the official audit.
After company loading, `py -m scripts.load_financials --database <run_database>`
loads FIN records using posting-date company keys; the official audit remains
pending. `py -m scripts.load_securities --database <run_database>` loads SEC
records and propagates company-version changes.
After audit, reference and broker loading,
`py -m scripts.load_customer_data --database <run_database>` loads the
historical customer, account and prospect tables together. Qualification
comparison and the full pipeline remain pending.
Once customer and security histories are loaded,
`py -m scripts.load_watches --database <run_database>` loads historical watch
events. This loader requires MySQL `local_infile`; it does not run the audit.

```bash
brew services run mysql@8.4                     # start MySQL for this session (no login autostart)
mysql -u root -e "CREATE DATABASE IF NOT EXISTS tpcdi CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
mysql -u root tpcdi < sql/01_create_schema.sql  # warehouse tables (requires an empty database)

scripts/generate_tpcdi_data.sh 4 "-Xmx4g"       # source data -> data/tpcdi/sf4/ (asks to accept the TPC EULA)
scripts/load_audit.sh 4 -u root tpcdi           # expected audit values -> Audit table

brew services stop mysql@8.4                    # stop MySQL when done
```

### Windows (WSL2 and Docker Desktop)

From a WSL2 terminal opened at the repository root, Docker Desktop runs MySQL 8.4 and Java 8 in containers. The Compose generator calls the shared `scripts/generate_tpcdi_data.sh` and generates SF3 only:

```bash
docker compose up -d --wait db
docker compose --profile tools run --rm digen
```

See the [WSL2 setup instructions](setup.md#windows-wsl2-and-docker-desktop) for enabling Docker integration and verifying the generated files.

# TPC-DI Benchmark Implementation on MySQL

End-to-end guide and runbook for implementing, loading, auditing, and reporting **TPC Benchmark™ DI (v1.1.0)** against **MySQL** (`tpcdi`), incorporating the repository layout, DIGen quirks, and `zsh`/VS Code execution steps from this project.


## Repository Layout

```text
tpcdi-mysql-benchmark/
├── README.md
├── data/
│   └── tpcdi/
│       └── sf<N>/                  # e.g., sf3/, sf4/, sf5/
│           ├── digen_report.txt
│           ├── Batch1/             # Historical Load (BatchID = 1)
│           ├── Batch2/             # Incremental Update 1 (BatchID = 2)
│           └── Batch3/             # Incremental Update 2 (BatchID = 3)
└── sql/
    ├── 01_create_schema.sql
    ├── 02_validation.sql
    ├── 03_audit_queries.sql
    ├── 04_load_references.sql
    ├── 05_Clause451.sql
    ├── 05_Clause452.sql
    ├── 05_Clause453.sql
    ├── 05_Clause454.sql
    ├── 05_Clause455.sql
    └── 05_Clause456.sql

```

---

## Step 1 — Tools & Installation

- **MySQL Server & Client:** InnoDB engine with `local_infile` enabled for client-side loads (`SET GLOBAL local_infile = 1;` or `local_infile=1` under `[mysqld]`, plus `mysql --local-infile=1`).
- **Java SE 7+ JVM:** Required to run DIGen (`java -version`).
- **TPC-DI Artifacts:** Compliant DIGen binary (do not modify DIGen or `digen_report.txt`), TPC appendix queries (`tpcdi_audit.sql`, `tpcdi_validation.sql`, `tpcdi_visibility_1.sql`, `tpcdi_visibility_2.sql`), and the qualification comparison tool.
- **Shell & Editor:** VS Code integrated terminal (`zsh` / `bash` on macOS) for running `LOAD DATA` loops and scripts reliably.

---

## Step 2 — Generate Data at `SF=3` & Verify

Generate staging batches into `data/tpcdi/sf3/` (untimed preparation step):

- **Checks:**
  - `Batch1/`, `Batch2/`, and `Batch3/` all exist.
  - `digen_report.txt` exists, is non-empty, and reports per-batch row counts.
  - Every spec-defined file is in its target batch directory.
  - `Batch2/` and `Batch3/` OLTP CDC extracts include the two leading CDC columns (`CDC_FLAG`, `CDC_DSN`), whereas `Batch1/` extracts do not.

```zsh
SF_DIR="/Users/nehachaudhary/tpcdi-mysql-benchmark/data/tpcdi/sf3"
ls -ld "$SF_DIR/Batch1" "$SF_DIR/Batch2" "$SF_DIR/Batch3"
test -s "$SF_DIR/digen_report.txt" && head -n 40 "$SF_DIR/digen_report.txt"
head -n 1 "$SF_DIR/Batch1/Trade.txt" "$SF_DIR/Batch2/Trade.txt" "$SF_DIR/Batch3/Trade.txt"
```

---

## Step 3 — DDL for the 20 Tables

1. Define all 20 tables using exact numeric/decimal types (no approximate floats), `'9999-12-31'` for open SCD2 `EndDate`, and exact column sets:
   - `DimAccount`, `DimBroker`, `DimCompany`, `DimCustomer`, `DimDate`, `DimSecurity`, `DimTime`, `DimTrade`
   - `FactCashBalances`, `FactHoldings`, `FactMarketHistory`, `FactWatches`, `Prospect`
   - `Industry`, `Financial`, `StatusType`, `TaxRate`, `TradeType`, `DImessages`, `Audit`
2. Create tables during Initialization (`BatchID = 0`, tables must not pre-exist before a timed run) via `sql/di/01_create_schema.sql`.
3. Validate schema/state using `sql/di/02_validation.sql`.

---

## Step 4 — Load `Audit` and Reference Tables

Load audit CSVs (`sql/di/03_audit_queries.sql` / loop) and static reference files (`sql/di/04_load_references.sql` with `__STAGING__` replaced):

- **Audit files (`*_audit.csv`):** Skip line 1 (`IGNORE 1 LINES`) per Clause 7.2.6.2 and map empty fields to `NULL`. Expect per-quarter `FINWIRE*_audit.csv` files alongside table/feed audit files (filter out `FINWIRE*_audit.csv` only for quick subset tests; full compliance requires all generated audit files). In `zsh`, enable `null_glob` so unmatched globs do not abort.
- **Reference/static files:** Load `Industry.txt`, `StatusType.txt`, `TaxRate.txt`, `TradeType.txt`, `Date.txt`, and `Time.txt` once in Historical Load with `FIELDS TERMINATED BY '|'`, `LINES TERMINATED BY '\r\n'`.


---

## Step 5 — Historical Load & Incremental Updates

- **Historical Load (`Batch1`, `BatchID = 1`, Clauses 4.5.1–4.5.12+):** Load reference tables -> `DimBroker` (`HR.csv`, job code `314`) -> `DimCompany` (`FINWIRE` `CMP`, SCD2, `Invalid SPRating` alert) -> `DimCustomer` & `DimAccount` (`CustomerMgmt.xml`, SCD2 propagation, tier/DOB alerts) -> `DimSecurity` & `Financial` (`FINWIRE` `SEC`/`FIN`) -> `DimTrade` (`Trade.txt` + `TradeHistory.txt`, commission/fee alerts) -> `FactCashBalances`, `FactHoldings`, `FactMarketHistory` (52-week high/low & dates, trailing 4Q EPS P/E, yield, missing-earnings alert), `FactWatches`, and `Prospect` (`MarketingNameplate` + row-count status). Finish with `tpcdi_validation.sql` and `PCR` (`BatchID = 1`).
- **Incremental Updates (`Batch2` -> `BatchID = 2`, `Batch3` -> `BatchID = 3`, Clause 4.6):** Keep static/reference, `DimBroker`, `DimCompany`, `DimSecurity`, and `Financial` unchanged; apply CDC `I`/`U` with same-day SCD2 collapsing; diff `Prospect.csv` by `AgencyID` and log `Source rows` / `Inserted rows` / `Updated rows`; run `tpcdi_visibility_1.sql` and `tpcdi_visibility_2.sql` from a separate session every `<= 5 min`; end each phase with `tpcdi_validation.sql` + `PCR`, then load audit CSVs and run `tpcdi_audit.sql` (all `OK`).

---

## Step 6 — Generate & Run All 4 Scale Factors

For each of your 4 scale factors (e.g., `SF=3`, `SF=4`, `SF=5` qualification, and one larger `SF`):
1. Generate `Batch1`–`Batch3` with DIGen.
2. Execute Initialization (`0`) -> Historical (`1`) -> Update 1 (`2`) -> Update 2 (`3`) -> Automated Audit.
3. Export Clause 8.2.2.2 pipe-delimited extracts for `SF=5` qualification and verify with the TPC comparison tool.

---

## Step 7 — Compile the Report

Compute metrics from `digen_report.txt` and `DImessages` `PCR` timestamps (`CT_0`–`CT_3`):

- `E_H = CT_1 - CT_0`, `E_I1 = CT_2 - CT_1`, `E_I2 = CT_3 - CT_2`
- `T_H = R_H / E_H`, `T_I1 = R_I1 / MAX(E_I1, 1800)`, `T_I2 = R_I2 / MAX(E_I2, 1800)`
- `TPC_DI_RPS = TRUNC(GeoMean(T_H, MIN(T_I1, T_I2)))`

Summarize rows processed, elapsed times, throughputs, `TPC_DI_RPS`, audit status, and non-default MySQL/OS settings across all 4 scale factors (and attach the Clause 10 FDR artifacts if submitting an official result).
