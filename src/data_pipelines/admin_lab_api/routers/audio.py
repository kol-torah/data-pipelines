"""A lesson's audio for the pages that play it (documents/admin-lab.md): from the local
cache, which is filled from the bucket when a page asks."""

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from data_pipelines.admin_lab_api.db import get_db
from data_pipelines.config import get_settings
from data_pipelines.db.models import Lesson
from data_pipelines.pipelines.discover.storage import download_from_bucket

router = APIRouter(prefix="/api/lab", tags=["lab-audio"])

# Plenty for speech; about 170 MB an hour.
PLAYBACK_RATE = 24_000

DbSession = Annotated[Session, Depends(get_db)]


def _seekable(cache_dir: Path, storage_key: str) -> Path:
    """A copy the browser can jump in accurately.

    An mp3 has no index of times. In one with a variable bit rate the browser guesses
    where a time is: in lesson 4271 it played up to 14 s before the place it reported,
    after a jump and after a long pause. In a wav every second has the same size, so there
    is nothing to guess. (Repackaging as mp4 without re-encoding is smaller, but Chromium
    doesn't open the 11 kHz lessons that way.) Other formats (m4a) have an exact index.
    """
    source = cache_dir / storage_key
    if source.suffix.lower() != ".mp3":
        return source
    copy = (cache_dir / "playback" / storage_key).with_suffix(".wav")
    if copy.exists() and copy.stat().st_mtime >= source.stat().st_mtime:
        return copy
    copy.parent.mkdir(parents=True, exist_ok=True)
    # Written aside and renamed, so a second request never sees half a file.
    handle, name = tempfile.mkstemp(dir=copy.parent, suffix=".wav")
    os.close(handle)
    part = Path(name)
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(source), "-map", "0:a:0", "-ac", "1",
             "-ar", str(PLAYBACK_RATE), "-c:a", "pcm_s16le", str(part)],
            check=True, capture_output=True,
        )  # fmt: skip
        part.replace(copy)
    finally:
        part.unlink(missing_ok=True)
    return copy


@router.post("/lessons/{lesson_id}/ensure-cached")
def ensure_cached(lesson_id: int, db: DbSession) -> None:
    lesson = db.get(Lesson, lesson_id)
    if lesson is None:
        raise HTTPException(status_code=404)
    if lesson.audio_file is None:
        raise HTTPException(status_code=409, detail="lesson has no stored audio to download")
    local_path = get_settings().local_cache_dir / lesson.audio_file.storage_key
    if not local_path.exists():
        partial = local_path.with_name(local_path.name + ".partial")
        download_from_bucket(lesson.audio_file.storage_key, partial)
        partial.rename(local_path)


@router.get("/lessons/{lesson_id}/audio")
def get_lesson_audio(lesson_id: int, db: DbSession) -> FileResponse:
    lesson = db.get(Lesson, lesson_id)
    if lesson is None or lesson.audio_file is None:
        raise HTTPException(status_code=404)
    cache_dir = get_settings().local_cache_dir
    if not (cache_dir / lesson.audio_file.storage_key).exists():
        # Not downloaded here: the page offers ensure-cached instead.
        raise HTTPException(status_code=404, detail="lesson not cached locally")
    # FileResponse handles Range/If-Range natively (Starlette 1.x).
    path = _seekable(cache_dir, lesson.audio_file.storage_key)
    return FileResponse(path)
