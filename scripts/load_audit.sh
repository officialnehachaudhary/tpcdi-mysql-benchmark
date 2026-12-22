#!/usr/bin/env bash
# Fill the Audit table with every *_audit.csv DIGen generated for one scale factor:
# root-level files and all Batch<N>/*_audit.csv files.
#
# Usage: scripts/load_audit.sh <scale_factor> [mysql client options...]
#   e.g. scripts/load_audit.sh 4 -u root tpcdi
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <scale_factor> [mysql client options...]" >&2
  exit 2
fi
sf=$1
shift
if ! [[ $sf =~ ^[0-9]+$ ]]; then
  echo "invalid scale factor: $sf" >&2
  exit 2
fi

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
data_dir=$repo_root/data/tpcdi/sf$sf
if [[ ! -f $data_dir/digen_report.txt ]]; then
  echo "no generated data in $data_dir (run scripts/generate_tpcdi_data.sh $sf)" >&2
  exit 1
fi

# LOAD DATA LOCAL INFILE paths are relative to the client's working directory.
cd "$data_dir"
shopt -s nullglob
files=(*_audit.csv Batch[123]/*_audit.csv)
if (( ${#files[@]} == 0 )); then
  echo "no audit files found in $data_dir" >&2
  exit 1
fi
{
  for f in "${files[@]}"; do
    cat <<SQL
LOAD DATA LOCAL INFILE '$f'
INTO TABLE Audit
FIELDS TERMINATED BY ','
OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(DataSet, @BatchID, @Date, Attribute, @Value, @DValue)
SET BatchID = NULLIF(TRIM(@BatchID), ''),
    \`Date\`  = NULLIF(TRIM(@Date), ''),
    Value   = NULLIF(TRIM(@Value), ''),
    DValue  = NULLIF(TRIM(TRAILING '\r' FROM TRIM(@DValue)), '');
SQL
  done
  echo "SELECT COUNT(*) AS audit_rows FROM Audit;"
} | mysql --local-infile=1 "$@"
