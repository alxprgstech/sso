from __future__ import annotations

import asyncio
import sys
import uuid
from collections.abc import AsyncGenerator
from contextlib import suppress
from datetime import datetime, timezone

# На платформе Windows для работы async psycopg требуется SelectorEventLoop
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from sqlalchemy import DateTime, MetaData
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import get_settings

# Именование ограничений для надежных миграций Alembic
convention = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
metadata = MetaData(naming_convention=convention)


class TimestampedBase(DeclarativeBase):
    metadata = metadata

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
    )


class Base(TimestampedBase):
    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )


settings = get_settings()
DATABASE_CONNECT_TIMEOUT_SECONDS = 5


def connect_args_for_database_url(url: str) -> dict[str, int]:
    """Bound connection establishment for drivers that otherwise wait indefinitely."""
    if url.startswith("postgresql+asyncpg"):
        return {"timeout": DATABASE_CONNECT_TIMEOUT_SECONDS}
    if url.startswith(("postgresql+psycopg", "postgresql://")):
        return {"connect_timeout": DATABASE_CONNECT_TIMEOUT_SECONDS}
    return {}


engine = create_async_engine(
    settings.DATABASE_URL,
    echo=settings.DEBUG,
    hide_parameters=True,
    future=True,
    pool_pre_ping=True,
    connect_args=connect_args_for_database_url(settings.DATABASE_URL),
)

async_session_maker = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_maker() as session:
        try:
            yield session
        except Exception:
            # A broken connection can make rollback fail too; never replace the
            # original database error or leak driver details into the response.
            with suppress(Exception):
                await session.rollback()
            raise
        finally:
            with suppress(Exception):
                await session.close()
