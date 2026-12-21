"""Propose the pilot: six episodes per launch series (m1-transcripts-plan.md §8.1).

    uv run python evaluation/qa/propose_pilot.py [--out evaluation/qa/pilot.toml]

Chooses among eligible lessons (stage 4, without writing holds), and writes a draft
manifest for a person to confirm. Per series:

1. Required lessons first: 1886 and 2210 (the parent plan's timing cases), and 1887 and
   2191, whose long-form transcripts were 11.8 s and 15.2 s off.
2. Then, one at a time, the lesson that adds the most not yet covered: a broadcast year,
   a length class (short, typical or long: under 80% or over 120% of the series'
   median), an audio profile, and the special properties
   (variable bitrate, mono, AAC, a sample rate under 22 kHz) that must be represented.
   Ties go to the more common audio profile, then to a fixed random order.

Excluded: dates in the future (a source's typo), and files with no audible frame.
"""

import argparse
import json
import random
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from data_pipelines.config import REPO_ROOT, get_settings
from data_pipelines.db import AudioFile, Lesson, Series
from data_pipelines.pipelines.audio.s04_eligibility import run_eligibility

PER_SERIES = 6
REQUIRED = {1886: "required by the plan", 2210: "required by the plan",
            1887: "long-form transcript 11.8 s off", 2191: "long-form transcript 15.2 s off"}
SEED = 20261221


@dataclass
class Candidate:
    lesson_id: int
    series: str
    title: str
    year: int | None
    minutes: float
    codec: str
    sample_rate: int
    channels: int
    kbps: int | None
    vbr: bool
    tercile: str = ""
    reason: str = ""
    specials: set[str] = field(default_factory=set)

    @property
    def profile(self) -> str:
        if self.codec != "mp3":
            return self.codec
        return f"mp3 {self.sample_rate / 1000:g} kHz {'mono' if self.channels == 1 else 'stereo'} {self.kbps} kb/s" + (" VBR" if self.vbr else "")


def probe(path: Path) -> tuple[str, int, int, int | None, bool]:
    out = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
             "stream=codec_name,sample_rate,channels,bit_rate:format=bit_rate", "-of", "json", str(path)],
            capture_output=True, text=True, check=True,
        ).stdout
    )
    stream = out["streams"][0]
    bit_rate = stream.get("bit_rate") or out["format"].get("bit_rate")
    with path.open("rb") as f:
        head = f.read(1 << 16)
    # An MP3's first frame carries a Xing or VBRI header when the bitrate varies, Info
    # when it is constant.
    vbr = stream["codec_name"] == "mp3" and (b"Xing" in head or b"VBRI" in head)
    return stream["codec_name"], int(stream["sample_rate"]), int(stream["channels"]), round(int(bit_rate) / 1000) if bit_rate else None, vbr


def is_silent(path: Path) -> bool:
    """No sample louder than -60 dBFS: an empty download (lesson 1847)."""
    from data_pipelines.processing.audio import decode

    return decode(path).waveform.abs().max().item() < 1e-3


def candidates(session: Session) -> list[Candidate]:
    settings = get_settings()
    report = run_eligibility(session, settings.audio)
    session.rollback()  # proposing writes nothing
    rows = session.execute(
        select(
            Lesson.id, Series.slug, Lesson.title_he,
            func.coalesce(Lesson.recorded_at, Lesson.published_at), AudioFile.duration_s, AudioFile.storage_key,
        )
        .join(Series, Series.id == Lesson.series_id)
        .join(AudioFile, AudioFile.lesson_id == Lesson.id)
        .where(Lesson.id.in_(report.eligible))
    ).all()
    now = datetime.now(UTC)
    found = []
    for lesson_id, series, title, when, duration_s, key in rows:
        if when is not None and when > now:
            print(f"excluded {lesson_id}: dated {when:%Y-%m-%d}, in the future", file=sys.stderr)
            continue
        path = settings.local_cache_dir / key
        codec, rate, channels, kbps, vbr = probe(path)
        if kbps is not None and kbps < 8 and is_silent(path):
            print(f"excluded {lesson_id}: silent file", file=sys.stderr)
            continue
        c = Candidate(lesson_id, series, title, when.year if when else None, duration_s / 60, codec, rate, channels, kbps, vbr)
        c.specials = {s for s, on in [("VBR", vbr), ("mono", channels == 1), ("AAC", codec == "aac"), ("low sample rate", rate < 22_050)] if on}
        found.append(c)
    return found


def choose(series_candidates: list[Candidate]) -> list[Candidate]:
    rng = random.Random(SEED)
    pool = sorted(series_candidates, key=lambda c: c.lesson_id)
    rng.shuffle(pool)
    # Relative to the median rather than thirds: lengths cluster (most Halichot Olam
    # episodes are 95-105 min), and thirds would call a 95-minute episode short.
    median = float(np.median([c.minutes for c in pool]))
    for c in pool:
        c.tercile = "short" if c.minutes < 0.8 * median else "long" if c.minutes > 1.2 * median else "typical"
    profile_count = Counter(c.profile for c in pool)
    specials_present = set().union(*(c.specials for c in pool))

    chosen = [c for c in pool if c.lesson_id in REQUIRED]
    for c in chosen:
        c.reason = REQUIRED[c.lesson_id]
    while len(chosen) < PER_SERIES and len(chosen) < len(pool):
        years = {c.year for c in chosen}
        terciles = {c.tercile for c in chosen}
        profiles = {c.profile for c in chosen}
        specials = set().union(*(c.specials for c in chosen)) if chosen else set()

        def gain(c: Candidate) -> tuple[int, int]:
            score = 2 * (c.year not in years) + 2 * (c.tercile not in terciles) + 2 * (c.profile not in profiles)
            score += 3 * len((c.specials & specials_present) - specials)
            return score, profile_count[c.profile]

        best = max((c for c in pool if c not in chosen), key=gain)
        added = [
            label
            for label, new in [
                (str(best.year), best.year not in years),
                (f"{best.tercile} length", best.tercile not in terciles),
                (best.profile, best.profile not in profiles),
                *[(s, True) for s in sorted(best.specials - specials)],
            ]
            if new
        ]
        best.reason = "adds " + ", ".join(added) if added else "fills the series' quota"
        chosen.append(best)
    return sorted(chosen, key=lambda c: (c.year or 0, c.lesson_id))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "evaluation" / "qa" / "pilot.toml")
    args = parser.parse_args()
    settings = get_settings()
    with Session(create_engine(settings.database_url())) as session:
        session.commit = session.flush  # type: ignore[method-assign]  # eligibility must not write here
        everything = candidates(session)

    lines = [
        "# The M1 pilot (m1-transcripts-plan.md §8.1): six episodes per launch series.",
        f"# Proposed by evaluation/qa/propose_pilot.py on {datetime.now(UTC):%Y-%m-%d}.",
        "# Confirmed by: (pending)",
        "",
    ]
    total = 0.0
    for series in settings.audio.series:
        picked = choose([c for c in everything if c.series == series])
        print(f"\n{series}")
        lines.append(f"# {series}")
        for c in picked:
            total += c.minutes
            desc = f"{c.year or 'undated'}, {c.minutes:.0f} min ({c.tercile}), {c.profile}"
            print(f"  {c.lesson_id:>5}  {desc:<52} {c.reason}")
            lines += [
                "[[episode]]",
                f"lesson = {c.lesson_id}",
                f'reason = "{desc}; {c.reason}"',
                f'title = "{c.title.replace(chr(34), chr(39))}"',
                "",
            ]
    print(f"\n{sum(1 for line in lines if line == '[[episode]]')} episodes, {total / 60:.1f} hours of audio")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines))
    print(f"written to {args.out}")


if __name__ == "__main__":
    main()
