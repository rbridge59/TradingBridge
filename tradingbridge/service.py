"""Ties prices, forecasts, suggestions and the practice account together for the API."""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import numpy as np

from . import habits, practice
from .alerts import Alerts, Sender, make_sender
from .config import Costs, Market, Settings, Share
from .db import (
    Database,
    get_setting,
    load_bars,
    load_sales,
    load_splits,
    save_history,
    save_sales,
    set_setting,
)
from .emerging import GROWTH, YEARS, Emerging, Growth, build_emerging
from .panel import Panel, build_panel
from .practice import OrderError, Splits, split_factor
from .providers import Provider, ProviderError, make_provider
from .research import Researcher, make_researcher
from .reviews import Reviews, study_view
from .scan import BREAKOUT_GAP, GAP, Signals, find_signals, past_breakouts
from .strategy import (
    COOL_OFF,
    EXIT_RANK,
    FEATURES,
    HORIZON,
    MAX_IDEAS,
    Backtest,
    Forecasts,
    curve_stats,
    exit_reason,
    make_forecasts,
    max_buy_price,
    monthly_conditions,
    pick_entries,
    run_backtest,
    stop_distance,
    stop_price,
)

log = logging.getLogger("tradingbridge")

RETRY_AFTER = timedelta(minutes=30)
MIN_FINISHED = 30  # finished suggestions before a live record is worth judging at all
CHECK_EVERY = 60  # seconds between checks for new prices
SALES_EVERY = timedelta(days=7)  # yearly results don't come out often

EXIT_TEXT = {
    "stop": "The price closed at or below its stop level.",
    "rank": f"It dropped out of the top {round((1 - EXIT_RANK) * 100)}% in the rankings.",
    "view": "Claude studied it again and now expects it to lag.",
    "growth": "Its sales are no longer growing fast, or its latest yearly results are overdue.",
}


class NotAvailable(Exception):
    """This market file has no list of smaller companies."""


class NotReady(Exception):
    """Prices have not been loaded yet."""


@dataclass
class Snapshot:
    """Everything worked out from one set of prices. Replaced as a whole, never edited."""

    panel: Panel
    splits: Splits
    forecasts: Forecasts
    backtest: Backtest
    signals: Signals
    breakout_test: list[dict]
    emerging: Emerging | None

    def is_emerging(self, j: int) -> bool:
        return self.emerging is not None and bool(self.emerging.panel.member[j])

    def ranking(self, j: int) -> Forecasts:
        """The forecasts for the list that share j is in."""
        return self.emerging.everyone if self.is_emerging(j) else self.forecasts

    def exit_reason(self, j: int, entry_t: int, stop_pct: float) -> str | None:
        """Why a share bought on day entry_t should be sold now, if it should."""
        rules = self.emerging.picks if self.is_emerging(j) else self.forecasts
        last = len(self.panel.dates) - 1
        reason = exit_reason(self.panel, rules, j, entry_t, stop_pct, last)
        if reason == "rank" and self.is_emerging(j) and not self.emerging.growing[last, j]:
            return "growth"
        return reason


def number(value: float | None, digits: int = 4) -> float | None:
    return None if value is None or np.isnan(value) else round(float(value), digits)


class Service:
    def __init__(
        self,
        settings: Settings,
        provider: Provider | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        researcher: Researcher | None = None,
        sender: Sender | None = None,
    ):
        self.settings = settings
        self.market = settings.market
        self.provider = provider or make_provider(settings.provider, settings.market)
        self.clock = clock
        self.db = Database(settings.db_path)
        smaller = self.market.emerging
        self.shares = {
            s.symbol: s for s in (*(smaller.shares if smaller else ()), *self.market.shares)
        }
        self._smaller = {s.symbol for s in smaller.shares} if smaller else set()
        self.snapshot: Snapshot | None = None
        self.refreshing = False
        self.progress = 0.0
        self.last_error: str | None = None
        self._last_attempt: datetime | None = None
        self._refresh_lock = threading.Lock()
        self.write_lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.reviews = Reviews(self, researcher or make_researcher(settings))
        self.alerts = Alerts(self, sender or make_sender(settings))

    # ---- Keeping prices up to date -------------------------------------------------------

    def start(self) -> None:
        threading.Thread(target=self._run, name="refresh", daemon=True).start()
        self.reviews.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self.reviews.stop()

    def _run(self) -> None:
        try:
            self.rebuild()
        except Exception:
            log.exception("Could not load the saved prices")
        while not self._stop.is_set():
            forced = self._wake.is_set()
            self._wake.clear()
            if forced or self.refresh_due():
                try:
                    self.refresh()
                except Exception:
                    log.exception("Refresh failed")
                    self.last_error = "Something went wrong while updating. See the server log."
            try:
                self.alerts.send_news()
            except Exception:
                log.exception("Alerts failed")
            self._wake.wait(CHECK_EVERY)

    def request_refresh(self) -> None:
        self._wake.set()

    def prices_are_old(self) -> bool:
        with self.db.connect() as conn:
            done = get_setting(conn, "refreshed_for")
        return not done or done < self.market.last_complete_day(self.clock()).isoformat()

    def refresh_due(self) -> bool:
        if not self.prices_are_old():
            return False
        now = self.clock()
        return self._last_attempt is None or now - self._last_attempt >= RETRY_AFTER

    def refresh(self) -> None:
        """Fetch new prices, then update orders, forecasts and suggestions."""
        with self._refresh_lock:
            self.refreshing, self.progress = True, 0.0
            try:
                self._refresh()
            finally:
                self.refreshing = False

    def _refresh(self) -> None:
        self._last_attempt = self.clock()
        until = self.market.last_complete_day(self._last_attempt)
        symbols = [self.market.benchmark.symbol, *self.shares]
        if self.market.emerging:
            symbols.append(self.market.emerging.benchmark.symbol)
        with self.db.connect() as conn:
            symbols += sorted(self._former_symbols(conn))
        failed = []
        for i, symbol in enumerate(symbols):
            if self._stop.is_set():
                return
            try:
                history = self.provider.fetch(symbol, until)
            except ProviderError as exc:
                log.warning("No update for %s", exc)
                failed.append(symbol)
                # When nothing at all works the source is down: stop asking.
                if len(failed) == 8 and i == 7:
                    break
                continue
            finally:
                self.progress = (i + 1) / len(symbols)
            with self.db.connect() as conn:
                save_history(conn, symbol, history)

        problem = None
        if len(failed) > len(symbols) / 4 or self.market.benchmark.symbol in failed:
            problem = "The price source isn't responding properly. Trying again in 30 minutes."
        elif failed:
            problem = f"No new prices for: {', '.join(failed)}."
        if len(failed) <= len(symbols) / 4:
            self._refresh_sales()
        self.rebuild()
        if self.snapshot and (not failed or len(failed) <= len(symbols) / 4):
            if self.market.benchmark.symbol not in failed:
                with self.db.connect() as conn:
                    set_setting(conn, "refreshed_for", until.isoformat())
        self.last_error = problem

    def _refresh_sales(self) -> None:
        """Once a week, look for new yearly sales. The saved figures stay in use if it fails."""
        today = self.clock().date()
        with self.db.connect() as conn:
            checked = get_setting(conn, "sales_checked")
        if not self._smaller or (checked and today < date.fromisoformat(checked) + SALES_EVERY):
            return
        failed = 0
        for symbol in sorted(self._smaller):
            if self._stop.is_set():
                return
            try:
                years = self.provider.fetch_sales(symbol)
            except ProviderError as exc:
                log.warning("No sales figures for %s", exc)
                failed += 1
                if failed == 8:
                    return  # the source is down: try again at the next refresh
                continue
            with self.db.connect() as conn:
                save_sales(conn, symbol, years)
        with self.db.connect() as conn:
            set_setting(conn, "sales_checked", today.isoformat())

    def costs_of(self, symbol: str) -> Costs:
        return self._market_of(symbol).costs

    def _market_of(self, symbol: str) -> Market:
        return self.market.emerging if symbol in self._smaller else self.market

    def _former_symbols(self, conn: sqlite3.Connection) -> set[str]:
        """Shares no longer in the market file that are still held, on order or tracked."""
        rows = conn.execute(
            "SELECT symbol FROM trades UNION SELECT symbol FROM orders"
            " UNION SELECT symbol FROM suggestions"
        )
        return {r["symbol"] for r in rows} - set(self.shares)

    def rebuild(self) -> None:
        """Recalculate everything from the saved prices."""
        with self.db.connect() as conn:
            bars, splits, sales = load_bars(conn), load_splits(conn), load_sales(conn)
        panel = build_panel(self.market, bars)
        if panel is None:
            return
        forecasts = make_forecasts(panel)
        backtest = run_backtest(panel, forecasts, self.market.costs)
        signals = find_signals(panel, forecasts)
        breakout_test = past_breakouts(panel, signals, self.market.costs)
        smaller = self.market.emerging
        emerging = build_emerging(smaller, panel, bars, sales) if smaller else None
        snapshot = Snapshot(panel, splits, forecasts, backtest, signals, breakout_test, emerging)
        with self.write_lock:
            with self.db.connect() as conn:
                practice.ensure_account(conn, panel.dates[-1])
                practice.fill_orders(conn, panel, splits, self.costs_of)
                self._update_suggestions(conn, snapshot)
            self.snapshot = snapshot

    # ---- Suggestions ---------------------------------------------------------------------

    def _update_suggestions(self, conn: sqlite3.Connection, snap: Snapshot) -> None:
        panel = snap.panel
        last = len(panel.dates) - 1
        rows = conn.execute("SELECT * FROM suggestions WHERE status NOT IN ('closed', 'missed')")
        for row in rows.fetchall():
            j = panel.index.get(row["symbol"])
            if j is None:
                continue
            values = dict(row)
            if values["status"] == "waiting":
                t = panel.first_open_from(j, panel.row_after(row["signal_date"]))
                if t is not None:
                    factor = split_factor(snap.splits, row["symbol"], row["signal_date"])
                    bought = panel.open[t, j] <= row["max_price"] / factor
                    values.update(
                        status="open" if bought else "missed",
                        entry_date=panel.dates[t] if bought else None,
                    )
            if values["status"] == "closing":
                t = panel.first_open_from(j, panel.row_after(row["exit_signal_date"]))
                if t is not None:
                    values.update(status="closed", exit_date=panel.dates[t])
            if values["status"] == "open":
                entry_t = panel.row_from(values["entry_date"])
                reason = snap.exit_reason(j, entry_t, row["stop_pct"])
                if reason == "rank" and row["source"] == "claude":
                    reason = None  # Claude's ideas end on its own view, not the ranking
                if reason:
                    values.update(
                        status="closing", exit_reason=reason, exit_signal_date=panel.dates[last]
                    )
            conn.execute(
                "UPDATE suggestions SET status = :status, entry_date = :entry_date,"
                " exit_signal_date = :exit_signal_date, exit_date = :exit_date,"
                " exit_reason = :exit_reason WHERE id = :id",
                values,
            )

        self._suggest(conn, panel, snap.forecasts, "prices", "suggested_for")
        if snap.emerging:
            picks = snap.emerging.picks
            self._suggest(conn, snap.emerging.panel, picks, "emerging", "emerging_suggested_for")

    def _suggest(
        self,
        conn: sqlite3.Connection,
        panel: Panel,
        forecasts: Forecasts,
        source: str,
        setting: str,
    ) -> None:
        """Save today's new ideas from one list, once."""
        last = len(panel.dates) - 1
        today = panel.dates[last]
        if get_setting(conn, setting) == today:
            return
        recent = panel.dates[max(0, last - COOL_OFF)]
        busy = self.busy_symbols(conn, source, recent)
        excluded = {panel.index[symbol] for symbol in busy if symbol in panel.index}
        slots = MAX_IDEAS - sum(1 for status in busy.values() if status in ("waiting", "open"))
        for j in pick_entries(panel, forecasts, last, excluded, slots):
            conn.execute(
                "INSERT INTO suggestions"
                " (symbol, signal_date, signal_close, max_price, stop_pct, forecast, source)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    panel.symbols[j],
                    today,
                    float(panel.close[last, j]),
                    max_buy_price(panel, j, last),
                    stop_distance(panel, j, last),
                    float(forecasts.forecast[last, j]),
                    source,
                ),
            )
        set_setting(conn, setting, today)

    def busy_symbols(self, conn: sqlite3.Connection, source: str, since: str) -> dict[str, str]:
        """Status of each share this method is already following, or sold after `since`."""
        rows = conn.execute(
            "SELECT symbol, status FROM suggestions WHERE source = ? AND"
            " (status IN ('waiting', 'open', 'closing') OR (status = 'closed' AND exit_date > ?))"
            " ORDER BY id",
            (source, since),
        )
        return {r["symbol"]: r["status"] for r in rows}

    def _reasons(self, snap: Snapshot, j: int) -> list[str]:
        """The main facts behind a share's ranking, in plain words."""
        values = snap.ranking(j).features[-1, j]
        ranks = snap.ranking(j).feature_ranks[-1, j]
        growth = snap.emerging.growth.get(snap.panel.symbols[j]) if snap.is_emerging(j) else None
        sales = [sales_text(growth)] if growth else []
        if np.isnan(values).any():
            return [*sales, "It doesn't have a year of prices yet, so it isn't ranked."]
        value = dict(zip(FEATURES, values, strict=True))
        rank = dict(zip(FEATURES, ranks, strict=True))

        def move(change: float) -> str:
            return f"{'Up' if change >= 0 else 'Down'} {abs(change):.0%}"

        side = "above" if value["trend"] >= 0 else "below"
        swing = "calmer" if rank["volatility"] < 0.5 else "jumpier"
        swing_share = max(rank["volatility"], 1 - rank["volatility"])
        return [
            *sales,
            f"{move(value['momentum_12m'])} over the year to last month, "
            f"better than {rank['momentum_12m']:.0%} of the list.",
            f"{move(value['momentum_6m'])} over six months, "
            f"better than {rank['momentum_6m']:.0%} of the list.",
            f"The price is {abs(value['trend']):.0%} {side} its 200-day average "
            f"and {abs(value['near_high']):.0%} off its 12-month high.",
            f"Its price is {swing} than {swing_share:.0%} of the list.",
        ]

    # ---- What the app shows --------------------------------------------------------------

    def _ready(self) -> Snapshot:
        if self.snapshot is None:
            raise NotReady
        return self.snapshot

    @staticmethod
    def former_share(symbol: str) -> Share:
        return Share(symbol, symbol, "No longer in the index")

    def share_info(self, symbol: str) -> dict:
        share = self.shares.get(symbol) or self.former_share(symbol)
        return {"symbol": symbol, "name": share.name, "sector": share.sector}

    def status(self) -> dict:
        snap = self.snapshot
        costs = self.market.costs
        return {
            "ready": snap is not None,
            "refreshing": self.refreshing,
            "progress": round(self.progress, 2),
            "error": self.last_error,
            "demo": self.settings.provider == "demo",
            "prices_date": snap.panel.dates[-1] if snap else None,
            "market": self.market.name,
            "members_as_of": self.market.members_as_of,
            "currency_symbol": self.market.currency_symbol,
            "benchmark": self.market.benchmark.name,
            "next_trade_date": self.market.next_open_day(self.clock()).isoformat(),
            "costs": {
                "buy_tax": costs.buy_tax,
                "slippage": costs.slippage,
                "commission": costs.commission,
            },
        }

    def today(self) -> dict:
        """What to buy, sell and keep."""
        snap = self._ready()
        panel, last = snap.panel, len(snap.panel.dates) - 1
        with self.db.connect() as conn:
            account = practice.replay(conn, panel, snap.splits)
            waiting = conn.execute(
                "SELECT * FROM suggestions WHERE status = 'waiting' ORDER BY forecast DESC"
            ).fetchall()
            running = conn.execute(
                "SELECT * FROM suggestions WHERE status = 'open' ORDER BY entry_date DESC"
            ).fetchall()
            pending = conn.execute("SELECT * FROM orders WHERE status = 'pending'").fetchall()
            studies = {
                r["id"]: study_view(r)
                for r in conn.execute(
                    "SELECT * FROM studies WHERE id IN (SELECT study_id FROM suggestions"
                    " WHERE status = 'waiting')"
                )
            }
            claude = self.reviews.summary(conn)
            avoided = self.reviews.avoided(conn)
            holdings = self._holdings(snap, conn, account, pending)
            warnings = self._warnings(conn, account, holdings)
        ordered = {(o["side"], o["symbol"]) for o in pending}
        spoken_for = sum(o["amount"] for o in pending if o["side"] == "buy")
        free = max(0.0, account.cash - spoken_for)
        slot = min(account.equity[-1] / MAX_IDEAS, free)

        buys: dict[str, list[dict]] = {"prices": [], "claude": [], "emerging": []}
        for row in waiting:
            j = panel.index.get(row["symbol"])
            if j is None:
                continue
            factor = split_factor(snap.splits, row["symbol"], row["signal_date"])
            limit = row["max_price"] / factor
            buys[row["source"]].append(
                {
                    **self.share_info(row["symbol"]),
                    "suggested_on": row["signal_date"],
                    "price": number(panel.close[last, j]),
                    "max_price": number(limit),
                    "stop_price": number(row["signal_close"] / factor * (1 - row["stop_pct"])),
                    "stop_pct": number(row["stop_pct"]),
                    "forecast": number(row["forecast"]),
                    "suggested_amount": round(slot / 100, 2),
                    "reasons": self._reasons(snap, j),
                    "held": row["symbol"] in account.positions,
                    "ordered": ("buy", row["symbol"]) in ordered,
                    "study": studies.get(row["study_id"]),
                    "avoid": avoided.get(row["symbol"]),
                    "slippage": self.costs_of(row["symbol"]).slippage,
                }
            )
        buys["claude"].sort(key=lambda b: -b["study"]["conviction"])
        followed: dict[str, list[dict]] = {"prices": [], "claude": [], "emerging": []}
        for row in running:
            if row["symbol"] in panel.index:
                followed[row["source"]].append(
                    {**self._running(snap, row), "avoid": avoided.get(row["symbol"])}
                )
        smaller = self._emerging_summary(snap)
        return {
            "prices_date": panel.dates[-1],
            "horizon_days": HORIZON,
            "warnings": warnings,
            "buy": buys["prices"],
            "running": followed["prices"],
            "claude": {**claude, "buy": buys["claude"], "running": followed["claude"]},
            "emerging": smaller
            and {
                **smaller,
                "buy": buys["emerging"],
                "running": followed["emerging"],
            },
            "sell": [h for h in holdings if h["advice"] == "sell"],
            "hold": [h for h in holdings if h["advice"] == "hold"],
            "past_picks": snap.forecasts.top_picks,
            "past_hit_rate": number(snap.forecasts.top_beat_average),
        }

    def _emerging_summary(self, snap: Snapshot) -> dict | None:
        """How many smaller companies are growing fast, and how the method did in the past."""
        if snap.emerging is None:
            return None
        test = snap.emerging.backtest
        stats = {
            name: curve_stats(getattr(test, name))
            for name in ("strategy", "benchmark", "average_share")
        }
        return {
            "companies": int(snap.emerging.panel.member.sum()),
            "growing": int(snap.emerging.growing[-1].sum()),
            "growth_needed": GROWTH,
            "growth_years": YEARS,
            "benchmark": snap.emerging.market.benchmark.name,
            "slippage": snap.emerging.market.costs.slippage,
            "past_picks": snap.emerging.picks.top_picks,
            "past_hit_rate": number(snap.emerging.picks.top_beat_average),
            "tested_from": test.dates[0] if test.dates else None,
            "past": stats if stats["strategy"] else None,
        }

    def emerging(self) -> dict:
        """Every smaller company growing fast enough, best ranked first."""
        snap = self._ready()
        found = snap.emerging
        if found is None:
            raise NotAvailable
        last = len(snap.panel.dates) - 1
        rows = []
        for symbol, growth in found.growth.items():
            j = found.panel.index.get(symbol)
            if j is None or not found.growing[last, j]:
                continue
            rows.append(
                {
                    **self.share_info(symbol),
                    "price": number(found.panel.close[last, j]),
                    "sales_growth": number(growth.average),
                    "latest_growth": number(growth.latest),
                    "growth_years": growth.years,
                    "year_end": growth.year_end,
                    "year_return": number(found.everyone.features[last, j, 0]),
                    "rank": number(found.picks.rank[last, j]),
                }
            )
        rows.sort(key=lambda r: (r["rank"] is None, -(r["rank"] or 0), r["name"]))
        summary = {**self._emerging_summary(snap), "members_as_of": found.market.members_as_of}
        return {"prices_date": snap.panel.dates[last], **summary, "shares": rows}

    def _running(self, snap: Snapshot, row: sqlite3.Row) -> dict:
        """An earlier suggestion that has not reached its selling point yet."""
        panel, last = snap.panel, len(snap.panel.dates) - 1
        j, entry_t = panel.index[row["symbol"]], panel.row_from(row["entry_date"])
        return {
            **self._pick(snap, row),
            "price": number(panel.close[last, j]),
            "stop_price": number(stop_price(panel, j, entry_t, row["stop_pct"], last)),
        }

    def _holdings(
        self, snap: Snapshot, conn: sqlite3.Connection, account: practice.Account, pending
    ) -> list[dict]:
        panel, last = snap.panel, len(snap.panel.dates) - 1
        # A share bought when an idea said to is sold when that same idea ends.
        ideas: dict[tuple[str, str], dict[str, sqlite3.Row]] = {}
        for row in conn.execute("SELECT * FROM suggestions WHERE entry_date IS NOT NULL"):
            ideas.setdefault((row["symbol"], row["entry_date"]), {})[row["source"]] = row
        avoided = self.reviews.avoided(conn)
        out = []
        for symbol, position in account.positions.items():
            j = panel.index[symbol]
            entry_t = panel.row_from(position.entry_date)
            stop_pct = stop_distance(panel, j, max(0, entry_t - 1))
            reason = snap.exit_reason(j, entry_t, stop_pct)
            idea = ideas.get((symbol, position.entry_date), {})
            if "claude" in idea and "prices" not in idea:
                reason = idea["claude"]["exit_reason"] or (reason if reason == "stop" else None)
            priced = np.flatnonzero(~np.isnan(panel.close[:, j]))[-1]
            price = float(panel.close[priced, j])
            value = position.shares * price
            selling = sum(
                o["shares"] for o in pending if o["side"] == "sell" and o["symbol"] == symbol
            )
            out.append(
                {
                    **self.share_info(symbol),
                    "shares": number(position.shares),
                    "shares_free": number(max(0.0, position.shares - selling)),
                    "entry_date": position.entry_date,
                    "cost": round(position.cost / 100, 2),
                    "price": number(price),
                    "price_is_old": bool(np.isnan(panel.close[last, j])),
                    "value": round(value, 2),
                    "gain": round(value - position.cost / 100, 2),
                    "gain_pct": number(value * 100 / position.cost - 1),
                    "stop_price": number(stop_price(panel, j, entry_t, stop_pct, last)),
                    "rank": number(snap.ranking(j).rank[last, j]),
                    "advice": "sell" if reason else "hold",
                    "advice_reason": EXIT_TEXT.get(reason or "", ""),
                    "avoid": avoided.get(symbol),
                }
            )
        return sorted(out, key=lambda h: -h["value"])

    def list_shares(self) -> list[dict]:
        snap = self._ready()
        panel, last = snap.panel, len(snap.panel.dates) - 1
        rows = []
        for symbol, j in panel.index.items():
            if not panel.member[j]:
                continue
            year = snap.forecasts.features[last, j, 0]
            before = panel.close[last - 1, j] if last else np.nan
            rows.append(
                {
                    **self.share_info(symbol),
                    "price": number(panel.close[last, j]),
                    "day_change": number(panel.close[last, j] / before - 1),
                    "year_return": number(year),
                    "forecast": number(snap.forecasts.forecast[last, j]),
                    "rank": number(snap.forecasts.rank[last, j]),
                }
            )
        return sorted(rows, key=lambda r: (r["rank"] is None, -(r["rank"] or 0)))

    def share(self, symbol: str) -> dict | None:
        snap = self._ready()
        panel, last = snap.panel, len(snap.panel.dates) - 1
        j = panel.index.get(symbol)
        if j is None:
            return None
        with self.db.connect() as conn:
            study = self.reviews.latest(conn, symbol)
            avoid = self.reviews.avoided(conn).get(symbol)
        begin = max(0, last - 504)
        chart = [
            [panel.dates[t], number(panel.close[t, j])]
            for t in range(begin, last + 1)
            if not np.isnan(panel.close[t, j])
        ]
        return {
            **self.share_info(symbol),
            "price": number(panel.close[last, j]),
            "forecast": number(snap.ranking(j).forecast[last, j]),
            "rank": number(snap.ranking(j).rank[last, j]),
            "slippage": self.costs_of(symbol).slippage,
            "reasons": self._reasons(snap, j),
            "study": study,
            "avoid": avoid,
            "chart": chart,
            "chart_link": self.market.chart_link(symbol) if symbol in self.shares else None,
        }

    def scan(self) -> dict:
        """Shares that jumped at the opening or broke out on the latest day."""
        snap = self._ready()
        panel, signals, last = snap.panel, snap.signals, len(snap.panel.dates) - 1
        with self.db.connect() as conn:
            held = practice.replay(conn, panel, snap.splits).positions
        gap, move, rank = signals.gap[last], signals.move[last], snap.forecasts.rank[last]
        jumped = np.abs(gap) >= GAP
        if snap.emerging:
            # Smaller companies jump too often to list them all, but not the ones you hold.
            smaller, yours = snap.emerging.panel.member, np.isin(panel.symbols, list(held))
            gap = np.where(smaller, snap.emerging.signals.gap[last], gap)
            move = np.where(smaller, snap.emerging.signals.move[last], move)
            rank = np.where(smaller, snap.emerging.everyone.rank[last], rank)
            jumped = jumped | (smaller & yours & (np.abs(gap) >= GAP))

        def rows(chosen: np.ndarray) -> list[dict]:
            order = sorted(np.flatnonzero(chosen), key=lambda j: -abs(gap[j]))
            return [
                {
                    **self.share_info(panel.symbols[j]),
                    "price": number(panel.close[last, j]),
                    "gap": number(gap[j]),
                    "move": number(move[j]),
                    "rank": number(rank[j]),
                    "held": panel.symbols[j] in held,
                }
                for j in order
            ]

        return {
            "prices_date": panel.dates[last],
            "gap_size": GAP,
            "breakout_gap": BREAKOUT_GAP,
            "market_up": bool(signals.market_up[last]),
            "breakouts": rows(signals.breakout[last]),
            "gaps": rows(jumped),
            "past": [
                {k: number(v) if isinstance(v, float) else v for k, v in row.items()}
                for row in snap.breakout_test
            ],
            "alerts": self.alerts.summary(),
        }

    def portfolio(self) -> dict:
        snap = self._ready()
        panel = snap.panel
        with self.db.connect() as conn:
            account = practice.replay(conn, panel, snap.splits)
            pending = conn.execute(
                "SELECT * FROM orders WHERE status = 'pending' ORDER BY id"
            ).fetchall()
            rejected = conn.execute(
                "SELECT * FROM orders WHERE status = 'rejected' ORDER BY id DESC LIMIT 5"
            ).fetchall()
            trades = conn.execute("SELECT * FROM trades ORDER BY date DESC, id DESC").fetchall()
            holdings = self._holdings(snap, conn, account, pending)
            warnings = self._warnings(conn, account, holdings)
        begin = panel.date_index.get(account.dates[0], 0)
        bench = panel.bench[begin : begin + len(account.dates)]
        return {
            "started_on": account.started_on,
            "starting_cash": account.starting_cash / 100,
            "cash": round(account.cash / 100, 2),
            "value": round(account.equity[-1] / 100, 2),
            "dividends": round(account.dividends / 100, 2),
            "realised": round(account.realised / 100, 2),
            "warnings": warnings,
            "holdings": holdings,
            "orders": [self._order(o) for o in pending],
            "rejected": [self._order(o) for o in rejected],
            "trades": [
                {
                    **self.share_info(t["symbol"]),
                    "side": t["side"],
                    "date": t["date"],
                    "shares": number(t["shares"]),
                    "price": number(t["price"]),
                    "costs": t["costs"] / 100,
                    "cash": t["cash"] / 100,
                }
                for t in trades
            ],
            "curve": {
                "dates": account.dates,
                "account": [round(v / 100, 2) for v in account.equity],
                "benchmark": [
                    round(account.starting_cash / 100 * float(b / bench[0]), 2) for b in bench
                ],
            },
        }

    def _warnings(
        self, conn: sqlite3.Connection, account: practice.Account, holdings: list[dict]
    ) -> list[str]:
        worth = {h["symbol"]: h["value"] * 100 for h in holdings}
        return habits.limit_warnings(
            account, habits.load_limits(conn), worth, lambda s: self.share_info(s)["name"]
        )

    def habits(self) -> dict:
        """The person's limits, where the account stands against them, and their habits."""
        snap = self._ready()
        with self.db.connect() as conn:
            account = practice.replay(conn, snap.panel, snap.splits)
            pending = conn.execute("SELECT * FROM orders WHERE status = 'pending'").fetchall()
            holdings = self._holdings(snap, conn, account, pending)
            committed = {h["symbol"]: h["value"] for h in holdings}
            for order in pending:
                if order["side"] == "buy":
                    before = committed.get(order["symbol"], 0.0)
                    committed[order["symbol"]] = round(before + order["amount"] / 100, 2)
            return {
                **habits.review(conn, snap.panel, snap.splits, account),
                "limits": habits.load_limits(conn),
                "warnings": self._warnings(conn, account, holdings),
                "fall": number(habits.current_fall(account)),
                "value": round(account.equity[-1] / 100, 2),
                "committed": committed,  # held or on order, by share
            }

    def set_limits(self, max_fall: float, max_share: float) -> None:
        with self.write_lock, self.db.connect() as conn:
            habits.save_limits(conn, max_fall, max_share)

    def _order(self, order: sqlite3.Row) -> dict:
        return {
            **self.share_info(order["symbol"]),
            "id": order["id"],
            "side": order["side"],
            "amount": None if order["amount"] is None else order["amount"] / 100,
            "shares": order["shares"],
            "not_before": order["not_before"],
            "note": order["note"],
        }

    def performance(self) -> dict:
        """How the suggestions have done: live ones first, then the backtest."""
        snap = self._ready()
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM suggestions ORDER BY id DESC").fetchall()
        smaller = snap.emerging
        return {
            "live": self._record(snap, [r for r in rows if r["source"] == "prices"]),
            "claude": self._record(snap, [r for r in rows if r["source"] == "claude"]),
            "claude_enabled": self.reviews.researcher is not None,
            "backtest": self._test(snap.backtest),
            "forecast": self._hit_rate(snap.forecasts),
            "emerging": smaller
            and {
                "benchmark": smaller.market.benchmark.name,
                "live": self._record(snap, [r for r in rows if r["source"] == "emerging"]),
                "backtest": self._test(smaller.backtest),
                "forecast": self._hit_rate(smaller.picks),
            },
        }

    @staticmethod
    def _hit_rate(forecasts: Forecasts) -> dict:
        return {
            "past_picks": forecasts.top_picks,
            "hit_rate": number(forecasts.top_beat_average),
            "horizon_days": HORIZON,
        }

    @staticmethod
    def _test(test: Backtest) -> dict:
        step = max(1, len(test.dates) // 500)  # enough points for a smooth line
        keep = sorted({*range(0, len(test.dates), step), max(0, len(test.dates) - 1)})
        keep = keep if test.dates else []
        wins = [t["return"] > t["benchmark_return"] for t in test.trades]
        return {
            "dates": [test.dates[i] for i in keep],
            "strategy": [round(test.strategy[i], 4) for i in keep],
            "benchmark": [round(test.benchmark[i], 4) for i in keep],
            "average_share": [round(test.average_share[i], 4) for i in keep],
            "stats": {
                "strategy": curve_stats(test.strategy),
                "benchmark": curve_stats(test.benchmark),
                "average_share": curve_stats(test.average_share),
            },
            "conditions": monthly_conditions(test) if len(test.dates) > 1 else [],
            "trades": len(test.trades),
            "beat_benchmark": _mean(wins),
            "profitable": _mean([t["return"] > 0 for t in test.trades]),
        }

    def _record(self, snap: Snapshot, rows: list[sqlite3.Row]) -> dict:
        picks = [self._pick(snap, row) for row in rows]
        judged = [p for p in picks if p["return"] is not None]
        return {
            "picks": picks,
            "judged": len(judged),
            "closed": sum(p["status"] == "closed" for p in judged),
            "closed_needed": MIN_FINISHED,
            "beat_benchmark": sum(p["return"] > p["benchmark_return"] for p in judged),
            "average_return": _mean([p["return"] for p in judged]),
            "average_benchmark": _mean([p["benchmark_return"] for p in judged]),
        }

    def _pick(self, snap: Snapshot, row: sqlite3.Row) -> dict:
        panel = snap.emerging.panel if row["source"] == "emerging" and snap.emerging else snap.panel
        j = panel.index.get(row["symbol"])
        gain = bench = None
        if row["entry_date"] and j is not None:
            entry_t = panel.date_index.get(row["entry_date"])
            exit_t = panel.date_index.get(row["exit_date"]) if row["exit_date"] else None
            if entry_t is not None:
                last = np.flatnonzero(~np.isnan(panel.adj[:, j]))[-1]
                if exit_t is not None:
                    end, bench_end = panel.adj_open[exit_t, j], panel.bench_open[exit_t]
                else:
                    end, bench_end = panel.adj[last, j], panel.bench[last]
                costs = self.costs_of(row["symbol"])
                sides = 2 if exit_t is not None else 1
                charge = costs.buy_tax + sides * costs.slippage
                gain = float(end / panel.adj_open[entry_t, j]) - 1 - charge
                bench = float(bench_end / panel.bench_open[entry_t]) - 1
        return {
            **self.share_info(row["symbol"]),
            "suggested_on": row["signal_date"],
            "status": row["status"],
            "entry_date": row["entry_date"],
            "exit_date": row["exit_date"],
            "exit_reason": EXIT_TEXT.get(row["exit_reason"] or "", ""),
            "forecast": number(row["forecast"]),
            "return": number(gain),
            "benchmark_return": number(bench),
        }

    # ---- Practice account actions --------------------------------------------------------

    def place_order(
        self,
        side: str,
        symbol: str,
        amount: float | None,
        shares: float | None,
        max_price: float | None = None,
    ) -> int:
        snap = self._ready()
        now = self.clock()
        with self.write_lock, self.db.connect() as conn:
            return practice.place_order(
                conn,
                snap.panel,
                snap.splits,
                side=side,
                symbol=symbol,
                amount=None if amount is None else round(amount * 100),
                max_price=max_price,
                shares=shares,
                now=now.isoformat(),
                not_before=self.market.next_open_day(now).isoformat(),
            )

    def cancel_order(self, order_id: int) -> bool:
        # An order that could already have traded must not be cancelled with hindsight.
        today = self.market.next_open_day(self.clock()).isoformat()
        with self.write_lock, self.db.connect() as conn:
            order = conn.execute(
                "SELECT * FROM orders WHERE id = ? AND status = 'pending'", (order_id,)
            ).fetchone()
            if order is None:
                return False
            # The day saved with the order may since have turned out to be a holiday.
            due = self.market.first_trading_day(date.fromisoformat(order["not_before"]))
            if due.isoformat() < today:
                raise OrderError("The market has opened, so this order can't be cancelled now.")
            conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (order_id,))
        return True

    def reset_account(self, starting_cash: float) -> None:
        snap = self._ready()
        with self.write_lock, self.db.connect() as conn:
            practice.reset(conn, snap.panel.dates[-1], round(starting_cash * 100))


def sales_text(growth: Growth) -> str:
    def change(value: float) -> str:
        return f"{'grew' if value >= 0 else 'fell'} {abs(value):.0%}"

    month = f"{date.fromisoformat(growth.year_end):%B %Y}"
    text = f"Sales {change(growth.latest)} in the year to {month}"
    if growth.years > 1:
        text += f", and {change(growth.average)} a year on average over {growth.years} years"
    return f"{text}."


def _mean(values: list) -> float | None:
    return number(float(np.mean(values))) if values else None
