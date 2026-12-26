"""Generate disposable test credentials in memory, never signing keys on disk."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "vectors" / "v1"
ISSUER = "https://issuer.example.test"
AUDIENCE = "contract-client"
SUBJECT = "00000000-0000-4000-8000-000000000001"
NONCE = "synthetic-flow-nonce-1"
ACTION = "account.change"
DIGEST = hashlib.sha256(b"synthetic transaction").hexdigest()
USES = {"access": "access_token", "id": "id_token", "step_up": "external_step_up_proof"}


def read(name: str) -> dict[str, Any]:
    return json.loads((VECTORS / name).read_text(encoding="utf-8"))


def public_key(private_key: Any, kid: str) -> dict[str, str]:
    from jwt.algorithms import RSAAlgorithm

    key = json.loads(RSAAlgorithm.to_jwk(private_key.public_key()))
    return {
        "kty": key["kty"],
        "n": key["n"],
        "e": key["e"],
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
    }


def generate(now: int | None = None) -> dict[str, Any]:
    now = int(time.time()) if now is None else now
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    secondary = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    unsupported = ec.generate_private_key(ec.SECP256R1())
    kid = "fixture-v1"
    result = []
    definitions = read("cases.json")
    seen: set[str] = set()
    for entry in definitions["cases"]:
        name = entry["name"]
        if name in seen:
            raise ValueError(f"duplicate vector {name}")
        seen.add(name)
        kind = entry["kind"]
        claims = {
            "iss": ISSUER,
            "sub": SUBJECT,
            "aud": AUDIENCE,
            "iat": now - 15,
            "exp": now + 900,
            "auth_time": now - 65,
            "token_use": USES[kind],
            "jti": "synthetic-token-id",
            "amr": ["pwd"],
            "acr": "urn:alxprgs:acr:pwd",
            "security_revision": 1,
        }
        bindings = {}
        if kind == "access":
            claims["scope"] = "openid profile"
        else:
            claims["nonce"] = NONCE
            bindings["nonce"] = NONCE
        if kind == "step_up":
            claims.update(
                transaction_id="00000000-0000-4000-8000-000000000002",
                action=ACTION,
                payload_hash=DIGEST,
                acr="reauth_basic",
            )
            bindings.update(
                subject=SUBJECT,
                action=ACTION,
                payload_hash=DIGEST,
                assurance="reauth_basic",
            )
        bindings.update(entry.get("bindings", {}))
        claims.update(entry.get("claims", {}))
        claims.update({k: now + v for k, v in entry.get("times", {}).items()})
        for field in entry.get("omit", []):
            del claims[field]
        signer, algorithm, key_id = key, "RS256", kid
        if entry.get("key") == "other-algorithm":
            signer, algorithm = unsupported, "ES256"
        elif entry.get("key") == "unpublished":
            signer, key_id = secondary, "retired-fixture"
        result.append(
            {
                "name": name,
                "kind": kind,
                "token": jwt.encode(claims, signer, algorithm=algorithm, headers={"kid": key_id}),
                "bindings": bindings,
                "expected": entry["expected"],
            }
        )
    return {
        "version": definitions["version"],
        "issuer": ISSUER,
        "audience": AUDIENCE,
        "now": now,
        "jwks": {"keys": [public_key(key, kid)]},
        "cases": result,
    }


def write_private(path: Path, obj: Any) -> None:
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(obj, handle, separators=(",", ":"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new file inside a disposable test directory")
    parser.add_argument("--now", type=int, help="fixed UTC Unix time for fixture generation")
    args = parser.parse_args()
    write_private(args.output, generate(args.now))
