"""Settings from environment variables, and the market definition files."""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .holidays import CALENDARS

MARKETS_DIR = Path(__file__).parent / "markets"


@dataclass(frozen=True)
class Costs:
    buy_tax: float  # fraction of the purchase, e.g. UK stamp duty reserve tax
    slippage: float  # fraction lost to the bid/offer spread on every trade
    commission: float  # flat dealing fee per trade, in the market's currency


@dataclass(frozen=True)
class Share:
    symbol: str
    name: str
    sector: str


@dataclass(frozen=True)
class Market:
    id: str
    name: str
    members_as_of: str
    currency: str
    currency_symbol: str
    quote_units: dict[str, float]
    tz: ZoneInfo
    open_time: time
    data_ready_time: time
    chart_url: str  # with {ticker} to fill in; empty if there is no chart site
    benchmark: Share
    costs: Costs
    shares: tuple[Share, ...]
    holidays: str = ""  # a name in holidays.CALENDARS; empty means only weekends are closed
    extra_holidays: frozenset[date] = frozenset()  # one-off closures, such as a coronation
    emerging: Market | None = None  # smaller companies, with their own tracker fund and costs

    def chart_link(self, symbol: str) -> str | None:
        """The share's page on TradingView, which writes London's short tickers with a dot."""
        if not self.chart_url:
            return None
        ticker = symbol.rsplit(".", 1)[0].replace("-", ".")
        if self.id == "uk" and len(ticker) <= 2:
            ticker += "."
        return self.chart_url.format(ticker=ticker)

    def is_trading_day(self, day: date) -> bool:
        if day.weekday() >= 5 or day in self.extra_holidays:
            return False
        return not self.holidays or day not in CALENDARS[self.holidays](day.year)

    def first_trading_day(self, day: date) -> date:
        """`day` itself if the market opens then, or the next day it does."""
        while not self.is_trading_day(day):
            day += timedelta(days=1)
        return day

    def last_complete_day(self, now: datetime) -> date:
        """The latest trading day whose closing prices should be published by `now`."""
        local = now.astimezone(self.tz)
        day = local.date()
        if local.time() < self.data_ready_time:
            day -= timedelta(days=1)
        while not self.is_trading_day(day):
            day -= timedelta(days=1)
        return day

    def next_open_day(self, now: datetime) -> date:
        """The earliest day an order placed at `now` could trade at the opening price."""
        local = now.astimezone(self.tz)
        day = local.date()
        if local.time() >= self.open_time:
            day += timedelta(days=1)
        return self.first_trading_day(day)


def load_market(market_id: str, commission: float | None = None) -> Market:
    path = MARKETS_DIR / f"{market_id}.json"
    if not path.is_file():
        available = ", ".join(sorted(p.stem for p in MARKETS_DIR.glob("*.json")))
        raise ValueError(f"Unknown market {market_id!r}. Available: {available}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    costs = raw["costs"]
    if commission is not None:
        costs["commission"] = commission
    market = Market(
        id=raw["id"],
        name=raw["name"],
        members_as_of=raw["members_as_of"],
        currency=raw["currency"],
        currency_symbol=raw["currency_symbol"],
        quote_units=raw["quote_units"],
        tz=ZoneInfo(raw["timezone"]),
        open_time=time.fromisoformat(raw["open_time"]),
        data_ready_time=time.fromisoformat(raw["data_ready_time"]),
        chart_url=raw.get("chart_url", ""),
        holidays=raw.get("holidays", ""),
        extra_holidays=frozenset(map(date.fromisoformat, raw.get("extra_holidays", []))),
        benchmark=Share(raw["benchmark"]["symbol"], raw["benchmark"]["name"], "Benchmark"),
        costs=Costs(**costs),
        shares=tuple(Share(**s) for s in raw["shares"]),
    )
    if smaller := raw.get("emerging"):
        emerging = replace(
            market,
            name=smaller["name"],
            members_as_of=smaller["members_as_of"],
            benchmark=Share(**smaller["benchmark"], sector="Benchmark"),
            costs=replace(market.costs, slippage=smaller["slippage"]),
            shares=tuple(Share(**s) for s in smaller["shares"]),
        )
        market = replace(market, emerging=emerging)
    return market


@dataclass(frozen=True)
class Settings:
    market: Market
    provider: str
    data_dir: Path
    password: str
    auto_refresh: bool = True
    claude_key: str = field(default="", repr=False)
    claude_model: str = "claude-opus-5-6"
    telegram_token: str = field(default="", repr=False)
    telegram_chat: str = ""

    @property
    def db_path(self) -> Path:
        # Separate file per source, so made-up demo prices never mix with real ones.
        return self.data_dir / f"{self.market.id}-{self.provider}.db"


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("TB_DATA_DIR", "data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    commission = os.environ.get("TB_COMMISSION")
    return Settings(
        market=load_market(
            os.environ.get("TB_MARKET", "uk"), float(commission) if commission else None
        ),
        provider=os.environ.get("TB_PROVIDER", "yahoo"),
        data_dir=data_dir,
        password=os.environ.get("TB_PASSWORD") or _generated_password(data_dir),
        claude_key=os.environ.get("ANTHROPIC_API_KEY", "").strip(),
        claude_model=os.environ.get("TB_CLAUDE_MODEL") or Settings.claude_model,
        telegram_token=os.environ.get("TB_TELEGRAM_TOKEN", "").strip(),
        telegram_chat=os.environ.get("TB_TELEGRAM_CHAT", "").strip(),
    )


def _generated_password(data_dir: Path) -> str:
    path = data_dir / "password.txt"
    if not path.exists():
        path.touch(mode=0o600)
        path.write_text(secrets.token_urlsafe(12) + "\n", encoding="utf-8")
    print(f"TB_PASSWORD is not set. Sign in with the password in {path}", flush=True)
    return path.read_text(encoding="utf-8").strip()
