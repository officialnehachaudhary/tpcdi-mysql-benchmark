--Insert all _audit.csv files of Batch 1 inside the Audit Table.
-- Legacy zsh example below: this file is not executable SQL and is not the
-- official audit query. Use scripts/load_audit.sh or scripts.load_audit_data
-- to load expected audit values; loading them does not perform audit checks.

setopt local_options null_glob

{
  echo "USE tpcdi;"
  for f in "$AUDIT_DIR"/*_audit.csv; do
    [[ "${f:t}" == FINWIRE*_audit.csv ]] && continue
    cat <<EOF
LOAD DATA LOCAL INFILE '${f}'
  INTO TABLE Audit
  CHARACTER SET utf8mb4
  FIELDS TERMINATED BY ','
  OPTIONALLY ENCLOSED BY '"'
  LINES TERMINATED BY '\r\n'
  IGNORE 1 LINES
  (DataSet, @BatchID, @Date, Attribute, @Value, @DValue)
  SET
    BatchID = NULLIF(TRIM(REPLACE(@BatchID, '\r', '')), ''),
    \`Date\`  = NULLIF(TRIM(REPLACE(@Date, '\r', '')), ''),
    Value   = NULLIF(TRIM(REPLACE(@Value, '\r', '')), ''),
    DValue  = NULLIF(TRIM(REPLACE(@DValue, '\r', '')), '');
EOF
  done
} | mysql --local-infile=1 -h 127.0.0.1 -P 3306 -u root -p
