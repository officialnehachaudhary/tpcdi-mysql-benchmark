"""Native macOS MySQL experimental environment matching the TPC-DS benchmark setup."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mysql.connector
import psutil


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BACKUP_PATH = ROOT / "results" / ".mysql_vars_backup.json"

# Settings mirrored from TPC-DS-MySQL, with the InnoDB buffer pool lowered to
# 6 GiB (matching Group A of our TPC-DS study) so BOTH baseline SF24 pandas and
# optimized runs share identical MySQL limits with zero overspill on 24 GiB RAM.
# Order matters: lower innodb_io_capacity before innodb_io_capacity_max.
DEFAULT_BUFFER_POOL_GIB = 6
TPCDS_MYSQL_SETTINGS: list[tuple[str, int | str]] = [
    ("innodb_buffer_pool_size", DEFAULT_BUFFER_POOL_GIB * 1024**3),  # 6 GiB
    ("internal_tmp_mem_storage_engine", "MEMORY"),
    ("tmp_table_size", 536870912),  # 512 MiB
    ("max_heap_table_size", 536870912),  # 512 MiB
    ("temptable_max_ram", 536870912),  # 512 MiB
    ("join_buffer_size", 134217728),  # 128 MiB
    ("sort_buffer_size", 67108864),  # 64 MiB
    ("read_buffer_size", 8388608),  # 8 MiB
    ("read_rnd_buffer_size", 16777216),  # 16 MiB
    ("innodb_io_capacity", 4000),
    ("innodb_io_capacity_max", 8000),
    ("innodb_flush_log_at_trx_commit", 2),
    ("local_infile", 1),
]

# Restore order raises innodb_io_capacity_max before innodb_io_capacity.
RESTORE_PRIORITY = {
    "innodb_io_capacity_max": 0,
    "innodb_io_capacity": 1,
}

# GUI apps that must never be force-quit even if requested via an allowlist.
PROTECTED_APPS = {
    "Finder",
    "Terminal",
    "iTerm2",
    "Warp",
    "Antigravity",
    "Code",
    "Visual Studio Code",
    "Cursor",
    "System Settings",
    "Activity Monitor",
}

# Process names commonly associated with heavy background noise.
HEAVY_APP_KEYWORDS = (
    "Chrome",
    "Safari",
    "Firefox",
    "Arc",
    "Brave",
    "Slack",
    "Discord",
    "Teams",
    "Zoom",
    "Spotify",
    "Docker",
    "Music",
    "Mail",
    "Messages",
    "Pages",
    "Word",
    "Excel",
    "PowerPoint",
)


@dataclass(frozen=True)
class MySQLConfig:
    host: str = "localhost"
    port: int = 3306
    user: str = "root"
    password: str = ""
    brew_service: str = "mysql"

    @classmethod
    def from_env(cls) -> "MySQLConfig":
        return cls(
            host=os.environ.get("MYSQL_HOST", "localhost"),
            port=int(os.environ.get("MYSQL_PORT", "3306")),
            user=os.environ.get("MYSQL_USER", "root"),
            password=os.environ.get("MYSQL_PASSWORD", ""),
            brew_service=os.environ.get("TPCDI_MYSQL_BREW_SERVICE", "mysql"),
        )

    def connect_kwargs(self, database: str | None = None, allow_local_infile: bool = True) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "allow_local_infile": allow_local_infile,
            "charset": "utf8mb4",
            "autocommit": False,
        }
        my_cnf = Path.home() / ".my.cnf"
        if self.password:
            kwargs["password"] = self.password
        elif my_cnf.is_file():
            kwargs["option_files"] = str(my_cnf)
        else:
            kwargs["password"] = ""
        if database is not None:
            kwargs["database"] = database
        return kwargs

    def sqlalchemy_connect_args(self) -> dict[str, Any]:
        args: dict[str, Any] = {"allow_local_infile": True}
        my_cnf = Path.home() / ".my.cnf"
        if not self.password and my_cnf.is_file():
            args["option_files"] = str(my_cnf)
        return args

    def sqlalchemy_url(self, database: str) -> str:
        from urllib.parse import quote_plus

        auth = quote_plus(self.user)
        if self.password:
            auth = f"{auth}:{quote_plus(self.password)}"
        return (
            f"mysql+mysqlconnector://{auth}@{self.host}:{self.port}/{database}"
            "?allow_local_infile=true"
        )


def connect_mysql(
    config: MySQLConfig,
    database: str | None = None,
    retries: int = 45,
    delay: float = 2.0,
    allow_local_infile: bool = True,
):
    last_error: Exception | None = None
    for _ in range(retries):
        try:
            return mysql.connector.connect(
                **config.connect_kwargs(database=database, allow_local_infile=allow_local_infile)
            )
        except Exception as exc:  # pragma: no cover - transient startup failures
            last_error = exc
            time.sleep(delay)
    raise RuntimeError(
        f"Could not connect to MySQL at {config.host}:{config.port} after {retries * delay:.0f}s: {last_error}"
    )


def _format_sql_value(value: int | str) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    escaped = str(value).replace("'", "''")
    return f"'{escaped}'"


def snapshot_mysql_variables(config: MySQLConfig, names: list[str] | None = None) -> dict[str, dict[str, Any]]:
    var_names = names or [name for name, _ in TPCDS_MYSQL_SETTINGS]
    placeholders = ", ".join(["%s"] * len(var_names))
    conn = connect_mysql(config, retries=10, delay=1.0)
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            f"""
            SELECT g.VARIABLE_NAME, g.VARIABLE_VALUE, vi.VARIABLE_SOURCE
            FROM performance_schema.global_variables g
            LEFT JOIN performance_schema.variables_info vi
              ON vi.VARIABLE_NAME = g.VARIABLE_NAME
            WHERE g.VARIABLE_NAME IN ({placeholders})
            """,
            var_names,
        )
        rows = cur.fetchall()
        cur.close()
        return {
            row["VARIABLE_NAME"]: {
                "value": row["VARIABLE_VALUE"],
                "source": row["VARIABLE_SOURCE"],
            }
            for row in rows
        }
    finally:
        conn.close()


def apply_tpcds_mysql_settings(
    config: MySQLConfig,
    backup_path: Path = DEFAULT_BACKUP_PATH,
    buffer_pool_gib: float = DEFAULT_BUFFER_POOL_GIB,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Persist shared MySQL RAM/InnoDB settings; save original state for restoration."""
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    if backup_path.exists():
        original = json.loads(backup_path.read_text(encoding="utf-8"))
    else:
        original = snapshot_mysql_variables(config)
        backup_path.write_text(json.dumps(original, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    bp_bytes = int(buffer_pool_gib * (1024**3))
    settings = [
        ("innodb_buffer_pool_size", bp_bytes) if name == "innodb_buffer_pool_size" else (name, value)
        for name, value in TPCDS_MYSQL_SETTINGS
    ]

    applied: list[dict[str, Any]] = []
    conn = connect_mysql(config, retries=15, delay=1.0)
    try:
        cur = conn.cursor()
        for name, value in settings:
            stmt = f"SET PERSIST {name} = {_format_sql_value(value)}"
            try:
                cur.execute(stmt)
                applied.append({"variable": name, "target": value, "status": "applied"})
            except Exception as exc:
                applied.append({"variable": name, "target": value, "status": "skipped", "error": str(exc)})
        conn.commit()
        cur.close()
    finally:
        conn.close()
    return original, applied


def restore_mysql_settings(
    config: MySQLConfig,
    backup_path: Path = DEFAULT_BACKUP_PATH,
    restart: bool = True,
) -> list[dict[str, Any]]:
    """Restore original MySQL settings from backup_path and optionally restart."""
    if not backup_path.exists():
        return []
    original = json.loads(backup_path.read_text(encoding="utf-8"))
    results: list[dict[str, Any]] = []
    items = sorted(original.items(), key=lambda kv: (RESTORE_PRIORITY.get(kv[0], 10), kv[0]))
    conn = connect_mysql(config, retries=15, delay=1.0)
    try:
        cur = conn.cursor()
        for name, info in items:
            source = info.get("source")
            value = info.get("value")
            try:
                if source in ("COMPILED", "GLOBAL", "SERVER", "DYNAMIC"):
                    # Remove persisted override so server returns to compiled/cnf default.
                    cur.execute(f"RESET PERSIST IF EXISTS {name}")
                    if source == "DYNAMIC" and value is not None:
                        sql_val = value
                        if isinstance(sql_val, str) and sql_val.upper() in ("ON", "OFF"):
                            sql_val = 1 if sql_val.upper() == "ON" else 0
                        cur.execute(f"SET GLOBAL {name} = {_format_sql_value(sql_val)}")
                elif value is not None:
                    cur.execute(f"SET PERSIST {name} = {_format_sql_value(value)}")
                results.append({"variable": name, "status": "restored", "source": source})
            except Exception as exc:
                results.append({"variable": name, "status": "error", "error": str(exc)})
        conn.commit()
        cur.close()
    finally:
        conn.close()
    if restart:
        restart_mysql(config, require_local_infile=False)
    backup_path.unlink(missing_ok=True)
    return results


def restart_mysql(config: MySQLConfig, wait_seconds: float = 6.0, require_local_infile: bool = True) -> float:
    """Restart native Homebrew MySQL cleanly to reset InnoDB buffer pool state."""
    t0 = time.monotonic()
    brew = shutil.which("brew")
    if not brew:
        raise RuntimeError("Homebrew (`brew`) not found on PATH; cannot restart MySQL service")
    proc = subprocess.run(
        [brew, "services", "restart", config.brew_service],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        raise RuntimeError(f"brew services restart {config.brew_service} failed: {detail}")
    time.sleep(wait_seconds)
    conn = connect_mysql(config, retries=45, delay=2.0)
    try:
        cur = conn.cursor()
        cur.execute("SELECT VERSION(), @@innodb_buffer_pool_size, @@local_infile")
        row = cur.fetchone()
        cur.close()
        if require_local_infile and (not row or int(row[2]) != 1):
            raise RuntimeError(f"MySQL restarted but local_infile is not ON: {row}")
    finally:
        conn.close()
    return time.monotonic() - t0


def query_server_metadata(config: MySQLConfig) -> dict[str, Any]:
    names = [
        "version",
        "lower_case_table_names",
        "innodb_buffer_pool_size",
        "innodb_buffer_pool_instances",
        "internal_tmp_mem_storage_engine",
        "tmp_table_size",
        "max_heap_table_size",
        "temptable_max_ram",
        "join_buffer_size",
        "sort_buffer_size",
        "read_buffer_size",
        "read_rnd_buffer_size",
        "innodb_io_capacity",
        "innodb_io_capacity_max",
        "innodb_flush_log_at_trx_commit",
        "innodb_redo_log_capacity",
        "sync_binlog",
        "max_allowed_packet",
        "local_infile",
        "sql_mode",
    ]
    conn = connect_mysql(config, retries=10, delay=1.0)
    try:
        cur = conn.cursor()
        cur.execute("SELECT " + ", ".join(f"@@{n}" for n in names))
        values = cur.fetchone()
        cur.execute("SHOW GLOBAL STATUS LIKE 'Uptime'")
        uptime = int(cur.fetchone()[1])
        cur.close()
        meta = dict(zip(names, values))
        meta["uptime_seconds"] = uptime
        return meta
    finally:
        conn.close()


def collect_machine_metadata() -> dict[str, Any]:
    def _sysctl(key: str) -> str | None:
        try:
            out = subprocess.run(
                ["sysctl", "-n", key], capture_output=True, text=True, check=True
            )
            return out.stdout.strip()
        except Exception:
            return None

    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_brand": _sysctl("machdep.cpu.brand_string") or platform.processor(),
        "physical_cpus": psutil.cpu_count(logical=False),
        "logical_cpus": psutil.cpu_count(logical=True),
        "memory_bytes": psutil.virtual_memory().total,
        "memory_gib": round(psutil.virtual_memory().total / (1024**3), 2),
        "disk_free_gib": round(shutil.disk_usage(ROOT).free / (1024**3), 2),
        "python": platform.python_version(),
    }


def list_running_gui_apps() -> list[str]:
    if platform.system() != "Darwin":
        return []
    try:
        out = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get name of every process whose background only is false',
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if out.returncode != 0:
            return []
        return sorted({name.strip() for name in out.stdout.split(",") if name.strip()})
    except Exception:
        return []


def list_heavy_processes(limit: int = 10) -> list[dict[str, Any]]:
    procs = []
    for proc in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            info = proc.info
            rss_mb = (info["memory_info"].rss if info["memory_info"] else 0) / (1024**2)
            procs.append({"pid": info["pid"], "name": info["name"], "rss_mb": round(rss_mb, 1)})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    procs.sort(key=lambda item: item["rss_mb"], reverse=True)
    return procs[:limit]


def check_and_optionally_quit_apps(
    quit_allowlist: list[str] | None = None,
) -> dict[str, Any]:
    """Inspect running GUI apps; only quit apps explicitly named in quit_allowlist."""
    running = list_running_gui_apps()
    heavy = [
        app for app in running
        if app not in PROTECTED_APPS and any(k.lower() in app.lower() for k in HEAVY_APP_KEYWORDS)
    ]
    quit_actions: list[dict[str, Any]] = []
    if quit_allowlist:
        for app in quit_allowlist:
            if app in PROTECTED_APPS:
                quit_actions.append({"app": app, "status": "refused_protected"})
                continue
            if app not in running:
                quit_actions.append({"app": app, "status": "not_running"})
                continue
            proc = subprocess.run(
                ["osascript", "-e", f'tell application "{app}" to quit'],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            quit_actions.append({
                "app": app,
                "status": "quit_sent" if proc.returncode == 0 else "quit_failed",
                "detail": (proc.stderr or proc.stdout).strip(),
            })
        if quit_actions:
            time.sleep(2.0)
            running = list_running_gui_apps()
            heavy = [
                app for app in running
                if app not in PROTECTED_APPS and any(k.lower() in app.lower() for k in HEAVY_APP_KEYWORDS)
            ]
    return {
        "running_gui_apps": running,
        "heavy_apps_detected": heavy,
        "quit_actions": quit_actions,
        "top_memory_processes": list_heavy_processes(),
    }


@contextmanager
def caffeinate_guard(enabled: bool = True):
    """Hold a macOS caffeinate assertion tied to this process PID."""
    if not enabled or platform.system() != "Darwin" or not shutil.which("caffeinate"):
        yield {"active": False, "pid": None}
        return
    proc = subprocess.Popen(
        ["caffeinate", "-dimsu", "-w", str(os.getpid())],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        yield {"active": True, "pid": proc.pid}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def _find_mysqld_pid() -> int | None:
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if (proc.info["name"] or "").lower() == "mysqld":
                return proc.info["pid"]
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return None


class ResourceMonitor:
    """Sample child process + mysqld RSS, CPU time, and system memory during a phase."""

    def __init__(self, target_pid: int | None = None, interval: float = 0.5):
        self.target_pid = target_pid
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.peak_python_rss_mb = 0.0
        self.peak_mysqld_rss_mb = 0.0
        self.min_avail_ram_mb = float("inf")
        self.cpu_samples: list[float] = []
        self.ram_gib_seconds = 0.0
        self._py_cpu_by_pid: dict[int, float] = {}
        self._mysqld_cpu_start: float | None = None
        self._mysqld_cpu_last: float = 0.0
        self._mysqld_pid_tracked: int | None = None
        self.samples = 0

    def _cpu_total(self, proc: psutil.Process) -> float:
        ct = proc.cpu_times()
        return float(ct.user + ct.system)

    def _sample_loop(self) -> None:
        mysqld_pid = _find_mysqld_pid()
        mysqld_proc = None
        target_proc = None
        last_t = time.monotonic()
        while not self._stop.is_set():
            now = time.monotonic()
            dt = max(0.0, now - last_t)
            last_t = now
            py_rss_bytes = 0
            my_rss_bytes = 0
            try:
                if self.target_pid is not None and target_proc is None:
                    target_proc = psutil.Process(self.target_pid)
                if target_proc is not None and target_proc.is_running():
                    py_rss_bytes += target_proc.memory_info().rss
                    self._py_cpu_by_pid[target_proc.pid] = max(
                        self._py_cpu_by_pid.get(target_proc.pid, 0.0),
                        self._cpu_total(target_proc),
                    )
                    for child in target_proc.children(recursive=True):
                        try:
                            py_rss_bytes += child.memory_info().rss
                            self._py_cpu_by_pid[child.pid] = max(
                                self._py_cpu_by_pid.get(child.pid, 0.0),
                                self._cpu_total(child),
                            )
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            pass
                    self.peak_python_rss_mb = max(self.peak_python_rss_mb, py_rss_bytes / (1024**2))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                target_proc = None
            try:
                if mysqld_pid is None:
                    mysqld_pid = _find_mysqld_pid()
                if mysqld_pid is not None and (mysqld_proc is None or self._mysqld_pid_tracked != mysqld_pid):
                    mysqld_proc = psutil.Process(mysqld_pid)
                    self._mysqld_pid_tracked = mysqld_pid
                    self._mysqld_cpu_start = self._cpu_total(mysqld_proc)
                    self._mysqld_cpu_last = self._mysqld_cpu_start
                if mysqld_proc is not None and mysqld_proc.is_running():
                    my_rss_bytes = mysqld_proc.memory_info().rss
                    self.peak_mysqld_rss_mb = max(self.peak_mysqld_rss_mb, my_rss_bytes / (1024**2))
                    self._mysqld_cpu_last = self._cpu_total(mysqld_proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                mysqld_proc = None
                mysqld_pid = None
            self.ram_gib_seconds += ((py_rss_bytes + my_rss_bytes) / (1024**3)) * dt
            vm = psutil.virtual_memory()
            self.min_avail_ram_mb = min(self.min_avail_ram_mb, vm.available / (1024**2))
            self.cpu_samples.append(psutil.cpu_percent(interval=None))
            self.samples += 1
            self._stop.wait(self.interval)

    def start(self) -> None:
        psutil.cpu_percent(interval=None)
        mpid = _find_mysqld_pid()
        if mpid is not None:
            try:
                proc = psutil.Process(mpid)
                self._mysqld_pid_tracked = mpid
                self._mysqld_cpu_start = self._cpu_total(proc)
                self._mysqld_cpu_last = self._mysqld_cpu_start
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        self._thread = threading.Thread(target=self._sample_loop, daemon=True)
        self._thread.start()

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if self._mysqld_pid_tracked is not None:
            try:
                self._mysqld_cpu_last = max(
                    self._mysqld_cpu_last,
                    self._cpu_total(psutil.Process(self._mysqld_pid_tracked)),
                )
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        avg_cpu = sum(self.cpu_samples) / len(self.cpu_samples) if self.cpu_samples else 0.0
        py_cpu_s = sum(self._py_cpu_by_pid.values())
        my_cpu_s = (
            max(0.0, self._mysqld_cpu_last - self._mysqld_cpu_start)
            if self._mysqld_cpu_start is not None
            else 0.0
        )
        return {
            "peak_python_rss_mb": round(self.peak_python_rss_mb, 2),
            "peak_mysqld_rss_mb": round(self.peak_mysqld_rss_mb, 2),
            "min_available_ram_mb": (
                round(self.min_avail_ram_mb, 2) if self.min_avail_ram_mb != float("inf") else None
            ),
            "avg_system_cpu_pct": round(avg_cpu, 2),
            "python_cpu_seconds": round(py_cpu_s, 4),
            "mysqld_cpu_seconds": round(my_cpu_s, 4),
            "ram_gib_seconds": round(self.ram_gib_seconds, 4),
            "samples": self.samples,
        }


def create_empty_database(config: MySQLConfig, db_name: str) -> None:
    conn = connect_mysql(config, retries=10, delay=1.0)
    try:
        cur = conn.cursor()
        cur.execute(
            f"CREATE DATABASE `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )
        conn.commit()
        cur.close()
    finally:
        conn.close()


def drop_database_if_exists(config: MySQLConfig, db_name: str) -> None:
    # Safety guard: only allow dropping benchmark-prefixed temporary databases.
    if not (db_name.startswith("tpcdi_ref_sf") or db_name.startswith("tpcdi_opt_sf")):
        raise ValueError(f"Refusing to drop non-benchmark database: {db_name}")
    conn = connect_mysql(config, retries=10, delay=1.0)
    try:
        cur = conn.cursor()
        cur.execute(f"DROP DATABASE IF EXISTS `{db_name}`")
        conn.commit()
        cur.close()
    finally:
        conn.close()


def database_stats(config: MySQLConfig, db_name: str) -> dict[str, Any]:
    conn = connect_mysql(config, database=db_name, retries=10, delay=1.0)
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT TABLE_NAME, DATA_LENGTH, INDEX_LENGTH
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = %s
            ORDER BY TABLE_NAME
            """,
            (db_name,),
        )
        tables = cur.fetchall()
        data_bytes = sum(int(t["DATA_LENGTH"] or 0) for t in tables)
        index_bytes = sum(int(t["INDEX_LENGTH"] or 0) for t in tables)
        row_counts: dict[str, int] = {}
        for t in tables:
            tname = t["TABLE_NAME"]
            cur.execute(f"SELECT COUNT(*) AS c FROM `{tname}`")
            row_counts[tname] = int(cur.fetchone()["c"])
        cur.close()
        return {
            "table_count": len(tables),
            "data_bytes": data_bytes,
            "index_bytes": index_bytes,
            "total_db_bytes": data_bytes + index_bytes,
            "total_db_mb": round((data_bytes + index_bytes) / (1024**2), 2),
            "row_counts": row_counts,
        }
    finally:
        conn.close()
