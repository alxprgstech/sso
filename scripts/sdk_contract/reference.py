"""Verify first with PyJWT, then exercise the actual SSO profile (no copied validator)."""

from __future__ import annotations

import hmac
from typing import Any

import jwt
from app.core.token_profiles import validate_claims
from generate import USES


def verify(bundle: dict[str, Any], case: dict[str, Any]) -> str:
    try:
        # Untrusted header is used only to select one RSA signing key from the known fixture set.
        kid = jwt.get_unverified_header(case["token"]).get("kid")
        matches = [k for k in bundle["jwks"]["keys"] if k["kid"] == kid]
        if len(matches) != 1:
            return "invalid_token"
        payload = jwt.decode(
            case["token"],
            jwt.PyJWK.from_dict(matches[0]).key,
            algorithms=["RS256"],
            audience=bundle["audience"],
            issuer=bundle["issuer"],
            options={"require": ["iss", "aud", "sub", "exp", "iat", "token_use"]},
        )
        validate_claims(payload, bundle["audience"], USES[case["kind"]])
        # RP extension: ID tokens do not currently emit security_revision.
        # If exposed by typed SDKs, it must never accept bool or coerce strings.
        if case["kind"] == "id" and "security_revision" in payload:
            revision = payload["security_revision"]
            if type(revision) is not int or revision < 0:
                return "invalid_token"
        bindings = case["bindings"]
        if (
            case["kind"] == "id"
            and "nonce" in bindings
            and payload.get("nonce") != bindings["nonce"]
        ):
            return "invalid_token"
        if case["kind"] == "step_up":
            fields = {
                "subject": "sub",
                "payload_hash": "payload_hash",
                "action": "action",
                "nonce": "nonce",
                "assurance": "acr",
            }
            if not all(
                hmac.compare_digest(str(payload.get(field, "")), bindings[key])
                for key, field in fields.items()
            ):
                return "step_up_binding"
        return "ok"
    except jwt.ExpiredSignatureError:
        return "token_expired"
    except (jwt.PyJWTError, ValueError, TypeError):
        return "invalid_token"
