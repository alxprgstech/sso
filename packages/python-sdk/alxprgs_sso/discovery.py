"""ALXPRGS OIDC discovery. Metadata never designates a new network destination."""

from __future__ import annotations

from dataclasses import dataclass

from .exceptions import DiscoveryError

_ENDPOINT_PATHS = {
    "authorization_endpoint": "/oauth/authorize",
    "token_endpoint": "/oauth/token",
    "jwks_uri": "/.well-known/jwks.json",
    "revocation_endpoint": "/oauth/revoke",
    "end_session_endpoint": "/oauth/logout",
    "userinfo_endpoint": "/oauth/userinfo",
}


def _canonical_prefix(candidate: object, issuer: str, transport: str) -> str:
    # Both identities are operator-pinned; never follow a third origin.
    for base in (issuer, transport):
        prefix = base.rstrip("/")
        if candidate == prefix + _ENDPOINT_PATHS["authorization_endpoint"]:
            return prefix
    raise DiscoveryError("Untrusted authorization endpoint")


@dataclass(frozen=True, slots=True)
class DiscoveryDocument:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    jwks_uri: str
    revocation_endpoint: str
    end_session_endpoint: str

    @classmethod
    def parse(cls, raw: object, issuer: str, transport: str) -> DiscoveryDocument:
        if not isinstance(raw, dict) or raw.get("issuer") != issuer:
            raise DiscoveryError("Discovery issuer mismatch")
        # A loopback/proxy transport never becomes a trusted issuer. Every route
        # (including UserInfo) must belong to one coherent ALXPRGS profile.
        prefix = _canonical_prefix(raw.get("authorization_endpoint"), issuer, transport)
        endpoints = {key: prefix + path for key, path in _ENDPOINT_PATHS.items()}
        if any(raw.get(key) != value for key, value in endpoints.items()):
            raise DiscoveryError("Unsupported ALXPRGS discovery endpoint")
        # UserInfo is always fetched through the pinned transport.
        endpoints.pop("userinfo_endpoint")
        return cls(issuer=issuer, **endpoints)
