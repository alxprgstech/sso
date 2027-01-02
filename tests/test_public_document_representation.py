"""The four negotiated routes share public content, never identity or writable state."""

import hashlib
import re
from base64 import b64encode
from pathlib import Path

import pytest
from app.api.public_documents import PATHS, _plain, render, router
from app.legal import DOCUMENTS, REQUIRED_DOCUMENTS, validate_versions
from fastapi import FastAPI
from fastapi.testclient import TestClient

app = FastAPI(redirect_slashes=False)
app.include_router(router)
web = TestClient(app)
ROOT = Path(__file__).resolve().parents[1]


def _assert_document_body_parity(doc, md):
    assert md.content == render(doc)
    for field in ("version", "title", "status"):
        assert _plain(doc[field]) in md.text
    for paragraph in doc["paragraphs"]:
        assert _plain(paragraph) in md.text


def _assert_document_headers(md):
    assert md.headers["content-type"] == "text/markdown; charset=utf-8"
    assert md.headers["etag"] == f'"md-{hashlib.sha256(md.content).hexdigest()}"'
    assert md.headers["vary"] == "Accept"
    assert md.headers["cache-control"] == "public, max-age=300, must-revalidate"
    assert md.headers["x-content-type-options"] == "nosniff"


def _assert_conditional_and_anonymous_head(path, md):
    head = web.head(path, headers={"Accept": "text/markdown", "Cookie": "example=fixture"})
    assert head.content == b"" and head.status_code == 200 and head.headers == md.headers
    cached = web.get(
        path, headers={"Accept": "text/markdown", "If-None-Match": "W/" + md.headers["etag"]}
    )
    assert cached.status_code == 304 and not cached.content and "content-type" not in cached.headers
    assert all(cached.headers[k] == md.headers[k] for k in ("etag", "vary", "cache-control"))
    assert "set-cookie" not in cached.headers
    assert (
        web.get(
            path, headers={"Accept": "text/markdown", "If-None-Match": '"html-other"'}
        ).status_code
        == 200
    )


@pytest.mark.parametrize("path", PATHS)
def test_content_parity_conditional_and_anonymous_head(path):
    doc = next(d for d in DOCUMENTS if d["path"] == path)
    md = web.get(path + "?ai_mode=on")
    _assert_document_body_parity(doc, md)
    _assert_document_headers(md)
    _assert_conditional_and_anonymous_head(path, md)


@pytest.mark.parametrize(
    ("accept", "query", "expected"),
    [
        ("text/html", "", "html"),
        ("text/*", "", "html"),
        ("*/*", "", "html"),
        ("text/markdown", "", "md"),
        ("text/markdown, text/html;q=0.9", "", "md"),
        ("text/markdown;q=0", "", "html"),
        ("text/markdown;q=0, */*;q=1", "", "html"),
        ("text/markdown;q=1, text/html;q=1", "", "html"),
        ("application/json", "", "406"),
        ("application/json", "?ai_mode=1", "406"),
        ("text/markdown;q=abc, text/html;q=0", "", "406"),
        ("text/markdown;q=1;q=1, text/html;q=0", "", "406"),
        ("text/markdown;q, text/html;q=0", "", "406"),
        ("text/markdown;q=1.001, text/html;q=0", "", "406"),
        ("text/markdown;q=0.1, text/markdown;q=0.9, text/html;q=0.5", "", "md"),
        ("text/*;q=1, text/markdown;q=0", "?ai_mode=1", "406"),
        ("TEXT/MARKDOWN; charset=utf-8; Q=1.000, TEXT/HTML;q=0", "", "md"),
        ("text/markdown," + "x" * 8192, "", "406"),
        ("text/markdown;q=0", "?ai_mode=1", "406"),
        ("text/*;q=0", "?ai_mode=off", "406"),
        ("text/html, */*;q=0.1", "?ai_mode=true", "md"),
        ("text/markdown", "?ai_mode=0", "html"),
        ("*/*", "?ai_mode=false", "html"),
        ("*/*", "?ai_mode=secret-marker", "400"),
        ("text/markdown", "?ai_mode=1&ai_mode=1", "400"),
        ("text/markdown", "?ai_mode=", "400"),
    ],
)
def test_negotiation(accept, query, expected):
    result = web.get("/privacy" + query, headers={"Accept": accept})
    assertion = {"html": _assert_html, "md": _assert_markdown}.get(expected)
    if assertion is None:
        _assert_refusal(result, accept, query, expected)
    else:
        assertion(result)


def _assert_html(result):
    assert result.status_code == 200 and result.headers["x-accel-redirect"] == "/index.html"


def _assert_markdown(result):
    assert result.status_code == 200 and result.headers["content-type"].startswith("text/markdown;")


def _assert_refusal(result, accept, query, expected):
    assert result.status_code == int(expected)
    assert result.headers["cache-control"] == "no-store" and result.headers["vary"] == "Accept"
    assert "secret-marker" not in result.text and "etag" not in result.headers
    head = web.head("/privacy" + query, headers={"Accept": accept})
    assert head.content == b"" and head.headers == result.headers


def test_scope_and_plain_text():
    assert set(PATHS) == {"/privacy", "/terms", "/cookies", "/data-consent"}
    for path in (
        "/privacy/",
        "/admin",
        "/login",
        "/account",
        "/oauth/token",
        "/step-up",
        "/verify-email",
        "/api/v1/legal/documents",
    ):
        assert web.get(path + "?ai_mode=1", follow_redirects=False).status_code == 404
    assert web.post("/privacy?ai_mode=on").status_code == 405
    assert _plain("  # h\n\n <img> [a](b)  ") == r"\# h \<img\> \[a\]\(b\)"


def test_terms_update_tracks_required_version_not_consent_or_mfa_enrolment():
    terms, consent = [next(d for d in DOCUMENTS if d["id"] == k) for k in ("terms", "data-consent")]
    from app.config import Settings

    for flag in (
        "FEATURE_TOTP_ENABLED",
        "FEATURE_PASSKEY_ENABLED",
        "FEATURE_RECOVERY_CODES_ENABLED",
        "REQUIRE_ADMIN_MFA",
    ):
        assert Settings.model_fields[flag].default is True
    assert "доступны по умолчанию" in " ".join(terms["paragraphs"])
    assert "аварийное отключение" in " ".join(terms["paragraphs"])
    assert REQUIRED_DOCUMENTS == {"terms": terms["version"], "data-consent": consent["version"]}
    assert terms["version"] != consent["version"]
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as stale:
        validate_versions({k: consent["version"] for k in REQUIRED_DOCUMENTS})
    assert stale.value.status_code == 409


def test_maintenance_template_and_install_update_policy():
    asset = (ROOT / "deploy/ec2/maintenance.html").read_bytes()
    styles = re.findall(rb"<style>(.*?)</style>", asset, re.S)
    assert len(styles) == 1
    digest = b64encode(hashlib.sha256(styles[0]).digest()).decode()
    for path in ("deploy/ec2/nginx.conf", "deploy/ec2/bootstrap.sh"):
        text = (ROOT / path).read_text()
        assert "style-src 'sha256-" + digest + "'" in text
        assert "error_page 503 /maintenance.html;" in text and "no-store" in text
    assert b"<script" not in asset and b" src=" not in asset and b" href=" not in asset
    assert b"prefers-color-scheme:dark" in styles[0] and b"<svg " in asset
    palette = (ROOT / "frontend/public/theme/design-tokens.css").read_bytes()
    for color in (b"#f7f8fa", b"#111318", b"#2563eb", b"#090a0c", b"#f5f7fa", b"#3b82f6"):
        assert color in palette and color in styles[0]
    assert (
        '"$here/maintenance.html" /var/www/alxprgs-sso/maintenance.html'
        in (ROOT / "deploy/ec2/bootstrap.sh").read_text()
    )
    assert 'stage / "public/maintenance.html"' in (ROOT / "scripts/build_ec2_bundle.py").read_text()


def test_alx3_markdown_profile_contract():
    maps = (ROOT / "deploy/alx3/nginx-markdown-maps.conf").read_text(encoding="utf-8")
    routes = (ROOT / "deploy/alx3/nginx-markdown-routes.conf").read_text(encoding="utf-8")
    assert set(re.findall(r"^location = (\S+) \{$", routes, re.M)) == set(PATHS)
    assert set(re.findall(r"^location (\S+) \{$", routes, re.M)) == {"@sso_alx3_markdown_document"}
    assert routes.count("error_page 418 = @sso_alx3_markdown_document;") == len(PATHS)
    # Every exact route must retain maintenance behavior despite Nginx's
    # error_page inheritance rule; the named proxy rechecks the same marker.
    assert routes.count("error_page 503 /maintenance.html;") == len(PATHS)
    assert routes.count("if (-f /var/lib/alxprgs-sso-live/maintenance) { return 503; }") == 5
    assert "proxy_pass http://127.0.0.1:8101;" in routes
    assert "proxy_pass_request_headers off;" in routes and "proxy_pass_request_body off;" in routes
    assert "proxy_cache off;" in routes and "proxy_intercept_errors off;" in routes
    assert set(re.findall(r"proxy_set_header (\S+)", routes)) == {
        "Content-Length",
        "Host",
        "Accept",
        "If-None-Match",
        "X-Forwarded-Proto",
        "X-Forwarded-For",
    }
    assert re.search(r'^\s*"GET\|1\|Accept" 1;$', maps, re.M)
    assert re.search(r'^\s*"HEAD\|1\|Accept" 1;$', maps, re.M)
    assert set(re.findall(r"^\s+~\^(/[^$]+)\$ Accept;$", maps, re.M)) == set(PATHS)
    assert '"~*^text/html,.{0,8182}$" 1;' in maps
    assert 'map "$args|$http_accept"' not in maps
    assert "add_header Vary $sso_alx3_markdown_vary always;" in routes
    assert "proxy_hide_header Vary;" in routes


@pytest.mark.parametrize(
    "filename",
    (
        "deploy/alx3/nginx-markdown-maps.conf",
        "deploy/ec2/nginx.conf",
        "deploy/nginx.conf",
        "frontend/nginx.conf",
    ),
)
def test_shipped_nginx_maps_use_separate_bounded_negotiation_and_exact_cases(filename):
    source = (ROOT / filename).read_text(encoding="utf-8")
    prefix = "sso_alx3_markdown" if filename.startswith("deploy/alx3/") else "sso_public"
    assert f"map $args ${prefix}_has_args" in source
    assert f"map $http_accept ${prefix}_fast_html" in source
    assert f'map "${prefix}_has_args|${prefix}_fast_html" ${prefix}_negotiate' in source
    assert 'map "$args|$http_accept"' not in source
    assert '"~*^text/html,.{0,8182}$" 1;' in source
    assert set(re.findall(r"^\s+~\^(/[^$]+)\$ Accept;$", source, re.M)) == set(PATHS)
