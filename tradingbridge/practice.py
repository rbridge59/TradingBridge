"""The practice account: virtual money, orders and holdings.

Cash and holdings are never stored. They are worked out by replaying the trades over the price
history, so splits and dividends are always reflected and the figures cannot drift apart.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from .config import Costs
from .db import get_setting, set_setting
from .panel import Panel, carry_forward
from .strategy import buy_cost, sell_cost

DEFAULT_CASH = 1_000_000  # £10,000 in pence
EPSILON = 1e-6

Splits = dict[str, list[tuple[str, float]]]


class OrderError(Exception):
    """The order can't be accepted; the message is shown to the person."""


def split_factor(splits: Splits, symbol: str, day: str) -> float:
    """How many of today's shares one share held at the end of `day` has become."""
    factor = 1.0
    for split_day, ratio in splits.get(symbol, []):
        if split_day > day:
            factor *= ratio
    return factor


@dataclass
class Position:
    shares: float  # in today's shares
    cost: float  # what the shares still held cost to buy, including fees, in pence
    entry_date: str


@dataclass
class Account:
    started_on: str
    starting_cash: int
    cash: float
    dividends: float
    realised: float
    positions: dict[str, Position]
    dates: list[str] = field(default_factory=list)
    equity: list[float] = field(default_factory=list)


def dividends_per_share(panel: Panel) -> np.ndarray:
    """Dividends implied by the gap between price changes and total returns, on ex-dates."""
    out = np.zeros_like(panel.close)
    ratio = panel.adj / panel.close
    change = 1 - ratio[:-1] / ratio[1:]
    # Below 0.02% is rounding in the published prices rather than a dividend.
    out[1:] = np.where(change > 0.0002, change * panel.close[:-1], 0.0)
    return np.nan_to_num(out)


def reset(conn: sqlite3.Connection, started_on: str, starting_cash: int) -> None:
    conn.execute("DELETE FROM trades")
    conn.execute("DELETE FROM orders")
    set_setting(conn, "account_started_on", started_on)
    set_setting(conn, "account_starting_cash", str(starting_cash))


def ensure_account(conn: sqlite3.Connection, today: str) -> None:
    if get_setting(conn, "account_started_on") is None:
        reset(conn, today, DEFAULT_CASH)


def replay(
    conn: sqlite3.Connection, panel: Panel, splits: Splits, until: str | None = None
) -> Account:
    """Work out the account at the close of `until`, or of the latest day."""
    started_on = get_setting(conn, "account_started_on") or panel.dates[-1]
    starting_cash = int(get_setting(conn, "account_starting_cash") or DEFAULT_CASH)
    account = Account(started_on, starting_cash, float(starting_cash), 0.0, 0.0, {})
    trades = defaultdict(list)
    for trade in conn.execute("SELECT * FROM trades ORDER BY date, id"):
        trades[trade["date"]].append(trade)

    begin = min(panel.row_from(started_on), len(panel.dates) - 1)
    dividends = dividends_per_share(panel)
    close = carry_forward(panel.close, None)
    for t in range(begin, len(panel.dates)):
        day = panel.dates[t]
        if until is not None and day > until:
            break
        for symbol, position in account.positions.items():
            paid = position.shares * dividends[t, panel.index[symbol]] * 100
            account.cash += paid
            account.dividends += paid
        for trade in trades[day]:
            apply_trade(account, trade, split_factor(splits, trade["symbol"], day))
        value = sum(p.shares * close[t, panel.index[s]] * 100 for s, p in account.positions.items())
        account.dates.append(day)
        account.equity.append(account.cash + value)
    return account


def apply_trade(account: Account, trade: sqlite3.Row, factor: float) -> None:
    symbol, shares = trade["symbol"], trade["shares"] * factor
    account.cash += trade["cash"]
    position = account.positions.get(symbol)
    if trade["side"] == "buy":
        if position is None:
            account.positions[symbol] = Position(shares, -trade["cash"], trade["date"])
        else:
            position.shares += shares
            position.cost -= trade["cash"]
    elif position is not None:
        cost = position.cost * min(1.0, shares / position.shares)
        account.realised += trade["cash"] - cost
        position.shares -= shares
        position.cost -= cost
        if position.shares < EPSILON:
            del account.positions[symbol]


def place_order(
    conn: sqlite3.Connection,
    panel: Panel,
    splits: Splits,
    *,
    side: str,
    symbol: str,
    amount: int | None,
    max_price: float | None = None,
    shares: float | None,
    now: str,
    not_before: str,
) -> int:
    if symbol not in panel.index:
        raise OrderError("There are no prices for that share.")
    account = replay(conn, panel, splits)
    pending = conn.execute("SELECT * FROM orders WHERE status = 'pending'").fetchall()
    if side == "buy":
        if amount is None or shares is not None:
            raise OrderError("Say how much money to spend.")
        free = account.cash - sum(o["amount"] for o in pending if o["side"] == "buy")
        if amount > free:
            raise OrderError(f"You have {free / 100:,.2f} free to spend.")
    else:
        if shares is None or amount is not None:
            raise OrderError("Say how many shares to sell.")
        held = account.positions.get(symbol)
        waiting = sum(o["shares"] for o in pending if o["side"] == "sell" and o["symbol"] == symbol)
        if held is None or shares > held.shares - waiting + EPSILON:
            raise OrderError("You don't have that many shares free to sell.")
    cursor = conn.execute(
        "INSERT INTO orders (side, symbol, amount, max_price, shares, created_at, not_before)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (side, symbol, amount, max_price, shares, now, not_before),
    )
    return cursor.lastrowid


def fill_orders(
    conn: sqlite3.Connection, panel: Panel, splits: Splits, costs_of: Callable[[str], Costs]
) -> int:
    """Fill waiting orders at the first opening price after they were placed."""
    due = []
    for order in conn.execute("SELECT * FROM orders WHERE status = 'pending'"):
        j = panel.index.get(order["symbol"])
        t = None if j is None else panel.first_open_from(j, panel.row_from(order["not_before"]))
        if t is not None:
            due.append((t, order["side"] == "buy", order["id"], order, j))
    # In date order, and sales first within a day so their cash can pay for purchases.
    for t, _, _, order, j in sorted(due, key=lambda d: d[:3]):
        day = panel.dates[t]
        factor = split_factor(splits, order["symbol"], day)
        price = float(panel.open[t, j]) * factor  # as quoted on the day
        account = replay(conn, panel, splits, until=day)
        costs = costs_of(order["symbol"])
        placed_on = order["created_at"][:10]
        since_placed = split_factor(splits, order["symbol"], placed_on) / factor
        if order["max_price"] and price > order["max_price"] / since_placed + EPSILON:
            note = f"It opened at {price:,.2f}, above the highest price you'd pay."
            _close_order(conn, order["id"], "rejected", note)
        elif order["side"] == "buy":
            _fill_buy(conn, order, day, price, account, costs)
        else:
            _fill_sell(conn, order, day, price, factor, account, costs, splits)
    return len(due)


def _fill_buy(conn, order, day, price, account, costs) -> None:
    budget = min(order["amount"], account.cash) / 100
    rate = 1 + costs.buy_tax + costs.slippage
    shares = int((budget - costs.commission) / rate / price + EPSILON)
    if shares < 1:
        _close_order(conn, order["id"], "rejected", "The money didn't cover one share plus costs.")
        return
    value = shares * price
    fees = round(buy_cost(costs, value) * 100)
    _record(conn, order, day, shares, price, fees, -round(value * 100) - fees)


def _fill_sell(conn, order, day, price, factor, account, costs, splits) -> None:
    held = account.positions.get(order["symbol"])
    held_then = held.shares / factor if held else 0.0
    # The share count was typed on the day of the order; a split since then changes it.
    wanted = order["shares"] * split_factor(splits, order["symbol"], order["created_at"][:10])
    shares = min(wanted / factor, held_then)
    if shares < EPSILON:
        _close_order(conn, order["id"], "rejected", "You no longer held these shares.")
        return
    value = shares * price
    fees = round(sell_cost(costs, value) * 100)
    _record(conn, order, day, shares, price, fees, round(value * 100) - fees)


def _record(conn, order, day, shares, price, fees, cash) -> None:
    conn.execute(
        "INSERT INTO trades (order_id, side, symbol, date, shares, price, costs, cash)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (order["id"], order["side"], order["symbol"], day, shares, price, fees, cash),
    )
    _close_order(conn, order["id"], "filled", "")


def _close_order(conn, order_id, status, note) -> None:
    conn.execute("UPDATE orders SET status = ?, note = ? WHERE id = ?", (status, note, order_id))
