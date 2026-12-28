"""Shared auth-cookie naming and attribute policy for HTTPS and dev profiles."""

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


def _cookie_attributes(request: Request, settings: Settings) -> _CookieAttributes:
    return {
        "httponly": True,
        "secure": cookie_requires_secure(request, settings),
        "samesite": "lax",
        "path": "/",
    }


def set_auth_cookie(
    response: Response,
    request: Request,
    settings: Settings,
    value: str,
    *,
    max_age: int,
) -> None:
    response.set_cookie(
        key=get_cookie_name(settings, request),
        value=value,
        max_age=max_age,
        **_cookie_attributes(request, settings),
    )


def set_oidc_interaction_cookie(
    response: Response,
    request: Request,
    settings: Settings,
    value: str,
    *,
    max_age: int,
) -> None:
    """The OIDC interaction is not a session and uses its dedicated cookie."""
    response.set_cookie(
        key=get_oidc_interaction_cookie_name(settings, request),
        value=value,
        max_age=max_age,
        **_cookie_attributes(request, settings),
    )


def clear_auth_cookie(
    response: Response,
    request: Request,
    settings: Settings,
    cookie_name: str | None = None,
) -> None:
    """Expire an auth cookie with the same attributes used to set it."""
    response.delete_cookie(
        key=cookie_name or get_cookie_name(settings, request),
        **_cookie_attributes(request, settings),
    )
