# Audio pipeline: stages 4–6

Eligibility, diarization and transcription, for the Q&A launch series. The design and
its reasons are in `documents/plans/m1-transcripts-plan.md`; this document is how to run
it. It grows as the stages are built.

## Configuration

`[audio]` in `config.toml`: the series list, the diarization model, the named
transcription configurations, which one is activated (`transcription_config`) and which
one failing windows are retried with (`fallback_config`), and the minimum length below
which a lesson is held.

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
