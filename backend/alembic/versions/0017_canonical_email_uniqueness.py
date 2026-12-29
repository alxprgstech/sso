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


# This historical revision deliberately freezes the runtime transformation
# (str.strip().lower()), rather than importing future mutable application code.
# PostgreSQL lower() is locale/provider dependent, e.g. C.UTF-8 lower() differs
# from Python on dotted I and contextual final sigma. Normalize before applying
# the functional index, and fail closed if even the canonical strings disagree.
def _canonical(email: str) -> str:
    return email.strip().lower()


_TABLES = ("users", "pending_registrations", "email_verification_tokens")
_BATCH = 500
# At most roughly 100 MiB of worst-case Unicode keys (plus counters and
# dictionary overhead), independently of legacy table size. Refusal happens
# in preflight before normalization; larger instances need a separately
# qualified migration plan rather than an unbounded allocation.
_MAX_CANONICAL_EMAILS = 100_000


def _pages(connection, table):
    last = None
    while True:
        where = "WHERE id > :last" if last is not None else ""
        rows = connection.execute(
            sa.text(f"SELECT id, email FROM {table} {where} ORDER BY id LIMIT :limit"),
            {"last": last, "limit": _BATCH} if last is not None else {"limit": _BATCH},
        ).all()
        if not rows:
            return
        yield rows
        last = rows[-1][0]


def _require_default_collation(connection, table):
    default_deterministic = connection.scalar(
        sa.text(
            "SELECT c.collisdeterministic AND c.collname = 'default' "
            "AND n.nspname = 'pg_catalog' "
            "FROM pg_attribute a JOIN pg_collation c ON c.oid = a.attcollation "
            "JOIN pg_namespace n ON n.oid = c.collnamespace "
            "WHERE a.attrelid = to_regclass(:table) AND a.attname = 'email' "
            "AND NOT a.attisdropped"
        ),
        {"table": table},
    )
    if default_deterministic is not True:
        raise RuntimeError(
            f"Canonical email migration requires default deterministic collation in {table}"
        )


def _canonical_batch(connection, table, rows):
    values = [_canonical(email) for _, email in rows]
    if any(len(value) > 255 for value in values):
        raise RuntimeError(f"Canonical email length exceeds 255 characters in {table}")
    # A nonstandard database locale/provider must not interpret a stored
    # canonical value differently during lookup or unique-index evaluation.
    indexed = (
        connection.execute(
            sa.text(
                "SELECT lower(value) FROM unnest(CAST(:emails AS text[])) "
                "WITH ORDINALITY AS items(value, ord) ORDER BY ord"
            ),
            {"emails": values},
        )
        .scalars()
        .all()
    )
    if indexed != values:
        raise RuntimeError(f"Canonical email database collation mismatch in {table}")
    return values


def _count_canonical_emails(table, counts, values):
    for value in values:
        if value not in counts and len(counts) >= _MAX_CANONICAL_EMAILS:
            raise RuntimeError(
                f"Canonical email migration exceeds bounded distinct-email preflight in {table}; "
                "owner-reviewed migration required; no rows were changed"
            )
        counts[value] = counts.get(value, 0) + 1


def _reject_collisions(table, counts):
    groups = sum(count > 1 for count in counts.values())
    affected = sum(count for count in counts.values() if count > 1)
    if groups:
        raise RuntimeError(
            f"Canonical email migration detected {groups} collision group(s) in {table} "
            f"covering {affected} rows; resolve duplicate emails manually; no rows were changed"
        )


def _preflight(connection, table):
    _require_default_collation(connection, table)
    counts = {}
    for rows in _pages(connection, table):
        values = _canonical_batch(connection, table, rows)
        if table != "email_verification_tokens":
            _count_canonical_emails(table, counts, values)
    _reject_collisions(table, counts)


def upgrade() -> None:
    connection = op.get_bind()
    try:
        # Keep the preflight and rewrite in the same writer fence. The
        # migrator has no TEMP privilege, so page through the existing rows and
        # keep only per-table canonical counts in local migration memory.
        # Errors contain aggregate counts/table names, never email or row IDs.
        connection.execute(
            sa.text(
                "LOCK TABLE users, pending_registrations, email_verification_tokens "
                "IN SHARE ROW EXCLUSIVE MODE"
            )
        )
        for table in _TABLES:
            _preflight(connection, table)
        for table in _TABLES:
            for rows in _pages(connection, table):
                changed = [
                    {"id": row_id, "email": value}
                    for row_id, email in rows
                    if (value := _canonical(email)) != email
                ]
                if changed:
                    connection.execute(
                        sa.text(f"UPDATE {table} SET email = :email WHERE id = :id"), changed
                    )
        op.execute(sa.text("CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email))"))
    except sa.exc.SQLAlchemyError:
        # Migration errors must not expose bind parameters from legacy user rows.
        raise RuntimeError(
            "Canonical email migration database operation failed; no data was committed"
        ) from None


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS uq_users_email_lower"))
