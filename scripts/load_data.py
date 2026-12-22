"""Load a selected dataset into a fresh, retained MySQL warehouse."""

import sys
import threading
import time

from scripts.generate_data import ROOT, select_scale_factors, validate_dataset
from scripts.load_audit_data import load_audit_data
from scripts.load_brokers import load_brokers
from scripts.load_cash_balances import load_cash_balances
from scripts.load_companies import load_companies
from scripts.load_customer_data import load_customer_data
from scripts.load_financials import load_financials
from scripts.load_holdings import load_holdings
from scripts.load_incremental_cash import load_incremental_cash
from scripts.load_incremental_customers import load_incremental_customers
from scripts.load_incremental_holdings import load_incremental_holdings
from scripts.load_incremental_market import load_incremental_market
from scripts.load_incremental_trades import load_incremental_trades
from scripts.load_incremental_watches import load_incremental_watches
from scripts.load_market_history import load_market_history
from scripts.load_references import load_references
from scripts.load_securities import load_securities
from scripts.load_trades import load_trades
from scripts.load_watches import load_watches
from scripts.mysql_runner import execute_sql, initialize_run_database


SQL_DIR = ROOT / "sql"
HISTORICAL_LOADERS = (
    load_audit_data, load_references, load_brokers, load_companies,
    load_financials, load_securities, load_customer_data, load_watches,
    load_cash_balances, load_trades, load_holdings, load_market_history,
)
INCREMENTAL_LOADERS = (
    load_incremental_customers, load_incremental_cash, load_incremental_trades,
    load_incremental_holdings, load_incremental_watches, load_incremental_market,
)


def run_sql_file(database, filename):
    execute_sql((SQL_DIR / filename).read_text(encoding="utf-8"), database)


def start_phase(database, batch):
    execute_sql(
        "INSERT INTO DImessages "
        "(MessageDateAndTime,BatchID,MessageSource,MessageText,MessageType,MessageData) "
        f"VALUES (CURRENT_TIMESTAMP(3),{batch},'Orchestrator','Phase started','LoadMarker',NULL);",
        database,
    )


class VisibilityWorker:
    """Run visibility queries through separate MySQL client sessions."""

    def __init__(self, database, interval=240):
        self.database = database
        self.interval = interval
        self.stop_event = threading.Event()
        self.started_event = threading.Event()
        self.starts = []
        self.error = None
        self.thread = threading.Thread(target=self._run, name="tpcdi-visibility")

    def _query(self, number):
        self.starts.append((number, time.monotonic()))
        run_sql_file(self.database, f"tpcdi_visibility_{number}.sql")

    def _run(self):
        try:
            self._query(1)
            self._query(2)
            self.started_event.set()
            while not self.stop_event.wait(
                max(0, self.starts[-1][1] + self.interval - time.monotonic())
            ):
                self._query(2)
        except (OSError, RuntimeError) as exc:
            self.error = exc
            self.started_event.set()

    def start(self):
        self.thread.start()
        self.started_event.wait()
        self.check()

    def check(self):
        if self.error is not None:
            raise RuntimeError(f"visibility query failed: {self.error}") from self.error

    def stop(self):
        self.stop_event.set()
        self.thread.join()
        self.check()


def load_scale(sf, progress=lambda **kwargs: None):
    """Execute one academic run; progress receives phase and database updates."""
    validate_dataset(ROOT / "data" / "tpcdi" / f"sf{sf}", sf)
    steps = []
    progress(phase="initialization")
    database = initialize_run_database(sf)
    progress(database=database)
    run_sql_file(database, "tpcdi_validation.sql")
    progress(phase="historical")
    start_phase(database, 1)
    for loader in HISTORICAL_LOADERS:
        progress(loader=loader.__name__)
        print(f"SF{sf}: {loader.__name__}", flush=True)
        result = loader(sf, database)
        steps.append({"batch": 1, "loader": loader.__name__, "result": result})
        progress(steps=steps)
    run_sql_file(database, "tpcdi_validation.sql")

    increment_start = time.monotonic()
    progress(phase="incremental_1")
    start_phase(database, 2)
    worker = VisibilityWorker(database)
    try:
        worker.start()
        for batch in (2, 3):
            if batch == 3:
                progress(phase="incremental_2")
                start_phase(database, batch)
            for loader in INCREMENTAL_LOADERS:
                worker.check()
                progress(loader=loader.__name__)
                print(f"SF{sf} Batch{batch}: {loader.__name__}", flush=True)
                result = loader(sf, database, batch)
                steps.append({"batch": batch, "loader": loader.__name__, "result": result})
                progress(steps=steps)
            run_sql_file(database, "tpcdi_validation.sql")
        increment_end = time.monotonic()
    finally:
        worker.stop()
    starts1 = [instant for number, instant in worker.starts if number == 1 and instant <= increment_end]
    starts2 = [instant for number, instant in worker.starts if number == 2 and instant <= increment_end]
    if not starts1 or not starts2:
        raise RuntimeError("visibility queries did not start during incremental phases")
    gaps = [starts1[0] - increment_start, abs(starts2[0] - starts1[0])]
    gaps.extend(b - a for a, b in zip(starts2, starts2[1:]))
    gaps.append(increment_end - starts2[-1])
    progress(
        phase="audit", visibility_max_gap_seconds=max(gaps),
        visibility_starts=[
            {"query": number, "seconds_after_increment_start": instant - increment_start}
            for number, instant in worker.starts
        ],
    )
    run_sql_file(database, "tpcdi_visibility_1.sql")
    pcr = execute_sql(
        "SELECT BatchID,MessageDateAndTime FROM DImessages "
        "WHERE MessageType='PCR' ORDER BY BatchID,MessageDateAndTime;", database,
    )
    progress(pcr=pcr, audit="unavailable", phase="complete")
    return database


def main(argv=None):
    failures = []
    for sf in select_scale_factors(argv):
        try:
            database = load_scale(sf)
            print(f"SF{sf}: loaded into {database}; official audit unavailable.")
        except (OSError, ValueError, RuntimeError) as exc:
            failures.append(sf)
            print(f"SF{sf}: load failed: {exc}", file=sys.stderr)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
