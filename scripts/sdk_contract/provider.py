"""Loopback-only mock: no real user, secret or network upstream; never logs headers/URLs."""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


@contextmanager
def mock_provider(bundle):
    class State:
        def __init__(self):
            self.keys = bundle["jwks"]
            self.responses = {}
            self.counts = {}

    state = State()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.serve()

        def do_POST(self):
            self.serve()

        def serve(self):
            path = urlsplit(self.path).path
            state.counts[path] = state.counts.get(path, 0) + 1
            base = f"http://127.0.0.1:{self.server.server_port}"
            issuer = bundle["issuer"]
            names = {
                "authorization_endpoint": "/oauth/authorize",
                "token_endpoint": "/oauth/token",
                "jwks_uri": "/.well-known/jwks.json",
                "userinfo_endpoint": "/oauth/userinfo",
                "revocation_endpoint": "/oauth/revoke",
                "end_session_endpoint": "/oauth/logout",
            }
            paths = {k: base + suffix for k, suffix in names.items()}
            fixture = {c["name"]: c["token"] for c in bundle["cases"]}
            request = {}
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > 16_384:
                self.send_error(413)
                return
            if n:
                content = self.rfile.read(n)
                if self.headers.get("content-type", "").startswith("application/json"):
                    try:
                        request = json.loads(content)
                    except (ValueError, UnicodeError):
                        self.send_error(400)
                        return
                    if not isinstance(request, dict):
                        self.send_error(400)
                        return
            defaults = {
                ("GET", "/.well-known/openid-configuration"): (
                    200,
                    {
                        "issuer": issuer,
                        **paths,
                        "response_types_supported": ["code"],
                        "subject_types_supported": ["public"],
                        "id_token_signing_alg_values_supported": ["RS256"],
                        "code_challenge_methods_supported": ["S256"],
                    },
                ),
                ("GET", "/.well-known/jwks.json"): (200, state.keys),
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
                ("POST", "/api/v1/step-up/requests"): (
                    201,
                    {
                        "request_token": "fixture-" + "0" * 40,
                        "authorization_url": base + "/step-up/fixture-" + "0" * 40,
                        "client_name": "contract-client",
                        "action": request.get("action", "account.change"),
                        "description": request.get("description", "Synthetic"),
                        "assurance": "reauth_basic",
                        "assurance_label": "Password",
                        "payload_hash": request.get("payload_hash", "a" * 64),
                        "plans": [{"id": "password", "label": "Password", "methods": ["password"]}],
                        "expires_at": (
                            datetime.now(timezone.utc) + timedelta(seconds=120)
                        ).isoformat(),
                    },
                ),
                ("POST", "/api/v1/step-up/redeem"): (
                    200,
                    {"proof": fixture.get("step_up.valid")},
                ),
            }
            status, body, delay = state.responses.get(
                (self.command, path),
                (*defaults.get((self.command, path), (404, {})), 0),
            )
            time.sleep(delay)
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", state
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
