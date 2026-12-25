"""YouTube refusing our address: a pause between downloads, and no more attempts after a
few refusals in a row (discover.md §4.2)."""

import asyncio
from pathlib import Path

import pytest
from rich.progress import Progress
from sqlalchemy.orm import Session

from data_pipelines.adapters import youtube
from data_pipelines.adapters.generic_youtube import GenericYouTubeSourceAdapter
from data_pipelines.db import Lesson, Series, Source
from data_pipelines.pipelines.discover.s02_download import DownloadJob, download_all

BOT = "ERROR: [youtube] x: Sign in to confirm you’re not a bot."
GONE = "ERROR: [youtube] x: Video unavailable"


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    seen: list[float] = []

    async def sleep(seconds: float) -> None:
        seen.append(seconds)

    monkeypatch.setattr(youtube.asyncio, "sleep", sleep)
    monkeypatch.setattr(youtube, "_traffic", youtube._Traffic())
    return seen


@pytest.mark.parametrize(
    ("answers", "tried"),
    [([BOT] * 6, 3), ([BOT, BOT, GONE, BOT, BOT, GONE], 6)],
)
def test_stops_after_bot_checks_in_a_row(
    answers: list[str],
    tried: int,
    pauses: list[float],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Stands in for yt-dlp: gives the next answer, and fails.
    (tmp_path / "answers").write_text("\n".join(answers) + "\n")
    fake = tmp_path / "yt-dlp"
    fake.write_text(
        f'#!/bin/sh\ncd "{tmp_path}"\necho x >> calls\nsed -n "$(wc -l < calls)p" answers >&2\nexit 1\n'
    )
    fake.chmod(0o755)
    monkeypatch.setattr(youtube, "YT_DLP", str(fake))

    series = Series(id=1, slug="r-test")
    adapter = GenericYouTubeSourceAdapter(Source(id=1, slug="c"))
    jobs = [
        DownloadJob(adapter, series, Lesson(id=i, external_id=f"v{i}", url="https://example/v"))
        for i in range(len(answers))
    ]
    # Nothing succeeds, so nothing is written to the session.
    asyncio.run(download_all(Session(), jobs, tmp_path / "cache", Progress(disable=True)))

    assert len((tmp_path / "calls").read_text().splitlines()) == tried
    assert len(pauses) == tried - 1
    assert all(5 <= p <= 10 for p in pauses)
    out = capsys.readouterr().out
    assert out.count("FAILED") == tried
    assert ("3 lessons not tried" in out) == (tried == 3)
