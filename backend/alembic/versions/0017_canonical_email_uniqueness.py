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
    collisions = connection.execute(
        sa.text(
            """
            SELECT lower(btrim(email)) AS canonical_email,
                   array_agg(id::text ORDER BY id::text) AS user_ids
            FROM users
            GROUP BY lower(btrim(email))
            HAVING count(*) > 1
            ORDER BY canonical_email
            """
        )
    ).all()
    if collisions:
        total = sum(len(row.user_ids) for row in collisions)
        raise RuntimeError(
            "Canonical email migration detected "
            f"{len(collisions)} collision group(s) covering {total} users; "
            "resolve case-variant duplicate emails manually; no accounts were changed"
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
