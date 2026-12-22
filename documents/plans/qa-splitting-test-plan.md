# Plan: test splitting lessons into questions

**Status:** Read and accepted by Itay on 2026-12-22. **On hold** until the transcription
model or pair is chosen, which may change §2. No code before then.
**Written:** 2026-12-22.
**Scope:** a test that picks the model and the input for stage 7 (segmentation) of
`qa-preprocessing-plan.md`. It is not the stage itself. No database tables, no pipeline
code: the code base is cleaned up first (`m1-transcripts-plan.md` §9, row 12).

## 1. What the test answers

1. Which model finds the questions, and is a local one enough?
2. What should the model read: the combined transcript with both originals, or less?
3. Do 15-minute windows work as well as a whole lesson?
4. When two models split a lesson differently, is that where the mistakes are? If so,
   disagreement is the signal for trying a stronger model, which `qa-preprocessing-plan.md`
   §6.4 leaves open.

## 2. What the model reads

Two transcripts of each lesson. Four models are being run on the pilot: ivrit.ai's turbo and
large-v3, and the Daf Yomi version of each. Itay listens, and we pick two. Below they are
called the **main** one and the **second** one.

**If one model wins clearly**, there is only its transcript. Then there is nothing to
combine and no form A or B to compare: the model reads that transcript's numbered lines, and
the draft instructions lose the sentences about two versions. The rest of the plan stays.

**The combined transcript** is built by code, without a model:

- the lines are the main transcript's. Where it has no text and the second does, the
  second's lines are added, so a question that one model skipped is still there;
- every line has a number, a time and a speaker label from the diarization.

The model answers with **line numbers of the combined transcript**, never times. Code turns
them into times.

Two forms are compared:

| Form | Contents |
| --- | --- |
| A (Itay's) | The combined transcript, then each of the two transcripts in full |
| B | The combined transcript only, with the second transcript's wording under a line where the two differ |

B holds the same information in fewer words. A may be easier for a model to follow.

The model also gets two or three sentences about the program: who speaks and which regular
corners it has. They are the same for every model.

**Windows:** 15 minutes, each starting 12 minutes after the one before, so neighbours share
3 minutes. An hour of audio is five windows. In form A a window is roughly 15,000 to 20,000
tokens (one transcript of 15 minutes measured 3,800 to 4,700), which every model here can
hold.

The model marks an item that seems to begin before the window or go on after it. Merging:

- an item cut by the edge of a window is taken from the neighbour that has it whole;
- an item cut in both is joined into one. Questions can take more than the 3 shared minutes;
- the same item found twice is kept once.

The best model is also run on whole lessons. `qa-preprocessing-plan.md` §6.2 chose whole
lessons because a rabbi sometimes returns to an earlier caller (2210 at 40:33), which
windows can't see. The test shows how much that costs.

## 3. What the model returns

A window usually holds several things: a few questions, part of a talk, an advert. So the
model returns **a list of items, as many as there are, of any mix of kinds**, in the order
they start. Each item has one kind, one or more line ranges, and a short Hebrew title, which
is only there to make results easy to read. An item can have several ranges, because a talk
or a call may be interrupted by an advert and then go on.

For example, one 15-minute window (invented):

| # | Kind | Lines | Title |
| --- | --- | --- | --- |
| 1 | `teaching` | 1–64, began before this window | דעת ותורה |
| 2 | `announcement` | 65–71 | טלפונים לשידור |
| 3 | `question` | question 72–80, answer 81–97 | חימום מרק בשבת |
| 4 | `question` | question 98–104, answer 105–118 and 127–131 | ברכה על פירות יבשים |
| 5 | `announcement` | 119–126 | פרסומת |
| 6 | `question` | question 132–149, answer 150–240, goes on after this window | אבלות בחול המועד |

The reply is strict JSON, checked by a Pydantic model.

| Kind | What it is |
| --- | --- |
| `question` | A question put to the rabbi, from a caller or read out, with its answer |
| `teaching` | A prepared talk: דעת ותורה, לעומקם של דברים, a word on the weekly portion |
| `announcement` | Adverts, sponsors, phone numbers, news, what's coming up |
| `irrelevant` | Jingles, music, greetings, technical talk |
| `other` | None of these. The model says in a few words what it is |

The list isn't final (Itay, 2026-12-22: there may be other kinds). `other` is how the test
finds them: steps 3 and 5 (§8) each end with a look at what landed there, and a kind that
keeps coming back gets a name.

A question also has:

- separate line ranges for the question, for circumstances added later and for the answer;
- whether it was answered, unanswered or referred elsewhere;
- whether it came from a caller, was read out, or was raised by the rabbi himself while
  answering. The last kind points to the question it came up in.

Lines that no item covers are reported by code. That is how a missed question shows up.

### Deciding hard cases

The first five follow `qa-preprocessing-plan.md` §6.1. The others are proposals, except
where a decision is noted.

| Case | Result |
| --- | --- |
| Several unrelated questions in one call | One item each |
| A follow-up that only clarifies or adds a condition | Same question |
| A follow-up that stands on its own | A new question |
| Questions asked together, answered in turn | One item each. Their line ranges may overlap |
| The rabbi returns to a question later | Another answer range on the same question |
| The rabbi raises a question himself and answers it, while answering a caller | Part of the caller's answer, which is never cut there. If it also stands on its own, it is listed **as well**, as a second question whose lines overlap the first (Itay, 2026-12-22) |
| The rabbi raises a question himself and answers it, inside a talk | `teaching` only (Itay, 2026-12-22) |
| The rabbi answers, then goes on to a general lesson | Part of the answer while it bears on the question, then `teaching` |
| A halachic reminder nobody asked for ("this week, remember to…") | `teaching` |
| A dedication, a prayer for someone's recovery | `irrelevant` |
| A caller who only thanks or tells a story | `other` |
| The presenter and the rabbi discuss a halacha | A question if the presenter really asks |

### Draft of the instructions

In English here for review. Step 4 also tries them in Hebrew.

> You get part of a transcript of a Hebrew radio program in which a rabbi answers
> listeners. It was made by speech recognition and has mistakes. Two versions are given.
> Where they differ, neither is known to be right.
>
> Divide it into items and list all of them, in order. There are usually several, of
> different kinds: a few questions, part of a talk, an advert. Give each item its kind and
> the numbers of its lines. Use only line numbers that appear in the text. Never write a
> time.
>
> A question is one matter put to the rabbi, with the circumstances given for it and his
> answer. Several matters in one call are several questions. A follow-up that only adds a
> detail belongs to the question before it.
>
> While answering, the rabbi may raise a further question himself and answer it. That is
> still part of the answer to the caller: don't end the answer there. If the further
> question would also make sense to someone who never heard the caller's, list it as well,
> as a question raised by the rabbi, with its own lines.
>
> The answer ends where the rabbi stops talking about that matter, including any
> reservation or exception he adds at the end. If you aren't sure whether a line belongs to
> the answer, include it.
>
> A talk the rabbi gives without being asked is teaching, even if he puts questions in it
> himself. If nothing fits, use "other" and say what it is.
>
> If an item seems to begin before this text or go on after it, mark that. Don't guess what
> the missing part says.

The kinds table and the hard cases follow it.

## 4. Models

Hebrew scores are from the Hebrew chat leaderboard (summaries compared in pairs, and
Winograd, which tests understanding who or what a sentence refers to). For scale, GPT-5.1
has 66 and 91. Sizes are of the download. About 106 GB is free on the GB10 when nothing
else runs.

### Local

| Model | Size | Hebrew: summary / Winograd | Why |
| --- | --- | --- | --- |
| **Qwen4-35B-A3B** | 62 GB (8-bit) | none yet, released 2026-12-03 | Newest Qwen, and fast: others report about 100 tokens/s on this machine, at 4-bit |
| **Qwen3.5-122B-A10B** | 77 GB (4-bit) | 46 / 93 | The largest Qwen with Hebrew scores that fits. Best Winograd of the local ones |
| **Qwen3.8-Flash-Next** | 89 GB (3-bit) or 94 GB (4-bit, small) | none | The large, newer Qwen. Fits, but only just |
| **Gemma 4 31B** | 34 GB (8-bit) | 49 / 86 | Best balanced scores at its size. Slow: about 7 tokens/s reported, and 8-bit may be slower |
| **DictaLM 3.0 24B Thinking** | about 25 GB (8-bit) | 57 / 78 | Trained for Hebrew. Best summary score of the local ones |

- Qwen 4 has no larger open model yet. Flash-Next carries a 3.8 name but has the Qwen 4
  architecture, so it stands in for a large Qwen 4. Qwen3.8-27B is left out.
- **8-bit wherever it fits with room to spare** (Itay, 2026-12-22), so that a model isn't
  marked down for being compressed. The two largest don't fit at 8-bit: Qwen3.5-122B is
  130 GB and Flash-Next 188 GB. If Qwen3.5-122B does well at 4-bit, its 5-bit version
  (92 GB) is worth a try.
- If the best local model is one that ran at 8-bit, it also runs once at 4-bit. If the
  scores are the same, 4-bit is used for the whole archive because it is faster. If not,
  8-bit stays.
- The 8-bit Qwen4 isn't in Ollama's own library and comes from Hugging Face. If Ollama
  can't run that file, llama.cpp does.
- They run in Ollama, one at a time, never during a transcription run. Flash-Next is the
  doubtful one: Ollama's own 4-bit version is probably too big, so it needs one of the
  smaller files from Hugging Face. It is tried first with a single window, and dropped if it
  doesn't fit.
- Every model runs with thinking on. The best local one also runs with it low or off, to
  see what that costs in quality.
- Gemma at 7 tokens/s or less could need many hours for the six lessons, so it runs overnight.
- Left out: gpt-oss-120b (35 / 72); Hebatron (its authors put it behind Gemma 3 and ahead
  of DictaLM on one test); GLM-5.3-Flash (61 / 94, but the smallest usable version is
  120 GB).

### Hosted

| Model | Effort | Price per million tokens |
| --- | --- | --- |
| **gpt-6-luna** | low | $0.10 in, $0.50 out |
| **gpt-6-luna** | high | same, with more output |

Prices are from OpenAI's model page. Estimated cost: one to five cents per hour of audio, so
all 30 lessons (30 hours) cost at most about $1.50 per setting. How much Luna thinks is a
guess until the first run.

If Luna at high effort isn't good enough, the next model up is tried then, not now.

## 5. Reference splits

Claude splits six lessons (5.4 hours), reading both transcripts, before any other model has
run:

| Lesson | Series | Why | Used for |
| --- | --- | --- | --- |
| 1886 | הליכות עולם | דעת ותורה from about 48:40 to 65:30, news, adverts | adjusting the prompt |
| 2191 | הרב אליהו | poor phone sound, the transcripts disagree | adjusting the prompt |
| 4441 | שמור וזכור | a series no one has checked yet | adjusting the prompt |
| 1932 | שיחת חולין | personal advice, long calls | final score |
| 2210 | הרב אליהו | several questions in one call, a return to an earlier caller | final score |
| 4795 | דרך חיים | a long talk at the start, the question ivrit.ai's turbo skipped | final score |

For each question the reference also records the ruling (yes, no, depends, unclear) and its
conditions. This test doesn't use them. The next one does: whether an LLM ever turns a
"no, but" into a "yes".

**The reference is not the truth.** Claude reads the same faulty transcripts. So Itay
decides:

- every place where at least two models agree with each other against the reference;
- anything Claude marked as doubtful.

The reference is corrected and all models are scored again.

## 6. Scoring

Measured by code, per model, on the three lessons kept for the final score. The other three
are shown beside them, marked as the ones the prompt was adjusted on.

| Measure | Why |
| --- | --- |
| **Questions missed** | The worst error: nobody will know it was there |
| Questions invented (a talk or an advert taken for a question) | Wastes review, and could be published |
| Questions wrongly joined or split | A joined pair can attach an answer to the wrong question |
| Start more than 5 s off | The player opens there |
| **Answer cut short** | A late "but not on Pesach" is lost |
| Kind wrong | |
| Reply unusable (bad JSON, lines that don't exist) | |
| Time and cost per hour of audio | |

Questions the rabbi raised himself are counted apart. Whether one "stands on its own" is a
matter of judgement, so missing or adding one doesn't count as a missed or invented
question. Cutting the caller's answer because of one does count, as an answer cut short.

Targets, from `qa-preprocessing-plan.md` M2: at least 90% of questions found, at least 90%
of those reported are real, 95% of starts within 5 s.

**Three lessons are few.** They are about two hours, perhaps 20 to 60 questions, so one
missed question moves the result by 2 to 5 points. Small differences between models mean
nothing. To see how much is chance, every setting runs twice. The real check is step 7, on
all 30 lessons.

**Choosing:** the fewest missed questions first, then the fewest answers cut short. A local
model that meets the targets is chosen even if Luna does better, because the plan is to
start local and send only the doubtful parts to a hosted model.

**What Itay sees:** one HTML page per lesson, with the reference and each model side by
side on a timeline, differences marked, and each item playing the audio from its start.

## 7. Code

In `evaluation/qa/splitting/`, apart from the pipeline, so that cleanup can keep or drop it
whole. Building the combined text, merging windows and scoring are plain functions with
tests, because stage 7 will want them. Models are called through LiteLLM, a new dependency.
Every raw reply is kept as a file with its token counts, cost, time, model and settings, so
scores can be recomputed without calling a model.

## 8. Steps

| # | Step | Done when |
| --- | --- | --- |
| 1 | Itay picks one transcription model or two, after listening | Decided, and §2 updated |
| 2 | Combined transcript, windows, merging, scoring | Tests pass, and the combined text of 2210 and 4795 reads well |
| 3 | Claude's six reference splits. Itay goes over one | The kinds and the hard cases are agreed |
| 4 | Instructions adjusted on three lessons with Qwen4 and Luna low: form A against B, English against Hebrew | One form and one text, used by every model from here on |
| 5 | Every model on all six lessons, twice | Each has a score, or a recorded reason why not |
| 6 | Itay decides the disputes and scores are recomputed. The best model on whole lessons, and the check of question 4 in §1 | A best local and a best hosted setting |
| 7 | Both on all 30 lessons. Itay checks random questions from every series | Model and input written into `qa-preprocessing-plan.md` |

Nothing starts before step 1 is done.

## 9. Not in this test

- Wording the question for the site, and summarizing the answer. The "no, but" test comes
  right after this one and uses the same references.
- Topics, database tables, screens in the admin app.
- Giving a model all four transcripts. Two first.

## 10. Needed from Itay

- In §3: are the hard cases decided the way you would?
- An OpenAI key as `OPENAI_API_KEY` in `.env`, added when the plan is run (Itay,
  2026-12-22). Only the Luna runs need it.
- About 290 GB of downloads for the local models. The disk has 3.1 TB free.
