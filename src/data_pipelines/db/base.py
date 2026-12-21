from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, DateTime, Dialect, MetaData, Text
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

# Deterministic constraint names, so Alembic autogenerate produces stable, diffable
# migrations instead of driver-assigned names like "postgres_id_fkey1".
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    # Repo-wide column type defaults, so models say `Mapped[str]` / `Mapped[datetime]`
    # and get TEXT / TIMESTAMPTZ / BIGINT rather than VARCHAR / naive TIMESTAMP / INTEGER.
    type_annotation_map = {
        str: Text,
        datetime: DateTime(timezone=True),
        int: BigInteger,
    }


class TextEnum[E: StrEnum](TypeDecorator[E]):
    """A StrEnum stored as plain text. Loaded values come back as the enum, not as str,
    so `Mapped[SomeEnum]` is true. The vocabulary is enforced in the database by a check
    constraint (models._in_enum), not by a Postgres enum type: adding a value is then a
    constraint change, not an ALTER TYPE."""

    impl = Text
    cache_ok = True

    def __init__(self, enum_type: type[E]) -> None:
        super().__init__()
        self.enum_type = enum_type

    def process_bind_param(self, value: E | str | None, dialect: Dialect) -> str | None:
        # Not validated here, so the check constraint stays what rejects a bad value.
        return None if value is None else str(value)

    def process_result_value(self, value: str | None, dialect: Dialect) -> E | None:
        return None if value is None else self.enum_type(value)
