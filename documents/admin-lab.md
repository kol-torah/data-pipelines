# Kol Torah — Admin app

**Code:** `frontend/` (React) and `src/data_pipelines/admin_lab_api/` (FastAPI)
**Last updated:** 2026-12-25

An internal tool for one operator, run locally, with no login. It manages the catalogue
and shows what the pipelines did. It replaced a Streamlit app, and until 2026-12-25 it also
held an experimentation lab (jobs on single lessons, comparing transcription models);
that was removed once the models were chosen. Its plans are in `plans/implemented/`.

## Running

```
uv run uvicorn data_pipelines.admin_lab_api.main:app --port 8000
cd frontend && pnpm dev --host      # port 5173, proxies /api to 8000
```

`allowedHosts` in `frontend/vite.config.ts` names the machines it can be opened from. After
a change to the API, regenerate the types the frontend uses, with the API running:
`pnpm gen:api`.

## Pages

| Path | What |
| --- | --- |
| `/` | the latest audio run and its progress; open a lesson by number |
| `/speakers`, `/series`, `/series/{id}` | the catalogue: speakers and their other spellings, series, a series' lessons, deleting a series' lessons to discover them again |
| `/pipeline/lessons/{id}` | what the audio pipeline stored for a lesson, against its audio (`pipelines/audio.md`) |
| `/pipeline/split/{id}` | how models divided a lesson into questions, for checking (`plans/qa-splitting-test-plan.md`) |

## How it is built

- **It never runs a pipeline.** It reads what they stored. A run's progress is read from
  `data/run-state/audio.json` and the run's advisory lock.
- **FastAPI over the pipeline's own SQLAlchemy models**, with Pydantic requests and
  responses. The main site's Django would bring a second ORM over the same tables.
- **Types come from the API's OpenAPI schema** (`src/api/schema.d.ts`), never written by
  hand in TypeScript.
- **TanStack Query** holds server data; there is no other state library. `PlaybackContext`
  holds the one shared playback position: the player, the text and the division strips all
  read and move it.
- **Long lists are virtualized** (`TimedList`): a lesson has over a thousand lines. The
  list follows playback until the operator scrolls it.
- **Look**: the `kt-*` styles from `../documentation/design/ui`, copied into
  `src/styles/kt/`, with this app's own in `admin.css`. Hebrew, right to left.
- **Audio** (`routers/audio.py`) is served from the local cache with range requests. A page
  offers to fetch a file that isn't there. An mp3 is first turned into a wav, kept in
  `playback/` in the cache, because browsers guess where a time is in an mp3 and were up to
  14 s off (lesson 4271). `uv run python -m data_pipelines.clean_cache` empties the cache.
