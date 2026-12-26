"""SQLite storage."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from .providers import FIELDS, History, YearSales

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
  symbol TEXT NOT NULL, date TEXT NOT NULL,
  open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL,
  close REAL NOT NULL, adj_close REAL NOT NULL,
  PRIMARY KEY (symbol, date)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS splits (
  symbol TEXT NOT NULL, date TEXT NOT NULL, ratio REAL NOT NULL,
  PRIMARY KEY (symbol, date)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sales (
  symbol TEXT NOT NULL, year_end TEXT NOT NULL, amount REAL NOT NULL, currency TEXT NOT NULL,
  PRIMARY KEY (symbol, year_end)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, expires_at TEXT NOT NULL
) WITHOUT ROWID;

-- Practice trading. Money is in pence/cents. Shares and prices are as they were on the day.
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY, side TEXT NOT NULL CHECK (side IN ('buy', 'sell')),
  symbol TEXT NOT NULL, amount INTEGER, max_price REAL, shares REAL,
  created_at TEXT NOT NULL, not_before TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'filled', 'cancelled', 'rejected')),
  note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL REFERENCES orders(id),
  side TEXT NOT NULL, symbol TEXT NOT NULL, date TEXT NOT NULL,
  shares REAL NOT NULL, price REAL NOT NULL, costs INTEGER NOT NULL, cash INTEGER NOT NULL
);

-- Every suggestion ever made. Rows are never deleted, so the track record can't be tidied up.
CREATE TABLE IF NOT EXISTS suggestions (
  id INTEGER PRIMARY KEY, symbol TEXT NOT NULL, signal_date TEXT NOT NULL,
  signal_close REAL NOT NULL, max_price REAL NOT NULL,
  stop_pct REAL NOT NULL, forecast REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'waiting'
    CHECK (status IN ('waiting', 'open', 'closing', 'closed', 'missed')),
  entry_date TEXT, exit_signal_date TEXT, exit_date TEXT, exit_reason TEXT,
  source TEXT NOT NULL DEFAULT 'prices',  -- or 'claude' or 'emerging'
  study_id INTEGER REFERENCES studies(id)
);

-- Everything Claude has said about a share, kept for the same reason. Cost is in dollars.
CREATE TABLE IF NOT EXISTS studies (
  id INTEGER PRIMARY KEY, review TEXT NOT NULL, symbol TEXT NOT NULL, studied_at TEXT NOT NULL,
  view TEXT, conviction INTEGER, summary TEXT, results_used TEXT,
  reasons TEXT, risks TEXT, sources TEXT, model TEXT, cost REAL, error TEXT,
  UNIQUE (review, symbol)
);
"""

# Columns added since the first version, for databases made before then.
NEW_COLUMNS = {
    "suggestions": {
        "source": "TEXT NOT NULL DEFAULT 'prices'",
        "study_id": "INTEGER REFERENCES studies(id)",
    },
}


class Database:
    def __init__(self, path: Path):
        self.path = path
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            for table, columns in NEW_COLUMNS.items():
                present = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns.items():
                    if name not in present:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """A connection whose changes are all saved together, or not at all on an error."""
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))


def save_history(conn: sqlite3.Connection, symbol: str, history: History) -> None:
    """Replace a share's prices. Splits and dividends restate the past, so all of it is new."""
    conn.execute("DELETE FROM bars WHERE symbol = ?", (symbol,))
    conn.executemany(
        f"INSERT INTO bars (symbol, date, {', '.join(FIELDS)}) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (symbol, day, *map(float, row))
            for day, row in zip(history.dates, history.prices, strict=True)
        ],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO splits VALUES (?, ?, ?)",
        [(symbol, day, ratio) for day, ratio in history.splits.items()],
    )


def load_bars(conn: sqlite3.Connection) -> dict[str, tuple[list[str], np.ndarray]]:
    rows: dict[str, list[tuple]] = {}
    for row in conn.execute(
        f"SELECT symbol, date, {', '.join(FIELDS)} FROM bars ORDER BY symbol, date"
    ):
        rows.setdefault(row[0], []).append(tuple(row)[1:])
    return {
        symbol: ([r[0] for r in items], np.array([r[1:] for r in items], dtype=float))
        for symbol, items in rows.items()
    }


def save_sales(conn: sqlite3.Connection, symbol: str, years: list[YearSales]) -> None:
    """Add new years and corrections. Years the source no longer lists are kept."""
    conn.executemany(
        "INSERT OR REPLACE INTO sales VALUES (?, ?, ?, ?)",
        [(symbol, y.year_end, y.amount, y.currency) for y in years],
    )


def load_sales(conn: sqlite3.Connection) -> dict[str, list[YearSales]]:
    out: dict[str, list[YearSales]] = {}
    for row in conn.execute("SELECT * FROM sales ORDER BY symbol, year_end"):
        years = out.setdefault(row["symbol"], [])
        years.append(YearSales(row["year_end"], row["amount"], row["currency"]))
    return out


def load_splits(conn: sqlite3.Connection) -> dict[str, list[tuple[str, float]]]:
    out: dict[str, list[tuple[str, float]]] = {}
    for row in conn.execute("SELECT * FROM splits ORDER BY symbol, date"):
        out.setdefault(row["symbol"], []).append((row["date"], row["ratio"]))
    return out
