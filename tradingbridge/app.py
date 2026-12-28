"""The web server: a JSON API under /api/v1, shared by the website and the iOS app."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .alerts import AlertError
from .config import load_settings
from .practice import OrderError
from .service import NotAvailable, NotReady, Service

WEB_DIR = Path(__file__).parent / "web"
SESSION_LENGTH = timedelta(days=90)
MAX_FAILURES, FAILURE_WINDOW = 10, 300  # wrong passwords allowed per address, per seconds

SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class Login(BaseModel):
    password: str = Field(max_length=500)


class NewOrder(BaseModel):
    side: Literal["buy", "sell"]
    symbol: str = Field(max_length=30)
    amount: float | None = Field(None, gt=0, le=1e9, description="Money to spend, when buying")
    shares: float | None = Field(None, gt=0, le=1e9, description="Shares to sell")
    max_price: float | None = Field(None, gt=0, description="Don't buy if it opens above this")


class Reset(BaseModel):
    starting_cash: float = Field(ge=100, le=10_000_000)


class Limits(BaseModel):
    max_fall: float = Field(ge=0.01, le=1, description="Furthest fall from the highest value")
    max_share: float = Field(ge=0.01, le=1, description="Most of the account in one share")


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_app(service: Service) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if service.settings.auto_refresh:
            service.start()
        yield
        service.stop()

    app = FastAPI(title="TradingBridge", lifespan=lifespan, docs_url=None, redoc_url=None)
    failures: dict[str, list[float]] = defaultdict(list)

    def signed_in(request: Request) -> str:
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() == "bearer" and token:
            with service.db.connect() as conn:
                found = conn.execute(
                    "SELECT 1 FROM sessions WHERE token_hash = ? AND expires_at > ?",
                    (_digest(token), datetime.now(UTC).isoformat()),
                ).fetchone()
            if found:
                return token
        raise HTTPException(401, "Please sign in.")

    public = APIRouter(prefix="/api/v1")
    private = APIRouter(prefix="/api/v1", dependencies=[Depends(signed_in)])

    @public.post("/login")
    def login(body: Login, request: Request) -> dict:
        address = request.client.host if request.client else ""
        now = time.monotonic()
        recent = [t for t in failures[address] if now - t < FAILURE_WINDOW]
        failures[address] = recent
        if len(recent) >= MAX_FAILURES:
            raise HTTPException(429, "Too many wrong passwords. Try again in five minutes.")
        expected = service.settings.password.encode()
        if not hmac.compare_digest(body.password.encode(), expected):
            recent.append(now)
            raise HTTPException(401, "That password isn't right.")
        del failures[address]
        token = secrets.token_urlsafe(32)
        current = datetime.now(UTC)
        with service.db.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE expires_at < ?", (current.isoformat(),))
            conn.execute(
                "INSERT INTO sessions VALUES (?, ?)",
                (_digest(token), (current + SESSION_LENGTH).isoformat()),
            )
        return {"token": token}

    @public.get("/health")
    def health() -> dict:
        return {"ok": True}

    @private.post("/logout", status_code=204)
    def logout(token: str = Depends(signed_in)) -> None:
        with service.db.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_digest(token),))

    @private.get("/status")
    def status() -> dict:
        return service.status()

    @private.post("/refresh", status_code=202)
    def refresh() -> dict:
        service.request_refresh()
        return {"ok": True}

    @private.get("/today")
    def today() -> dict:
        return service.today()

    @private.get("/shares")
    def shares() -> list[dict]:
        return service.list_shares()

    @private.get("/shares/{symbol}")
    def share(symbol: str) -> dict:
        found = service.share(symbol)
        if found is None:
            raise HTTPException(404, "There are no prices for that share.")
        return found

    @private.get("/emerging")
    def emerging() -> dict:
        return service.emerging()

    @private.get("/scan")
    def scan() -> dict:
        return service.scan()

    @private.post("/alerts/test", status_code=204)
    def test_alert() -> None:
        service.alerts.test()

    @private.get("/portfolio")
    def portfolio() -> dict:
        return service.portfolio()

    @private.post("/portfolio/reset", status_code=204)
    def reset(body: Reset) -> None:
        service.reset_account(body.starting_cash)

    @private.get("/habits")
    def habits() -> dict:
        return service.habits()

    @private.put("/limits", status_code=204)
    def limits(body: Limits) -> None:
        service.set_limits(body.max_fall, body.max_share)

    @private.post("/orders", status_code=201)
    def place_order(body: NewOrder) -> dict:
        return {"id": service.place_order(**body.model_dump())}

    @private.delete("/orders/{order_id}", status_code=204)
    def cancel_order(order_id: int) -> None:
        if not service.cancel_order(order_id):
            raise HTTPException(404, "That order is no longer waiting.")

    @private.get("/performance")
    def performance() -> dict:
        return service.performance()

    app.include_router(public)
    app.include_router(private)

    @app.exception_handler(NotReady)
    def not_ready(_: Request, __: NotReady) -> JSONResponse:
        return JSONResponse({"detail": "Prices are still loading."}, 503)

    @app.exception_handler(NotAvailable)
    def not_available(_: Request, __: NotAvailable) -> JSONResponse:
        return JSONResponse({"detail": "This market has no list of smaller companies."}, 404)

    @app.exception_handler(OrderError)
    def bad_order(_: Request, exc: OrderError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 409)

    @app.exception_handler(AlertError)
    def bad_alert(_: Request, exc: AlertError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, 409)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app


def build() -> FastAPI:
    """Entry point for `uvicorn --factory tradingbridge.app:build`."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return create_app(Service(load_settings()))
