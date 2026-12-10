-- DATA WAREHOUSE SCHEMA CREATION
--
-- Usage: mysql tpcdi < sql/01_create_schema.sql
-- Re-runnable: drops and recreates every TPC-DI table. bench_timing is kept
-- across runs (CREATE TABLE IF NOT EXISTS) so benchmark history survives.

DROP TABLE IF EXISTS
  DimDate, DimTime, Industry, StatusType, TaxRate, TradeType,
  DimBroker, DimCompany, DimSecurity, DimCustomer, DimAccount, DimTrade,
  FactCashBalances, FactHoldings, FactMarketHistory, FactWatches,
  Financial, Prospect, DImessages, Audit;

CREATE TABLE DimDate (
  SK_DateID INT NOT NULL PRIMARY KEY,
  DateValue DATE NOT NULL,
  DateDesc VARCHAR(20) NOT NULL,
  CalendarYearID SMALLINT NOT NULL,
  CalendarYearDesc VARCHAR(20) NOT NULL,
  CalendarQtrID INT NOT NULL,
  CalendarQtrDesc VARCHAR(20) NOT NULL,
  CalendarMonthID INT NOT NULL,
  CalendarMonthDesc VARCHAR(20) NOT NULL,
  CalendarWeekID INT NOT NULL,
  CalendarWeekDesc VARCHAR(20) NOT NULL,
  DayOfWeekNum TINYINT NOT NULL,
  DayOfWeekDesc VARCHAR(10) NOT NULL,
  FiscalYearID SMALLINT NOT NULL,
  FiscalYearDesc VARCHAR(20) NOT NULL,
  FiscalQtrID INT NOT NULL,
  FiscalQtrDesc VARCHAR(20) NOT NULL,
  HolidayFlag BIT
);

CREATE TABLE DimTime (
  SK_TimeID INT NOT NULL PRIMARY KEY,
  TimeValue TIME NOT NULL,
  HourID TINYINT NOT NULL,
  HourDesc VARCHAR(20) NOT NULL,
  MinuteID SMALLINT NOT NULL,
  MinuteDesc VARCHAR(20) NOT NULL,
  SecondID INT NOT NULL,
  SecondDesc VARCHAR(20) NOT NULL,
  MarketHoursFlag BIT,
  OfficeHoursFlag BIT
);

CREATE TABLE Industry (
  IN_ID CHAR(2) NOT NULL PRIMARY KEY,
  IN_NAME VARCHAR(50) NOT NULL,
  IN_SC_ID CHAR(4) NOT NULL
);

CREATE TABLE StatusType (
  ST_ID CHAR(4) NOT NULL PRIMARY KEY,
  ST_NAME CHAR(10) NOT NULL
);

CREATE TABLE TaxRate (
  TX_ID CHAR(4) NOT NULL PRIMARY KEY,
  TX_NAME VARCHAR(50) NOT NULL,
  TX_RATE DECIMAL(6,5) NOT NULL
);

CREATE TABLE TradeType (
  TT_ID CHAR(3) NOT NULL PRIMARY KEY,
  TT_NAME CHAR(12) NOT NULL,
  TT_IS_SELL TINYINT NOT NULL,
  TT_IS_MRKT TINYINT NOT NULL
);

CREATE TABLE DimBroker (
  SK_BrokerID INT NOT NULL PRIMARY KEY,
  BrokerID INT NOT NULL,
  ManagerID INT,
  FirstName CHAR(50) NOT NULL,
  LastName CHAR(50) NOT NULL,
  MiddleInitial CHAR(1),
  Branch CHAR(50),
  Office CHAR(50),
  Phone CHAR(14),
  IsCurrent BIT NOT NULL,
  BatchID SMALLINT NOT NULL,
  EffectiveDate DATE NOT NULL,
  EndDate DATE NOT NULL
);

CREATE TABLE DimCompany (
  SK_CompanyID INT NOT NULL PRIMARY KEY,
  CompanyID INT NOT NULL,
  Status CHAR(10) NOT NULL,
  Name CHAR(60) NOT NULL,
  Industry CHAR(50) NOT NULL,
  SPrating CHAR(4),
  isLowGrade BIT,
  CEO CHAR(100) NOT NULL,
  AddressLine1 CHAR(80),
  AddressLine2 CHAR(80),
  PostalCode CHAR(12) NOT NULL,
  City CHAR(25) NOT NULL,
  StateProv CHAR(20) NOT NULL,
  Country CHAR(24),
  Description CHAR(150) NOT NULL,
  FoundingDate DATE,
  IsCurrent BIT NOT NULL,
  BatchID SMALLINT NOT NULL,
  EffectiveDate DATE NOT NULL,
  EndDate DATE NOT NULL
);

CREATE TABLE DimSecurity (
  SK_SecurityID INT NOT NULL PRIMARY KEY,
  Symbol CHAR(15) NOT NULL,
  Issue CHAR(6) NOT NULL,
  Status CHAR(10) NOT NULL,
  Name CHAR(70) NOT NULL,
  ExchangeID CHAR(6) NOT NULL,
  SK_CompanyID INT NOT NULL,
  SharesOutstanding BIGINT NOT NULL,
  FirstTrade DATE NOT NULL,
  FirstTradeOnExchange DATE NOT NULL,
  Dividend DECIMAL(10,2) NOT NULL,
  IsCurrent BIT NOT NULL,
  BatchID SMALLINT NOT NULL,
  EffectiveDate DATE NOT NULL,
  EndDate DATE NOT NULL
);

CREATE TABLE DimCustomer (
  SK_CustomerID INT NOT NULL  PRIMARY KEY,
  CustomerID INT NOT NULL,
  TaxID CHAR(20) NOT NULL,
  Status CHAR(10) NOT NULL,
  LastName CHAR(30) NOT NULL,
  FirstName CHAR(30) NOT NULL,
  MiddleInitial CHAR(1),
  Gender CHAR(1),
  Tier TINYINT,
  DOB DATE NOT NULL,
  AddressLine1 VARCHAR(80) NOT NULL,
  AddressLine2 VARCHAR(80),
  PostalCode CHAR(12) NOT NULL,
  City CHAR(25) NOT NULL,
  StateProv CHAR(20) NOT NULL,
  Country CHAR(24),
  Phone1 CHAR(30),
  Phone2 CHAR(30),
  Phone3 CHAR(30),
  Email1 CHAR(50),
  Email2 CHAR(50),
  NationalTaxRateDesc VARCHAR(50),
  NationalTaxRate DECIMAL(6,5),
  LocalTaxRateDesc VARCHAR(50),
  LocalTaxRate DECIMAL(6,5),
  AgencyID CHAR(30),
  CreditRating INT,
  NetWorth DECIMAL(10),
  MarketingNameplate VARCHAR(100),
  IsCurrent BIT NOT NULL,
  BatchID SMALLINT NOT NULL,
  EffectiveDate DATE NOT NULL,
  EndDate DATE NOT NULL
);

CREATE TABLE DimAccount (
  SK_AccountID INT NOT NULL PRIMARY KEY,
  AccountID INT NOT NULL,
  SK_BrokerID INT NOT NULL,
  SK_CustomerID INT NOT NULL,
  Status CHAR(10) NOT NULL,
  AccountDesc VARCHAR(50),
  TaxStatus TINYINT,
  IsCurrent BIT NOT NULL,
  BatchID SMALLINT NOT NULL,
  EffectiveDate DATE NOT NULL,
  EndDate DATE NOT NULL
);

CREATE TABLE DimTrade (
  TradeID INT NOT NULL,
  SK_BrokerID INT,
  SK_CreateDateID INT NOT NULL,
  SK_CreateTimeID INT NOT NULL,
  SK_CloseDateID INT,
  SK_CloseTimeID INT,
  Status CHAR(10) NOT NULL,
  Type CHAR(12) NOT NULL,
  CashFlag BIT NOT NULL,
  SK_SecurityID INT NOT NULL,
  SK_CompanyID INT NOT NULL,
  Quantity INT NOT NULL,
  BidPrice DECIMAL(8,2) NOT NULL,
  SK_CustomerID INT NOT NULL,
  SK_AccountID INT NOT NULL,
  ExecutedBy VARCHAR(64) NOT NULL,
  TradePrice DECIMAL(8,2),
  Fee DECIMAL(10,2),
  Commission DECIMAL(10,2),
  Tax DECIMAL(10,2),
  BatchID SMALLINT NOT NULL
);

CREATE TABLE FactCashBalances (
  SK_CustomerID INT NOT NULL,
  SK_AccountID INT NOT NULL,
  SK_DateID INT NOT NULL,
  Cash DECIMAL(15,2) NOT NULL,
  BatchID SMALLINT NOT NULL
);

CREATE TABLE FactHoldings (
  TradeID INT NOT NULL,
  CurrentTradeID INT NOT NULL,
  SK_CustomerID INT NOT NULL,
  SK_AccountID INT NOT NULL,
  SK_SecurityID INT NOT NULL,
  SK_CompanyID INT NOT NULL,
  SK_DateID INT NOT NULL,
  SK_TimeID INT NOT NULL,
  CurrentPrice DECIMAL(8,2),
  CurrentHolding INT NOT NULL,
  BatchID SMALLINT NOT NULL
);

CREATE TABLE FactMarketHistory (
  SK_SecurityID INT NOT NULL,
  SK_CompanyID INT NOT NULL,
  SK_DateID INT NOT NULL,
  PERatio DECIMAL(10,2),
  Yield DECIMAL(5,2) NOT NULL,
  FiftyTwoWeekHigh DECIMAL(8,2) NOT NULL,
  SK_FiftyTwoWeekHighDate INT NOT NULL,
  FiftyTwoWeekLow DECIMAL(8,2) NOT NULL,
  SK_FiftyTwoWeekLowDate INT NOT NULL,
  ClosePrice DECIMAL(8,2) NOT NULL,
  DayHigh DECIMAL(8,2) NOT NULL,
  DayLow DECIMAL(8,2) NOT NULL,
  Volume BIGINT NOT NULL,
  BatchID SMALLINT NOT NULL
);

CREATE TABLE FactWatches (
  SK_CustomerID INT NOT NULL,
  SK_SecurityID INT NOT NULL,
  SK_DateID_DatePlaced INT NOT NULL,
  SK_DateID_DateRemoved INT,
  BatchID SMALLINT NOT NULL
);

CREATE TABLE Financial (
  SK_CompanyID INT NOT NULL,
  FI_YEAR SMALLINT NOT NULL,
  FI_QTR TINYINT NOT NULL,
  FI_QTR_START_DATE DATE NOT NULL,
  FI_REVENUE DECIMAL(15,2) NOT NULL,
  FI_NET_EARN DECIMAL(15,2) NOT NULL,
  FI_BASIC_EPS DECIMAL(10,2) NOT NULL,
  FI_DILUT_EPS DECIMAL(10,2) NOT NULL,
  FI_MARGIN DECIMAL(10,2) NOT NULL,
  FI_INVENTORY DECIMAL(15,2) NOT NULL,
  FI_ASSETS DECIMAL(15,2) NOT NULL,
  FI_LIABILITY DECIMAL(15,2) NOT NULL,
  FI_OUT_BASIC BIGINT NOT NULL,
  FI_OUT_DILUT BIGINT NOT NULL
);

CREATE TABLE Prospect (
  AgencyID CHAR(30) NOT NULL PRIMARY KEY,
  SK_RecordDateID INT NOT NULL,
  SK_UpdateDateID INT NOT NULL,
  BatchID SMALLINT NOT NULL,
  IsCustomer BIT NOT NULL,
  LastName CHAR(30) NOT NULL,
  FirstName CHAR(30) NOT NULL,
  MiddleInitial CHAR(1),
  Gender CHAR(1),
  AddressLine1 VARCHAR(80),
  AddressLine2 VARCHAR(80),
  PostalCode CHAR(12),
  City CHAR(25) NOT NULL,
  State CHAR(20) NOT NULL,
  Country CHAR(24),
  Phone CHAR(30),
  Income INT,
  NumberCars INT,
  NumberChildren INT,
  MaritalStatus CHAR(1),
  Age INT,
  CreditRating INT,
  OwnOrRentFlag CHAR(1),
  Employer VARCHAR(30),
  NumberCreditCards INT,
  NetWorth BIGINT,
  MarketingNameplate VARCHAR(100)
);

CREATE TABLE DImessages (
  MessageDateAndTime DATETIME NOT NULL,
  BatchID SMALLINT NOT NULL,
  MessageSource CHAR(30),
  MessageText CHAR(50) NOT NULL,
  MessageType CHAR(12) NOT NULL,
  MessageData VARCHAR(100)
);

-- Benchmark bookkeeping (not part of the TPC-DI schema)
CREATE TABLE IF NOT EXISTS bench_timing (
  run_id VARCHAR(40) NOT NULL,
  scale_factor DECIMAL(6,3) NOT NULL,
  batch_id SMALLINT NOT NULL,
  phase VARCHAR(60) NOT NULL,
  started_at DATETIME NOT NULL,
  seconds DECIMAL(12,3) NOT NULL,
  rows_processed BIGINT
);

-- Expected values shipped with the generated data (*_audit.csv),
-- loaded by sql/03_Audit_queries.sql
CREATE TABLE Audit (
    DataSet   CHAR(20)      NOT NULL,
    BatchID   INT           NULL,
    `Date`    DATE          NULL,
    Attribute CHAR(50)      NOT NULL,
    Value     BIGINT        NULL,
    DValue    DECIMAL(15,5) NULL
);