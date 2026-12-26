"""Cross-language wire validation regressions using real signatures and synthetic HTTP."""

import copy
import time

import httpx
import jwt
import pytest
from alxprgs_sso import InvalidTokenError, JwksUnavailableError, ProtocolError
from test_async_core import OP, op
from test_sdk_isolated import _generate_test_jwks_and_key


def _access(private_key, header):
    now = int(time.time())
    return jwt.encode(
        {
            "iss": OP,
            "aud": "rp",
            "sub": "synthetic",
            "iat": now - 1,
            "exp": now + 60,
            "token_use": "access_token",
            "scope": "openid",
        },
        private_key,
        algorithm="RS256",
        headers=header,
    )


@pytest.mark.asyncio
async def test_signed_headers_do_not_designate_an_alternative_key_or_encoding():
    key, jwks, kid = _generate_test_jwks_and_key()
    hits = []
    c, isolated = op(
        lambda request: hits.append(request.url.path) or httpx.Response(200, json=jwks)
    )
    with isolated:
        async with c:
            for header in (
                {"jku": "https://untrusted.example.test/jwks"},
                {"jwk": jwks["keys"][0]},
                {"x5u": "https://untrusted.example.test/cert"},
            ):
                with pytest.raises(InvalidTokenError):
                    await c.validate_access_token(
                        _access(key, {"kid": kid, **header}), audience="rp"
                    )
            assert hits == []
            result = await c.validate_access_token(_access(key, {"kid": kid}), audience="rp")
            assert result.sub == "synthetic"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"key_ops": ["sign"]},
        {"key_ops": ["verify", "sign"]},
        {"d": "AQ"},
        {"p": "AQ"},
        {"e": "AAE"},
        {"e": "Ag"},
    ],
)
async def test_jwks_accepts_only_public_rsa_verification_keys(change):
    _, jwks, _ = _generate_test_jwks_and_key()
    invalid = copy.deepcopy(jwks)
    invalid["keys"][0].update(change)
    c, isolated = op(lambda _: httpx.Response(200, json=invalid))
    with isolated:
        async with c:
            with pytest.raises(JwksUnavailableError):
                await c.get_jwks_async()
            assert c._cached_jwks is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"access_token": ""},
        {"token_type": "MAC"},
        {"token_type": None},
        {"expires_in": -1},
        {"expires_in": True},
        {"expires_in": "300"},
        {"scope": "openid  profile"},
        {"refresh_token": ""},
        {"id_token": "a" * 16385},
    ],
)
async def test_refresh_rejects_malformed_success_response(change):
    response = {
        "access_token": "synthetic-access",
        "token_type": "Bearer",
        "expires_in": 300,
        "refresh_token": "synthetic-refresh",
        "scope": "openid profile",
    }
    hits = []
    c, isolated = op(
        lambda request: hits.append(request.url.path) or httpx.Response(200, json=response | change)
    )
    with isolated:
        async with c:
            with pytest.raises(ProtocolError):
                await c.refresh_token("previous-synthetic-refresh")
    # No automatic retry of a refresh mutation, even when the response is malformed.
    assert hits == ["/oauth/token"]


@pytest.mark.asyncio
async def test_valid_bearer_response_remains_supported():
    c, isolated = op(
        lambda _: httpx.Response(
            200,
            json={"access_token": "synthetic", "token_type": "Bearer", "expires_in": 1},
        )
    )
    with isolated:
        async with c:
            result = await c.refresh_token("previous")
            assert result.access_token == "synthetic"
