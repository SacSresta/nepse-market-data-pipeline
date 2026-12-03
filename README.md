# NEPSE Price Collector

A Python 3.12+ data pipeline that collects dated share-price tables from
[ShareSansar](https://www.sharesansar.com/today-share-price) and stores
normalized daily records in SQLite. It includes historical backfills, an
automatic catch-up daemon, and searchable run logs.

The scraper uses HTTP requests and HTML parsing; it does not need a browser.

## Project highlights

- Fetches a requested date range concurrently and verifies the date returned
  by the source before accepting a page.
- Stores typed price fields in SQLite with a composite
  `(trade_date, symbol)` primary key, preventing duplicate observations.
- Uses an indexed completed-day table to skip dates already stored.
- Retries request failures and checks dates without stored prices again later,
  allowing the archive to fill in when data appears after an empty response.
- Runs on a daily Nepal-time schedule and records run summaries and per-date
  outcomes to both a rotating log file and SQLite.

## Data flow

```mermaid
flowchart LR
    S[ShareSansar] --> F[Concurrent date fetches]
    F --> V[Verify response date]
    V --> P[Parse and normalize rows]
    P --> D[(SQLite price database)]
    D --> A[Run and date audit logs]
    C[Daily catch-up daemon] --> F
```

## Quick start

Requirements: Python 3.12 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run python main.py
```

The manual command checks the latest ten calendar dates in Nepal time. It
creates `data/nepse.sqlite` on first run and imports any existing daily CSV
archive in `data/`. If no archive is present, it fetches the requested range.
New price data is stored in SQLite.

To backfill a range or check a wider recent window:

```sh
uv run python main.py --since 2026-01-01 --until 2026-03-31
uv run python main.py --days 30 --workers 4
```

Use `--db PATH` to select another database, `--workers N` to adjust request
concurrency, and `--import-csv --data-dir PATH` to import another daily CSV
archive into an existing database. See [USAGE.md](USAGE.md) for daemon,
systemd, and logging instructions.

## Automatic updates

Start the daemon in the foreground with:

```sh
uv run python daemon.py
```

It catches up when it starts, then checks every day at 20:00 Nepal time. It
checks calendar dates rather than relying on a fixed market-holiday list. Use
`--at HH:MM` to change the schedule or `--once` to run one catch-up pass and
exit. A user-level systemd unit is provided in `systemd/nepse.service`.

## Data model

| Table | Purpose |
| --- | --- |
| `daily_prices` | Typed daily price observations, unique by trading date and symbol. |
| `completed_days` | Dates with price rows, used to avoid repeat requests. |
| `scrape_runs` | Start/end time, date range, status, and row counts per run. |
| `scrape_events` | Append-only messages for each run and checked date. |
| `day_checks` | Most recent outcome for each attempted date, including failures to retry. |

The price table has indexes for the date-symbol uniqueness check and symbol
history lookups. SQLite database files are local runtime artifacts and are
ignored by Git.

Example query:

```sh
sqlite3 data/nepse.sqlite \
  "SELECT trade_date, symbol, close, volume FROM daily_prices ORDER BY trade_date DESC LIMIT 10;"
```

## Logs and operations

The fixed log file is `logs/nepse-daemon.log`; it rotates at 5 MB and keeps
five backups. Run summaries and date-level outcomes are also stored in SQLite.

```sh
uv run python logs.py --runs
uv run python logs.py --errors
uv run python logs.py --limit 50
tail -f logs/nepse-daemon.log
```

See [USAGE.md](USAGE.md) for starting, stopping, and checking the systemd
service.

## Development

Run the standard-library unit tests with:

```sh
uv run python -m unittest discover -s tests -v
```

The tests use temporary databases and mocked requests; they do not scrape the
live site. Additional development notes are in [CONTRIBUTING.md](CONTRIBUTING.md).

## Repository layout

```text
main.py                 Manual date-range update command
daemon.py               Daily scheduler and catch-up loop
logs.py                 SQLite run and error log viewer
src/data_fetcher.py     ShareSansar request and HTML parsing
src/database.py         SQLite schema, indexes, and CSV import
src/runner.py           Run locking, logging, and update orchestration
systemd/nepse.service   Example user service unit
tests/                  Database, scraper, and daemon tests
data/                   Local SQLite database and optional CSV archive
logs/                   Rotating runtime log files
```

## Data source and scope

The collector reads the public ShareSansar share-price page. Availability and
format depend on that site and the network connection. The project stores
historical price data; it does not provide investment recommendations. Check
the source's terms before redistributing collected data.

No software license is currently included. Choose and add one before granting
others permission to reuse this project.
