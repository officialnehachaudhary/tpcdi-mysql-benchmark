"""Deadlock-safe concurrent TPC-DI visibility query worker for native MySQL.

Why deadlocks occur in naive visibility queries (as noted in ref_repo README):
Running `INSERT INTO DImessages SELECT ... FROM FactWatches ...` under MySQL's
default REPEATABLE READ isolation acquires shared next-key/gap locks across
fact and dimension tables, deadlocking with concurrent incremental DML.

How this worker prevents deadlocks without altering the ETL pipeline:
1. Uses a dedicated MySQL connection with `READ COMMITTED` isolation.
2. Executes the count/join SELECT queries inside a `START TRANSACTION READ ONLY`
   consistent snapshot (pure MVCC read: zero row/gap locks on fact or dim tables).
3. Fetches the compact summary rows into Python, commits the read-only snapshot,
   and inserts them into `DImessages` in a separate short transaction.
4. Retries transient deadlock/lock-wait errors (MySQL 1213 / 1205) with bounded
   exponential backoff and records retry/deadlock counts and query gaps.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any

from mysql.connector import errors as mysql_errors

from scripts.benchmark_env import MySQLConfig, connect_mysql


DEADLOCK_ERRNOS = frozenset((1213, 1205))

VISIBILITY_1_SELECT = """
SELECT MessageSource, MessageText, MessageData FROM (
       SELECT 'DimAccount' AS MessageSource, 'Row count' AS MessageText, COUNT(*) AS MessageData FROM DimAccount
 UNION SELECT 'DimBroker', 'Row count', COUNT(*) FROM DimBroker
 UNION SELECT 'DimCompany', 'Row count', COUNT(*) FROM DimCompany
 UNION SELECT 'DimCustomer', 'Row count', COUNT(*) FROM DimCustomer
 UNION SELECT 'DimDate', 'Row count', COUNT(*) FROM DimDate
 UNION SELECT 'DimSecurity', 'Row count', COUNT(*) FROM DimSecurity
 UNION SELECT 'DimTime', 'Row count', COUNT(*) FROM DimTime
 UNION SELECT 'DimTrade', 'Row count', COUNT(*) FROM DimTrade
 UNION SELECT 'Financial', 'Row count', COUNT(*) FROM Financial
 UNION SELECT 'Industry', 'Row count', COUNT(*) FROM Industry
 UNION SELECT 'Prospect', 'Row count', COUNT(*) FROM Prospect
 UNION SELECT 'StatusType', 'Row count', COUNT(*) FROM StatusType
 UNION SELECT 'TaxRate', 'Row count', COUNT(*) FROM TaxRate
 UNION SELECT 'TradeType', 'Row count', COUNT(*) FROM TradeType
 UNION SELECT 'FactCashBalances', 'Row count', COUNT(*) FROM FactCashBalances
 UNION SELECT 'FactCashBalances', 'Row count joined', COUNT(*)
       FROM FactCashBalances f
       INNER JOIN DimAccount a ON f.SK_AccountID = a.SK_AccountID
       INNER JOIN DimCustomer c ON f.SK_CustomerID = c.SK_CustomerID
       INNER JOIN DimBroker b ON a.SK_BrokerID = b.SK_BrokerID
       INNER JOIN DimDate d ON f.SK_DateID = d.SK_DateID
 UNION SELECT 'FactHoldings', 'Row count', COUNT(*) FROM FactHoldings
 UNION SELECT 'FactHoldings', 'Row count joined', COUNT(*)
       FROM FactHoldings f
       INNER JOIN DimAccount a ON f.SK_AccountID = a.SK_AccountID
       INNER JOIN DimCustomer c ON f.SK_CustomerID = c.SK_CustomerID
       INNER JOIN DimBroker b ON a.SK_BrokerID = b.SK_BrokerID
       INNER JOIN DimDate d ON f.SK_DateID = d.SK_DateID
       INNER JOIN DimTime t ON f.SK_TimeID = t.SK_TimeID
       INNER JOIN DimCompany m ON f.SK_CompanyID = m.SK_CompanyID
       INNER JOIN DimSecurity s ON f.SK_SecurityID = s.SK_SecurityID
 UNION SELECT 'FactMarketHistory', 'Row count', COUNT(*) FROM FactMarketHistory
 UNION SELECT 'FactMarketHistory', 'Row count joined', COUNT(*)
       FROM FactMarketHistory f
       INNER JOIN DimDate d ON f.SK_DateID = d.SK_DateID
       INNER JOIN DimCompany m ON f.SK_CompanyID = m.SK_CompanyID
       INNER JOIN DimSecurity s ON f.SK_SecurityID = s.SK_SecurityID
 UNION SELECT 'FactWatches', 'Row count', COUNT(*) FROM FactWatches
 UNION SELECT 'FactWatches', 'Row count joined', COUNT(*)
       FROM FactWatches f
       INNER JOIN DimCustomer c ON f.SK_CustomerID = c.SK_CustomerID
       INNER JOIN DimDate dp ON f.SK_DateID_DatePlaced = dp.SK_DateID
       INNER JOIN DimSecurity s ON f.SK_SecurityID = s.SK_SecurityID
) y
"""

VISIBILITY_2_SELECT = """
SELECT MessageSource, MessageText, MessageData FROM (
       SELECT 'DimAccount' AS MessageSource, 'Row count' AS MessageText, COUNT(*) AS MessageData FROM DimAccount
 UNION SELECT 'DimBroker', 'Row count', COUNT(*) FROM DimBroker
 UNION SELECT 'DimCompany', 'Row count', COUNT(*) FROM DimCompany
 UNION SELECT 'DimCustomer', 'Row count', COUNT(*) FROM DimCustomer
 UNION SELECT 'DimDate', 'Row count', COUNT(*) FROM DimDate
 UNION SELECT 'DimSecurity', 'Row count', COUNT(*) FROM DimSecurity
 UNION SELECT 'DimTime', 'Row count', COUNT(*) FROM DimTime
 UNION SELECT 'DimTrade', 'Row count', COUNT(*) FROM DimTrade
 UNION SELECT 'Financial', 'Row count', COUNT(*) FROM Financial
 UNION SELECT 'Industry', 'Row count', COUNT(*) FROM Industry
 UNION SELECT 'Prospect', 'Row count', COUNT(*) FROM Prospect
 UNION SELECT 'StatusType', 'Row count', COUNT(*) FROM StatusType
 UNION SELECT 'TaxRate', 'Row count', COUNT(*) FROM TaxRate
 UNION SELECT 'TradeType', 'Row count', COUNT(*) FROM TradeType
 UNION SELECT 'FactCashBalances', 'Row count', COUNT(*) FROM FactCashBalances
 UNION SELECT 'FactHoldings', 'Row count', COUNT(*) FROM FactHoldings
 UNION SELECT 'FactMarketHistory', 'Row count', COUNT(*) FROM FactMarketHistory
 UNION SELECT 'FactWatches', 'Row count', COUNT(*) FROM FactWatches
) y
"""


class VisibilityWorker:
    """Execute Visibility_1 and periodic Visibility_2 on a lock-free read-only snapshot."""

    def __init__(
        self,
        config: MySQLConfig,
        database: str,
        interval_seconds: float = 240.0,
        max_retries: int = 5,
        query_timeout_sec: int = 0,
    ):
        self.config = config
        self.database = database
        self.interval_seconds = interval_seconds
        self.max_retries = max_retries
        self.query_timeout_ms = int(query_timeout_sec * 1000) if query_timeout_sec > 0 else 0
        self._stop = threading.Event()
        self._started = threading.Event()
        self._thread: threading.Thread | None = None
        self.t_start: float | None = None
        self.t_end: float | None = None
        self.events: list[dict[str, Any]] = []
        self.retries = 0
        self.deadlocks_caught = 0
        self.errors: list[str] = []

    def _run_one(self, kind: int) -> None:
        sql_select = VISIBILITY_1_SELECT if kind == 1 else VISIBILITY_2_SELECT
        msg_type = f"Visibility_{kind}"
        start_mono = time.monotonic()
        last_err: Exception | None = None

        for attempt in range(self.max_retries + 1):
            conn = None
            try:
                conn = connect_mysql(self.config, database=self.database, retries=5, delay=0.5)
                cur = conn.cursor()
                cur.execute("SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED")
                cur.execute(f"SET SESSION max_execution_time = {self.query_timeout_ms}")
                cur.execute("SET SESSION innodb_lock_wait_timeout = 10")

                # Phase A: non-locking read-only snapshot across warehouse tables.
                cur.execute("START TRANSACTION READ ONLY")
                cur.execute("SELECT COALESCE(MAX(BatchID), 0), CURRENT_TIMESTAMP(3) FROM DImessages")
                batch_id, snap_ts = cur.fetchone()
                cur.execute(sql_select)
                rows = cur.fetchall()
                conn.commit()

                # Phase B: short isolated insert into DImessages only.
                if rows:
                    ts_val = snap_ts if snap_ts is not None else datetime.now()
                    payload = [
                        (ts_val, int(batch_id), src, txt, msg_type, str(data))
                        for src, txt, data in rows
                    ]
                    cur.executemany(
                        "INSERT INTO DImessages "
                        "(MessageDateAndTime, BatchID, MessageSource, MessageText, MessageType, MessageData) "
                        "VALUES (%s, %s, %s, %s, %s, %s)",
                        payload,
                    )
                    conn.commit()
                cur.close()

                self.events.append({
                    "query": kind,
                    "start_mono": start_mono,
                    "duration_s": round(time.monotonic() - start_mono, 4),
                    "rows": len(rows),
                    "retries": attempt,
                })
                return
            except mysql_errors.Error as exc:
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                last_err = exc
                if getattr(exc, "errno", None) in DEADLOCK_ERRNOS and attempt < self.max_retries:
                    self.retries += 1
                    if exc.errno == 1213:
                        self.deadlocks_caught += 1
                    time.sleep(min(2.0, 0.1 * (2**attempt)))
                    continue
                raise
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:
                        pass
        if last_err is not None:
            raise last_err

    def _loop(self) -> None:
        try:
            self._run_one(1)
            self._run_one(2)
            self._started.set()
            while not self._stop.wait(
                max(0.0, self.events[-1]["start_mono"] + self.interval_seconds - time.monotonic())
            ):
                self._run_one(2)
        except Exception as exc:
            self.errors.append(f"{type(exc).__name__}: {exc}")
            self._started.set()

    def start(self, wait_initial: bool = True) -> None:
        self.t_start = time.monotonic()
        self._thread = threading.Thread(target=self._loop, name="tpcdi-visibility", daemon=True)
        self._thread.start()
        if wait_initial:
            self._started.wait(timeout=30)

    def stop(self, run_final_v1: bool = True) -> dict[str, Any]:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=90)
        self.t_end = time.monotonic()
        if run_final_v1:
            try:
                self._run_one(1)
            except Exception as exc:
                self.errors.append(f"final_v1 {type(exc).__name__}: {exc}")
        return self.summary()

    def summary(self) -> dict[str, Any]:
        t0 = self.t_start or 0.0
        t1 = self.t_end or time.monotonic()
        v1_starts = [e["start_mono"] for e in self.events if e["query"] == 1 and e["start_mono"] <= t1]
        v2_starts = [e["start_mono"] for e in self.events if e["query"] == 2 and e["start_mono"] <= t1]
        gaps: list[float] = []
        if v1_starts:
            gaps.append(max(0.0, v1_starts[0] - t0))
        if v1_starts and v2_starts:
            gaps.append(abs(v2_starts[0] - v1_starts[0]))
        gaps.extend(b - a for a, b in zip(v2_starts, v2_starts[1:]))
        if v2_starts:
            gaps.append(max(0.0, t1 - v2_starts[-1]))
        max_gap = round(max(gaps), 4) if gaps else None
        return {
            "enabled": True,
            "queries_completed": len(self.events),
            "v1_count": sum(1 for e in self.events if e["query"] == 1),
            "v2_count": sum(1 for e in self.events if e["query"] == 2),
            "deadlocks_caught": self.deadlocks_caught,
            "retries": self.retries,
            "errors": list(self.errors),
            "max_gap_seconds": max_gap,
            "over_300_seconds": (max_gap > 300.0) if max_gap is not None else False,
            "events": [
                {
                    "query": e["query"],
                    "seconds_after_start": round(e["start_mono"] - t0, 4),
                    "duration_s": e["duration_s"],
                    "rows": e["rows"],
                    "retries": e["retries"],
                }
                for e in self.events
            ],
        }
