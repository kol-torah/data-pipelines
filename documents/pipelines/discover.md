# Discover pipeline

**Status:** Implemented — stages 1-3
**Last updated:** 2026-11-15
**Code:** `src/data_pipelines/pipelines/discover/`

---

## 1. Purpose

Turns a series' adapter into safely-stored audio: candidate lessons at the source →
rows in `lessons` → audio downloaded → audio uploaded to the bucket. This is
`design.md` §2.1's stages 1–3 (Discover, Download, Store) — the start of the
deterministic half of the pipeline. Everything past this point (transcription
onward) is a separate pipeline, not part of this one.

Three independently runnable stages, plus a runner that chains all three across
every series in one process (`run.py`) for periodic/cron use. Each stage is
idempotent on its own — re-running any of them after nothing changed at the source,
or after a prior run was interrupted partway, is safe and just picks up where it
left off. See `database-schema.md` §3.4/§3.4a for the two tables this idempotency is
built on.

---

## 2. Diagram

```mermaid
flowchart TD
    subgraph S1["Stage 1 — Discover (s01_discover.py)"]
        A1["adapter.discover()"] --> A2{"external_id already\nin lessons?"}
        A2 -->|yes| A3["skip"]
        A2 -->|no| A4["insert Lesson row"]
    end

    A4 --> LESSONS[("lessons")]

    subgraph S2["Stage 2 — Download (s02_download.py)"]
        B0["lesson has no\naudio_files row and no\nlesson_downloads row"] --> B1{"already in the\nbucket? (storage.py:\nlist_existing_audio)"}
        B1 -->|yes| B2["insert audio_files row\nfrom S3 object metadata —\nnever downloaded"]
        B1 -->|no| B3["adapter.download()\nasync, one task per lesson,\nself-throttled per source"]
        B3 --> B4["move to local cache staging:\n{cache_root}/staging/{series}/{external_id}.{ext}"]
        B4 --> B5["insert lesson_downloads row"]
    end

    LESSONS --> B0
    B2 --> AUDIOFILES[("audio_files")]
    B5 --> LESSONDL[("lesson_downloads")]

    subgraph S3["Stage 3 — Store (s03_store.py)"]
        C1["lesson_downloads row exists,\nno audio_files row yet"] --> C2["move file into place:\n{cache_root}/{storage_key}\n(skipped if already there)"]
        C2 --> C3["ffprobe duration +\nsha256 of the audio"]
        C3 --> C4["upload to S3, with hash +\nduration as object metadata"]
        C4 --> C5["insert audio_files row"]
        C5 --> C6["delete lesson_downloads row"]
    end

    LESSONDL --> C1
    C5 --> AUDIOFILES
```

The dotted-feeling shortcut through the middle — `B1 -->|yes| B2` — is the bucket
recovery path (§4): a lesson can go straight from "just discovered" to "fully
stored" without ever touching stage 3, if its audio already exists in the bucket
from a previous run.

---

## 3. Stage 1 — Discover (`s01_discover.py`)

Calls the series' adapter's `discover()` and inserts a `Lesson` row for every
candidate whose `external_id` isn't already known for that series.

Idempotent via the `(series_id, external_id)` unique constraint on `lessons`
(`database-schema.md` §3.3) — no cursor or checkpoint needed. Re-running after
nothing changed at the source re-derives the same candidates and inserts nothing.

`discover_new_lessons()` already knows every `external_id` the database has for the
series before it calls the adapter at all, so that set — plus the stage's own live
`Progress` display — is passed straight into `adapter.discover(known_external_ids=...,
progress=...)`. Both are hints, not a contract (`SeriesAdapter.discover()`,
`adapters/base.py`): an adapter whose discovery is already cheap in one shot (e.g.
`YouTubePlaylistAdapter`, one `yt-dlp --flat-playlist` call per playlist) can ignore
`known_external_ids` entirely and just yield everything, since the `external_id`
check above still filters it regardless. It exists for the opposite case — a source
where seeing a single candidate costs its own network round-trip (`ElyahuQAAdapter`'s
two-hop discovery, `adapters-plan.md` §1.2) — where skipping that cost for lessons
already known is the difference between a rerun costing one request per lesson in the
archive and costing only the (cheap) listing calls. `progress`, when given, is
somewhere for an adapter to render its own nested task(s) into the stage's existing
display rather than opening a second, competing one — e.g. `ButbulDailyHalachaAdapter`
shows a per-playlist sub-bar (it's the only Butbul series with more than one
playlist), `ElyahuQAAdapter` shows a per-item one.

**A reused URL marks the earlier lesson unavailable.** A new lesson whose `url` is
already another lesson's, from the same source, means the source replaced that lesson's
file in place. The earlier lesson gets a `lesson_unavailability` row
(`database-schema.md` §3.7) naming the new one, and the run prints it and counts it as
`marked unavailable`. `UrlOwners` tracks each source's URL owners across all of that
source's rules in a run, the same way the known-external-id set does. The rule is generic
but only fires where URLs can be reused: a YouTube URL is derived from the video id, and
Ariel and Eliyahu have one URL per episode. It exists for קול חי, which until June 2026
overwrote one fixed-name file each week (`emess-radio-plan.md` §2.2).

```bash
uv run python -m data_pipelines.pipelines.discover.s01_discover               # every series
uv run python -m data_pipelines.pipelines.discover.s01_discover <series-slug> # one series
```

### 3.1 Rule kinds, and which half of the system decides each

Four kinds exist. Three are answered entirely at the source — a playlist id, a title
prefix, a whole feed — and live in the adapter. The fourth does not.

| Kind | Config | What it lists |
| --- | --- | --- |
| `youtube_playlist` | `playlist_id` | one playlist |
| `youtube_playlist_prefix` | `title_prefix` | every playlist on the channel whose title starts with it |
| `whole_feed` | *(none)* | the source's own listing |
| `title_match` | `speakers`, `topic`, `exclude` | the channel's uploads feed, sliced by what each title says |

`title_match` (`adapters/base.py`, `adding-series-plan.md` §2.1) exists for a channel
whose playlists are vestigial — כולל חזון עובדיה's three cover 145 of 4,650 videos — so
the uploads feed is the only complete listing and the series boundary is *who is
speaking* rather than where the video sits.

**It is the one kind decided in two places, and that split is deliberate.** `topic` and
`exclude` are facts about a title, so `YouTubeSourceAdapter._discover_title_match`
applies them. `speakers` are **speaker slugs matched after alias resolution** — turning
`אהרן בוטבול` into a speaker id is what the `speaker_aliases` table is for, and the
adapter has no session to read it with. So the routing lives in `s01_discover.rule_admits`,
next to `resolve_speaker_ids`, and the adapter hands the pipeline one candidate per
plausible lesson rather than one per video on the channel.

Two consequences worth knowing before writing such a rule:

- **Routing never falls back to `default_speaker`.** A rule that filters by speaker
  admits only what the *source actually named*; the fallback would have it claim every
  unattributed video on the channel. A series whose titles name nobody therefore uses an
  empty `speakers` with a `topic` — `ביאורים על פרשת השבוע` is exactly that — and gets
  its attribution from `default_speaker` after the fact.
- **One listing per source per run.** Five rules over one 4,650-video channel must not
  mean five listings. `discover_all` builds one adapter per source and reuses it, and
  `YouTubeSourceAdapter.list_uploads` memoizes on that instance.

`title_match` is not YouTube-only. The קול חי programs (`adapters/emess.py`) use it with
no `speakers`, purely for `exclude`: each program is the source's whole listing, but
`whole_feed` has no config, and דרך חיים's listing carries another rabbi's broadcast
that only its title gives away.

Skips are counted and reported at every layer — a parser's own boilerplate rules (`לו"ז`,
live-stream placeholders), a rule's `exclude` patterns, and candidates no rule claimed.
An exclusion that quietly eats 400 real lessons is the failure this design is built to
make visible (§2.5).

---

## 4. Stage 2 — Download (`s02_download.py`)

**"Needs download"** = no `audio_files` row (fully stored), no
`lesson_downloads` row (already downloaded, awaiting store — `database-schema.md`
§3.4a), and no `lesson_unavailability` row (§3.7). The last matters when a source can
replace a file in place: such a lesson would otherwise download the replacement under
its own name. `--lesson-id` refuses an unavailable lesson outright. Both are database rows, not filesystem checks — a download that dies
partway through (network drop, disk full, killed process) can leave a real,
non-empty file sitting at the staging path, and only a row written *after* the file
is fully in place can tell "downloaded" apart from "downloading, or failed midway".

### 4.1 Bucket recovery, before downloading anything

Before queuing a lesson for download, `recover_from_bucket()` checks whether its
audio is already sitting in the bucket — the database can be reset (schema +
catalogue restored from migrations/seed, but discovered lessons and their
`audio_files` rows gone with it) while the bucket, which nothing in this pipeline
ever deletes from, still has everything already uploaded from a prior run.

The check is a prefix search, not an exact key lookup: `storage_key` embeds
`format` (`{series_slug}/{external_id}.{format}`), but `format` is only known after
a file has been downloaded and probed — a chicken-and-egg problem for a check that
has to happen *before* downloading. Since `external_id` is unique within a series,
listing everything under `{series_slug}/` and matching by filename (ignoring the
extension) finds the object regardless of what format it happened to be stored in.

The check is scoped to lessons that actually need one. Reading an object's custom
metadata costs a `HEAD` round-trip per object — the listing itself is cheap, the
metadata is not — so `list_existing_audio()` takes the pending lessons'
`external_id`s and skips every key outside that set, and `recover_from_bucket()`
doesn't hit the bucket at all when nothing is pending. That is the ordinary case on
a re-run: `lessons_needing_download()` has already excluded every lesson with an
`audio_files` row, and re-deriving from the bucket what the database already knows
would cost minutes of serial `HEAD`s for a guaranteed-empty result. The full sweep
happens only in the situation it exists for — a database that lost rows the bucket
still has.

A match is only usable if the object carries `content-hash` and `duration-s` as
custom S3 metadata (attached at upload time by stage 3, §5) — those can't be
recovered any other way without downloading and re-probing the file, which is
exactly what this check exists to avoid. An object missing that metadata (e.g.
uploaded before this convention existed) is silently treated as not found.

A recovered lesson gets its `audio_files` row inserted directly from the object's
metadata (`storage_key`, `format`, `bytes` from the listing; `content_hash`,
`duration_s` from the metadata) — it never enters the download queue, never gets a
`lesson_downloads` row, and the file is **never pulled down to the local cache**.
Local download only happens on demand, later, in the transcription pipeline.

### 4.2 Actually downloading

For lessons that really are new, `adapter.download()` runs — one `asyncio` task per
lesson, with a stage-level `MAX_CONCURRENT` semaphore (`s02_download.py`) capping
how many of those tasks are actually in flight at once. The cap is deliberate and
separate from any adapter's own throttling: every task is scheduled up front, so
without it every lesson would sit "in flight" simultaneously — each showing a live
progress row — while blocked on an adapter's rate limiting underneath, which both
looks like, and is, more downloads running at once than intended. Tune the constant
to change the stage's ceiling.

Below that ceiling, this stage doesn't manage rate limits itself; each adapter is
responsible for throttling its own downloads against its own source's limits
(`YouTubePlaylistAdapter` serializes every download through a shared
`asyncio.Semaphore(1)`, since YouTube's anti-bot limits are per-IP, not
per-playlist or per-series — see `adapters/youtube.py`).

YouTube also gets a pause of 5–10 seconds between downloads, as yt-dlp's wiki recommends.
When it answers "Sign in to confirm you're not a bot", it is refusing our address, not the
video (2026-12-25: every download failed, with yt-dlp up to date). After three of these in
a row the run doesn't try the rest of its YouTube lessons and says how many there were
(`SourceBlocked`); other sources go on. The next run tries them again: wait a day, or run
from another network. Passing cookies risks a ban of the account they belong to.

A finished download is moved into a **staging** area — deliberately not the same
directory as the final local cache (§4.3 of `database-schema.md`), since
`storage_key` (and therefore the final cache path) isn't known until stage 3 probes
the file's format:

```
{local_cache_dir}/staging/{series_slug}/{external_id}.{ext}
```

Each `lesson_downloads` row is written as soon as that lesson's download finishes,
in completion order — `download_all()` consumes the tasks through
`asyncio.as_completed` (not `asyncio.gather`) and calls `record_download()` per
outcome. Batching the writes until the whole job list was done would mean a run
interrupted partway through (Ctrl+C, a crash) loses the record of lessons already
downloaded, and the next run re-downloads them.

This is safe with a plain, non-async `Session` even though the downloads themselves
overlap: `asyncio` is cooperative, so the write happens between awaits, never
actually concurrently with another task's code. A lesson that fails to download is
logged and simply left out — it'll show up again next run.

Two checks run on every download, whatever the adapter:

- **An empty file is a failure, not a download.** One קול חי file is served as
  `200 audio/mpeg` with `Content-Length: 0`. It is refused (`EmptyDownload`) and fails
  visibly every run, rather than being recorded as a 0-byte success that stage 3 then
  can't probe.
- **The staged file is flushed to disk (`fsync`, file and directory) before its row is
  written.** On 2026-11-15 a power loss a few minutes after a batch of downloads left
  five rows recording tens of megabytes beside files the filesystem had never flushed,
  all of them 0 bytes after the reboot. The row is the pipeline's promise that the file
  is there, so it can only be written once that's true.

```bash
uv run python -m data_pipelines.pipelines.discover.s02_download               # every series
uv run python -m data_pipelines.pipelines.discover.s02_download <series-slug> # one series
uv run python -m data_pipelines.pipelines.discover.s02_download --lesson-id 42 # one lesson
```

### 4.3 The yt-dlp version check

YouTube changes its extraction and anti-bot behaviour on its own schedule, and
`yt-dlp` follows with a fix. An install that has drifted a few weeks behind stops
being able to download at all — typically as a blanket `HTTP 403: Forbidden` on
*every* video, including ones that downloaded fine the month before. That failure
reads like a problem with the videos rather than with the tool, and because only
newly-discovered lessons are ever downloaded (§4.1), it can look narrower than it is:
in August 2026 it presented as "the Butbul Halacha Yomit clips from the last two
weeks fail", when in fact every download was failing and Halacha Yomit was simply the
only series with new material.

So `warn_if_outdated()` (`adapters/yt_dlp_cli.py`) runs at the top of `run.py`, and
of stage 1's and stage 2's `main()`. It asks the yt-dlp *binary* for its version
(what actually runs, not what package metadata records) and compares it against
PyPI's `info.version`.

A few properties worth keeping:

- **It never fails a run.** An unreachable PyPI, or a missing binary, prints a line
  and carries on — a version check is not a reason to stop.
- **It compares against latest *stable*, and doesn't nag about nightlies.** yt-dlp
  publishes nightlies to the same PyPI project as PEP 440 prereleases (`.devN`),
  which `info.version` excludes by definition. Someone deliberately running a nightly
  is *ahead* of latest-stable and is left alone.
- **Version comparison is component-wise, not textual.** The CLI zero-pads
  (`2026.08.19`) where PyPI does not (`2026.8.19`), so a string compare would report
  a fully current install as outdated. See `tests/test_yt_dlp_cli.py`.
- **One PyPI round trip per process** (`check_version` is `lru_cache`d), with a short
  timeout — `run.py` calls it via three entry points but only pays once.

The fix when it fires:

```bash
uv lock --upgrade-package yt-dlp --upgrade-package yt-dlp-ejs && uv sync
```

Both packages, always together. `yt-dlp-ejs` is the JS challenge solver, and each yt-dlp
release accepts exactly one version of it. On 2026-12-21 yt-dlp had been upgraded alone
(2026.12.12 with `yt-dlp-ejs` 0.8.0, where 0.9.0 was required): the challenge failed and
every YouTube download was refused with "Sign in to confirm you're not a bot", which
reads like an IP block rather than a stale package.

Note that the version floor in `pyproject.toml` is bumped along with the lock when a
version is found broken, so a later re-lock can't silently slide back onto it.

---

## 5. Stage 3 — Store (`s03_store.py`)

**"Needs store"** = has a `lesson_downloads` row and no `audio_files` row yet — the
same completion signal stage 2 writes, read the other way round.

For each pending lesson:

1. Build `storage_key = {series_slug}/{external_id}.{format}` (format taken from
   the staged file's extension) and move the file from staging into its
   final local-cache position, `{cache_root}/{storage_key}` (`database-schema.md`
   §4.2) — skipped if a file is already sitting at that path (see "Interruption
   safety" below).
2. `ffprobe` the now-in-place file for `duration_s`; `sha256` it for `content_hash`
   (computed on the **extracted, audio-only** file, not the raw platform download —
   the same lesson reposted in a different container/codec should still hash
   differently unless it's genuinely the same bytes).
3. Upload to S3 (`storage.py:upload_to_bucket`), attaching `content_hash` and
   `duration_s` as custom object metadata — this is what makes stage 2's bucket
   recovery (§4.1) possible without re-downloading.
4. Insert the `audio_files` row.
5. Delete the `lesson_downloads` row — its job is done, and the file it pointed at
   is now duplicated at the proper cache path, so there's no reason to keep either
   the staging copy or the row around.

**One lesson failing never stops the run.** A file ffprobe can't read (`UnreadableAudio`,
carrying ffprobe's own message) is treated as a bad *download*: its file is deleted,
from staging or from the cache path if step 1 already moved it, along with its
`lesson_downloads` row, so stage 2 fetches it again next run. Any other failure, such as
an upload error, is logged and keeps the row, so the next run retries the store. The
summary lists both kinds by `external_id`.

**Interruption safety.** Step 1's move happens before the `audio_files` row is
committed (step 4) — a run interrupted in that window (Ctrl+C, a crash) leaves the
file already relocated to its cache path while the database still shows the lesson as
pending (`lesson_downloads` row present, no `audio_files` row), pointing at a staging
path that no longer has anything at it. Without a check, a retry would crash trying to
move a file that isn't there anymore. `store_lesson_audio()` checks whether the cache
path already exists before attempting the move; if it does, the move is skipped and
the retry just continues from step 2 on the file already in place — the same "safe to
retry no matter where the last run stopped" property stage 2 has for its own
`lesson_downloads` write (§4.2).

```bash
uv run python -m data_pipelines.pipelines.discover.s03_store               # every series
uv run python -m data_pipelines.pipelines.discover.s03_store <series-slug> # one series
```

---

## 6. Running all three together (`run.py`)

Chains stages 1 → 2 → 3 for every series in one process, meant to be invoked
periodically (e.g. a daily cron job):

```bash
uv run python -m data_pipelines.pipelines.discover.run
```

Because every stage is independently idempotent, a run that gets interrupted
partway — some downloads finished but weren't stored yet, say — is harmless. The
next run (whether that's `run.py` again or the individual stages run by hand) just
picks up exactly where the last one left off.

---

## 7. Resetting a series for testing (`reset_series.py`)

Deletes every `Lesson` row for one series — and its dependent `audio_files` /
`lesson_downloads` / `lesson_duplicates` rows, none of which have an `ON DELETE
CASCADE` (see the alembic migrations), so children are deleted before the `lessons`
rows they reference. **Never touches the bucket.**

That last part is the point: with the database rows gone but the bucket untouched,
re-running stage 1 finds nothing and re-inserts every lesson as new, and stage 2 then
hits every one of them through the §4.1 bucket-recovery path instead of downloading —
this is the practical way to exercise `recover_from_bucket()` without waiting for (or
staging) an actual database reset.

```bash
uv run python -m data_pipelines.pipelines.discover.reset_series <series-slug>       # asks for confirmation
uv run python -m data_pipelines.pipelines.discover.reset_series <series-slug> --yes # skips it
```

Unlike the three stages above, the series slug is required rather than optional —
this command is destructive, so an unqualified run must not be able to wipe every
series' lessons at once.

---

## 8. Surveying a new source (`prediscover.py`)

```bash
uv run python -m data_pipelines.pipelines.discover.prediscover <source-slug>
```

Reads a source, writes `documents/pipelines/sources/<source>.proposal.yaml`, and touches
nothing else — not the database, not the catalogue. **Run rarely**: when a source is
added or revisited, never as part of `run.py`. It lists every playlist on the channel,
which for ישיבת הר עציון is 561 yt-dlp invocations.

Which of מכון מאיר's 170 playlists are worth having is a judgement call; enumerating
them, counting them and guessing at the speaker is mechanical, and that split is the
whole argument for the step (`adding-series-plan.md` §3). What it always reports:

- videos in **no** playlist — 48.7% of מכון מאיר
- playlists whose title yields no speaker
- playlists below a size floor (5 items)
- **census names that contain another census name** — `אבוטבול` contains `בוטבול`,
  `לוינשטיין` contains `לוי`, and each pair is two different rabbis
- **slug collisions** — א and ע carry no consonant, so `אהרן בוטבול` and
  `אהרן אבוטבול` transliterate identically. The second gets a suffix and a marker;
  seeding them under one slug would merge two men without an error.

The output is **a draft of a delta file, not a replacement for the catalogue.** You read
it, delete the 80% you don't want, fix every transliteration — all of them are guesses
from a letter-for-letter table — and seed what's left into
`src/data_pipelines/seed_data/additions/`. A re-run rewrites the proposal and can never
clobber your edits, because they live somewhere else.

---

## 9. Where things live

| What                         | Where                                                           | Notes                                                                                                                                                                                                   |
| ---------------------------- | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Download staging (pre-store) | `{local_cache_dir}/staging/{series_slug}/{external_id}.{ext}` | Pipeline-internal working space, not the schema's official cache. Tracked in`lesson_downloads`, not by filesystem presence.                                                                           |
| Local cache (post-store)     | `{local_cache_dir}/{storage_key}`                             | `database-schema.md` §4.2. No DB existence flag — checked directly on disk. Emptied with `uv run python -m data_pipelines.clean_cache`, which deletes only what is in the bucket; a later transcription-stage read just re-pulls from the bucket. |
| Bucket                       | `s3://{bucket}/{storage_key}`                                 | Same`storage_key` as the local cache, different root. Carries `content-hash`/`duration-s` as object metadata (§4.1, §5).                                                                        |
| קול חי (emess.co.il) archives | `adapters/emess.py`; one `sources` row per program, `external_id` = program id | Listing endpoint, termination rule, overwritten URLs and the legacy-host rewrite: `documents/plans/emess-radio-plan.md` §4. |
| `local_cache_dir` config   | `config.toml` → `Settings.local_cache_dir`                 | Defaults to`data/audio-cache`, resolved relative to the repo root if given as a relative path.                                                                                                        |

---

## 10. Related documents

- `documents/design.md` — overall pipeline shape (§2.1) and the deterministic/
  experimental split this pipeline sits inside.
- `documents/database-schema.md` — the tables this pipeline reads and writes:
  `lessons` (§3.3), `lesson_downloads` (§3.4a), `audio_files` (§3.4), and the
  storage-key convention (§4.2).
- `documents/plans/adapters-plan.md` — the adapter interface (`discover()` /
  `download()`) stage 1 and 2 call into.
- `documents/plans/adding-series-plan.md` — the `title_match` kind, the `prediscover`
  step, and the four kolel channels they were built for.
- `documents/pipelines/kolel-channels.md` — the survey every count above comes from,
  and §3.2's name traps, which are the unit tests in `tests/test_title_parsing.py`.
