"""ALXPRGS OIDC discovery. Metadata never designates a new network destination."""

from __future__ import annotations

from dataclasses import dataclass

from .exceptions import DiscoveryError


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
        # This is an ALXPRGS-specific SDK. Only the canonical, same-issuer routes
        # are supported. A loopback/proxy transport never becomes a trusted issuer.
        # BASE_URL and OIDC_ISSUER may intentionally differ on an isolated OP.
        # Both identities are operator-pinned; do not follow a third origin.
        candidate = raw.get("authorization_endpoint")
        prefix = next(
            (
                base.rstrip("/")
                for base in (issuer, transport)
                if candidate == base.rstrip("/") + "/oauth/authorize"
            ),
            None,
        )
        if prefix is None:
            raise DiscoveryError("Untrusted authorization endpoint")
        endpoints = {
            "authorization_endpoint": prefix + "/oauth/authorize",
            "token_endpoint": prefix + "/oauth/token",
            "jwks_uri": prefix + "/.well-known/jwks.json",
            "revocation_endpoint": prefix + "/oauth/revoke",
            "end_session_endpoint": prefix + "/oauth/logout",
        }
        # UserInfo is always fetched through the pinned transport, but its
        # advertised route must still be consistent with the complete profile.
        if raw.get("userinfo_endpoint") != prefix + "/oauth/userinfo":
            raise DiscoveryError("Unsupported ALXPRGS discovery endpoint")
        for key, value in endpoints.items():
            if raw.get(key) != value:
                raise DiscoveryError("Unsupported ALXPRGS discovery endpoint")
        return cls(issuer=issuer, **endpoints)
