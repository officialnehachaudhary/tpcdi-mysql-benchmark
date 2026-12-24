"""Generate selected source data, then benchmark each selected scale once."""

import subprocess
import sys

from scripts.generate_data import generate_or_reuse, select_scale_factors
from scripts.run_benchmark import run


def main(argv=None):
    scales = select_scale_factors(argv)
    failures = []
    for sf in scales:
        try:
            generate_or_reuse(sf)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            failures.append(sf)
            print(f"SF{sf}: generation failed: {exc}", file=sys.stderr)
    try:
        _, records = run(scales)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, ImportError) as exc:
        print(f"Benchmark setup failed: {exc}", file=sys.stderr)
        return 1
    return int(bool(failures) or any(record["status"] != "completed" for record in records))


if __name__ == "__main__":
    raise SystemExit(main())
