import pytest
from fastapi.testclient import TestClient

from tradingbridge.app import create_app


@pytest.fixture
def client(service):
    with TestClient(create_app(service)) as client:
        yield client


@pytest.fixture
def signed_in(client):
    token = client.post("/api/v1/login", json={"password": "secret"}).json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return client


def test_every_private_route_needs_signing_in(client):
    paths = client.get("/openapi.json").json()["paths"]
    checked = 0
    for path, methods in paths.items():
        if path in ("/api/v1/login", "/api/v1/health"):
            continue
        for method in methods:
            url = path.replace("{symbol}", "BARC.L").replace("{order_id}", "1")
            assert client.request(method, url, json={}).status_code == 401, (method, path)
            checked += 1
    assert checked == 16


def test_wrong_passwords_are_limited(client):
    codes = [client.post("/api/v1/login", json={"password": "no"}).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_sign_out_ends_the_session(signed_in):
    assert signed_in.get("/api/v1/status").status_code == 200
    assert signed_in.post("/api/v1/logout").status_code == 204
    assert signed_in.get("/api/v1/status").status_code == 401


def test_before_and_after_prices_load(signed_in, service):
    assert signed_in.get("/api/v1/status").json()["ready"] is False
    assert signed_in.get("/api/v1/today").status_code == 503
    service.refresh()
    for path in ("today", "shares", "portfolio", "habits", "performance", "scan", "emerging"):
        assert signed_in.get(f"/api/v1/{path}").status_code == 200, path
    for path in ("shares/BARC.L", "shares/FCH.L"):
        assert signed_in.get(f"/api/v1/{path}").status_code == 200, path
    assert signed_in.get("/api/v1/shares/NOPE").status_code == 404


def test_order_checks(signed_in, service):
    service.refresh()

    def order(**body):
        return signed_in.post("/api/v1/orders", json=body).status_code

    assert order(side="buy", symbol="BARC.L", amount=500) == 201
    assert order(side="buy", symbol="BARC.L", amount=-5) == 422
    assert order(side="buy", symbol="NOPE", amount=5) == 409
    assert order(side="sell", symbol="BARC.L", shares=1) == 409
    assert signed_in.delete("/api/v1/orders/1").status_code == 204
    assert signed_in.delete("/api/v1/orders/1").status_code == 404


def test_limits_are_saved_and_checked(signed_in, service):
    service.refresh()
    assert signed_in.put("/api/v1/limits", json={"max_fall": 0.2, "max_share": 0.1}).is_success
    assert signed_in.get("/api/v1/habits").json()["limits"] == {"max_fall": 0.2, "max_share": 0.1}
    bad = signed_in.put("/api/v1/limits", json={"max_fall": 0, "max_share": 5})
    assert bad.status_code == 422


def test_website_is_served(client):
    page = client.get("/")
    assert "TradingBridge" in page.text
    assert "default-src 'self'" in page.headers["Content-Security-Policy"]
