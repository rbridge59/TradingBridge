"""A daily scan for shares that jumped at the opening or broke out, and a test of whether it helps.

The idea comes from day-trading scanners, which watch every minute. This app only has daily prices,
so the scan runs after the close and the test buys at the next day's opening price.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Costs
from .panel import Panel
from .strategy import FEATURES, Forecasts

GAP = 0.03  # opening this far from the last close counts as a jump
BREAKOUT_GAP = 0.01  # a breakout has to open at least this far up
HOLD_DAYS = (5, 20, 60)  # trading days; all are reported, so none can be picked for looking good


@dataclass
class Signals:
    """Days x shares. Prices are on the total-return basis, so dividends don't look like falls."""

    gap: np.ndarray  # opening price against the close before
    move: np.ndarray  # closing price against the close before
    breakout: np.ndarray  # True where a share broke out
    market_up: np.ndarray  # one value per day: did the tracker close higher?


def find_signals(panel: Panel, forecasts: Forecasts) -> Signals:
    adj = np.where(panel.member, panel.adj, np.nan)
    high = panel.high * adj / panel.close
    traded = ~np.isnan(panel.open)
    gap, move = np.full_like(adj, np.nan), np.full_like(adj, np.nan)
    gap[1:] = np.where(traded[1:], panel.adj_open[1:] / adj[:-1] - 1, np.nan)
    move[1:] = np.where(traded[1:], adj[1:] / adj[:-1] - 1, np.nan)
    trend = forecasts.features[:, :, list(FEATURES).index("trend")]
    breakout = np.zeros(adj.shape, dtype=bool)
    breakout[1:] = (gap[1:] >= BREAKOUT_GAP) & (adj[1:] > high[:-1]) & (trend[:-1] > 0)
    market_up = np.zeros(len(adj), dtype=bool)
    market_up[1:] = panel.bench[1:] > panel.bench[:-1]
    return Signals(gap, move, breakout, market_up)


def past_breakouts(panel: Panel, signals: Signals, costs: Costs) -> list[dict]:
    """What happened after past breakouts, against the average share over the same days.

    Buys at the next opening price and sells at the close `days` later. The dealing fee depends on
    the size of a trade, so it is left out; tax and the spread are included.
    """
    adj = np.where(panel.member, panel.adj, np.nan)
    charge = costs.buy_tax + 2 * costs.slippage
    rows = []
    for days in HOLD_DAYS:
        result = np.full_like(adj, np.nan)
        if len(adj) > days:
            result[:-days] = (
                adj[days:] / np.where(panel.member, panel.adj_open, np.nan)[1 : len(adj) - days + 1]
                - 1
            )
        counts = np.sum(~np.isnan(result), axis=1, keepdims=True)
        average = np.nansum(result, axis=1, keepdims=True) / np.maximum(counts, 1)
        known = signals.breakout & ~np.isnan(result)
        for filtered in (False, True):
            chosen = known & signals.market_up[:, None] if filtered else known
            if not chosen.any():
                continue
            gains = result[chosen]
            others = np.broadcast_to(average, result.shape)[chosen]
            rows.append(
                {
                    "days": days,
                    "market_up_only": filtered,
                    "count": int(chosen.sum()),
                    "return": float(gains.mean() - charge),
                    "average_share": float(others.mean()),
                    "beat_average": float((gains - charge > others).mean()),
                }
            )
    return rows
