"""Run academic TPC-DI-style measurements and retain their evidence."""

import csv
import hashlib
import json
import math
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from scripts.generate_data import ROOT, select_scale_factors
from scripts.load_data import load_scale
from scripts.mysql_runner import execute_sql


RESULTS = ROOT / "results"
RUN_NAME = re.compile(r"run_[0-9a-f]{32}")


def source_counts(report):
    counts = {}
    for batch, count in re.findall(
        r"^.*TotalRecords for Batch([123]):\s*([0-9]+)\s*$",
        report, re.MULTILINE,
    ):
        if int(batch) in counts:
            raise ValueError(f"duplicate DIGen total for Batch{batch}")
        counts[int(batch)] = int(count)
    if set(counts) != {1, 2, 3} or any(value <= 0 for value in counts.values()):
        raise ValueError("DIGen report must contain three positive batch totals")
    return counts


def metrics(pcr_text, counts):
    timestamps = {}
    for line in pcr_text.splitlines():
        fields = line.split("\t")
        if len(fields) != 2 or not fields[0].isdigit():
            raise ValueError(f"invalid PCR record: {line!r}")
        batch = int(fields[0])
        if batch in timestamps or batch not in range(4):
            raise ValueError(f"unexpected or duplicate PCR batch: {batch}")
        timestamps[batch] = datetime.fromisoformat(fields[1])
    if set(timestamps) != {0, 1, 2, 3}:
        raise ValueError("expected exactly one PCR for each phase 0-3")
    elapsed = [(timestamps[i] - timestamps[i - 1]).total_seconds() for i in range(1, 4)]
    if any(value <= 0 for value in elapsed):
        raise ValueError("PCR timestamps must be strictly increasing")
    throughputs = [
        counts[1] / elapsed[0],
        counts[2] / max(elapsed[1], 1800),
        counts[3] / max(elapsed[2], 1800),
    ]
    return {
        "pcr_timestamps": {str(batch): value.isoformat() for batch, value in timestamps.items()},
        "elapsed_seconds": elapsed,
        "throughput_rows_per_second": throughputs,
        "derived_rps": math.trunc(math.sqrt(throughputs[0] * min(throughputs[1:]))),
        "incremental_over_3600_seconds": any(value > 3600 for value in elapsed[1:]),
    }


def write_json(path, record):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def version(command):
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def write_summary(directory, records):
    fields = ("sf", "status", "database", "phase", "audit", "derived_rps", "error")
    with (directory / "summary.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for record in records:
            row = {field: record.get(field, "") for field in fields}
            row["derived_rps"] = record.get("metrics", {}).get("derived_rps", "")
            writer.writerow(row)
    completed = [record for record in records if "metrics" in record]
    if completed:
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib import pyplot

        figure, axis = pyplot.subplots()
        axis.bar([f"SF{record['sf']}" for record in completed],
                 [record["metrics"]["derived_rps"] for record in completed])
        axis.set_ylabel("Derived rows / second (unofficial)")
        axis.set_title("TPC-DI-style measurement; audit unavailable")
        figure.tight_layout()
        figure.savefig(directory / "derived_rps.png")
        pyplot.close(figure)


def run(scales):
    import matplotlib  # Fail before running any load if plotting is unavailable.

    if RESULTS.is_symlink() or (
        RESULTS.exists() and getattr(RESULTS, "is_junction", lambda: False)()
    ):
        raise ValueError(f"results root must not be a symlink: {RESULTS}")
    RESULTS.mkdir(exist_ok=True)
    metadata = {
        "kind": "tpcdi-academic-results-v1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "docker": version(["docker", "--version"]),
        "compose": version(["docker", "compose", "version"]),
        "mysql_configuration": execute_sql(
            "SELECT VERSION(),@@sql_mode,@@time_zone,@@global.local_infile,"
            "@@global.innodb_flush_log_at_trx_commit,@@global.sync_binlog;"
        ).strip(),
        "matplotlib": matplotlib.__version__,
        "official_result": False,
        "audit": "unavailable",
        "limitations": [
            "Audit inputs are loaded before the automated audit phase.",
            "Official audit and qualification have not been performed.",
        ],
    }
    directory = RESULTS / f"run_{uuid4().hex}"
    directory.mkdir()
    write_json(directory / "manifest.json", metadata)
    records = []
    for sf in scales:
        record = {"sf": sf, "status": "in_progress", "phase": "preflight",
                  "audit": "unavailable", "database": ""}
        records.append(record)
        result_path = directory / f"sf{sf}.json"

        def progress(**updates):
            record.update(updates)
            write_json(result_path, record)

        progress()
        try:
            report_path = ROOT / "data" / "tpcdi" / f"sf{sf}" / "digen_report.txt"
            report_bytes = report_path.read_bytes()
            counts = source_counts(report_bytes.decode("utf-8"))
            progress(source_counts=counts, digen_report_sha256=hashlib.sha256(report_bytes).hexdigest(),
                     digen_report=report_bytes.decode("utf-8"))
            load_scale(sf, progress)
            measured = metrics(record["pcr"], counts)
            measured["visibility_over_300_seconds"] = record["visibility_max_gap_seconds"] > 300
            progress(metrics=measured, status="completed")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            progress(status="failed", error=str(exc))
            print(f"SF{sf}: benchmark failed: {exc}", file=sys.stderr)
        write_summary(directory, records)
    print(f"Results: {directory}", flush=True)
    return directory, records


def main(argv=None):
    try:
        _, records = run(select_scale_factors(argv))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, ImportError) as exc:
        print(f"Benchmark setup failed: {exc}", file=sys.stderr)
        return 1
    return int(any(record["status"] != "completed" for record in records))


if __name__ == "__main__":
    raise SystemExit(main())
