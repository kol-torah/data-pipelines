# Audio pipeline: stages 4–6

Eligibility, diarization and transcription, for the Q&A launch series. The design and
its reasons are in `documents/plans/m1-transcripts-plan.md`; this document is how to run
it. It grows as the stages are built.

## Configuration

`[audio]` in `config.toml`: the series list, the diarization model, the named
transcription configurations, the order they are tried in (`transcription_efforts`: the
first does whole lessons, each next one only the sections the one before didn't do well
enough), and the minimum length below which a lesson is held.

## Running

```
uv run python -m data_pipelines.pipelines.audio.run                       # everything eligible
uv run python -m data_pipelines.pipelines.audio.run --manifest evaluation/qa/pilot.toml
uv run python -m data_pipelines.pipelines.audio.run --series r-eliyaho-q-a --limit 5
uv run python -m data_pipelines.pipelines.audio.run --lesson 13 --stage diarize
```

Every run starts with eligibility (stage 4), then the diarization pass, then
transcription of whole lessons, then post-processing. While post-processing asks for
sections to be done again, those are transcribed at the next effort and post-processed.
Options:

| Option | Meaning |
| --- | --- |
| `--lesson ID` (repeatable), `--manifest PATH`, `--series SLUG` | which lessons; default every eligible one. Named lessons may be outside `[audio] series`, but are skipped if held, unavailable or without stored audio. |
| `--stage diarize\|transcribe\|postprocess` | only that pass |
| `--effort N` | with `--stage transcribe`: 1 (default) for whole lessons, 2 and up for the sections asked for at that effort |
| `--config NAME` | transcribe with this configuration from `[audio.transcription_configs]` instead of the first effort; the efforts above it stay |
| `--no-activate` | store transcripts inactive, leaving each lesson's active transcript alone: how configurations are compared |
| `--limit N` | at most N lessons per pass |
| `--order newest\|shortest` | newest broadcast first (default), or shortest file first |
| `--retry-failed` | include lessons whose last attempt failed; otherwise they are left alone |
| `--force` | a new row even where a current one exists (the old one is kept, inactive) |
| `--quiet` | no line per lesson |

**After a rule or threshold changed**, no model is needed:
`--stage postprocess --force` rebuilds the transcripts from what the models said. A
lesson whose transcript comes out the same is left alone. If the new rule asks for
sections that were never tried, run the plain command: it does only those.

**Resuming.** What is done is what has rows: a lesson needs diarization until it has an
active diarization of its current file, transcription with a configuration until it has
what that configuration said about that file and diarization, and post-processing until
its transcript is newer than anything a model said. Sections still to be done are rows in
`effort_requests`. A new diarization makes all of it stale. An
interrupted run loses at most the lesson in
progress; run the same command again. Only one audio run can run at a time (a Postgres
advisory lock); a second one exits at once.

**Progress.** On a terminal, a bar per pass. Every lesson's line also says how far the
pass is ("7/30 lessons, 4.1/29.1 h audio, ~46 min left"), which is what a log file gets.
The run also keeps `data/run-state/audio.json` current: the pass, the lesson in progress,
counts, the estimate and the last ten lessons with what came of them. The admin app shows
it on the pilot page, and in the header while a run is going (`/api/pipeline/run`). A
run that says it is running but no longer holds the lock shows as interrupted.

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

## Stage 6: transcription and post-processing

Two parts (plan §5.6). `s06_transcribe.py` runs a model and stores everything it said in
`transcriptions`; `s06_postprocess.py` has no model, makes every decision, and writes
`transcripts`, which is what everything later reads.

**Transcription**, for each lesson, from its active diarization:

1. **Windows** (`processing/windows.py`): speech cut at pauses into windows of at most
   25 s, plus windows over loud stretches diarization missed (`uncovered`).
2. **Transcription** of every window with the configuration, in batches, each segment's
   time offset by its window's start. Direction marks the model emits are removed.
3. **Clips**: a 12 s clip from a random point in every two minutes (the same ones on every
   rerun of the same file), transcribed alone.

**Post-processing** (`processing/postprocess.py`, rules in `transcript_checks.py`):

1. **Windows**: broken timestamps, repetition (a repeated n-gram or a held letter), a
   speech window with no text, or too few words for its speech ask for another attempt.
   The first attempt that passes is used. Too many words is only marked.
2. **Gaps**: diarized speech of at least 2.5 s with no text is transcribed alone, and what
   is found goes in its place (`filled`), unless the text beside it already says it.
3. **No speech**: a loop where diarization heard nobody is a jingle. It is marked
   (`no_speech`) and doesn't count against the lesson.
4. **Timing**: each clip is found in the transcript by its words; the offset is the median
   difference in time over them. A clip that isn't found gets another attempt, since it
   may be the clip that is bad.
5. **Status**: `failed` if a clip is off by more than 3 s, or more than a fifth of them
   aren't found; `flagged` if any clip isn't found or a window is still marked after the
   last effort; otherwise `passed`. Failing on the share
   of marked speech is off until the pilot sets it.

An attempt asked for is a row in `effort_requests`: the section, the reason and the
effort. A section climbs one effort at a time. The transcript is written when nothing is
waiting. If an effort ends in an error, the lesson is finished without it, and its
requests wait for `--retry-failed`.

**Comparing models.** `--stage transcribe --config NAME` stores what another model says
for a lesson without touching its transcript. With two or more, the lesson appears in the
admin app under השוואת מודלים, where the right version can be picked or written for each
place they differ; every model is then scored against those passages.

Thresholds are `CheckThresholds` (`[audio.checks]`). On the GB10 `turbo_greedy` runs at
about 130× realtime: a 46-minute lesson in 20 s.

To look at what was stored, `transcripts.result` is a `WindowedTranscript`: windows,
segments (stable `index`, absolute times), `window_checks` and `clip_checks`.

## Reviewing in the admin app

Start the API (`uv run uvicorn data_pipelines.admin_lab_api.main:app --port 8000`) and
the frontend (`npm run dev` in `frontend/`, port 5173, which proxies `/api` to 8000).
Over SSH, forwarding port 5173 is enough.

- `/pipeline/manifests/pilot`: the pilot's lessons by series, with each one's speakers,
  status, marked windows (and how much speech they hold) and largest clip offset.
  Refreshes every 30 s while lessons are waiting.
- `/pipeline/lessons/{id}`: the audio, the transcript beside the diarization, scrolling
  together. Segments carry the speaker with the most time in them (speakers numbered by
  share of speech), and segments in a window still marked are striped and named. The
  marked windows and the clip checks are buttons that play from that point; the track
  has a tick at each marked window. `?transcript={id}` shows an inactive transcript.

Read-only (`admin_lab_api/routers/pipeline.py`); the audio is the lab's range-request
endpoint, so the file must be in the local cache (the page offers to download it).

## Tests on the GPU

`uv run pytest -m gpu` diarizes and transcribes lesson 1778 (2 min 20 s) end to end on
the real models. Skipped by default.

