"""Alembic environment: the models' metadata, both schemas, the owner role's URL."""

from alembic import context
from sqlalchemy import create_engine, pool

from glotty.config import settings
from glotty.db import sqlalchemy_url
from glotty.models import Base

target_metadata = Base.metadata
SCHEMAS = ("public", "auth")


def url() -> str:
    s = settings()
    # A caller (the tests) may pass its own URL through the Alembic config.
    given = context.config.get_main_option("sqlalchemy.url")
    chosen = given or s.database_migration_url or s.database_url
    if not chosen:
        raise RuntimeError("Set DATABASE_MIGRATION_URL or DATABASE_URL to run migrations")
    return sqlalchemy_url(chosen)


def include_name(name, type_, parent_names) -> bool:
    # Alembic names the default schema (public) None.
    return (name or "public") in SCHEMAS if type_ == "schema" else True


def run_offline() -> None:
    context.configure(url=url(), target_metadata=target_metadata, include_schemas=True,
                      include_name=include_name, literal_binds=True)  # fmt: skip
    with context.begin_transaction():
        context.run_migrations()


def run_online() -> None:
    engine = create_engine(url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, include_schemas=True,
                          include_name=include_name, compare_type=True)  # fmt: skip
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_offline()
else:
    run_online()
