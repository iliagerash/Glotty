"""
Database fixtures. Tests marked `db` need Postgres: TEST_DATABASE_URL, in the environment or .env (a
database of its own, e.g. glotty_test; migrated to head here). Each test runs
inside one transaction that is rolled back, so nothing it writes survives.
Without TEST_DATABASE_URL they are skipped.
"""

from collections.abc import Iterator

import pytest
from sqlalchemy import Connection, create_engine
from sqlalchemy.orm import Session

from glotty.config import env, settings
from glotty.db import sqlalchemy_url

# From the environment or the repository's .env.
TEST_URL = env().get("TEST_DATABASE_URL")


def pytest_collection_modifyitems(config, items):
    if TEST_URL:
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL is not set")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def migrated() -> Iterator[str]:
    from alembic import command
    from alembic.config import Config

    url = sqlalchemy_url(TEST_URL or "")
    cfg = Config(str(settings().data_dir.parent / "backend" / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(cfg, "head")
    yield url


@pytest.fixture
def connection(migrated: str) -> Iterator[Connection]:
    engine = create_engine(migrated)
    with engine.connect() as conn:
        outer = conn.begin()
        yield conn
        outer.rollback()
    engine.dispose()


@pytest.fixture
def db(connection: Connection) -> Iterator[Session]:
    # Commits inside the code under test become savepoints of the outer transaction.
    with Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False) as s:
        yield s
