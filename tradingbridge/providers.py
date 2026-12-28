"""Where daily prices come from. Add a provider by implementing `fetch`."""

from __future__ import annotations

import time
import zlib
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

import httpx
import numpy as np

from .config import Market

FIELDS = ("open", "high", "low", "close", "adj_close")


class ProviderError(Exception):
    pass


@dataclass
class History:
    """Daily prices in the market's main currency, adjusted for splits.

    `adj_close` is also adjusted for dividends, so its changes are total returns.
    `splits` maps a date to new shares per old share.
    """

    dates: list[str]
    prices: np.ndarray  # one row per date, columns in FIELDS order
    splits: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class YearSales:
    year_end: str
    amount: float
    currency: str


class Provider(Protocol):
    def fetch(self, symbol: str, until: date) -> History: ...

    def fetch_sales(self, symbol: str) -> list[YearSales]:
        """Yearly sales, oldest first. Empty if the source has none for this company."""
        ...


def repair_unit_glitches(prices: np.ndarray) -> np.ndarray:
    """Fix isolated London prices published in pounds instead of pence, or the reverse.

    No real share moves 60-fold against its neighbouring days, so such a value is a unit error.
    """
    out = prices.copy()
    close = prices[:, 3]
    n = len(close)
    for i in range(n):
        lo, hi = max(0, i - 10), min(n, i + 11)
        ref = float(np.median(close[lo:hi]))
        ratio = out[i] / ref
        out[i] = np.where(
            (ratio > 60) & (ratio < 160),
            out[i] / 100,
            np.where((ratio > 1 / 160) & (ratio < 1 / 60), out[i] * 100, out[i]),
        )
    return out


def believable_days(prices: np.ndarray, stale_run: int = 10) -> np.ndarray:
    """Mark days whose prices can be trusted.

    Two faults turn up in free data: a close far outside the day's own high and low, and long
    runs of days with no movement at all, from before a share was really trading in London.
    """
    _, high, low, close, _ = prices.T
    good = (close <= high * 1.02) & (close >= low * 0.98)
    frozen = high == low
    begin = 0
    for i in range(1, len(close) + 1):
        if i == len(close) or frozen[i] != frozen[begin]:
            if frozen[begin] and i - begin >= stale_run:
                good[begin:i] = False
            begin = i
    return good


class YahooProvider:
    """Yahoo Finance's public chart endpoint. No key needed; for personal use only."""

    URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    SALES_URL = (
        "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{symbol}"
    )
    SALES = "annualOperatingRevenue"

    def __init__(self, market: Market, client: httpx.Client | None = None, pause: float = 0.4):
        self.market = market
        self.pause = pause
        self.client = client or httpx.Client(
            timeout=30, headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True
        )

    def fetch(self, symbol: str, until: date) -> History:
        params = {"range": "10y", "interval": "1d", "events": "split"}
        return self.parse(self._get(self.URL, symbol, params), until)

    def fetch_sales(self, symbol: str) -> list[YearSales]:
        params = {
            "symbol": symbol,
            "type": self.SALES,
            "period1": 0,
            "period2": int(time.time()),
            "merge": "false",
            "padTimeSeries": "true",
        }
        return self.parse_sales(self._get(self.SALES_URL, symbol, params))

    def _get(self, url: str, symbol: str, params: dict) -> dict:
        error = "no response"
        for attempt in range(4):
            time.sleep(self.pause * (1 if attempt == 0 else 5 * 2**attempt))
            try:
                response = self.client.get(url.format(symbol=symbol), params=params)
            except httpx.HTTPError as exc:
                error = type(exc).__name__
                continue
            if response.status_code == 200:
                return response.json()
            error = f"HTTP {response.status_code}"
            if response.status_code != 429 and response.status_code < 500:
                break
        raise ProviderError(f"{symbol}: {error}")

    def parse(self, payload: dict, until: date) -> History:
        try:
            result = payload["chart"]["result"][0]
            meta = result["meta"]
            stamps = result["timestamp"]
            quote = result["indicators"]["quote"][0]
            adj = result["indicators"]["adjclose"][0]["adjclose"]
            columns = [quote["open"], quote["high"], quote["low"], quote["close"], adj]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("price data was not in the expected format") from exc
        unit = self.market.quote_units.get(meta.get("currency"))
        if unit is None:
            raise ProviderError(f"{meta.get('symbol')} is priced in {meta.get('currency')}")

        rows: dict[str, list[float]] = {}
        for stamp, *values in zip(stamps, *columns, strict=True):
            day = self._day(stamp)
            if day <= until and all(v is not None and v > 0 for v in values):
                rows[day.isoformat()] = values
        if not rows:
            raise ProviderError(f"{meta.get('symbol')} has no prices")
        splits = {}
        for event in (result.get("events") or {}).get("splits", {}).values():
            if event.get("denominator") and event.get("numerator"):
                day = self._day(event["date"]).isoformat()
                splits[day] = event["numerator"] / event["denominator"]
        dates = sorted(rows)
        prices = np.array([rows[d] for d in dates], dtype=float) * unit
        prices = repair_unit_glitches(prices)
        good = believable_days(prices)
        if not good.any():
            raise ProviderError(f"{meta.get('symbol')} has no usable prices")
        dates = [d for d, ok in zip(dates, good, strict=True) if ok]
        return History(dates, prices[good], splits)

    def parse_sales(self, payload: dict) -> list[YearSales]:
        try:
            years = [
                YearSales(y["asOfDate"], float(y["reportedValue"]["raw"]), y["currencyCode"])
                for series in payload["timeseries"]["result"]
                for y in series.get(self.SALES, [])
                if y and y["periodType"] == "12M"
            ]
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("sales figures were not in the expected format") from exc
        return sorted(years, key=lambda y: y.year_end)

    def _day(self, stamp: int) -> date:
        return datetime.fromtimestamp(stamp, UTC).astimezone(self.market.tz).date()


class DemoProvider:
    """Made-up prices for trying the app offline. They are random and predict nothing."""

    START = date(2017, 1, 2)

    def __init__(self, market: Market):
        self.market = market

    def fetch(self, symbol: str, until: date) -> History:
        days = [
            self.START + timedelta(days=i)
            for i in range((until - self.START).days + 1)
            if self.market.is_trading_day(self.START + timedelta(days=i))
        ]
        n = len(days)
        # Drawing one row per day keeps past prices unchanged as new days are added.
        shared = np.random.default_rng(7).normal(0.0003, 0.008, n)
        rng = np.random.default_rng(zlib.crc32(symbol.encode()))
        is_index = symbol == self.market.benchmark.symbol
        volatility = 0.001 if is_index else rng.uniform(0.008, 0.018)
        first = 8.0 if is_index else float(np.exp(rng.uniform(0.5, 3.5)))
        noise = rng.normal(size=(n, 4))
        # Now and then a share jumps at the opening, as real ones do on news.
        news = np.random.default_rng(zlib.crc32(f"{symbol} news".encode())).random((n, 2))
        jump = np.where(news[:, 0] < 0.01, 0.12 * (news[:, 1] - 0.5), 0) * (not is_index)
        close = first * np.exp(np.cumsum(shared + jump + volatility * noise[:, 0]))
        previous = np.concatenate([[first], close[:-1]])
        open_ = previous * np.exp(jump + volatility * 0.3 * noise[:, 1])
        high = np.maximum(open_, close) * np.exp(volatility * 0.4 * np.abs(noise[:, 2]))
        low = np.minimum(open_, close) * np.exp(-volatility * 0.4 * np.abs(noise[:, 3]))
        prices = np.column_stack([open_, high, low, close, close])
        return History([d.isoformat() for d in days], prices)

    def fetch_sales(self, symbol: str) -> list[YearSales]:
        rng = np.random.default_rng(zlib.crc32(f"{symbol} sales".encode()))
        amounts = 1e8 * np.cumprod(1 + rng.normal(0.12, 0.08, 10))
        return [
            YearSales(f"{self.START.year + i}-12-31", float(a), self.market.currency)
            for i, a in enumerate(amounts)
        ]


def make_provider(name: str, market: Market) -> Provider:
    if name == "yahoo":
        return YahooProvider(market)
    if name == "demo":
        return DemoProvider(market)
    raise ValueError(f"Unknown TB_PROVIDER {name!r}. Use 'yahoo' or 'demo'.")
