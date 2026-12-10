"""The Postgres engine and sessions. Tables: glotty.models; migrations: backend/migrations (Alembic)."""

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from glotty.config import settings


def sqlalchemy_url(url: str) -> str:
    """A plain postgresql:// URL (as other tools write it) with the psycopg 3 driver SQLAlchemy needs."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


@lru_cache
def engine(owner: bool = False) -> Engine:
    """The API role's engine; `owner`: the migration role's (DATABASE_MIGRATION_URL, else DATABASE_URL)."""
    s = settings()
    url = (s.database_migration_url if owner else None) or s.database_url
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return create_engine(sqlalchemy_url(url), pool_pre_ping=True)


def ping() -> bool:
    """True when the database answers a trivial query."""
    with engine().connect() as conn:
        return conn.execute(text("SELECT 1")).scalar() == 1


@lru_cache
def _sessions() -> sessionmaker[Session]:
    return sessionmaker(engine(), expire_on_commit=False)


def session() -> Session:
    return _sessions()()


def owner_session() -> Session:
    """For reference data the API role may only read (items): `glotty db seed`."""
    return Session(engine(owner=True), expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one session per request, committed by the endpoint, closed after."""
    with session() as s:
        yield s
