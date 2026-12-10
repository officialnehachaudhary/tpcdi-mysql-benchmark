-- Staging table for Batch1/HR.csv (raw text, typed later by the ETL).
--
-- MySQL has no schemas inside a database, so staging tables live in the
-- warehouse database with an stg_ prefix.
--
-- LOAD DATA LOCAL INFILE resolves relative paths against the client's
-- working directory, so run this from the generated data directory:
--
--   cd data/tpcdi/sf4
--   mysql --local-infile=1 tpcdi < ../../../sql/04_staging_schema.sql
--
-- HR.csv layout (TPC-DI spec / PDGF tpc-di-schema.xml, table HR):
-- comma separated, no header line.

DROP TABLE IF EXISTS stg_hr;

CREATE TABLE stg_hr (
  EmployeeID        VARCHAR(20),
  ManagerID         VARCHAR(20),
  EmployeeFirstName VARCHAR(50),
  EmployeeLastName  VARCHAR(50),
  EmployeeMI        VARCHAR(1),
  EmployeeJobCode   VARCHAR(10),
  EmployeeBranch    VARCHAR(50),
  EmployeeOffice    VARCHAR(10),
  EmployeePhone     VARCHAR(14)
);

LOAD DATA LOCAL INFILE 'Batch1/HR.csv'
INTO TABLE stg_hr
FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
LINES TERMINATED BY '\n'
(@EmployeeID, @ManagerID, @EmployeeFirstName, @EmployeeLastName, @EmployeeMI,
 @EmployeeJobCode, @EmployeeBranch, @EmployeeOffice, @EmployeePhone)
SET EmployeeID        = NULLIF(@EmployeeID, ''),
    ManagerID         = NULLIF(@ManagerID, ''),
    EmployeeFirstName = NULLIF(@EmployeeFirstName, ''),
    EmployeeLastName  = NULLIF(@EmployeeLastName, ''),
    EmployeeMI        = NULLIF(@EmployeeMI, ''),
    EmployeeJobCode   = NULLIF(@EmployeeJobCode, ''),
    EmployeeBranch    = NULLIF(@EmployeeBranch, ''),
    EmployeeOffice    = NULLIF(@EmployeeOffice, ''),
    EmployeePhone     = NULLIF(TRIM(TRAILING '\r' FROM @EmployeePhone), '');
