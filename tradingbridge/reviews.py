"""Claude's weekly review: which shares it studies, when, and what follows from its views.

Prices make the shortlist and Claude decides. Its ideas then follow the same buying and stop-loss
rules as the price-based ones, but are sold when Claude changes its mind instead of on ranking.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import numpy as np

from .db import get_setting, set_setting
from .research import Researcher, ResearchError, ResearchUnavailable, to_row
from .strategy import COOL_OFF, MAX_IDEAS, max_buy_price, stop_distance

if TYPE_CHECKING:
    from .service import Service, Snapshot

log = logging.getLogger("tradingbridge")

REVIEW_EVERY = timedelta(days=7)
SHORTLIST = 20  # shares studied each time, which is what the cost depends on
MIN_CONVICTION = 3
AVOID_LASTS = timedelta(days=28)  # an older "avoid" may rest on news that has passed
RETRY_AFTER = timedelta(hours=6)
CHECK_EVERY = 60  # seconds
SETTING = "claude_review"


class Reviews:
    def __init__(self, service: Service, researcher: Researcher | None):
        self.service = service
        self.researcher = researcher
        self.error: str | None = None
        self.running = False
        self._last_attempt: datetime | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self.researcher:
            threading.Thread(target=self._run, name="claude", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(CHECK_EVERY):
            if self.due():
                try:
                    self.review()
                except Exception:
                    log.exception("Claude's review failed")
                    self.error = "Something went wrong during Claude's review. See the server log."

    def _state(self, conn: sqlite3.Connection) -> dict | None:
        saved = get_setting(conn, SETTING)
        return json.loads(saved) if saved else None

    def _week_is_over(self, state: dict | None) -> bool:
        today = self.service.clock().date()
        return state is None or today >= date.fromisoformat(state["started"]) + REVIEW_EVERY

    def due(self) -> bool:
        if not self.researcher or not self.service.snapshot or self.service.prices_are_old():
            return False
        now = self.service.clock()
        if self._last_attempt and now - self._last_attempt < RETRY_AFTER:
            return False
        with self.service.db.connect() as conn:
            state = self._state(conn)
        return self._week_is_over(state) or not state["finished"]

    def review(self) -> None:
        """Study each shortlisted share once. After a break, carry on with the ones left."""
        service = self.service
        self._last_attempt = service.clock()
        self.running, self.error = True, None
        try:
            snap = service.snapshot
            with service.db.connect() as conn:
                state = self._state(conn)
                if self._week_is_over(state):
                    state = {
                        "started": service.clock().date().isoformat(),
                        "symbols": self._shortlist(conn, snap),
                        "finished": False,
                    }
                    set_setting(conn, SETTING, json.dumps(state))
                done = {
                    r["symbol"]
                    for r in conn.execute(
                        "SELECT symbol FROM studies WHERE review = ?", (state["started"],)
                    )
                }
            for symbol in state["symbols"]:
                if self._stop.is_set():
                    return
                if symbol not in done:
                    self._study(snap, state["started"], symbol)
            self._act(state)
        except ResearchUnavailable as exc:
            log.warning("Claude's review stopped: %s", exc)
            self.error = f"{exc} The review will carry on later."
        finally:
            self.running = False

    def _shortlist(self, conn: sqlite3.Connection, snap: Snapshot) -> list[str]:
        """Claude's own running ideas, then the best-ranked shares on price trends."""
        panel = snap.panel
        symbols = [
            r["symbol"]
            for r in conn.execute(
                "SELECT symbol FROM suggestions WHERE source = 'claude'"
                " AND status IN ('waiting', 'open') ORDER BY id"
            )
            if r["symbol"] in panel.index
        ]
        forecast = snap.forecasts.forecast[-1]
        for j in np.argsort(-np.nan_to_num(forecast, nan=-np.inf)):
            if len(symbols) >= SHORTLIST or np.isnan(forecast[j]):
                break
            if panel.symbols[j] not in symbols:
                symbols.append(panel.symbols[j])
        return symbols

    def _study(self, snap: Snapshot, review: str, symbol: str) -> None:
        service = self.service
        share = service.share(symbol)
        facts = [f"Last close: {service.market.currency_symbol}{share['price']}", *share["reasons"]]
        row = {
            "review": review,
            "symbol": symbol,
            "studied_at": service.clock().isoformat(),
            **dict.fromkeys(
                ("view", "conviction", "summary", "results_used", "reasons", "risks", "sources")
            ),
            "model": None,
            "error": None,
        }
        today = service.clock().astimezone(service.market.tz).date()
        try:
            study = self.researcher.study(
                service.shares.get(symbol) or service.former_share(symbol),
                facts,
                f"{today:%A} {today.day} {today:%B %Y}",
            )
            row.update(to_row(study))
        except ResearchError as exc:
            log.warning("No view on %s: %s", symbol, exc)
            row.update(error=str(exc), cost=exc.cost)
        columns = ", ".join(row)
        with service.db.connect() as conn:
            conn.execute(
                f"INSERT INTO studies ({columns}) VALUES ({', '.join(f':{c}' for c in row)})", row
            )

    def _act(self, state: dict) -> None:
        """Turn the finished review into new ideas, and end the ones Claude now avoids."""
        service = self.service
        # Only an opening price that is still to come may be used, however long the review took.
        next_open = service.market.next_open_day(service.clock())
        signal_date = (next_open - timedelta(days=1)).isoformat()
        with service.write_lock, service.db.connect() as conn:
            snap = service.snapshot
            panel, last = snap.panel, len(snap.panel.dates) - 1
            conn.execute(
                "UPDATE suggestions SET status = 'closing', exit_reason = 'view',"
                " exit_signal_date = ? WHERE source = 'claude' AND status = 'open' AND symbol IN"
                " (SELECT symbol FROM studies WHERE review = ? AND view = 'avoid')",
                (signal_date, state["started"]),
            )
            busy = service.busy_symbols(conn, "claude", panel.dates[max(0, last - COOL_OFF)])
            slots = MAX_IDEAS - sum(1 for status in busy.values() if status in ("waiting", "open"))
            studies = conn.execute(
                "SELECT * FROM studies WHERE review = ? AND view = 'buy' AND conviction >= ?",
                (state["started"], MIN_CONVICTION),
            ).fetchall()
            order = {symbol: i for i, symbol in enumerate(state["symbols"])}
            for study in sorted(studies, key=lambda s: (-s["conviction"], order[s["symbol"]])):
                j = panel.index.get(study["symbol"])
                if slots <= 0:
                    break
                if j is None or study["symbol"] in busy or np.isnan(panel.close[last, j]):
                    continue
                conn.execute(
                    "INSERT INTO suggestions (symbol, signal_date, signal_close, max_price,"
                    " stop_pct, forecast, source, study_id)"
                    " VALUES (?, ?, ?, ?, ?, ?, 'claude', ?)",
                    (
                        study["symbol"],
                        signal_date,
                        float(panel.close[last, j]),
                        max_buy_price(panel, j, last),
                        stop_distance(panel, j, last),
                        float(np.nan_to_num(snap.forecasts.forecast[last, j])),
                        study["id"],
                    ),
                )
                slots -= 1
            set_setting(conn, SETTING, json.dumps({**state, "finished": True}))

    # ---- What the app shows --------------------------------------------------------------

    def summary(self, conn: sqlite3.Connection) -> dict:
        state = self._state(conn)
        month = self.service.clock().date().replace(day=1).isoformat()
        started = state["started"] if state else None
        counts = conn.execute(
            "SELECT COUNT(*) AS studied, COALESCE(SUM(view = 'buy'), 0) AS buys,"
            " COUNT(error) AS failed FROM studies WHERE review = ?",
            (started,),
        ).fetchone()
        spent = conn.execute(
            "SELECT SUM(cost) AS cost FROM studies WHERE studied_at >= ?", (month,)
        ).fetchone()["cost"]
        return {
            "enabled": self.researcher is not None,
            "reviewing": self.running,
            "error": self.error,
            "review_date": started,
            "finished": bool(state and state["finished"]),
            "shortlisted": len(state["symbols"]) if state else 0,
            "studied": counts["studied"],
            "said_buy": counts["buys"],
            "failed": counts["failed"],
            "next_review": (date.fromisoformat(started) + REVIEW_EVERY).isoformat()
            if started
            else None,
            "cost_this_month": None if spent is None else round(spent, 2),
        }

    def avoided(self, conn: sqlite3.Connection) -> dict[str, dict]:
        """Shares whose latest study said to avoid them, and why, unless that was long ago."""
        since = (self.service.clock() - AVOID_LASTS).date().isoformat()
        rows = conn.execute(
            "SELECT symbol, studied_at, summary FROM studies WHERE view = 'avoid'"
            " AND studied_at >= ? AND id IN"
            " (SELECT MAX(id) FROM studies WHERE view IS NOT NULL GROUP BY symbol)",
            (since,),
        )
        return {
            r["symbol"]: {"studied_on": r["studied_at"][:10], "summary": r["summary"]} for r in rows
        }

    def latest(self, conn: sqlite3.Connection, symbol: str) -> dict | None:
        row = conn.execute(
            "SELECT * FROM studies WHERE symbol = ? AND view IS NOT NULL ORDER BY id DESC LIMIT 1",
            (symbol,),
        ).fetchone()
        return study_view(row) if row else None


def study_view(row: sqlite3.Row) -> dict:
    return {
        "studied_on": row["studied_at"][:10],
        "view": row["view"],
        "conviction": row["conviction"],
        "summary": row["summary"],
        "results_used": row["results_used"],
        "reasons": json.loads(row["reasons"]),
        "risks": json.loads(row["risks"]),
        "sources": json.loads(row["sources"]),
    }
