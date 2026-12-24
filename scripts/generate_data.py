"""Generate or structurally validate TPC-DI data for selected scale factors."""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4


ROOT = Path(__file__).resolve().parent.parent
SCALE_FACTORS = (3, 6, 12, 24)
HISTORICAL = (
    "CashTransaction.txt",
    "CustomerMgmt.xml",
    "DailyMarket.txt",
    "Date.txt",
    "HR.csv",
    "HoldingHistory.txt",
    "Industry.txt",
    "Prospect.csv",
    "StatusType.txt",
    "TaxRate.txt",
    "Time.txt",
    "Trade.txt",
    "TradeHistory.txt",
    "TradeType.txt",
    "WatchHistory.txt",
)
INCREMENTAL = (
    "Account.txt",
    "CashTransaction.txt",
    "Customer.txt",
    "DailyMarket.txt",
    "HoldingHistory.txt",
    "Prospect.csv",
    "Trade.txt",
    "WatchHistory.txt",
)
FINWIRE_PATTERN = re.compile(r"FINWIRE[0-9]{4}Q[1-4]")


def select_scale_factors(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--sf", type=int, nargs="+", choices=SCALE_FACTORS,
        help="one or more supported scale factors (default: 3)",
    )
    group.add_argument("--all", action="store_true", help="select all supported scale factors")
    args = parser.parse_args(argv)
    if args.all:
        return list(SCALE_FACTORS)
    return list(dict.fromkeys(args.sf or [3]))


def validate_dataset(directory, sf, ignore_generation_marker=False):
    """Raise ValueError when a dataset fails structural preflight."""
    problems = []
    marker = directory.parent / f".sf{sf}_generation_incomplete"
    if marker.exists() and not ignore_generation_marker:
        problems.append(f"generation failure marker exists: {marker}")
    report_path = directory / "digen_report.txt"
    if not report_path.is_file():
        problems.append("missing digen_report.txt")
    else:
        try:
            report = report_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ValueError(f"cannot read {report_path}: {exc}") from exc
        scale = re.search(r"^Scale Factor:\s*([0-9]+)\s*$", report, re.MULTILINE)
        version = re.search(r"^DIGen Version:\s*(\S+)\s*$", report, re.MULTILINE)
        if not scale or int(scale.group(1)) != sf:
            problems.append(f"report does not identify scale factor {sf}")
        if not version or version.group(1) != "1.1.0":
            problems.append("report does not identify DIGen version 1.1.0")
        for batch in range(1, 4):
            if not re.search(
                rf"^.*TotalRecords for Batch{batch}:\s*[0-9]+\s*$",
                report, re.MULTILINE,
            ):
                problems.append(f"report lacks Batch{batch} row count")

    def require(path):
        if not path.is_file():
            problems.append(f"missing {path.relative_to(directory)}")

    for name in ("Generator_audit.csv", "Batch1_audit.csv", "Batch2_audit.csv", "Batch3_audit.csv"):
        require(directory / name)
    for batch in range(1, 4):
        batch_dir = directory / f"Batch{batch}"
        require(batch_dir / "BatchDate.txt")
        for name in HISTORICAL if batch == 1 else INCREMENTAL:
            source = batch_dir / name
            require(source)
            require(source.with_name(source.stem + "_audit.csv"))

    historical_dir = directory / "Batch1"
    finwire = sorted(
        path for path in historical_dir.glob("FINWIRE*")
        if path.is_file() and FINWIRE_PATTERN.fullmatch(path.name)
    )
    if not finwire:
        problems.append("no Batch1 FINWIRE files")
    for source in finwire:
        require(source.with_name(source.name + "_audit.csv"))
    for audit in historical_dir.glob("FINWIRE*_audit.csv"):
        source_name = audit.name.removesuffix("_audit.csv")
        if not FINWIRE_PATTERN.fullmatch(source_name) or not (historical_dir / source_name).is_file():
            problems.append(f"orphaned FINWIRE audit file: {audit.name}")

    if problems:
        raise ValueError(f"SF{sf} dataset at {directory} failed preflight:\n  " + "\n  ".join(problems))


def generate_or_reuse(sf):
    directory = ROOT / "data" / "tpcdi" / f"sf{sf}"
    if directory.exists():
        validate_dataset(directory, sf)
        print(f"SF{sf}: existing data passed structural preflight: {directory}", flush=True)
        return
    mode = os.environ.get("TPCDI_GENERATOR_MODE", "docker").lower()
    if mode == "native":
        jvm_opts = "-Xmx8g" if sf >= 24 else "-Xmx4g"
        print(f"SF{sf}: generating data natively via scripts/generate_tpcdi_data.sh ({jvm_opts})", flush=True)
        command = ["bash", str(ROOT / "scripts" / "generate_tpcdi_data.sh"), str(sf), jvm_opts]
    else:
        print(f"SF{sf}: generating data using Docker Compose", flush=True)
        container = f"tpcdi_digen_sf{sf}_{uuid4().hex}"
        command = ["docker", "compose", "--profile", "tools", "run", "--rm",
                   "--name", container, "digen", str(sf)]
    directory.parent.mkdir(parents=True, exist_ok=True)
    marker = directory.parent / f".sf{sf}_generation_incomplete"
    with marker.open("x", encoding="utf-8") as stream:
        stream.write("Generation did not complete successfully; retain data for inspection.\n")
    failed_thread = False
    with subprocess.Popen(
        command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
    ) as process:
        for line in process.stdout:
            print(line, end="", flush=True)
            if "Exception in thread" in line and not failed_thread:
                failed_thread = True
                if mode == "native":
                    process.terminate()
                else:
                    stopped = subprocess.run(
                        ["docker", "stop", container], cwd=ROOT, capture_output=True, text=True,
                    )
                    if stopped.returncode:
                        raise RuntimeError(
                            f"SF{sf}: DIGen thread failed and container stop failed: "
                            f"{stopped.stderr.strip()}"
                        )
        returncode = process.wait()
    if failed_thread:
        raise RuntimeError(f"SF{sf}: DIGen reported an uncaught thread exception; data retained at {directory}")
    if returncode:
        raise subprocess.CalledProcessError(returncode, command)
    validate_dataset(directory, sf, ignore_generation_marker=True)
    marker.unlink()
    print(f"SF{sf}: generated data passed structural preflight: {directory}", flush=True)


def main(argv=None):
    scale_factors = select_scale_factors(argv)
    failed = False
    for sf in scale_factors:
        try:
            generate_or_reuse(sf)
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
            failed = True
            print(f"SF{sf}: data generation failed: {exc}", file=sys.stderr)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
