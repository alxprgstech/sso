"""Loopback-only mock: no real user, secret or network upstream; never logs headers/URLs."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


class ProviderState:
    def __init__(self, bundle):
        self.bundle = bundle
        self.keys = bundle["jwks"]
        self.responses = {}
        self.counts = {}

    def record(self, path: str) -> None:
        self.counts[path] = self.counts.get(path, 0) + 1

    def discovery(self, base: str) -> dict:
        names = {
            "authorization_endpoint": "/oauth/authorize",
            "token_endpoint": "/oauth/token",
            "jwks_uri": "/.well-known/jwks.json",
            "userinfo_endpoint": "/oauth/userinfo",
            "revocation_endpoint": "/oauth/revoke",
            "end_session_endpoint": "/oauth/logout",
        }
        return {
            "issuer": self.bundle["issuer"],
            **{key: base + suffix for key, suffix in names.items()},
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
            "code_challenge_methods_supported": ["S256"],
        }

    def response(self, key: tuple[str, str], base: str, request: dict) -> tuple:
        fixture = {c["name"]: c["token"] for c in self.bundle["cases"]}
        defaults = {
            ("GET", "/.well-known/openid-configuration"): (200, self.discovery(base)),
            ("GET", "/.well-known/jwks.json"): (200, self.keys),
            ("POST", "/oauth/token"): (
                200,
                {
                    "access_token": fixture.get("access.valid"),
                    "id_token": fixture.get("id.valid"),
                    "token_type": "Bearer",
                    "expires_in": 900,
                },
            ),
            ("GET", "/oauth/userinfo"): (
                200,
                {"sub": "00000000-0000-4000-8000-000000000001"},
            ),
            ("POST", "/oauth/revoke"): (200, {}),
            ("POST", "/api/v1/step-up/requests"): (201, _step_up_response(base, request)),
            ("POST", "/api/v1/step-up/redeem"): (200, {"proof": fixture.get("step_up.valid")}),
        }
        return self.responses.get(key, (*defaults.get(key, (404, {})), 0))


def _step_up_response(base: str, request: dict) -> dict:
    return {
        "request_token": "fixture-" + "0" * 40,
        "authorization_url": base + "/step-up/fixture-" + "0" * 40,
        "client_name": "contract-client",
        "action": request.get("action", "account.change"),
        "description": request.get("description", "Synthetic"),
        "assurance": "reauth_basic",
        "assurance_label": "Password",
        "payload_hash": request.get("payload_hash", "a" * 64),
        "plans": [{"id": "password", "label": "Password", "methods": ["password"]}],
        "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=120)).isoformat(),
    }


class ProviderHandler(BaseHTTPRequestHandler):
    state: ProviderState

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.serve()

    def do_POST(self):
        self.serve()

    def _request_body(self) -> dict | None:
        n = int(self.headers.get("Content-Length", "0"))
        if n < 0 or n > 16_384:
            self.send_error(413)
            return None
        if not n:
            return {}
        content = self.rfile.read(n)
        if not self.headers.get("content-type", "").startswith("application/json"):
            return {}
        try:
            request = json.loads(content)
        except (ValueError, UnicodeError):
            self.send_error(400)
            return None
        if not isinstance(request, dict):
            self.send_error(400)
            return None
        return request

    def _send_json(self, status: int, body: object) -> None:
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def serve(self):
        path = urlsplit(self.path).path
        self.state.record(path)
        request = self._request_body()
        if request is None:
            return
        base = f"http://127.0.0.1:{self.server.server_port}"
        status, body, delay = self.state.response((self.command, path), base, request)
        time.sleep(delay)
        self._send_json(status, body)


@contextmanager
def mock_provider(bundle):
    state = ProviderState(bundle)

    class Handler(ProviderHandler):
        def __init__(self, *args, **kwargs):
            self.state = state
            super().__init__(*args, **kwargs)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", state
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
