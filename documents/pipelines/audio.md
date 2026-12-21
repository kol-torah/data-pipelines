# Audio pipeline: stages 4–6

Eligibility, diarization and transcription, for the Q&A launch series. The design and
its reasons are in `documents/plans/m1-transcripts-plan.md`; this document is how to run
it. It grows as the stages are built.

## Configuration

`[audio]` in `config.toml`: the series list, the diarization model, the named
transcription configurations, which one is activated (`transcription_config`) and which
one failing windows are retried with (`fallback_config`), and the minimum length below
which a lesson is held.

## Running

```
uv run python -m data_pipelines.pipelines.audio.run                       # everything eligible
uv run python -m data_pipelines.pipelines.audio.run --manifest evaluation/qa/pilot.toml
uv run python -m data_pipelines.pipelines.audio.run --series r-eliyaho-q-a --limit 5
uv run python -m data_pipelines.pipelines.audio.run --lesson 13 --stage diarize
```

Every run starts with eligibility (stage 4), then runs the diarization pass, then the
transcription pass (not built yet). Options:

| Option | Meaning |
| --- | --- |
| `--lesson ID` (repeatable), `--manifest PATH`, `--series SLUG` | which lessons; default every eligible one. Named lessons may be outside `[audio] series`, but are skipped if held, unavailable or without stored audio. |
| `--stage diarize` | only that pass |
| `--limit N` | at most N lessons per pass |
| `--order newest\|shortest` | newest broadcast first (default), or shortest file first |
| `--retry-failed` | include lessons whose last attempt failed; otherwise they are left alone |
| `--force` | a new row even where a current one exists (the old one is kept, inactive) |
| `--quiet` | no line per lesson |

**Resuming.** What is done is what has rows: a lesson needs diarization until it has an
active diarization of its current file. An interrupted run loses at most the lesson in
progress; run the same command again. Only one audio run can run at a time (a Postgres
advisory lock); a second one exits at once.

**Failures** are recorded in `stage_runs` with the traceback and the pass goes on. Five
in a row stop the run, with a non-zero exit, since that is the GPU, the disk or the code
rather than one bad file. Failed lessons are retried only with `--retry-failed`.

A file missing from the local cache is fetched from the bucket first.

## Stage 4: eligibility

```
uv run python -m data_pipelines.pipelines.audio.s04_eligibility
```

Selects the lessons of `[audio] series` that have stored audio and aren't marked
unavailable, creates the automatic holds, and prints a summary: how many lessons are
selected and eligible, open holds by reason, holds created by this run, stale holds and
lessons with no stored audio. It is quick and safe to rerun; the audio run will run it
first every time.

Automatic holds:

| Reason | When |
| --- | --- |
| `shared_audio` | Another lesson anywhere in the catalogue has the same stored file. |
| `shared_url` | Another available lesson has the same canonical source URL (`media.kcm.fm`, `files.93fm.co.il` and `www.emess.co.il` count as one host). |
| `short` | Stored or decoded length under `min_duration_s` (or the series' override). |

A hold is created once per lesson and reason and never again, even after it is resolved.
A **stale** hold is an open automatic hold whose cause is gone; eligibility reports it and
leaves it to you.

## Holds

```
uv run python -m data_pipelines.pipelines.audio.holds list [--open] [--series SLUG] [--lesson ID]
uv run python -m data_pipelines.pipelines.audio.holds add 4623 --reason wrong_recording --note "file dated 22.12.23"
uv run python -m data_pipelines.pipelines.audio.holds resolve 4626 --note "listened, correct broadcast"
```

An open hold keeps a lesson out of diarization and transcription. `resolve` resolves all
of a lesson's open holds, or only `--reason`'s. Manual reasons: `wrong_recording`,
`substitute_rabbi`, `not_qa`, `other` (the automatic ones can be added by hand too).

## Stage 5: diarization

ivrit.ai's pyannote fine-tune (`[audio] diarization_model`), on the 16 kHz mono decode of
the stored file. Stored in `diarizations.result`: the turns, one embedding per speaker
(null where pyannote had no centroid), and the decoded length, which is also
`stage_runs.audio_duration_ms` and is what the `short` hold uses once it exists. On the
GB10 it runs at about 32× realtime: an hour of audio in under two minutes.
