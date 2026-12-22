"""Initialize a fresh MySQL warehouse without touching existing databases."""

import os
import re
import subprocess
from pathlib import Path
from uuid import uuid4

from scripts.generate_data import SCALE_FACTORS


ROOT = Path(__file__).resolve().parent.parent
SCHEMA_FILE = ROOT / "sql" / "01_create_schema.sql"
DATABASE_NAME = re.compile(r"tpcdi_sf(?:3|6|12|24)_[0-9a-f]{32}")
MYSQL_SHELL = (
    'export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; '
    'exec mysql --user=root --default-character-set=utf8mb4 '
    '--batch --skip-column-names "$@"'
)


def _mysql_mode() -> str:
    return os.environ.get("TPCDI_MYSQL_MODE", "docker").lower()


def _base_command() -> tuple[list[str], dict[str, str] | None]:
    if _mysql_mode() == "native":
        host = os.environ.get("MYSQL_HOST", "localhost")
        port = os.environ.get("MYSQL_PORT", "3306")
        user = os.environ.get("MYSQL_USER", "root")
        env = os.environ.copy()
        if "MYSQL_PASSWORD" in env:
            env["MYSQL_PWD"] = env["MYSQL_PASSWORD"]
        return (
            [
                "mysql",
                f"--host={host}",
                f"--port={port}",
                f"--user={user}",
                "--default-character-set=utf8mb4",
                "--batch",
                "--skip-column-names",
            ],
            env,
        )
    return (
        [
            "docker", "compose", "exec", "-T", "db",
            "sh", "-c", MYSQL_SHELL, "mysql",
        ],
        None,
    )


def execute_sql(sql, database=None):
    """Execute SQL through Compose MySQL (default) or native MySQL."""
    if database is not None and not DATABASE_NAME.fullmatch(database):
        raise ValueError(f"invalid run database name: {database}")
    command, env = _base_command()
    if database is not None:
        command.append(database)
    result = subprocess.run(
        command, cwd=ROOT, input=sql, text=True, capture_output=True, env=env,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"MySQL command failed (exit {result.returncode}): {detail}")
    return result.stdout


def execute_sql_with_file(sql, path, database):
    """Execute SQL while streaming a local source to MySQL's standard input."""
    if not DATABASE_NAME.fullmatch(database):
        raise ValueError(f"invalid run database name: {database}")
    command, env = _base_command()
    command.extend(["--local-infile=1", "--execute", sql, database])
    with Path(path).open("rb") as source:
        result = subprocess.run(command, cwd=ROOT, stdin=source, text=True, capture_output=True, env=env)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"MySQL command failed (exit {result.returncode}): {detail}")
    return result.stdout


def initialize_run_database(sf):
    """Create and initialize a uniquely named database, retaining it on failure."""
    if sf not in SCALE_FACTORS:
        raise ValueError(f"unsupported scale factor: {sf}")
    schema = SCHEMA_FILE.read_text(encoding="utf-8")
    database = f"tpcdi_sf{sf}_{uuid4().hex}"
    print(f"Initializing run database: {database}", flush=True)
    try:
        execute_sql(
            f"CREATE DATABASE `{database}` "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
        )
        execute_sql(schema, database)
    except (OSError, RuntimeError) as exc:
        raise RuntimeError(f"initialization failed for {database}: {exc}") from exc
    return database
