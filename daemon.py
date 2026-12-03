"""Keep NEPSE prices current with a daily Nepal-time update and catch-up scans."""

import argparse
from datetime import date, datetime, time, timedelta
from pathlib import Path
import signal
import sys
from threading import Event
from zoneinfo import ZoneInfo

from src.runner import DEFAULT_DATABASE, DEFAULT_LOG, ROOT, run_update


NEPAL = ZoneInfo("Asia/Kathmandu")
DEFAULT_RUN_AT = time(20, 0)


def parse_run_at(value: str) -> time:
    try:
        hour, minute = value.split(":")
        if len(hour) != 2 or len(minute) != 2:
            raise ValueError
        return time(int(hour), int(minute))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected HH:MM in 24-hour Nepal time") from exc


def due_date(now: datetime, run_at: time) -> date:
    """Before today's scheduled run, only request data through yesterday."""
    return now.date() if now.time().replace(tzinfo=None) >= run_at else now.date() - timedelta(days=1)


def next_run_at(now: datetime, run_at: time) -> datetime:
    scheduled = datetime.combine(now.date(), run_at, tzinfo=NEPAL)
    return scheduled if scheduled > now else scheduled + timedelta(days=1)


def run_once(args, *, now: datetime | None = None) -> int:
    now = now or datetime.now(NEPAL)
    end = due_date(now, args.at)
    try:
        outcome = run_update(
            None,
            end,
            database_path=args.db,
            archive_dir=args.data_dir,
            workers=args.workers,
            lookback_days=args.lookback_days,
            trigger="daemon",
            progress=False,
        )
    except Exception as exc:
        print(f"NEPSE daemon update failed: {exc}. Check {DEFAULT_LOG}.", file=sys.stderr)
        return 1
    fetched = outcome.fetched
    print(
        f"Run #{outcome.run_id}: {outcome.start}..{end}; {fetched.rows_added} new rows, "
        f"{len(fetched.failures)} failed dates. Log: {DEFAULT_LOG}",
        flush=True,
    )
    return 1 if fetched.failures else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--at", type=parse_run_at, default=DEFAULT_RUN_AT, help="Daily HH:MM in Nepal (default: 20:00)")
    parser.add_argument("--lookback-days", type=int, default=14, help="Recent dates to recheck (default: 14)")
    parser.add_argument("--workers", type=int, default=3, help="Concurrent requests (default: 3)")
    parser.add_argument("--db", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data", help="Historical CSV import folder")
    parser.add_argument("--once", action="store_true", help="Run one catch-up scan and exit")
    args = parser.parse_args(argv)
    if args.lookback_days < 1:
        parser.error("--lookback-days must be at least one")
    if args.workers < 1:
        parser.error("--workers must be at least one")

    if args.once:
        return run_once(args)

    stopped = Event()

    def stop(_signum, _frame):
        stopped.set()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    # Catch up as soon as the daemon starts; then run at the configured time daily.
    run_once(args)
    while not stopped.is_set():
        now = datetime.now(NEPAL)
        scheduled = next_run_at(now, args.at)
        stopped.wait((scheduled - now).total_seconds())
        if not stopped.is_set():
            run_once(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
