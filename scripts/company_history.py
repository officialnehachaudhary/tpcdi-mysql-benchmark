"""Temporal lookup of loaded company versions by CIK or exact source name."""

import re
from collections import defaultdict
from datetime import date

from scripts.mysql_runner import execute_sql


def company_index(database):
    output = execute_sql(
        "SELECT SK_CompanyID,CompanyID,HEX(Name),EffectiveDate,EndDate FROM DimCompany;",
        database,
    )
    index = defaultdict(list)
    for line in output.splitlines():
        fields = line.split("\t")
        try:
            if len(fields) != 5 or not fields[0].isdigit() or not fields[1].isdigit():
                raise ValueError("unexpected company columns")
            key, cik, name_hex, start, end = fields
            name = bytes.fromhex(name_hex).decode("utf-8")
            version = (date.fromisoformat(start), date.fromisoformat(end), int(key))
            if version[0] >= version[1]:
                raise ValueError("company version has an empty or negative interval")
            index[("cik", int(cik))].append(version)
            index[("name", name)].append(version)
        except (ValueError, UnicodeError) as exc:
            raise RuntimeError(f"invalid DimCompany row: {line!r}") from exc
    if not index:
        raise ValueError(f"DimCompany in {database} is empty")
    return index


def resolve_company(index, reference, posting_date):
    key = ("cik", int(reference)) if re.fullmatch(r"[0-9]+", reference) else ("name", reference)
    matches = [sk for start, end, sk in index.get(key, ()) if start <= posting_date < end]
    if len(matches) != 1:
        raise ValueError(f"company reference {reference!r} at {posting_date} has {len(matches)} matches")
    return matches[0]
