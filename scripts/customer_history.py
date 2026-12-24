"""Build daily customer and account histories from historical XML actions."""

import re
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree

from scripts.prospects import match_key


ACTION_TAG = "{http://www.tpc.org/tpc-di}Action"
CUSTOMER_FIELDS = (
    "TaxID", "LastName", "FirstName", "MiddleInitial", "Gender", "Tier", "DOB",
    "AddressLine1", "AddressLine2", "PostalCode", "City", "StateProv", "Country",
    "Phone1", "Phone2", "Phone3", "Email1", "Email2", "NationalTaxRateDesc",
    "NationalTaxRate", "LocalTaxRateDesc", "LocalTaxRate", "AgencyID",
    "CreditRating", "NetWorth", "MarketingNameplate",
)
CHILD_FIELDS = {
    "Name": {"C_L_NAME": "LastName", "C_F_NAME": "FirstName", "C_M_NAME": "MiddleInitial"},
    "Address": {"C_ADLINE1": "AddressLine1", "C_ADLINE2": "AddressLine2",
                "C_ZIPCODE": "PostalCode", "C_CITY": "City",
                "C_STATE_PROV": "StateProv", "C_CTRY": "Country"},
    "ContactInfo": {"C_PRIM_EMAIL": "Email1", "C_ALT_EMAIL": "Email2"},
}
REQUIRED_CUSTOMER = ("TaxID", "LastName", "FirstName", "DOB", "AddressLine1",
                     "PostalCode", "City", "StateProv")
ACTION_TYPES = frozenset(("NEW", "ADDACCT", "UPDACCT", "UPDCUST", "CLOSEACCT", "INACT"))


def _identifier(value, label):
    if value is None or not re.fullmatch(r"[0-9]{1,11}", value):
        raise ValueError(f"invalid {label}: {value!r}")
    return int(value)


def _snapshot(histories, key, day, state):
    entries = histories[key]
    if entries and entries[-1][0] == day:
        entries[-1] = (day, state.copy())
    else:
        entries.append((day, state.copy()))


def _element_value(element):
    return element.text if element.text else None


def _phone(element):
    parts = {}
    for field in ("C_CTRY_CODE", "C_AREA_CODE", "C_LOCAL", "C_EXT"):
        child = element.find(field)
        parts[field] = _element_value(child) if child is not None else None
    country, area, local, extension = (parts[name] for name in
                                       ("C_CTRY_CODE", "C_AREA_CODE", "C_LOCAL", "C_EXT"))
    if not local:
        return None
    if area and country:
        value = f"+{country} ({area}) {local}"
    elif area:
        value = f"({area}) {local}"
    else:
        value = local
    return value + extension if extension else value


def _apply_customer_fields(state, customer, taxes):
    for source, target in (("C_TAX_ID", "TaxID"), ("C_GNDR", "Gender"),
                           ("C_TIER", "Tier"), ("C_DOB", "DOB")):
        if source not in customer.attrib:
            continue
        value = customer.attrib[source] or None
        if target == "Gender":
            value = (value.upper() if value.upper() in ("M", "F") else "U") if value is not None else None
        elif target == "Tier" and value is not None:
            if not re.fullmatch(r"[0-9]", value):
                raise ValueError(f"invalid C_TIER: {value!r}")
            value = int(value)
        elif target == "DOB" and value is not None:
            value = date.fromisoformat(value)
        state[target] = value
    for parent_name, fields in CHILD_FIELDS.items():
        parent = customer.find(parent_name)
        if parent is None:
            continue
        for source, target in fields.items():
            element = parent.find(source)
            if element is not None:
                state[target] = _element_value(element)
    contact = customer.find("ContactInfo")
    if contact is not None:
        for number in (1, 2, 3):
            phone = contact.find(f"C_PHONE_{number}")
            if phone is not None:
                state[f"Phone{number}"] = _phone(phone)
    tax_info = customer.find("TaxInfo")
    if tax_info is not None:
        for source, prefix in (("C_NAT_TX_ID", "National"), ("C_LCL_TX_ID", "Local")):
            element = tax_info.find(source)
            if element is not None:
                identifier = _element_value(element)
                if identifier is not None and identifier not in taxes:
                    raise ValueError(f"unknown tax rate: {identifier!r}")
                description, rate = taxes[identifier] if identifier is not None else (None, None)
                state[prefix + "TaxRateDesc"] = description
                state[prefix + "TaxRate"] = rate


def _hundred_year_cutoff(batch_date):
    try:
        return batch_date.replace(year=batch_date.year - 100)
    except ValueError:
        return batch_date.replace(year=batch_date.year - 100, day=28)


def build_histories(path, brokers, taxes, prospects, batch_date):
    """Return daily histories, customer alerts, action counts and prospect matches."""
    path = Path(path)
    prospect_index = {}
    for prospect in prospects:
        key = match_key(prospect)
        if key in prospect_index:
            raise ValueError(f"ambiguous prospect match key: {key!r}")
        prospect_index[key] = prospect
    customer_states, account_states = {}, {}
    customer_histories, account_histories = defaultdict(list), defaultdict(list)
    customer_accounts = defaultdict(set)
    alerts, counts = [], Counter()
    previous_timestamp = None
    action_number = 0
    cutoff = _hundred_year_cutoff(batch_date)
    try:
        for _, action in ElementTree.iterparse(path, events=("end",)):
            if action.tag != ACTION_TAG:
                continue
            action_number += 1
            try:
                kind = action.get("ActionType")
                if kind not in ACTION_TYPES:
                    raise ValueError(f"unknown action type: {kind!r}")
                timestamp_text = action.get("ActionTS", "")
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}", timestamp_text):
                    raise ValueError(f"invalid ActionTS: {timestamp_text!r}")
                timestamp = datetime.fromisoformat(timestamp_text)
                if previous_timestamp is not None and timestamp < previous_timestamp:
                    raise ValueError("customer actions are out of timestamp order")
                previous_timestamp = timestamp
                day = timestamp.date()
                customer = action.find("Customer")
                if customer is None:
                    raise ValueError("action has no Customer element")
                customer_id = _identifier(customer.get("C_ID"), "C_ID")
                counts[kind] += 1
                if kind == "NEW":
                    if customer_id in customer_states:
                        raise ValueError(f"duplicate customer: {customer_id}")
                    state = {field: None for field in CUSTOMER_FIELDS}
                    state.update(CustomerID=customer_id, Status="ACTIVE")
                else:
                    if customer_id not in customer_states:
                        raise ValueError(f"unknown customer: {customer_id}")
                    state = customer_states[customer_id].copy()
                if kind in ("NEW", "UPDCUST", "INACT"):
                    if kind != "INACT":
                        _apply_customer_fields(state, customer, taxes)
                    else:
                        state["Status"] = "INACTIVE"
                    missing = [field for field in REQUIRED_CUSTOMER if state[field] is None]
                    if missing:
                        raise ValueError(f"customer {customer_id} missing required fields: {missing}")
                    customer_states[customer_id] = state
                    _snapshot(customer_histories, customer_id, day, state)
                    if state["Tier"] not in (1, 2, 3):
                        tier = "" if state["Tier"] is None else str(state["Tier"])
                        alerts.append(("Invalid customer tier", f"C_ID = {customer_id}, C_TIER = {tier}"))
                    if state["DOB"] < cutoff or state["DOB"] > batch_date:
                        alerts.append(("DOB out of range", f"C_ID = {customer_id}, C_DOB = {state['DOB'].isoformat()}"))
                    if kind in ("UPDCUST", "INACT"):
                        for account_id in sorted(customer_accounts[customer_id]):
                            account = account_states[account_id].copy()
                            if kind == "INACT":
                                account["Status"] = "INACTIVE"
                            account_states[account_id] = account
                            _snapshot(account_histories, account_id, day, account)
                account_elements = customer.findall("Account")
                if kind in ("NEW", "ADDACCT", "UPDACCT", "CLOSEACCT") and not account_elements:
                    raise ValueError(f"{kind} action has no accounts")
                for element in account_elements:
                    counts["ACCOUNT_" + kind] += 1
                    account_id = _identifier(element.get("CA_ID"), "CA_ID")
                    if kind in ("NEW", "ADDACCT"):
                        if account_id in account_states:
                            raise ValueError(f"duplicate account: {account_id}")
                        account = {"AccountID": account_id, "CustomerID": customer_id,
                                   "Status": "ACTIVE", "AccountDesc": None,
                                   "TaxStatus": None, "SK_BrokerID": None}
                        customer_accounts[customer_id].add(account_id)
                    elif kind in ("UPDACCT", "CLOSEACCT"):
                        if account_id not in account_states or account_states[account_id]["CustomerID"] != customer_id:
                            raise ValueError(f"unknown account {account_id} for customer {customer_id}")
                        account = account_states[account_id].copy()
                    else:
                        raise ValueError(f"unexpected Account for {kind}")
                    if kind == "CLOSEACCT":
                        account["Status"] = "INACTIVE"
                    else:
                        if "CA_TAX_ST" in element.attrib:
                            value = element.attrib["CA_TAX_ST"]
                            if value and value not in ("0", "1", "2"):
                                raise ValueError(f"invalid CA_TAX_ST: {value!r}")
                            account["TaxStatus"] = int(value) if value else None
                        description = element.find("CA_NAME")
                        if description is not None:
                            account["AccountDesc"] = _element_value(description)
                        broker = element.find("CA_B_ID")
                        if broker is not None:
                            broker_id = _identifier(_element_value(broker), "CA_B_ID")
                            if broker_id not in brokers:
                                raise ValueError(f"unknown broker: {broker_id}")
                            account["SK_BrokerID"] = brokers[broker_id]
                    if account["SK_BrokerID"] is None:
                        raise ValueError(f"account {account_id} has no broker")
                    account_states[account_id] = account
                    _snapshot(account_histories, account_id, day, account)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path}: action {action_number} ({action.get('ActionType')}): {exc}") from exc
            action.clear()
    except (OSError, UnicodeError, ElementTree.ParseError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not customer_states:
        raise ValueError(f"{path}: no customer actions found")
    customer_matches = {}
    for customer_id, entries in customer_histories.items():
        state = entries[-1][1]
        prospect = prospect_index.get(match_key(state))
        if prospect is not None:
            for field in ("AgencyID", "CreditRating", "NetWorth", "MarketingNameplate"):
                state[field] = prospect[field]
            customer_matches[customer_id] = prospect["AgencyID"]
    return customer_histories, account_histories, alerts, counts, customer_matches
