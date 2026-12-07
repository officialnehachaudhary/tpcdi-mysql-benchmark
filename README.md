# TPC-DI on MySQL (INFO-H-419, Part II)

Results are derived from TPC-DI and are not official TPC results.

## Status
- [x] DIGen generates data
- [ ] Warehouse schema
- [ ] Batch 1 (historical) load
- [ ] Batch 2/3 (incremental) load
- [ ] Audit validation
- [ ] Benchmark at 4 scale factors
- [ ] Report

## Requirements for data generation
1. Download the TPC-DI tools (DIGen v1.1.0) from https://www.tpc.org/tpcdi/
   and unzip into `tools/DIGen/` (not committed, TPC EULA).
2. Download Apache Commons CLI (bin zip) from
   https://commons.apache.org/proper/commons-cli/ and unzip so this exists:
   `tools/DIGen/commons-cli-1.11.0/commons-cli-1.11.0.jar`
   (the DIGen download does not include it).
3. Install Java 8 (Azul Zulu 8). DIGen fails on Java 9+ with a
   ClassCastException in PDGF.

## Generate data
    ./scripts/generate_tpcdi_data.sh 4      # writes data/tpcdi/sf4/

Do not edit `digen_report.txt`: its row counts are needed for the metric.
