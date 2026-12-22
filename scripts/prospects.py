"""Parse historical prospect records and derive their marketing attributes."""

import csv
import re
from pathlib import Path


FIELDS = (
    "AgencyID", "LastName", "FirstName", "MiddleInitial", "Gender",
    "AddressLine1", "AddressLine2", "PostalCode", "City", "State", "Country",
    "Phone", "Income", "NumberCars", "NumberChildren", "MaritalStatus", "Age",
    "CreditRating", "OwnOrRentFlag", "Employer", "NumberCreditCards", "NetWorth",
)
TEXT_LIMITS = {
    "AgencyID": 30, "LastName": 30, "FirstName": 30, "MiddleInitial": 1,
    "Gender": 1, "AddressLine1": 80, "AddressLine2": 80, "PostalCode": 12,
    "City": 25, "State": 20, "Country": 24, "Phone": 30, "MaritalStatus": 1,
    "OwnOrRentFlag": 1, "Employer": 30,
}
NUMERIC_LIMITS = {
    "Income": 9, "NumberCars": 2, "NumberChildren": 2, "Age": 3,
    "CreditRating": 4, "NumberCreditCards": 2, "NetWorth": 12,
}
REQUIRED = frozenset(("AgencyID", "LastName", "FirstName", "City", "State"))
MATCH_FIELDS = ("LastName", "FirstName", "AddressLine1", "AddressLine2", "PostalCode")


def match_key(row):
    """Return the case-insensitive, NULL-aware customer/prospect match key."""
    return tuple(row[field].upper() if row[field] is not None else None for field in MATCH_FIELDS)


def marketing_nameplate(row):
    """Apply the six ordered TPC-DI marketing predicates."""
    def greater(field, value):
        return row[field] is not None and row[field] > value

    def less(field, value):
        return row[field] is not None and row[field] < value

    tags = []
    if greater("NetWorth", 1000000) or greater("Income", 200000):
        tags.append("HighValue")
    if greater("NumberChildren", 3) or greater("NumberCreditCards", 5):
        tags.append("Expenses")
    if greater("Age", 45):
        tags.append("Boomer")
    if less("Income", 50000) or less("CreditRating", 600) or less("NetWorth", 100000):
        tags.append("MoneyAlert")
    if greater("NumberCars", 3) or greater("NumberCreditCards", 7):
        tags.append("Spender")
    if less("Age", 25) and greater("NetWorth", 1000000):
        tags.append("Inherited")
    return "+".join(tags) if tags else None


def read_prospects(path):
    """Validate Prospect.csv and return its rows with derived nameplates."""
    path = Path(path)
    rows = []
    agency_ids = set()
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            for fields in reader:
                try:
                    if len(fields) != len(FIELDS):
                        raise ValueError(f"expected {len(FIELDS)} fields, found {len(fields)}")
                    row = {}
                    for field, value in zip(FIELDS, fields):
                        if field in TEXT_LIMITS:
                            if len(value) > TEXT_LIMITS[field] or (field in REQUIRED and not value):
                                raise ValueError(f"invalid {field}: {value!r}")
                            row[field] = value if value else None
                        else:
                            if value and (not re.fullmatch(r"[0-9]+", value) or int(value) >= 10 ** NUMERIC_LIMITS[field]):
                                raise ValueError(f"invalid {field}: {value!r}")
                            row[field] = int(value) if value else None
                    if row["AgencyID"] in agency_ids:
                        raise ValueError(f"duplicate AgencyID: {row['AgencyID']!r}")
                    agency_ids.add(row["AgencyID"])
                    row["MarketingNameplate"] = marketing_nameplate(row)
                    rows.append(row)
                except ValueError as exc:
                    raise ValueError(f"line {reader.line_num}: {exc}") from exc
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not rows:
        raise ValueError(f"{path}: prospect file is empty")
    return rows
