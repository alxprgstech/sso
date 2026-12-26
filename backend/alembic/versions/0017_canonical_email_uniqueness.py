"""Canonical lowercase email uniqueness without merging or deleting accounts.

Existing mixed-case emails are normalized to their canonical lowercase form only
after proving that no case-insensitive duplicates exist.  On a conflict the
migration aborts before modifying any row; resolving accounts stays an explicit
operator action.  Downgrade removes the functional index and cannot restore the
original letter case of previously normalized addresses.
"""

import sqlalchemy as sa
from alembic import op

revision = "0017_canonical_email_uniqueness"
down_revision = "0016_session_assurance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    # Keep the preflight and rewrite in the same writer fence. Counts suffice:
    # never fetch or print raw addresses or complete per-account ID arrays.
    connection.execute(
        sa.text(
            "LOCK TABLE users, pending_registrations, email_verification_tokens IN SHARE ROW EXCLUSIVE MODE"
        )
    )
    for table in ("users", "pending_registrations"):
        # Both tables have an email uniqueness constraint before this migration.
        groups, affected = connection.execute(
            sa.text(
                f"""
                SELECT count(*), coalesce(sum(group_size), 0)
                FROM (
                    SELECT count(*) AS group_size
                    FROM {table}
                    GROUP BY lower(btrim(email))
                    HAVING count(*) > 1
                ) AS collisions
                """
            )
        ).one()
        if groups:
            raise RuntimeError(
                f"Canonical email migration detected {groups} collision group(s) in {table} "
                f"covering {affected} rows; resolve duplicate emails manually; no rows were changed"
            )
    for table in ("users", "pending_registrations", "email_verification_tokens"):
        connection.execute(
            sa.text(
                f"UPDATE {table} SET email = lower(btrim(email)) WHERE email <> lower(btrim(email))"
            )
        )
    op.execute(sa.text("CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email))"))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS uq_users_email_lower"))
