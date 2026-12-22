# TPC-DI MySQL Benchmark

A work-in-progress ETL and data warehouse implementation based on
**TPC-DI (Transaction Processing Performance Council - Data Integration)** on
MySQL. The intended pipeline ingests multi-format DIGen data, processes historical
and incremental batches, and verifies the warehouse. End-to-end loading and
the official audit are not yet complete; see
[documentation/project_plan.md](documentation/project_plan.md).
The supported Python and Docker commands and current verification status are
in [README.md](README.md); the manual workflow below is historical context,
not the tested orchestration procedure.

---

## 📋 Overview

The TPC-DI benchmark simulates the end-to-end data integration lifecycle of a retail brokerage firm. It covers initial historical ingestion, incremental batch processing, Slowly Changing Dimensions (SCD Type 2), complex business derivations, and strict data quality auditing.

---

## 🗂️ Source Data

Source data is generated using the official Java generator (`DIGen.jar`) from the TPC-DI kit (`tpc.org`), where the **Scale Factor (SF)** controls dataset volume. The generator produces three distinct batches:

* **`Batch1`**: Initial historical load.
* **`Batch2` & `Batch3`**: Incremental updates (inserts, updates, and status changes).

### Source File Formats

| Format | Files | Description |
| :--- | :--- | :--- |
| **XML** | `CustomerMgmt.xml` | Customer and account actions (`NEW`, `ADDACCT`, `UPDCUST`, `CLOSEACCT`, `INACT`). |
| **CSV** | `HR.csv`, `Prospect.csv` | Broker/employee records and marketing prospect lists. |
| **Fixed-Width** | `FINWIRE*` | Financial wire feeds containing `CMP` (Company), `SEC` (Security), and `FIN` (Financial) record types. |
| **Pipe-Delimited** | `Trade.txt`, `TradeHistory.txt`, `CashTransaction.txt`, `HoldingHistory.txt`, `DailyMarket.txt`, `WatchHistory.txt` | Transactional, market, holding, and watch-list event feeds. |
| **Reference (Pipe)** | `Date.txt`, `Time.txt`, `Industry.txt`, `StatusType.txt`, `TaxRate.txt`, `TradeType.txt` | Static lookup and calendar/time reference tables. |

#### Requirements for data generation
1. Download the TPC-DI tools (DIGen v1.1.0) from https://www.tpc.org/tpcdi/
   and unzip into `tools/DIGen/` so that `tools/DIGen/DIGen.jar` and
   `tools/DIGen/PDGF/` exist (TPC EULA: do not redistribute).
   `DIGen.jar` already bundles Apache Commons CLI 1.2; no separate download is needed.
2. Install Java 8 (on Apple Silicon: `brew install --cask zulu@8`; see `setup.md`).

##### Generate data
    ./scripts/generate_tpcdi_data.sh 4      # writes data/tpcdi/sf4/

PDGF asks you to accept the TPC EULA interactively before it starts.
Do not edit `digen_report.txt`: its row counts are needed for the metric.


---

## 🏗️ Target Warehouse Schema

The target MySQL data warehouse follows a dimensional star/snowflake schema comprising **Dimensions**, **Facts**, and **Operational/Reference** tables:

* **Dimensions**
  * `DimDate`
  * `DimTime`
  * `DimBroker`
  * `DimCompany`
  * `DimSecurity`
  * `DimCustomer`
  * `DimAccount`
  * `DimTrade`
* **Fact Tables**
  * `FactCashBalances`
  * `FactHoldings`
  * `FactMarketHistory`
  * `FactWatches`
* **Operational, Reference & Audit Tables**
  * `Financial`
  * `Prospect`
  * `Industry`, `StatusType`, `TaxRate`, `TradeType`
  * `DImessages` *(Data quality alerts, warnings, and batch audit logs)*

---

## ⚙️ Key Implementation Challenges

The target implementation must address the following requirements. These are
design goals, not claims that each feature is already complete:

1. **Slowly Changing Dimensions (SCD Type 2)**
   * Tracks historical changes across `DimCustomer`, `DimAccount`, `DimSecurity`, and `DimCompany` using `EffectiveDate`, `EndDate`, and `IsCurrent` flags.
2. **Data Quality & Exception Handling**
   * Invalid or incomplete records are **not** silently dropped. Instead, they are captured and logged into `DImessages` with appropriate `Alert` or `Warning` severities so row counts and audit totals remain accurate.
3. **History-Aware Surrogate Key Lookups**
   * Fact and dimension loads resolve natural keys to surrogate keys using point-in-time joins constrained by each dimension row's `[EffectiveDate, EndDate)` range.
4. **Complex Derived Columns**
   * Computes business-specific attributes during transformation, including the `Prospect` marketing nameplate tags, rolling 52-week high/low prices in `FactMarketHistory`, and Price-to-Earnings (`PE`) ratios.
5. **Incremental Load Processing (`Batch2` & `Batch3`)**
   * Applies delta updates cleanly on top of the `Batch1` baseline without duplicating historical rows or corrupting active SCD Type 2 timelines.
6. **Automated TPC-DI Audit Verification**
   * Must execute the TPC-DI audit checks against the target database and
     report differences from the expected benchmark baselines.

---

## 🚀 Getting Started

### Prerequisites
* **MySQL** (8.0+ recommended)
* **Java Runtime Environment (JRE)** (to execute `DIGen.jar`)
* **TPC-DI Official Kit** (for `DIGen.jar` and audit verification scripts)

### Workflow Summary
1. **Generate Data:** `scripts/generate_tpcdi_data.sh <SF>` runs `DIGen.jar` and writes `Batch1`, `Batch2`, `Batch3` and the `*_audit.csv` files to `data/tpcdi/sf<SF>/`.
2. **Initialize Schema:** Run `sql/01_create_schema.sql` to create the warehouse tables, then `scripts/load_audit.sh <SF>` to load the expected audit values into `Audit`.
3. **Run Historical Load (`Batch1`):** Load reference tables, dimensions (SCD2), and initial fact tables.
4. **Run Incremental Loads (`Batch2` & `Batch3`):** Process incremental updates and delta files sequentially.
5. **Run Audit:** Run the TPC-DI visibility/validation queries (`sql/tpcdi_visibility_*.sql`, `sql/tpcdi_validation.sql`) and the audit checks, and verify zero discrepancies against the reference audit results.
