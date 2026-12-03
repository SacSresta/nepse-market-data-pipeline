"""Fetch missing NEPSE daily prices into the SQLite database."""

import argparse
from datetime import date, datetime, timedelta
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from src.runner import DEFAULT_DATABASE, DEFAULT_LOG, run_update


ROOT = Path(__file__).resolve().parent


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=10, help="Calendar days to check (default: 10)")
    parser.add_argument("--since", type=date.fromisoformat, help="Backfill from YYYY-MM-DD")
    parser.add_argument(
        "--until", type=date.fromisoformat,
        default=datetime.now(ZoneInfo("Asia/Kathmandu")).date(),
        help="End date (default: today's date in Nepal)",
    )
    parser.add_argument("--workers", type=int, default=3, help="Concurrent requests (default: 3)")
    parser.add_argument("--db", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data", help="Historical CSV import folder")
    parser.add_argument("--import-csv", action="store_true", help="Import missing dates from historical CSVs")
    args = parser.parse_args(argv)

    if args.days < 1:
        parser.error("--days must be at least one")
    if args.workers < 1:
        parser.error("--workers must be at least one")
    start = args.since or args.until - timedelta(days=args.days - 1)
    if start > args.until:
        parser.error("--since cannot be after --until")

    try:
        outcome = run_update(
            start,
            args.until,
            database_path=args.db,
            archive_dir=args.data_dir,
            workers=args.workers,
            import_csv=args.import_csv,
            trigger="manual",
        )
    except Exception as exc:
        print(f"Update failed: {exc}. Check {DEFAULT_LOG}.", file=sys.stderr)
        return 1

    if outcome.imported is not None:
        imported = outcome.imported
        print(
            f"CSV import: {imported.dates_imported} days, "
            f"{imported.rows_inserted} new rows from {imported.files_scanned} daily files."
        )
    fetched = outcome.fetched

    print(
        f"Finished {start} through {args.until}: {fetched.saved_days} days stored, "
        f"{fetched.rows_added} new rows, {fetched.existing} days already in SQLite, "
        f"{fetched.closed} days without prices. Run #{outcome.run_id}; database: {args.db}; log: {DEFAULT_LOG}"
    )
    for day, error in sorted(fetched.failures.items()):
        print(f"Could not fetch {day}: {error}", file=sys.stderr)
    return 1 if fetched.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
