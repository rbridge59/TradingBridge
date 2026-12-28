from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

from conftest import advance


def test_suggestions_run_their_course(service, clock):
    service.refresh()
    first = service.today()["buy"]
    assert 0 < len(first) <= 10
    assert all(b["stop_price"] < b["price"] <= b["max_price"] for b in first)

    seen = {}
    for _ in range(60):
        advance(service, clock)
        live = service.performance()["live"]["picks"]
        assert sum(p["status"] in ("waiting", "open") for p in live) <= 10
        for pick in live:
            key = (pick["symbol"], pick["suggested_on"])
            old = seen.get(key)
            if old and old["status"] in ("closed", "missed"):
                assert old == pick, "a finished suggestion must never change"
            if pick["entry_date"]:
                assert pick["entry_date"] > pick["suggested_on"]
            seen[key] = pick
        assert len(live) == len(seen), "suggestions must never disappear"
    assert any(p["status"] == "closed" and p["return"] is not None for p in seen.values())


def test_refreshing_twice_adds_nothing(service):
    service.refresh()
    before = service.performance()["live"]
    service.refresh()
    assert service.performance()["live"] == before


def test_failed_refresh_keeps_old_prices_and_retries_later(service, clock, provider):
    service.refresh()
    assert not service.refresh_due()
    clock.now = clock.now.replace(day=2)
    provider.down = True
    assert service.refresh_due()
    service.refresh()
    assert service.status()["error"] and service.status()["prices_date"] == "2026-06-01"
    assert not service.refresh_due()
    provider.down = False
    clock.now = clock.now.replace(minute=31)
    assert service.refresh_due()
    service.refresh()
    assert service.status()["error"] is None and service.status()["prices_date"] == "2026-06-02"


def test_share_leaving_the_index_is_still_valued(service, clock):
    service.refresh()
    service.place_order("buy", "BARC.L", 1000, None)
    advance(service, clock)
    del service.shares["BARC.L"]
    object.__setattr__(
        service.market,
        "shares",
        tuple(s for s in service.market.shares if s.symbol != "BARC.L"),
    )
    try:
        advance(service, clock)
        assert service.portfolio()["holdings"][0]["symbol"] == "BARC.L"
        assert "BARC.L" not in {s["symbol"] for s in service.list_shares()}
    finally:
        from tradingbridge.config import load_market

        object.__setattr__(service.market, "shares", load_market("uk").shares)


def test_market_days(market):
    summer = datetime(2026, 7, 3, 16, 0, tzinfo=UTC)  # Friday 17:00 in London
    assert market.last_complete_day(summer).isoformat() == "2026-07-02"
    assert market.last_complete_day(summer.replace(hour=17)).isoformat() == "2026-07-03"
    assert market.next_open_day(summer).isoformat() == "2026-07-06"
    assert market.next_open_day(datetime(2026, 7, 3, 6, 0, tzinfo=UTC)).isoformat() == "2026-07-03"


def test_market_is_closed_on_bank_holidays(market):
    # The closing days London Stock Exchange publishes for 2027 and 2028.
    published = """2027-01-01 2027-03-26 2027-03-29 2027-05-03 2027-05-31 2027-08-30 2027-12-27
        2027-12-28 2028-01-03 2028-04-14 2028-04-17 2028-05-01 2028-05-29 2028-08-28 2028-12-25
        2028-12-26""".split()
    days = [date(2027, 1, 1) + timedelta(days=i) for i in range(731)]
    closed = [d.isoformat() for d in days if d.weekday() < 5 and not market.is_trading_day(d)]
    assert closed == published

    christmas = datetime(2026, 12, 24, 18, 0, tzinfo=UTC)
    assert market.next_open_day(christmas).isoformat() == "2026-12-29"
    boxing_day = datetime(2026, 12, 28, 18, 0, tzinfo=UTC)  # the substitute Monday
    assert market.last_complete_day(boxing_day).isoformat() == "2026-12-24"
    assert market.next_open_day(boxing_day).isoformat() == "2026-12-29"


def test_one_off_closure(market):
    extra = replace(market, extra_holidays=frozenset({date(2027, 5, 10)}))
    friday = datetime(2027, 5, 7, 18, 0, tzinfo=UTC)
    assert market.next_open_day(friday).isoformat() == "2027-05-10"
    assert extra.next_open_day(friday).isoformat() == "2027-05-11"


def test_order_dated_on_a_holiday_can_be_cancelled(service, clock):
    clock.now = datetime(2026, 12, 24, 19, 0, tzinfo=UTC)
    service.refresh()
    order = service.place_order("buy", "BARC.L", 1000, None)
    with service.db.connect() as conn:  # as saved before the app knew about bank holidays
        conn.execute("UPDATE orders SET not_before = '2026-12-25'")
    clock.now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    assert service.cancel_order(order)
