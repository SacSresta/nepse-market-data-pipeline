"""Read recent scraper runs and events from the SQLite audit log."""

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from src.runner import DEFAULT_DATABASE


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--limit", type=int, default=20, help="Number of recent rows (default: 20)")
    parser.add_argument("--runs", action="store_true", help="Show run summaries instead of individual events")
    parser.add_argument("--errors", action="store_true", help="Show only error events")
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be at least one")
    if args.runs and args.errors:
        parser.error("--runs and --errors cannot be combined")
    if not args.db.is_file():
        print(f"No database found at {args.db}", file=sys.stderr)
        return 1

    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        if args.runs:
            rows = database.execute(
                "SELECT id, started_at, status, start_date, end_date, rows_added, dates_failed "
                "FROM scrape_runs ORDER BY id DESC LIMIT ?",
                (args.limit,),
            )
            for run_id, started, status, start, end, added, failed in rows:
                print(f"{started} run={run_id} {status} {start}..{end} new_rows={added} failed_days={failed}")
        else:
            sql = (
                "SELECT occurred_at, level, message FROM scrape_events "
                + ("WHERE level='ERROR' " if args.errors else "")
                + "ORDER BY id DESC LIMIT ?"
            )
            for occurred, level, message in database.execute(sql, (args.limit,)):
                print(f"{occurred} {level} {message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
