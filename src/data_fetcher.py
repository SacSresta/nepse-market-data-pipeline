"""Download dated ShareSansar price tables into SQLite without a browser."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, timedelta
from http.cookiejar import CookieJar
import sqlite3
from threading import local
import time
from typing import Callable
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

from bs4 import BeautifulSoup

from src.database import completed_dates, store_day


BASE_URL = "https://www.sharesansar.com/"
PAGE_URL = BASE_URL + "today-share-price"
SEARCH_URL = BASE_URL + "ajaxtodayshareprice"
USER_AGENT = "Mozilla/5.0 (compatible; nepse-price-sync/1.0)"
_thread_state = local()


@dataclass
class FetchResult:
    requested: int
    existing: int = 0
    closed: int = 0
    saved_days: int = 0
    rows_added: int = 0
    failures: dict[str, str] = field(default_factory=dict)


def _session():
    session = getattr(_thread_state, "session", None)
    if session is None:
        opener = build_opener(HTTPCookieProcessor(CookieJar()))
        with opener.open(Request(PAGE_URL, headers={"User-Agent": USER_AGENT}), timeout=30) as response:
            page = BeautifulSoup(response.read(), "html.parser")
        token_input = page.select_one('input[name="_token"]')
        if token_input is None or not token_input.get("value"):
            raise RuntimeError("ShareSansar did not provide a search token")
        session = opener, token_input["value"]
        _thread_state.session = session
    return session


def _fetch_day(day: date) -> list[dict[str, str]] | None:
    opener, token = _session()
    body = urlencode({"_token": token, "sector": "all_sec", "date": day.isoformat()}).encode()
    request = Request(
        SEARCH_URL,
        data=body,
        headers={
            "User-Agent": USER_AGENT,
            "Referer": PAGE_URL,
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    with opener.open(request, timeout=30) as response:
        page = BeautifulSoup(response.read(), "html.parser")

    date_heading = next(
        (heading for heading in page.select("h5") if "As of" in heading.get_text(" ", strip=True)),
        None,
    )
    displayed_date = date_heading.select_one("span") if date_heading else None
    actual_date = displayed_date.get_text(strip=True) if displayed_date else None
    if actual_date != day.isoformat():
        raise RuntimeError(f"requested {day}, but ShareSansar displayed {actual_date or 'no date'}")

    table = page.select_one("table#headFixed")
    if table is None:
        raise RuntimeError(f"ShareSansar returned no price table for {day}")
    columns = [cell.get_text(" ", strip=True) for cell in table.select("thead th")]
    if "Symbol" not in columns:
        raise RuntimeError(f"ShareSansar returned an unexpected price table for {day}")
    symbol_column = columns.index("Symbol")
    rows = []
    for tr in table.select("tbody tr"):
        cells = tr.find_all("td", recursive=False)
        if len(cells) != len(columns):
            continue  # The site's "no data" row spans the entire table.
        row = [cell.get_text(" ", strip=True) for cell in cells]
        if row[symbol_column]:
            rows.append(dict(zip(columns, row)))
    if not rows:
        return None

    return rows


def _fetch_with_retries(day: date, retries: int) -> list[dict[str, str]] | None:
    for attempt in range(retries + 1):
        try:
            return _fetch_day(day)
        except Exception:
            _thread_state.session = None  # Refresh cookies and the search token on retry.
            if attempt == retries:
                raise
            time.sleep(2**attempt)
    return None


def fetch_daily_prices(
    start_date: date,
    end_date: date,
    connection: sqlite3.Connection,
    *,
    workers: int = 3,
    retries: int = 2,
    on_day: Callable[[date, str, int, str | None], None] | None = None,
    progress: bool = True,
) -> FetchResult:
    """Fetch only dates not already marked complete in the database."""
    if start_date > end_date:
        raise ValueError("start_date must not be after end_date")
    if workers < 1:
        raise ValueError("workers must be at least one")

    days = [start_date + timedelta(days=offset) for offset in range((end_date - start_date).days + 1)]
    days.reverse()  # Make the latest prices available first during a long backfill.
    result = FetchResult(requested=len(days))
    done = completed_dates(connection, start_date, end_date)
    pending = [day for day in days if day.isoformat() not in done]
    result.existing = len(days) - len(pending)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_fetch_with_retries, day, retries): day for day in pending}
        for checked, future in enumerate(as_completed(futures), start=1):
            day = futures[future]
            outcome = "stored"
            added = 0
            error = None
            try:
                rows = future.result()
                if rows is None:
                    result.closed += 1
                    outcome = "closed"
                else:
                    added = store_day(connection, day, rows, source="scrape")
                    result.rows_added += added
                    result.saved_days += 1
            except Exception as exc:
                error = str(exc)
                outcome = "failed"
                result.failures[day.isoformat()] = error
            if on_day is not None:
                on_day(day, outcome, added, error)
            if progress and (checked % 10 == 0 or checked == len(pending)):
                print(
                    f"Checked {checked}/{len(pending)} missing dates: "
                    f"{result.saved_days} stored, {result.closed} closed, "
                    f"{len(result.failures)} failed",
                    flush=True,
                )
    return result
