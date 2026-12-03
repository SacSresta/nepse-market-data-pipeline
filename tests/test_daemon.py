"""Checks scheduled catch-up runs and their durable file/database logs."""

from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from daemon import NEPAL, due_date, next_run_at
from src.database import COLUMNS, catchup_start, connect_database
from src.runner import run_update


def price_row(symbol="ADBL"):
    return {"Symbol": symbol, **{name: "1" for name in COLUMNS}}


class DaemonTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.database_path = self.folder / "prices.sqlite"
        self.log_path = self.folder / "logs" / "nepse-daemon.log"
        self.day = date(2026, 9, 29)

    def update(self):
        return run_update(
            self.day,
            self.day,
            database_path=self.database_path,
            archive_dir=self.folder,
            log_path=self.log_path,
            trigger="daemon",
            progress=False,
            workers=1,
        )

    def test_runs_log_to_file_and_database_without_duplicate_prices(self):
        with patch("src.data_fetcher._fetch_with_retries", return_value=[price_row()]) as fetch:
            first = self.update()
            second = self.update()
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(first.fetched.rows_added, 1)
        self.assertEqual(second.fetched.rows_added, 0)
        self.assertIn("stored 1 new rows", self.log_path.read_text(encoding="utf-8"))
        with closing(connect_database(self.database_path)) as database:
            self.assertEqual(database.execute("SELECT count(*) FROM daily_prices").fetchone()[0], 1)
            self.assertEqual(database.execute("SELECT count(*) FROM scrape_runs").fetchone()[0], 2)
            self.assertEqual(
                database.execute("SELECT outcome FROM day_checks WHERE trade_date=?", (self.day.isoformat(),)).fetchone()[0],
                "stored",
            )
            self.assertEqual(
                database.execute("SELECT count(*) FROM scrape_events WHERE trade_date=?", (self.day.isoformat(),)).fetchone()[0],
                1,
            )

    def test_runner_plans_catchup_inside_logged_run(self):
        with patch("src.data_fetcher._fetch_with_retries", return_value=[price_row()]):
            outcome = run_update(
                None,
                self.day,
                database_path=self.database_path,
                archive_dir=self.folder,
                log_path=self.log_path,
                lookback_days=1,
                workers=1,
                trigger="daemon",
                progress=False,
            )
        self.assertEqual(outcome.start, self.day)
        self.assertEqual(outcome.fetched.rows_added, 1)

    def test_failed_day_is_retried_after_lookback_and_cleared(self):
        with patch("src.data_fetcher._fetch_with_retries", side_effect=RuntimeError("network down")):
            result = self.update()
        self.assertEqual(len(result.fetched.failures), 1)
        with closing(connect_database(self.database_path)) as database:
            self.assertEqual(
                database.execute("SELECT status FROM scrape_runs").fetchone()[0], "partial"
            )
            self.assertEqual(catchup_start(database, self.day + timedelta(days=20), 3), self.day)
        with patch("src.data_fetcher._fetch_with_retries", return_value=[price_row()]):
            self.update()
        with closing(connect_database(self.database_path)) as database:
            self.assertEqual(
                database.execute("SELECT outcome FROM day_checks WHERE trade_date=?", (self.day.isoformat(),)).fetchone()[0],
                "stored",
            )
            self.assertGreater(catchup_start(database, self.day + timedelta(days=20), 3), self.day)

    def test_nepal_time_schedule(self):
        morning = datetime(2026, 9, 29, 9, 0, tzinfo=NEPAL)
        evening = datetime(2026, 9, 29, 21, 0, tzinfo=NEPAL)
        run_at = time(20, 0)
        self.assertEqual(due_date(morning, run_at), date(2026, 9, 28))
        self.assertEqual(due_date(evening, run_at), date(2026, 9, 29))
        self.assertEqual(next_run_at(morning, run_at), datetime(2026, 9, 29, 20, 0, tzinfo=NEPAL))
        self.assertEqual(next_run_at(evening, run_at), datetime(2026, 9, 30, 20, 0, tzinfo=NEPAL))


if __name__ == "__main__":
    unittest.main()
