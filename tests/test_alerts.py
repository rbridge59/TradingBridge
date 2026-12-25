import json

import httpx
import pytest
from conftest import advance

from tradingbridge.alerts import AlertError, Alerts, Telegram, make_sender
from tradingbridge.config import Settings


class Phone:
    def __init__(self):
        self.messages, self.broken = [], False

    def send(self, text):
        if self.broken:
            raise AlertError("Telegram can't be reached (ConnectError).")
        self.messages.append(text)


@pytest.fixture
def phone(service):
    phone = Phone()
    service.alerts = Alerts(service, phone)
    return phone


def test_news_is_sent_once(service, clock, phone):
    service.alerts.send_news()
    assert phone.messages == [], "nothing to say before prices load"
    service.refresh()
    names = [b["name"] for b in service.today()["buy"]]
    service.alerts.send_news()
    service.alerts.send_news()
    assert len(phone.messages) == 1
    assert names and all(name in phone.messages[0] for name in names)

    for _ in range(30):
        advance(service, clock)
        before = len(phone.messages)
        service.alerts.send_news()
        service.alerts.send_news()
        assert len(phone.messages) <= before + 1
    lines = [
        x for m in phone.messages for x in m.splitlines() if x.startswith("•") and "up to" in x
    ]
    assert len(lines) == len(set(lines)), "an idea must not be sent twice"


def test_selling_advice_is_sent_and_amounts_are_not(service, clock, phone):
    service.refresh()
    service.place_order("buy", "BARC.L", 1234, None)
    advance(service, clock)
    service.snapshot.forecasts.rank[-1, service.snapshot.panel.index["BARC.L"]] = 0
    service.alerts.send_news()
    assert "Sell\n• Barclays" in phone.messages[-1]
    assert "1,234" not in "".join(phone.messages) and "1234" not in "".join(phone.messages)


def test_a_failed_message_is_tried_again_later(service, clock, phone):
    service.refresh()
    phone.broken = True
    service.alerts.send_news()
    assert "can't be reached" in service.scan()["alerts"]["error"]
    phone.broken = False
    service.alerts.send_news()
    assert phone.messages == []
    clock.now = clock.now.replace(minute=31)
    service.alerts.send_news()
    assert len(phone.messages) == 1 and service.scan()["alerts"]["error"] is None


def test_telegram_requests_and_errors_never_show_the_token():
    seen = []

    def reply(request):
        seen.append((request.url.path, json.loads(request.content)))
        if len(seen) == 1:
            return httpx.Response(200, json={"ok": True, "result": {}})
        if len(seen) == 2:
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        raise httpx.ConnectError(f"failed for {request.url}")

    bot = Telegram("SECRET", "42", httpx.Client(transport=httpx.MockTransport(reply)))
    bot.send("Hello")
    assert seen[0][0] == "/botSECRET/sendMessage"
    assert (seen[0][1]["chat_id"], seen[0][1]["text"]) == ("42", "Hello")
    for expected in ("Unauthorized", "ConnectError"):
        with pytest.raises(AlertError, match=expected) as error:
            bot.send("Hello")
        assert "SECRET" not in str(error.value)


def test_alerts_need_both_settings_and_real_prices(market, tmp_path):
    def sender(provider, token, chat):
        return make_sender(
            Settings(market, provider, tmp_path, "x", telegram_token=token, telegram_chat=chat)
        )

    assert sender("yahoo", "t", "1") is not None
    assert sender("yahoo", "t", "") is None and sender("demo", "t", "1") is None
    assert "hush" not in repr(Settings(market, "yahoo", tmp_path, "x", telegram_token="hush"))
