from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings

_engine = None
SessionFactory: async_sessionmaker[AsyncSession] | None = None


def _ensure() -> async_sessionmaker[AsyncSession]:
    global _engine, SessionFactory
    if SessionFactory is None:
        _engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
        SessionFactory = async_sessionmaker(_engine, expire_on_commit=False)
    return SessionFactory


async def get_session() -> AsyncIterator[AsyncSession]:
    async with _ensure()() as session:
        yield session
