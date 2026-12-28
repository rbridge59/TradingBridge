"""Forecasts, the buy and sell rules, and the backtest.

Forecast: how much each share will beat or lag the average share over the next HORIZON trading
days. It is a ridge regression on where each share ranks on a few well-known price measures, and
it is retrained as time passes using only results that were already known on that day.

The same `exit_reason` and `pick_entries` rules drive the live suggestions and the backtest, so
the backtest tests what the app actually tells people to do.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .config import Costs
from .panel import Panel

HORIZON = 60  # trading days, about three months
SAMPLE_EVERY = 5  # train on one day a week; neighbouring days carry the same information
RETRAIN_EVERY = 20
MIN_TRAINING_DAYS = 100  # sampled days, about two years
SHRINKAGE = 1.0  # halves the fitted effects, because past patterns usually fade

MAX_IDEAS = 10
ENTRY_RANK = 0.90  # buy only from the top 10%
EXIT_RANK = 0.60  # sell once a share falls out of the top 40%
COOL_OFF = 10  # trading days before suggesting a share again after selling it
MIN_STOP, MAX_STOP = 0.08, 0.20
FLAT_MONTH = 0.01  # the tracker moving less than this in a month counts as flat

FEATURES = {
    "momentum_12m": "12-month return, leaving out the latest month",
    "momentum_6m": "6-month return",
    "return_1m": "1-month return",
    "volatility": "how much the price swings day to day",
    "trend": "distance from the 200-day average price",
    "near_high": "closeness to the 12-month high",
}


def _lag_return(adj: np.ndarray, recent: int, old: int) -> np.ndarray:
    out = np.full_like(adj, np.nan)
    out[old:] = adj[old - recent : len(adj) - recent] / adj[: len(adj) - old] - 1
    return out


def _windows(values: np.ndarray, size: int) -> np.ndarray:
    return np.lib.stride_tricks.sliding_window_view(values, size, axis=0)


def _rolling(values: np.ndarray, size: int, fn) -> np.ndarray:
    out = np.full_like(values, np.nan)
    if len(values) >= size:
        out[size - 1 :] = fn(_windows(values, size), axis=-1)
    return out


def compute_features(panel: Panel) -> np.ndarray:
    """Days x shares x features. Blank until a share has a year of prices."""
    adj = np.where(panel.member, panel.adj, np.nan)
    daily = np.full_like(adj, np.nan)
    daily[1:] = np.log(adj[1:] / adj[:-1])
    features = np.stack(
        [
            _lag_return(adj, 21, 252),
            _lag_return(adj, 0, 126),
            _lag_return(adj, 0, 21),
            _rolling(daily, 63, np.std),
            adj / _rolling(adj, 200, np.mean) - 1,
            adj / _rolling(adj, 252, np.max) - 1,
        ],
        axis=-1,
    )
    features[np.isnan(features).any(axis=-1)] = np.nan
    return features


def rank_rows(values: np.ndarray) -> np.ndarray:
    """Rank each day's values from 0 (lowest) to 1 (highest), keeping blanks blank."""
    # Stable, so ties (shares at their 12-month high) do not depend on what else is in the table.
    order = np.argsort(np.argsort(values, axis=1, kind="stable"), axis=1).astype(float)
    count = np.sum(~np.isnan(values), axis=1, keepdims=True)
    order[np.isnan(values)] = np.nan
    return order / np.maximum(count - 1, 1)


def forward_excess(panel: Panel) -> np.ndarray:
    """Return over the HORIZON days after the next close, minus the average share's."""
    adj = np.where(panel.member, panel.adj, np.nan)
    out = np.full_like(adj, np.nan)
    if len(out) > HORIZON + 1:
        out[: -HORIZON - 1] = adj[HORIZON + 1 :] / adj[1:-HORIZON] - 1
    counts = np.sum(~np.isnan(out), axis=1, keepdims=True)
    mean = np.nansum(out, axis=1, keepdims=True) / np.maximum(counts, 1)
    return out - mean


@dataclass
class Forecasts:
    features: np.ndarray
    feature_ranks: np.ndarray  # days x shares x features, 0 to 1
    forecast: np.ndarray  # days x shares; blank before there was enough history to train
    rank: np.ndarray  # the forecast's place among all shares that day, 0 to 1
    top_picks: int  # past top-10% forecasts whose outcome is known
    top_beat_average: float | None  # the fraction of them that beat the average share


def make_forecasts(panel: Panel) -> Forecasts:
    features = compute_features(panel)
    ranks = np.stack([rank_rows(features[:, :, k]) for k in range(len(FEATURES))], axis=-1)
    x_all = ranks - 0.5
    outcome = forward_excess(panel)
    y_all = np.clip(outcome, -0.4, 0.4)
    usable = ~np.isnan(x_all).any(axis=-1) & ~np.isnan(y_all)

    days = len(panel.dates)
    forecast = np.full((days, len(panel.symbols)), np.nan)
    sampled = [t for t in range(0, days, SAMPLE_EVERY) if usable[t].any()]
    coef = None
    for t in range(days):
        if t % RETRAIN_EVERY == 0:
            # A sample's outcome is only known HORIZON + 1 days later.
            known = [s for s in sampled if s + HORIZON + 1 <= t]
            if len(known) >= MIN_TRAINING_DAYS:
                mask = usable[known]
                x, y = x_all[known][mask], y_all[known][mask]
                gram = x.T @ x
                penalty = SHRINKAGE * np.trace(gram) / len(gram)
                coef = np.linalg.solve(gram + penalty * np.eye(len(gram)), x.T @ y)
        if coef is not None:
            forecast[t] = x_all[t] @ coef

    rank = rank_rows(forecast)
    judged = [t for t in sampled if not np.isnan(forecast[t]).all()]
    top = (rank[judged] >= ENTRY_RANK) & ~np.isnan(outcome[judged])
    results = outcome[judged][top]
    return Forecasts(
        features=features,
        feature_ranks=ranks,
        forecast=forecast,
        rank=rank,
        top_picks=len(results),
        top_beat_average=float(np.mean(results > 0)) if len(results) else None,
    )


def typical_daily_range(panel: Panel, j: int, t: int, days: int = 20) -> float:
    """Average gap between a day's high and low, as a fraction of the price."""
    lo = max(0, t - days + 1)
    spread = (panel.high[lo : t + 1, j] - panel.low[lo : t + 1, j]) / panel.close[lo : t + 1, j]
    spread = spread[~np.isnan(spread)]
    return float(spread.mean()) if len(spread) else 0.02


def stop_distance(panel: Panel, j: int, t: int) -> float:
    """How far below its peak a share may fall before selling; wider for jumpier shares."""
    return float(np.clip(5 * typical_daily_range(panel, j, t), MIN_STOP, MAX_STOP))


def max_buy_price(panel: Panel, j: int, t: int) -> float:
    """Above this opening price the suggestion has already run away: skip it."""
    return float(panel.close[t, j] * (1 + typical_daily_range(panel, j, t)))


def stop_price(panel: Panel, j: int, entry_t: int, stop_pct: float, t: int) -> float:
    """The selling level: stop_pct below the best price since buying. It only ever rises."""
    peak = np.nanmax(np.append(panel.close[entry_t : t + 1, j], panel.open[entry_t, j]))
    return float(peak * (1 - stop_pct))


def exit_reason(
    panel: Panel, forecasts: Forecasts, j: int, entry_t: int, stop_pct: float, t: int
) -> str | None:
    if np.isnan(panel.close[t, j]):
        return None  # suspended or missing: there is no price to act on
    if panel.close[t, j] <= stop_price(panel, j, entry_t, stop_pct, t):
        return "stop"
    if forecasts.rank[t, j] < EXIT_RANK:
        return "rank"
    return None


def pick_entries(
    panel: Panel, forecasts: Forecasts, t: int, excluded: set[int], slots: int
) -> list[int]:
    """Best-ranked shares that are forecast to beat the average and are in an uptrend."""
    if slots <= 0:
        return []
    trend = forecasts.features[t, :, list(FEATURES).index("trend")]
    picks = []
    for j in np.argsort(-np.nan_to_num(forecasts.forecast[t], nan=-np.inf)):
        if not forecasts.rank[t, j] >= ENTRY_RANK or not forecasts.forecast[t, j] > 0:
            break
        if int(j) not in excluded and trend[j] > 0 and not np.isnan(panel.open[t, j]):
            picks.append(int(j))
            if len(picks) == slots:
                break
    return picks


def buy_cost(costs: Costs, value: float) -> float:
    """Tax, spread and dealing fee for buying `value` worth of shares."""
    return value * (costs.buy_tax + costs.slippage) + costs.commission


def sell_cost(costs: Costs, value: float) -> float:
    return value * costs.slippage + costs.commission


@dataclass
class Backtest:
    dates: list[str] = field(default_factory=list)
    strategy: list[float] = field(default_factory=list)
    benchmark: list[float] = field(default_factory=list)
    average_share: list[float] = field(default_factory=list)
    trades: list[dict] = field(default_factory=list)  # finished trades


@dataclass
class _Open:
    j: int
    entry_t: int
    stop_pct: float
    units: float  # shares on the total-return basis, so dividends are reinvested
    paid: float
    exiting: str | None = None


def run_backtest(
    panel: Panel, forecasts: Forecasts, costs: Costs, start_cash: float = 10_000
) -> Backtest:
    """Follow every suggestion from the first forecast onwards, trading at the next open."""
    ready = np.flatnonzero(~np.isnan(forecasts.forecast).all(axis=1))
    result = Backtest()
    if len(ready) == 0:
        return result
    start = int(ready[0])
    cash = start_cash
    holdings: list[_Open] = []
    orders: list[tuple[int, float, float]] = []  # share, highest price to pay, stop distance
    sold_at: dict[int, int] = {}
    average = 1.0
    equity = start_cash

    for t in range(start, len(panel.dates)):
        for h in [h for h in holdings if h.exiting and not np.isnan(panel.open[t, h.j])]:
            value = h.units * panel.adj_open[t, h.j]
            received = value - sell_cost(costs, value)
            cash += received
            holdings.remove(h)
            sold_at[h.j] = t
            result.trades.append(
                {
                    "symbol": panel.symbols[h.j],
                    "entry_date": panel.dates[h.entry_t],
                    "exit_date": panel.dates[t],
                    "return": received / h.paid - 1,
                    "benchmark_return": panel.bench_open[t] / panel.bench_open[h.entry_t] - 1,
                    "reason": h.exiting,
                }
            )
        for j, limit, stop_pct in orders:
            budget = min(equity / MAX_IDEAS, cash)
            if np.isnan(panel.open[t, j]) or panel.open[t, j] > limit or budget < 100:
                continue
            value = (budget - costs.commission) / (1 + costs.buy_tax + costs.slippage)
            cash -= budget
            holdings.append(_Open(j, t, stop_pct, value / panel.adj_open[t, j], budget))

        equity = cash + sum(h.units * _last_known(panel.adj, t, h.j) for h in holdings)
        if t > start:
            moves = (panel.adj[t] / panel.adj[t - 1])[panel.member]
            moves = moves[~np.isnan(moves)]
            average *= float(moves.mean()) if len(moves) else 1.0
        result.dates.append(panel.dates[t])
        result.strategy.append(equity / start_cash)
        result.benchmark.append(float(panel.bench[t] / panel.bench[start]))
        result.average_share.append(average)

        for h in holdings:
            h.exiting = h.exiting or exit_reason(panel, forecasts, h.j, h.entry_t, h.stop_pct, t)
        excluded = {h.j for h in holdings}
        excluded |= {j for j, sold in sold_at.items() if t - sold < COOL_OFF}
        staying = sum(1 for h in holdings if not h.exiting)
        orders = [
            (j, max_buy_price(panel, j, t), stop_distance(panel, j, t))
            for j in pick_entries(panel, forecasts, t, excluded, MAX_IDEAS - staying)
        ]
    return result


def _last_known(values: np.ndarray, t: int, j: int) -> float:
    while np.isnan(values[t, j]):
        t -= 1
    return float(values[t, j])


def monthly_conditions(test: Backtest) -> list[dict]:
    """Average month for each curve, split by whether the tracker rose, fell or barely moved."""
    ends = [i for i in range(len(test.dates) - 1) if test.dates[i][:7] != test.dates[i + 1][:7]]
    # Whole months only: from the end of one month to the end of the next.
    curves = np.array([test.strategy, test.benchmark, test.average_share])[:, ends]
    moves = curves[:, 1:] / curves[:, :-1] - 1
    market = moves[1]
    groups = {
        "rising": market > FLAT_MONTH,
        "flat": np.abs(market) <= FLAT_MONTH,
        "falling": market < -FLAT_MONTH,
    }
    return [
        {
            "market": name,
            "months": int(chosen.sum()),
            "strategy": float(moves[0, chosen].mean()),
            "benchmark": float(moves[1, chosen].mean()),
            "average_share": float(moves[2, chosen].mean()),
        }
        for name, chosen in groups.items()
        if chosen.any()
    ]


def curve_stats(curve: list[float]) -> dict | None:
    """Yearly growth, worst fall and total growth of a curve of daily values."""
    if len(curve) < 2:
        return None
    values = np.array(curve)
    years = (len(values) - 1) / 252
    peaks = np.maximum.accumulate(values)
    return {
        "total_return": float(values[-1] / values[0] - 1),
        "yearly_return": float((values[-1] / values[0]) ** (1 / years) - 1),
        "worst_fall": float(np.min(values / peaks - 1)),
    }
