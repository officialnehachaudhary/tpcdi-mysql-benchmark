"""Preview or remove managed benchmark result files, never warehouse data."""

import argparse
import json
import os
import stat
import sys

from scripts.generate_data import SCALE_FACTORS
from scripts.run_benchmark import RESULTS, RUN_NAME, write_summary


def is_link(path):
    info = path.lstat()
    return path.is_symlink() or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def plan(scales):
    if not RESULTS.exists() and not RESULTS.is_symlink():
        return []
    if is_link(RESULTS) or not RESULTS.is_dir():
        raise ValueError(f"unsafe results root: {RESULTS}")
    actions = []
    for directory in sorted(RESULTS.iterdir()):
        if not RUN_NAME.fullmatch(directory.name):
            continue
        if is_link(directory) or not directory.is_dir():
            raise ValueError(f"unsafe run directory: {directory}")
        files = list(directory.iterdir())
        for path in files:
            if is_link(path) or not path.is_file():
                raise ValueError(f"unsafe result entry: {path}")
        manifest = directory / "manifest.json"
        if not manifest.is_file():
            raise ValueError(f"missing result manifest: {manifest}")
        if json.loads(manifest.read_text(encoding="utf-8")).get("kind") != "tpcdi-academic-results-v1":
            raise ValueError(f"unrecognized result manifest: {manifest}")
        allowed = {"manifest.json", "summary.csv", "derived_rps.png", "phase_elapsed.png"}
        allowed.update(f"sf{sf}.json" for sf in SCALE_FACTORS)
        unknown = [path for path in files if path.name not in allowed]
        if unknown:
            raise ValueError(f"unrecognized files in {directory}: {unknown}")
        selected = [directory / f"sf{sf}.json" for sf in scales if (directory / f"sf{sf}.json").is_file()]
        if not selected:
            continue
        remaining = [path for path in files if path.name.startswith("sf") and path not in selected]
        actions.append((directory, selected, remaining))
    return actions


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--sf", type=int, nargs="+", choices=SCALE_FACTORS)
    group.add_argument("--all", action="store_true")
    parser.add_argument("--yes", action="store_true", help="confirm the previewed deletion")
    args = parser.parse_args(argv)
    scales = SCALE_FACTORS if args.all else tuple(dict.fromkeys(args.sf or [3]))
    try:
        actions = plan(scales)
        for directory, selected, remaining in actions:
            if remaining:
                for path in selected:
                    print(f"Delete: {path}")
                print(f"Regenerate summary and chart in: {directory}")
            else:
                for path in sorted(directory.iterdir()):
                    print(f"Delete: {path}")
                print(f"Remove empty directory: {directory}")
        if not args.yes:
            print("Preview only; pass --yes to confirm.")
            return 0
        for directory, selected, remaining in actions:
            for path in selected:
                path.unlink()
            if remaining:
                records = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(remaining)]
                for name in ("derived_rps.png", "phase_elapsed.png"):
                    chart = directory / name
                    if chart.exists():
                        chart.unlink()
                write_summary(directory, records)
            else:
                for name in ("manifest.json", "summary.csv", "derived_rps.png", "phase_elapsed.png"):
                    path = directory / name
                    if path.exists():
                        path.unlink()
                os.rmdir(directory)
    except (OSError, ValueError, json.JSONDecodeError, ImportError) as exc:
        print(f"Result cleanup failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
