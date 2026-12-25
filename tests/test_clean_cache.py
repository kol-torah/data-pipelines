"""What the cache cleanup may delete (clean_cache.py)."""

import sys
from pathlib import Path

import pytest

from data_pipelines import clean_cache


@pytest.fixture
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("s/stored.mp3", "s/cut-short.mp3", "s/not-in-bucket.mp3", "staging/s/new.mp3", "playback/s/stored.wav"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"12345")
    settings = clean_cache.get_settings().model_copy(update={"local_cache_dir": tmp_path})
    monkeypatch.setattr(clean_cache, "get_settings", lambda: settings)
    monkeypatch.setattr(clean_cache, "list_bucket_sizes", lambda: {"s/stored.mp3": 5, "s/cut-short.mp3": 9})
    return tmp_path


def left(cache: Path) -> set[str]:
    return {p.relative_to(cache).as_posix() for p in cache.rglob("*") if p.is_file()}


KEPT = {"s/cut-short.mp3", "s/not-in-bucket.mp3", "staging/s/new.mp3"}


def test_deletes_only_what_can_be_had_again(cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["clean_cache", "--yes"])
    clean_cache.main()
    assert left(cache) == KEPT


def test_playback_only_never_asks_the_bucket(cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["clean_cache", "--playback-only", "--yes"])
    monkeypatch.setattr(clean_cache, "list_bucket_sizes", lambda: pytest.fail("not needed"))
    clean_cache.main()
    assert left(cache) == KEPT | {"s/stored.mp3"}


def test_deletes_nothing_without_a_yes(cache: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = left(cache)
    monkeypatch.setattr(sys, "argv", ["clean_cache"])
    monkeypatch.setattr("builtins.input", lambda _: "")
    clean_cache.main()
    assert left(cache) == before
