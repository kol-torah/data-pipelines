# Plan: M1, trustworthy transcripts for the Q&A launch series

**Status:** Done, and changed since: on 2026-12-25 post-processing and the effort loop
(§5.6), the pilot pages (§8) and the comparison of models were removed, and every lesson is
transcribed by two models instead. What runs now: `documents/pipelines/audio.md`. Kept for
the reasons behind windows, holds and the timing checks.
**Written:** 2026-11-30. **Updated:** 2026-12-22 (post-processing
and the effort loop, §5.6); 2026-12-21 (the old lab is removed and replaced by a
read-only one, §2 and §7).
**Parent plan:** `qa-preprocessing-plan.md`, milestone M1 (§12), stages 4–6 (§4–§5).
This document turns that milestone into work items against the current code. Where the
two disagree, this one is newer.
**Scope:** data ingestion only: from audio already stored by `discover` (stages 1–3) to
a checked, timestamped transcript in the database, for the five launch series. No LLM,
no questions, nothing for the website.
**Replaces:** `audio-pipeline-plan.md`, which was never built. Its operational decisions
(JSON artifacts, no segments table, non-destructive reruns, model loaded once per pass,
advisory lock, five consecutive failures abort a pass) carry over. Its scope (the whole
catalogue), pass order (transcribe first) and transcription method (long-form) do not.

---

## 1. What M1 delivers

```
 stored audio (stages 1–3, done)
   │
   ├─ 4 eligibility   launch series only, minus holds        → lesson_holds
   ├─ 5 diarize       speaker turns, embeddings, decoded length → diarizations
   └─ 6 transcribe    windows cut at pauses, then checks     → transcripts
```

1. An `audio` pipeline that runs stages 4–6 on a lesson, a series, a manifest or
   everything eligible, resumably, with every attempt recorded.
2. Windowed transcription with integrity checks, so a transcript that is wrong is marked
   as wrong rather than stored as fine.
3. A 30-episode pilot, checked by ear at 300 points, and a written choice of
   transcription configuration.
4. After the exit criteria are met, the audio passes over all eligible episodes of the
   five series (§9, step 10). That is about 4.5–6 GPU-days and needs no further decisions,
   so it runs while M2 is being built rather than waiting for M5.

**Exit criteria** (from the parent plan): on the pilot, at least 98% of 300 listened
points start within 3 s of the transcript time and none is off by 8 s or more; no loop
(repeated text) or hole (untranscribed speech) that the checks failed to flag; the
configuration decision written up.

## 2. Decisions made for this plan

| Question | Decision |
| --- | --- |
| Which series | `[audio] series` in `config.toml`: `r-butbul-halichot-olam`, `r-butbul-sichat-hulin`, `r-eliyaho-q-a`, `r-avraham-yosef-shamor-vezachor`, `r-chaim-eideles-derech-chaim`. An explicit list, so a new series doesn't enter by accident. Ariel is out (parent D1). |
| Where the new logic lives | **`src/data_pipelines/processing/`**, pure functions with no database or web imports (parent §11). The pipeline calls them. The lab can call them later. |
| The old lab | **Removed** (Itay, 2026-12-21). Its transcribe, diarize and merge jobs, the `lab.lab_jobs` table, the job-run page and the run-comparison view all go. Its results were never checked, so there is no reason to keep it as a baseline. The catalogue admin in the same app stays. Before the table is dropped, lesson 13's turns and transcript are exported as a test fixture (§10). |
| The new lab | **Reads the pipeline's tables and runs nothing** (Itay, 2026-12-21). All processing happens in the pipeline. The lab shows transcripts, diarizations and check results, and records the spot checks (§7). |
| Diarization code | Written fresh in `processing/diarization.py`, taking what `lab/diarize.py` learned (decode with torchcodec, pass a waveform, downmix first). |
| How configurations are compared | **Through the pipeline.** Every configuration is a named entry in `config.toml`. A run with `--config NAME --no-activate` stores an inactive transcript. The scoring script (§8.2) carries the comparison. The lab can show any two transcripts of a lesson side by side (§7.4). |
| Pass order | Diarize, then transcribe (parent §5.1). The windows come from the diarization. |
| One model at a time | A pass loads one model and iterates. `run.py` runs the diarization pass over the selection, then the transcription pass. |
| Every time | Milliseconds on the 16 kHz mono decode of the stored file. `audio_files.duration_s` is not used for timing (parent §2.4, lesson 2210). |
| Holds | Block stages 5–6. A wrong recording is still real audio, but processing it costs GPU and nobody will read it until the hold is resolved. |
| Order of work | Pilot manifest first, then the rest newest first per series, so the newest broadcasts (which have dates and are most likely to be reviewed first) are ready first. |

## 3. Data model

One Alembic revision. All tables in `public`, declarative models in `db/models.py`.

```
lesson_holds   (id, lesson_id → lessons, reason text, note text, source text,
                created_at, created_by, resolved_at null, resolved_note null)
stage_runs     (id, lesson_id → lessons, stage text, config_name text, status text,
                params jsonb, started_at, ended_at, audio_duration_ms,
                git_sha, git_dirty, error text null)
diarizations   (id, lesson_id → lessons, stage_run_id → stage_runs, audio_hash,
                model_id, params jsonb, result jsonb, is_active, created_at)
transcripts    (id, lesson_id → lessons, stage_run_id → stage_runs,
                diarization_id → diarizations, audio_hash, config_name, model_id,
                params jsonb, result jsonb, check_status text, is_active, created_at)
```

- `lesson_holds.reason`: `shared_audio`, `shared_url`, `short`, `wrong_recording`,
  `substitute_rabbi`, `not_qa`, `other`. `source` is `auto` or `manual`. An automatic
  hold that a person decides is fine is resolved, not deleted, so the next eligibility
  run doesn't recreate it (it checks resolved holds too).
- `stage_runs.stage`: `diarize`, `transcribe`. `status`: `ok`, `failed`. This is the
  parent plan's general `stage_runs`. M2 adds the LLM stages to it.
- `audio_hash` is `audio_files.content_hash` at the time of the run. A changed file makes
  the artifact stale, and the "needs work" query treats it as missing.
- `transcripts.check_status`: `passed`, `flagged` (usable, with marked windows) or
  `failed` (not usable). Details are in `result` (§5.4).
- `is_active`: a partial unique index allows one active row per lesson in each artifact
  table. Rows are never updated except to move `is_active`.
- `reset_series.py` and the admin lesson delete must refuse when a lesson has
  diarizations or transcripts, unless forced (`--force`, `?force=true`), which deletes
  them too (Itay, 2026-12-21). Today they delete children. (There is no separate admin
  lesson delete: the admin "reset series" endpoint calls `delete_series_lessons`, so the
  refusal goes there and covers both. The admin dialog says how many lessons have
  transcripts and forces only after that is confirmed.) Whether questions, from M3, can
  ever be forced away is decided with M3; the parent plan says never. (The parent plan asks for this
  when questions exist. Transcripts cost GPU-hours, so refusing earlier is cheap.)

`result` holds typed Pydantic models (§5), dumped whole, as in the lab.

## 4. Stage 4: eligibility

`pipelines/audio/s04_eligibility.py`. Deterministic, fast, rerun at the start of every
`run.py`.

Selected: lessons in `[audio] series` with an `audio_files` row and no
`lesson_unavailability` row. Then automatic holds:

| Hold | Rule | Known cases |
| --- | --- | --- |
| `shared_audio` | Two lessons with the same `content_hash`. Both are held: which broadcast owns the file is decided by a person. | 4623/4626, 5230/5231, 4717/4719, 5292/5293, 2087/2163 |
| `shared_url` | Same canonical source URL. Canonical: `media.kcm.fm/wp-uploads/X` and `files.93fm.co.il/uploads/X` both map to `www.emess.co.il/wp-content/uploads/X`. | covered by the pairs above |
| `short` | Decoded or stored duration under a per-series minimum in config (10 minutes for all five to start). | 1778, 1859 |

Manual holds from a CLI:

```
uv run python -m data_pipelines.pipelines.audio.holds add 4623 --reason wrong_recording --note "file dated 22.12.23"
uv run python -m data_pipelines.pipelines.audio.holds resolve 4626 --note "listened, correct broadcast"
uv run python -m data_pipelines.pipelines.audio.holds list [--open]
```

Holds are created only when the lesson never had one for that reason, so a resolved
hold stays resolved. Eligibility never resolves a hold itself: an open automatic hold
whose cause is gone (a file re-downloaded, say) is reported as stale for a person to
resolve. Resolving it automatically would make it impossible to tell later whether a
person or the code decided. Duplicates are looked for across the whole catalogue, but
only lessons of the five series are held. Lessons marked unavailable are left out of the
`shared_url` comparison, since a lesson superseded by a reused URL shares it with its
successor by definition. A dry run on 2026-12-21 found exactly the cases in the table
above: 1,804 lessons selected, 12 held, 1,792 eligible.

Report, not block: lessons with no stored audio (5 in the five series on 2026-12-21)
are printed in the summary.

Eligibility applies to runs over series and "everything eligible". A lesson named
explicitly (`--lesson`, or a manifest entry) is processed even outside `[audio] series`,
which is how lesson 13 (Ariel) is run in step 5, but never if it has an open hold or a
`lesson_unavailability` row.

The canonical-URL function goes in `processing/urls.py` with tests. The emess plan's
reused-URL rule should use it too, but changing discover is outside M1.

## 5. Stages 5–6: audio

### 5.1 Decoding

`processing/audio.py`: decode a stored file once with torchcodec (as `lab/diarize.py`
already does, for m4a support), downmix to mono, resample to 16 kHz, return the waveform
and its exact duration in ms. Both passes use it. Diarization receives the waveform, as
today, so pyannote never probes a container duration.

### 5.2 Diarization

`processing/diarization.py`, written fresh from what `lab/diarize.py` learned, with loading separated from
running. Output:

```python
class SpeakerEmbedding(BaseModel):
    speaker: str
    vector: list[float]


class DiarizationOutput(BaseModel):
    turns: list[DiarizationTurn]          # start_ms, end_ms, speaker
    embeddings: list[SpeakerEmbedding]    # pyannote's per-speaker centroids, discarded today
    decoded_duration_ms: int
    model_id: str
    params: DiarizationParams
    elapsed_s: float
    device: str
```

The embeddings are kept because the parent plan's attribution check needs them, and
regenerating them later means rerunning diarization (about 58 GPU-hours over the archive).

### 5.3 Windowing

`processing/windows.py`, pure and unit-tested. From the turns:

1. Merge all turns, regardless of speaker, into speech regions, joining gaps under
   `merge_gap_ms` (300 to start).
2. Pack consecutive regions into windows of at most `max_window_ms` (25,000, before
   padding), cutting only at gaps. Among the gaps available near the limit, prefer one at
   a speaker change, so a window more often holds one speaker. "Near" is
   `speaker_change_search_ms` (5,000): the region before the gap ends at most that long
   before the limit. Otherwise the last gap that fits is used.
3. A region longer than the limit starts its own window and is split at the
   lowest-energy 100 ms frame in its last 5 s before the limit (the latest of equals).
   The remainder packs on like any region. (The test in the parent plan used a hard cut.)
4. Pad each window by `pad_ms` (200) on both sides, or by half the gap to a neighbour if
   that is less, and never past the audio's ends. Pieces of a split region abut and get
   no padding between them. A padded window must fit Whisper's 30 s input; the settings
   are validated for it.
5. Gaps over 5 s between windows (and before the first and after the last) get an
   energy check on the waveform. A frame is speech-level if it is within
   `uncovered_margin_db` (15) of the median level of the lesson's diarized speech.
   Speech-level frames less than `uncovered_join_ms` (1,000) apart form a stretch, and a
   stretch with at least `uncovered_min_speech_ms` (500) of such frames becomes its own
   window(s), marked `source = "uncovered"`. This catches what diarization missed
   (lesson 2213 lost its opening `שלום רב` this way). Stretches rather than a share of
   the whole gap, so a short greeting inside a long gap isn't diluted away. The test is
   energy only: music at speech level also gets a window, which costs a little GPU and
   transcribes to little or nothing.

`DiarizationTurn` lives in `processing/turns.py`, so windowing doesn't import pyannote.
The `START` assignment rule joins it there in step 7. Checked on lesson 13's old lab
diarization: 1,393 turns become 150 windows (median 23.4 s) and one uncovered window
over the first 10 s.

```python
class Window(BaseModel):
    index: int
    start_ms: int
    end_ms: int
    source: Literal["diarization", "uncovered"]
    speakers: list[str]  # diarization labels inside the window, in order
```

### 5.4 Transcription and checks

`processing/transcription.py`. Load the Whisper pipeline once with the named
configuration, transcribe windows in batches, and add the window start to every segment
time. Segments keep a stable `index` and their `window` index.

```python
class TranscriptionConfig(BaseModel):  # one entry under [audio.transcription.<name>]
    model_id: str
    beam_size: int
    initial_prompt: str | None = None
    batch_size: int = 16
    max_window_ms: int = 25_000
    pad_ms: int = 200
    merge_gap_ms: int = 300


class WindowedSegment(BaseModel):
    index: int
    window: int
    start_ms: int
    end_ms: int
    text: str


class WindowCheck(BaseModel):
    window: int
    problem: Literal["timestamps", "repetition", "empty", "word_rate"]
    retried_with: str | None   # configuration name of the retry, if any
    resolved: bool             # the retry passed


class ClipCheck(BaseModel):
    at_ms: int
    expected_offset_ms: int | None  # where the clip's words were found, relative to at_ms
    matched: bool


class WindowedTranscript(BaseModel):
    config_name: str
    config: TranscriptionConfig
    windows: list[Window]
    segments: list[WindowedSegment]
    window_checks: list[WindowCheck]
    clip_checks: list[ClipCheck]
    elapsed_s: float
    device: str
```

`processing/transcript_checks.py` holds the checks (parent §5.4):

| Check | Rule | On failure |
| --- | --- | --- |
| Timestamps | inside the window and monotonic | retry the window with the fallback configuration |
| Repetition | the same token or n-gram making up more than a set share of a window's text | retry with fallback, then mark |
| Empty | a speech window with no text | retry with fallback, then mark |
| Word rate | words per second of speech outside a plausible range for Hebrew speech | mark |
| Clips | five 12 s clips at random points, each starting mid-window, transcribed alone and fuzzy-matched to the stored segments around that time | any clip off by more than 3 s fails the transcript |

`check_status` is `failed` if a clip check fails or more than a set share of speech is in
unresolved windows, `flagged` if any window is unresolved, otherwise `passed`. Every
threshold is in config, and the pilot sets them (§8).

The fallback configuration is a second named entry (the parent plan's long-form note
found that failures of different configurations don't coincide). It is loaded once per
pass, only if a retry is needed.

The clip check is less independent than it was for the long-form method, since both use
the same model on similar audio. It still guards the offset arithmetic, packing and
batching code, which is where windowed transcription can go wrong. The ear check (§8)
is the real test.

*Changed by §5.6 (2026-12-22): retries and checks moved out of transcription, into
post-processing.*

### 5.5 What "needs work" means

As in discover, the state is the presence of rows (parent §10):

- **needs diarization:** eligible, no open hold, no active diarization with the current
  `audio_hash`, and the latest diarize attempt didn't fail (unless `--retry-failed`);
- **needs transcription:** the same against transcripts, plus an active diarization;
- `--config NAME` checks for a transcript with that `config_name` instead of an active
  one, which is how the pilot fills in each configuration.

### 5.6 Post-processing and the effort loop

Decided by Itay on 2026-12-22, after the pilot. Two problems with §5.4 as built: any
change to a rule meant running the models again, because transcription chose between
attempts and threw the losers away; and there was exactly one level of retry.

**The rule:** model steps record what the model said and decide nothing. One step without
a model makes every decision. What it isn't satisfied with goes back to the model step,
at a higher effort, for those sections only.

```
 diarize ─► transcribe, effort 1 ─► post-process ─► transcript, when nothing is asked for
             (whole lesson)             │   ▲
                              requests  ▼   │  raw output, added to the rest
                              transcribe, effort 2, 3, …
                              (the requested sections only)
```

| | Model step (`s06_transcribe`) | Post-processing (`s06_postprocess`) |
| --- | --- | --- |
| Needs | GPU, audio | the database only |
| Reads | turns, or the open requests | turns and all raw output of the lesson |
| Writes | `transcriptions`: every section, as it came | `transcripts`, `effort_requests` |
| Decides | nothing | which attempt is used; where recovered speech goes; what is "no speech"; timing; status; what to ask for |

**Effort** is a position in an ordered list of configurations, of any length:

```toml
[audio]
transcription_efforts = ["turbo_greedy", "large_v3_greedy"]   # effort 1, 2, …
```

It replaces `transcription_config` and `fallback_config`. A section climbs one level at a
time and stops at the first attempt that passes. After the last level, what is still bad
stays marked and the lesson is `flagged` or `failed`, as before. `--config X` replaces
effort 1, and X is left out of the levels above.

**What is asked for**, always as a stretch of audio with a reason:

| Kind | When |
| --- | --- |
| `window` | broken timestamps, repetition, empty, or too few words for its speech |
| `gap` | at least 2.5 s of diarized speech with no text; given to the model alone |
| `clip` | a timing clip not found. It may be the clip that is bad (lesson 1852) |

Gaps in a window that is itself waiting, and clips while anything is waiting, are asked
for a round later, because the next attempt may settle them.

**Clips throughout the lesson** (Itay, 2026-12-22): one clip at a random point in every
two minutes of the lesson, instead of five in all, so a problem in one part can't hide
between them. About 10% more audio at effort 1. With 20–50 clips in a lesson, one that
isn't found can no longer fail it (2 of the pilot's 150 weren't, one of them wrongly).
After the last effort:

| Clip | Lesson |
| --- | --- |
| found, more than 3 s off | `failed`: the times are wrong |
| not found | `flagged`: listen there |
| more than a fifth of the clips not found | `failed` |

**Data model.** One Alembic revision, only additions:

```
transcriptions   (id, lesson_id, stage_run_id unique, diarization_id, whole_id null,
                  audio_hash, config_name, model_id, params jsonb, effort, result jsonb,
                  created_at)
effort_requests  (id, lesson_id, stage, base_run_id → stage_runs, effort, kind, reason,
                  start_ms, end_ms, created_at, done_run_id null → stage_runs)
transcripts      + transcription_id null → transcriptions
stage_runs.stage + 'postprocess'
```

- `transcriptions` is the raw output (`RawTranscription`), never updated. `whole_id` is
  null at effort 1 and points to the effort 1 row above it.
- `effort_requests` is shared by all stages that will have efforts, so it names a stage
  and the run whose output is to be improved, not a transcription. `kind` and `reason` are
  the stage's own words, without a check constraint. Open means `done_run_id` is null.
  Post-processing replaces a lesson's open requests each time; done ones are history.
- `transcripts` keeps its shape and its readers. It is now written by post-processing,
  only when nothing is waiting, and not when it would equal the one it replaces. Rows from
  before this step have no `transcription_id` and stay as they are.
- A lesson whose attempt at a level failed with an error is finished without that level,
  so it always gets a transcript; its requests stay open for `--retry-failed`.

**Diarization** has one model and nothing to escalate to. `effort_requests.stage` allows
it; no code asks for it until there is a second configuration worth running.

**Later stages** (M2 on) use the same loop: a local model first, then, for the questions
or sections that need it, hosted ones from the cheapest up (Itay: starting with
gpt-6-luna). Not built here; see `qa-preprocessing-plan.md` §6.4.

**Code changes.**

| File | Change |
| --- | --- |
| `processing/transcript.py` | add `RawSegment` (moved here), `Section`, `RawSection`, `SectionRequest`, `RawTranscription` |
| `processing/transcription.py` | `transcribe_lesson` goes. `transcribe_whole` and `transcribe_sections` return a `RawTranscription`. No checks left in it |
| `processing/postprocess.py` | new, pure: `postprocess(whole, retries, turns, thresholds, max_effort)` → transcript, status, requests |
| `processing/transcript_checks.py` | rules only; loses `RawSegment` |
| `db/models.py`, one migration | the tables above |
| `config.py`, `config.toml` | `transcription_efforts`, and `efforts_for(config)` |
| `pipelines/audio/state.py` | diarization, holds and the lock stay. Transcription state moves to `transcription_state.py`, which would otherwise double it |
| `pipelines/audio/s06_transcribe.py` | one pass function for any effort |
| `pipelines/audio/s06_postprocess.py` | new pass |
| `pipelines/audio/run.py` | the loop; `--stage postprocess`; `--effort N` with `--stage transcribe` |
| `reset_series.py` | also deletes the two new tables' rows |
| admin API and page | `from_fallback` becomes `from_retry`; nothing else |

Removed with it: the retry code inside transcription, `fallback_config`, and every
`fallback` name in code.

**Running it.** The plain command does everything, looping until nothing is asked for.
`--stage postprocess --force` rebuilds transcripts after a rule changed; if that asks for
sections never tried, the plain command does them.

**Done when:**

1. The unit tests of the old retry behaviour pass unchanged in what they assert, and
   new ones cover three levels, a level that fails, and a resumed run.
2. The pilot is transcribed with the new code, and each lesson's status and recovered
   speech match the last run of the old code, or the difference is explained.
3. `--stage postprocess --force` over the pilot takes seconds and changes nothing.
4. `grep -ri fallback src/data_pipelines/{processing,pipelines/audio,admin_lab_api}` is
   empty.

**Not solved:** rebuilding a transcript can renumber its segments. M2 must store a
question's audio times beside its segment indices, and the transcript it was made from.

## 6. The pipeline

```
src/data_pipelines/
  processing/
    audio.py               # decode once (§5.1)
    diarization.py         # load / run (§5.2)
    windows.py             # turns → windows (§5.3)
    transcription.py       # load / transcribe windows (§5.4)
    transcript_checks.py   # checks and clip matching (§5.4)
    urls.py                # canonical source URL (§4)
  pipelines/audio/
    s04_eligibility.py
    s05_diarize.py
    s06_transcribe.py
    state.py               # needs-work queries, attempt and artifact writes
    holds.py               # CLI (§4)
    run.py
evaluation/qa/
  pilot.toml               # the 30 episodes and why each was chosen (§8)
  gold/                    # hand-corrected excerpts (§8)
  spot_checks/             # exported ear-check results, committed with the decision
```

```
uv run python -m data_pipelines.pipelines.audio.run                 # everything eligible
uv run python -m data_pipelines.pipelines.audio.run --manifest evaluation/qa/pilot.toml
uv run python -m data_pipelines.pipelines.audio.run --series r-eliyaho-q-a --limit 5
uv run python -m data_pipelines.pipelines.audio.run --lesson 2210 --stage transcribe
uv run python -m data_pipelines.pipelines.audio.run --manifest ... --config large_v3_greedy --no-activate
```

Options: `--stage diarize|transcribe`, `--retry-failed`, `--force` (new row even if
current), `--config`, `--no-activate`, `--order newest|shortest`, `--quiet`.

Operation, carried over from `audio-pipeline-plan.md` §3–§5:

- a Postgres advisory lock, so only one pass runs at a time;
- commit per lesson, so an interruption loses one lesson;
- record and continue on a failure, abort after five consecutive ones;
- progress measured in audio seconds, with realtime factor per lesson and a projected
  finish;
- a missing cached file is fetched with `storage.download_from_bucket` first;

`config.toml`:

```toml
[audio]
series = ["r-butbul-halichot-olam", "r-butbul-sichat-hulin", "r-eliyaho-q-a",
          "r-avraham-yosef-shamor-vezachor", "r-chaim-eideles-derech-chaim"]
diarization_model = "ivrit-ai/pyannote-speaker-diarization-3.1"
transcription_efforts = ["turbo_greedy", "large_v3_greedy"]   # §5.6
min_duration_s = 600                     # per-series overrides in [audio.series_min_duration_s]

[audio.transcription_configs.turbo_greedy]
model_id = "ivrit-ai/whisper-large-v3-turbo"
beam_size = 1
# windowing parameters (§5.3) default; override in [audio.transcription_configs.<name>.windowing]

[audio.transcription_configs.large_v3_greedy]
model_id = "ivrit-ai/whisper-large-v3"
beam_size = 1
```

The values of `transcription_efforts` above are placeholders until the decision in §8. Loaded into typed `AudioSettings` on `Settings`; the names must exist
in `transcription_configs`. (The first draft used `transcription` both as a key and as a
table, which TOML doesn't allow.) `TranscriptionConfig` lives in
`processing/transcription_config.py`, and the windowing parameters are one nested
`WindowingParams` rather than three flat fields.

## 7. The lab

The old lab is removed and a new one replaces it (§2). The new lab is pages in the
existing admin app over the pipeline's tables. It starts no jobs and loads no models.
The catalogue admin pages are untouched.

### 7.1 Removing the old lab

- Export lesson 13's diarization turns and long-form transcript from `lab.lab_jobs` to
  `tests/fixtures/` first (§10). They are the reference for the 25–30 s shift.
- Delete `lab/` (jobs, runner, merge), `admin_lab_api/routers/jobs.py`, the job-run page,
  the run picker and the run comparison with its diff code, and `tests/test_merge.py`.
- A migration drops `lab.lab_jobs`. The `lab` schema stays, for `lab.spot_checks`.
- Kept and reused: the audio player, the timed list, transcript search, the lesson picker
  and the audio endpoint.
- The speaker-assignment rule the merge job arrived at (`START`: a segment belongs to
  whoever was speaking when it began) moves to `processing/`, since the parent plan
  computes speakers on read with it.

### 7.2 Lesson view

For one lesson: its active transcript as a timed list with speaker labels (assigned on
read), the audio player, and the transcript's check results, with flagged windows marked
in the list. A picker chooses among the lesson's other transcripts, inactive ones
included. Holds and failed attempts are shown, read-only.

`GET /api/lessons/{id}/transcripts` lists the rows of `transcripts` for a lesson, and
`GET /api/transcripts/{id}` returns one with its diarization. Frontend types are
generated from the OpenAPI schema.

### 7.3 Spot-check page

The ear check needs 300 judgements made quickly. For one transcript:

- 10 points, one drawn at random from each tenth of the episode, each the nearest
  segment with at least four words;
- for each: the segment text, a play button that starts the audio 2 s before the
  segment's time, and a **"starts now"** button pressed when its first word is heard,
  which records the measured offset; plus "not in the audio" and "can't tell";
- progress per manifest: points done, share within 3 s, worst offset.

Results go to `lab.spot_checks` (transcript, segment index, measured offset or verdict,
created_at), the only table the lab writes. The points are drawn once and stored, so a
page reload doesn't change them.

### 7.4 Comparing two transcripts

The lesson view can show two transcripts of the same lesson side by side, aligned by
time. A word-level diff, as the old comparison view had, is rebuilt only if side by side
turns out not to be enough for choosing a configuration.

## 8. The pilot and the configuration decision

### 8.1 Pilot manifest

30 episodes, six per series. A script proposes candidates, stratified by broadcast year
and duration, and lists audio properties (bitrate, variable bitrate, channels, sample
rate) so poor and unusual audio is represented. Itay confirms the list. It must include
1886 and 2210, the 13 קול חי files with variable bitrate are represented by at least one,
and none of them may be held. Committed as `evaluation/qa/pilot.toml`, each entry with a
one-line reason.

Lesson 13 (Ariel) is a regression fixture, not a pilot episode: its long-form transcript
was 25–30 s off throughout, so it is the first lesson the windowed method is run on.

At about 28 hours of pilot audio, one diarization pass is about 1.3 GPU-hours and one
turbo transcription about 1 hour. `large-v3` is slower; its windowed speed is measured
in step 6 of §9.

### 8.2 Gold excerpts for text quality

*Changed 2026-12-22: corrected passages, made on the comparison page, replace the ten
excerpts and `score_text.py`.* The page (`/pipeline/compare`) shows what each
configuration said for a whole lesson, side by side, and steps through the places where
they differ. For each, Itay picks the version that was said,
writes the right one, or says it can't be made out. That is stored in
`transcript_references` by time and surrounding words, so a model tried later is scored
against the same passages (`processing/reference_score.py`).

Places where the versions differ in a word that can change the answer
(`evaluation/qa/meaning_words.txt`: negations, אסור and מותר, conditions) stand out in the
list and can be shown alone, and the scores count those passages separately. The list of
words isn't enough by itself: "לדאוג" for "לדרוך" spoils a question too (2191, 0:09).

What it can't show: mistakes all the compared models make alike, since nobody is sent
there. The scores rank models; they aren't a lesson's error rate.

To add a model: define it in `[audio.transcription_configs]`, then
`run --lesson N --stage transcribe --config NAME` for lessons that have corrected
passages. This stores its output and changes no transcript.

*The original plan:*


Timing is checked by ear (§7.3). Text quality needs a reference: 10 excerpts of about
2 minutes, two per series, from pilot episodes, chosen to include a caller on the phone
and a stretch of rabbinic terminology. Itay corrects the turbo-greedy text of each
excerpt by hand in a plain text file under `evaluation/qa/gold/`. That is about
1–2 hours of work.

A scoring script (`evaluation/qa/score_text.py`) transcribes just the windows overlapping
each excerpt with every configuration, which takes minutes, and reports:

- word error rate on normalised text (the lab's normalisation: niqqud, geresh and
  gershayim variants, punctuation);
- separately, errors that change meaning: dropped or added negations (`לא`, `אין`,
  `אסור`/`מותר` swaps), numbers, and a list of halachic terms and book names.

### 8.3 Configurations compared

| Name | Model | Beam | Prompt |
| --- | --- | --- | --- |
| `turbo_greedy` | ivrit-ai whisper-large-v3-turbo | 1 | none |
| `turbo_beam5` | same | 5 | none |
| `large_v3_greedy` | ivrit-ai whisper-large-v3 | 1 | none |
| `large_v3_beam5` | same | 5 | none |
| `*_prompt` | the best of the above | | a list of rabbinic vocabulary |

The prompt is a plain list of terms, drafted from the gold excerpts' errors and the
series names. It is tested last, and only on the best configuration. A prompt has
been seen to coincide with a long-form failure (`transcription-window-loss.md` §5), so
the integrity checks' results under it count as much as its word error rate.

**Beam search is dropped** (Itay, 2026-12-22, after comparing lessons 13, 2191 and 4795).
Beam 5 agrees now with one greedy model, now with the other, and sometimes with neither,
so it can't decide between them, and it takes about 7 times as long as `large_v3_greedy`
(690 s against 95 s for lesson 13). Neither greedy model is better everywhere: turbo reads
better in 2191, and skipped 18 s of 4795, a whole question, that `large-v3` has. The
direction: give the question-and-answer LLM both greedy transcripts, and have it say
"unclear" where they disagree on the ruling. Next: both over the pilot, and Itay listens.

### 8.4 The decision

Written as a decision document (`design.md` §8.5), for example
`documents/decisions/001-transcription-configuration.md`: the configurations, the pilot
and why, word error rate and meaning-changing errors per configuration, timing results,
check flags and failures, speed, the choice and the fallback, and the check thresholds.
Scores and spot-check results are exported to JSON beside it. No run ids.

**Listening by Itay, 2026-12-24** (ivrit.ai turbo = T, ivrit.ai large-v3 = L, Daf Yomi
large = DL, Daf Yomi turbo = DT):

| Lesson, time | Right | Wrong |
| --- | --- | --- |
| 4271, first 15 min | | The Daf Yomi models add nothing significant |
| 4271, 5:23 (חזון עובדיה) | L, DL, DT | T |
| 4271, 22:46 (what the doctor forbade) | L | DT says the opposite; T and DL are confused, not opposite |
| 3945, 3:05 (סילוק שולחן בסוכה) | DL | T, L, DT are very confused |
| 3945, 26:32 (a broom for מוקצה) | T, L, DL | DT says the opposite; the rest of the answer probably makes it clear |
| 3945, 60:20 ("לעולם יתפלל", a quote of חז"ל) | T, L, DT | DL, but clear a few seconds later; a search for the quote would settle it |
| 2102, 1:06 (music over the first asking) | | All four are garbled, and T loses the line at 1:08; the caller asks again at 1:24, clearly in all four |
| 2102, 5:26 (מנחה after hearing ברכו) | T, L, DL: they differ, but not confusingly | DT, all wrong |
| 2102, 13:26 (the rabbi asked for the question again) | All four, the second time it is asked | |
| 2102, 29:24 (helping the wounded) | L, DL, DT | T adds a "לא" that wasn't said |

DT is the worst: the opposite twice, and once all wrong. But T, the main one, also added a
"לא", which the second transcript corrects. To be heard: 2102 at 1:40, where L writes
"והסעודה תהיה" and the others "היא לא תהיה".

## 9. Order of work

| # | Work | Depends on | Size |
| --- | --- | --- | --- |
| 1 | **Done 2026-12-21.** `processing/audio.py`, `windows.py`, `urls.py` with unit tests: long regions, gaps, overlaps, speaker-change preference, padding, uncovered speech, URL aliases | – | M |
| 2 | **Done 2026-12-21.** Migration and models: `lesson_holds`, `stage_runs`, `diarizations`, `transcripts`; refusals in `reset_series.py` and the admin delete | – | S |
| 3 | **Done 2026-12-21.** `[audio]` settings; eligibility with the automatic holds; holds CLI | 1, 2 | S |
| 4 | **Done 2026-12-21.** `processing/diarization.py` (with embeddings and decoded duration) and the diarize pass | 2, 3 | M |
| 5 | **Done 2026-12-21.** `processing/transcription.py`, the checks and the transcribe pass; run on lesson 13 and compare with its known shift | 1, 4 | L |
| 6 | **Manifest confirmed 2026-12-21.** Pilot manifest proposed and confirmed; diarize and transcribe the pilot with `turbo_greedy`; measure speed | 5 | S |
| 6b | Post-processing step and the effort loop (§5.6); pilot rerun with it | 6 | M |
| 7 | Old lab removed (§7.1), after its lesson 13 fixture is exported and step 5 has used it; new lab: lesson view, spot-check page, side-by-side (§7.2–§7.4) | 5, 6 | L |
| 8 | Comparison page and scoring (§8.2); both greedy models over the pilot; passages corrected (Itay); the model chosen, then the prompt | 6 | M, plus Itay's time |
| 9 | Chosen configuration over the whole pilot; 300-point ear check (Itay, about 2–3 hours); thresholds set from flags against what was heard; decision document | 7, 8 | M, plus Itay's time |
| 10 | If the exit criteria hold: both passes over everything eligible, newest first. About 4.5 GPU-days | 9 | runs unattended |
| 11 | Documentation (§11) | along the way | S |
| 12 | Cleanup, before any question-and-answer extraction (Itay, 2026-12-22): go over the whole code base, remove what the chosen model makes unnecessary, simplify the database schema | 8 | L |

Steps 1–2 can be built in parallel. If the exit criteria fail in step 9, the cause decides
what happens next: a packing or check bug is fixed and the pilot rerun; a model problem
goes back to step 8.

Step 4 notes (2026-12-21). Diarization runs at 31–33× realtime on the GB10 (lessons
1708, 2183, 13), faster than the 21× the pilot estimate in §8.1 assumed: about 53 GPU-hours
for the five series. Lesson 13's new diarization matches the old lab's closely (1,448
turns against 1,393, the same seven speakers with the same shares of speech; half the
lab's turn starts are matched exactly and 90% within 34 ms), so decoding at 16 kHz
first changed nothing that matters. The shared operational loop (one lesson per commit,
five consecutive failures abort, progress in audio seconds) is
`pipelines/audio/passes.py`, for both passes. A failed attempt is a `stage_runs` row
with the traceback; an attempt killed midway leaves nothing and is simply redone.

Step 5 notes (2026-12-21).

- **Lesson 13.** The windowed transcript is `flagged` (one marked window, the intro) and
  its five clips are within 1.7 s. Against it, the old long-form transcript is 28.7–30.0 s
  early in every 5-minute period of the 58: the known shift, measured, and gone. Lesson 13's
  old lab diarization, long-form and windowed transcripts are fixtures in
  `tests/fixtures/lesson13/` (§10), with a regression test that measures the shift.
- **Speed.** `turbo_greedy` runs at 117–141× realtime on the GB10 including the checks,
  so transcription costs about a quarter of diarization (33×). The five series come to
  about 53 GPU-hours of diarization and 13 of transcription.
- **What the checks found.** Lesson 13's intro (an uncovered window, likely a jingle) is a
  loop of "אה," that the fallback doesn't fix either: kept and marked. Lesson 13 window 77
  and lesson 5353 window 127 were loops fixed by the fallback. Window 77 was one held
  letter over 19 s ("אהההה…"), which the n-gram rule can't see, so a held-letter rule was
  added. Lesson 5391 showed that a low word rate in an uncovered window is normal (music
  with stray words), so for uncovered windows only a rate too high counts.
- **Changes from §5.4.** `WindowedTranscript` also stores `decoded_duration_ms`;
  `ClipCheck` also stores `clip_words` and `matched_share`; a clip with under five words
  proves nothing and passes. A segment starting more than 0.5 s before the previous one
  ended counts as broken timestamps. `CheckStatus` lives in `processing/transcript.py`.
- **Five lessons run end to end** (13, 5385, 5387, 5391, 5353): four `passed`, lesson 13
  `flagged`, every clip within 1.7 s.

Step 6 notes (2026-12-21).

- **The pilot** (`evaluation/qa/pilot.toml`, from `evaluation/qa/propose_pilot.py`,
  confirmed by Itay): 30 episodes, 29.1 hours. Besides 1886 and 2210 it includes 1887
  and 2191, whose long-form transcripts were 11.8 s and 15.2 s off. Lengths are classed
  against each series' median rather than in thirds, because they cluster. Two of the
  13 variable-bitrate קול חי files are in it (4271, 4880). Eliyahu's dates are all 2019,
  probably the upload date, so only length varies there.
- **Lesson 1847 is a silent file** (22 minutes of digital silence, 298 KB): held by hand
  for re-download. Two guards came of it: a transcript with under 20 words per minute of
  audio fails (`min_words_per_minute`; a Q&A lesson has about 100), and digital silence
  is never taken for missed speech (`uncovered_floor_db`, −60 dBFS).
- **Lesson 5385 is dated 2027-11-26**: its title says 27.11.27, and it was published on
  27.11.26. Lesson 3928 in another series has the same kind of date. A discover problem,
  not fixed here.
- **The pilot run** (2026-12-21, `turbo_greedy`): 30 of 30 diarized and transcribed, no
  errors. Diarization ran at 33× realtime (53 min of GPU) and transcription at 109×
  (16 min), including the retries and clip checks. 22 `passed`, 6 `flagged`, 2 `failed`.
  - Of the 148 clips found (of 150), all were within 1.9 s, 146 within 0.71 s and 143
    within 0.5 s. Lessons 1887 and
    2191, whose long-form transcripts were 11.8 s and 15.2 s off, are within 1.9 s and
    0.3 s.
  - The six `flagged` are all קול חי (4192, 4521, 4580, 4795, 4880, 4994): one to three
    marked windows each, 5–52 s of speech.
  - **1852 failed falsely.** The clip's own transcription was the worse one (a loop of
    "איך אתה", "12" for "שתים עשרה", misheard words); the stored transcript is right. 43%
    of the clip's words were found.
  - **5083 failed rightly.** Window 150 (2906–2916 s) lost a sentence after its first
    segment; it is an advertisement, but the hole is real. The same loss as lesson 13's
    window 67 (§12), here in the middle of a window.
  - **After the pilot** (2026-12-22): the six flags were mostly jingles and adverts, but
    4795 had lost most of a caller's question (15:52–16:09), and the pilot had 77
    stretches of 2.5 s or more of speech with no text, 50 of them in the 12 קול חי
    lessons. The recordings are fine: given the stretch alone, the same model transcribes
    most of them. Hence the gap retry, the retry for too few words, and the "no speech"
    mark for loops where nobody is speaking (jingles). Users never read the transcript, so
    errors such as looping phone numbers are left alone.
  - So a clip not found says "look here", not which side is wrong, and the drops are
    real. Proposed: a clip not found re-transcribes the windows under it with the
    fallback and checks again; if that finds it, the window's text is replaced, and if
    not, the lesson is `flagged` rather than `failed`. Only a clip found far off in time
    fails a lesson. *(Built in step 6b, §5.6.)*

## 10. Tests

- **Unit:** window packing (every case in §5.3), segment time arithmetic, each check on
  synthetic input, clip matching, URL canonicalisation, the eligibility rules.
- **Regression fixtures** (small recorded inputs, not audio): lesson 13's turns and
  long-form transcript, exported from the old lab before it is removed, and a windowed
  transcript of it; a repetition loop; an empty speech window.
- **Database:** reruns are idempotent; `--config ... --no-activate` never changes the
  active transcript; a changed `audio_hash` makes an artifact stale; held lessons are not
  selected; resolved automatic holds aren't recreated; deletion is refused.
- **GPU** tests are marked and skipped by default: one short lesson end to end.

The database tests run against a separate `kol_torah_test` database in the same Postgres
container, migrated to head by a session fixture, and are skipped when Postgres is not
reachable. Nothing in the suite touches `kol_torah`.

## 11. Documentation

- New `documents/pipelines/audio.md`: stages 4–6, the state queries, how to run, resume
  and hold.
- `documents/database-schema.md`: the four tables.
- `documents/design.md`: §2.1 stage table (eligibility, diarize, transcribe as 4–6), §3
  the windowed method, §7.2 the schema.
- `documents/pipelines/transcription-window-loss.md`: the end-of-transcript check is not
  enough (parent §2.2), and windowed transcription is the remedy chosen.
- `documents/admin-lab.md`: rewritten for the new lab (lesson view, spot checks, side by
  side), with the removed job system described only as history.
- `audio-pipeline-plan.md`: marked superseded by this plan.
- `qa-preprocessing-plan.md`: M5's audio passes move to the end of M1.

## 12. Open points

- **Pilot list:** Itay confirms the proposed 30 (step 6).
- **Thresholds** for repetition, word rate, unresolved share and the short-episode
  minimum start as guesses and are set from the pilot. Until then a check only flags.
- **Speaker change inside a window.** Segment speakers are assigned on read with the
  `START` rule (parent §5.6). If the pilot shows segments spanning two speakers often,
  word-level timestamps are the next step. That changes the transcript format, so it is
  better found in the pilot than after the backfill.
- **Speech lost at a window's start.** In lesson 13 at 1562.5 s, the stored transcript
  skipped a phrase at the start of window 67 ("הריבוב מגדים שצריך עיון") and stretched the
  next segment's start back over it by about 2.6 s. The clip check saw it as a −1.6 s
  offset, inside the 3 s limit. The pilot's ear check shows whether this is common; if it
  is, more padding or overlapping windows are the candidates, and a check comparing a
  window's first words with a clip across its start.
- **The YouTube timeline.** Butbul's stored audio was downloaded from YouTube, so it
  should share the video's timeline. Step 6 compares the decoded duration with the
  video's duration for the pilot's Butbul episodes. A difference over 1 s is reported
  to the parent plan's M4 before any timing is trusted for playback.
