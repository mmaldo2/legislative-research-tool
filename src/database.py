from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from src.config import settings

# pool_pre_ping: validate connections at checkout, discard broken ones. Long-lived processes
# that cycle event loops (the lab's per-rep solvers) orphan asyncpg connections on dead loops;
# without the ping a poisoned pool serves dead connections until every DB tool call fails
# (found live: r5teach0 2026-07-08). Also guards ordinary DB restarts in production.
engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)
async_session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class Base(DeclarativeBase):
    pass
