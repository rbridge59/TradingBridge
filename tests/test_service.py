from datetime import UTC, datetime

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
