"""Run a price update with a fixed file log and matching SQLite audit trail."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
import fcntl
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import time
import traceback

from src.data_fetcher import FetchResult, fetch_daily_prices
from src.database import (
    ImportResult,
    catchup_start,
    connect_database,
    finish_run,
    import_csv_archive,
    record_event,
    start_run,
)


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATABASE = ROOT / "data" / "nepse.sqlite"
DEFAULT_LOG = ROOT / "logs" / "nepse-daemon.log"


@dataclass
class RunOutcome:
    run_id: int
    start: date
    end: date
    fetched: FetchResult
    imported: ImportResult | None


@contextmanager
def _exclusive_run(log_path: Path):
    """Prevent a manual update and the daemon from writing concurrently."""
    lock_path = log_path.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(f"another NEPSE update is running (lock: {lock_path})") from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


@contextmanager
def _file_logger(log_path: Path):
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.Logger("nepse.update", logging.INFO)
    handler = RotatingFileHandler(log_path, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    formatter = logging.Formatter("%(asctime)sZ %(levelname)s %(message)s", "%Y-%m-%dT%H:%M:%S")
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    try:
        yield logger
    finally:
        handler.close()
        logger.removeHandler(handler)


def run_update(
    start: date | None,
    end: date,
    *,
    database_path: str | Path = DEFAULT_DATABASE,
    archive_dir: str | Path = ROOT / "data",
    log_path: str | Path = DEFAULT_LOG,
    workers: int = 3,
    import_csv: bool = False,
    lookback_days: int = 14,
    trigger: str = "manual",
    progress: bool = True,
) -> RunOutcome:
    """Import if needed, fetch missing dates, and persist run/day logs."""
    database_path = Path(database_path)
    log_path = Path(log_path)
    with _exclusive_run(log_path), _file_logger(log_path) as logger:
        try:
            database = connect_database(database_path)
        except Exception:
            logger.exception("could not open NEPSE database %s", database_path)
            raise
        with closing(database):
            if start is None:
                start = catchup_start(database, end, lookback_days)
            run_id = start_run(database, trigger, start, end)

            def emit(level: int, message: str, *, day=None, outcome=None, rows_added=0):
                text = f"run={run_id} {message}"
                logger.log(level, text)
                record_event(
                    database,
                    run_id,
                    logging.getLevelName(level),
                    text,
                    day=day,
                    outcome=outcome,
                    rows_added=rows_added,
                )

            try:
                emit(logging.INFO, f"started trigger={trigger} range={start}..{end} database={database_path}")
                empty = database.execute("SELECT NOT EXISTS (SELECT 1 FROM daily_prices)").fetchone()[0]
                imported = None
                if import_csv or empty:
                    imported = import_csv_archive(database, archive_dir)
                    emit(
                        logging.INFO,
                        f"CSV import: {imported.dates_imported} days, "
                        f"{imported.rows_inserted} new rows from {imported.files_scanned} files",
                    )

                def on_day(day: date, outcome: str, added: int, error: str | None):
                    if outcome == "failed":
                        emit(logging.ERROR, f"date={day} failed: {error}", day=day, outcome=outcome)
                    elif outcome == "closed":
                        emit(logging.INFO, f"date={day} no prices available", day=day, outcome=outcome)
                    else:
                        emit(
                            logging.INFO,
                            f"date={day} stored {added} new rows",
                            day=day,
                            outcome=outcome,
                            rows_added=added,
                        )

                fetched = fetch_daily_prices(
                    start, end, database, workers=workers, on_day=on_day, progress=progress
                )
                status = "partial" if fetched.failures else "success"
                message = (
                    f"finished status={status} checked={fetched.requested - fetched.existing} "
                    f"existing={fetched.existing} stored_days={fetched.saved_days} "
                    f"new_rows={fetched.rows_added} empty_days={fetched.closed} "
                    f"failed_days={len(fetched.failures)}"
                )
                emit(logging.ERROR if fetched.failures else logging.INFO, message)
                finish_run(database, run_id, status, result=fetched)
                return RunOutcome(run_id, start, end, fetched, imported)
            except Exception as exc:
                detail = traceback.format_exc()
                logger.error("run=%s failed unexpectedly: %s", run_id, detail)
                try:
                    record_event(database, run_id, "ERROR", f"run={run_id} failed unexpectedly:\n{detail}")
                finally:
                    finish_run(database, run_id, "failed", error=str(exc))
                raise
