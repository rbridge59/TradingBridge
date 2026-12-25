"""Checks on the person rather than the shares: trading habits and the limits they set.

Everything is worked out from the practice trades, so it needs no typing and costs nothing.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

import numpy as np

from . import practice
from .db import get_setting, set_setting
from .panel import Panel
from .practice import Account, Splits, split_factor

DEFAULT_MAX_FALL = 0.15  # of the account's highest value
DEFAULT_MAX_SHARE = 0.15  # of the account in one share; the suggestions start at a tenth
NEAR = 0.7  # warn once this much of the way to the fall limit

SOON = 2  # trading days after a losing sale
MIN_FOR_PATTERN = 3  # examples of each kind before comparing them
MIN_FOR_AVERAGE = 10  # finished sales before judging wins against losses
BIGGER = 1.25  # purchases after losses this much larger than after gains are worth a look


@dataclass
class Buy:
    symbol: str
    date: str
    decided_on: str
    size: float  # fraction of the account
    suggested: bool  # bought at the same opening price as one of the app's ideas


@dataclass
class Sale:
    symbol: str
    date: str
    gain: float  # in pence, after costs, leaving out dividends
    gain_pct: float
    days_late: int | None  # trading days after the app's own sale; negative means before it


# ---- Limits --------------------------------------------------------------------------------


def load_limits(conn: sqlite3.Connection) -> dict:
    return {
        "max_fall": float(get_setting(conn, "limit_max_fall") or DEFAULT_MAX_FALL),
        "max_share": float(get_setting(conn, "limit_max_share") or DEFAULT_MAX_SHARE),
    }


def save_limits(conn: sqlite3.Connection, max_fall: float, max_share: float) -> None:
    set_setting(conn, "limit_max_fall", str(max_fall))
    set_setting(conn, "limit_max_share", str(max_share))


def current_fall(account: Account) -> float:
    """How far the account is below its highest closing value."""
    return 1 - account.equity[-1] / max(account.equity)


def limit_warnings(account: Account, limits: dict, worth: dict[str, float], names) -> list[str]:
    """`worth` is the value of each holding in pence; `names` turns a symbol into a name."""
    out = []
    fall, most = current_fall(account), limits["max_fall"]
    if fall >= most:
        out.append(
            f"Your practice account is {fall:.1%} below its highest value, past the {most:.0%} "
            "limit you set. Stop buying and look at what went wrong first."
        )
    elif fall >= NEAR * most:
        out.append(
            f"Your practice account is {fall:.1%} below its highest value, getting close to the "
            f"{most:.0%} limit you set."
        )
    for symbol, value in sorted(worth.items(), key=lambda item: -item[1]):
        size = value / account.equity[-1]
        if size > limits["max_share"]:
            out.append(
                f"{names(symbol)} is {size:.1%} of your account, above your limit of "
                f"{limits['max_share']:.0%} in one share."
            )
    return out


# ---- Habits --------------------------------------------------------------------------------


def read_trades(
    conn: sqlite3.Connection, panel: Panel, splits: Splits, account: Account
) -> tuple[list[Buy], list[Sale], int]:
    """Purchases, sales, and how many holdings the app has already said to sell."""
    equity = dict(zip(account.dates, account.equity, strict=True))
    ideas: dict[tuple[str, str], sqlite3.Row] = {}
    # Where both methods had the same idea, the price-trend one decides, as on the Today page.
    for row in conn.execute(
        "SELECT * FROM suggestions WHERE entry_date IS NOT NULL ORDER BY source = 'prices'"
    ):
        ideas[row["symbol"], row["entry_date"]] = row

    def days_late(symbol: str, entry_date: str, sold_on: str) -> int | None:
        idea = ideas.get((symbol, entry_date))
        if idea is None:
            return None
        if idea["exit_date"] is None or sold_on < idea["exit_date"]:
            return -1
        return panel.row_from(sold_on) - panel.row_from(idea["exit_date"])

    book = Account(account.started_on, 0, 0.0, 0.0, 0.0, {})
    buys, sales = [], []
    rows = conn.execute(
        "SELECT trades.*, orders.created_at FROM trades JOIN orders ON orders.id = order_id"
        " ORDER BY trades.date, trades.id"
    )
    for trade in rows:
        symbol, day = trade["symbol"], trade["date"]
        position = book.positions.get(symbol)
        entry_date = position.entry_date if position else day
        before = book.realised
        practice.apply_trade(book, trade, split_factor(splits, symbol, day))
        if trade["side"] == "buy":
            size = -trade["cash"] / equity[day]
            suggested = (symbol, day) in ideas
            buys.append(Buy(symbol, day, trade["created_at"][:10], size, suggested))
        else:
            gain = book.realised - before
            late = days_late(symbol, entry_date, day)
            sales.append(Sale(symbol, day, gain, gain / (trade["cash"] - gain), late))
    overdue = sum(
        (days_late(s, p.entry_date, panel.dates[-1]) or 0) > 0 for s, p in book.positions.items()
    )
    return buys, sales, overdue


def _last_sale(sales: list[Sale], buy: Buy) -> Sale | None:
    """The latest sale the person could have known about when they decided to buy."""
    known = [s for s in sales if s.date <= buy.decided_on]
    return known[-1] if known else None


def _times(count: int) -> str:
    return "once" if count == 1 else "twice" if count == 2 else f"{count} times"


def _check(title: str, status: str, text: str) -> dict:
    return {"title": title, "status": status, "text": text}


def _soon_after_loss(panel: Panel, buys: list[Buy], sales: list[Sale]) -> dict:
    title = "Buying again soon after a loss"
    if not any(s.gain < 0 for s in sales):
        return _check(title, "waiting", "This starts after your first sale at a loss.")
    hasty = 0
    for buy in buys:
        last = _last_sale(sales, buy)
        if last and last.gain < 0 and not buy.suggested:
            hasty += panel.row_from(buy.decided_on) - panel.row_from(last.date) <= SOON
    if hasty:
        return _check(
            title,
            "watch",
            f"You did this {_times(hasty)}: a share the app hadn't suggested, ordered within "
            f"{SOON} trading days of selling at a loss. Check it wasn't to win the money back.",
        )
    return _check(
        title,
        "ok",
        f"You haven't ordered a share the app didn't suggest within {SOON} trading days of a loss.",
    )


def _size_after_loss(buys: list[Buy], sales: list[Sale]) -> dict:
    title = "Buying bigger after a loss"
    after: dict[bool, list[float]] = {True: [], False: []}
    for buy in buys:
        last = _last_sale(sales, buy)
        if last:
            after[last.gain < 0].append(buy.size)
    if min(map(len, after.values())) < MIN_FOR_PATTERN:
        return _check(
            title,
            "waiting",
            f"This needs {MIN_FOR_PATTERN} purchases after a loss and {MIN_FOR_PATTERN} after a "
            f"gain. You have {len(after[True])} and {len(after[False])}.",
        )
    loss, gain = float(np.mean(after[True])), float(np.mean(after[False]))
    text = (
        f"After a loss you put {loss:.1%} of the account into the next purchase on average, "
        f"against {gain:.1%} after a gain."
    )
    if loss > BIGGER * gain:
        return _check(title, "watch", f"{text} Betting more to recover makes a bad run worse.")
    return _check(title, "ok", text)


def _buying_plan(buys: list[Buy]) -> dict:
    title = "Buying what the app suggests, when it says"
    if not buys:
        return _check(title, "waiting", "This starts with your first purchase.")
    followed = sum(b.suggested for b in buys)
    text = f"{followed} of your {len(buys)} purchases matched a suggestion on its buying day."
    if followed * 2 >= len(buys):
        return _check(title, "ok", text)
    return _check(
        title,
        "watch",
        f"{text} The rest were your own picks or late, so your results say little about "
        "whether the suggestions work.",
    )


def _selling_plan(sales: list[Sale], overdue: int) -> dict:
    title = "Selling when the app says"
    known = [s.days_late for s in sales if s.days_late is not None]
    if not known and not overdue:
        return _check(title, "waiting", "This starts when you sell a share the app suggested.")
    early, late = sum(d < 0 for d in known), [d for d in known if d > 0]
    parts = [f"{sum(d == 0 for d in known)} of {len(known)} sales were on the day."] * bool(known)
    if early:
        parts.append(f"You sold early {_times(early)}, before the app said to.")
    if late:
        days = float(np.mean(late))
        parts.append(
            f"You sold late {_times(len(late))}, by {days:.0f} trading "
            f"day{'' if round(days) == 1 else 's'} on average."
        )
    if overdue:
        parts.append(
            f"You still hold {overdue} share{'' if overdue == 1 else 's'} the app has already sold."
        )
    return _check(title, "watch" if early or late or overdue else "ok", " ".join(parts))


def _wins_against_losses(sales: list[Sale]) -> dict:
    title = "Size of gains against losses"
    gains = [s.gain_pct for s in sales if s.gain > 0]
    losses = [-s.gain_pct for s in sales if s.gain < 0]
    if len(sales) < MIN_FOR_AVERAGE or not gains or not losses:
        return _check(
            title,
            "waiting",
            f"This needs {MIN_FOR_AVERAGE} finished sales, with gains and losses among them. "
            f"You have {len(sales)}.",
        )
    ratio = float(np.mean(gains) / np.mean(losses))
    needed, won = 1 / (1 + ratio), len(gains) / len(sales)
    text = (
        f"Your average gain is {np.mean(gains):.1%} and your average loss {np.mean(losses):.1%}. "
        f"At that size, you need about {needed:.0%} of sales to make money just to break even. "
        f"So far {won:.0%} have."
    )
    return _check(title, "ok" if won > needed else "watch", text)


def review(conn: sqlite3.Connection, panel: Panel, splits: Splits, account: Account) -> dict:
    buys, sales, overdue = read_trades(conn, panel, splits, account)
    return {
        "purchases": len(buys),
        "sales": len(sales),
        "checks": [
            _soon_after_loss(panel, buys, sales),
            _size_after_loss(buys, sales),
            _buying_plan(buys),
            _selling_plan(sales, overdue),
            _wins_against_losses(sales),
        ],
    }
