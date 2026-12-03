"""Checks for SQLite import, uniqueness, and completed-day skipping."""

import csv
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.data_fetcher import fetch_daily_prices
from src.database import COLUMNS, completed_dates, connect_database, import_csv_archive, store_day


def price_row(symbol: str) -> dict[str, str]:
    return {"Symbol": symbol, **{name: "1" for name in COLUMNS}}


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.database = connect_database(self.folder / "prices.sqlite")
        self.addCleanup(self.database.close)
        self.day = date(2026, 9, 29)

    def test_unique_date_symbol_and_indexes(self):
        self.assertEqual(store_day(self.database, self.day, [price_row("ADBL")], source="test"), 1)
        self.assertEqual(store_day(self.database, self.day, [price_row("ADBL"), price_row("NABIL")], source="test"), 1)
        self.assertEqual(self.database.execute("SELECT count(*) FROM daily_prices").fetchone()[0], 2)
        self.assertEqual(completed_dates(self.database, self.day, self.day), {self.day.isoformat()})
        indexes = {row[1] for row in self.database.execute("PRAGMA index_list('daily_prices')")}
        self.assertIn("sqlite_autoindex_daily_prices_1", indexes)
        self.assertIn("idx_daily_prices_symbol_date", indexes)

    def test_csv_import_is_idempotent_and_normalizes_date(self):
        file = self.folder / "data_2026-09-29.csv"
        row = {"Date": "2026/09/29", **price_row("ADBL")}
        with file.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=row)
            writer.writeheader()
            writer.writerow(row)
        first = import_csv_archive(self.database, self.folder)
        second = import_csv_archive(self.database, self.folder)
        self.assertEqual((first.dates_imported, first.rows_inserted), (1, 1))
        self.assertEqual((second.dates_imported, second.rows_inserted), (0, 0))
        self.assertEqual(
            self.database.execute("SELECT trade_date FROM daily_prices").fetchone()[0],
            "2026-09-29",
        )

    def test_fetch_skips_completed_day(self):
        with patch("src.data_fetcher._fetch_with_retries", return_value=[price_row("ADBL")]) as fetch:
            first = fetch_daily_prices(self.day, self.day, self.database, workers=1)
            second = fetch_daily_prices(self.day, self.day, self.database, workers=1)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(first.rows_added, 1)
        self.assertEqual(second.existing, 1)


if __name__ == "__main__":
    unittest.main()
