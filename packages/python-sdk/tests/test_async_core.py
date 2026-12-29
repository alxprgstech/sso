"""Contract tests exercise real clients/ASGI dependency injection with synthetic data."""

import asyncio
import time
from unittest.mock import patch

import httpx
import pytest
from alxprgs_sso import (
    AuthorizationFlow,
    ConfigurationError,
    DiscoveryError,
    InMemoryFlowStore,
    InvalidTokenError,
    JwksUnavailableError,
    ProtocolError,
    SSOClient,
    TokenResponse,
    UserClaims,
)
from alxprgs_sso.fastapi import SSOFastAPISecurity
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from test_sdk_isolated import _generate_test_jwks_and_key

OP = "https://op.example.test"
META = {
    "issuer": OP,
    "authorization_endpoint": OP + "/oauth/authorize",
    "token_endpoint": OP + "/oauth/token",
    "userinfo_endpoint": OP + "/oauth/userinfo",
    "jwks_uri": OP + "/.well-known/jwks.json",
    "revocation_endpoint": OP + "/oauth/revoke",
    "end_session_endpoint": OP + "/oauth/logout",
}


def op(handler):
    client = SSOClient(OP, "rp")
    # Keep the actual client constructor, TLS, redirects and request/response hooks;
    # isolate only its transport.
    real = httpx.AsyncClient
    return client, patch(
        "httpx.AsyncClient",
        side_effect=lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )


@pytest.mark.asyncio
async def test_cached_discovery_and_jwks_singleflight_do_not_block_event_loop():
    _, jwks, _ = _generate_test_jwks_and_key()
    hits = []
    order = []

    async def handler(request):
        hits.append(request.url.path)
        order.append("io")
        await asyncio.sleep(0.02)
        order.append("returned")
        return httpx.Response(200, json=META if "configuration" in request.url.path else jwks)

    c, isolated = op(handler)
    with isolated:
        async with c:
            tasks = [asyncio.create_task(c.discovery()) for _ in range(10)]
            await asyncio.sleep(0.005)
            order.append("event-loop")
            await asyncio.gather(*tasks)
            assert all(
                item == jwks
                for item in await asyncio.gather(*(c.get_jwks_async() for _ in range(8)))
            )
            await asyncio.gather(*(c.get_jwks_async(force_refresh=True) for _ in range(8)))
    assert hits.count("/.well-known/openid-configuration") == 1
    assert hits.count("/.well-known/jwks.json") == 2
    assert order.index("io") < order.index("event-loop") < order.index("returned")
    assert c._http is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"issuer": "https://other.invalid"},
        {"token_endpoint": "https://other.invalid/oauth/token"},
        {"userinfo_endpoint": OP + "/other-route"},
        {"userinfo_endpoint": None},
    ],
)
async def test_untrusted_discovery_not_cached(change):
    c, isolated = op(lambda _: httpx.Response(200, json=META | change))
    with isolated:
        async with c:
            with pytest.raises(DiscoveryError):
                await c.discovery()
            assert c._metadata is None


@pytest.mark.asyncio
async def test_stale_only_on_transient_failure_and_within_limit():
    _, jwks, _ = _generate_test_jwks_and_key()
    response = httpx.Response(200, json=jwks)
    c, isolated = op(lambda _: response)
    with isolated:
        async with c:
            assert await c.get_jwks_async() == jwks
            c._jwks_expires_at = time.monotonic() - 1
            response = httpx.Response(503)
            assert await c.get_jwks_async() == jwks
            for response in [
                httpx.Response(200, content=b"bad"),
                httpx.Response(403),
                httpx.Response(302, headers={"Location": OP}),
            ]:
                with pytest.raises(JwksUnavailableError):
                    await c.get_jwks_async()
            c._jwks_expires_at = time.monotonic() - c.max_stale_seconds - 1
            response = httpx.Response(503)
            with pytest.raises(JwksUnavailableError):
                await c.get_jwks_async()


@pytest.mark.asyncio
async def test_flow_store_is_bounded_atomic_browser_bound_and_expires(monkeypatch):
    s = InMemoryFlowStore(capacity=1, ttl_seconds=1)
    f = AuthorizationFlow(
        "secret-url", "https://rp.example", "verifier-value", "state-value", "nonce-value"
    )
    assert all(v not in repr(f) for v in [f.url, f.verifier, f.state, f.nonce])
    await s.put("b1", f)
    with pytest.raises(ConfigurationError):
        await s.put("b2", f)
    assert await s.take("b2", f.state) is None
    results = await asyncio.gather(s.take("b1", f.state), s.take("b1", f.state))
    assert results == [f, None]
    await s.put("b1", f)
    with patch("alxprgs_sso.flow.time.monotonic", return_value=time.monotonic() + 2):
        assert await s.take("b1", f.state) is None


@pytest.mark.asyncio
async def test_no_response_echo_no_redirect_no_cross_request_cookie():
    sensitive = "synthetic-private-value"
    seen = []

    def handler(req):
        seen.append((req.url.path, req.headers.get("Cookie")))
        return httpx.Response(
            302,
            headers={"Location": "https://other.invalid/", "Set-Cookie": "id=example"},
            content=sensitive.encode(),
        )

    c, isolated = op(handler)
    with isolated:
        async with c:
            for _ in range(2):
                with pytest.raises(ProtocolError) as err:
                    await c.refresh_token(sensitive)
                assert sensitive not in str(err.value)
    assert seen == [("/oauth/token", None), ("/oauth/token", None)]
    assert sensitive not in repr(
        TokenResponse(
            access_token=sensitive, id_token=sensitive, refresh_token=sensitive, expires_in=1
        )
    )


def test_fastapi_distinguishes_invalid_and_unavailable_and_forbidden():
    c = SSOClient(OP, "api")
    s = SSOFastAPISecurity(c)
    app = FastAPI()

    @app.get("/me")
    async def me(user: UserClaims = Depends(s.require_scope("profile"))):
        return {"sub": user.sub}

    with TestClient(app) as tc, patch.object(c, "validate_access_token") as verify:
        assert tc.get("/me").headers["WWW-Authenticate"] == "Bearer"
        headers = {"Authorization": "Bearer test-only"}
        verify.side_effect = InvalidTokenError("sensitive")
        bad = tc.get("/me", headers=headers)
        assert (
            bad.status_code == 401
            and "invalid_token" in bad.headers["WWW-Authenticate"]
            and "sensitive" not in bad.text
        )
        verify.side_effect = JwksUnavailableError("sensitive")
        down = tc.get("/me", headers=headers)
        assert down.status_code == 503 and "WWW-Authenticate" not in down.headers
        verify.side_effect = None
        verify.return_value = UserClaims(sub="1", roles=["admin"], scope="openid")
        forbidden = tc.get("/me", headers=headers)
        assert (
            forbidden.status_code == 403
            and "insufficient_scope" in forbidden.headers["WWW-Authenticate"]
        )
        verify.return_value = UserClaims(sub="1", scope="profile")
        assert tc.get("/me", headers=headers).json() == {"sub": "1"}
        verify.assert_awaited_with("test-only", audience="api")


@pytest.mark.asyncio
async def test_singleflight_outage_and_cancelled_waiter():
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def handler(_):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return httpx.Response(503)

    client, transport = op(handler)
    with transport:
        async with client:
            callers = [asyncio.create_task(client.get_jwks_async()) for _ in range(10)]
            await started.wait()
            callers[0].cancel()
            release.set()
            result = await asyncio.gather(*callers, return_exceptions=True)
            assert isinstance(result[0], asyncio.CancelledError)
            assert all(isinstance(item, JwksUnavailableError) for item in result[1:])
            assert calls == 1


@pytest.mark.asyncio
async def test_bad_forced_refresh_clears_previous_key_even_if_rate_limited():
    _, jwks, _ = _generate_test_jwks_and_key()
    response = httpx.Response(200, json=jwks)
    c, isolated = op(lambda _: response)
    with isolated:
        async with c:
            assert await c.get_jwks_async() == jwks
            response = httpx.Response(200, json={"keys": []})
            with pytest.raises(JwksUnavailableError):
                await c.get_jwks_async(force_refresh=True)
            response = httpx.Response(503)
            with pytest.raises(JwksUnavailableError):
                await c.get_jwks_async(force_refresh=True)
            assert c._cached_jwks is None


def test_sync_jwks_clears_previous_key_on_refusal_and_never_uses_wall_time():
    _, jwks, _ = _generate_test_jwks_and_key()
    response = httpx.Response(200, json=jwks)
    original = httpx.Client
    c = SSOClient(OP, "rp")
    with (
        patch("alxprgs_sso.client.time", wraps=time) as clock,
        patch(
            "httpx.Client",
            side_effect=lambda **kw: original(
                transport=httpx.MockTransport(lambda _: response), **kw
            ),
        ),
    ):
        clock.time.side_effect = AssertionError("wall clock not allowed in cache")
        assert c.get_jwks() == jwks
        response = httpx.Response(403)
        with pytest.raises(JwksUnavailableError):
            c.get_jwks(force_refresh=True)
        response = httpx.Response(503)
        with pytest.raises(JwksUnavailableError):
            c.get_jwks(force_refresh=True)
        assert c._cached_jwks is None


@pytest.mark.asyncio
async def test_validated_refresh_disallows_subject_change():
    c = SSOClient(OP, "rp")
    response = TokenResponse(access_token="synthetic", expires_in=30)
    with (
        patch.object(c, "refresh_token", return_value=response),
        patch.object(
            c, "validate_access_token", return_value=UserClaims(sub="different")
        ) as verify,
    ):
        with pytest.raises(InvalidTokenError):
            await c.refresh("synthetic", expected_subject="original")
        verify.assert_awaited_with("synthetic", audience="rp")
        assert await c.refresh("synthetic", expected_subject="different") == response


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "http_status,body,expected",
    [
        (200, b"not-json", "protocol"),
        (201, b"[]", "protocol"),
        (403, b'{"error":"step_up_policy_denied"}', "step_up_policy"),
        (409, b'{"error":"proof_replayed"}', "step_up_replay"),
        (429, b"not-json", "network"),
        (503, b"not-json", "network"),
    ],
)
async def test_step_up_normalized_transport_and_protocol_outcomes(http_status, body, expected):
    from alxprgs_sso import ProtocolError, SSOError, StepUpRejectedError
    from contract_process import error_code

    c, isolated = op(lambda _: httpx.Response(http_status, content=body))
    with isolated:
        async with c:
            with pytest.raises(SSOError) as err:
                await c._post_step_up("/api/v1/step-up/requests", {})
            assert error_code(err.value) == expected
            if expected == "protocol":
                assert isinstance(err.value, (ProtocolError, StepUpRejectedError))
