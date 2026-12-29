"""Verify first with PyJWT, then exercise the actual SSO profile (no copied validator)."""

from __future__ import annotations

import hmac
from typing import Any

import jwt
from app.core.token_profiles import validate_claims
from generate import USES


def _decode(bundle: dict[str, Any], token: str) -> dict[str, Any]:
    # The untrusted header selects exactly one RSA signing key from the known fixture set.
    kid = jwt.get_unverified_header(token).get("kid")
    matches = [key for key in bundle["jwks"]["keys"] if key["kid"] == kid]
    if len(matches) != 1:
        raise jwt.InvalidTokenError("Unknown or ambiguous fixture signing key")
    return jwt.decode(
        token,
        jwt.PyJWK.from_dict(matches[0]).key,
        algorithms=["RS256"],
        audience=bundle["audience"],
        issuer=bundle["issuer"],
        options={"require": ["iss", "aud", "sub", "exp", "iat", "token_use"]},
    )


def _id_bindings_valid(payload: dict[str, Any], bindings: dict[str, Any]) -> bool:
    # RP extension: ID tokens do not currently emit security_revision.
    # Typed SDKs must never accept bool or coerce strings.
    if "security_revision" in payload:
        revision = payload["security_revision"]
        if type(revision) is not int or revision < 0:
            return False
    return "nonce" not in bindings or payload.get("nonce") == bindings["nonce"]


def _step_up_bindings_valid(payload: dict[str, Any], bindings: dict[str, Any]) -> bool:
    fields = {
        "subject": "sub",
        "payload_hash": "payload_hash",
        "action": "action",
        "nonce": "nonce",
        "assurance": "acr",
    }
    return all(
        hmac.compare_digest(str(payload.get(field, "")), bindings[key])
        for key, field in fields.items()
    )


def verify(bundle: dict[str, Any], case: dict[str, Any]) -> str:
    try:
        payload = _decode(bundle, case["token"])
        kind = case["kind"]
        validate_claims(payload, bundle["audience"], USES[kind])
        bindings = case["bindings"]
        if kind == "id" and not _id_bindings_valid(payload, bindings):
            return "invalid_token"
        if kind == "step_up" and not _step_up_bindings_valid(payload, bindings):
            return "step_up_binding"
        return "ok"
    except jwt.ExpiredSignatureError:
        return "token_expired"
    except (jwt.PyJWTError, ValueError, TypeError):
        return "invalid_token"
