"""The app with made-up prices and a stand-in for Claude, on port 8080.

For trying the pages and testing the iOS app without an API key: TB_PASSWORD=dev python <this file>
"""

import os

os.environ["TB_PROVIDER"] = "demo"

import uvicorn  # noqa: E402

from tradingbridge.app import create_app  # noqa: E402
from tradingbridge.config import load_settings  # noqa: E402
from tradingbridge.research import Study, Verdict  # noqa: E402
from tradingbridge.service import Service  # noqa: E402


class StandIn:
    """Rates companies buy, hold and avoid in turn, in made-up words."""

    count = 0

    def study(self, share, facts, today):
        self.count += 1
        url = "https://example.com/results"
        verdict = Verdict(
            view=("avoid", "buy", "hold")[self.count % 3],
            conviction=4,
            summary="Made-up example: profit grew faster than sales and the yearly target went up.",
            results_used="Made-up half-year results",
            reasons=["Made-up example: operating profit up 12%", "Made-up example: target raised"],
            risks=["Made-up example: the next results could disappoint"],
            source_urls=[url],
        )
        return Study(verdict, [{"title": "Example page", "url": url}], "stand-in", 0.3)


if __name__ == "__main__":
    service = Service(load_settings(), researcher=StandIn())
    service.refresh()
    service.reviews.review()
    uvicorn.run(create_app(service), port=8080)
