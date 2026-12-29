"""Shared auth-cookie naming and attribute policy for HTTPS and dev profiles."""

from dataclasses import dataclass, field
from typing import Literal, TypedDict

from fastapi import Request, Response

from app.config import Settings


def cookie_requires_secure(request: Request, settings: Settings) -> bool:
    """Use Secure and __Host- names on HTTPS or in production."""
    return request.url.scheme == "https" or settings.ENVIRONMENT == "production"


def get_cookie_name(settings: Settings, request: Request) -> str:
    """Return the session cookie name for the request transport profile."""
    if cookie_requires_secure(request, settings):
        return settings.SESSION_COOKIE_NAME
    return "alx_session"


def get_oidc_interaction_cookie_name(settings: Settings, request: Request) -> str:
    if cookie_requires_secure(request, settings):
        return "__Host-oidc_interaction"
    return "oidc_interaction"


class _CookieAttributes(TypedDict):
    httponly: bool
    secure: bool
    samesite: Literal["lax"]
    path: str


@dataclass(frozen=True)
class AuthCookiePolicy:
    """Names and transport attributes are derived only from a request profile."""

    request: Request = field(repr=False)
    settings: Settings = field(repr=False)

    @property
    def session_name(self) -> str:
        return get_cookie_name(self.settings, self.request)

    @property
    def interaction_name(self) -> str:
        return get_oidc_interaction_cookie_name(self.settings, self.request)

    def attributes(self) -> _CookieAttributes:
        return {
            "httponly": True,
            "secure": cookie_requires_secure(self.request, self.settings),
            "samesite": "lax",
            "path": "/",
        }


def set_auth_cookie(
    response: Response,
    policy: AuthCookiePolicy,
    value: str,
    *,
    max_age: int,
) -> None:
    response.set_cookie(
        key=policy.session_name,
        value=value,
        max_age=max_age,
        **policy.attributes(),
    )


def set_oidc_interaction_cookie(
    response: Response,
    policy: AuthCookiePolicy,
    value: str,
    *,
    max_age: int,
) -> None:
    """The OIDC interaction is not a session and uses its dedicated cookie."""
    response.set_cookie(
        key=policy.interaction_name,
        value=value,
        max_age=max_age,
        **policy.attributes(),
    )


def clear_auth_cookie(
    response: Response,
    request: Request,
    settings: Settings,
    cookie_name: str | None = None,
) -> None:
    """Expire an auth cookie with the same attributes used to set it."""
    policy = AuthCookiePolicy(request, settings)
    response.delete_cookie(
        key=cookie_name or policy.session_name,
        **policy.attributes(),
    )
