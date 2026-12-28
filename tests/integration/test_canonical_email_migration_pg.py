"""Canonical email migration fails closed on collisions and normalizes safely."""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.models.registration import PendingRegistration
from app.models.user import User
from sqlalchemy import text

pytestmark = [pytest.mark.postgres, pytest.mark.asyncio]


def load_migration():
    file = (
        Path(__file__).resolve().parents[2]
        / "backend/alembic/versions/0017_canonical_email_uniqueness.py"
    )
    spec = importlib.util.spec_from_file_location("canonical_email_migration", file)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


async def test_canonical_email_migration_refuses_collisions_then_normalizes(pg_session):
    module = load_migration()
    await pg_session.execute(text("DROP INDEX uq_users_email_lower"))
    first = User(
        username="migration_case_one",
        email="\tCase@Example.Test\u00a0",
        is_active=True,
        email_verified=True,
    )
    second = User(
        username="migration_case_two",
        email="case@example.test",
        is_active=True,
        email_verified=True,
    )
    pg_session.add_all([first, second])
    await pg_session.flush()

    def fake_op(connection):
        class Proxy:
            def get_bind(self):
                return connection

            def execute(self, statement):
                return connection.execute(statement)

        return Proxy()

    original_op = module.op

    def run_upgrade(sync_session):
        connection = sync_session.connection()
        module.op = fake_op(connection)
        try:
            module.upgrade()
        finally:
            module.op = original_op

    with pytest.raises(RuntimeError, match="collision"):
        await pg_session.run_sync(run_upgrade)

    rows = (
        await pg_session.execute(
            text(
                "SELECT username, email FROM users "
                "WHERE username IN ('migration_case_one', 'migration_case_two') "
                "ORDER BY username"
            )
        )
    ).all()
    assert [tuple(row) for row in rows] == [
        ("migration_case_one", "\tCase@Example.Test\u00a0"),
        ("migration_case_two", "case@example.test"),
    ]
    assert (await pg_session.scalar(text("SELECT to_regclass('uq_users_email_lower')"))) is None

    await pg_session.delete(second)
    await pg_session.flush()
    pending = [
        PendingRegistration(
            username=f"pending_{index}",
            email=value,
            password_hash="synthetic-hash",
            code_hash="synthetic-code-hash",
            link_hash=f"synthetic-link-{index}",
            request_details={},
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        for index, value in enumerate(("\u3000Pending@Example.Test\r\n", "pending@example.test"))
    ]
    pg_session.add_all(pending)
    await pg_session.flush()
    with pytest.raises(RuntimeError, match="collision group.*pending_registrations") as caught:
        await pg_session.run_sync(run_upgrade)
    assert "example.test" not in str(caught.value).lower()
    assert (
        await pg_session.scalar(
            text("SELECT email FROM users WHERE username = 'migration_case_one'")
        )
        == "\tCase@Example.Test\u00a0"
    )
    await pg_session.delete(pending[1])
    await pg_session.flush()
    await pg_session.run_sync(run_upgrade)

    normalized = (
        await pg_session.execute(
            text("SELECT email FROM users WHERE username = 'migration_case_one'")
        )
    ).scalar_one()
    assert normalized == "case@example.test"
    assert (
        await pg_session.scalar(
            text("SELECT email FROM pending_registrations WHERE username = 'pending_0'")
        )
        == "pending@example.test"
    )
    assert await pg_session.scalar(text("SELECT to_regclass('uq_users_email_lower')")) is not None
    with pytest.raises(Exception):
        await pg_session.execute(
            text(
                "INSERT INTO users (id, username, email, is_active, is_superuser, email_verified) "
                "VALUES (gen_random_uuid(), 'migration_case_three', 'CASE@example.test', true, false, true)"
            )
        )
    await pg_session.rollback()
