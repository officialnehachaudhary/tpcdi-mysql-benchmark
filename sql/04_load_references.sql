USE tpcdi;

-- ---------------------------------------------------------------- DimDate
LOAD DATA LOCAL INFILE '/Users/nehachaudhary/tpcdi-mysql-benchmark/data/tpcdi/sf4/Batch1/Date.txt'
  INTO TABLE DimDate
  CHARACTER SET utf8mb4
  FIELDS TERMINATED BY '|'
  LINES TERMINATED BY '\r\n'
  (SK_DateID, DateValue, DateDesc, CalendarYearID, CalendarYearDesc,
   CalendarQtrID, CalendarQtrDesc, CalendarMonthID, CalendarMonthDesc,
   CalendarWeekID, CalendarWeekDesc, DayOfWeekNum, DayOfWeekDesc,
   FiscalYearID, FiscalYearDesc, FiscalQtrID, FiscalQtrDesc, @HolidayFlag)
  SET HolidayFlag = (TRIM(REPLACE(@HolidayFlag, '\r', '')) = 'true');

-- ---------------------------------------------------------------- DimTime
LOAD DATA LOCAL INFILE '/Users/nehachaudhary/tpcdi-mysql-benchmark/data/tpcdi/sf4/Batch1/Time.txt'
  INTO TABLE DimTime
  CHARACTER SET utf8mb4
  FIELDS TERMINATED BY '|'
  LINES TERMINATED BY '\r\n'
  (SK_TimeID, TimeValue, HourID, HourDesc, MinuteID, MinuteDesc,
   SecondID, SecondDesc, @MarketHoursFlag, @OfficeHoursFlag)
  SET MarketHoursFlag = (TRIM(REPLACE(@MarketHoursFlag, '\r', '')) = 'true'),
      OfficeHoursFlag = (TRIM(REPLACE(@OfficeHoursFlag, '\r', '')) = 'true');

-- --------------------------------------------------------------- Industry
LOAD DATA LOCAL INFILE '/Users/nehachaudhary/tpcdi-mysql-benchmark/data/tpcdi/sf4/Batch1/Industry.txt'
  INTO TABLE Industry
  CHARACTER SET utf8mb4
  FIELDS TERMINATED BY '|'
  LINES TERMINATED BY '\r\n'
  (IN_ID, IN_NAME, IN_SC_ID);

-- ------------------------------------------------------------- StatusType
LOAD DATA LOCAL INFILE '/Users/nehachaudhary/tpcdi-mysql-benchmark/data/tpcdi/sf4/Batch1/StatusType.txt'
  INTO TABLE StatusType
  CHARACTER SET utf8mb4
  FIELDS TERMINATED BY '|'
  LINES TERMINATED BY '\r\n'
  (ST_ID, ST_NAME);

-- ---------------------------------------------------------------- TaxRate
LOAD DATA LOCAL INFILE '/Users/nehachaudhary/tpcdi-mysql-benchmark/data/tpcdi/sf4/Batch1/TaxRate.txt'
  INTO TABLE TaxRate
  CHARACTER SET utf8mb4
  FIELDS TERMINATED BY '|'
  LINES TERMINATED BY '\r\n'
  (TX_ID, TX_NAME, TX_RATE);

-- -------------------------------------------------------------- TradeType
LOAD DATA LOCAL INFILE '/Users/nehachaudhary/tpcdi-mysql-benchmark/data/tpcdi/sf4/Batch1/TradeType.txt'
  INTO TABLE TradeType
  CHARACTER SET utf8mb4
  FIELDS TERMINATED BY '|'
  LINES TERMINATED BY '\r\n'
  (TT_ID, TT_NAME, TT_IS_SELL, TT_IS_MRKT);