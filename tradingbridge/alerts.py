"""Messages to the person's phone through a Telegram bot they set up. Off without a token.

Run `python -m tradingbridge.alerts` to find the chat ID after writing to the bot.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Protocol

import httpx

from .config import Settings
from .db import get_setting, set_setting

if TYPE_CHECKING:
    from .service import Service

log = logging.getLogger("tradingbridge.alerts")

RETRY_AFTER = timedelta(minutes=30)
MAX_LENGTH = 4000  # Telegram refuses messages over 4,096 characters


class AlertError(Exception):
    """Safe to show: never includes the bot's token."""


class Sender(Protocol):
    def send(self, text: str) -> None: ...


class Telegram:
    URL = "https://api.telegram.org/bot{token}/{method}"

    def __init__(self, token: str, chat_id: str = "", client: httpx.Client | None = None):
        self.token, self.chat_id = token, chat_id
        self.client = client or httpx.Client(timeout=20)

    def send(self, text: str) -> None:
        body = {
            "chat_id": self.chat_id,
            "text": text,
            "link_preview_options": {"is_disabled": True},
        }
        self._call("sendMessage", body)

    def chats(self) -> dict[str, str]:
        """Who has written to the bot in the last day, by chat ID."""
        out = {}
        for update in self._call("getUpdates", {}):
            chat = (update.get("message") or {}).get("chat")
            if chat:
                out[str(chat["id"])] = chat.get("first_name") or chat.get("title") or "Unnamed"
        return out

    def _call(self, method: str, body: dict):
        # The address holds the token, so neither it nor httpx's own errors may be repeated.
        try:
            response = self.client.post(self.URL.format(token=self.token, method=method), json=body)
            reply = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AlertError(f"Telegram can't be reached ({type(exc).__name__}).") from None
        if not isinstance(reply, dict) or not reply.get("ok"):
            reason = reply.get("description", "") if isinstance(reply, dict) else ""
            raise AlertError(f"Telegram refused the message: {reason or response.status_code}")
        return reply["result"]


def make_sender(settings: Settings) -> Sender | None:
    if settings.provider == "demo" or not (settings.telegram_token and settings.telegram_chat):
        return None  # made-up prices must never look like real advice
    return Telegram(settings.telegram_token, settings.telegram_chat)


class Alerts:
    """Sends each piece of news once."""

    def __init__(self, service: Service, sender: Sender | None):
        self.service, self.sender = service, sender
        self.error: str | None = None
        self._retry_at: datetime | None = None
        self._lock = threading.Lock()

    def summary(self) -> dict:
        return {"enabled": self.sender is not None, "error": self.error}

    def test(self) -> None:
        if self.sender is None:
            raise AlertError("Alerts aren't set up yet. The README explains how.")
        self.sender.send("TradingBridge alerts are working.")
        self.error = self._retry_at = None

    def send_news(self) -> None:
        """Send whatever is new since the last message, if anything."""
        if self.sender is None or self.service.snapshot is None:
            return
        now = self.service.clock()
        if self._retry_at and now < self._retry_at:
            return
        with self._lock:
            news = self._news()
            with self.service.db.connect() as conn:
                known = set(json.loads(get_setting(conn, "alerted") or "[]"))
            fresh = {key: line for key, line in news.items() if key not in known}
            if fresh:
                try:
                    self.sender.send(self._message(fresh))
                except AlertError as exc:
                    log.warning("Alert not sent. %s", exc)
                    self.error, self._retry_at = str(exc), now + RETRY_AFTER
                    return
            self.error = self._retry_at = None
            if set(news) != known:
                # Dropping what no longer applies lets it be news again if it comes back.
                with self.service.db.connect() as conn:
                    set_setting(conn, "alerted", json.dumps(sorted(news)))

    def _news(self) -> dict[str, tuple[str, str]]:
        """Everything worth a message now: a lasting key, then a heading and a line of text."""
        today, scan = self.service.today(), self.service.scan()
        symbol = self.service.market.currency_symbol
        out: dict[str, tuple[str, str]] = {}
        for warning in today["warnings"]:
            # The figures in a warning change daily; the warning itself hasn't.
            out["limit:" + re.sub(r"[\d.]+%", "", warning)] = ("Your limits", warning)
        for h in today["sell"]:
            key = f"sell:{h['symbol']}:{h['entry_date']}"
            out[key] = ("Sell", f"{h['name']}. {h['advice_reason']}")
        for heading, ideas in (
            ("Claude's new ideas", today["claude"]["buy"]),
            ("New ideas from price trends", today["buy"]),
            ("New emerging share ideas", (today["emerging"] or {"buy": []})["buy"]),
        ):
            for b in ideas:
                key = f"buy:{heading}:{b['symbol']}:{b['suggested_on']}"
                doubt = ". Claude says to avoid it" if b["avoid"] else ""
                out[key] = (heading, f"{b['name']}, up to {symbol}{b['max_price']:,.2f}{doubt}")
        # Breakouts are left out: most days have some, and past ones were not worth buying.
        for row in scan["gaps"]:
            if row["held"]:
                key = f"gap:{row['symbol']}:{scan['prices_date']}"
                text = f"{row['name']} opened {row['gap']:+.1%} and closed {row['move']:+.1%}"
                out[key] = ("Shares you hold that jumped", text)
        return out

    def _message(self, news: dict[str, tuple[str, str]]) -> str:
        groups: dict[str, list[str]] = {}
        for heading, line in news.values():
            groups.setdefault(heading, []).append(line)
        day = self.service.snapshot.panel.dates[-1]
        parts = [f"TradingBridge, closing prices for {day}"]
        parts += [
            "\n".join([heading, *(f"• {x}" for x in lines)]) for heading, lines in groups.items()
        ]
        text = "\n\n".join(parts)
        return text if len(text) <= MAX_LENGTH else text[: MAX_LENGTH - 1] + "…"


def main() -> None:
    logging.getLogger("httpx").setLevel(logging.WARNING)
    token = os.environ.get("TB_TELEGRAM_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set TB_TELEGRAM_TOKEN in .env first, then run `docker compose up -d`.")
    try:
        chats = Telegram(token).chats()
    except AlertError as exc:
        raise SystemExit(str(exc)) from None
    if not chats:
        raise SystemExit("Nobody has written to the bot yet. Send it any message, then try again.")
    for chat_id, name in chats.items():
        print(f"TB_TELEGRAM_CHAT={chat_id}   # {name}")


if __name__ == "__main__":
    main()
