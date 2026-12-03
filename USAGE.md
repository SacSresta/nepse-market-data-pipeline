# Operations guide

## Manual updates

Run the most recent ten calendar dates (using Nepal local time for today's
date):

```sh
uv run python main.py
```

Common options:

```sh
uv run python main.py --days 30
uv run python main.py --since 2026-01-01 --until 2026-03-31
uv run python main.py --since 2026-01-01 --workers 4
uv run python main.py --db /path/to/nepse.sqlite
```

The first run imports `data/data_YYYY-MM-DD.csv` files if the database has no
price rows. To import more CSV dates later, pass `--import-csv` and optionally
`--data-dir PATH`. Importing is idempotent: completed dates and duplicate
date-symbol pairs are skipped.

## Daemon

Run one catch-up pass and exit:

```sh
uv run python daemon.py --once
```

Run continuously in the foreground:

```sh
uv run python daemon.py
```

The daemon catches up at startup, then runs daily at 20:00 Nepal time. Change
the run time with `--at HH:MM`; change the recent retry window with
`--lookback-days N`. It checks dates since the last stored market day, recent
dates that have no stored prices, and any dates whose latest request failed.
Closed days are checked again later because the source may publish data after
an initial empty response.

### Run with systemd

`systemd/nepse.service` is a user-service example that assumes the repository
is checked out at `~/nepse`. Copy it into the user systemd directory. If your
checkout is elsewhere, update the `%h/nepse` paths in the copied unit to match
your checkout and virtual environment:

```sh
mkdir -p ~/.config/systemd/user
cp systemd/nepse.service ~/.config/systemd/user/nepse.service
systemctl --user daemon-reload
systemctl --user enable --now nepse.service
systemctl --user status nepse.service
```

To stop or disable it:

```sh
systemctl --user disable --now nepse.service
```

User services generally run while the user systemd manager is active. Configure
systemd lingering on the host if the daemon needs to continue after logout.

## Logs

The fixed file log is `logs/nepse-daemon.log`. It rotates at 5 MB and retains
five backups. Timestamps are UTC.

```sh
tail -f logs/nepse-daemon.log
uv run python logs.py --runs
uv run python logs.py --errors
uv run python logs.py --limit 50
```

Run history is also in SQLite tables `scrape_runs`, `scrape_events`, and
`day_checks`. The command-line viewer opens the database read-only.

For systemd output, use:

```sh
journalctl --user -u nepse.service -f
```

## Database

The default database is `data/nepse.sqlite`. Price records are in
`daily_prices`, uniquely keyed by `(trade_date, symbol)`. The scraper uses the
`completed_days` primary key to skip stored market dates and an index on
`(symbol, trade_date)` for symbol history queries.

Example:

```sh
sqlite3 data/nepse.sqlite \
  "SELECT trade_date, symbol, close FROM daily_prices WHERE symbol='ADBL' ORDER BY trade_date DESC LIMIT 10;"
```

SQLite, CSV, and log files are ignored by Git. Existing CSVs already tracked
in a checkout remain tracked until explicitly removed from Git's index.
