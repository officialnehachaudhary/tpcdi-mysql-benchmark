"""Initialize a fresh MySQL warehouse without touching existing databases."""

import re
import subprocess
from pathlib import Path
from uuid import uuid4

from scripts.generate_data import SCALE_FACTORS


ROOT = Path(__file__).resolve().parent.parent
SCHEMA_FILE = ROOT / "sql" / "01_create_schema.sql"
DATABASE_NAME = re.compile(r"tpcdi_sf(?:3|4|5|6|10)_[0-9a-f]{32}")
MYSQL_SHELL = (
    'export MYSQL_PWD="$MYSQL_ROOT_PASSWORD"; '
    'exec mysql --user=root --default-character-set=utf8mb4 '
    '--batch --skip-column-names "$@"'
)


def execute_sql(sql, database=None):
    """Execute SQL through the running Compose database service."""
    if database is not None and not DATABASE_NAME.fullmatch(database):
        raise ValueError(f"invalid run database name: {database}")
    command = [
        "docker", "compose", "exec", "-T", "db",
        "sh", "-c", MYSQL_SHELL, "mysql",
    ]
    if database is not None:
        command.append(database)
    result = subprocess.run(
        command, cwd=ROOT, input=sql, text=True, capture_output=True,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"MySQL command failed (exit {result.returncode}): {detail}")
    return result.stdout


def execute_sql_with_file(sql, path, database):
    """Execute SQL while streaming a local source to MySQL's standard input."""
    if not DATABASE_NAME.fullmatch(database):
        raise ValueError(f"invalid run database name: {database}")
    command = [
        "docker", "compose", "exec", "-T", "db",
        "sh", "-c", MYSQL_SHELL, "mysql", "--local-infile=1",
        "--execute", sql, database,
    ]
    with Path(path).open("rb") as source:
        result = subprocess.run(command, cwd=ROOT, stdin=source, text=True, capture_output=True)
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
