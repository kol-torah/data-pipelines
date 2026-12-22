# Plan: preprocessing for phase one (שו"ת)

**Status:** Proposed, for review. Nothing here is implemented. Product decisions taken
on 2026-11-28 are recorded in §3. Questions still open for product are in `../chatgpt/phase1-qa/open-questions.md`.
**Written:** 2026-11-22. **Updated:** 2026-11-28 (decisions, Figma version 11 review);
2026-11-30 (follow-up decisions D11–D16, Figma page 12 review, §9.2 and §9.6);
2026-12-21 (D17: topics may reach three levels).
**Scope:** everything between "audio is stored" and "a reviewed question is available to
the public site", for the Q&A programs only.
**Product input:** `../documentation/product-management/` (mainly `phase-1-scope.md` and
`content-processing-handoff.md`) and `../documentation/design/public-site/`.
**Relation to other plans:** replaces parts of `audio-pipeline-plan.md` for this phase
(§5.6 lists which). Builds on `../design.md` and
`../pipelines/transcription-window-loss.md`.

The product documents deliberately leave the extraction unit, data contract and quality
gate open. This plan proposes an answer to each. Those answers are engineering proposals
until accepted. §3 lists the ones that are product decisions.

---

## 1. Summary

The site needs one thing from preprocessing: **a question, worded faithfully, that opens
the original recording at the right second.**

```
 stored audio
   │
   ├─ 4  eligibility   is this the right recording, rabbi and kind of content?
   ├─ 5  diarize       speech regions, speaker turns, voice embeddings
   ├─ 6  transcribe    independent windows cut at pauses, plus integrity checks
   ├─ 7  segment       LLM: where are the questions?  (segment ids, never times)
   ├─ 8  formulate     LLM: question wording, topics, flags
   ├─ 9  verify        start time against the audio, wording against the evidence
   ├─ 10 review        a person listens, fixes, approves
   └─ 11 publish       stable id, read-only views for the site
```

What matters most:

1. **The current transcription method can't be used for this product.** 31 of 149
   checked timestamps were at least 8 s off, and some transcripts are about 28 s off for
   long stretches. Windows cut at diarization pauses fixed this on the three lessons
   tested (§2.2). This is the first thing to build.
2. **Pilot on 30 episodes before spending about 107 GPU-hours** on the archive.
3. **Review capacity, not computation, limits the launch size.** Itay reviews, but not
   necessarily every question, so the automatic checks may have to gate publication. The
   bar is set once extraction results are measured (§3, D2).
4. **Four rabbis, not five.** Ariel's series is classes, not call-in Q&A, and is out of
   the launch (§3, D1).
5. **Some stored recordings are attached to the wrong broadcast.** They are held before
   they can become wrongly dated questions (§2.4).
6. **Topics block the launch.** The design has topic pages, a topic filter, a topic label
   on the question of the day and related questions by subtopic. The topics stage (§7.1)
   must finish before launch, not after it.

Next piece of work: milestone M1 (§12).

---

## 2. What the data says

Measured on 2026-11-22 from the database, the audio cache, the lab transcripts and a few
range requests to the sources. Database access was read-only.

### 2.1 Inventory

| Rabbi | Series slug | Episodes | Stored | Hours | Playback source |
| --- | --- | ---: | ---: | ---: | --- |
| בוטבול | `r-butbul-halichot-olam` | 277 | 277 | 438.6 | YouTube |
| בוטבול | `r-butbul-sichat-hulin` | 192 | 191 | 129.6 | YouTube |
| אליהו | `r-eliyaho-q-a` | 137 | 135 | 118.2 | MP3, harav.org |
| אריאל | `r-ariel-q-a` | 14 | 14 | 12.9 | MP3, Spreaker |
| אברהם יוסף | `r-avraham-yosef-shamor-vezachor` | 615 | 608 | 520.5 | MP3, קול חי |
| איידלס | `r-chaim-eideles-derech-chaim` | 575 | 571 | 481.3 | MP3, קול חי |
| **Total** | | **1,810** | **1,796** | **1,701** | |
| **In the launch (without Ariel, D1)** | | **1,796** | **1,782** | **1,688** | |

All stored files are in the local cache. No production transcript exists. The lab has
transcripts for nine of these episodes (three each from Ariel, Halichot Olam and
Eliyahu).

### 2.2 Timestamps

Method: at about every four minutes of those nine transcripts, transcribe a short clip
independently and find where the segment's words are really spoken. Every error of 8 s
or more was confirmed with a second clip at the claimed and at the corrected time. The
reference is itself ASR with interpolated word positions, so small errors are approximate.

| Current method (turbo, beam 5, long-form) | Result |
| --- | ---: |
| Checkpoints matched | 149 |
| Within 3 s | 89 (60%) |
| 8 s or more off | 31 (21%) |
| Lesson 13 | all 11 checkpoints 25–30 s off |
| Lesson 1886 | last 6 checkpoints 26–30 s off |

The end-of-transcript check in `transcription-window-loss.md` §3 catches lessons 13 and
1886. It does **not** catch the 11.8 s error in 1887, the 15.2 s error in 2191 or the
recurring 8–9 s errors, because those transcripts end at the right time.

Two alternatives were tried:

| Method | Tested on | Within 3 s | Speed |
| --- | --- | --- | --- |
| Current | 13, 1886, 2210 | 21 of 45 | ~26× realtime |
| Transformers `chunk_length_s=30`, batched | 13 (timed out on 1886) | 6 of 11, worst 71 s | ~18× |
| **Independent windows of up to 25 s, cut at diarization pauses, batched** | 13, 1886, 2210 | **43 of 43 matched** (2 unmatched) | **31–36×** |

The third method works because each window's position comes from the audio, so an error
cannot propagate. It used greedy decoding. Its text quality against beam 5 has **not**
been compared, and three lessons are not a validation. M1 does both.

### 2.3 What the programs contain

From the nine transcripts, plus excerpts of two episodes from each of the three programs
that had none:

- **An episode is not a list of questions.** It also has jingles, announcements, phone
  numbers, dedications, prayers, and long prepared talks (`לעומקם של דברים`,
  `דעת ותורה`, the opening of שמור וזכור).
- **A call is not a question.** Callers often ask two or three questions up front and get
  the answers one after another (2210 at 1:23 and 13:16).
- **Questions also arrive without a caller**, read out from email or the app.
- **Circumstances can arrive late**, when the rabbi asks or a presenter adds a follow-up.
  2210 returns to an earlier caller's question at 40:33.
- **Roles differ by program.** Butbul runs the show himself. Eliyahu has a presenter. The
  "host" in `lab/merge.py` is really "dominant speaker", which here is the rabbi.
- **Diarization is only a hint.** It produced up to 31 labels per episode and sometimes
  gives a caller's words to the rabbi (1886 at 94:43).
- **שיחת חולין is personal advice** (family, children, relationships). Its privacy risk
  is different from that of halachic questions, but it was broadcast publicly, which
  settles it (D4).
- **Ariel is different in kind.** The three transcripts are classes with students
  interjecting, and the titles of the series read as topics (`סוגיות בכולל הלכה`,
  `הלכות שבת – מוקצה (ג)`). Ariel is therefore out of the launch (D1).
- **ASR invents text.** The three Ariel transcripts open with one syllable repeated
  hundreds of times.

### 2.4 Catalogue problems that would reach the public

| Finding | Consequence | Action |
| --- | --- | --- |
| 4623 and 4626 have identical audio. The file is dated 22.12.23, which is 4626's date. | 4623 (01.12.23) has the wrong recording | Hold 4623 |
| 5230 and 5231 have identical audio. The file was written 12 s before 5230 was published. | 5231 (27.06.24) has the wrong recording. "Newest record wins" would choose wrongly here. | Hold 5231 |
| 4717/4719, 5292/5293 and 2087/2163 are also identical pairs | Correct owner unknown | Hold all six until someone listens |
| `media.kcm.fm/wp-uploads/X` and `www.emess.co.il/wp-content/uploads/X` are the same file | The reused-URL rule missed the first two pairs | Canonicalise when comparing URLs |
| 136 of Eliyahu's 137 episodes have `published_at` 2019-12-10, and none has `recorded_at` | It is an upload date, long after the broadcasts | Never display it. Eliyahu's questions show no date unless one is recovered. File names carry a program number and Hebrew year. |
| `recorded_at` is midnight Israel time in a `timestamptz` | A UTC date cast shows the previous day | Export a `date` computed in Asia/Jerusalem |
| 1778 and 1859 are clips of 2–4 minutes in Halichot Olam | Probably not broadcasts | Hold |
| 14 episodes have no stored audio | Nothing to process | Report them, don't block |
| 2210's stored duration is 5.4 s longer than its decoded audio | `duration_s` is not a safe timing reference | Record the decoded duration |

### 2.5 Can the player seek?

- **YouTube:** the three videos sampled allow embedding. That the stored audio and the
  video share a timeline still has to be checked in the pilot.
- **MP3:** all four hosts answered range requests with 206 on the files sampled. Nearly
  all files are constant bitrate, so seeking should be accurate. 13 קול חי files are
  variable bitrate and need a browser check.

A successful range request is not permission to embed (§3, D6).

---

## 3. Decisions

Decided by Itay on 2026-11-28. Questions still open are in `../chatgpt/phase1-qa/open-questions.md`.

| # | Question | Decision | Consequence for this plan |
| --- | --- | --- | --- |
| D1 | Is Ariel part of the Q&A launch? | **No.** | His series is left out of the `[qa]` list and the pilot. Lesson 13 stays only as a timing regression fixture. The scope and the design now show four. |
| D2 | What is the publication bar, and how large is the launch? | **Decided after seeing how extraction works.** Itay reviews personally, but probably not every question. | Some questions may be published without anyone listening, so the automatic checks (§8.1) must be able to gate publication. M2 and M3 measure what is needed to set the bar. |
| D3 | Who reviews and settles doubts about wording? | **Itay, for now.** | The review screen is built for one reviewer, but records who reviewed. |
| D4 | What personal material is publishable? | **What was broadcast.** The programs, שיחת חולין included, went out on public radio. Nothing personal that wasn't broadcast is added. | No privacy hold. The written question still leaves out names and phone numbers, as an editorial choice: they don't help anyone find a question (§7). |
| D5 | Can a question without a reliable start time be published? | **Not at launch.** | Timing verification (§8.1) gates publication. |
| D6 | May non-YouTube sources play in our page? | **Yes, if the MP3 can be played from the original site**, streamed from the source and never served from our storage. | M4 tests each host from a browser page on another origin (hotlink protection, range requests). A host that refuses gets a link to the source instead. |
| D7 | What are the topics? | **Extracted from the questions once there are enough of them**, then assigned. | Topics leave formulation and become a later stage (§7.1). |
| D8 | How does the site get the data? | **The ingestion pipeline publishes it.** The exact schema and relationships are decided later. | §9.3 is a proposal, not a decision. |
| D9 | May transcripts go to hosted LLMs? | **Yes.** Caller names were broadcast. Start with local LLMs. | M2 starts with a local model on the GB10, through LiteLLM, and compares hosted ones. |
| D10 | Which date is shown? | **The broadcast date.** | Never an upload or discovery date. Where the broadcast date is unknown, show none. |
| D11 | Are a question's circumstances shown? | **Yes.** Page 12 shows a paragraph under the headline on the question page. | `circumstances_he` is public text and gets the same review as the headline (§7). |
| D12 | Is review status public? | **No.** It is internal. Every page carries a general notice that errors may occur. | `site` views don't expose who approved a question or whether a person did. |
| D13 | Where do error reports go? | **The website's database, against a question.** Description is required, name and email are optional. The website's admin screen lists them. Itay reads them and decides what to do with the question in the pipeline. (2026-11-30) | The pipeline doesn't store or read reports. It needs a way to act on one: find the question by public id in the review screen, then fix, re-extract or withdraw it (§8.2). |
| D17 | How are topics structured? | **Two levels to start, three at most:** a main topic (שבת) and subtopics (מלאכות, נרות שבת). As questions accumulate, a subtopic that has grown large may be split into sub-subtopics. The limit of three is enforced by the code that builds the tree, not by the database. Designed once there are enough questions. Every topic gets an image, a placeholder until then. Descriptions are drafted by an LLM or written by Itay. (2026-11-30, revised 2026-12-21) | §7.1. `topics` is a tree with a description and an image. A question's primary topic is a leaf. |
| D18 | When does Saturday night's question appear? | **At the end of Shabbat**, not at midnight. (2026-11-30) | The site resolves the occasion by time, not by civil date (§9.6). |
| D14 | What does a shared link show? | **Question headline, rabbi and program, with one fixed branded image.** | No per-question image. Nothing new for the pipeline. |
| D15 | What are related questions? | **The same subtopic**, at launch. | Needs every published question to have a primary topic that is a leaf (§7.1): a subtopic, or a sub-subtopic once its subtopic has been split (D17). |
| D16 | How does the question of the day work? | **A few questions to start, growing over time, scheduled by the calendar:** a holiday question before the holiday, Shabbat before Shabbat, Havdalah or Rabbeinu Tam after Shabbat. No intro. Rabbi, then program and broadcast date if known. | The pool records an occasion per question (§9.6). |

On D2: at a guessed 10–30 questions per hour, the launch archive holds 17,000–50,000
questions. At 90 seconds of review each, that is 425–1,250 hours. The pilot replaces both
guesses with measurements.

---

## 4. Stage 4: eligibility

A deterministic pass that decides whether an episode may enter processing.

- **Selection:** series listed under `[qa]` in `config.toml`, with stored audio and no
  `lesson_unavailability` row. An explicit list, not `lesson_type = qa`, so a new Q&A
  series doesn't enter phase one by accident. Five series are listed: Ariel's is not
  (D1).
- **Automatic holds:** shared `content_hash`, shared canonical URL, unusually short
  duration.
- **Manual holds:** wrong recording, substitute rabbi, not Q&A, rights.

A hold is a row in `lesson_holds` (reason, note, who, when, resolved_at). It is separate
from `lesson_unavailability`, which means the source is gone, and from
`lesson_duplicates`, which means two valid postings of one lesson. An identical file
under two broadcast dates is neither.

Attribution today comes almost entirely from each rule's `default_speaker`. The pilot
checks it by listening. At scale, an episode whose dominant voice doesn't match that
rabbi's reference embedding is flagged for review.

## 5. Stages 5–6: audio

### 5.1 Order

Diarize first, then transcribe, in two passes with one model loaded at a time. The
transcription windows depend on the diarization.

### 5.2 Diarization

`ivrit-ai/pyannote-speaker-diarization-3.1`, as in the lab. Also persist:

- the decoded duration;
- `speaker_embeddings`, which the lab discards. Attribution checks need them, and
  regenerating them later costs about 58 GPU-hours.

### 5.3 Transcription

1. Decode once to 16 kHz mono. Every time in the system is milliseconds on this timeline.
2. Merge the turns into speech regions, pack them into windows of at most 25 s cut at
   pauses, and pad by 0.2 s. A longer region is split at its quietest point near the
   limit (the test used a hard cut).
3. Transcribe the windows independently, in batches. A segment's time is the window
   start plus the time within the window.
4. Store each segment with a stable index and its window index, and store the windows
   with the result.

Diarization can miss speech, and this method would then never transcribe it. So uncovered
stretches longer than 5 s get an energy check and are transcribed if they aren't silent.

### 5.4 Integrity checks

| Check | Failure | Response |
| --- | --- | --- |
| Times are monotonic and inside their window | broken decoding | retry the window |
| Repeated token or phrase within a window | hallucination | retry with another configuration, then mark unusable |
| Speech window with no text, or an implausible word rate | lost content | retry, then mark |
| Uncovered non-silent audio | diarization miss | transcribe it |
| Five clips per episode re-transcribed and matched | wrong times | fail the episode |

A bad window is marked in the result and never silently dropped. Segmentation sees the
gap, and a question touching one is flagged.

### 5.5 Configuration to settle in M1

On the pilot set, using the existing lab comparison view:

- `whisper-large-v3-turbo` greedy, the same at beam 5, and `whisper-large-v3`, all windowed;
- with and without an `initial_prompt` of rabbinic vocabulary;
- scored on hand-corrected excerpts, counting separately the errors that change meaning:
  negations, numbers, halachic terms, names of books.

The choice is written up as a decision document (`design.md` §8.5).

### 5.6 Changes to `audio-pipeline-plan.md`

| There | Here |
| --- | --- |
| Whole catalogue (then 2,182 lessons) | Phase-one Q&A only (1,796 stored) |
| Transcribe, then diarize | Diarize, then transcribe |
| Reuse the lab's long-form transcription | Windowed transcription, in the lab first and then the pipeline |
| `audio_stage_runs` | `stage_runs` for all stages, plus `llm_calls` |
| Shortest first | Pilot, then launch subset, then newest first per series |
| Merge out of scope | Speaker assignment computed on read, with the `start` rule |

Its other decisions stand: JSON artifacts, no segments table, non-destructive reruns,
the load/run split, the advisory lock and the failure policy.

## 6. Stage 7: segmentation

### 6.1 The unit

**A question is one halachic or personal matter put to the rabbi and answered in the
recording, together with the circumstances given for it.**

| Situation | Result |
| --- | --- |
| Several unrelated questions in one call | One question each |
| Follow-up that only clarifies or adds a condition | Same question |
| Follow-up that stands on its own | New question, linked to its parent |
| Questions asked together, answered in turn | One question each. Playback starts may be equal and ranges may overlap. |
| Written question read on air | A question, marked `read_out` |
| Rabbi returns to it later | An additional span on the same question |
| Prepared talk, announcement, rhetorical question | Not a question |
| Not answered, cut off, or referred to a private call | Recorded, not publishable |
| The same question in another episode | A separate question, never merged |

### 6.2 Input and output

Input is the whole episode as numbered lines with time, anonymous speaker label and
text, plus a short profile per series (its recurring sections and who speaks). Use a
whole episode per call, because cross-references and deferred answers break chunking.

```python
class SegmentSpan(BaseModel):
    first: int  # transcript segment index, inclusive
    last: int


class QuestionOrigin(StrEnum):
    CALLER = "caller"
    READ_OUT = "read_out"
    AUDIENCE = "audience"


class AnswerState(StrEnum):
    ANSWERED = "answered"
    UNANSWERED = "unanswered"
    REFERRED = "referred"


class SegmentedQuestion(BaseModel):
    question_spans: list[SegmentSpan]
    circumstance_spans: list[SegmentSpan]  # clarifications, wherever they occur
    answer_spans: list[SegmentSpan]
    origin: QuestionOrigin
    answer_state: AnswerState
    parent: int | None  # index of the question this follows up


class EpisodeSegmentation(BaseModel):
    questions: list[SegmentedQuestion]
    non_question_spans: list[SegmentSpan]
```

**The model returns indices. Code derives every time.** Validation rejects indices out of
range and inverted spans, and reports long stretches assigned to nothing, which is how
missed questions become visible.

### 6.3 Playback range

- `play_start_ms`: the start of the question, or of the call's set of questions when they
  were asked together, less about 1 s.
- `answer_start_ms`: stored, not displayed in phase one.
- `end_ms`: the end of the last contiguous answer span. It is a hint, and the player
  doesn't stop there, so a late qualification by the rabbi is not cut off.

### 6.4 Effort levels

Decided by Itay on 2026-12-22. The LLM stages use the loop built for transcription
(`m1-transcripts-plan.md` §5.6): the model step stores its raw output, a step without a
model checks it, and what isn't good enough is asked for again at the next level, for
those questions or stretches of text only. The levels are an ordered list in
`config.toml`: a local model first, then hosted ones from the cheapest up, starting with
gpt-6-luna. Requests go in `effort_requests`.

Open, for M2: what tells a good result from a bad one here (transcription has mechanical
checks, segmentation needs its own), and a spending limit on hosted levels, which local
ones don't need.

A question stores its audio start and end beside its segment indices, and the transcript
it came from, because rebuilding a transcript can renumber segments.

## 7. Stage 8: formulation

A separate call from segmentation, so that wording can be rerun without moving
boundaries, and so that **the writer does not see the answer**. Its input is the question
and circumstance spans only.

```python
class QuestionFlag(StrEnum):
    TIME_BOUND = "time_bound"  # this year's calendar, emergency regulations
    UNCLEAR = "unclear"
    NEEDS_CONTEXT = "needs_context"


class FormulatedQuestion(BaseModel):
    question_he: str  # the headline on every screen, the share card and search results
    circumstances_he: str | None  # paragraph under the headline on the question page
    evidence: list[SegmentSpan]
    search_terms: list[str]  # not displayed
    flags: list[QuestionFlag]
```

Page 12 shows `circumstances_he` as a paragraph on the question page (D11), written about
the askers in the third person: "השואלים מגיעים להתארח לליל שבת בלבד…". Every other
screen shows only the headline. So:

- the headline must stand alone, because cards, search results, the question of the day
  and the share card show nothing else;
- a condition that changes the ruling goes in the headline when it fits, and otherwise in
  the paragraph, never nowhere;
- the paragraph is optional and short. It holds circumstances, not the answer.

Wording rules:

- Keep every condition that could change the ruling: community, who, when, whether it
  already happened, need or illness.
- Add nothing, and don't hint at the ruling.
- Don't repair a doubtful ASR word by guessing. Flag `unclear`.
- Leave out names, small localities, phone numbers and dedications. This is editorial,
  not privacy (D4): they were broadcast, but they don't help anyone find a question.
- Write plain Hebrew that stands alone out of context.

Search terms come from the question only. Deriving them from the answer would publish
the answer through search.

### 7.1 Topics (separate stage, before launch)

Topics are not assigned during formulation (D7). They are still launch scope: page 12 has
a topics library, topic and subtopic pages, a topic filter in search, a topic label on the
question of the day, and related questions by subtopic (D15). Once the list of approved
questions is large enough:

The hierarchy starts with two levels (D17): a main topic, such as שבת, and its
subtopics, such as מלאכות or נרות שבת. It may later reach three, and never more (see
"Splitting a subtopic" below). It is designed once there are enough questions:

1. An LLM proposes the main topics and their subtopics from the question wordings only.
   The design already names three main topics with their own icons and images:
   שבת ומועדים, ברכות, תפילה. They are seeds in the prompt, not a closed list.
2. Itay edits and approves the list. Each topic and subtopic has a short description (the
   "תיאור העמוד" on its page), drafted by an LLM or written by Itay, and approved with the
   list.
3. Every topic has an image. Until one exists, the site shows a placeholder. Images are
   design assets, referenced from `topics` by key.
4. Each question gets one **primary topic**, always a leaf of the tree: a subtopic, or a
   sub-subtopic where its subtopic has been split. It gives the question page its path
   and its related questions. A question may optionally have further leaf topics.
   Assignments are reviewed like wording.

**No topic exists until a person has approved it.** The LLM only drafts proposals, for
the first list, for later additions and for splits alike. It never adds, renames, merges
or splits a topic in the tree by itself, and assignment can only choose among approved
topics. A question that fits none is flagged for review rather than given a new topic.

The topic list grows as questions are added. Renaming or merging topics never changes a
question's public id.

**Splitting a subtopic (D17).** At launch every leaf is a subtopic. When a subtopic has
accumulated too many questions to browse, or for "related questions" to mean much, it is
split into sub-subtopics:

1. An LLM proposes the sub-subtopics from that subtopic's question wordings. Itay edits
   and approves them, with descriptions, as for the original list.
2. Every question whose primary topic was the subtopic is reassigned to one of the new
   leaves, and the assignments are reviewed. A split is complete only when the subtopic
   has no questions of its own left, so that primary topics are always leaves.
3. The size that triggers a split is a setting, chosen when real counts exist. The split
   itself is always a person's decision, never automatic.

The depth limit of three lives in the code that builds and edits the tree
(`processing/topics.py` and the review screen), which refuses to add a child to a
sub-subtopic. The `topics` table is a plain parent-child tree with no depth constraint,
so raising the limit later needs no migration.

The design (page 12) has main-topic and subtopic pages and a two-part topic path. A split
subtopic needs a three-part path on the question page and somewhere to list its
sub-subtopics. The section headings on the subtopic page ("כותרת מדור") are the natural
place: a split subtopic shows its questions under one heading per sub-subtopic. Whether a
sub-subtopic also gets a page of its own is a design question, open until the first
split is near. Section headings on main-topic pages stay presentation, decided with the
site.

## 8. Stages 9–10: verification and review

### 8.1 Automatic verification

Wording, timing and attribution get separate results, with no combined confidence score.

- **Timing:** cut the question's own audio out of the lesson file, from `play_start_ms`
  to the end of the question spans, transcribe that clip alone and compare it with the
  transcript text of the same spans (Itay, 2026-12-21). The texts should nearly agree. If
  they don't, the clip is aligned against the transcript around it to measure the offset:
  a clean match some seconds away is a timing error of that size, and no match anywhere
  is a transcription problem. The same test, on 12 s clips, separated right from wrong
  times in §2.2. The whole question is used rather than its first seconds because calls
  open with the same greetings, and a short clip of one can match the wrong call. There
  is no cap on length: a question can take two or three minutes of back and forth
  between the caller and the rabbi before it is understood, and the pilot measures how
  long questions really are. GPU time on the GB10 is not a constraint here. A clip longer
  than one transcription window is windowed like a lesson (§5.3), starting from the
  question's own boundary rather than reusing the lesson's windows, so the two
  transcriptions are not the same computation twice. This checks the transcript's times against the stored audio. It
  does not check that the source's player shares that timeline (§2.5, M4), nor that
  segmentation chose the right place to start.
- **Wording:** a second LLM call compares the text with its evidence for dropped or added
  conditions and reversed negation.
- **Attribution:** no hold on the episode, and the voice matches.

These order and annotate the review queue. Because not every question will be reviewed
(D2), they may also decide whether an unreviewed question is published. Whether they do,
and with what thresholds, is set from the error rates measured in M2 and M3. A question
without a verified start time is never published (D5).

### 8.2 Review screen

A new screen in the existing admin app, not a new tool:

- queue filtered by series, topic, flag and failed check;
- audio opened at the proposed start, with the transcript evidence beside it;
- edit wording, topics and start ("use current position");
- approve, reject with a reason, hold, split, merge, or add a missed question;
- a whole-episode view of found questions over the transcript, to judge recall;
- mark for the question-of-the-day pool, with an occasion (§9.6);
- open a published question by its public id, to act on an error report (D13). Reports
  stay in the website. From here Itay can edit the question (a new version), re-run
  extraction or formulation for its episode, or withdraw it.

Approval means three things were checked: **wording against audio, start against audio,
and rabbi/program/date**. Record who, when and how long it took.

## 9. Stage 11: publication and the site contract

### 9.1 Identity

- A candidate is a machine proposal and is disposable.
- A question is created on first approval, with a random public id that never changes.
  Approval is by a person, or by the automatic checks if D2 allows that. The question
  records which.
- An edit adds a version and keeps the id.
- Re-extraction creates candidates and may suggest a match to an existing question by
  span overlap. It never changes a published question by itself.
- A withdrawn question keeps its id so the site can return 410.

### 9.2 What each screen needs

Checked against Figma version 11 (the eight screens of page 118-2) on 2026-11-22, and
against page 12 (156-140: completion screens, public states, the three source kinds,
error-report admin and share) on 2026-11-30.

| Screen | Element | Provided by |
| --- | --- | --- |
| All | question headline, rabbi, program | approved version, catalogue |
| All | "errors may occur" notice, report link | static. No per-question review status (D12). |
| Home | question of the day: topic label, headline, rabbi, then program and broadcast date if known | `daily_question_pool` and its schedule (§9.6), primary topic. Hidden when nothing is scheduled. |
| Home | topics, four rabbis, "how it works" | `topics`, catalogue limited to those with published questions; the text is editorial |
| Search | text search | headline, circumstances, search terms |
| Search | optional rabbi and topic filters | structured columns. A topic includes everything beneath it. |
| Search, rabbi, topic, subtopic | question cards | headline, rabbi, program, broadcast date or none. Order is open, possibly a relevance score. |
| Search | no results, loading, load error | site only |
| Topics library | topics with their subtopics, description, image or icon | `topics`, limited to those with published questions; images and icons are design assets |
| Topic, subtopic | page title, description and image, questions under subtopic headings (sub-subtopic headings on a split subtopic's page) | `topics` (§7.1) |
| Rabbis list, rabbi | portrait, description, programs, questions | portraits and descriptions are editorial; catalogue plus published questions. Each of the other three rabbis has one program. |
| About | static | editorial |
| Question | topic path | primary topic and its ancestors: two parts, or three under a split subtopic (§7.1) |
| Question | headline and circumstances paragraph | approved version (D11) |
| Question | broadcast date, if known | broadcast date (D10) as a `date` in Asia/Jerusalem, otherwise null. The no-date state is designed. |
| Question | MP3 player: start of question, position, total length | source MP3 URL (D6), `play_start_ms`, decoded duration |
| Question | YouTube player (304×209 on mobile, above YouTube's 200×200 minimum) | video id, `play_start_ms` |
| Question | link to source: "available at the source", "the question starts at 12:18" | source page URL, `play_start_ms`. Used when the host can't be streamed from our page (M4). |
| Question | share, share card | public id, headline, rabbi, program (D14) |
| Question | related questions ("עוד שאלות בנושא · <subtopic>") | same primary topic (D15), which is the leaf |
| Withdrawn question | "removed" state | `withdrawn_questions`, and questions whose lesson became unavailable or held (410) |
| Report: choose a question | search questions by headline | the same search |
| Report form and confirmation | question, description (required), name and email (optional) | the website's own database (D13); the pipeline provides the public id |
| Admin: reports list and detail | question headline, link, description, contact, received time | the website, reading reports and the published question |

Biographies, portraits, rabbi descriptions, topic images and icons, and the about page are
editorial assets and not produced here.

### 9.3 Interface (proposal)

D8 settles only that the pipeline publishes the data. One way to do it, to be agreed with
the site: views in a `site` schema (`questions`, `topics`, `rabbis`, `programs`,
`daily_question_pool`, `withdrawn_questions`), read by Django through a role that can
read nothing else.

- The views exclude held and unavailable lessons, so G10 of the web architecture doesn't
  depend on each query remembering it.
- They expose no transcript, answer span, caller detail, raw LLM output, internal id or
  review status (D12).
- `scripts/dump-db.sh` dumps only `public` today and must add `site`.

Error reports (D13), the one thing the public writes, live in the website's database,
with its admin screen. The pipeline's only obligations are a stable public id and a
version id in the `questions` view, so a report can record the version that was on
screen: the question may be edited before anyone reads the report.

### 9.4 Search

Publish a normalised text column (niqqud, geresh and gershayim variants, punctuation)
with trigram and full-text indexes. Postgres has no Hebrew stemmer, so during M4 test
about 50 real-language queries on approved questions. Add question-only embeddings in
`pgvector` if lexical search falls short. Don't choose an embedding model before that.

### 9.5 Keeping it true

A source can disappear or change after approval. Before launch, build the availability
pass from `emess-radio-plan.md` §6.1 for lessons with published questions only: a YouTube
availability check, and for MP3 a size comparison with the stored file.

### 9.6 Question of the day

D16 asks for calendar scheduling. The pipeline provides the pool; the site picks.

- Each pool entry has an occasion: `any`, `erev_shabbat`, `motzaei_shabbat`, or a
  holiday key (`erev_pesach`, `chanukah`, …) from a fixed list. Itay sets it when
  marking a question for the pool (§8.2). Only published questions qualify, and the
  `site` view drops one whose question is withdrawn or whose lesson is unavailable.
- The site resolves the day with a Hebrew calendar library for Israel (not diaspora): an
  approaching holiday first, then Friday as Shabbat, then any. Within an occasion it
  rotates through the pool so the same question doesn't return within a set gap.
- **The day changes at the end of Shabbat, not at midnight (D18).** The site resolves the
  occasion by the current time, so Saturday night shows a Motzaei Shabbat question. The
  same applies to the end of a holiday.
- "A few questions to start" means some occasions will have none. The fallback is `any`,
  and the block is hidden only if the pool is empty.

## 10. Data model

All new tables are in `public`, added with the milestone that first needs them.

| Table | Contents | M |
| --- | --- | --- |
| `lesson_holds` | lesson, reason, note, created and resolved | 1 |
| `stage_runs` | lesson, stage, status, config, git SHA and dirty flag, timing, error | 1 |
| `diarizations` | lesson, run, audio hash, typed JSON result, `is_active` | 1 |
| `transcripts` | lesson, run, diarization, audio hash, typed JSON result, `is_active` | 1 |
| `llm_calls` | run, provider, model, prompt version, structured-output mode, normalised usage, raw payload, frozen cost | 2 |
| `extractions` | lesson, transcript, run, typed segmentation JSON, `is_active` | 2 |
| `question_candidates` | extraction, spans, derived times, formulation, checks, review state | 2 |
| `questions` | public id, lesson, current version, published and withdrawn times | 3 |
| `question_versions` | question, origin candidate, text, times, reviewer or "automatic checks", timestamp | 3 |
| `daily_question_pool` | question, occasion (§9.6), approved_by | 3 |
| `topics` | slug, Hebrew name, description, parent, order, image key | 5 |
| `question_version_topics` | version, topic, is_primary | 5 |

Rules:

- Artifacts are never overwritten. A rerun inserts and moves `is_active`.
- "Needs work" is derived from row presence and input ids, as in discover, with no status
  column on `lessons`.
- `reset_series.py` and the admin lesson delete must **refuse** when a lesson has
  questions. Today they delete children, which would destroy public links.

## 11. Code layout

```
src/data_pipelines/
  processing/              # pure: no DB, no web framework. Used by lab and pipelines.
    windows.py             # turns → windows
    transcript_checks.py
    segmentation.py
    formulation.py
    timing.py              # spans → times, clip verification
    topics.py              # later: topic list proposal and assignment (§7.1)
  llm/client.py            # the only LiteLLM caller, local or hosted; records usage
  pipelines/
    audio/                 # s04_eligibility, s05_diarize, s06_transcribe, run
    questions/             # s07_segment, s08_formulate, s09_verify, run
    publish/               # approve, withdraw, availability
  admin_lab_api/routers/review.py
frontend/src/pages/        # review queue, episode view
prompts/qa/                # versioned prompt files and per-series profiles
evaluation/qa/             # pilot manifest, gold annotations, query set
```

- Each stage is idempotent, resumable and runnable by lesson, series or pilot manifest,
  with a `run.py` per pipeline, as in discover.
- Models, window sizes, thresholds and the series list go in `config.toml` as typed
  `Settings`. Keys go in `.env`.
- Stage inputs and outputs are Pydantic models.
- Segmentation and formulation are lab job types first, calling the same `processing/`
  functions.
- LiteLLM is not yet a dependency. Verify usage mapping per provider against a recorded
  response before trusting costs (`design.md` §4.1).

## 12. Milestones

### M1: trustworthy transcripts (next)

Detailed in `m1-transcripts-plan.md`, which also moves M5's audio passes to the end of
M1.

1. Commit the pilot manifest of **30 episodes**: six from each of the five launch series
   (the two קול חי programs, Halichot Olam, Sichat Hulin and Eliyahu). Spread them over
   years, audio quality and length. Include 1886 and 2210. Ariel's lesson 13 is kept as
   a timing regression fixture, not as a pilot episode (D1).
2. Split load from run in the lab jobs, add windowed transcription and compare
   configurations (§5.5).
3. Migration, eligibility with the known holds, both audio passes, integrity checks.
4. Run the pilot and listen at 10 points in each episode.

**Exit:** at least 98% of 300 points within 3 s, none over 8 s, no undetected loop or
hole, configuration decision written.

### M2: find the questions

1. Annotate 15 pilot episodes by hand. Tune on 10 and keep 5 untouched for the final
   score.
2. Add the LLM client and the segmentation lab job. Start with a local model on the GB10
   and compare at least one hosted model (D9).
3. Measure recall, false questions, wrong splits and merges, start error, and cost and
   time per audio hour.

**Exit:** on the held-out five, at least 90% recall and 90% precision, and 95% of starts
within 5 s. These targets are proposals.

### M3: word, review, approve

1. Build formulation, verification, the review screen and the question tables.
2. Review the whole pilot and measure minutes per question, edit rate, and how often
   each automatic check missed an error the review found.

**Exit:** no approved question with a lost condition in a second reading of 50, and the
review cost and check error rates measured, so the publication bar (D2) can be set.

### M4: hand over to the site

1. Build the `site` views, role and backup change, and run the search test.
2. Play pilot questions from every source kind in desktop and mobile browsers, with MP3s
   streamed from their original hosts on a page of another origin (D6). Record per host
   whether it plays or falls back to a link.
3. Build the availability pass.
4. Open a published question by public id in the review screen, to act on error
   reports from the website (D13).
5. The question-of-the-day pool and its occasions (§9.6), filled from pilot questions.

**Exit:** every screen in §9.2 can be filled from the published data alone, with topics
from a provisional list until M5. The site can be built against pilot data from here.

### M5: scale

1. Audio passes over the eligible archive: about 58 h diarization and 49 h transcription,
   **about 4.5 GPU-days** before retries.
2. Extraction on the launch subset first. Set a budget from M2's measured cost. One pass
   over the whole archive is about 61 million transcript characters of input.
3. Review to the launch size, then continue by priority.
4. Once enough questions exist, and **before launch**, the topics stage (§7.1): propose
   the list with descriptions, approve it, assign a primary topic (a leaf) to every published
   question and review.
5. Grow the question-of-the-day pool so that Shabbat and the coming holidays are covered.
6. Incremental runs after each discover run. New episodes enter the review queue and are
   never published automatically.

## 13. Tests

- **Unit:** window packing (long regions, overlaps, gaps), spans to times, every integrity
  check, URL canonicalisation, Israel-date export.
- **Regression fixtures:** the shifts in 13 and 1886, a repetition loop, two questions
  answered in turn, a deferred return.
- **Database:** reruns are idempotent, re-extraction can't alter a published question,
  held and unavailable lessons never appear in `site`, deletion is refused.
- **LLM:** recorded responses per provider for schema and usage, with no live calls in
  the test suite.
- **Quality:** the gold set, rerun on every prompt or model change.

## 14. Risks

| Risk | Mitigation |
| --- | --- |
| Windowing loses context and hurts wording | Quality comparison before the backfill |
| A fluent question reverses what was asked because ASR dropped a "לא" | Evidence check, plus a reviewer who listens |
| Missed questions are invisible to a reviewer of candidates | Gold-set recall, whole-episode view |
| More wrong recordings without an identical twin | Check the spoken date or parasha against the title, sample by era |
| YouTube and audio timelines differ | Measure in the pilot before bulk review |
| Itay can't review every question (D2) | Checks order the queue. Unreviewed questions are published only above a bar set from measured error rates. |
| An MP3 host blocks playback from our page (D6) | Test each host in M4. Fall back to a link to the source. |

## 15. Later phases

Only what is worth protecting now:

| Later | What phase one leaves in place | Not doing now |
| --- | --- | --- |
| Weekly lessons | Audio stages are not Q&A-specific | Running or designing their extraction |
| Answer classification or summaries | Answer spans and immutable transcripts | Any generation from answers |
| Agentic and semantic search | Stable ids, time spans, pgvector available | Agent, chunking |
| Citations | Timestamped segments | Extraction, Sefaria |
| Similar questions across rabbis | Questions are never merged | Clustering |

## 16. Documentation to update as this lands

- `../design.md`: stage table, §3 engine and method, §7.2 schema, and the §9 decisions on
  segmentation and the site database.
- `../database-schema.md`: new tables.
- New `../pipelines/audio.md` and `../pipelines/questions.md`.
- `../pipelines/transcription-window-loss.md`: the end check is insufficient (§2.2).
- `emess-radio-plan.md` findings: the two-host alias and the counterexample to "newest
  record wins".
- In the documentation repo the Figma version and the four rabbis were fixed on
  2026-11-30. Remaining small inconsistencies are listed in
  `../chatgpt/phase1-qa/open-questions.md` §5.
