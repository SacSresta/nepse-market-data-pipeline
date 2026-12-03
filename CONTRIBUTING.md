# Contributing

## Set up

Use Python 3.12 and uv:

```sh
uv sync
```

## Before submitting a change

Run the unit tests:

```sh
uv run python -m unittest discover -s tests -v
```

Tests should use temporary SQLite databases and mocked network responses.
Avoid making tests depend on ShareSansar availability or writing into the
checked-in historical archive.

When changing the scraper, keep date verification and the unique
`(trade_date, symbol)` constraint intact. Schema changes should be reflected
in the SQLite setup code and documentation. Do not commit local database,
CSV, log, virtual-environment, or Python cache files.

## Reporting an issue

Include the command used, the date range, the error from the terminal or
`logs/nepse-daemon.log`, and the Python version. Do not attach the SQLite
database unless its contents are appropriate to share.
