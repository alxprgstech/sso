"""Feed the same status, payload and operation to both actual SDK HTTP adapters."""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
from dataclasses import dataclass

from generate import ACTION, DIGEST, ROOT, SUBJECT, read
from provider import ProviderState


@dataclass(frozen=True)
class HttpScenario:
    """One loopback provider, its signed fixture bundle and adapter environment."""

    bundle: dict
    base: str
    state: ProviderState
    env: dict[str, str]

    def request_template(self) -> dict:
        return {
            "issuer": self.bundle["issuer"],
            "audience": self.bundle["audience"],
            "transport": self.base,
            "frontend_url": self.base,
            "secret": secrets.token_urlsafe(24),
            "redirect_uri": "https://rp.example.test/callback",
            "subject": SUBJECT,
            "action": ACTION,
            "assurance": "reauth_basic",
            "description": "SDK test",
            "payload_hash": DIGEST,
            "refresh_token": secrets.token_urlsafe(32),
            "access_token": next(
                c["token"] for c in self.bundle["cases"] if c["name"] == "access.valid"
            ),
            "ttl_seconds": 120,
        }

    def observe(self, lang: str, shared: dict, case: dict) -> str:
        key = (case["method"], case["path"])
        content = case["raw"].encode() if "raw" in case else case["body"]
        self.state.responses[key] = (case["status"], content, 0)
        try:
            proc = subprocess.run(
                _command(lang),
                cwd=ROOT,
                env=self.env,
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
            return result.get("error", "unexpected_success")
        finally:
            del self.state.responses[key]


def _command(lang: str) -> list[str]:
    if lang == "python":
        return [sys.executable, "packages/python-sdk/tests/run_contract_flow.py"]
    return [
        "cargo",
        "run",
        "--quiet",
        "--locked",
        "--manifest-path",
        "packages/rust-sdk/Cargo.toml",
        "--example",
        "contract_flow",
    ]


def http_results(lang: str, scenario: HttpScenario) -> dict[str, str]:
    shared = scenario.request_template()
    return {
        case["name"]: scenario.observe(lang, shared, case) for case in read("http.json")["cases"]
    }
