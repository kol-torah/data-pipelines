"""The test database (m1-transcripts-plan.md §10).

Database tests run against `kol_torah_test`, a database of its own in the same Postgres
container, dropped, recreated and migrated to head once per test session. Nothing here
touches `kol_torah`. Each test gets a session inside a transaction that is rolled back
afterwards; code under test may call commit(), which commits a savepoint.

Tests that ask for `db` are skipped when Postgres is not reachable.
"""

from collections.abc import Iterator
from itertools import count

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from data_pipelines.config import REPO_ROOT, get_settings
from data_pipelines.db import AudioFile, Lesson, LessonType, Series, Source

TEST_DATABASE = "kol_torah_test"


@pytest.fixture(scope="session")
def db_engine() -> Iterator[Engine]:
    url = make_url(get_settings().database_url())
    admin = create_engine(url, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{TEST_DATABASE}" WITH (FORCE)'))
            connection.execute(text(f'CREATE DATABASE "{TEST_DATABASE}"'))
    except OperationalError as error:
        pytest.skip(f"Postgres not reachable: {error.orig}")
    finally:
        admin.dispose()

    engine = create_engine(url.set(database=TEST_DATABASE))
    with engine.begin() as connection:
        config = Config(str(REPO_ROOT / "alembic.ini"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    yield engine
    engine.dispose()


@pytest.fixture
def db(db_engine: Engine) -> Iterator[Session]:
    with db_engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


class Catalogue:
    """Minimal catalogue rows for database tests."""

    _ids = count(1)

    def __init__(self, session: Session) -> None:
        self.session = session
        n = next(self._ids)
        self.lesson_type = LessonType(slug=f"qa-{n}", name_he="שו״ת", name_en="Q&A")
        self.source = Source(
            slug=f"source-{n}", name="Source", platform="mp3", external_id=f"src-{n}", parser_key="none"
        )
        session.add_all([self.lesson_type, self.source])
        session.flush()

    def series(self, slug: str) -> Series:
        series = Series(name_he=slug, name_en=slug, slug=slug, lesson_type_id=self.lesson_type.id)
        self.session.add(series)
        self.session.flush()
        return series

    def lesson(
        self,
        series: Series,
        *,
        url: str | None = None,
        content_hash: str | None = None,
        duration_s: float = 3_600.0,
        audio: bool = True,
    ) -> Lesson:
        n = next(self._ids)
        lesson = Lesson(
            source_id=self.source.id,
            series_id=series.id,
            external_id=f"lesson-{n}",
            url=url or f"https://example.org/{n}.mp3",
            title_he=f"שיעור {n}",
        )
        self.session.add(lesson)
        self.session.flush()
        if audio:
            self.session.add(
                AudioFile(
                    lesson_id=lesson.id,
                    content_hash=content_hash or f"hash-{n}",
                    storage_key=f"audio/{n}.mp3",
                    format="mp3",
                    duration_s=duration_s,
                    bytes=1_000,
                )
            )
            self.session.flush()
        return lesson


@pytest.fixture
def catalogue(db: Session) -> Catalogue:
    return Catalogue(db)
