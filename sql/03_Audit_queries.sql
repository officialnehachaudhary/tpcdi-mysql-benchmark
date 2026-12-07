USE [tpcdi];
GO

BULK INSERT dbo.Audit
FROM '/var/opt/mssql/data/tpcdi/Batch1_audit.csv'
WITH (
    FIRSTROW = 2,
    FIELDTERMINATOR = ',',
    ROWTERMINATOR = '0x0a',
    TABLOCK
);

BULK INSERT dbo.Audit
FROM '/var/opt/mssql/data/tpcdi/Batch2_audit.csv'
WITH (
    FIRSTROW = 2,
    FIELDTERMINATOR = ',',
    ROWTERMINATOR = '0x0a',
    TABLOCK
);

BULK INSERT dbo.Audit
FROM '/var/opt/mssql/data/tpcdi/Batch3_audit.csv'
WITH (
    FIRSTROW = 2,
    FIELDTERMINATOR = ',',
    ROWTERMINATOR = '0x0a',
    TABLOCK
);

GO

