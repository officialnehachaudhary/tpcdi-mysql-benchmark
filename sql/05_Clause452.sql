-- Clause 4.5.2

CREATE DATABASE IF NOT EXISTS tpcdi_stage;

DROP TABLE IF EXISTS tpcdi_stage.stg_hr;
CREATE TABLE tpcdi_stage.stg_hr (
    EmployeeID        BIGINT           NOT NULL,
    ManagerID         BIGINT               NULL,
    EmployeeFirstName VARCHAR(30)      NOT NULL,
    EmployeeLastName  VARCHAR(30)      NOT NULL,
    EmployeeMI        VARCHAR(1)           NULL,
    EmployeeJobCode   SMALLINT UNSIGNED    NULL,
    EmployeeBranch    VARCHAR(30)          NULL,
    EmployeeOffice    VARCHAR(10)          NULL,
    EmployeePhone     VARCHAR(14)          NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

USE tpcdi;

LOAD DATA LOCAL INFILE '/Users/nehachaudhary/tpcdi-mysql-benchmark/data/tpcdi/sf4/Batch1/HR.csv'
  INTO TABLE tpcdi_stage.stg_hr
  CHARACTER SET utf8mb4
  FIELDS TERMINATED BY ','
  OPTIONALLY ENCLOSED BY '"'
  LINES TERMINATED BY '\r\n'
  (EmployeeID, @ManagerID, EmployeeFirstName, EmployeeLastName, @EmployeeMI,
   @EmployeeJobCode, @EmployeeBranch, @EmployeeOffice, @EmployeePhone)
  SET ManagerID       = NULLIF(TRIM(REPLACE(@ManagerID, '\r', '')), ''),
      EmployeeMI      = NULLIF(TRIM(REPLACE(@EmployeeMI, '\r', '')), ''),
      EmployeeJobCode = NULLIF(TRIM(REPLACE(@EmployeeJobCode, '\r', '')), ''),
      EmployeeBranch  = NULLIF(TRIM(REPLACE(@EmployeeBranch, '\r', '')), ''),
      EmployeeOffice  = NULLIF(TRIM(REPLACE(@EmployeeOffice, '\r', '')), ''),
      EmployeePhone   = NULLIF(TRIM(REPLACE(@EmployeePhone, '\r', '')), '');

INSERT INTO tpcdi.DimBroker
    (SK_BrokerID, BrokerID, ManagerID, FirstName, LastName, MiddleInitial,
     Branch, Office, Phone, IsCurrent, BatchID, EffectiveDate, EndDate)
SELECT
    ROW_NUMBER() OVER (ORDER BY h.EmployeeID),
    h.EmployeeID,
    h.ManagerID,
    h.EmployeeFirstName,
    h.EmployeeLastName,
    h.EmployeeMI,
    h.EmployeeBranch,
    h.EmployeeOffice,
    h.EmployeePhone,
    1,
    1,
    (SELECT MIN(DateValue) FROM tpcdi.DimDate),
    '9999-12-31'
FROM tpcdi_stage.stg_hr AS h
WHERE h.EmployeeJobCode = 314;

INSERT INTO tpcdi.DImessages
    (MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType,
     MessageData)
SELECT CURRENT_TIMESTAMP(3), 1, 'DimBroker', 'Inserted rows', 'Status',
       CAST(COUNT(*) AS CHAR)
FROM tpcdi.DimBroker;

DROP TABLE IF EXISTS tpcdi_stage.stg_hr;