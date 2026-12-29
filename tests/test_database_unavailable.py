"""Transient PostgreSQL failures become safe JSON 503 without masking bugs."""

from __future__ import annotations

import logging

import pytest
from app.database import connect_args_for_database_url, get_db
from app.legal import REQUIRED_DOCUMENTS
from app.logging_config import SafeFormatter
from app.main import app
from fastapi.testclient import TestClient
from sqlalchemy.exc import DataError, IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.exc import TimeoutError as DatabasePoolTimeout

FORBIDDEN_MARKERS = (
    "select ",
    "insert ",
    "update ",
    "postgresql://",
    "db.internal",
    "sso_secret",
    "private@example.test",
    "connection refused",
    "password=",
)


def sqlalchemy_error(kind):
    statement = "SELECT secret FROM users WHERE email = 'private@example.test'"
    params = {"password": "sso_secret"}  # pragma: allowlist secret -- synthetic fixture
    driver_error = Exception(
        "connection to server at db.internal port 5432 failed: "
        "postgresql://sso_user:sso_secret@db.internal/prod connection refused"  # pragma: allowlist secret -- synthetic fixture
    )
    return kind(statement, params, driver_error)


class FailingSession:
    def __init__(self, error):
        self.error = error

    async def scalar(self, *args, **kwargs):
        raise self.error

    async def execute(self, *args, **kwargs):
        raise self.error

    async def rollback(self):
        raise RuntimeError("rollback failed on broken connection")

    async def close(self):
        return None


@pytest.fixture
def failing_client():
    client = TestClient(app, raise_server_exceptions=False)

    def override(error):
        async def _get_db():
            yield FailingSession(error)

        app.dependency_overrides[get_db] = _get_db

    yield client, override
    app.dependency_overrides.pop(get_db, None)
    client.close()


def assert_safe_error_body(response):
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["retry-after"] == "2"
    lowered = response.text.lower()
    assert all(marker not in lowered for marker in FORBIDDEN_MARKERS)


def test_me_returns_safe_json_503_when_database_is_unavailable(failing_client, caplog):
    client, override = failing_client
    override(sqlalchemy_error(OperationalError))
    client.cookies.set("alx_session", "synthetic")
    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/v1/auth/me")
    assert response.status_code == 503
    assert response.json() == {
        "error": "service_unavailable",
        "detail": "Сервис временно недоступен. Повторите попытку позже.",
    }
    assert_safe_error_body(response)
    logs = "\n".join(SafeFormatter().format(record) for record in caplog.records).lower()
    assert all(marker not in logs for marker in FORBIDDEN_MARKERS)
    assert "database_unavailable" in logs


def test_database_checkout_timeout_uses_safe_temporary_error_only(failing_client):
    client, override = failing_client
    client.cookies.set("alx_session", "synthetic")
    override(DatabasePoolTimeout("db.internal checkout timeout"))
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 503
    assert response.json()["error"] == "service_unavailable"
    assert_safe_error_body(response)

    override(TimeoutError("non-database timeout"))
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 500
    assert "service_unavailable" not in response.text


def test_registration_returns_safe_json_503_when_database_is_unavailable(failing_client):
    client, override = failing_client
    override(sqlalchemy_error(OperationalError))
    response = client.post(
        "/api/v1/auth/register",
        json={
            "terms_accepted": True,
            "data_processing_consent": True,
            "legal_versions": REQUIRED_DOCUMENTS,
            "username": "safe_registration",
            "email": "safe@example.test",
            "password": "SafeRegistration2026!",  # pragma: allowlist secret -- synthetic fixture
            "confirm_password": "SafeRegistration2026!",  # pragma: allowlist secret -- synthetic fixture
        },
    )
    assert response.status_code == 503
    assert response.json()["error"] == "service_unavailable"
    assert_safe_error_body(response)


def test_oauth_paths_use_oauth_temporarily_unavailable_format(failing_client):
    client, override = failing_client
    override(sqlalchemy_error(OperationalError))
    response = client.get(
        "/oauth/authorize",
        params={
            "client_id": "client_synthetic",
            "redirect_uri": "https://app.example.test/callback",
            "response_type": "code",
            "scope": "openid",
            "state": "s" * 16,
            "code_challenge": "A" * 43,
            "code_challenge_method": "S256",
        },
    )
    assert response.status_code == 503
    body = response.json()
    assert body["error"] == "temporarily_unavailable"
    assert body["error_description"]
    assert_safe_error_body(response)


def test_integrity_error_still_returns_safe_409(failing_client):
    client, override = failing_client
    override(sqlalchemy_error(IntegrityError))
    client.cookies.set("alx_session", "synthetic")
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 409
    assert response.json() == {
        "error": "conflict",
        "detail": "Изменение конфликтует с существующими данными",
    }
    lowered = response.text.lower()
    assert all(marker not in lowered for marker in FORBIDDEN_MARKERS)


@pytest.mark.parametrize("error_kind", [ProgrammingError, DataError])
def test_programming_and_data_errors_are_not_masked_as_503(failing_client, error_kind):
    client, override = failing_client
    override(sqlalchemy_error(error_kind))
    client.cookies.set("alx_session", "synthetic")
    response = client.get("/api/v1/auth/me")
    assert response.status_code == 500
    assert response.status_code != 503
    assert "service_unavailable" not in response.text


def test_health_routes_keep_their_own_503_contracts(failing_client):
    client, override = failing_client
    override(sqlalchemy_error(OperationalError))
    ready = client.get("/health/ready")
    identity = client.get("/health/identity")
    assert ready.status_code == 503
    assert ready.json() == {"status": "unavailable", "database": "disconnected"}
    assert identity.status_code == 503
    assert identity.json()["status"] == "unavailable"
    assert identity.json()["database"] == "disconnected"
    assert "service_unavailable" not in ready.text


def test_database_connection_attempts_are_bounded_per_driver():
    psycopg_url = (
        "postgresql+psycopg://user:pass@localhost/db"  # pragma: allowlist secret -- synthetic URL
    )
    asyncpg_url = (
        "postgresql+asyncpg://user:pass@localhost/db"  # pragma: allowlist secret -- synthetic URL
    )
    assert connect_args_for_database_url(psycopg_url) == {"connect_timeout": 5}
    assert connect_args_for_database_url(asyncpg_url) == {"timeout": 5}
    assert connect_args_for_database_url("sqlite://") == {}
