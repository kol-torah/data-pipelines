from logging.config import fileConfig

from sqlalchemy import create_engine
from sqlalchemy import pool
from sqlalchemy.engine import Connection

from alembic import context

from data_pipelines.config import get_settings
from data_pipelines.db.base import Base

# `data_pipelines.db` (imported above via db.base) already registers public-schema
# models on Base.metadata as a side effect of its __init__.py; lab isn't imported by
# anything else on this path, so it's imported explicitly here for the same reason.
from data_pipelines.lab import models as _lab_models  # noqa: F401

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def include_object(object, name, type_, reflected, compare_to) -> bool:
    """Keep views out of autogenerate.

    A view mapped onto Base (db.models.SeriesSpeaker) looks exactly like a table to
    autogenerate, which would then propose creating it — and, on the next run, dropping
    the real one. Views are created by the migration that introduces them and marked
    `info={"is_view": True}` on the model."""
    del name, reflected, compare_to
    return not (type_ == "table" and object.info.get("is_view"))


def get_url() -> str:
    return get_settings().database_url()


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    context.configure(
        url=get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    # A caller may hand in its own connection (tests/conftest.py migrates the test
    # database this way); otherwise connect to the configured database.
    given = config.attributes.get("connection")
    if given is not None:
        _run_on(given)
        return

    connectable = create_engine(get_url(), poolclass=pool.NullPool)
    with connectable.connect() as connection:
        _run_on(connection)


def _run_on(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
