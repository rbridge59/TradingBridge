import sqlite3

import pytest
from conftest import advance

from tradingbridge.config import Settings
from tradingbridge.db import Database
from tradingbridge.research import ResearchError, ResearchUnavailable, Study, Verdict
from tradingbridge.reviews import AVOID_LASTS
from tradingbridge.service import Service


class FakeResearcher:
    """Answers "hold" unless told otherwise."""

    def __init__(self):
        self.views: dict[str, tuple[str, int]] = {}
        self.errors: dict[str, Exception] = {}
        self.asked: list[str] = []

    def study(self, share, facts, today):
        self.asked.append(share.symbol)
        if share.symbol in self.errors:
            raise self.errors[share.symbol]
        view, conviction = self.views.get(share.symbol, ("hold", 3))
        verdict = Verdict(
            view=view,
            conviction=conviction,
            summary="Profits rose.",
            results_used="Half-year results",
            reasons=["Sales up 5%"],
            risks=["Debt"],
            source_urls=["https://example.com/results"],
        )
        return Study(
            verdict, [{"title": "Results", "url": "https://example.com/results"}], "m", 0.3
        )


@pytest.fixture
def researcher():
    return FakeResearcher()


@pytest.fixture
def service(tmp_path, market, provider, clock, researcher):
    settings = Settings(market, "demo", tmp_path, "secret", auto_refresh=False)
    service = Service(settings, provider, clock, researcher)
    service.refresh()
    return service


def shortlist(service):
    with service.db.connect() as conn:
        return service.reviews._shortlist(conn, service.snapshot)


def claude_picks(service):
    return {p["symbol"]: p for p in service.performance()["claude"]["picks"]}


def test_an_idea_is_bought_after_the_review_and_sold_when_claude_changes_its_mind(
    service, clock, researcher
):
    best, weak, *_ = shortlist(service)
    researcher.views = {best: ("buy", 4), weak: ("buy", 2)}
    before = service.performance()["live"]
    # The review ends on Tuesday afternoon, when that day's opening price is already history.
    clock.now = clock.now.replace(day=2, hour=14)
    assert service.reviews.due()
    service.reviews.review()
    assert len(researcher.asked) == 20 and not service.reviews.due()

    today = service.today()
    assert [b["symbol"] for b in today["claude"]["buy"]] == [best], "weak conviction isn't enough"
    assert today["claude"]["buy"][0]["study"]["summary"] == "Profits rose."
    assert today["claude"]["cost_this_month"] == pytest.approx(6.0)
    assert service.performance()["live"] == before, "the two methods must stay separate"
    service.place_order("buy", best, 500, None)

    clock.now = clock.now.replace(hour=19)
    service.refresh()
    assert claude_picks(service)[best]["entry_date"] is None
    advance(service, clock)
    pick = claude_picks(service)[best]
    assert pick["entry_date"] == "2026-06-03"

    researcher.views = {best: ("avoid", 4)}
    researcher.asked.clear()
    while not service.reviews.due():
        advance(service, clock)
    assert clock.now.date().isoformat() == "2026-06-09"
    assert claude_picks(service)[best]["status"] == "open"
    service.reviews.review()
    assert researcher.asked[0] == best, "running ideas are always studied again"
    assert claude_picks(service)[best]["status"] == "closing"
    holding = service.today()["sell"][0]
    assert holding["symbol"] == best and "Claude" in holding["advice_reason"]
    advance(service, clock)
    assert claude_picks(service)[best]["exit_date"] == "2026-06-10"


def test_a_broken_off_review_carries_on_without_paying_twice(service, clock, researcher):
    symbols = shortlist(service)
    researcher.errors = {
        symbols[1]: ResearchError("no answer", 0.1),
        symbols[5]: ResearchUnavailable("No credit left."),
    }
    service.reviews.review()
    assert researcher.asked == symbols[:6]
    status = service.today()["claude"]
    assert "No credit left." in status["error"] and not status["finished"]
    assert status["studied"] == 5 and status["failed"] == 1
    assert not service.reviews.due(), "wait before trying again"

    researcher.errors.clear()
    researcher.asked.clear()
    clock.now = clock.now.replace(day=2, hour=8)
    assert service.reviews.due()
    service.reviews.review()
    assert researcher.asked == symbols[5:]
    status = service.today()["claude"]
    assert status["finished"] and status["error"] is None and status["studied"] == 20


def test_no_review_on_old_prices_or_without_a_key(service, clock, tmp_path, market, provider):
    clock.now = clock.now.replace(day=2)
    assert not service.reviews.due(), "Tuesday's prices haven't been fetched yet"
    settings = Settings(market, "demo", tmp_path / "x", "secret", claude_key="k")
    settings.data_dir.mkdir()
    assert Service(settings, provider, clock).reviews.researcher is None, "demo prices"
    assert "claude_key" not in repr(settings)


def test_a_database_from_the_first_version_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE suggestions (id INTEGER PRIMARY KEY, symbol TEXT NOT NULL,"
            " signal_date TEXT NOT NULL, signal_close REAL NOT NULL, max_price REAL NOT NULL,"
            " stop_pct REAL NOT NULL, forecast REAL NOT NULL, status TEXT NOT NULL,"
            " entry_date TEXT, exit_signal_date TEXT, exit_date TEXT, exit_reason TEXT)"
        )
        conn.execute(
            "INSERT INTO suggestions (symbol, signal_date, signal_close, max_price, stop_pct,"
            " forecast, status) VALUES ('BARC.L', '2026-01-02', 4, 4.1, 0.1, 0.02, 'open')"
        )
    Database(path)
    with Database(path).connect() as conn:
        row = conn.execute("SELECT * FROM suggestions").fetchone()
    assert row["source"] == "prices" and row["study_id"] is None


def test_a_share_claude_avoids_is_marked_where_another_method_suggests_it(
    service, clock, researcher
):
    idea = service.today()["buy"][0]["symbol"]
    assert service.today()["buy"][0]["avoid"] is None
    researcher.views = {idea: ("avoid", 2)}
    clock.now = clock.now.replace(day=2, hour=8)
    service.reviews.review()
    marked = {b["symbol"]: b["avoid"] for b in service.today()["buy"]}
    assert marked.pop(idea) == {"studied_on": "2026-06-02", "summary": "Profits rose."}
    assert marked and not any(marked.values())
    assert service.share(idea)["avoid"]

    service.place_order("buy", idea, 500, None)
    clock.now = clock.now.replace(hour=19)
    service.refresh()
    advance(service, clock)
    today = service.today()
    running = {r["symbol"]: r["avoid"] for r in today["running"]}
    assert running[idea] and [h["avoid"] for h in today["hold"]] == [running[idea]]

    clock.now += AVOID_LASTS
    assert service.share(idea)["avoid"] is None, "old advice isn't repeated for ever"
    assert service.share(idea)["study"]["view"] == "avoid"
