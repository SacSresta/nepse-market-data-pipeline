"""SQLite storage and import of the historical daily CSV archive."""

import csv
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import sqlite3
from typing import Mapping


# Keep the source's optional 120/180-day columns nullable for older records.
COLUMNS = {
    "S.No": ("serial_number", int),
    "Conf.": ("confidence", float),
    "Open": ("open", float),
    "High": ("high", float),
    "Low": ("low", float),
    "Close": ("close", float),
    "LTP": ("ltp", float),
    "Close - LTP": ("close_ltp_diff", float),
    "Close - LTP %": ("close_ltp_pct", float),
    "VWAP": ("vwap", float),
    "Vol": ("volume", float),
    "Prev. Close": ("previous_close", float),
    "Turnover": ("turnover", float),
    "Trans.": ("transactions", int),
    "Diff": ("price_diff", float),
    "Range": ("price_range", float),
    "Diff %": ("price_diff_pct", float),
    "Range %": ("price_range_pct", float),
    "VWAP %": ("vwap_pct", float),
    "120 Days": ("avg_120_days", float),
    "180 Days": ("avg_180_days", float),
    "52 Weeks High": ("high_52_weeks", float),
    "52 Weeks Low": ("low_52_weeks", float),
}
OPTIONAL_COLUMNS = {"120 Days", "180 Days"}
INSERT_COLUMNS = ("trade_date", "symbol", *(column for column, _ in COLUMNS.values()))
INSERT_SQL = (
    f"INSERT INTO daily_prices ({', '.join(INSERT_COLUMNS)}) "
    f"VALUES ({', '.join('?' for _ in INSERT_COLUMNS)}) "
    "ON CONFLICT(trade_date, symbol) DO NOTHING"
)


@dataclass
class ImportResult:
    files_scanned: int = 0
    dates_imported: int = 0
    rows_inserted: int = 0


def connect_database(path: str | Path) -> sqlite3.Connection:
    """Open the price database and create its constraints and lookup indexes."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS daily_prices (
            trade_date TEXT NOT NULL,
            symbol TEXT NOT NULL,
            serial_number INTEGER,
            confidence REAL,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            ltp REAL,
            close_ltp_diff REAL,
            close_ltp_pct REAL,
            vwap REAL,
            volume REAL,
            previous_close REAL,
            turnover REAL,
            transactions INTEGER,
            price_diff REAL,
            price_range REAL,
            price_diff_pct REAL,
            price_range_pct REAL,
            vwap_pct REAL,
            avg_120_days REAL,
            avg_180_days REAL,
            high_52_weeks REAL,
            low_52_weeks REAL,
            PRIMARY KEY (trade_date, symbol)
        ) WITHOUT ROWID;

        CREATE INDEX IF NOT EXISTS idx_daily_prices_symbol_date
            ON daily_prices (symbol, trade_date);

        CREATE TABLE IF NOT EXISTS completed_days (
            trade_date TEXT PRIMARY KEY,
            row_count INTEGER NOT NULL CHECK (row_count > 0),
            source TEXT NOT NULL,
            stored_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) WITHOUT ROWID;

        CREATE TABLE IF NOT EXISTS scrape_runs (
            id INTEGER PRIMARY KEY,
            trigger TEXT NOT NULL,
            started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            finished_at TEXT,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('running', 'success', 'partial', 'failed', 'interrupted')),
            dates_checked INTEGER NOT NULL DEFAULT 0,
            dates_existing INTEGER NOT NULL DEFAULT 0,
            dates_stored INTEGER NOT NULL DEFAULT 0,
            rows_added INTEGER NOT NULL DEFAULT 0,
            dates_without_prices INTEGER NOT NULL DEFAULT 0,
            dates_failed INTEGER NOT NULL DEFAULT 0,
            error TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_scrape_runs_started_at
            ON scrape_runs (started_at DESC);

        CREATE TABLE IF NOT EXISTS scrape_events (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES scrape_runs(id),
            occurred_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            level TEXT NOT NULL CHECK (level IN ('INFO', 'WARNING', 'ERROR')),
            trade_date TEXT,
            outcome TEXT CHECK (outcome IN ('stored', 'closed', 'failed')),
            rows_added INTEGER NOT NULL DEFAULT 0,
            message TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_scrape_events_run
            ON scrape_events (run_id, id);
        CREATE INDEX IF NOT EXISTS idx_scrape_events_day
            ON scrape_events (trade_date, id);

        CREATE TABLE IF NOT EXISTS day_checks (
            trade_date TEXT PRIMARY KEY,
            outcome TEXT NOT NULL CHECK (outcome IN ('stored', 'closed', 'failed')),
            last_checked_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
            last_run_id INTEGER NOT NULL REFERENCES scrape_runs(id),
            last_error TEXT
        ) WITHOUT ROWID;

        CREATE INDEX IF NOT EXISTS idx_day_checks_outcome_date
            ON day_checks (outcome, trade_date);
    """)
    return connection


def start_run(connection: sqlite3.Connection, trigger: str, start: date, end: date) -> int:
    """Create a durable run record and mark any crashed prior run interrupted."""
    with connection:
        connection.execute(
            "UPDATE scrape_runs SET status='interrupted', "
            "finished_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
            "error='Process exited before recording a result' WHERE status='running'"
        )
        cursor = connection.execute(
            "INSERT INTO scrape_runs (trigger, start_date, end_date, status) VALUES (?, ?, ?, 'running')",
            (trigger, start.isoformat(), end.isoformat()),
        )
    return cursor.lastrowid


def record_event(
    connection: sqlite3.Connection,
    run_id: int,
    level: str,
    message: str,
    *,
    day: date | None = None,
    outcome: str | None = None,
    rows_added: int = 0,
) -> None:
    """Append a database log event and update the latest state of a checked day."""
    if (day is None) != (outcome is None):
        raise ValueError("day and outcome must be provided together")
    with connection:
        connection.execute(
            "INSERT INTO scrape_events (run_id, level, trade_date, outcome, rows_added, message) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, level, day.isoformat() if day else None, outcome, rows_added, message),
        )
        if day is not None:
            connection.execute(
                "INSERT INTO day_checks (trade_date, outcome, last_run_id, last_error) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(trade_date) DO UPDATE SET "
                "outcome=excluded.outcome, "
                "last_checked_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
                "last_run_id=excluded.last_run_id, last_error=excluded.last_error",
                (day.isoformat(), outcome, run_id, message if outcome == "failed" else None),
            )


def finish_run(connection: sqlite3.Connection, run_id: int, status: str, *, result=None, error=None) -> None:
    """Store final run counts, including failed and interrupted runs."""
    with connection:
        connection.execute(
            "UPDATE scrape_runs SET status=?, finished_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), "
            "dates_checked=?, dates_existing=?, dates_stored=?, rows_added=?, "
            "dates_without_prices=?, dates_failed=?, error=? WHERE id=?",
            (
                status,
                result.requested - result.existing if result else 0,
                result.existing if result else 0,
                result.saved_days if result else 0,
                result.rows_added if result else 0,
                result.closed if result else 0,
                len(result.failures) if result else 0,
                error,
                run_id,
            ),
        )


def catchup_start(connection: sqlite3.Connection, end: date, lookback_days: int) -> date:
    """Cover recent dates, downtime since the last price, and unresolved failures."""
    from datetime import timedelta

    if lookback_days < 1:
        raise ValueError("lookback_days must be at least one")
    start = end - timedelta(days=lookback_days - 1)
    latest = connection.execute("SELECT MAX(trade_date) FROM completed_days").fetchone()[0]
    if latest:
        start = min(start, date.fromisoformat(latest) + timedelta(days=1))
    failed = connection.execute(
        "SELECT MIN(trade_date) FROM day_checks WHERE outcome='failed' AND trade_date <= ?",
        (end.isoformat(),),
    ).fetchone()[0]
    if failed:
        start = min(start, date.fromisoformat(failed))
    return start


def completed_dates(connection: sqlite3.Connection, start: date, end: date) -> set[str]:
    """Use the completed_days primary-key index to avoid repeat requests."""
    return {
        row[0]
        for row in connection.execute(
            "SELECT trade_date FROM completed_days WHERE trade_date BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        )
    }


def _number(value: object, kind: type) -> int | float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", "").replace("%", "")
    if text.lower() in {"", "-", "--", "n/a", "nan"}:
        return None
    number = float(text)
    if kind is int:
        if not number.is_integer():
            raise ValueError(f"expected an integer, got {value!r}")
        return int(number)
    return number


def _records(day: date, rows: list[Mapping[str, object]]) -> list[tuple]:
    prepared = []
    expected = {"Date", "Symbol", *COLUMNS}
    for position, row in enumerate(rows, start=1):
        unknown = set(row) - expected
        missing = set(COLUMNS) - OPTIONAL_COLUMNS - set(row)
        if unknown or missing:
            raise ValueError(f"{day} row {position}: unexpected {sorted(unknown)}; missing {sorted(missing)}")
        raw_date = row.get("Date")
        if raw_date and str(raw_date).replace("/", "-") != day.isoformat():
            raise ValueError(f"{day} row {position}: mismatched source date {raw_date!r}")
        symbol = str(row.get("Symbol") or "").strip()
        if not symbol:
            raise ValueError(f"{day} row {position}: blank symbol")
        values = tuple(_number(row.get(source), kind) for source, (_, kind) in COLUMNS.items())
        prepared.append((day.isoformat(), symbol, *values))
    return prepared


def store_day(
    connection: sqlite3.Connection,
    day: date,
    rows: list[Mapping[str, object]],
    *,
    source: str,
) -> int:
    """Atomically insert new date-symbol pairs and mark a nonempty day complete."""
    if not rows:
        return 0  # Recheck empty/closed days on the next run.
    prepared = _records(day, rows)
    with connection:
        before = connection.total_changes
        connection.executemany(INSERT_SQL, prepared)
        added = connection.total_changes - before
        connection.execute(
            "INSERT INTO completed_days (trade_date, row_count, source) VALUES (?, ?, ?) "
            "ON CONFLICT(trade_date) DO UPDATE SET row_count=excluded.row_count, "
            "source=excluded.source, stored_at=CURRENT_TIMESTAMP",
            (day.isoformat(), len({row[1] for row in prepared}), source),
        )
    return added


def import_csv_archive(connection: sqlite3.Connection, folder: str | Path) -> ImportResult:
    """Import only unprocessed daily files; existing date-symbol pairs stay untouched."""
    folder = Path(folder)
    files = sorted(folder.glob("data_????-??-??.csv"))
    result = ImportResult(files_scanned=len(files))
    if not files:
        return result
    done = completed_dates(connection, date.min, date.max)
    for file in files:
        day = date.fromisoformat(file.stem.removeprefix("data_"))
        if day.isoformat() in done:
            continue
        with file.open(newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        result.rows_inserted += store_day(connection, day, rows, source="csv_import")
        if rows:
            result.dates_imported += 1
    return result
