"""Rehearse source-owned SSO Markdown Nginx includes on an isolated loopback TLS edge."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import socket
import ssl
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import NamedTuple

import uvicorn
from app.api.public_documents import PATHS, render, router
from app.legal import DOCUMENTS
from fastapi import FastAPI, Request

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "deploy/alx3"
INDEX = b"<!doctype html><html><body>Isolated SPA shell fixture</body></html>"
MAINTENANCE = b"<!doctype html><html><body>Isolated maintenance fixture</body></html>"
JSON_ROUTES = ("/api/v1/legal/documents", "/.well-known/openid-configuration", "/oauth/token")
NORMAL_ROUTES = (
    "/",
    "/login",
    "/verify-email",
    "/admin",
    "/account",
    "/step-up",
    "/privacy/",
    "/Privacy",
    "/TERMS",
    "/Cookies",
    "/DATA-CONSENT",
)
BROWSER_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
MAX_FAST_PATH_ACCEPT = "text/html," + "x" * 8182


class Reply(NamedTuple):
    status: int
    headers: dict[str, str]
    body: bytes


def run(*args: str) -> bytes:
    return subprocess.run(args, check=True, capture_output=True, timeout=20).stdout


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def make_backend() -> tuple[uvicorn.Server, threading.Thread, int, list[dict[str, str]]]:
    app = FastAPI(redirect_slashes=False)
    app.include_router(router)
    for path in JSON_ROUTES:

        async def json_fixture(request: Request) -> dict[str, str]:
            return {"fixture": request.url.path}

        app.add_api_route(path, json_fixture, methods=["GET", "HEAD"])
    seen: list[dict[str, str]] = []

    @app.middleware("http")
    async def inspect_public_headers(request: Request, call_next):
        if request.url.path in PATHS:
            seen.append(dict(request.headers))
        return await call_next(request)

    server = uvicorn.Server(
        uvicorn.Config(app, access_log=False, log_level="error", lifespan="off")
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(0.02)
    if not server.started:
        server.should_exit = True
        thread.join(5)
        raise RuntimeError("Isolated backend did not start")
    return server, thread, port, seen


def provision(
    tmp: Path, backend_port: int, edge_port: int, map_template: Path | None
) -> tuple[Path, ssl.SSLContext]:
    (tmp / "public").mkdir()
    (tmp / "public/index.html").write_bytes(INDEX)
    (tmp / "public/maintenance.html").write_bytes(MAINTENANCE)
    run(
        "openssl",
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-days",
        "1",
        "-subj",
        "/CN=localhost",
        "-addext",
        "subjectAltName=DNS:localhost",
        "-keyout",
        str(tmp / "key.pem"),
        "-out",
        str(tmp / "cert.pem"),
    )
    # Relocate only the pinned deployment coordinates into a fresh test root.
    # No copy of /etc/nginx, existing vhosts, certificate, release or state.
    maps = (PROFILE / "nginx-markdown-maps.conf").read_text(encoding="utf-8")
    routes = (PROFILE / "nginx-markdown-routes.conf").read_text(encoding="utf-8")
    if map_template is not None:
        # Rehearse the other shipped maps using the same isolated host fixture.
        # Only the pre-server map definitions are tested, not their full vhosts.
        raw = map_template.read_text(encoding="utf-8")
        maps, separator, _ = raw.partition("\nserver {")
        assert separator and "map $http_accept" in maps
        routes = routes.replace("$sso_alx3_markdown_", "$sso_public_")
    assert routes.count("127.0.0.1:8101;") == 1
    assert routes.count("/var/lib/alxprgs-sso-live/maintenance") == 5
    routes = routes.replace("127.0.0.1:8101;", f"127.0.0.1:{backend_port};")
    routes = routes.replace("/var/lib/alxprgs-sso-live/maintenance", str(tmp / "maintenance"))
    (tmp / "maps.conf").write_text(maps, encoding="utf-8")
    (tmp / "routes.conf").write_text(routes, encoding="utf-8")
    headers = """add_header X-Content-Type-Options nosniff always;
add_header X-Frame-Options DENY always;
add_header Referrer-Policy no-referrer always;
add_header Strict-Transport-Security "max-age=31536000" always;
add_header Content-Security-Policy "default-src 'self'" always;"""
    # The fixture models the documented required server-level inheritance.
    # Normal routes remain untouched: the only new content is exact includes.
    config = rf"""
worker_processes 1;
pid {tmp}/nginx.pid;
error_log {tmp}/error.log crit;
events {{ worker_connections 64; }}
http {{
    access_log off;
    # Rehearse the parser length boundary even when an edge allows larger headers.
    large_client_header_buffers 4 16k;
    client_body_temp_path {tmp}/client;
    proxy_temp_path {tmp}/proxy;
    fastcgi_temp_path {tmp}/fastcgi;
    uwsgi_temp_path {tmp}/uwsgi;
    scgi_temp_path {tmp}/scgi;
    types {{ text/html html; application/json json; }}
    default_type application/octet-stream;
    include {tmp}/maps.conf;
    server {{
        listen 127.0.0.1:{edge_port} ssl;
        server_name auth.alxprgs.tech;
        ssl_certificate {tmp}/cert.pem;
        ssl_certificate_key {tmp}/key.pem;
        ssl_protocols TLSv1.2 TLSv1.3;
        root {tmp}/public;
        charset utf-8;
        {headers}
        error_page 503 /maintenance.html;
        location = /maintenance.html {{
            internal;
            add_header Cache-Control no-store always;
            {headers}
        }}
        location ~ ^/(api|oauth|\.well-known|health)/ {{
            if (-f {tmp}/maintenance) {{ return 503; }}
            proxy_pass http://127.0.0.1:{backend_port};
            proxy_set_header Host auth.alxprgs.tech;
        }}
        include {tmp}/routes.conf;
        location = /fixture-status {{ return 418; }}
        location / {{
            if (-f {tmp}/maintenance) {{ return 503; }}
            expires -1;
            try_files $uri $uri/ /index.html;
        }}
    }}
}}
"""
    cfg = tmp / "nginx.conf"
    cfg.write_text(config, encoding="utf-8")
    return cfg, ssl.create_default_context(cafile=str(tmp / "cert.pem"))


def make_client(port: int, context: ssl.SSLContext):
    count = 0

    def request(
        path: str, accept: str | tuple[str, ...] = "*/*", method: str = "GET", **headers: str
    ) -> Reply:
        nonlocal count
        conn = http.client.HTTPSConnection("localhost", port, context=context, timeout=5)
        try:
            if isinstance(accept, tuple):
                conn.putrequest(method, path, skip_host=True)
                conn.putheader("Host", "auth.alxprgs.tech")
                for value in accept:
                    conn.putheader("Accept", value)
                for name, value in headers.items():
                    conn.putheader(name, value)
                conn.endheaders()
            else:
                conn.request(
                    method, path, headers={"Host": "auth.alxprgs.tech", "Accept": accept, **headers}
                )
            response = conn.getresponse()
            raw_headers = response.getheaders()
            vary = [value for key, value in raw_headers if key.lower() == "vary"]
            assert vary in ([], ["Accept"])
            for header in (
                "cache-control",
                "x-content-type-options",
                "x-frame-options",
                "referrer-policy",
                "content-security-policy",
                "strict-transport-security",
            ):
                assert sum(key.lower() == header for key, _ in raw_headers) <= 1
            h = {k.lower(): v for k, v in raw_headers}
            reply = Reply(response.status, h, response.read())
            assert reply.headers["x-content-type-options"] == "nosniff"
            assert reply.headers["x-frame-options"] == "DENY"
            assert reply.headers["referrer-policy"] == "no-referrer"
            assert reply.headers["content-security-policy"]
            assert reply.headers["strict-transport-security"]
            assert "set-cookie" not in reply.headers
            count += 1
            return reply
        finally:
            conn.close()

    return request, lambda: count


def public_checks(request, seen: list[dict[str, str]]) -> None:
    for path in PATHS:
        expected = render(next(doc for doc in DOCUMENTS if doc["path"] == path))
        md = request(path + "?ai_mode=1")
        assert md.status == 200 and md.body == expected
        assert md.headers["content-type"] == "text/markdown; charset=utf-8"
        assert md.headers["cache-control"] == "public, max-age=300, must-revalidate"
        tag = f'"md-{hashlib.sha256(expected).hexdigest()}"'
        assert md.headers["etag"] == tag and md.headers["vary"] == "Accept"
        by_header = request(
            path, "text/markdown", Cookie="synthetic=1", Authorization="Bearer synthetic"
        )
        assert by_header == md or (by_header.body == md.body and by_header.headers["etag"] == tag)
        assert "cookie" not in seen[-1] and "authorization" not in seen[-1]
        head = request(path, "text/markdown", "HEAD")
        assert head.status == 200 and not head.body
        for header in ("content-type", "content-length", "cache-control", "etag", "vary"):
            assert head.headers[header] == md.headers[header]
        cache = request(path, "text/markdown", **{"If-None-Match": "W/" + tag})
        assert cache.status == 304 and not cache.body
        assert all(cache.headers[h] == md.headers[h] for h in ("cache-control", "etag", "vary"))
        html = request(path, "text/html")
        assert html.status == 200 and html.body == INDEX
        assert html.headers["content-type"] == "text/html; charset=utf-8"
        assert html.headers["vary"] == "Accept" and html.headers["etag"] != tag
        assert html.headers["cache-control"] == "no-cache"
        html_query = request(path + "?ai_mode=off", "text/markdown")
        assert html_query.status == 200 and html_query.body == INDEX
        assert (
            html_query.headers["vary"] == "Accept"
            and html_query.headers["cache-control"] == "no-cache"
        )
        cross = request(path, "text/html", **{"If-None-Match": tag})
        assert cross.status == 200 and cross.body == INDEX
        assert (
            request(path, "text/markdown", **{"If-None-Match": html.headers["etag"]}).status == 200
        )
        html_cache = request(path, "text/html", **{"If-None-Match": html.headers["etag"]})
        assert html_cache.status == 304 and not html_cache.body
        assert html_cache.headers["vary"] == "Accept"
        assert html_cache.headers["cache-control"] == "no-cache"
        for query, accept, status in (
            ("?ai_mode=unknown-marker", "*/*", 400),
            ("?ai_mode=1&ai_mode=1", "*/*", 400),
            ("", "application/json", 406),
            ("?ai_mode=1", "text/markdown;q=0", 406),
            ("", MAX_FAST_PATH_ACCEPT + "x", 406),
        ):
            response = request(path + query, accept)
            assert response.status == status and b"unknown-marker" not in response.body
            assert response.headers["cache-control"] == "no-store"
            assert response.headers["vary"] == "Accept" and "etag" not in response.headers
            head = request(path + query, accept, "HEAD")
            assert head.status == status and not head.body
            assert head.headers["content-length"] == response.headers["content-length"]
        preferred = request(path, "text/html;q=0.5,text/markdown;q=0.9")
        assert preferred.body == expected
        assert request(path, "text/html,text/markdown").body == INDEX
        assert request(path, MAX_FAST_PATH_ACCEPT).body == INDEX
        before = len(seen)
        assert request(path + "?view=fixture", BROWSER_ACCEPT).body == INDEX
        assert len(seen) == before + 1
        # A raw delimiter-like query must not accidentally take the no-query fast path.
        before = len(seen)
        assert request(path + "?|text/html,fixture=1", BROWSER_ACCEPT).body == INDEX
        assert len(seen) == before + 1
        repeated = request(path, ("text/html;q=0.4", "text/markdown;q=1"))
        assert repeated.status == 200 and repeated.body == expected
        post = request(path, "text/markdown", "POST")
        assert post.status == 405 and post.headers["vary"] == "Accept"
        assert post.headers["cache-control"] == "no-store"


def normal_checks(request) -> None:
    for path in NORMAL_ROUTES:
        reply = request(path + "?ai_mode=1", "text/markdown")
        assert reply.status == 200 and reply.body == INDEX
        assert reply.headers["content-type"] == "text/html; charset=utf-8"
        assert "vary" not in reply.headers
    assert request("/fixture-status", "text/markdown").status == 418
    for path in JSON_ROUTES:
        reply = request(path + "?ai_mode=1", "text/markdown")
        assert reply.status == 200 and json.loads(reply.body) == {"fixture": path}
        assert reply.headers["content-type"].startswith("application/json")
        assert "vary" not in reply.headers


def maintenance_checks(request, marker: Path) -> None:
    marker.touch(mode=0o644)
    try:
        for path in (*PATHS, *NORMAL_ROUTES, *JSON_ROUTES):
            reply = request(path + "?ai_mode=1", "text/markdown")
            assert reply.status == 503 and reply.body == MAINTENANCE
            assert reply.headers["cache-control"] == "no-store"
    finally:
        marker.unlink()


def main() -> None:
    if not __debug__:
        raise RuntimeError("Acceptance refuses optimized Python (assertions must remain enabled)")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nginx", default=os.environ.get("TEST_NGINX", "nginx"))
    parser.add_argument(
        "--map-template",
        choices=("deploy/ec2/nginx.conf", "deploy/nginx.conf", "frontend/nginx.conf"),
        help="Rehearse only the shipped template's map definitions in the ALX fixture",
    )
    args = parser.parse_args()
    map_template = ROOT / args.map_template if args.map_template else None
    server, thread, backend_port, seen = make_backend()
    edge = None
    try:
        with tempfile.TemporaryDirectory(prefix="sso-alx3-markdown-") as temp:
            tmp = Path(temp)
            edge_port = free_port()
            cfg, context = provision(tmp, backend_port, edge_port, map_template)
            command = [args.nginx, "-p", str(tmp) + "/", "-c", str(cfg)]
            run(*command, "-t")
            edge = subprocess.Popen(
                [*command, "-g", "daemon off;"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
            )
            request, count = make_client(edge_port, context)
            deadline = time.monotonic() + 10
            while True:
                if edge.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError("Isolated Nginx did not start")
                try:
                    request("/")
                    break
                except ConnectionRefusedError:
                    time.sleep(0.02)
            try:
                public_checks(request, seen)
                normal_checks(request)
                # Measure process-local render and loopback TLS separately; no production SLA.
                elapsed_ms = []
                for _ in range(30):
                    start = time.perf_counter_ns()
                    request("/privacy", "text/markdown")
                    elapsed_ms.append((time.perf_counter_ns() - start) / 1_000_000)
                server.should_exit = True
                thread.join(5)
                assert not thread.is_alive()
                maintenance_checks(request, tmp / "maintenance")
                # Ordinary HTML remains static with the backend offline.
                assert request("/privacy", "text/html").body == INDEX
                assert request("/privacy", BROWSER_ACCEPT).body == INDEX
                assert request("/privacy", "text/markdown").status == 502
                assert request("/privacy", "text/markdown").headers["cache-control"] == "no-store"
                print(
                    json.dumps(
                        {
                            "checks": count(),
                            "markdown_bytes": len(render(DOCUMENTS[0])),
                            "loopback_tls_median_ms": round(statistics.median(elapsed_ms), 3),
                            "production_connected": False,
                            "map_template": args.map_template
                            or "deploy/alx3/nginx-markdown-maps.conf",
                            "status": "PASS",
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                )
            finally:
                edge.terminate()
                edge.wait(timeout=5)
                edge = None
    finally:
        if edge is not None and edge.poll() is None:
            edge.terminate()
            edge.wait(timeout=5)
        server.should_exit = True
        thread.join(5)


if __name__ == "__main__":
    main()
