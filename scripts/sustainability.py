"""Sustainability and resource-efficiency telemetry for TPC-DI benchmark runs.

Separates DIRECTLY MEASURED indicators from ESTIMATED energy/carbon figures:
  Measured:
    - Python process tree + mysqld CPU time (user + system seconds via psutil)
    - Integrated memory occupancy (GiB-seconds of Python + mysqld RSS)
    - MySQL InnoDB storage I/O deltas via SHOW GLOBAL STATUS:
        Innodb_data_written, Innodb_data_read, Innodb_os_log_written,
        Innodb_pages_written, Innodb_pages_read, Created_tmp_disk_tables,
        Created_tmp_tables, Bytes_sent, Bytes_received
    - Host battery/thermal context via ioreg/pmset (auxiliary only; coarse interval)
  Estimated (explicitly labeled, parameterized assumptions):
    - Total energy (kJ / Wh) = (wall_s / 3600) * idle_base_watts
                             + (total_cpu_s / 3600) * cpu_active_watts
    - Estimated CO2e (g) = est_energy_kwh * grid_carbon_intensity_gco2_per_kwh
"""

from __future__ import annotations

import platform
import re
import subprocess
from dataclasses import dataclass
from typing import Any

from scripts.benchmark_env import MySQLConfig, connect_mysql


STATUS_COUNTERS = (
    "Innodb_data_written",
    "Innodb_data_read",
    "Innodb_os_log_written",
    "Innodb_pages_written",
    "Innodb_pages_read",
    "Created_tmp_disk_tables",
    "Created_tmp_tables",
    "Bytes_sent",
    "Bytes_received",
)

# Default transparent estimation constants (configurable via CLI flags).
# idle_base_watts=5.0 matches observed MacBook idle SystemLoad (~5.09 W) via AppleSmartBattery.
# cpu_active_watts=15.0 is an illustrative active-core marginal draw for Apple M-series.
# carbon_intensity=140.0 gCO2e/kWh is an illustrative Belgium grid average factor.
DEFAULT_IDLE_WATTS = 5.0
DEFAULT_CPU_ACTIVE_WATTS = 15.0
DEFAULT_CARBON_GCO2_PER_KWH = 140.0


@dataclass(frozen=True)
class SustainabilityParams:
    idle_watts: float = DEFAULT_IDLE_WATTS
    cpu_active_watts: float = DEFAULT_CPU_ACTIVE_WATTS
    carbon_gco2_per_kwh: float = DEFAULT_CARBON_GCO2_PER_KWH


def snapshot_mysql_status(config: MySQLConfig) -> dict[str, int]:
    """Read cumulative InnoDB/server I/O counters for before/after diffing."""
    placeholders = ", ".join(["%s"] * len(STATUS_COUNTERS))
    conn = connect_mysql(config, retries=10, delay=1.0)
    try:
        cur = conn.cursor()
        cur.execute(
            f"SHOW GLOBAL STATUS WHERE Variable_name IN ({placeholders})",
            STATUS_COUNTERS,
        )
        data = {name: int(val) for name, val in cur.fetchall()}
        cur.close()
        return data
    finally:
        conn.close()


def diff_mysql_status(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {name: max(0, after.get(name, 0) - before.get(name, 0)) for name in STATUS_COUNTERS}


def snapshot_host_power() -> dict[str, Any]:
    """Capture auxiliary macOS battery/AC telemetry via ioreg (no sudo required)."""
    if platform.system() != "Darwin":
        return {"available": False}
    try:
        out = subprocess.run(
            ["ioreg", "-rw0", "-c", "AppleSmartBattery"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if out.returncode != 0:
            return {"available": False}
        text = out.stdout
        ext = re.search(r'"ExternalConnected"\s*=\s*(Yes|No)', text)
        soc = re.search(r'"StateOfCharge"\s*=\s*(\d+)', text)
        sys_load = re.search(r'"SystemLoad"\s*=\s*(\d+)', text)
        return {
            "available": True,
            "external_power_connected": (ext.group(1) == "Yes") if ext else None,
            "battery_soc_pct": int(soc.group(1)) if soc else None,
            "system_load_mw_sample": int(sys_load.group(1)) if sys_load else None,
        }
    except Exception:
        return {"available": False}


def compute_sustainability_metrics(
    *,
    wall_seconds: float,
    total_rows: int,
    python_cpu_seconds: float,
    mysqld_cpu_seconds: float,
    ram_gib_seconds: float,
    mysql_io_delta: dict[str, int],
    params: SustainabilityParams = SustainabilityParams(),
    power_before: dict[str, Any] | None = None,
    power_after: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Combine measured compute/storage metrics with transparently modeled energy/CO2e."""
    total_cpu_s = max(0.0, python_cpu_seconds) + max(0.0, mysqld_cpu_seconds)
    bytes_written = mysql_io_delta.get("Innodb_data_written", 0)
    bytes_read = mysql_io_delta.get("Innodb_data_read", 0)
    redo_written = mysql_io_delta.get("Innodb_os_log_written", 0)

    # Energy model (strictly labeled as estimated).
    idle_wh = (max(0.0, wall_seconds) / 3600.0) * params.idle_watts
    cpu_wh = (total_cpu_s / 3600.0) * params.cpu_active_watts
    est_wh = idle_wh + cpu_wh
    est_kj = est_wh * 3.6
    est_co2e_g = (est_wh / 1000.0) * params.carbon_gco2_per_kwh

    return {
        # Measured compute & memory-time metrics
        "python_cpu_seconds": round(python_cpu_seconds, 4),
        "mysqld_cpu_seconds": round(mysqld_cpu_seconds, 4),
        "total_cpu_seconds": round(total_cpu_s, 4),
        "ram_gib_seconds": round(ram_gib_seconds, 4),
        "rows_per_cpu_second": round(total_rows / total_cpu_s, 2) if total_cpu_s > 0 else "",
        # Measured InnoDB SSD/network I/O metrics
        "ssd_mb_written": round(bytes_written / (1024**2), 2),
        "ssd_mb_read": round(bytes_read / (1024**2), 2),
        "redo_mb_written": round(redo_written / (1024**2), 2),
        "ssd_write_bytes_per_row": round(bytes_written / total_rows, 2) if total_rows > 0 else "",
        "tmp_disk_tables": mysql_io_delta.get("Created_tmp_disk_tables", 0),
        "tmp_tables": mysql_io_delta.get("Created_tmp_tables", 0),
        "mysql_bytes_sent_mb": round(mysql_io_delta.get("Bytes_sent", 0) / (1024**2), 2),
        "mysql_bytes_received_mb": round(mysql_io_delta.get("Bytes_received", 0) / (1024**2), 2),
        # Estimated energy & carbon footprint (parameterized model, NOT hardware watt-meter)
        "est_energy_wh": round(est_wh, 6),
        "est_energy_kj": round(est_kj, 4),
        "est_co2e_g": round(est_co2e_g, 6),
        "rows_per_est_joule": round(total_rows / (est_kj * 1000.0), 2) if est_kj > 0 else "",
        "model_assumptions": {
            "idle_watts": params.idle_watts,
            "cpu_active_watts": params.cpu_active_watts,
            "carbon_gco2_per_kwh": params.carbon_gco2_per_kwh,
            "note": "Estimated energy/CO2e from measured CPU+wall times; not a hardware power meter.",
        },
        "host_power_before": power_before or {"available": False},
        "host_power_after": power_after or {"available": False},
    }
