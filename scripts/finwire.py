"""Shared ordered FINWIRE file and record handling."""

import re
from datetime import datetime
from pathlib import Path


FINWIRE_NAME = re.compile(r"FINWIRE[0-9]{4}Q[1-4]")


def finwire_files(directory):
    directory = Path(directory)
    paths = sorted(path for path in directory.iterdir() if FINWIRE_NAME.fullmatch(path.name))
    if not paths:
        raise ValueError(f"{directory}: no FINWIRE files found")
    return paths


def finwire_records(paths):
    for path in paths:
        previous = None
        try:
            with path.open(encoding="utf-8", newline="") as stream:
                for line_number, line in enumerate(stream, 1):
                    try:
                        line = line.rstrip("\r\n")
                        if len(line) < 18 or line[15:18] not in ("CMP", "SEC", "FIN"):
                            raise ValueError("invalid FINWIRE record type")
                        stamp = datetime.strptime(line[:15], "%Y%m%d-%H%M%S")
                        if previous is not None and stamp < previous:
                            raise ValueError("posting timestamps are out of order")
                        previous = stamp
                    except ValueError as exc:
                        raise ValueError(f"line {line_number}: {exc}") from exc
                    yield path, line_number, stamp, line[15:18], line
        except (OSError, UnicodeError, ValueError) as exc:
            raise ValueError(f"{path}: {exc}") from exc


def fixed_fields(line, widths):
    values = []
    offset = 18
    for width in widths:
        values.append(line[offset:offset + width].rstrip(" "))
        offset += width
    return values


def parse_fixed_date(value):
    if not re.fullmatch(r"[0-9]{8}", value):
        raise ValueError(f"invalid FINWIRE date: {value!r}")
    return datetime.strptime(value, "%Y%m%d").date()


