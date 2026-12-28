"""Auth cookie deletion attributes must match establishment on HTTPS and dev HTTP."""

from dataclasses import dataclass

import pytest
from app.config import Settings
from app.core.cookies import (
    AuthCookiePolicy,
    clear_auth_cookie,
    get_cookie_name,
    get_oidc_interaction_cookie_name,
    set_auth_cookie,
    set_oidc_interaction_cookie,
)
from fastapi import Request, Response


def _request(scheme: str) -> Request:
    return Request(
        {
            "type": "http",
            "scheme": scheme,
            "path": "/api/v1/auth/logout",
            "headers": [(b"host", b"testserver")],
        }
    )


def _attributes(header: str) -> dict[str, str | bool]:
    result: dict[str, str | bool] = {}
    for part in header.split(";")[1:]:
        key, separator, value = part.strip().partition("=")
        result[key.lower()] = value if separator else True
    return result


def _settings(environment: str) -> Settings:
    if environment == "production":
        # Attribute policy only; production validation is covered by dedicated tests.
        return Settings.model_construct(ENVIRONMENT="production")
    return Settings(_env_file=None, ENVIRONMENT=environment)


@dataclass(frozen=True)
class CookieProfile:
    scheme: str
    environment: str
    session_name: str
    secure: bool


@pytest.fixture(
    params=[
        CookieProfile("https", "development", "__Host-alx_session", True),
        CookieProfile("http", "production", "__Host-alx_session", True),
        CookieProfile("http", "development", "alx_session", False),
    ]
)
def profile(request) -> CookieProfile:
    return request.param


def test_session_cookie_clear_matches_set_attributes(profile):
    settings = _settings(profile.environment)
    request = _request(profile.scheme)
    cookie_name = get_cookie_name(settings, request)
    assert cookie_name == profile.session_name
    policy = AuthCookiePolicy(request, settings)
    set_response = Response()
    set_auth_cookie(set_response, policy, "value", max_age=3600)
    clear_response = Response()
    clear_auth_cookie(clear_response, request, settings)
    set_attrs = assert_set_cookie(set_response, cookie_name, profile.secure)
    assert_expired_cookie(clear_response, cookie_name, profile.secure, set_attrs)


def test_interaction_cookie_clear_matches_set_attributes(profile):
    settings = _settings(profile.environment)
    request = _request(profile.scheme)
    cookie_name = get_oidc_interaction_cookie_name(settings, request)
    assert cookie_name == ("__Host-oidc_interaction" if profile.secure else "oidc_interaction")
    policy = AuthCookiePolicy(request, settings)
    set_response = Response()
    set_oidc_interaction_cookie(set_response, policy, "value", max_age=300)
    clear_response = Response()
    clear_auth_cookie(clear_response, request, settings, cookie_name)
    set_attrs = assert_set_cookie(set_response, cookie_name, profile.secure)
    assert_expired_cookie(clear_response, cookie_name, profile.secure, set_attrs)


def assert_set_cookie(response, cookie_name, expected_secure):
    set_header = response.headers["set-cookie"]
    set_attrs = _attributes(set_header)
    assert set_attrs.get("secure", False) is expected_secure
    assert {"path", "httponly", "samesite", "max-age"} <= set_attrs.keys()
    assert "domain" not in set_attrs
    assert set_header.startswith(f"{cookie_name}=")

    return set_attrs


def assert_expired_cookie(response, cookie_name, expected_secure, set_attrs):
    clear_header = response.headers["set-cookie"]
    clear_attrs = _attributes(clear_header)
    assert clear_header.startswith(f"{cookie_name}=")
    assert str(clear_attrs["max-age"]) == "0"
    assert clear_attrs["path"] == "/"
    assert "httponly" in clear_attrs
    assert str(clear_attrs["samesite"]).lower() == "lax"
    assert "domain" not in clear_attrs
    assert clear_attrs.get("secure", False) is expected_secure
    assert clear_attrs.get("secure", False) == set_attrs.get("secure", False)
    assert "httponly" in set_attrs
    assert clear_attrs["samesite"] == set_attrs["samesite"]
