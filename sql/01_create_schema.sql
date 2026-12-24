-- DATA WAREHOUSE SCHEMA CREATION --

-- TPC-DI Data Warehouse schema for MySQL.

-- 3.2.1 DimAccount
CREATE TABLE DimAccount (
    SK_AccountID   DECIMAL(11, 0)  NOT NULL,
    AccountID      DECIMAL(11, 0)  NOT NULL,
    SK_BrokerID    DECIMAL(11, 0)  NOT NULL,
    SK_CustomerID  DECIMAL(11, 0)  NOT NULL,
    Status         CHAR(10) NOT NULL,
    AccountDesc    CHAR(50) NULL,
    TaxStatus      DECIMAL(1, 0)  NULL CHECK (TaxStatus IN (0, 1, 2)),
    IsCurrent      BIT NOT NULL,
    BatchID        DECIMAL(5, 0)  NOT NULL,
    EffectiveDate  DATE NOT NULL,
    EndDate        DATE NOT NULL,
    PRIMARY KEY (SK_AccountID),
    KEY idx_account_history (AccountID, EffectiveDate, EndDate)
);

-- 3.2.2 DimBroker
CREATE TABLE DimBroker (
    SK_BrokerID    DECIMAL(11, 0)  NOT NULL,
    BrokerID       DECIMAL(11, 0)  NOT NULL,
    ManagerID      DECIMAL(11, 0)  NULL,
    FirstName      CHAR(50) NOT NULL,
    LastName       CHAR(50) NOT NULL,
    MiddleInitial  CHAR(1) NULL,
    Branch         CHAR(50) NULL,
    Office         CHAR(50) NULL,
    Phone          CHAR(14) NULL,
    IsCurrent      BIT NOT NULL,
    BatchID        DECIMAL(5, 0)  NOT NULL,
    EffectiveDate  DATE NOT NULL,
    EndDate        DATE NOT NULL,
    PRIMARY KEY (SK_BrokerID)
);

-- 3.2.3 DimCompany
CREATE TABLE DimCompany (
    SK_CompanyID   DECIMAL(11, 0)  NOT NULL,
    CompanyID      DECIMAL(11, 0)  NOT NULL,
    Status         CHAR(10) NOT NULL,
    Name           CHAR(60) NOT NULL,
    Industry       CHAR(50) NOT NULL,
    SPrating       CHAR(4) NULL,
    isLowGrade     BIT NULL,
    CEO            CHAR(100) NOT NULL,
    AddressLine1   CHAR(80) NULL,
    AddressLine2   CHAR(80) NULL,
    PostalCode     CHAR(12) NOT NULL,
    City           CHAR(25) NOT NULL,
    StateProv      CHAR(20) NOT NULL,
    Country        CHAR(24) NULL,
    Description    CHAR(150) NOT NULL,
    FoundingDate   DATE NULL,
    IsCurrent      BIT NOT NULL,
    BatchID        DECIMAL(5, 0)  NOT NULL,
    EffectiveDate  DATE NOT NULL,
    EndDate        DATE NOT NULL,
    PRIMARY KEY (SK_CompanyID)
);


-- 3.2.4 DimCustomer
CREATE TABLE DimCustomer (
    SK_CustomerID       DECIMAL(11, 0)  NOT NULL,
    CustomerID          DECIMAL(11, 0)  NOT NULL,
    TaxID               CHAR(20) NOT NULL,
    Status              CHAR(10) NOT NULL,
    LastName            CHAR(30) NOT NULL,
    FirstName           CHAR(30) NOT NULL,
    MiddleInitial       CHAR(1) NULL,
    Gender              CHAR(1) NULL,
    Tier                DECIMAL(1, 0)  NULL,
    DOB                 DATE NOT NULL,
    AddressLine1        CHAR(80) NOT NULL,
    AddressLine2        CHAR(80) NULL,
    PostalCode          CHAR(12) NOT NULL,
    City                CHAR(25) NOT NULL,
    StateProv           CHAR(20) NOT NULL,
    Country             CHAR(24) NULL,
    Phone1              CHAR(30) NULL,
    Phone2              CHAR(30) NULL,
    Phone3              CHAR(30) NULL,
    Email1              CHAR(50) NULL,
    Email2              CHAR(50) NULL,
    NationalTaxRateDesc CHAR(50) NULL,
    NationalTaxRate     DECIMAL(6, 5)  NULL,
    LocalTaxRateDesc    CHAR(50) NULL,
    LocalTaxRate        DECIMAL(6, 5)  NULL,
    AgencyID            CHAR(30) NULL,
    CreditRating        DECIMAL(5, 0)  NULL,
    NetWorth            DECIMAL(10, 0) NULL,
    MarketingNameplate  CHAR(100) NULL,
    IsCurrent           BIT NOT NULL,
    BatchID             DECIMAL(5, 0)  NOT NULL,
    EffectiveDate       DATE NOT NULL,
    EndDate             DATE NOT NULL,
    PRIMARY KEY (SK_CustomerID),
    KEY idx_customer_history (CustomerID, EffectiveDate, EndDate)
);


-- 3.2.5 DimDate
CREATE TABLE DimDate (
    SK_DateID          DECIMAL(11, 0)  NOT NULL,
    DateValue          DATE NOT NULL,
    DateDesc           CHAR(20) NOT NULL,
    CalendarYearID     DECIMAL(4, 0)  NOT NULL,
    CalendarYearDesc   CHAR(20) NOT NULL,
    CalendarQtrID      DECIMAL(5, 0)  NOT NULL,
    CalendarQtrDesc    CHAR(20) NOT NULL,
    CalendarMonthID    DECIMAL(6, 0)  NOT NULL,
    CalendarMonthDesc  CHAR(20) NOT NULL,
    CalendarWeekID     DECIMAL(6, 0)  NOT NULL,
    CalendarWeekDesc   CHAR(20) NOT NULL,
    DayOfWeekNum       DECIMAL(1, 0)  NOT NULL,
    DayOfWeekDesc      CHAR(10) NOT NULL,
    FiscalYearID       DECIMAL(4, 0)  NOT NULL,
    FiscalYearDesc     CHAR(20) NOT NULL,
    FiscalQtrID        DECIMAL(5, 0)  NOT NULL,
    FiscalQtrDesc      CHAR(20) NOT NULL,
    HolidayFlag        BIT NULL,
    PRIMARY KEY (SK_DateID),
    KEY idx_date_value (DateValue)
);



-- 3.2.6 DimSecurity
CREATE TABLE DimSecurity (
    SK_SecurityID          DECIMAL(11, 0)  NOT NULL,
    Symbol                 CHAR(15) NOT NULL,
    Issue                  CHAR(6) NOT NULL,
    Status                 CHAR(10) NOT NULL,
    Name                   CHAR(70) NOT NULL,
    ExchangeID             CHAR(6) NOT NULL,
    SK_CompanyID           DECIMAL(11, 0)  NOT NULL,
    SharesOutstanding      DECIMAL(12, 0)  NOT NULL,
    FirstTrade             DATE NOT NULL,
    FirstTradeOnExchange   DATE NOT NULL,
    Dividend               DECIMAL(10, 2) NOT NULL,
    IsCurrent              BIT NOT NULL,
    BatchID                DECIMAL(5, 0) NOT NULL,
    EffectiveDate          DATE NOT NULL,
    EndDate                DATE NOT NULL,
    PRIMARY KEY (SK_SecurityID),
    KEY idx_security_history (Symbol, EffectiveDate, EndDate)
);

-- 3.2.7 DimTime
CREATE TABLE DimTime (
    SK_TimeID        DECIMAL(11, 0)  NOT NULL,
    TimeValue        TIME(3) NOT NULL,
    HourID           DECIMAL(2, 0)  NOT NULL,
    HourDesc         CHAR(20) NOT NULL,
    MinuteID         DECIMAL(2, 0)  NOT NULL,
    MinuteDesc       CHAR(20) NOT NULL,
    SecondID         DECIMAL(2, 0)  NOT NULL,
    SecondDesc       CHAR(20) NOT NULL,
    MarketHoursFlag  BIT NULL,
    OfficeHoursFlag  BIT NULL,
    PRIMARY KEY (SK_TimeID),
    KEY idx_time_value (TimeValue)
);

-- 3.2.7.1 DimTrade
CREATE TABLE DimTrade (
    TradeID          DECIMAL(11, 0)  NOT NULL,
    SK_BrokerID      DECIMAL(11, 0)  NULL,
    SK_CreateDateID  DECIMAL(11, 0)  NOT NULL,
    SK_CreateTimeID  DECIMAL(11, 0)  NOT NULL,
    SK_CloseDateID   DECIMAL(11, 0)  NULL,
    SK_CloseTimeID   DECIMAL(11, 0)  NULL,
    Status           CHAR(10) NOT NULL,
    Type             CHAR(12) NOT NULL,
    CashFlag         BIT NOT NULL,
    SK_SecurityID    DECIMAL(11, 0)  NOT NULL,
    SK_CompanyID     DECIMAL(11, 0)  NOT NULL,
    Quantity         DECIMAL(6, 0)  NOT NULL,
    BidPrice         DECIMAL(8, 2)  NOT NULL,
    SK_CustomerID    DECIMAL(11, 0)  NOT NULL,
    SK_AccountID     DECIMAL(11, 0)  NOT NULL,
    ExecutedBy       CHAR(64) NOT NULL,
    TradePrice       DECIMAL(8, 2)  NULL,
    Fee              DECIMAL(10, 2)  NULL,
    Commission       DECIMAL(10, 2)  NULL,
    Tax              DECIMAL(10, 2)  NULL,
    BatchID          DECIMAL(5, 0)  NOT NULL,
    PRIMARY KEY (TradeID)
);

-- 3.2.8 DImessages
CREATE TABLE DImessages (
    MessageDateAndTime  DATETIME(3) NOT NULL,
    BatchID             DECIMAL(5, 0)  NOT NULL,
    MessageSource       CHAR(30) NULL,
    MessageText         CHAR(50) NOT NULL,
    MessageType         CHAR(12) NOT NULL,
    MessageData         CHAR(100) NULL
);

-- 3.2.9 FactCashBalances
CREATE TABLE FactCashBalances (
    SK_CustomerID  DECIMAL(11, 0)  NOT NULL,
    SK_AccountID   DECIMAL(11, 0)  NOT NULL,
    SK_DateID      DECIMAL(11, 0)  NOT NULL,
    Cash           DECIMAL(15, 2) NOT NULL,
    BatchID        DECIMAL(5, 0)  NOT NULL,
    PRIMARY KEY (SK_AccountID, SK_DateID)
);

-- 3.2.10 FactHoldings
CREATE TABLE FactHoldings (
    TradeID         DECIMAL(11, 0)  NOT NULL,
    CurrentTradeID  DECIMAL(11, 0)  NOT NULL,
    SK_CustomerID   DECIMAL(11, 0)  NOT NULL,
    SK_AccountID    DECIMAL(11, 0)  NOT NULL,
    SK_SecurityID   DECIMAL(11, 0)  NOT NULL,
    SK_CompanyID    DECIMAL(11, 0)  NOT NULL,
    SK_DateID       DECIMAL(11, 0)  NOT NULL,
    SK_TimeID       DECIMAL(11, 0)  NOT NULL,
    CurrentPrice    DECIMAL(8, 2) NOT NULL CHECK (CurrentPrice > 0),
    CurrentHolding  DECIMAL(6, 0) NOT NULL,
    BatchID         DECIMAL(5, 0)  NOT NULL,
    KEY idx_holding_current_trade (CurrentTradeID)
);

-- 3.2.11 FactMarketHistory
CREATE TABLE FactMarketHistory (
    SK_SecurityID              DECIMAL(11, 0)  NOT NULL,
    SK_CompanyID               DECIMAL(11, 0)  NOT NULL,
    SK_DateID                  DECIMAL(11, 0)  NOT NULL,
    PERatio                    DECIMAL(10, 2)  NULL,
    Yield                      DECIMAL(5, 2)  NOT NULL,
    FiftyTwoWeekHigh           DECIMAL(8, 2)  NOT NULL,
    SK_FiftyTwoWeekHighDate    DECIMAL(11, 0)  NOT NULL,
    FiftyTwoWeekLow            DECIMAL(8, 2)  NOT NULL,
    SK_FiftyTwoWeekLowDate     DECIMAL(11, 0)  NOT NULL,
    ClosePrice                 DECIMAL(8, 2)  NOT NULL,
    DayHigh                    DECIMAL(8, 2)  NOT NULL,
    DayLow                     DECIMAL(8, 2)  NOT NULL,
    Volume                     DECIMAL(12, 0)  NOT NULL,
    BatchID                    DECIMAL(5, 0)  NOT NULL,
    PRIMARY KEY (SK_SecurityID, SK_DateID)
);


-- 3.2.12 FactWatches
CREATE TABLE FactWatches (
    SK_CustomerID           DECIMAL(11, 0)  NOT NULL,
    SK_SecurityID           DECIMAL(11, 0)  NOT NULL,
    SK_DateID_DatePlaced    DECIMAL(11, 0)  NOT NULL,
    SK_DateID_DateRemoved   DECIMAL(11, 0)  NULL,
    BatchID                 DECIMAL(5, 0)  NOT NULL,
    KEY idx_watch_placement (SK_CustomerID, SK_SecurityID, SK_DateID_DatePlaced)
);

-- 3.2.13 Industry
CREATE TABLE Industry (
    IN_ID     CHAR(2) NOT NULL,
    IN_NAME   CHAR(50) NOT NULL,
    IN_SC_ID  CHAR(4) NOT NULL,
    PRIMARY KEY (IN_ID)
);

-- 3.2.14 Financial
CREATE TABLE Financial (
    SK_CompanyID      DECIMAL(11, 0)  NOT NULL,
    FI_YEAR           DECIMAL(4, 0)  NOT NULL,
    FI_QTR            DECIMAL(1, 0)  NOT NULL CHECK (FI_QTR IN (1, 2, 3, 4)),
    FI_QTR_START_DATE DATE NOT NULL,
    FI_REVENUE        DECIMAL(15, 2) NOT NULL,
    FI_NET_EARN       DECIMAL(15, 2) NOT NULL,
    FI_BASIC_EPS      DECIMAL(10, 2) NOT NULL,
    FI_DILUT_EPS      DECIMAL(10, 2) NOT NULL,
    FI_MARGIN         DECIMAL(10, 2) NOT NULL,
    FI_INVENTORY      DECIMAL(15, 2) NOT NULL,
    FI_ASSETS         DECIMAL(15, 2) NOT NULL,
    FI_LIABILITY      DECIMAL(15, 2) NOT NULL,
    FI_OUT_BASIC      DECIMAL(12, 0) NOT NULL,
    FI_OUT_DILUT      DECIMAL(12, 0) NOT NULL,
    PRIMARY KEY (SK_CompanyID, FI_YEAR, FI_QTR)
);

-- 3.2.15 Prospect
CREATE TABLE Prospect (
    AgencyID            CHAR(30) NOT NULL,
    SK_RecordDateID     DECIMAL(11, 0)  NOT NULL,
    SK_UpdateDateID     DECIMAL(11, 0)  NOT NULL,
    BatchID             DECIMAL(5, 0)  NOT NULL,
    IsCustomer          BIT NOT NULL,
    LastName            CHAR(30) NOT NULL,
    FirstName           CHAR(30) NOT NULL,
    MiddleInitial       CHAR(1) NULL,
    Gender              CHAR(1) NULL,
    AddressLine1        CHAR(80) NULL,
    AddressLine2        CHAR(80) NULL,
    PostalCode          CHAR(12) NULL,
    City                CHAR(25) NOT NULL,
    State               CHAR(20) NOT NULL,
    Country             CHAR(24) NULL,
    Phone               CHAR(30) NULL,
    Income              DECIMAL(9, 0) NULL,
    NumberCars          DECIMAL(2, 0)  NULL,
    NumberChildren      DECIMAL(2, 0)  NULL,
    MaritalStatus       CHAR(1) NULL,
    Age                 DECIMAL(3, 0)  NULL,
    CreditRating        DECIMAL(4, 0)  NULL,
    OwnOrRentFlag       CHAR(1) NULL,
    Employer            CHAR(30) NULL,
    NumberCreditCards   DECIMAL(2, 0)  NULL,
    NetWorth            DECIMAL(12, 0)  NULL,
    MarketingNameplate  CHAR(100) NULL,
    PRIMARY KEY (AgencyID)
);

-- 3.2.16 StatusType
CREATE TABLE StatusType (
    ST_ID    CHAR(4) NOT NULL,
    ST_NAME  CHAR(10) NOT NULL,
    PRIMARY KEY (ST_ID)
);

-- 3.2.17 TaxRate
CREATE TABLE TaxRate (
    TX_ID    CHAR(4) NOT NULL,
    TX_NAME  CHAR(50) NOT NULL,
    TX_RATE  DECIMAL(6, 5)  NOT NULL,
    PRIMARY KEY (TX_ID)
);

-- 3.2.18 TradeType
CREATE TABLE TradeType (
    TT_ID       CHAR(3) NOT NULL,
    TT_NAME     CHAR(12) NOT NULL,
    TT_IS_SELL  DECIMAL(1, 0)  NOT NULL,
    TT_IS_MRKT  DECIMAL(1, 0)  NOT NULL,
    PRIMARY KEY (TT_ID)
);

-- 3.2.19 Audit
CREATE TABLE Audit (
    DataSet    CHAR(20) NOT NULL,
    BatchID    DECIMAL(5, 0)  NULL,
    Date       DATE NULL,
    Attribute  CHAR(50) NOT NULL,
    Value      DECIMAL(15, 0) NULL,
    DValue     DECIMAL(20, 5) NULL
);