import pytest
from conftest import advance, weekdays

from tradingbridge.strategy import Backtest, monthly_conditions

SHARES = ["BARC.L", "LLOY.L", "TSCO.L", "VOD.L"]


@pytest.fixture
def flat(provider):
    """Four shares at exactly £10 every day, so only what a test changes makes a gain or loss."""
    for symbol in SHARES:
        provider.fixed[symbol] = {d: (10.0, 10.0, 10.0) for d in weekdays("2026-01-01", 200)}
    return provider.fixed


@pytest.fixture
def trader(service, clock, flat):
    service.refresh()

    class Trader:
        def price(self, symbol, value):
            """The share's price from the next trading day on."""
            today = clock.now.date().isoformat()
            for day in flat[symbol]:
                if day > today:
                    flat[symbol][day] = (value,) * 3

        def buy(self, symbol, amount=1000):
            service.place_order("buy", symbol, amount, None)
            advance(service, clock)

        def sell(self, symbol):
            held = {h["symbol"]: h["shares"] for h in service.portfolio()["holdings"]}
            service.place_order("sell", symbol, None, held[symbol])
            advance(service, clock)

        def round_trip(self, symbol, end, amount=1000):
            self.price(symbol, 10.0)
            self.buy(symbol, amount)
            self.price(symbol, end)
            self.sell(symbol)

        def checks(self):
            keys = ["soon", "bigger", "buying", "selling", "payoff"]
            return dict(zip(keys, service.habits()["checks"], strict=True))

    return Trader()


def suggest(service, symbol, entry, exit_signal=None, exit_date=None):
    """Record an idea that was bought on `entry`, in place of the ones made from demo prices."""
    status = "closed" if exit_date else "open"
    with service.db.connect() as conn:
        conn.execute("DELETE FROM suggestions WHERE symbol = ?", (symbol,))
        conn.execute(
            "INSERT INTO suggestions (symbol, signal_date, signal_close, max_price, stop_pct,"
            " forecast, status, entry_date, exit_signal_date, exit_date)"
            " VALUES (?, '2026-06-01', 10, 11, 0.1, 0.01, ?, ?, ?, ?)",
            (symbol, status, entry, exit_signal, exit_date),
        )


def test_a_new_account_has_nothing_to_judge(trader, service):
    found = service.habits()
    assert {c["status"] for c in found["checks"]} == {"waiting"}
    assert found["warnings"] == [] and found["fall"] == 0


def test_own_pick_soon_after_a_loss_is_flagged(trader):
    trader.round_trip("BARC.L", 9.0)
    assert trader.checks()["soon"]["status"] == "ok"
    trader.buy("LLOY.L")
    assert trader.checks()["soon"]["status"] == "watch"


def test_waiting_after_a_loss_or_following_a_suggestion_is_fine(trader, service, clock):
    trader.round_trip("BARC.L", 9.0)  # sold on Wednesday 3 June
    trader.buy("LLOY.L")
    suggest(service, "LLOY.L", "2026-06-04")
    advance(service, clock, 3)
    trader.buy("TSCO.L")
    assert trader.checks()["soon"]["status"] == "ok"


def test_buying_again_after_a_gain_is_fine(trader):
    trader.round_trip("BARC.L", 9.0)
    trader.round_trip("LLOY.L", 11.0)
    before = trader.checks()["soon"]["text"]
    trader.buy("TSCO.L")
    assert trader.checks()["soon"]["text"] == before


def test_bigger_purchases_after_losses_are_flagged(trader):
    for _ in range(3):
        trader.round_trip("BARC.L", 9.0, 500)  # each follows a gain, apart from the first
        trader.round_trip("LLOY.L", 11.0, 1500)  # each follows a loss
    trader.round_trip("BARC.L", 9.0, 500)
    check = trader.checks()["bigger"]
    assert check["status"] == "watch"
    assert "15." in check["text"] and "5." in check["text"]


def test_sales_are_compared_with_the_app(trader, service, clock):
    trader.buy("BARC.L")  # 2 June
    trader.buy("LLOY.L")  # 3 June
    trader.buy("TSCO.L")  # 4 June
    trader.sell("BARC.L")  # 5 June
    trader.sell("LLOY.L")  # 8 June
    suggest(service, "BARC.L", "2026-06-02", "2026-06-04", "2026-06-05")  # on the day
    suggest(service, "LLOY.L", "2026-06-03", "2026-06-03", "2026-06-04")  # two days late
    suggest(service, "TSCO.L", "2026-06-04")
    checks = trader.checks()
    assert checks["buying"]["status"] == "ok" and "3 of your 3" in checks["buying"]["text"]
    assert "1 of 2 sales were on the day" in checks["selling"]["text"]
    assert "late once, by 2 trading days" in checks["selling"]["text"]
    assert "still hold" not in checks["selling"]["text"]
    suggest(service, "TSCO.L", "2026-06-04", "2026-06-04", "2026-06-05")
    assert "still hold 1 share the app" in trader.checks()["selling"]["text"]
    trader.sell("TSCO.L")
    suggest(service, "TSCO.L", "2026-06-04")
    assert "sold early once" in trader.checks()["selling"]["text"]


def test_gains_against_losses(trader):
    for end in [12.0, 9.5] * 5:
        trader.round_trip("BARC.L", end, 2000)
    check = trader.checks()["payoff"]
    assert check["status"] == "ok" and "So far 50% have" in check["text"]


def test_limits_warn_when_near_and_past(trader, service, clock):
    trader.buy("BARC.L", 5000)
    assert "above your limit of 15%" in service.today()["warnings"][0]
    service.set_limits(0.15, 0.6)
    assert service.today()["warnings"] == []
    trader.price("BARC.L", 7.6)
    advance(service, clock)
    assert "getting close" in service.portfolio()["warnings"][0]
    trader.price("BARC.L", 6.0)
    advance(service, clock)
    assert "past the 15% limit" in service.portfolio()["warnings"][0]
    assert service.habits()["fall"] == pytest.approx(0.2, abs=0.01)


def test_orders_waiting_count_towards_the_share_limit(trader, service):
    trader.buy("BARC.L", 1000)
    held = service.habits()["committed"]["BARC.L"]
    service.place_order("buy", "BARC.L", 700, None)
    assert service.habits()["committed"]["BARC.L"] == pytest.approx(held + 700)


def test_months_are_grouped_by_what_the_tracker_did():
    dates = ["2026-01-30", "2026-02-10", "2026-02-27", "2026-03-31", "2026-04-30", "2026-05-01"]
    test = Backtest(dates, [1, 5, 1.1, 1.1, 0.99, 9], [1, 5, 1.05, 1.05, 0.84, 9], [1.0] * 6)
    rising, flat, falling = monthly_conditions(test)
    assert [g["months"] for g in (rising, flat, falling)] == [1, 1, 1]
    assert rising["strategy"] == pytest.approx(0.1)
    assert flat["benchmark"] == pytest.approx(0)
    assert falling["strategy"] == pytest.approx(-0.1) and falling["benchmark"] < -0.19
