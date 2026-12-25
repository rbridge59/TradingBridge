from datetime import UTC, date, datetime

import httpx
import pytest

from tradingbridge.providers import ProviderError, YahooProvider


def payload(closes, currency="GBp", first_day=1, **events):
    n = len(closes)
    stamps = [int(datetime(2026, 6, first_day + i, 7, tzinfo=UTC).timestamp()) for i in range(n)]
    return {
        "chart": {
            "result": [
                {
                    "meta": {"currency": currency, "symbol": "X.L"},
                    "timestamp": stamps,
                    "events": events,
                    "indicators": {
                        "quote": [{k: closes for k in ("open", "high", "low", "close")}],
                        "adjclose": [{"adjclose": closes}],
                    },
                }
            ]
        }
    }


UNTIL = date(2026, 6, 30)


def test_pence_become_pounds_and_gaps_are_dropped(market):
    history = YahooProvider(market).parse(payload([250.0, None, 300.0]), UNTIL)
    assert history.dates == ["2026-06-01", "2026-06-03"]
    assert history.prices[:, 3].tolist() == [2.5, 3.0]


def test_unfinished_day_is_left_out(market):
    history = YahooProvider(market).parse(payload([250.0, 260.0]), date(2026, 6, 1))
    assert history.dates == ["2026-06-01"]


def test_pounds_mixed_into_pence_are_repaired(market):
    history = YahooProvider(market).parse(payload([250.0, 251.0, 2.52, 253.0, 254.0]), UNTIL)
    assert history.prices[2, 3] == pytest.approx(2.52)


def test_close_outside_the_days_range_is_dropped(market):
    data = payload([250.0, 251.0, 252.0])
    data["chart"]["result"][0]["indicators"]["quote"][0]["close"] = [250.0, 390.0, 252.0]
    assert YahooProvider(market).parse(data, UNTIL).dates == ["2026-06-01", "2026-06-03"]


def test_frozen_prices_before_a_listing_are_dropped(market):
    data = payload([250.0] * 6 + [270.0] * 6 + [180.0, 181.0])
    data["chart"]["result"][0]["indicators"]["quote"][0]["high"] = [270.0] * 12 + [182.0, 183.0]
    data["chart"]["result"][0]["indicators"]["quote"][0]["high"][:6] = [250.0] * 6
    history = YahooProvider(market).parse(data, UNTIL)
    assert history.dates == ["2026-06-13", "2026-06-14"]


def test_splits(market):
    stamp = int(datetime(2026, 6, 2, 7, tzinfo=UTC).timestamp())
    data = payload([1.0, 1.0], splits={"x": {"date": stamp, "numerator": 5, "denominator": 1}})
    assert YahooProvider(market).parse(data, UNTIL).splits == {"2026-06-02": 5.0}


def test_other_currencies_are_refused(market):
    with pytest.raises(ProviderError, match="EUR"):
        YahooProvider(market).parse(payload([1.0], currency="EUR"), UNTIL)


def test_rate_limit_is_retried_then_reported(market):
    calls = []

    def reply(request):
        calls.append(request)
        return httpx.Response(429)

    client = httpx.Client(transport=httpx.MockTransport(reply))
    with pytest.raises(ProviderError, match="429"):
        YahooProvider(market, client, pause=0).fetch("X.L", UNTIL)
    assert len(calls) == 4
