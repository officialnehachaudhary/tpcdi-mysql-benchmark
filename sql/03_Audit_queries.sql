-- Load the batch-level audit files produced by DIGen into the Audit table.
--
-- LOAD DATA LOCAL INFILE resolves relative paths against the client's
-- working directory, so run this from the generated data directory:
--
--   cd data/tpcdi/sf4
--   mysql --local-infile=1 tpcdi < ../../../sql/03_Audit_queries.sql
--
-- DIGen also writes per-file audit data (Batch<N>/*_audit.csv); those are
-- loaded on top of this file by scripts/load_audit.sh, which is the normal
-- way to fill the Audit table.
--
-- File format: comma separated, one header line
-- (DataSet, BatchID, Date, Attribute, Value, DValue); empty fields mean NULL.

TRUNCATE TABLE Audit;

LOAD DATA LOCAL INFILE 'Batch1_audit.csv'
INTO TABLE Audit
FIELDS TERMINATED BY ','
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(DataSet, @BatchID, @Date, Attribute, @Value, @DValue)
SET BatchID = NULLIF(TRIM(@BatchID), ''),
    `Date`  = NULLIF(TRIM(@Date), ''),
    Value   = NULLIF(TRIM(@Value), ''),
    DValue  = NULLIF(TRIM(TRAILING '\r' FROM TRIM(@DValue)), '');

LOAD DATA LOCAL INFILE 'Batch2_audit.csv'
INTO TABLE Audit
FIELDS TERMINATED BY ','
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(DataSet, @BatchID, @Date, Attribute, @Value, @DValue)
SET BatchID = NULLIF(TRIM(@BatchID), ''),
    `Date`  = NULLIF(TRIM(@Date), ''),
    Value   = NULLIF(TRIM(@Value), ''),
    DValue  = NULLIF(TRIM(TRAILING '\r' FROM TRIM(@DValue)), '');

LOAD DATA LOCAL INFILE 'Batch3_audit.csv'
INTO TABLE Audit
FIELDS TERMINATED BY ','
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(DataSet, @BatchID, @Date, Attribute, @Value, @DValue)
SET BatchID = NULLIF(TRIM(@BatchID), ''),
    `Date`  = NULLIF(TRIM(@Date), ''),
    Value   = NULLIF(TRIM(@Value), ''),
    DValue  = NULLIF(TRIM(TRAILING '\r' FROM TRIM(@DValue)), '');

LOAD DATA LOCAL INFILE 'Generator_audit.csv'
INTO TABLE Audit
FIELDS TERMINATED BY ','
LINES TERMINATED BY '\n'
IGNORE 1 LINES
(DataSet, @BatchID, @Date, Attribute, @Value, @DValue)
SET BatchID = NULLIF(TRIM(@BatchID), ''),
    `Date`  = NULLIF(TRIM(@Date), ''),
    Value   = NULLIF(TRIM(@Value), ''),
    DValue  = NULLIF(TRIM(TRAILING '\r' FROM TRIM(@DValue)), '');
