"""Emerging shares: smaller companies whose sales are growing fast.

They come from their own list in the market file. A company counts as growing fast when its yearly
sales have risen by GROWTH a year or more, on average, over up to three years, and rose in the
latest one. The growing ones are then ranked, bought and sold by the same rules as every other
share, except that a company which stops growing fast drops to the bottom of the ranking.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta

import numpy as np

from .config import Market
from .panel import Panel, benchmark_prices
from .providers import YearSales
from .scan import Signals, find_signals
from .strategy import (
    ENTRY_RANK,
    SAMPLE_EVERY,
    Backtest,
    Forecasts,
    forward_excess,
    make_forecasts,
    rank_rows,
    run_backtest,
)

GROWTH = 0.10  # a year
YEARS = 3
REPORT_LAG = timedelta(days=120)  # listed companies have four months to publish yearly results
TOO_OLD = timedelta(days=600)  # by then a newer report is overdue
MIN_GROWING = 20  # with fewer companies than this, a ranking means little


@dataclass(frozen=True)
class Growth:
    average: float  # a year, over `years`
    latest: float
    years: int
    year_end: str

    @property
    def fast(self) -> bool:
        return self.average >= GROWTH and self.latest > 0


def sales_growth(sales: list[YearSales], day: date) -> Growth | None:
    """Growth as it was known on `day`, or None without recent and comparable figures."""
    known = [s for s in sales if date.fromisoformat(s.year_end) + REPORT_LAG <= day]
    known = known[-YEARS - 1 :]
    if len(known) < 2 or date.fromisoformat(known[-1].year_end) + TOO_OLD < day:
        return None
    if min(s.amount for s in known) <= 0 or len({s.currency for s in known}) > 1:
        return None
    first, before, last = known[0], known[-2], known[-1]
    years = len(known) - 1
    return Growth(
        average=(last.amount / first.amount) ** (1 / years) - 1,
        latest=last.amount / before.amount - 1,
        years=years,
        year_end=last.year_end,
    )


@dataclass
class Emerging:
    market: Market
    panel: Panel  # the same rows and columns as the main panel, with this list as its members
    growth: dict[str, Growth]  # the latest figures, by share
    growing: np.ndarray  # days x shares: known to be growing fast
    everyone: Forecasts  # ranked among the whole list
    picks: Forecasts  # ranked among the growing companies; the rest are at the bottom
    backtest: Backtest
    signals: Signals


def growing_fast(panel: Panel, sales: dict[str, list[YearSales]]) -> np.ndarray:
    """Days x shares: was the company known to be growing fast on that day?"""
    out = np.zeros(panel.close.shape, dtype=bool)
    days = [date.fromisoformat(d) for d in panel.dates]
    for symbol, years in sales.items():
        j = panel.index.get(symbol)
        if j is None or not panel.member[j]:
            continue
        # The answer only changes when a report comes out or gets too old.
        changes = {days[0]}
        for s in years:
            end = date.fromisoformat(s.year_end)
            changes |= {end + REPORT_LAG, end + TOO_OLD + timedelta(days=1)}
        for day in sorted(c for c in changes if c >= days[0]):
            growth = sales_growth(years, day)
            out[panel.row_from(day.isoformat()) :, j] = growth is not None and growth.fast
    return out


def rank_growing(panel: Panel, everyone: Forecasts, growing: np.ndarray) -> Forecasts:
    forecast = np.where(growing, everyone.forecast, np.nan)
    forecast[np.sum(~np.isnan(forecast), axis=1) < MIN_GROWING] = np.nan
    rank = rank_rows(forecast)
    # Not growing, or no longer: last place, so it is never bought and is sold if held.
    ranked_day = ~np.isnan(rank).all(axis=1, keepdims=True)
    rank = np.where(np.isnan(rank) & ranked_day & ~np.isnan(everyone.forecast), 0.0, rank)
    outcome = forward_excess(panel)
    judged = np.zeros(rank.shape, dtype=bool)
    judged[::SAMPLE_EVERY] = True
    top = outcome[judged & (rank >= ENTRY_RANK) & ~np.isnan(outcome)]
    return replace(
        everyone,
        forecast=forecast,
        rank=rank,
        top_picks=len(top),
        top_beat_average=float(np.mean(top > 0)) if len(top) else None,
    )


def build_emerging(
    market: Market, panel: Panel, bars: dict, sales: dict[str, list[YearSales]]
) -> Emerging | None:
    listed = {s.symbol for s in market.shares}
    member = np.array([s in listed for s in panel.symbols])
    if not member.any() or market.benchmark.symbol not in bars:
        return None
    bench_open, bench = benchmark_prices(bars[market.benchmark.symbol], panel.dates)
    panel = replace(panel, member=member, bench_open=bench_open, bench=bench)
    growing = growing_fast(panel, sales)
    everyone = make_forecasts(panel)
    picks = rank_growing(panel, everyone, growing)
    today = date.fromisoformat(panel.dates[-1])
    known = {s: sales_growth(years, today) for s, years in sales.items() if s in listed}
    return Emerging(
        market=market,
        panel=panel,
        growth={s: g for s, g in known.items() if g is not None},
        growing=growing,
        everyone=everyone,
        picks=picks,
        backtest=run_backtest(panel, picks, market.costs),
        signals=find_signals(panel, everyone),
    )
