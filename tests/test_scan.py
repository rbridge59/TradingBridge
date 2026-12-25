from datetime import date

import numpy as np
import pytest
from test_strategy import panel_from

from tradingbridge.config import Costs
from tradingbridge.providers import DemoProvider
from tradingbridge.scan import find_signals, past_breakouts
from tradingbridge.strategy import make_forecasts


@pytest.fixture(scope="module")
def panel(market):
    return panel_from(market, DemoProvider(market), date(2026, 6, 1))


def test_breakouts_follow_the_rule(panel):
    forecasts = make_forecasts(panel)
    signals = find_signals(panel, forecasts)
    found = np.argwhere(signals.breakout)
    assert len(found) > 100
    for t, j in found:
        assert panel.open[t, j] >= panel.close[t - 1, j] * 1.0099
        assert panel.close[t, j] > panel.high[t - 1, j]
        assert panel.close[t - 1, j] > panel.close[t - 200 : t, j].mean()


def test_a_dividend_is_not_a_jump(market):
    class PaysOut(DemoProvider):
        def fetch(self, symbol, until):
            history = super().fetch(symbol, until)
            if symbol == "BARC.L":
                history.prices[:, :4] = 10
                history.prices[-1, :4] = 9  # a dividend of 1, so the total return is nil
                history.prices[:, 4] = 9
            return history

    panel = panel_from(market, PaysOut(market), date(2026, 6, 1))
    signals = find_signals(panel, make_forecasts(panel))
    assert signals.gap[-1, panel.index["BARC.L"]] == pytest.approx(0)


def test_past_results_by_hand(panel):
    signals = find_signals(panel, make_forecasts(panel))
    t, j = map(int, np.argwhere(signals.breakout[:-10])[0])
    signals.breakout[:] = False
    signals.breakout[t, j] = True
    signals.market_up[t] = False
    rows = past_breakouts(panel, signals, Costs(0.005, 0.001, 5))
    assert [(r["days"], r["market_up_only"], r["count"]) for r in rows] == [
        (5, False, 1),
        (20, False, 1),
        (60, False, 1),
    ]
    each = panel.close[t + 5] / panel.open[t + 1] - 1
    assert rows[0]["return"] == pytest.approx(each[j] - 0.007)
    assert rows[0]["average_share"] == pytest.approx(each[panel.member].mean())


def test_random_breakouts_show_no_edge(panel):
    signals = find_signals(panel, make_forecasts(panel))
    for row in past_breakouts(panel, signals, Costs(0, 0, 0)):
        assert abs(row["return"] - row["average_share"]) < 0.02


def test_scan_marks_what_you_hold(service, clock):
    from conftest import advance

    service.refresh()
    service.place_order("buy", "BARC.L", 1000, None)
    advance(service, clock)
    service.snapshot.signals.gap[-1, service.snapshot.panel.index["BARC.L"]] = -0.5
    first = service.scan()["gaps"][0]
    assert (first["symbol"], first["held"], first["gap"]) == ("BARC.L", True, -0.5)


def test_tradingview_links(market):
    def link(symbol):
        return market.chart_link(symbol).removeprefix("https://www.tradingview.com/symbols/")

    assert [link(s) for s in ("BARC.L", "BP.L", "BT-A.L")] == ["LSE-BARC/", "LSE-BP./", "LSE-BT.A/"]
