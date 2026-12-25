"""Claude's side is played by a fake server, so these need no key and cost nothing."""

import json

import anthropic
import httpx2
import pytest

from tradingbridge.config import Share
from tradingbridge.research import ClaudeResearcher, ResearchError, ResearchUnavailable

GOOD = "https://example.com/results"
ANSWER = {
    "view": "buy",
    "conviction": 4,
    "summary": "Profits rose.",
    "results_used": "Half-year results, 31 July",
    "reasons": ["Sales up 5%"],
    "risks": ["Debt"],
    "source_urls": [GOOD, "https://made-up.example/page"],
}
SEARCH = [
    {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {}},
    {
        "type": "web_search_tool_result",
        "tool_use_id": "srvtoolu_1",
        "content": [
            {
                "type": "web_search_result",
                "url": GOOD,
                "title": "Results",
                "encrypted_content": "abc",
                "page_age": None,
            }
        ],
    },
]


def text(value):
    return {"type": "text", "text": value if isinstance(value, str) else json.dumps(value)}


def reply(content, stop="end_turn", container=None):
    """One streamed answer in the API's event format."""
    usage = {
        "input_tokens": 100_000,
        "output_tokens": 5_000,
        "server_tool_use": {"web_search_requests": 2, "web_fetch_requests": 0},
    }
    message = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": usage,
    }
    events = [{"type": "message_start", "message": message}]
    for i, block in enumerate(content):
        events.append({"type": "content_block_start", "index": i, "content_block": block})
        events.append({"type": "content_block_stop", "index": i})
    delta = {"stop_reason": stop, "stop_sequence": None, "container": container}
    events.append({"type": "message_delta", "delta": delta, "usage": usage})
    events.append({"type": "message_stop"})
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=body)


@pytest.fixture
def ask(market):
    def run(*replies):
        requests, waiting = [], list(replies)

        def handle(request):
            requests.append(json.loads(request.content))
            return waiting.pop(0)

        client = anthropic.Anthropic(
            api_key="test",
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handle)),
        )
        researcher = ClaudeResearcher(market, "test", "claude-opus-5-6", client)
        share = Share("BARC.L", "Barclays", "Banks")
        return researcher.study(share, ["Up 10%"], "Friday 25 December 2026"), requests

    return run


def test_reads_the_final_answer_and_keeps_only_real_sources(ask):
    study, (request,) = ask(reply([text("Let me look."), *SEARCH, text(ANSWER)]))
    assert study.verdict.view == "buy"
    assert study.sources == [{"title": "Results", "url": GOOD}]
    assert study.cost == pytest.approx(0.4 + 0.1 + 0.02)
    assert "Barclays" in request["messages"][0]["content"]
    assert request["output_config"]["format"]["schema"]["additionalProperties"] is False


def test_carries_on_after_a_pause(ask):
    box = {"id": "container_1", "expires_at": "2026-12-25T13:00:00Z"}
    study, requests = ask(reply(SEARCH, "pause_turn", box), reply([text(ANSWER)]))
    assert study.sources and study.cost == pytest.approx(2 * 0.52)
    assert requests[1]["container"] == "container_1"
    assert [m["role"] for m in requests[1]["messages"]] == ["user", "assistant"]


@pytest.mark.parametrize(
    "answer",
    [
        reply([text(ANSWER)], "max_tokens"),
        reply([], "refusal"),
        reply([*SEARCH, text("{}")]),
        reply([text(ANSWER)]),  # says buy, but never saw the page it names
    ],
)
def test_unusable_answers_are_not_ideas(ask, answer):
    with pytest.raises(ResearchError) as caught:
        ask(answer)
    assert caught.value.cost == pytest.approx(0.52)


@pytest.mark.parametrize("code, words", [(401, "API key"), (400, "credit"), (529, "available")])
def test_account_problems_stop_the_review(ask, code, words):
    error = {"type": "error", "error": {"type": "x", "message": "Your credit balance is too low"}}
    with pytest.raises(ResearchUnavailable, match=words):
        ask(httpx2.Response(code, json=error))
