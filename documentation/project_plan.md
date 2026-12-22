# TPC-DI on MySQL: project plan

This is the living implementation plan for the INFO-H-419 data warehouse
project. It is a plan, not a claim that the transformations or benchmark have
already been completed. The authoritative transformation requirements are in
[TPC-DI v1.1.0](TPC-DI_v1.1.0.md); the course deliverables are in
[instruction.md](instruction.md).

## Objectives and boundaries

- Implement the historical load and both incremental batches against MySQL.
- Make the implementation reproducible on standard infrastructure and expose
  verification results, assumptions, and limitations.
- Generate and benchmark scale factors (SFs) **3, 4, 5, 6, and 10**. Every
  script defaults to SF3; an explicit selection runs specified SFs or all five.
- Produce a source-code package with instructions and a report. The repository
  contains LaTeX source only: do not compile LaTeX or download a compiler as
  part of this project workflow.
- Treat any calculated benchmark metric as unofficial unless all applicable
  TPC requirements have actually been demonstrated. A course implementation
  and SF5 comparison alone are not official certification.

## Mandatory phase workflow

Before planning or executing **each** phase, read all relevant current files,
specification clauses, previous results, and decisions. Update the detailed
phase tasks and [decision log](decision_log.md) before changing implementation
files. Review the evolving implementation rather than assuming this initial
inventory is exhaustive. For each phase record the validation performed,
results, limitations, and remaining work; do not mark a phase complete based
only on the presence of files.

## Starting point and known gaps

The repository includes DIGen integration, SF3 generated data, warehouse DDL,
reference loads, partial broker/company transformations, and validation and
visibility queries. These are useful starting points, not proof of correctness.
The existing SF3 generator report demonstrates data generation only.

| Area | Current issue | Required outcome |
| --- | --- | --- |
| Documentation | README and roadmap describe capabilities that are incomplete; the customer transformation is marked complete without a corresponding loader. | One truthful status and clause-level evidence. |
| Initialization | Schema uses ordinary `CREATE TABLE`, despite being described as rerunnable; Compose initializes a fixed database on first volume creation. | Unique fresh warehouse per run; no accidental reset of existing databases. |
| Portability | Reference and broker SQL use a developer-specific absolute path; the company loader is commented shell embedded in SQL. | Parameterized paths and executable, tested entry points. |
| Audit | The broken shell/SQL input path has been repaired, and SF3 audit inputs have been reconciled. An executable official audit query was not found in the project SQL directory. | Execute verified audit checks; distinguish ingestion from validation. |
| Transformations | Most historical transformations and both incremental batches are missing or unverified. | Implement all applicable clauses 4.5.1-4.5.18 and 4.6.1-4.6.17. |
| Orchestration | No complete, clean, single-load benchmark pipeline or SF selection exists. | Shared pipeline with observable phases and isolated runs. |
| Testing | No project-specific transformation test suite was found. | Focused fixtures and actual MySQL integration checks. |
| Results | No reproducible experiment records, aggregate results table, or charts. | Per-run evidence, CSV summaries, PNG charts, and explicit failures. |
| Reporting | Documentation does not distinguish goals from verified results. | Template and substantive report with clearly marked missing evidence. |

Review schema types, keys, constraints, all input fields, SQL adaptations, and
all specification clauses before declaring them correct. The spec, not the
short README checklist, determines completeness.

## Architecture and conventions

Use Python for orchestration, file validation, XML/fixed-width parsing and
result presentation; use MySQL SQL for relational staging and transformations.
Prefer reusable, set-based operations and small, documented components over a
large orchestration framework.

```text
DIGen files -> validated staging -> transformations -> MySQL warehouse
                    |                     |                  |
              input evidence       errors/messages    validation/audit
                                                          |
                                                  run results and charts
```

Keep TPC-defined tables and message formats distinct from operational metadata.
Associate source rows with the correct batch and event order. Assign and join
surrogate keys with the specified effective-date semantics. Accumulate changes
at the required daily grain; propagate customer changes to accounts and company
changes to securities as specified. Preserve source files and DIGen reports.
Record any intentional deviations in the decision log and report.

### Execution and safety

Create a fresh, uniquely named dedicated database for each load or benchmark
run; retain it for inspection. Never automatically drop or reset an existing
database, volume, input dataset, or unrelated result. Data generation reuses an
existing dataset only after checking its report, scale factor, batch structure,
and expected source/audit files; fail clearly on incomplete or conflicting
input, without overwriting it.

Use explicit configuration for host, port, paths, credentials, and output
location. Do not store credentials in source, logs, result records, or the
report. Account for Windows/WSL, Docker bind-mount paths, and standard Linux
environments. Document the supported macOS workflow if retained. Respect TPC
kit licensing and explain how a reviewer obtains and accepts the kit; do not
assume redistribution is permitted.

## Required command interfaces

Use `scripts/generate_data.py`, `scripts/load_data.py`,
`scripts/run_benchmark.py`, `scripts/clear_results.py`, and
`scripts/run_main.py` as the planned entry points. Only the generation entry
point currently exists. Document exact syntax as each is implemented, and
provide the following common selection semantics: no selection means SF3; an explicit
list selects supported SFs; `all` selects 3, 4, 5, 6, and 10. Reject invalid,
empty, or contradictory selections with a nonzero exit status. Support paths
with spaces and use noninteractive options only where safe and appropriate.

1. **Data generation:** validate the generator and requested SFs, generate
   missing datasets, and validate/reuse complete matching datasets. Report
   incomplete inputs without deleting them. Document license acceptance.
2. **Data loading:** for each selected SF, validate inputs, create a unique
   empty database, and execute historical Batch1 then incremental Batches2/3.
   Record phase status and diagnostics. Standalone loading does not imply a
   successful timed benchmark.
3. **Run benchmark:** for each selected SF, create a unique fresh database and
   invoke the same loading pipeline **once**. Capture per-run metadata, DIGen
   row counts, PCR timestamps, durations, metrics, validation and audit
   outcomes, and failures. Produce machine-readable records, an aggregate CSV
   table, and PNG charts. Preserve earlier runs.
4. **Clear results:** preview the exact generated result files and result
   records for selected SFs/run IDs, defaulting to SF3, and require explicit
   confirmation. Restrict removal to a verified results root and associated
   result records; do not follow links outside that root. Never remove source
   data, toolkit files, databases, volumes, or unrelated files.
5. **run_main:** validate prerequisites, generate or reuse data, and invoke
   the benchmark for selected SFs. The benchmark calls the shared loader once;
   do not perform a separate duplicate load. Generate summary outputs from
   real runs and expose partial failures. Never call clear-results.

Commands should fail explicitly for missing input, MySQL errors, missing
validation evidence, or invalid configuration. Persist failure context and
avoid success-shaped fallback results. Handle interruptions and repeated runs
without overwriting existing evidence.

## Traceability and phased implementation

### Phase 0: planning and documentation

Read the current project documentation, SQL, scripts, setup, and applicable
specification sections. Create this plan, a living decision log, a report
template, and a separate substantive report source. The template must include
section, subsection, and subsubsection prompts; the report must distinguish
verified facts from placeholders. Record scope, decisions, dependencies, and
open questions.

**Gate:** documentation is consistent with the actual state; no fabricated
results, LaTeX compilation, or compiler installation.

### Phase 1: reproducible foundations

Read the current Compose configuration, generation scripts, toolkit guidance,
data layout, and related specification clauses. Plan and implement configuration,
portable execution, SF selection, validated generator reuse, isolated run
identifiers, dependency declaration, and a focused test harness. Resolve the
fixed-database/first-volume initialization conflict.

**Detailed starting plan:** introduce a standard-library Python generation
entry point with `--sf` accepting one or more supported values, or `--all`;
the default is SF3. Preflight existing data using the generator report,
expected files and audit-file pairs, and invoke the existing Compose generator
only for absent inputs. Exercise argument and validation cases with isolated
temporary fixtures. Treat structural checks as preflight, not proof that file
contents pass the benchmark audit. Address isolated database creation and the
Compose initialization conflict separately after reviewing the schema and
connection requirements; do not modify an existing volume.

**Database initialization detail:** connect to the running Compose `db`
container without placing its password in command arguments. Generate a
strictly validated, unique database identifier for each run, create it without
`IF NOT EXISTS`, and initialize it using the schema SQL through the MySQL
client. Never drop a database, including on failure; print the generated name
before initialization so an incomplete database can be identified. Propagate
client and schema errors rather than claiming success. The existing Compose
default database is not a benchmark run database.

**Progress:** `scripts/generate_data.py` selects supported scale factors and
reuses structurally validated data or invokes the existing Compose generator.
SF3 and the newly generated SF6 pass structural preflight. The first SF4
generation failed because DIGen received EOF; its incomplete output is retained
and rejected, not overwritten. The generator now keeps its input stream open.
`scripts/mysql_runner.py` initializes a uniquely named database; an actual
initialization produced 20 tables without changing the existing warehouse.
Fourteen focused generation and initialization tests pass. Structural
preflight and schema creation do not establish transformation correctness.

**Gate:** default/selected/all SF cases and invalid arguments are tested; a
complete SF3 dataset is reused; incomplete input fails without deletion; unique
database names do not collide; setup works without developer-specific paths.

### Phase 2: schema, references, and audit infrastructure

Read all target DDL, reference and audit loaders, source layouts, and spec
clauses 2, 3, 4.5.5, 4.5.7, 4.5.13, 4.5.16-4.5.18 and 7.2.6. Verify all
column types, constraints and table grains against input and spec. Implement
portable loading of dates, times, industry, status, tax and trade types.
Replace the mixed shell/SQL audit path; ingest all applicable root and
per-source audit files including FINWIRE audit files. Add or adapt the
specification audit checks, documenting MySQL changes and provenance.

**Detailed starting plan:** parse the generated audit CSVs using the Python
standard library, including the four root audit files and every batch audit
file. Validate headers and fields, preserve decimal values and NULLs, and load
them into an empty run database in one transaction through the existing MySQL
runner. Verify the inserted count against the parsed source count. Repair the
legacy shell loader separately so that it no longer sends shell syntax as SQL.
The appendix identifies a separate official audit-query file that is not
present in the repository; do not describe input ingestion as an audit pass.
Use generated SF3 inputs and a fresh run database for integration evidence.
Reference loading and schema-constraint review remain additional tasks in this
phase.

**Reference-loading detail:** parse the six static input formats with explicit
column mappings, preserving text and exact numeric values and converting only
the specified boolean representation. Reject invalid rows and nonempty target
tables; insert in bounded SQL statements within a transaction and reconcile
target counts against the parsed inputs. Use portable paths and the existing
isolated MySQL runner rather than the machine-specific SQL paths. Verify
representative values as well as counts on generated SF3 input.

**Progress:** all 1,402 SF3 audit rows from 238 files match their loaded MySQL
rows. All six static reference tables match their SF3 inputs row-for-row.
The legacy shell loader no longer sends the zsh example to MySQL. Message
timestamps now preserve milliseconds, and validation and visibility SQL ran
on a fresh empty warehouse. The official audit query is unavailable locally;
the official tools download requires registration and license acceptance.
The audit, wider schema review, and remaining transformations are pending.

**Gate:** fresh schema and references load on MySQL; expected audit input is
accounted for; NULLs, formats, and line endings are tested; SQL errors fail
explicitly. Loading audit files alone is not an audit pass.

### Phase 3: historical dimensions and financial sources

Read clauses 4.4.1 and 4.5.1-4.5.6, 4.5.14-4.5.15, current transformations,
and relevant formats. Implement broker, company, security, financial,
customer/account XML actions and prospect processing. Handle fixed-width
FINWIRE ordering, partial XML updates, SCD2, same-day event order, specified
alerts, prospect matching and cross-dimension propagation. Respect the actual
dependency graph rather than forcing a simplistic table order.

**Broker starting plan:** after references and audit inputs are loaded, parse
the nine HR.csv fields with CSV rules, select job code 314, and insert a
deterministically keyed snapshot with the earliest DimDate and open-ended
current records. Require an empty broker target and compare the selected count
with the loaded `HR_BROKERS` audit input. Verify mappings, NULL handling,
failure cases and SF3 database rows. This addresses only DimBroker; the
remaining phase 3 transformations still need their own detailed plans.

**Progress:** the portable broker loader loaded 4,293 SF3 rows and reconciled
every target field to HR.csv under MySQL CHAR trailing-space semantics.
The source count matched `HR_BROKERS`.

**Company starting plan:** parse fixed-width CMP records in quarterly file
and timestamp order. Keep the final record for each company/day and omit
unchanged daily records, retaining source values when detecting changes.
Resolve status and industry through the loaded reference tables, expire each
version at the next effective date, and emit the specified invalid-rating
alerts. Compare the number of source CMP records with the summed `FW_CMP`
audit values; then verify SCD2 boundaries and values on fixtures and SF3.
Security propagation remains separate and is not implied by company loading.

The SF3 company loader produced 1,500 versions and 154 invalid-rating alerts;
their fields and messages were reconciled with FINWIRE and reference inputs.
Same-day, unchanged, invalid-rating and date-boundary fixtures were also
executed on MySQL.

**Financial starting plan:** parse FIN records with both CIK and company-name
reference widths; preserve exact decimals, validate quarter/date fields, and
resolve each company's surrogate key for the posting date using the completed
company history. Reject missing or ambiguous temporal matches and compare FIN
source counts with the loaded `FW_FIN` audit values. Insert into an empty
Financial table transactionally, then verify fixtures and the SF3 source.

The SF3 Financial load produced 98,576 rows, reconciled field-by-field against
FINWIRE and company history. CIK/name temporal boundary fixtures passed on
MySQL. This is not an official audit.

**Security starting plan:** parse SEC records with both company-reference
formats and resolve their company identity at the posting date. Collapse
same-day security updates, and add a security version whenever its associated
company version changes, merging simultaneous changes into one daily version.
Verify complete SCD2 boundaries and company-key propagation on fixtures and
SF3; compare SEC source counts with the generated `FW_SEC` audit values.

The SF3 security load produced 3,147 versions for 1,998 symbols. All source
events, fields, history boundaries and company propagation were checked, and
same-day/company-only update fixtures passed on MySQL. The official audit
remains pending.

**Customer/account/prospect starting plan:** parse Prospect.csv once with
typed nullable values, deterministic marketing tags and null-aware,
case-insensitive matching. Parse XML actions in source order while preserving
the distinction between missing fields and explicitly empty elements.
Accumulate customer and account changes daily, propagate customer-version
changes to accounts, resolve brokers and tax rates, and apply prospect data
only to the latest customer versions. Populate Prospect.IsCustomer only after
current customer states are known. Check required alerts, source audit counts,
history boundaries and matching with small fixtures and SF3. Keep these
interdependent transformations pending until their joint integration passes.

SF3 joint integration loaded 6,440 customer versions, 16,110 account
versions and 14,982 prospects; fields, relationship keys, active-customer
flags, and 355 stored alerts were checked against parsed inputs. Some NULL
and alert interpretations still require official qualification comparison.

An independent fresh SF6 database also loaded the implemented historical
dimensions: 8,559 brokers, 3,000 company versions, 258,055 financial rows,
5,528 security versions, 13,074 customer versions, 33,782 account versions,
and 29,964 prospects. Customer/account and company/security temporal-reference
and consecutive-history checks found no violations. This was not a full
benchmark or official audit.

**Gate:** fixture assertions cover unchanged and repeated daily changes,
invalid ratings, empty fields, date boundaries, historical key resolution,
customer/account and company/security propagation, and prospect matching.

### Phase 4: historical trades and facts

Read clauses 4.5.8-4.5.12 and relevant input formats and dependencies.
Implement trades, cash balances, holdings, market history and watches,
including history-aware joins, grain, specified alerts, rolling one-year
high/low and earliest-date ties, EPS/PE and yield, and watch add/remove events.

**Watch starting plan:** validate the chronologically ordered WatchHistory
events and selected audit counts. Stream the source into a connection-local
MySQL staging table, pair each activation with its next cancellation, and
resolve customer/security/date keys at activation using historical ranges.
Cancellation lookup retains the original placement keys even if dimensions
change. Detect missing joins and malformed event sequences; load atomically.
Add lookup indexes to fresh schema DDL for the required natural-key/date joins.
Exercise same-day and cross-version fixtures before SF3 reconciliation.

**Watch progress:** an SF3 fresh database loaded 720,710 placements from
900,042 watch events. Counts, placement-time dimension ranges, cancellation
dates and batch IDs reconciled; a separate MySQL fixture covered same-day
reactivation and cancellation after customer/security version changes.

**Cash-balance starting plan:** validate and stream CashTransaction.txt into
temporary MySQL staging. Group amounts by natural account and day, calculate
cumulative balances across account surrogate-key changes, then resolve the
daily account/customer and date keys. Require complete, unambiguous joins and
compare source counts with the generated CT_RECORDS value. Test multiple
same-day transactions, negative balances and customer/account history changes
before SF3 reconciliation.

**Cash progress:** the SF3 warehouse loaded 330,461 daily balances from
361,856 transactions. An independent source-based calculation matched every
balance, natural account, date, and account/customer temporal key. MySQL
fixtures covered unordered transactions, same-day netting, negative balances,
account-version changes, missing joins and conversion warnings. These are
implementation checks, not an official audit. Trades, holdings and market
history remain pending.

**Trade starting plan:** validate and merge the historical trade and history
files by trade ID into a temporary local stream. Preserve the earliest event
for security/account lookups, identify creation and optional closure times,
and verify source counts against audit inputs before loading. Resolve status,
type, date, time and temporal dimension keys in MySQL with exact-cardinality
checks; insert trades and specified fee/commission alerts in one transaction.
Index time values in fresh schemas. Test source validation, open and closed
trades, version changes, missing joins and alerts before SF3 reconciliation.

**Trade progress:** SF3 loaded 390,978 trades from 982,180 history events.
An independent source comparison checked all trade fields, event timestamps
and temporal dimension keys. There were 38 commission and 25 fee alerts,
matching the corresponding generated audit counts. MySQL fixtures checked
open/closed trades, changing keys, exact alert text and failed joins; formal
qualification and the official audit remain outstanding.

**Holdings starting plan:** validate the four historical holding fields and
the generated source count; stream them into temporary MySQL staging. Resolve
each current trade to its stored close date/time, price and dimension keys,
and verify that the original trade also exists. Preserve one fact per source
record, including negative holdings. Replace the unsupported uniqueness on
CurrentTradeID with a nonunique lookup index in fresh schemas, then verify
duplicate-current-trade and missing-trade fixtures before SF3 reconciliation.

**Holdings progress:** SF3 loaded 362,342 records. Independent comparison
matched every original/current trade pair and holding quantity to the source
and verified their current-trade keys and prices. MySQL fixtures exercised
duplicate current trades, negative quantities and missing/incomplete trades.

**Market-history starting plan:** validate daily inputs into a temporary local
sort keyed by symbol/date, rejecting duplicate source keys. Calculate rolling
highs and lows over the calendar-year interval with earliest-date tie breaking
across security versions. Resolve security/company/date keys in MySQL and
derive four-quarter EPS from financial rows grouped by natural company. Test
year boundaries, equal extremes, version changes, missing earnings and zero
EPS before SF3 checks. Document the interpretation of quarter availability
because the warehouse Financial table does not retain the FIN posting date.

**Market progress:** the corrected SF3 warehouse loaded 1,282,768 records
with complete Financial prerequisites. Per-day source counts, price sums and
volume sums matched; temporal invariants had no violations. An independent
calculation checked 3,660 rows across five securities, including extremes,
EPS and yield. Fixtures covered missing and zero earnings, temporal key changes
and tie/boundary behavior. The quarter-availability interpretation and all
official qualification checks remain open.

**Gate:** hand-checkable expected rows/messages and SF3 historical integration
checks cover counts, keys, transformations, and applicable source-audit checks.

### Phase 5: incremental batches

Read all clause 4.6 transformations and current historical implementation.
Apply Batch2 then Batch3, respecting CDC flags, source order, daily SCD2
collapse, customer/account propagation, trade changes, incremental facts,
prospect changes, static tables, and required status/alert messages.

**Customer/account/prospect starting plan:** read Batch2 or Batch3 prospect
snapshots and ordered Customer/Account CDC records. Reconcile source counts,
apply each customer's final daily state and latest matching prospect demographics,
and generate at most one new customer version per key for the batch. Propagate
changed customer keys and inactive status to their accounts, merge ordered
account changes, and generate at most one account version per key. Preserve
prospect record/update date semantics, recompute current-customer flags, and
write the specified messages. Resolve and validate all references before a
transactional update. Check Batch2 and Batch3 separately on isolated SF3
warehouses, with fixtures for same-day repeated changes and propagation.

**Customer/account/prospect progress:** SF3 Batch2 and Batch3 were applied
sequentially in an isolated dimension-test warehouse. Batch2 produced 19
customer versions and 44 account versions; Batch3 produced 22 and 57. Both
batches processed 14,982 prospect rows, including 18 new and 27 changed rows.
Source event counts matched the selected generated audit inputs. Checked
dimension histories have no gaps or duplicate day versions, and all account
versions remain within their customer-version dates. More qualification and
end-to-end testing is required.

**Incremental cash starting plan:** validate insert-only CDC records and
ordering, then group amounts by natural account and batch date. Find the latest
prior balance across account versions, resolve the current account/customer and
batch date keys, and insert once per affected account in a transaction.
Reject missing or ambiguous keys, incorrect audit counts, repeated batches and
future-dated transactions; check positive and negative changes and account
version boundaries before reconciling SF3 batches.

**Incremental cash progress:** sequential SF3 batches produced 199 balances
from 199 transactions and 184 balances from 188 transactions. An independent
natural-account calculation matched every balance, including prior balances
across surrogate-key changes; a repeat run matched those reconciled results.
An opt-in MySQL fixture covers missing accounts, replay and future balances.

**Incremental holdings starting plan:** validate insert-only ordered holding
CDC records and the generated source count; resolve each current trade's
completed values and retain one row per source event in the current batch.
Reject missing trades, incomplete trades, conversion warnings and replay;
insert atomically. Test negative holdings and repeated current trades, then
verify both SF3 batches after incremental trade loading is available.

**Incremental holdings progress:** SF3 Batch2 and Batch3 loaded 218 and 208
holding records. Source identifiers and quantities matched every loaded row;
current-trade keys, close times and prices had no mismatches.

**Incremental trade starting plan:** validate ordered trade CDC records,
amounts and generated audit counts. Process inserts and updates in source order
within one transaction. New trades resolve current account/security and
creation keys; updates retain their original keys and batch while applying
status, close time and financial fields. Emit specified alerts per event and
a nonstandard operational replay marker. Test multiple changes per trade,
cross-version keys, failed lookups, rollback and both SF3 batches.

**Incremental trade progress:** SF3 Batch2 applied 570 events, including 214
new trades; Batch3 applied 546 events, including 214 new trades. Independent
checks reconciled the final state of all 686 affected trade IDs, including
source fields, create/close times and preserved historical dimension keys.
MySQL fixtures covered rollback, event order, exact alerts and replay refusal.

**Incremental watch starting plan:** validate insert-only DSN-ordered watch
events and audit counts. Process activations and cancellations atomically in
order; resolve current keys when placing, but find an open placement by
natural customer/symbol across historical versions when cancelling. Reject
ambiguous or invalid sequences and replay using a nonstandard load marker.
Check same-day reactivation, key changes and both SF3 batches.

**Incremental watch progress:** each SF3 batch applied 2,098 events, including
1,679 activations. Independent replay checked all 4,196 events across 4,193
natural watch keys, including placements, removals, batch IDs and dimension
keys. Fixtures covered same-day reactivation, rollback and replay refusal.

**Incremental market starting plan:** validate insert-only CDC and audit
counts, check that prior historical and incremental market facts exist, and
process new dates in chronological order. Compute year extremes from the
warehouse's earlier facts across security versions plus the incoming row,
breaking ties by earliest date. Resolve current security/company keys, derive
earnings using the documented historical interpretation, and write alerts in
the same transaction. Reject duplicate or out-of-order facts and replay; test
cross-version ties, missing earnings and both SF3 batches.

**Incremental market evidence:** Both SF3 batches loaded 1,788 rows each into
`tpcdi_sf3_770bdbfbe200440a914ad0c56639cf90`. An independent source replay
checked all 3,576 prices, volumes, rolling extrema and tie dates, EPS, yield,
batch IDs and current dimension keys. No market alert or diagnostic was
emitted in these batches. This is not qualification against the TPC kit.

**Gate:** SF3 completes both batches; tests cover inserts, repeated same-day
updates, history overlaps, one current version, temporal lookups, financial
boundaries, watch events, and exact relevant messages.

### Phase 6: benchmark, verification, and output

Read specification clauses 7-8, existing validation/visibility SQL, run
orchestration and test evidence. Run initialization, historical load, both
increments, validation/PCR and automated audit in the required order. Execute
visibility queries from a separate session at the specified cadence. Record
all audit results and distinguish unavailable checks from passes.

**Implementation plan:** use the shared loader functions once per fresh,
retained run database; validate and record PCRs at initialization and each
batch boundary. A separately connected visibility worker runs during both
incremental batches, records query start times, reports missed cadence or
worker errors, and runs visibility 1 once more at the audit boundary. Persist
per-run status as each phase changes, including failures and interruptions.
Read DIGen's three row totals and calculate the derived metric only when all
four PCRs and positive timings are present. Export CSV rows and PNG charts from
real completed measurements; retain failures and missing metrics explicitly.
The benchmark calls the shared load once; the main command generates data then
calls the benchmark once. Cleanup previews only managed results and requires
explicit confirmation, rejecting links and paths outside the results root.
Use selection defaults consistently, with per-scale failure reporting.

**Known divergence:** existing loaders rely on the Audit table as a source
count guard before and during loading, whereas clause 7.2.6 loads audit inputs
in the automated audit phase. Until redesigned and independently qualified,
this ordering and the unavailable audit query prevent an official result.

**Generation failure:** SF5's generator emitted a background
`BufferOverflowException`; its retained dataset is marked untrusted and
preflight refuses to reuse it. New runs retain a failure marker across process
failure, uncaught Java thread exceptions, and unsuccessful structural checks.
Do not silently remove or regenerate this data.

Use DIGen row counts and phase completion records for spec-derived timing:
`E_H = CT1 - CT0`, `E_I1 = CT2 - CT1`, `E_I2 = CT3 - CT2`,
`T_H = R_H / E_H`, `T_I1 = R_I1 / max(E_I1, 1800)`,
`T_I2 = R_I2 / max(E_I2, 1800)`, and
`trunc(sqrt(T_H * min(T_I1, T_I2)))`. Flag incremental phases exceeding
3600 seconds and all other unmet conditions. Do not label the metric an
official result merely because the formula was calculated.

Capture unique run/SF IDs, environment and versions, input provenance, phase
status and timings, source counts, audit/validation status, errors, and
metrics. Export individual records, aggregate CSV and PNG plots without
inventing data or replacing missing values with zero.

**Gate:** a fresh SF3 end-to-end run has verifiable phase and audit evidence;
tests cover PCR errors, zero/invalid duration, timing boundaries, visibility,
audit failure, interrupted runs, selection, and output shapes. If the TPC
comparison tool and reference results are available under their terms, execute
SF5 comparison and document differences and query adaptations.

**Preliminary SF3 run:** `tpcdi_sf3_165e8a09c43442b28ca0f5ebe072744d`
completed all three loads and produced four PCRs and separate-session
visibility records. Independent MySQL queries confirmed 24 validation rows
for each phase and 1,282,768, 1,788 and 1,788 market rows by batch. Elapsed
times were 459.470, 108.724 and 120.451 seconds, with derived value 330 and
maximum measured visibility gap 215.084 seconds. These are preliminary:
SF10 generation overlapped the historical load, implementation edits occurred
after the run started, input and implementation fingerprints were not yet
captured, and the official audit was unavailable. The phase gate remains open.

### Phase 7: experiments and handoff

Read the completed implementation, instructions, result artifacts and report
before planning final experiments. Execute SF3, SF4, SF5, SF6 and SF10; retain
actual outcomes and environment details. Resolve failures where possible and
record unresolved limitations instead of inventing results. Update the report
with verified observations, methods, plots, threats to validity, references,
and limitations. Update README, setup and roadmap to match actual behavior.

**Starting plan:** preserve the preliminary SF3 record and both failed SF4/SF5
preflight records. With stable implementation files, run SF3, SF6 and SF10
sequentially in one invocation, capturing input and implementation hashes,
phase evidence, package and database versions, per-scale failures and two
charts. The host remains shared and no official audit is available; label
results accordingly. Do not retry SF4/SF5 by moving, replacing or deleting
their retained data. Afterward independently check PCRs, market/source counts
and output files, update the report and instructions with observed outcomes,
and record any unresolved failures. Clean-environment reproduction and SF5
qualification remain open until actually performed.

**Gate:** all five SFs have honestly recorded outcomes; another team member
follows clean-environment instructions to reproduce the default SF3 workflow;
the code package excludes inappropriate data/vendor artifacts and secrets;
the report source has no unsupported compliance claims. Do not compile LaTeX.

## Validation strategy

- **Unit/fixture tests:** parsing, NULLs, exact decimal handling, SCD2 daily
  collapse, CDC ordering, key lookups, alerts and edge cases for facts.
- **MySQL integration:** execute real schema/load/validation SQL, verify
  transactions and separate-session visibility, and check error propagation.
- **Source reconciliation:** compare source/audit counts and expected messages;
  investigate differences, not just totals.
- **Qualification-oriented comparison:** use SF5 reference data and comparison
  tool if obtainable; respect allowed surrogate-key/timestamp variations.
- **Experiment reproducibility:** retain versions, settings, run identifiers,
  inputs, raw results, charts, and limitations. Repeat runs when practical and
  identify differences rather than silently replacing results.
- **Safety:** exercise clear-results only against isolated test fixtures;
  verify selected scope, confirmation, symlink boundaries, and preservation of
  inputs, databases, volumes, other SFs and unrelated files.

## Team coordination and risks

Suggested ownership: one contributor for company/security/financial; one for
customer/account/prospect; one for trade/fact transformations; and one for
orchestration, validation and integration. Share responsibility for report and
review; cross-review each area. Integrate frequently around the dependency
graph instead of waiting for all parallel work to finish.

Main risks are SCD2 and partial-update correctness, the large generated data
volume, performance of temporal joins, audit/comparison tool availability,
environment drift, portability and kit licensing. Track decisions, mitigations,
actual evidence, unresolved failures, and specification deviations in
[decision_log.md](decision_log.md).
