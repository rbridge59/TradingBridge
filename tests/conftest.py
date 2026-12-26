from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from tradingbridge.config import Settings, load_market
from tradingbridge.providers import DemoProvider, History
from tradingbridge.service import Service


class Clock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class FakeProvider(DemoProvider):
    """Demo prices, with chosen shares replaced by exact ones."""

    START = date(2022, 1, 3)  # just long enough for forecasts, to keep tests quick

    def __init__(self, market):
        super().__init__(market)
        self.fixed: dict[str, dict[str, tuple]] = {}
        self.splits: dict[str, dict[str, float]] = {}
        self.down = False

    def fetch(self, symbol: str, until: date) -> History:
        from tradingbridge.providers import ProviderError

        if self.down:
            raise ProviderError(f"{symbol}: HTTP 429")
        if symbol not in self.fixed:
            return super().fetch(symbol, until)
        rows = {d: r for d, r in self.fixed[symbol].items() if d <= until.isoformat()}
        prices = np.array([[o, max(o, c), min(o, c), c, a] for o, c, a in rows.values()])
        splits = {d: r for d, r in self.splits.get(symbol, {}).items() if d <= until.isoformat()}
        for day, ratio in splits.items():
            prices[[d < day for d in rows]] /= ratio
        return History(list(rows), prices, splits)


@pytest.fixture(scope="session")
def market():
    full = load_market("uk")
    # Fewer smaller companies than the real list, to keep tests quick.
    return replace(full, emerging=replace(full.emerging, shares=full.emerging.shares[:45]))


@pytest.fixture
def clock():
    return Clock(datetime(2026, 6, 1, 19, 0, tzinfo=UTC))  # Monday, after the close


@pytest.fixture
def provider(market):
    return FakeProvider(market)


@pytest.fixture
def service(tmp_path, market, provider, clock):
    settings = Settings(market, "demo", tmp_path, "secret", auto_refresh=False)
    return Service(settings, provider, clock)


def weekdays(start: str, count: int) -> list[str]:
    day, out = date.fromisoformat(start), []
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def advance(service: Service, clock: Clock, days: int = 1) -> None:
    for _ in range(days):
        clock.now += timedelta(days=1)
        while clock.now.weekday() >= 5:
            clock.now += timedelta(days=1)
        service.refresh()
