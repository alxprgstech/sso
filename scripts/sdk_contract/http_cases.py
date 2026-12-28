"""Feed the same status, payload and operation to both actual SDK HTTP adapters."""

from __future__ import annotations

import json
import secrets
import subprocess
import sys

from generate import ACTION, DIGEST, ROOT, SUBJECT, read


def http_results(lang: str, bundle: dict, base: str, state, env: dict[str, str]):
    args = (
        [sys.executable, "packages/python-sdk/tests/run_contract_flow.py"]
        if lang == "python"
        else [
            "cargo",
            "run",
            "--quiet",
            "--locked",
            "--manifest-path",
            "packages/rust-sdk/Cargo.toml",
            "--example",
            "contract_flow",
        ]
    )
    shared = {
        "issuer": bundle["issuer"],
        "audience": bundle["audience"],
        "transport": base,
        "frontend_url": base,
        "secret": secrets.token_urlsafe(24),
        "redirect_uri": "https://rp.example.test/callback",
        "subject": SUBJECT,
        "action": ACTION,
        "assurance": "reauth_basic",
        "description": "SDK test",
        "payload_hash": DIGEST,
        "refresh_token": secrets.token_urlsafe(32),
        "access_token": next(c["token"] for c in bundle["cases"] if c["name"] == "access.valid"),
        "ttl_seconds": 120,
    }
    results = {}
    for case in read("http.json")["cases"]:
        key = (case["method"], case["path"])
        content = case["raw"].encode() if "raw" in case else case["body"]
        state.responses[key] = (case["status"], content, 0)
        try:
            proc = subprocess.run(
                args,
                cwd=ROOT,
                env=env,
                input=json.dumps(shared | {"op": case["op"]}).encode(),
                capture_output=True,
                check=False,
                timeout=300,
            )
            if proc.returncode:
                raise RuntimeError(
                    f"{lang}/{case['name']}: unexpected adapter exit; output withheld"
                )
            result = json.loads(proc.stdout)
            results[case["name"]] = result.get("error", "unexpected_success")
        finally:
            del state.responses[key]
    return results
