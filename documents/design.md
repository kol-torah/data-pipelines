# Kol Torah — Data Pipeline Architecture

**Status:** Draft for review
**Last updated:** 2026-12-25

---

## 1. Purpose and scope

Kol Torah makes online Torah lessons accessible using AI. This document covers the
**data ingestion and processing pipeline** and the internal app beside it. It does not
cover the public website — see `documentation/design/web-architecture.md` for that tier.

The pipeline takes lessons published across heterogeneous platforms and turns them into
structured, searchable, cross-referenced content: transcripts, summaries, topics and
tags, and canonical references to Tanach and Gemara that support reverse lookup from a
verse or *daf* back to the moment in the lesson that discusses it.

There is no user-facing UI in scope. The only interface built here is the admin app
(`admin-lab.md`), used by the data ingestion team — currently one person.

### Goals and constraints

These drove the decisions below. If one changes, re-read the sections it touches.

| #  | Requirement                                                                 | Consequence                                                     |
| -- | --------------------------------------------------------------------------- | --------------------------------------------------------------- |
| G1 | Lessons are almost always Hebrew, with Aramaic when Gemara is quoted        | Hebrew-specific ASR; language pinned, not auto-detected         |
| G2 | Transcription must be cheap enough to run over a large back-catalogue       | Local GPU inference, not per-minute hosted ASR                  |
| G3 | Model, prompt, and algorithm choices must be comparable before committing   | Recorded runs, timings and costs; pages to check results by ear (§8) |
| G4 | No single LLM vendor is assumed                                             | Provider-neutral call layer; usage and cost normalised          |
| G5 | Processing must be resumable and idempotent per lesson                      | Per-lesson, per-stage state in Postgres                         |
| G6 | Reverse lookup from a verse/*daf* to a lesson span                          | Canonical references plus timestamped spans, not free text      |
| G7 | Postgres in Docker, data persisted outside the container                    | Bind-mounted volume; backup scripts operate on the host         |
| G8 | The admin app runs locally, single-operator, no hosted deployment yet | No auth built for now; revisit if a hosted deployment happens |
| G9 | Audio is durable and re-processable without re-downloading from source      | Object storage bucket as the system of record for audio         |

---

## 2. Pipeline shape

The pipeline divides into two halves with materially different characteristics. This
split drives almost every other decision in this document.

```
   ┌──────────────── deterministic half ─────────────────┐  ┌──── experimental half ────┐

   discover → download → store → transcribe           ──►──  summarise
                                                             tag
     runs once per lesson                                    extract citations
     expensive to recompute (GPU hours, bandwidth)           embed / index
     single-valued output
                                                             runs many times per lesson
                                                             cheap to recompute (text in, text out)
                                                             multi-valued by design
```

**The transcript is the handoff artifact.** Everything to its left is a fact about the
lesson. Everything to its right is an *interpretation* of it, and interpretations are
plural until one is chosen.

This matters practically: an experiment on that half never touches the GPU, the network, or the audio
bucket. It reads transcripts and makes LLM calls. That makes iteration fast, cheap, and
— because every run reads byte-identical input — genuinely comparable.

### 2.1 Stages

| # | Stage             | Half          | Notes                                                                 |
| - | ----------------- | ------------- | --------------------------------------------------------------------- |
| 1 | Discover          | deterministic | Per-source adapters: YouTube playlists, RSS feeds scraped for mp3 links, proprietary APIs (Spreaker). Emits candidate lessons with source metadata. |
| 2 | Download          | deterministic | Fetch audio. Video is discarded — audio only.                         |
| 3 | Store             | deterministic | Upload to object storage; record URI and content hash.                |
| 4 | Eligibility       | deterministic | Holds back duplicates, very short files and wrong recordings (`pipelines/audio.md`). |
| 5 | Transcribe        | deterministic | Diarization, then two local Whisper models (see §3). Timestamped segments. |
| 6 | Summarise         | experimental  | Per content type (see §2.2).                                          |
| 7 | Topics and tags   | experimental  | LLM topic extraction, then grouping of topics into a tag taxonomy.    |
| 8 | Citations         | experimental  | See §6.                                                               |
| 9 | Embed and index   | experimental  | Chunking plus embeddings for semantic search; Postgres full-text for lexical search. |

### 2.2 Content types

Four shapes, needing different handling downstream:

- **Long single-topic lessons** — the baseline case.
- **Lesson series** — usually working through a book. Individual lessons are not
  self-contained; summarisation and tagging need series context.
- **Short single-topic lessons** — e.g. *halacha yomit*. High volume, low duration.
- **Long Q&A and radio shows** — must be segmented into individual questions before
  anything else is useful. A summary of a two-hour call-in show as a single unit has
  little value.

Content type is a property of the source or the lesson, established during discovery
where possible, and is an input to the experimental stages. Segmentation of Q&A shows
is an open design question (§9).

### 2.3 Deduplication

The same lesson can appear more than once. Two lessons with byte-identical audio, or with
the same source URL, are held at eligibility until a person decides
(`pipelines/audio.md`).

Not built: finding the same lesson in a different recording, by comparing transcripts.

---

## 3. Transcription

**Models:** two Hebrew fine-tunes of Whisper, and every lesson is transcribed by both:

- [`ivrit-ai/whisper-large-v3-turbo`](https://huggingface.co/ivrit-ai/whisper-large-v3-turbo),
  the main one. Trained on the largest Hebrew audio corpus available and licensed for
  commercial use. Of the models tried it loses the least speech.
- [`portal-daf-yomi/whisper-large-v3`](https://huggingface.co/portal-daf-yomi/whisper-large-v3),
  trained further on recorded Gemara lessons. It knows halachic terms better, and has most
  of what turbo skips. Gated: the terms are accepted per Hugging Face account.

Chosen on 2026-12-24 by listening to lessons beside the transcriptions. All of them make
mistakes, and not the same ones, which is why two are kept: together they leave less speech
without text than one model with retries (`pipelines/audio.md`).

**Runs locally** on a Dell Pro Max with an NVIDIA GB10 and 128 GB of unified memory.
Transcription cost is therefore not a factor in any design decision here (G2).

Two properties of these models shape the code:

- **Language detection is degraded by design.** The model cards state this explicitly —
  they are built for mostly-Hebrew audio. Pin `language="he"`; never auto-detect.
- **Aramaic is not distinguished.** Gemara quotations come out in Hebrew script,
  unmarked. Identifying them is the citation stage's job (§6), not the ASR stage's.

Greedy decoding: a beam of 5 was tried and made no difference worth its time. Untried:
`initial_prompt`, which biases vocabulary and might help on names.

Transcriptions carry their whole configuration and are **not destructively overwritten**. A
future re-transcription is a comparison, not the loss of weeks of GPU time.

### Platform note

The machine is **aarch64**, not x86, and runs **CUDA 13**. Large local LLMs (Gemma 4,
Qwen 3.6, both tens of billions of parameters) already run on it via Ollama at acceptable
speed, but Ollama's bundled runtime says nothing about whether a `pip`-installed
PyTorch/CUDA stack works — that had to be checked separately.

**Engine: plain `transformers` inference, until further notice.** Tested directly against
`ivrit-ai/whisper-large-v3-turbo` on a real ~40-minute lesson: `torch` installs cleanly
with working CUDA (device detected as `NVIDIA GB10`, compute capability 12.1), and
transcription ran at roughly **20x real-time** (2400s of audio in ~122s) using **~3.4 GB**
of GPU memory in fp16 — far under the 128 GB ceiling, so cost/throughput is a non-issue
(G2) and there's no pressure to optimise further.

Two alternatives were tried and rejected for now:

- **`faster-whisper` (via `ctranslate2`).** The aarch64 wheel on PyPI installs but is
  **CPU-only** — confirmed both directly (`ctranslate2.get_cuda_device_count() == 0`) and
  through `faster-whisper` itself, which raises `"This CTranslate2 package was not
  compiled with CUDA support"` on `device="cuda"`. Root cause: `ctranslate2`'s CUDA
  builds target **CUDA 12**, and this machine runs **CUDA 13**. A source build with CUDA
  enabled is possible in principle but would mean maintaining two CUDA runtimes side by
  side, which we're not willing to do. **Revisit once `ctranslate2` ships a CUDA 13
  build** — no code should assume this engine is unavailable forever, just that it isn't
  usable today.
- **`insanely-fast-whisper`.** Installs without needing `flash-attn` (which has no aarch64
  wheels and isn't a hard dependency), but in practice pegged the CPU at 100% while GPU
  utilisation sat at 2-4% — it isn't actually running on the GPU on this platform. Not
  worth debugging further given `transformers` already meets G2 on its own; dropped.

### Diarization

**Model:** [`ivrit-ai/pyannote-speaker-diarization-3.1`](https://huggingface.co/ivrit-ai/pyannote-speaker-diarization-3.1)
via `pyannote.audio`, using ivrit.ai's own segmentation fine-tune
(`ivrit-ai/pyannote-segmentation-3.0`) and `AgglomerativeClustering` (the pipeline's
configured clustering method — cosine-distance based, not PLDA-scored). Chosen over the
stock `pyannote/speaker-diarization-3.1` pipeline because ivrit.ai's fork and its
segmentation model are both **MIT-licensed and ungated**, while the stock pipeline
requires accepting Hugging Face's gated-repo terms.

**A Hugging Face token is required anyway**, for an unrelated reason: `pyannote.audio`
4.x's `SpeakerDiarization.__init__` unconditionally loads a PLDA scoring component from
`pyannote/speaker-diarization-community-1` (a separate, gated repo) regardless of which
clustering method is configured — even though `AgglomerativeClustering` never reads it.
A workaround exists (monkeypatching the loader to skip the unused download) and was
tested successfully, but the token is the supported path and doesn't depend on
`pyannote.audio` internals that could shift across versions, so that's what we're using.
`HF_TOKEN` goes in `.env` like any other secret, per the config convention in `CLAUDE.md`
— never a bare environment variable read ad hoc.

**Speed:** tested directly on the same ~40-minute lesson used for the transcription
tests: **~110s, roughly 22x real-time** — the same speed class as transcription, so
diarization adds no meaningful throughput pressure (G2).

**Speaker identity does not need to be accurate — only host-vs-not does.** The only
thing the pipeline needs from diarization is enough structure to tell a question from a
follow-up from an answer; it does not need to reliably re-identify the same caller across
turns. On the test lesson, the pipeline reported 9 distinct speaker labels for what is
almost certainly a host plus a handful of phone-in callers — over-segmentation on
caller-quality audio, a known pyannote failure mode. This is acceptable as-is: the host
was identified consistently as a single dominant label throughout, which is the property
that actually matters. No clustering-parameter tuning is planned unless this assumption
turns out to be wrong in practice.

**Speakers in the text** (`splitting/text.py`): each segment takes the speaker whose turns
overlap it most, and speakers are named by how much they speak, so "S1" is nearly always
the rabbi.

Not attempted: **splitting a segment that straddles a speaker change.** Whisper segments
carry no word-level timings here, so a split would be a guess at where in the string to
cut; doing it properly means requesting word timestamps from the model first.

**Implementation note (pyannote.audio 4.x): feed it a preloaded waveform, not a file
path.** The pinned pipeline decodes file paths via `torchcodec`, whose probed container
duration can disagree by a few hundred samples with what actually decodes for lossy
formats — reproduced on both this project's `.mp3` and `.opus` cached audio, not a
one-off. `pyannote.audio`'s own `crop()` then raises on the mismatch, which in practice
meant every real diarization run failed. The library's own documented workaround —
loading the file once via `soundfile` into an in-memory `{"waveform": tensor,
"sample_rate": int}` and passing that to the pipeline instead of a path — avoids the
probe-vs-decode disagreement entirely and is what `processing/diarization.py` does. Also note for
future readers: the non-legacy `SpeakerDiarization` pipeline (the current default)
returns a `DiarizeOutput` dataclass (`.speaker_diarization`, `.exclusive_speaker_
diarization`, `.speaker_embeddings`), not the bare `Annotation` older examples assume —
`.speaker_diarization` is the `Annotation` with `.itertracks()`.

Both findings were confirmed end to end on this machine: a 58-minute real Q&A lesson
diarized in 160s (~22x real-time, matching the estimate above) and produced 7 speaker
labels with one label overwhelmingly dominant (2314s vs. the next-highest at 95s) — the
same single-dominant-host pattern the original hand-test found.

---

## 4. LLM access

**All LLM calls go through [LiteLLM](https://github.com/BerriAI/litellm).** One
interface covers hosted providers and local models served over an OpenAI-compatible
endpoint, and its proxy provides budget controls consistent with how spend is already
managed.

**Provider candidates**, in current order of intent:

| Provider           | Role                                                            |
| ------------------ | --------------------------------------------------------------- |
| OpenAI             | First candidate — API account and budget limits already in place |
| Claude *or* Gemini | Second provider, undecided                                       |
| Gemma 4 / Qwen 3.6 | Local on the GB10; likely sufficient for simpler stages          |

No stage may assume a specific vendor.

### 4.1 Usage accounting

Providers disagree about what a token field means, and the disagreement is silent:

| Provider  | "Input tokens" field                | Includes cached tokens? |
| --------- | ----------------------------------- | ----------------------- |
| OpenAI    | `usage.prompt_tokens`               | **Yes** — cached broken out in `prompt_tokens_details` |
| Gemini    | `usageMetadata.promptTokenCount`    | **Yes**                 |
| Anthropic | `usage.input_tokens`                | **No** — it is the uncached remainder |

Adding cached tokens to the input count double-counts on two providers and is required
on the third. LiteLLM normalises into OpenAI's shape, which moves this problem into the
library rather than eliminating it. Therefore:

- **Verify the mapping once per provider** against a recorded real response, as a test.
- **Persist the raw provider payload** (`response._hidden_params`, which also carries
  LiteLLM's own `response_cost`) alongside the normalised numbers. A mis-mapping
  discovered later is then recomputable rather than permanently baked into months of
  comparisons.
- **Freeze the resolved cost** onto the stage row at write time. Rates change; historical
  comparisons must not silently rewrite themselves.

Normalised fields, named for billing class rather than any vendor's vocabulary:
`uncached_input_tokens`, `cached_input_tokens`, `cache_write_tokens`, `output_tokens`,
`reasoning_tokens`.

Local models get zero cost; their meaningful measures are duration and tokens per second.

### 4.2 Structured output

Reliable JSON matters most for citations and tagging, and the mechanism differs per
provider — OpenAI strict JSON schema, Gemini `responseSchema`, Anthropic
`output_config.format`, and constrained decoding (GBNF grammars, or xgrammar/outlines)
for local models. This is a capability difference, not just syntax. Runs record which
mechanism was used, because it affects comparability.

---

## 5. Orchestration and state

**Custom Python stages with per-lesson state in Postgres.** No external orchestrator.

Prefect was evaluated previously and found underwhelming. Dagster's asset model is
conceptually a good match for re-processable content, but it is heavy for a single
operator.

Each stage is a plain function over one lesson. The runner records, per lesson and
stage: status, timing, inputs hash, outputs, and errors. Consequences:

- **Resumable** — a crashed run resumes at the first incomplete stage.
- **Idempotent** — re-running a completed stage is a no-op unless inputs or config changed.
- **Selectively re-runnable** — one stage can be run again for one lesson without
  touching anything upstream.

Retry, backoff, and concurrency limits are written by hand. This is the accepted cost of
avoiding an orchestrator; the scope is small enough that it is a few hundred lines.

---

## 6. Citation extraction

The hardest stage, and the one with the most external dependency.

### 6.1 The problems

1. **Normalisation is not optional, only its timing is.** Reverse lookup (G6) needs
   canonical references, because free-form strings cannot be indexed.
2. **Spoken citations are not written citations.** A speaker says
   *"בגמרא בבא מציעא דף נט עמוד א"*; the written form is *"ב״מ נט."*. The *daf*/*amud*
   distinction in written Hebrew is **punctuation** (`נט.` = 59a, `נט:` = 59b), which
   ASR will not reliably produce. Gematria and digits are used inconsistently. Spoken
   discourse is also far more elliptical than written — *"והגמרא שם אומרת"*.
3. **ASR errors land exactly where they hurt.** Tractate names, rabbi names, and numbers
   are the highest-risk tokens for a speech model and are precisely what a citation is
   made of. A misheard *daf* number yields a *confidently wrong* reference, which is
   worse than a missing one — a user follows it, lands somewhere unrelated, and stops
   trusting the feature.
4. **Verbatim quotation without citation is constant.** A speaker quotes a *pasuk* and
   never says where it is from, because the audience knows. No citation *detector* can
   catch this.
5. **Timestamps constrain the input format.** Detection returns character offsets; the
   reverse index needs timestamped spans. A char-offset → segment map must be maintained
   for every submission. Cheap now, expensive to retrofit.

### 6.2 Sefaria

[Sefaria](https://www.sefaria.org) provides a purpose-built citation detector, not just a
text API. The [Linker API](https://developers.sefaria.org/docs/linker-api)
(`POST /api/find-refs`) accepts arbitrary text and returns detected citations with
character offsets, matched text, and canonical references. Hebrew detection uses a BERT
model; *ibid* chains are supported; ambiguous citations return multiple candidates rather
than a silent guess. The call is asynchronous — POST returns a task id, then poll
`/api/async/{task_id}`. No API key required, and no documented rate limits.

**Licensing has a clean line through it.** Sefaria's *code* is GPL-3.0 (irrelevant when
only calling the API). *Texts* are mixed — public domain, various Creative Commons, and
some [unverified](https://developers.sefaria.org/docs/usage-of-our-name-and-logo), varying
per translation version. Storing **canonical references is storing facts** and carries no
licensing exposure. **Displaying quoted text does.** The schema therefore keeps the
reference separate from any cached text, so that decision stays open.

### 6.3 Approach

A three-part design:

- **Primary — LLM extraction into Sefaria resolution.** The LLM reads timestamped
  transcript with surrounding context, identifies citation spans including elliptical
  ones, and rewrites spoken forms into canonical-ish citation strings, using context to
  repair ASR noise. The Linker then resolves each candidate to a canonical reference.
  Two stages, independently testable.
- **Secondary — quotation matching against a local corpus.** A different detection axis,
  not an alternative. Index Tanach and Talmud locally and match transcript n-grams to
  catch problem 4, which the primary path structurally cannot.
- **Validator — Sefaria, in every path.** Any reference that does not resolve is flagged
  rather than indexed. This is the guardrail against problem 3.

Each stored citation carries: canonical reference, raw span text as spoken, timestamp
range, detection method, and confidence. Reverse lookup filters on confidence, so the bar
can be raised or lowered later without re-extracting.

**Linker-alone is the baseline.** It is free and quick to implement, and it measures
how much the LLM stage is actually buying. This is the intended first experiment.

---

## 7. Storage

### 7.1 One database

**One Postgres database (`kol_torah`), one schema.** Postgres runs in Docker with its data
directory bind-mounted to the host (G7). There is no production system yet, so nothing has
to be isolated from it; revisit when there is one. (An earlier design had a second database
for experiments, then a `lab` schema, dropped on 2026-12-25.)

What a model said is stored whole, with its configuration, and a new run adds a row rather
than replacing one. What can be computed from that isn't stored.

### 7.2 Schema sketch

What exists is in `database-schema.md`. For the later stages, indicative and not final:

```
runs             (id, kind, config, git_sha, git_dirty, started_at, ended_at, notes)
stage_runs       (id, run_id, lesson_id, stage, status,
                  started_at, ended_at, duration_ms,
                  provider, model, structured_output_mode,
                  uncached_input_tokens, cached_input_tokens, cache_write_tokens,
                  output_tokens, reasoning_tokens,
                  cost_usd, raw_usage, error)

summaries        (id, lesson_id, run_id, text, ...)
topics           (id, lesson_id, run_id, ...)
tags             (id, name, ...)          -- taxonomy; see §9
lesson_tags      (lesson_id, tag_id, run_id, confidence)
citations        (id, lesson_id, run_id, canonical_ref, raw_span,
                  start_ms, end_ms, method, confidence, resolved)
chunks           (id, lesson_id, run_id, start_ms, end_ms, text, embedding)
```

Audio lives in an object storage bucket (G9); the database stores the URI and content
hash, never the bytes.


### 7.3 Backups

`scripts/dump-db.sh`, a `pg_dump` run from the host. By hand for now, before anything
that could lose data. The transcriptions make it worth keeping one elsewhere: they can be
made again, but it takes weeks of GPU time.

Audio durability is the bucket's responsibility, not the backup script's. The bucket is
the reason a lost database is recoverable at all: transcripts can be regenerated from
audio, but audio cannot be regenerated from anything.

---

## 8. Choosing models and prompts

There is no general experimentation tool. One was built, used to choose the transcription
models, and removed (2026-12-25). What stays is how a choice is made:

- **Results are stored, not shown and lost**, with the configuration and the git SHA they
  were made with. The admin app (`admin-lab.md`) is a viewer over them and never runs a
  stage itself.
- **A person checks against the audio.** For dividing lessons into questions, that is the
  split page and its marks (`plans/qa-splitting-test-plan.md`).
- **Lessons are chosen on purpose, never at random**: bad sound, long shows, every
  program. A prompt tuned on one kind of lesson fails on another.
- **The outcome is a written decision** in the repository: what was compared, on which
  lessons, and why one was chosen.

---

## 9. Open decisions

- **Embedding model for Hebrew.** Not yet evaluated. General-purpose multilingual
  embeddings are uneven on Hebrew, and this choice determines semantic search quality.
- **Chunking strategy.** Interacts with both the embedding choice and the reverse-lookup
  requirement, since chunks need timestamp boundaries.
- **Search architecture.** Postgres full-text plus `pgvector` is likely sufficient
  initially and avoids a component. The web architecture document flags the same question
  and notes Hebrew stemming and *nikud* handling as the risk.
- **Tag taxonomy management.** How LLM-extracted topics are grouped into stable tags,
  whether the taxonomy is curated or emergent, and how it evolves without invalidating
  existing assignments.
- **Object storage provider.** GCP or AWS. The web architecture document leans GCP; no
  reason to diverge.
- **Relationship to the website's database.** The web tier has Django owning a Postgres
  database. Whether `kol_torah` *is* that database, or publishes into it, is undecided
  and should be settled before the first production run.

---

## 10. Invariants

Enforce these in code review or CI, not by memory.

1. Model code (`processing/`) knows nothing of the database or of who calls it.
2. The admin app never executes a pipeline stage.
3. Every LLM call records normalised usage, the raw provider payload, and a cost frozen
   at write time.
4. Every run records a git SHA and dirty flag.
5. Transcriptions are never destructively overwritten; a re-transcription is a new row.
6. Citation extraction preserves a character-offset to timestamped-segment mapping.
7. A citation that does not resolve against Sefaria is flagged, never indexed.
