"""Run academic TPC-DI-style measurements and retain their evidence."""

import csv
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import re
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from scripts.generate_data import ROOT, select_scale_factors, validate_dataset
from scripts.load_data import load_scale
from scripts.mysql_runner import execute_sql


RESULTS = ROOT / "results"
RUN_NAME = re.compile(r"run_[0-9a-f]{32}")


def fingerprint_file(path):
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise RuntimeError(f"file changed while hashing: {path}")
    return {"size_bytes": after.st_size, "sha256": digest.hexdigest()}


def input_inventory(directory):
    inventory = {}
    if directory.is_symlink() or (
        getattr(os.lstat(directory), "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    ):
        raise ValueError(f"source dataset must not be a link: {directory}")
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or (
            getattr(os.lstat(path), "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise ValueError(f"source data must not contain symbolic links: {path}")
        if not path.is_file():
            continue
        inventory[str(path.relative_to(directory))] = fingerprint_file(path)
    return inventory


def implementation_inventory():
    files = sorted((ROOT / "scripts").glob("*.py")) + sorted((ROOT / "sql").glob("*.sql"))
    files.extend(sorted((ROOT / "scripts").glob("*.sh")))
    files.extend(ROOT / name for name in ("compose.yaml", "requirements.txt"))
    generator = ROOT / "tools" / "DIGen" / "DIGen.jar"
    if generator.is_file():
        files.append(generator)
    return {str(path.relative_to(ROOT)): fingerprint_file(path) for path in files}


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
    fields = (
        "sf", "status", "database", "phase", "audit",
        "historical_rows", "incremental_1_rows", "incremental_2_rows",
        "historical_seconds", "incremental_1_seconds", "incremental_2_seconds",
        "historical_rps", "incremental_1_rps", "incremental_2_rps",
        "derived_rps", "incremental_over_3600_seconds",
        "visibility_max_gap_seconds", "visibility_over_300_seconds", "error",
    )
    with (directory / "summary.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for record in records:
            row = {field: record.get(field, "") for field in fields}
            measured = record.get("metrics", {})
            counts = record.get("source_counts", {})
            for index, name in enumerate(("historical", "incremental_1", "incremental_2")):
                row[f"{name}_rows"] = counts.get(index + 1, counts.get(str(index + 1), ""))
                for values, suffix in (("elapsed_seconds", "seconds"),
                                       ("throughput_rows_per_second", "rps")):
                    values_list = measured.get(values, [])
                    row[f"{name}_{suffix}"] = values_list[index] if len(values_list) > index else ""
            for field in ("derived_rps", "incremental_over_3600_seconds", "visibility_over_300_seconds"):
                row[field] = measured.get(field, "")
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
        timed = [record for record in completed if len(record["metrics"].get("elapsed_seconds", [])) == 3]
        if timed:
            figure, axis = pyplot.subplots()
            width = 0.25
            for index, name in enumerate(("Historical", "Incremental 1", "Incremental 2")):
                positions = [position + index * width for position in range(len(timed))]
                axis.bar(positions, [record["metrics"]["elapsed_seconds"][index] for record in timed],
                         width, label=name)
            axis.set_xticks([position + width for position in range(len(timed))],
                            [f"SF{record['sf']}" for record in timed])
            axis.set_ylabel("Elapsed seconds")
            axis.set_title("Phase timings (unofficial)")
            axis.legend()
            figure.tight_layout()
            figure.savefig(directory / "phase_elapsed.png")
            pyplot.close(figure)


def run(scales):
    import matplotlib  # Fail before running any load if plotting is unavailable.

    if RESULTS.is_symlink() or (RESULTS.exists() and (
        getattr(os.lstat(RESULTS), "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )):
        raise ValueError(f"results root must not be a symlink: {RESULTS}")
    RESULTS.mkdir(exist_ok=True)
    container_id = version(["docker", "compose", "ps", "-q", "db"])
    if not container_id or "\n" in container_id:
        raise RuntimeError("expected one running Compose database container")
    metadata = {
        "kind": "tpcdi-academic-results-v1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(),
        "python_packages": sorted(
            f"{distribution.metadata['Name']}=={distribution.version}"
            for distribution in importlib.metadata.distributions()
        ),
        "platform": platform.platform(),
        "docker": version(["docker", "--version"]),
        "compose": version(["docker", "compose", "version"]),
        "mysql_image_id": version(["docker", "inspect", "--format", "{{.Image}}", container_id]),
        "implementation_inventory": implementation_inventory(),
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
            "The host is not isolated; concurrent workloads may affect timings.",
            "Pre-run input hashing can warm file-system caches.",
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
            dataset = ROOT / "data" / "tpcdi" / f"sf{sf}"
            validate_dataset(dataset, sf)
            report_path = dataset / "digen_report.txt"
            report_bytes = report_path.read_bytes()
            counts = source_counts(report_bytes.decode("utf-8"))
            inventory = input_inventory(dataset)
            progress(source_counts=counts, digen_report_sha256=hashlib.sha256(report_bytes).hexdigest(),
                     digen_report=report_bytes.decode("utf-8"), source_inventory=inventory)
            load_scale(sf, progress)
            progress(phase="input_verification")
            if input_inventory(dataset) != inventory:
                raise RuntimeError("source files changed during the load")
            if implementation_inventory() != metadata["implementation_inventory"]:
                raise RuntimeError("implementation files changed during the load")
            measured = metrics(record["pcr"], counts)
            measured["visibility_over_300_seconds"] = record["visibility_max_gap_seconds"] > 300
            progress(metrics=measured, phase="complete", status="completed")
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
