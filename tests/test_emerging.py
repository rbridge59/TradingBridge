from dataclasses import replace
from datetime import date

import numpy as np
import pytest
from conftest import advance

from tradingbridge.config import load_market
from tradingbridge.emerging import MIN_GROWING, sales_growth
from tradingbridge.providers import ProviderError, YahooProvider, YearSales


def sales(*amounts, start=2020, currency="GBP"):
    return [YearSales(f"{start + i}-12-31", a, currency) for i, a in enumerate(amounts)]


def test_growth_by_hand():
    growth = sales_growth(sales(50, 100, 110, 121, 133.1), date(2025, 6, 1))
    assert growth.years == 3 and growth.year_end == "2024-12-31"
    assert growth.average == pytest.approx(0.10) and growth.latest == pytest.approx(0.10)


def test_fast_needs_the_average_and_the_latest_year():
    day = date(2023, 6, 1)
    assert sales_growth(sales(100, 120, 144), day).fast
    assert not sales_growth(sales(100, 160, 155), day).fast  # shrank in the latest year
    assert not sales_growth(sales(100, 101, 115), day).fast  # one good year isn't enough


def test_results_count_only_once_they_could_be_known():
    years = sales(100, 120, 90)
    assert sales_growth(years, date(2023, 4, 29)).year_end == "2021-12-31"
    assert sales_growth(years, date(2023, 4, 30)).year_end == "2022-12-31"
    assert sales_growth(years, date(2024, 8, 22)) is not None
    assert sales_growth(years, date(2024, 8, 24)) is None  # overdue


def test_figures_that_cannot_be_compared_are_not_used():
    day = date(2022, 6, 1)
    assert sales_growth(sales(100), day) is None
    assert sales_growth(sales(0, 100), day) is None
    mixed = [*sales(100), *sales(150, start=2021, currency="USD")]
    assert sales_growth(mixed, day) is None


def test_lists_do_not_overlap():
    market = load_market("uk")
    main = {s.symbol for s in market.shares}
    smaller = [s.symbol for s in market.emerging.shares]
    assert len(set(smaller)) == len(smaller) > 100 and not main & set(smaller)
    assert market.emerging.costs.slippage > market.costs.slippage


def test_only_growing_companies_are_suggested(service):
    service.refresh()
    found = service.snapshot.emerging
    page, today = service.emerging(), service.today()
    growing = {s["symbol"] for s in page["shares"]}
    assert len(growing) == page["growing"] >= MIN_GROWING
    assert 0 < len(today["emerging"]["buy"]) <= 10
    assert {b["symbol"] for b in today["emerging"]["buy"]} <= growing
    assert "Sales grew" in today["emerging"]["buy"][0]["reasons"][0]
    assert not {b["symbol"] for b in today["buy"]} & service._smaller
    for trade in found.backtest.trades:
        t = found.panel.date_index[trade["entry_date"]]
        assert found.growing[t - 1, found.panel.index[trade["symbol"]]]


def test_the_main_list_is_unchanged_by_the_smaller_one(service, tmp_path, provider, clock, market):
    from tradingbridge.service import NotAvailable, Service

    folder = tmp_path / "alone"
    folder.mkdir()
    alone = replace(service.settings, market=replace(market, emerging=None), data_dir=folder)
    other = Service(alone, provider, clock)
    service.refresh()
    other.refresh()
    assert other.today()["emerging"] is None and other.performance()["emerging"] is None
    with pytest.raises(NotAvailable):
        other.emerging()
    ours, theirs = service.snapshot.backtest, other.snapshot.backtest
    assert ours.strategy == pytest.approx(theirs.strategy)
    assert [t["symbol"] for t in ours.trades] == [t["symbol"] for t in theirs.trades]
    assert [b["symbol"] for b in service.today()["buy"]] == [
        b["symbol"] for b in other.today()["buy"]
    ]


def test_a_company_that_stops_growing_is_sold(service, clock, provider):
    service.refresh()
    idea = service.today()["emerging"]["buy"][0]
    service.place_order("buy", idea["symbol"], 1000, None)
    advance(service, clock)
    trade = service.portfolio()["trades"][0]
    assert trade["costs"] == pytest.approx(trade["shares"] * trade["price"] * 0.0075 + 5, abs=0.01)
    assert service.portfolio()["holdings"][0]["advice"] == "hold"

    with service.db.connect() as conn:
        conn.execute(
            "UPDATE sales SET amount = 1 WHERE symbol = ? AND year_end = '2025-12-31'",
            (idea["symbol"],),
        )
    advance(service, clock)
    holding = service.portfolio()["holdings"][0]
    assert holding["advice"] == "sell" and "no longer growing fast" in holding["advice_reason"]
    pick = next(
        p
        for p in service.performance()["emerging"]["live"]["picks"]
        if p["symbol"] == idea["symbol"]
    )
    assert pick["status"] == "closing"


def test_sales_are_checked_weekly_and_kept_when_the_source_fails(service, clock, provider):
    asked = []

    def fetch(symbol):
        asked.append(symbol)
        raise ProviderError(f"{symbol}: HTTP 500")

    service.refresh()
    before = service.emerging()["growing"]
    provider.fetch_sales = fetch
    advance(service, clock)
    assert asked == []
    advance(service, clock, 5)
    assert len(asked) >= 8 and service.emerging()["growing"] == before
    assert service.status()["error"] is None


def test_held_smaller_shares_that_jump_are_listed(service, clock):
    service.refresh()
    symbol = service.today()["emerging"]["buy"][0]["symbol"]
    j = service.snapshot.panel.index[symbol]
    service.snapshot.emerging.signals.gap[-1, j] = -0.5
    assert symbol not in {g["symbol"] for g in service.scan()["gaps"]}
    service.place_order("buy", symbol, 1000, None)
    advance(service, clock)
    service.snapshot.emerging.signals.gap[-1, j] = -0.5
    first = service.scan()["gaps"][0]
    assert (first["symbol"], first["held"], first["gap"]) == (symbol, True, -0.5)


def test_yahoo_sales(market):
    def year(end, amount, period="12M"):
        return {
            "asOfDate": end,
            "periodType": period,
            "currencyCode": "USD",
            "reportedValue": {"raw": amount},
        }

    series = [None, year("2025-12-31", 12), year("2024-12-31", 10), year("2025-06-30", 5, "6M")]
    payload = {"timeseries": {"result": [{"meta": {}, "annualOperatingRevenue": series}]}}
    yahoo = YahooProvider(market)
    assert yahoo.parse_sales(payload) == [
        YearSales("2024-12-31", 10, "USD"),
        YearSales("2025-12-31", 12, "USD"),
    ]
    assert yahoo.parse_sales({"timeseries": {"result": [{"meta": {}}]}}) == []
    with pytest.raises(ProviderError):
        yahoo.parse_sales({"chart": {}})


def test_rank_puts_everyone_else_last(service):
    service.refresh()
    found = service.snapshot.emerging
    others = found.panel.member & ~found.growing[-1]
    assert np.all(found.picks.rank[-1, others] == 0)
    assert np.nanmax(found.picks.rank[-1]) == 1
