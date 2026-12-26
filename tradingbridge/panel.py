"""All shares' prices lined up on one calendar: one row per trading day, one column per share."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

import numpy as np

from .config import Market
from .providers import FIELDS

MAX_GAP = 5  # trading days a missing price may be carried forward


@dataclass
class Panel:
    dates: list[str]
    symbols: list[str]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray  # carried over gaps of up to MAX_GAP days
    adj: np.ndarray  # total-return close, carried forward the same way
    bench_open: np.ndarray  # total-return basis
    bench: np.ndarray
    member: np.ndarray  # False for shares outside the list being ranked

    @cached_property
    def index(self) -> dict[str, int]:
        return {s: j for j, s in enumerate(self.symbols)}

    @cached_property
    def date_index(self) -> dict[str, int]:
        return {d: t for t, d in enumerate(self.dates)}

    @cached_property
    def adj_open(self) -> np.ndarray:
        """Opening price on the total-return basis, blank on days the share did not trade."""
        return self.open * self.adj / self.close

    def first_open_from(self, j: int, t: int) -> int | None:
        """First day at or after row t on which share j has an opening price."""
        hits = np.flatnonzero(~np.isnan(self.open[t:, j]))
        return t + int(hits[0]) if len(hits) else None

    def row_after(self, day: str) -> int:
        """Row of the first date later than `day`; len(dates) if there is none yet."""
        return int(np.searchsorted(self.dates, day, side="right"))

    def row_from(self, day: str) -> int:
        """Row of the first date at or after `day`; len(dates) if there is none yet."""
        return int(np.searchsorted(self.dates, day, side="left"))


def carry_forward(values: np.ndarray, limit: int | None = MAX_GAP) -> np.ndarray:
    rows = np.arange(len(values))[:, None]
    last = np.maximum.accumulate(np.where(np.isnan(values), -1, rows), axis=0)
    out = np.take_along_axis(values, np.maximum(last, 0), axis=0)
    too_old = last < 0
    if limit is not None:
        too_old |= rows - last > limit
    return np.where(too_old, np.nan, out)


def benchmark_prices(
    bars: tuple[list[str], np.ndarray], dates: list[str]
) -> tuple[np.ndarray, np.ndarray]:
    """A tracker fund's opening and closing prices on `dates`, with dividends reinvested."""
    position = {d: t for t, d in enumerate(dates)}
    close = np.full((len(dates), 1), np.nan)
    opening = np.full(len(dates), np.nan)
    for day, row in zip(*bars, strict=True):
        if day in position:
            close[position[day]] = row[4]
            opening[position[day]] = row[0] * row[4] / row[3]
    close = carry_forward(close, None)[:, 0]
    return np.where(np.isnan(opening), close, opening), close


def build_panel(market: Market, bars: dict[str, tuple[list[str], np.ndarray]]) -> Panel | None:
    members = [s.symbol for s in market.shares if s.symbol in bars]
    trackers = {m.benchmark.symbol for m in (market, market.emerging) if m}
    former = sorted(set(bars) - set(members) - trackers)
    symbols = members + former
    if not members or market.benchmark.symbol not in bars:
        return None
    all_dates = sorted({d for s in symbols for d in bars[s][0]})
    position = {d: t for t, d in enumerate(all_dates)}
    cube = np.full((len(all_dates), len(symbols), len(FIELDS)), np.nan)
    listed = np.zeros(len(all_dates))
    for j, symbol in enumerate(symbols):
        dates, prices = bars[symbol]
        cube[[position[d] for d in dates], j] = prices
        listed[position[dates[0]] :] += 1

    # A day counts once at least half of the listed shares have prices for it.
    traded = np.sum(~np.isnan(cube[:, :, 3]), axis=1)
    keep = traded >= listed / 2
    dates = [d for d, k in zip(all_dates, keep, strict=True) if k]
    cube = cube[keep]

    bench_open, bench = benchmark_prices(bars[market.benchmark.symbol], dates)
    return Panel(
        dates=dates,
        symbols=symbols,
        open=cube[:, :, 0],
        high=cube[:, :, 1],
        low=cube[:, :, 2],
        close=carry_forward(cube[:, :, 3]),
        adj=carry_forward(cube[:, :, 4]),
        bench_open=bench_open,
        bench=bench,
        member=np.arange(len(symbols)) < len(members),
    )
