from datetime import date

import numpy as np
import pytest

from tradingbridge.config import Costs
from tradingbridge.panel import build_panel
from tradingbridge.providers import DemoProvider
from tradingbridge.strategy import make_forecasts, run_backtest

FREE = Costs(0, 0, 0)


def panel_from(market, provider, until):
    symbols = [market.benchmark.symbol, *(s.symbol for s in market.shares)]
    bars = {s: (h.dates, h.prices) for s in symbols if (h := provider.fetch(s, until))}
    return build_panel(market, bars)


@pytest.fixture(scope="module")
def panel(market):
    return panel_from(market, DemoProvider(market), date(2026, 6, 1))


def test_forecasts_and_trades_never_use_later_prices(market, panel):
    """Hiding the last six months must not change anything decided before then."""
    shorter = panel_from(market, DemoProvider(market), date(2025, 12, 1))
    n = len(shorter.dates)
    full, cut = make_forecasts(panel), make_forecasts(shorter)
    np.testing.assert_allclose(full.forecast[:n], cut.forecast)
    a = run_backtest(panel, full, market.costs)
    b = run_backtest(shorter, cut, market.costs)
    np.testing.assert_allclose(a.strategy[: len(b.strategy)], b.strategy)
    assert a.trades[: len(b.trades)] == b.trades


def test_random_prices_show_no_skill(panel):
    """If this ever finds an edge in random prices, information is leaking from the future."""
    assert 0.44 < make_forecasts(panel).top_beat_average < 0.56


def test_a_real_pattern_is_found(market):
    class Persistent(DemoProvider):
        def fetch(self, symbol, until):
            history = super().fetch(symbol, until)
            index = [s.symbol for s in market.shares].index(symbol) if symbol != "ISF.L" else 50
            drift = np.exp((index - 50) / 50 * 0.001 * np.arange(len(history.dates)))
            history.prices *= drift[:, None]
            return history

    panel = panel_from(market, Persistent(market), date(2026, 6, 1))
    forecasts = make_forecasts(panel)
    result = run_backtest(panel, forecasts, FREE)
    assert forecasts.top_beat_average > 0.6
    assert result.strategy[-1] > result.average_share[-1]


def test_costs_reduce_the_result(market, panel):
    forecasts = make_forecasts(panel)
    free = run_backtest(panel, forecasts, FREE)
    charged = run_backtest(panel, forecasts, market.costs)
    assert charged.strategy[-1] < free.strategy[-1]
