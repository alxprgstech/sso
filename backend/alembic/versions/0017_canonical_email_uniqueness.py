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


# Freeze the Unicode whitespace recognized by Python 3.11–3.13 str.strip().
# PostgreSQL btrim(value) removes only ASCII space and locale character
# classes differ between deployments. Never import mutable app policy here.
_EMAIL_TRIM_CHARS = (
    "\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)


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
                    GROUP BY lower(btrim(email, :trim_chars))
                    HAVING count(*) > 1
                ) AS collisions
                """
            ),
            {"trim_chars": _EMAIL_TRIM_CHARS},
        ).one()
        if groups:
            raise RuntimeError(
                f"Canonical email migration detected {groups} collision group(s) in {table} "
                f"covering {affected} rows; resolve duplicate emails manually; no rows were changed"
            )
    for table in ("users", "pending_registrations", "email_verification_tokens"):
        connection.execute(
            sa.text(
                f"UPDATE {table} SET email = lower(btrim(email, :trim_chars)) "
                "WHERE email <> lower(btrim(email, :trim_chars))"
            ),
            {"trim_chars": _EMAIL_TRIM_CHARS},
        )
    op.execute(sa.text("CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email))"))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS uq_users_email_lower"))
