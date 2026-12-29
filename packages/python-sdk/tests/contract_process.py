"""Private subprocess helpers: input and output are test credentials, never log either."""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass, field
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


@dataclass(frozen=True, slots=True)
class ClientIdentity:
    issuer: str
    audience: str
    secret: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class LocalTransport:
    server_url: str
    frontend_url: str | None = None

    def require_loopback(self) -> None:
        host = urlsplit(self.server_url).hostname or ""
        if host != "localhost" and not ipaddress.ip_address(host).is_loopback:
            raise ValueError("The compatibility harness requires loopback")


def isolated_client(transport: LocalTransport, identity: ClientIdentity) -> SSOClient:
    transport.require_loopback()
    return SSOClient(
        transport.server_url,
        identity.audience,
        identity.secret,
        expected_issuer=identity.issuer,
        transport_profile="local",
        step_up_frontend_url=transport.frontend_url,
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
