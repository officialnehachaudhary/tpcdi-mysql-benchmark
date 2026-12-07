USE TPCDI;
GO

IF SCHEMA_ID(N'staging') IS NULL
BEGIN
    EXEC(N'CREATE SCHEMA [staging];');
END;
GO


CREATE TABLE staging.hr_raw (
    broker_id      VARCHAR(100)  NULL,
    manager_id     VARCHAR(100)  NULL,
    broker_name    NVARCHAR(255) NULL,
    branch_code    VARCHAR(100)  NULL,
    role_title     NVARCHAR(255) NULL,
    effective_date VARCHAR(50)   NULL
);

BULK INSERT staging.hr_raw
FROM '/tmp/HR.csv'
WITH (
    FORMAT = 'CSV',
    FIRSTROW = 1,
    FIELDTERMINATOR = ',',
    ROWTERMINATOR = '0x0a',
    TABLOCK
);
