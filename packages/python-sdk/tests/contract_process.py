"""Private subprocess helpers: input and output are test credentials, never log either."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from alxprgs_sso import (
    AuthorizationError,
    ConfigurationError,
    DiscoveryError,
    InvalidTokenError,
    JwksUnavailableError,
    NetworkError,
    ProtocolError,
    SSOClient,
    SSOError,
    StepUpAuthenticationError,
    StepUpBindingError,
    StepUpExpiredError,
    StepUpPolicyError,
    StepUpReplayError,
    StepUpUnavailableError,
    TokenExpiredError,
)


def isolated_client(
    transport: str,
    issuer: str,
    audience: str,
    secret: str | None = None,
    frontend_url: str | None = None,
) -> SSOClient:
    host = urlsplit(transport).hostname or ""
    if host != "localhost" and not ipaddress.ip_address(host).is_loopback:
        raise ValueError("The compatibility harness requires loopback")
    return SSOClient(
        transport,
        audience,
        secret,
        expected_issuer=issuer,
        transport_profile="local",
        step_up_frontend_url=frontend_url,
    )


# Ordering is intentional: specialized exceptions must precede base SDK errors.
_ERROR_CODES = (
    (StepUpReplayError, "step_up_replay"),
    (StepUpAuthenticationError, "step_up_authentication"),
    (StepUpPolicyError, "step_up_policy"),
    (StepUpUnavailableError, "step_up_unavailable"),
    (StepUpBindingError, "step_up_binding"),
    (StepUpExpiredError, "step_up_expired"),
    (TokenExpiredError, "token_expired"),
    (InvalidTokenError, "invalid_token"),
    (JwksUnavailableError, "jwks_unavailable"),
    (ConfigurationError, "configuration"),
    (NetworkError, "network"),
    (ProtocolError, "protocol"),
    (DiscoveryError, "discovery"),
    (AuthorizationError, "authorization"),
)


def error_code(exc: SSOError) -> str:
    for typ, code in _ERROR_CODES:
        if isinstance(exc, typ):
            return code
    return "unclassified_error"
