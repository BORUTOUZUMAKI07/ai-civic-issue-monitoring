import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.core.config import settings

logger = logging.getLogger(__name__)

_RETRY_DELAYS = [1, 2, 4, 8, 16]


def build_engine_kwargs(database_uri: str | None = None) -> dict[str, object]:
    """Return create_engine kwargs for the configured database URI.

    Pool sizing is a property of the pool class, not of SQLAlchemy in general.
    PostgreSQL gets a QueuePool and honours `pool_size`/`max_overflow`/
    `pool_timeout`; SQLite (the test suite's `sqlite+aiosqlite:///:memory:`)
    gets a StaticPool, whose constructor accepts neither. Conditional kwargs
    keep one engine definition correct for both.
    """
    uri = database_uri if database_uri is not None else settings.ASYNC_DATABASE_URI

    connect_args: dict[str, object] = {}
    if uri.startswith("postgresql"):
        # Neon/PgBouncer transaction pooling cannot safely reuse named prepared
        # statements across physical connections.
        connect_args["statement_cache_size"] = 0

    kwargs: dict[str, object] = {
        "echo": False,
        "pool_pre_ping": True,
        "pool_recycle": settings.DB_POOL_RECYCLE,
        "connect_args": connect_args,
    }
    if not uri.startswith("sqlite"):
        kwargs["pool_size"] = settings.DB_POOL_SIZE
        kwargs["max_overflow"] = settings.DB_MAX_OVERFLOW
        kwargs["pool_timeout"] = settings.DB_POOL_TIMEOUT
    return kwargs


engine_kwargs = build_engine_kwargs()
engine = create_async_engine(settings.ASYNC_DATABASE_URI, **engine_kwargs)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def init_db() -> bool:
    for attempt, delay in enumerate(_RETRY_DELAYS):
        try:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            logger.info("Database connection verified successfully.")
            break
        except Exception as e:
            logger.warning("Database connection attempt %d failed: %s", attempt + 1, e)
            if attempt < len(_RETRY_DELAYS) - 1:
                await asyncio.sleep(delay)
    else:
        logger.error("Database unreachable after %d attempts — serving in degraded mode", len(_RETRY_DELAYS))
        return False

    if settings.ENVIRONMENT != "production":
        # Auto-create tables only for dev/test convenience. Production uses
        # Alembic migrations as the single source of truth for the schema.
        try:
            from src.shared.base import Base

            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("Database tables created/verified.")
        except Exception as e:
            logger.warning("Table creation skipped (may need manual Alembic migration): %s", e)

    return True


async def check_db_health() -> bool:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session
