"""Canonical email migration fails closed on collisions and normalizes safely."""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.core.identity import canonical_email, validate_email
from app.models.mfa import EmailVerificationToken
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


def run_upgrade(sync_session, module):
    class Proxy:
        def get_bind(self):
            return sync_session.connection()

        def execute(self, statement):
            return sync_session.connection().execute(statement)

    original_op = module.op
    module.op = Proxy()
    try:
        module.upgrade()
    finally:
        module.op = original_op


async def _seed_legacy_pair(pg_session, legacy, expected):
    first = User(
        username="migration_case_one",
        email=legacy,
        is_active=True,
        email_verified=True,
    )
    second = User(
        username="migration_case_two",
        email=expected,
        is_active=True,
        email_verified=True,
    )
    pg_session.add_all([first, second])
    await pg_session.flush()
    verification = EmailVerificationToken(
        user_id=first.id,
        token_hash="synthetic-verification-hash",
        email=legacy,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    pg_session.add(verification)
    await pg_session.flush()

    return second, verification


async def _reject_user_collision(pg_session, module, second, canonical_pair):
    legacy, expected = canonical_pair
    with pytest.raises(RuntimeError, match="collision"):
        await pg_session.run_sync(run_upgrade, module)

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
        ("migration_case_one", legacy),
        ("migration_case_two", expected),
    ]
    assert (await pg_session.scalar(text("SELECT to_regclass('uq_users_email_lower')"))) is None

    await pg_session.delete(second)
    await pg_session.flush()


async def _reject_pending_collision(pg_session, module, legacy):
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
        await pg_session.run_sync(run_upgrade, module)
    assert "example.test" not in str(caught.value).lower()
    assert (
        await pg_session.scalar(
            text("SELECT email FROM users WHERE username = 'migration_case_one'")
        )
        == legacy
    )
    await pg_session.delete(pending[1])
    await pg_session.flush()


async def _assert_normalized(pg_session, verification, expected):
    normalized = (
        await pg_session.execute(
            text("SELECT email FROM users WHERE username = 'migration_case_one'")
        )
    ).scalar_one()
    assert normalized == expected
    assert (
        await pg_session.scalar(
            text("SELECT lower(email) FROM users WHERE username = 'migration_case_one'")
        )
    ) == expected
    assert (
        await pg_session.scalar(
            text("SELECT email FROM email_verification_tokens WHERE id = :id"),
            {"id": verification.id},
        )
    ) == expected
    assert (
        await pg_session.scalar(
            text("SELECT email FROM pending_registrations WHERE username = 'pending_0'")
        )
        == "pending@example.test"
    )
    assert await pg_session.scalar(text("SELECT to_regclass('uq_users_email_lower')")) is not None


async def _assert_writer_fence_and_unique_index(pg_session, expected):
    locks = (
        (
            await pg_session.execute(
                text(
                    "SELECT relation::regclass::text FROM pg_locks "
                    "WHERE pid = pg_backend_pid() AND mode = 'ShareRowExclusiveLock' AND granted"
                )
            )
        )
        .scalars()
        .all()
    )
    assert {"users", "pending_registrations", "email_verification_tokens"} <= set(locks)
    with pytest.raises(Exception):
        await pg_session.execute(
            text(
                "INSERT INTO users (id, username, email, is_active, is_superuser, email_verified) "
                "VALUES (gen_random_uuid(), 'migration_case_three', :email, true, false, true)"
            ),
            {"email": expected},
        )
    await pg_session.rollback()


@pytest.mark.parametrize(
    ("legacy", "expected"),
    [
        ("\tCase@Example.Test\u00a0", "case@example.test"),
        ("\u0130@Example.Test", "i\u0307@example.test"),
        ("\u039f\u03a3@Example.Test", "\u03bf\u03c2@example.test"),
    ],
)
async def test_canonical_email_migration_refuses_collisions_then_normalizes(
    pg_session, legacy, expected
):
    assert canonical_email(legacy) == validate_email(legacy) == expected
    module = load_migration()
    module._BATCH = 1  # force keyset pagination across collision candidates
    await pg_session.execute(text("DROP INDEX uq_users_email_lower"))
    second, verification = await _seed_legacy_pair(pg_session, legacy, expected)
    await _reject_user_collision(pg_session, module, second, (legacy, expected))
    await _reject_pending_collision(pg_session, module, legacy)
    await pg_session.run_sync(run_upgrade, module)
    await _assert_normalized(pg_session, verification, expected)
    await _assert_writer_fence_and_unique_index(pg_session, expected)


async def test_migration_refuses_nondefault_column_collation_before_writing(pg_session):
    module = load_migration()
    await pg_session.execute(text("DROP INDEX uq_users_email_lower"))
    await pg_session.execute(
        text('ALTER TABLE users ALTER COLUMN email TYPE varchar(255) COLLATE "C"')
    )
    user = User(
        username="migration_collation",
        email="Legacy@Example.Test",
        is_active=True,
        email_verified=True,
    )
    pg_session.add(user)
    await pg_session.flush()
    with pytest.raises(RuntimeError, match="default deterministic collation"):
        await pg_session.run_sync(run_upgrade, module)
    assert (
        await pg_session.scalar(
            text("SELECT email FROM users WHERE username = 'migration_collation'")
        )
        == "Legacy@Example.Test"
    )


async def test_migration_refuses_unqualified_cardinality_before_writing(pg_session):
    module = load_migration()
    module._MAX_CANONICAL_EMAILS = 1
    await pg_session.execute(text("DROP INDEX uq_users_email_lower"))
    pg_session.add_all(
        [
            User(
                username="migration_bound_one",
                email="One@Example.Test",
                is_active=True,
                email_verified=True,
            ),
            User(
                username="migration_bound_two",
                email="Two@Example.Test",
                is_active=True,
                email_verified=True,
            ),
        ]
    )
    await pg_session.flush()
    with pytest.raises(RuntimeError, match="bounded distinct-email preflight"):
        await pg_session.run_sync(run_upgrade, module)
    assert (
        await pg_session.execute(
            text(
                "SELECT email FROM users WHERE username LIKE 'migration_bound_%' ORDER BY username"
            )
        )
    ).scalars().all() == ["One@Example.Test", "Two@Example.Test"]


async def test_migration_refuses_unicode_expansion_beyond_column_bound(pg_session):
    module = load_migration()
    await pg_session.execute(text("DROP INDEX uq_users_email_lower"))
    legacy = "\u0130" * 249 + "@a.co"
    assert len(legacy) <= 255 < len(canonical_email(legacy))
    pg_session.add(
        User(username="migration_expansion", email=legacy, is_active=True, email_verified=True)
    )
    await pg_session.flush()
    with pytest.raises(RuntimeError, match="length exceeds 255 characters") as caught:
        await pg_session.run_sync(run_upgrade, module)
    assert legacy not in str(caught.value) and "@a.co" not in str(caught.value)
    assert (
        await pg_session.scalar(
            text("SELECT email FROM users WHERE username = 'migration_expansion'")
        )
        == legacy
    )
    assert await pg_session.scalar(text("SELECT to_regclass('uq_users_email_lower')")) is None
