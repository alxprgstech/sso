"""Access log route templates stay available without Sentry and never log input."""

import json
import logging
import uuid

from app.logging_config import SafeFormatter
from app.main import app
from app.telemetry import safe_route

CANARIES = [
    "query-secret-never-log",
    "header-secret-never-log",
    "body-secret-never-log",
    "referer-secret-never-log",
    "user-agent-secret-never-log",
    "path-value-secret-never-log",
]


def test_safe_route_templates_available_when_sentry_is_disabled():
    assert safe_route("/api/v1/auth/login") == "/api/v1/auth/login"
    assert (
        safe_route(f"/api/v1/auth/sessions/{uuid.uuid4()}?token={CANARIES[0]}")
        == "/api/v1/auth/sessions/{session_id}"
    )
    assert safe_route(f"/not-registered/{CANARIES[5]}") is None
    assert "/api/v1/auth/login" in {path for path in app.openapi()["paths"]}


def test_access_formatter_emits_route_template_without_request_inputs():
    formatter = SafeFormatter()
    path = f"/api/v1/auth/sessions/{uuid.uuid4()}?token={CANARIES[0]}"
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        1,
        "%s",
        (
            f"10.0.0.1 {CANARIES[1]}",
            "GET",
            path,
            "1.1",
            200,
        ),
        None,
    )
    output = json.loads(formatter.format(record))
    assert output["message"] == "HTTP request"
    assert output["route"] == "/api/v1/auth/sessions/{session_id}"
    assert output["method"] == "GET"
    assert output["status"] == 200
    serialized = json.dumps(output, ensure_ascii=False)
    for canary in CANARIES:
        assert canary not in serialized

    login_record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        1,
        "%s",
        (
            f"10.0.0.1 {CANARIES[1]}",
            "POST",
            f"/api/v1/auth/login?password={CANARIES[0]}",
            "1.1",
            200,
        ),
        None,
    )
    login_output = json.loads(formatter.format(login_record))
    assert login_output["route"] == "/api/v1/auth/login"
    assert all(canary not in json.dumps(login_output) for canary in CANARIES)

    unknown = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        1,
        "%s",
        (
            f"10.0.0.1 {CANARIES[1]}",
            "POST",
            f"/unknown/{CANARIES[5]}?body={CANARIES[2]}",
            "1.1",
            404,
        ),
        None,
    )
    unknown_output = json.loads(formatter.format(unknown))
    assert unknown_output["route"] == "unmatched"
    assert all(canary not in json.dumps(unknown_output) for canary in CANARIES)
