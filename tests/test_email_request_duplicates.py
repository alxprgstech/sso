"""Anonymous verification requests handle legacy case-variant duplicates neutrally."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.api.mfa import EmailRequestContext, _request_unverified_email
from app.config import get_settings
from app.database import get_db
from app.main import app
from app.models.user import User
from fastapi.testclient import TestClient


class DuplicateUsersSession:
    def __init__(self, users):
        self.users = users

    async def execute(self, *args, **kwargs):
        result = MagicMock()
        result.scalar_one = MagicMock(return_value=1)
        result.scalar_one_or_none = MagicMock(return_value=None)
        result.scalars.return_value.all.return_value = self.users
        return result


@pytest.mark.asyncio
async def test_request_unverified_email_ignores_ambiguous_duplicates(monkeypatch):
    sent = AsyncMock()
    monkeypatch.setattr("app.api.mfa.EmailVerificationService.send_verification", sent)
    users = [
        User(id=__import__("uuid").uuid4(), username="dup_one", email="dup@example.test"),
        User(id=__import__("uuid").uuid4(), username="dup_two", email="DUP@example.test"),
    ]
    context = EmailRequestContext(
        request=SimpleNamespace(),
        db=DuplicateUsersSession(users),
        settings=get_settings(),
    )
    await _request_unverified_email(context, "  DuP@Example.Test ")
    sent.assert_not_awaited()


def test_anonymous_email_request_with_duplicate_rows_returns_neutral_200(monkeypatch):
    users = [
        User(id=__import__("uuid").uuid4(), username="dup_one", email="dup@example.test"),
        User(id=__import__("uuid").uuid4(), username="dup_two", email="DUP@example.test"),
    ]
    session = DuplicateUsersSession(users)

    async def override_get_db():
        yield session

    async def no_rate_limit(*args, **kwargs):
        return None

    monkeypatch.setattr("app.core.rate_limit.check_email_request_rate_limit", no_rate_limit)
    from app.api.deps import get_optional_current_user

    sent = AsyncMock()
    monkeypatch.setattr("app.api.mfa.EmailVerificationService.send_verification", sent)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_optional_current_user] = lambda: None
    client = TestClient(app)
    try:
        response = client.post("/api/v1/mfa/email/request", json={"email": "DUP@Example.Test"})
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_optional_current_user, None)
        client.close()
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert "Если указанный адрес зарегистрирован" in response.json()["message"]
    sent.assert_not_awaited()


@pytest.mark.asyncio
async def test_optional_identity_does_not_convert_policy_or_infrastructure_errors_to_anonymous(
    monkeypatch,
):
    from app.api import deps
    from app.core.exceptions import AuthenticationException, AuthorizationException
    from sqlalchemy.exc import TimeoutError as DatabasePoolTimeout

    request = SimpleNamespace(cookies={"session": "synthetic"})
    monkeypatch.setattr(deps, "get_cookie_name", lambda *_args: "session")
    monkeypatch.setattr(
        deps, "get_current_session", AsyncMock(side_effect=AuthenticationException())
    )
    assert await deps.get_optional_current_user(request, object(), get_settings()) is None

    monkeypatch.setattr(deps, "get_current_session", AsyncMock(side_effect=DatabasePoolTimeout()))
    with pytest.raises(DatabasePoolTimeout):
        await deps.get_optional_current_user(request, object(), get_settings())

    monkeypatch.setattr(deps, "get_current_session", AsyncMock(return_value=object()))
    monkeypatch.setattr(deps, "get_current_user", AsyncMock(side_effect=AuthorizationException()))
    with pytest.raises(AuthorizationException):
        await deps.get_optional_current_user(request, object(), get_settings())
