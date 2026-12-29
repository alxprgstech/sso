"""One-worker HTTPS demo. No server imports or credentials in logs or RP cookies."""

from __future__ import annotations

import os
import secrets
from contextlib import asynccontextmanager
from typing import AsyncIterator

from alxprgs_sso import (
    DiscoveryError,
    InMemoryFlowStore,
    InvalidTokenError,
    JwksUnavailableError,
    NetworkError,
    ProtocolError,
    SSOClient,
)
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse

REDIRECT = os.environ["SSO_REDIRECT_URI"]  # fixed, pre-registered; never derived from Host
client = SSOClient(
    os.environ["SSO_URL"],
    os.environ["SSO_CLIENT_ID"],
    os.environ.get("SSO_CLIENT_SECRET"),
    expected_issuer=os.environ["SSO_ISSUER"],
)
flows = InMemoryFlowStore()  # replace with shared, atomic TTL store before using multiple workers
COOKIE = "__Host-rp-oidc"
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    async with client:
        yield


app = FastAPI(lifespan=lifespan)


@app.get("/login")
async def login() -> RedirectResponse:
    browser = secrets.token_urlsafe(32)
    flow = await client.begin_flow(store=flows, browser=browser, redirect_uri=REDIRECT)
    response = RedirectResponse(flow.url, status_code=303, headers=HEADERS)
    response.set_cookie(
        COOKIE, browser, max_age=300, httponly=True, secure=True, samesite="lax", path="/"
    )
    return response


@app.get("/callback")
async def callback(request: Request, code: str, state: str) -> JSONResponse:
    try:
        session = await client.complete_flow(
            store=flows, browser=request.cookies.get(COOKIE, ""), code=code, state=state
        )
        # Production: create a NEW opaque RP session ID, store tokens server-side,
        # rotate it at privilege changes; never serialize the token set to the browser.
        response = JSONResponse({"sub": session.user.sub}, headers=HEADERS)
    except (NetworkError, DiscoveryError, JwksUnavailableError):
        response = JSONResponse({"error": "temporarily_unavailable"}, 503, headers=HEADERS)
    except (InvalidTokenError, ProtocolError):
        response = JSONResponse({"error": "login_failed"}, 401, headers=HEADERS)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax", path="/")
    return response
