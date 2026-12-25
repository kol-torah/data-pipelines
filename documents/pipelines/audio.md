# Audio pipeline: eligibility, diarization, transcription

From a lesson's stored audio (stages 1–3, `discover.md`) to who speaks when and what two
speech recognition models heard. Why it is built this way: `design.md` §3 and, for its
history, `documents/plans/implemented/m1-transcripts-plan.md`.

## Running

```
uv run python -m data_pipelines.pipelines.audio.run            # the Q&A series ([audio] series)
uv run python -m data_pipelines.pipelines.audio.run --all      # every series
uv run python -m data_pipelines.pipelines.audio.run --plan     # only say how much there is to do
```

Every run starts with eligibility (below), then goes series by series, by series id, and
in each one lesson by lesson, newest first: decode, diarize, transcribe with each model of
`[audio] transcriptions`. The order is the same every time. A lesson that already has some of
it gets only the rest. The models are loaded once, before the first lesson.

| Option | Meaning |
| --- | --- |
| `--series SLUG` (repeatable) | the lessons of these series instead |
| `--all` | the lessons of every series |
| `--lesson ID` (repeatable) | these lessons, of any series; skipped if held, unavailable or without stored audio |
| `--limit N` | at most N lessons |
| `--order newest\|shortest` | within each series: newest broadcast first (default), or shortest file first |
| `--retry-failed` | also what failed the last time it was tried |
| `--plan` | print what there is to do, and stop; writes nothing, not even holds |

**Stopping and resuming.** Stop it with Ctrl-C at any time and run the same command
again. Every step is stored when it is done, so only the step in progress is lost. What is
done is what has rows: a lesson needs diarization until it has an active diarization of
its current file, and transcription by a model until that model's output for that file and
that diarization is stored. Only one audio run can run at a time (a Postgres advisory
lock); a second one exits at once. Lessons that arrive while it runs wait for the next run.

**Progress.** Four bars: all series, the lessons of the current series, the lesson in
progress, and its current step. The first two also count what earlier runs did. Beside the
first are this run's hours of audio and the time left, at the speed each step has had in
this run. Each finished
lesson leaves a line: its length, how long it took, how many speakers, and anything
suspicious (below). The run also keeps `data/run-state/audio.json` current, which is what
the admin app's home page and header show.

**Failures** are recorded in `stage_runs` with the traceback, and the run goes on. If one
model fails on a lesson, the other still gets its turn. Five failed lessons in a row stop
the run, since that is the GPU, the disk or the code and not the audio. Failed steps are
tried again only with `--retry-failed`.

A file missing from the local cache is fetched from the bucket first.

## Eligibility

```
uv run python -m data_pipelines.pipelines.audio.s04_eligibility
```

Selects the lessons that have stored audio and aren't marked unavailable, creates the
automatic holds, and prints a summary. Quick and safe to rerun.

| Reason | When |
| --- | --- |
| `shared_audio` | Another lesson anywhere in the catalogue has the same stored file. |
| `shared_url` | Another available lesson has the same canonical source URL (`media.kcm.fm`, `files.93fm.co.il` and `www.emess.co.il` count as one host). |
| `short` | Stored or decoded length under `min_duration_s`, or the series' own minimum. |

A hold is created once per lesson and reason and never again, even after it is resolved.
A **stale** hold is an open automatic hold whose cause is gone; eligibility reports it and
leaves it to you.

```
uv run python -m data_pipelines.pipelines.audio.holds list [--open] [--series SLUG] [--lesson ID]
uv run python -m data_pipelines.pipelines.audio.holds add 4623 --reason wrong_recording --note "file dated 22.12.23"
uv run python -m data_pipelines.pipelines.audio.holds resolve 4626 --note "listened, correct broadcast"
```

An open hold keeps a lesson out of diarization and transcription. `resolve` resolves all
of a lesson's open holds, or only `--reason`'s. Manual reasons: `wrong_recording`,
`substitute_rabbi`, `not_qa`, `other` (the automatic ones can be added by hand too).

## Diarization

ivrit.ai's pyannote fine-tune (`[audio] diarization_model`), on the 16 kHz mono decode of
the stored file. `diarizations.result` (`DiarizationOutput`) has the turns, one embedding
per speaker (null where pyannote had no centroid), and the decoded length.

## Transcription

Two models, chosen on 2026-12-24 by listening: `ivrit-ai/whisper-large-v3-turbo` loses the
least speech, and `portal-daf-yomi/whisper-large-v3`, trained further on recorded Gemara
lessons, knows halachic terms better. For each model, from the lesson's diarization:

1. **Windows** (`processing/windows.py`): speech cut at pauses into windows of at most
   25 s, plus windows over loud stretches diarization missed (`uncovered`). Whisper's own
   long-form transcription drifted by 25–30 s; a window can only be wrong inside itself.
2. Every window is transcribed, in batches, each segment's time offset by its window's
   start.
3. **Clips**: 12 s from a random point in every two minutes (the same ones on every rerun
   of the same file), transcribed alone. They check the timing.

`transcriptions.result` (`RawTranscription`) keeps all of it as it came. `segments()` puts
it in place. `splitting/lesson_text.py` makes one text of the two, which is what everything
later reads.

**Nothing is retried or corrected.** An earlier version transcribed bad sections again with
a larger model. On 31 lessons, turbo alone left 664 s of speech without text; with those
retries 239 s; with the Daf Yomi model beside it instead, 186 s.

**What is checked** (`processing/transcript_checks.py`, thresholds in `[audio.checks]`),
and only reported:

- *speech without text*: diarized speech of at least 2.5 s for which neither model has
  anything, or only a loop;
- *only N words a minute*: a silent or broken file;
- *times are off*, *text not found*: the words of more than a fifth of the clips are in the
  wrong place in the transcription, or aren't there. One or two are usually the clip's own
  fault.

They are computed when asked for, not stored, so a changed threshold needs no rerun.

## Speed

On the GB10, alone on the GPU: diarization about 33× real time, turbo about 100×, the Daf
Yomi model about 37×. An hour of audio takes about four minutes.

## In the admin app

The home page shows the latest run and opens a lesson by number: its audio, the text of
both models together (where the second one differs, its wording is below the line), the
speech without text as places to listen to, and any problem found.

## Tests on the GPU

`uv run pytest -m gpu` diarizes and transcribes lesson 1778 (2 min 20 s) with the real
models. Skipped by default.
