"""Strict parsing helpers for generated source values."""

import re
from datetime import datetime
from decimal import Decimal


def parse_number(value, precision, scale):
    value = value.strip()
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError(f"invalid source number: {value!r}")
    number = Decimal(value)
    if abs(number) >= 10 ** (precision - scale) or number.scaleb(scale) != number.scaleb(scale).to_integral_value():
        raise ValueError(f"number cannot be represented as DECIMAL({precision},{scale}): {value!r}")
    return number


def parse_timestamp(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", value):
        raise ValueError(f"invalid event timestamp: {value!r}")
    return datetime.fromisoformat(value)
