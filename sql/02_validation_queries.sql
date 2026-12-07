--VALIDATION QUERIES--

SELECT   SK_AccountID,
         AccountID,
         SK_BrokerID,
         SK_CustomerID,
         Status,
         AccountDesc,
         TaxStatus,
         IsCurrent,
         BatchID,
         EffectiveDate,
         EndDate
FROM     DimAccount
ORDER BY AccountID, EffectiveDate;

SELECT   SK_BrokerID,
         BrokerID,
         ManagerID,
         FirstName,
         LastName,
         MiddleInitial,
         Branch,
         Office,
         Phone,
         IsCurrent,
         BatchID,
         EffectiveDate,
         EndDate
FROM     DimBroker
ORDER BY BrokerID, EffectiveDate;

SELECT   SK_CompanyID,
         CompanyID,
         Status,
         Name,
         Industry,
         SPrating,
         isLowGrade,
         CEO,
         AddressLine1,
         AddressLine2,
         PostalCode,
         City,
         StateProv,
         Country,
         Description,
         FoundingDate,
         IsCurrent,
         BatchID,
         EffectiveDate,
         EndDate
FROM     DimCompany
ORDER BY CompanyID, EffectiveDate;

SELECT   SK_CustomerID,
         CustomerID,
         TaxID,
         Status,
         LastName,
         FirstName,
         MiddleInitial,
         Gender,
         Tier,
         DOB,
         AddressLine1,
         AddressLine2,
         PostalCode,
         City,
         StateProv,
         Country,
         Phone1,
         Phone2,
         Phone3,
         Email1,
         Email2,
         NationalTaxRateDesc,
         NationalTaxRate,
         LocalTaxRateDesc,
         LocalTaxRate,
         AgencyID,
         CreditRating,
         NetWorth,
         MarketingNameplate,
         IsCurrent,
         BatchID,
         EffectiveDate,
         EndDate
FROM     DimCustomer
ORDER BY CustomerID, EffectiveDate;

SELECT   SK_DateID,
         DateValue,
         DateDesc,
         CalendarYearID,
         CalendarYearDesc,
         CalendarQtrID,
         CalendarQtrDesc,
         CalendarMonthID,
         CalendarMonthDesc,
         CalendarWeekID,
         CalendarWeekDesc,
         DayOfWeekNum,
         DayOfWeekDesc,
         FiscalYearID,
         FiscalYearDesc,
         FiscalQtrID,
         FiscalQtrDesc,
         HolidayFlag
FROM     DimDate
ORDER BY DateValue;

SELECT   SK_SecurityID,
         Symbol,
         Issue,
         Status,
         Name,
         ExchangeID,
         SK_CompanyID,
         SharesOutstanding,
         FirstTrade,
         FirstTradeOnExchange,
         Dividend,
         IsCurrent,
         BatchID,
         EffectiveDate,
         EndDate
FROM     DimSecurity
ORDER BY Symbol, EffectiveDate;

SELECT   SK_TimeID,
         TimeValue,
         HourID,
         HourDesc,
         MinuteID,
         MinuteDesc,
         SecondID,
         SecondDesc,
         MarketHoursFlag,
         OfficeHoursFlag
FROM     DimTime
ORDER BY TimeValue;

SELECT   TradeID,
         SK_BrokerID,
         SK_CreateDateID,
         SK_CreateTimeID,
         SK_CloseDateID,
         SK_CloseTimeID,
         Status,
         Type,
         CashFlag,
         SK_SecurityID,
         SK_CompanyID,
         Quantity,
         BidPrice,
         SK_CustomerID,
         SK_AccountID,
         ExecutedBy,
         TradePrice,
         Fee,
         Commission,
         Tax,
         BatchID
FROM     DimTrade
ORDER BY TradeID, Status;

SELECT   FCB.SK_CustomerID,
         FCB.SK_AccountID,
         FCB.SK_DateID,
         FCB.Cash,
         FCB.BatchID
FROM     FactCashBalances AS FCB
         LEFT OUTER JOIN
         DimAccount AS DA
         ON FCB.SK_AccountID = DA.SK_AccountID
         LEFT OUTER JOIN
         DimCustomer AS DC
         ON FCB.SK_CustomerID = DC.SK_CustomerID
         LEFT OUTER JOIN
         DimDate AS DD
         ON FCB.SK_DateID = DD.SK_DateID
ORDER BY DA.AccountID, DD.DateValue;

/*
select FH.TradeID, FH.CurrentTradeID, FH.SK_CustomerID,
FH.SK_AccountID, FH.SK_SecurityID, FH.SK_CompanyID, FH.SK_DateID,
FH.SK_TimeID, FH.CurrentPrice, FH.CurrentHolding, FH.BatchID from
FactHoldings as FH left outer join DimTrade as DT on
FH.TradeID=DT.TradeID left outer join DimAccount as DA on
FH.SK_AccountID=DA. SK_AccountID left outer join DimCustomer as DC
on FH. SK_CustomerID = DC. SK_CustomerID left outer join DimSecurity
as DS on FH.SK_SecurityID=DS.SK_SecurityID left outer join DimCompany
as DCo on FH.SK_CompanyID=DCo.SK_CompanyID left outer join
DimDate as DD on FH.SK_DateID=DD.SK_DateID left outer join DimTime
as DT on FH.SK_TimeID=DT.SK_TimeID order by FH.TradeID,
DD.DateValue, DT.TimeValue;
*/
SELECT   FH.TradeID,
         FH.CurrentTradeID,
         FH.SK_CustomerID,
         FH.SK_AccountID,
         FH.SK_SecurityID,
         FH.SK_CompanyID,
         FH.SK_DateID,
         FH.SK_TimeID,
         FH.CurrentPrice,
         FH.CurrentHolding,
         FH.BatchID
FROM     FactHoldings AS FH
         LEFT OUTER JOIN
         DimTrade AS DT
         ON FH.TradeID = DT.TradeID
         LEFT OUTER JOIN
         DimAccount AS DA
         ON FH.SK_AccountID = DA.SK_AccountID
         LEFT OUTER JOIN
         DimCustomer AS DC
         ON FH.SK_CustomerID = DC.SK_CustomerID
         LEFT OUTER JOIN
         DimSecurity AS DS
         ON FH.SK_SecurityID = DS.SK_SecurityID
         LEFT OUTER JOIN
         DimCompany AS DCo
         ON FH.SK_CompanyID = DCo.SK_CompanyID
         LEFT OUTER JOIN
         DimDate AS DD
         ON FH.SK_DateID = DD.SK_DateID
         LEFT OUTER JOIN
         DimTime AS DTi
         ON FH.SK_TimeID = DTi.SK_TimeID
ORDER BY FH.TradeID, DD.DateValue, DTi.TimeValue;

SELECT   FM.SK_SecurityID,
         FM.SK_CompanyID,
         FM.SK_DateID,
         FM.PERatio,
         FM.Yield,
         FM.FiftyTwoWeekHigh,
         FM.SK_FiftyTwoWeekHighDate,
         FM.FiftyTwoWeekLow,
         FM.SK_FiftyTwoWeekLowDate,
         FM.ClosePrice,
         FM.DayHigh,
         FM.DayLow,
         FM.Volume,
         FM.BatchID
FROM     FactMarketHistory AS FM
         LEFT OUTER JOIN
         DimSecurity AS DS
         ON FM.SK_SecurityID = DS.SK_SecurityID
         LEFT OUTER JOIN
         DimCompany AS DCo
         ON FM.SK_CompanyID = DCo.SK_CompanyID
         LEFT OUTER JOIN
         DimDate AS DD
         ON FM.SK_DateID = DD.SK_DateID
ORDER BY DS.Symbol, DD.DateValue;

SELECT   FW.SK_CustomerID,
         FW.SK_SecurityID,
         FW.SK_DateID_DatePlaced,
         FW.SK_DateID_DateRemoved,
         FW.BatchID
FROM     FactWatches AS FW
         LEFT OUTER JOIN
         DimSecurity AS DS
         ON FW.SK_SecurityID = DS.SK_SecurityID
         LEFT OUTER JOIN
         DimCustomer AS DC
         ON FW.SK_CustomerID = DC.SK_CustomerID
         LEFT OUTER JOIN
         DimDate AS DD
         ON FW.SK_DateID_DatePlaced = DD.SK_DateID
ORDER BY DC.CustomerID, DS.Symbol, DD.DateValue;

SELECT   FIN.SK_CompanyID,
         FIN.FI_YEAR,
         FI_QTR,
         FIN.FI_QTR_START_DATE,
         FIN.FI_REVENUE,
         FI_NET_EARN,
         FIN.FI_BASIC_EPS,
         FIN.FI_DILUT_EPS,
         FIN.FI_MARGIN,
         FIN.FI_INVENTORY,
         FIN.FI_ASSETS,
         FIN.FI_LIABILITY,
         FIN.FI_OUT_BASIC,
         FIN.FI_OUT_DILUT
FROM     Financial AS FIN
         LEFT OUTER JOIN
         DimCompany AS DC
         ON FIN.SK_CompanyID = DC.SK_CompanyID
ORDER BY DC.CompanyID, FIN.FI_QTR_START_DATE;

SELECT   P.AgencyID,
         P.SK_RecordDateID,
         P.SK_UpdateDateID,
         P.BatchID,
         P.IsCustomer,
         P.LastName,
         P.FirstName,
         P.MiddleInitial,
         P.Gender,
         P.AddressLine1,
         P.AddressLine2,
         P.PostalCode,
         P.City,
         P.State,
         P.Country,
         P.Phone,
         P.Income,
         P.NumberCars,
         P.NumberChildren,
         P.MaritalStatus,
         P.Age,
         P.CreditRating,
         P.OwnOrRentFlag,
         P.Employer,
         P.NumberCreditCards,
         P.NetWorth,
         P.MarketingNameplate
FROM     Prospect AS P
         LEFT OUTER JOIN
         DimDate AS DD
         ON P.SK_UpdateDateID = DD.SK_DateID
ORDER BY P.LastName, P.FirstName, DD.DateValue;

SELECT   MessageDateAndTime,
         BatchID,
         MessageSource,
         MessageText,
         MessageType,
         MessageData
FROM     DImessages
WHERE    MessageType <> 'Visibility'
ORDER BY BatchId, MessageSource, MessageText, MessageData;