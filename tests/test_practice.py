import pytest
from conftest import advance, weekdays

from tradingbridge.practice import OrderError

ACME = "BARC.L"


@pytest.fixture
def flat(provider):
    """A share at exactly £10, long enough to be on the calendar."""
    days = weekdays("2026-01-01", 160)
    provider.fixed[ACME] = {d: (10.0, 10.0, 10.0) for d in days}
    return provider.fixed[ACME]


def test_buy_fills_at_next_open_with_costs(service, clock, flat):
    service.refresh()
    flat["2026-06-02"] = (8.0, 9.0, 9.0)
    service.place_order("buy", ACME, 1000, None)
    assert service.portfolio()["cash"] == 10_000
    advance(service, clock)
    p = service.portfolio()
    # (1000 - 5) / 1.006 / 8 = 123.6, whole shares only
    assert p["holdings"][0]["shares"] == 123
    costs = round(123 * 8 * 0.006 + 5, 2)
    assert p["trades"][0]["costs"] == costs
    assert p["cash"] == round(10_000 - 123 * 8 - costs, 2)
    assert p["value"] == round(p["cash"] + 123 * 9, 2)


def test_order_placed_during_the_day_waits_for_tomorrow(service, clock, flat):
    service.refresh()
    clock.now = clock.now.replace(day=2, hour=10)
    service.place_order("buy", ACME, 1000, None)
    assert service.portfolio()["orders"][0]["not_before"] == "2026-06-03"
    clock.now = clock.now.replace(hour=19)
    service.refresh()
    assert service.portfolio()["trades"] == []


def test_order_cannot_be_cancelled_after_the_open(service, clock, flat):
    service.refresh()
    first = service.place_order("buy", ACME, 1000, None)
    assert service.cancel_order(first)
    assert not service.cancel_order(first)
    second = service.place_order("buy", ACME, 1000, None)
    clock.now = clock.now.replace(day=2, hour=12)
    with pytest.raises(OrderError):
        service.cancel_order(second)


def test_buy_is_skipped_above_the_highest_price(service, clock, flat):
    service.refresh()
    flat["2026-06-02"] = (11.0, 11.0, 11.0)
    service.place_order("buy", ACME, 1000, None, max_price=10.5)
    advance(service, clock)
    p = service.portfolio()
    assert p["trades"] == [] and p["cash"] == 10_000
    assert "11.00" in p["rejected"][0]["note"]


def test_cannot_overspend_or_oversell(service, clock, flat):
    service.refresh()
    service.place_order("buy", ACME, 6000, None)
    with pytest.raises(OrderError):
        service.place_order("buy", ACME, 6000, None)
    advance(service, clock)
    held = service.portfolio()["holdings"][0]["shares"]
    service.place_order("sell", ACME, None, held)
    with pytest.raises(OrderError):
        service.place_order("sell", ACME, None, 1)


def test_dividend_is_paid_in_cash(service, clock, flat):
    service.refresh()
    service.place_order("buy", ACME, 1000, None)
    advance(service, clock)
    cash = service.portfolio()["cash"]
    # A 50p dividend: the price drops to 9.50, and earlier adjusted prices scale by 0.95.
    for day in flat:
        flat[day] = (10.0, 10.0, 9.5) if day < "2026-06-03" else (9.5, 9.5, 9.5)
    advance(service, clock)
    p = service.portfolio()
    assert p["dividends"] == pytest.approx(98 * 0.5)
    assert p["cash"] == pytest.approx(cash + 49)


def test_split_changes_shares_but_not_value(service, clock, provider, flat):
    service.refresh()
    service.place_order("buy", ACME, 1000, None)
    advance(service, clock)
    before = service.portfolio()
    service.place_order("sell", ACME, None, 50)
    for day in flat:
        if day >= "2026-06-03":
            flat[day] = (5.0, 5.0, 5.0)
    provider.splits[ACME] = {"2026-06-03": 2.0}
    advance(service, clock)
    p = service.portfolio()
    # 98 shares became 196, and the order for 50 old shares sold 100 new ones at £5.
    assert p["holdings"][0]["shares"] == 96
    assert p["trades"][0]["shares"] == 100
    assert p["value"] == pytest.approx(before["value"] - p["trades"][0]["costs"])


def test_reset(service, clock, flat):
    service.refresh()
    service.place_order("buy", ACME, 1000, None)
    advance(service, clock)
    service.reset_account(5000)
    p = service.portfolio()
    assert (p["cash"], p["value"], p["holdings"], p["trades"]) == (5000, 5000, [], [])
