# Plan: test splitting lessons into questions

**Status:** Accepted by Itay on 2026-12-22. Completed on 2026-12-24 (programs, cutting at
callers, the page for checking), and being carried out since, ahead of the code cleanup.
The transcripts it reads are settled for the test only (§2).
**Written:** 2026-12-22.
**Scope:** a test that picks the model and the input for stage 7 (segmentation) of
`qa-preprocessing-plan.md`. It is not the stage itself. No database tables and no change to
the pipeline: results are files, so the cleanup (`m1-transcripts-plan.md` §9, row 12) can
keep or drop all of it.

## 1. What the test answers

1. Which model finds the questions, and is a local one enough?
2. What should the model read: the combined transcript with both originals, or less?
3. Do 15-minute windows work as well as a whole lesson?
4. When two models split a lesson differently, is that where the mistakes are? If so,
   disagreement is the signal for trying a stronger model, which `qa-preprocessing-plan.md`
   §6.4 leaves open.

## 2. What the model reads

Two transcripts of each lesson, called the **main** one and the **second** one below. They
are two names in `config.toml`, so changing them means only building the texts again.

**For this test** (Itay, 2026-12-24, after listening to parts of three lessons; the choice for
the whole archive is still open): ivrit.ai's turbo as the main one, because it
loses the least speech of the four, and the Daf Yomi large as the second, because in the
places looked at so far it knows halachic terms better (סוכה, סילוק שולחן, תוריתא דנהמא).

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

The model also gets a short description of the program (§2.1), the same for every model.
The instructions themselves are shared by all programs: what counts as a question doesn't
depend on the program.

### 2.1 The programs

In `evaluation/qa/programs.toml`: a description for the model, and the phrases that
announce a new caller, for code. From a search of the 30 pilot lessons:

| Program | What announces a caller | How reliable |
| --- | --- | --- |
| הליכות עולם, שיחת חולין | "נעבור לשואל הבא / הראשון" | About 220 places in 12 lessons, the same in all four transcripts but for 2 |
| שמור וזכור | "כן, לשיחה הבאה, בבקשה" | 73 places in 6 lessons |
| דרך חיים | "ערב מבורך למאזין, בבקשה" | Partly. Many questions are read out ("שואלים כאן"), and a lesson may have no callers |
| הרב אליהו | Nothing fixed: "הלו", "בבקשה מאזינה", "עוד שיחה" | Weak |

One call may hold several questions, so the phrases don't split a lesson by themselves.
They are used for two things:

- **where to cut** the text for the model, below;
- **a check:** a caller was announced and no question was found before the next one.

### 2.2 Windows

About 15 minutes.

- **Where the phrases are reliable**, a window ends at the last caller announced within 15
  minutes, or at the next one if there is none (a talk can take 20 minutes). No question is
  cut, so windows share only the announcement's line.
- **Elsewhere** each window starts 12 minutes after the one before, so neighbours share
  3 minutes. The model marks an item that seems to begin before the window or go on after
  it. An item cut by the edge of a window is taken from the neighbour that has it whole, an
  item cut in both is joined into one, and the same item found twice is kept once.

In form A a window is roughly 15,000 to 20,000 tokens (one transcript of 15 minutes measured
3,800 to 4,700), which every model here can hold.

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
| A follow-up on the same subject | Same question (Itay, 2026-12-24) |
| A follow-up on another subject, even a close one | A new question. In 4441 at 8:12, fruit purée as an ingredient isn't the same subject as crushed fruit that is eaten (Itay, 2026-12-24) |
| Questions asked together, answered in turn | One item each. Their line ranges may overlap |
| Two sides of a question, answered at the same time | One question (Itay, 2026-12-24) |
| A caller comments on what another caller was told | A new item: two callers are never joined (Itay, 2026-12-24) |
| The rabbi reads out a listener's comment on an earlier answer, and rules on it | A new item (Itay, 2026-12-24). Whether it is a question is open; `question` for now |
| The rabbi returns to a question later | Another answer range on the same question |
| The rabbi raises a question himself and answers it, while answering a caller | Part of the caller's answer, and not listed as a question (Itay, 2026-12-24, instead of listing it as well) |
| The rabbi raises a question himself and answers it, inside a talk, or opens the program with "רבים שואלים" | `teaching` only (Itay, 2026-12-22 and 2026-12-24) |
| The rabbi answers, then goes on to a general lesson | Part of the answer while it bears on the question, then `teaching` |
| A halachic reminder nobody asked for ("this week, remember to…") | `teaching` |
| A dedication, a prayer for someone's recovery | `irrelevant` |
| A caller who only thanks, tells a story or asks for a blessing | `other` |
| The presenter and the rabbi discuss a halacha | A question if the presenter really asks |

### The instructions

In `evaluation/qa/splitting/instructions.md`, in English. Step 4 also tries them in Hebrew.
Writing the references (2026-12-24) showed where the first draft was unclear, and it now
says:

- greetings, thanks and "נעבור לשואל הבא" belong to no item;
- a follow-up that only clarifies goes in the question's circumstances;
- the rabbi "raised a question" only if he put it in words. A ruling he adds in passing is
  part of the answer;
- a later caller who reopens an earlier caller's question asks a new one;
- "referred" and "unanswered" are only for when he gives no ruling at all;
- a caller who only asks for a blessing or makes an appeal is `other`.

The references were written before these were settled, so they may differ from them here and
there.

The runs of 2026-12-24 used the text before Itay's decisions of that day. The decisions are
in the instructions now, for the runs that follow.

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
| **DictaLM 3.0 24B Thinking** | about 25 GB (8-bit) | 57 / 78 | Trained for Hebrew. Best summary score of the local ones. **Dropped 2026-12-24:** found 16 of 32 questions in 4441, and did not finish 2102; its results were removed |

- Qwen 4 has no larger open model yet. Flash-Next carries a 3.8 name but has the Qwen 4
  architecture, so it stands in for a large Qwen 4. Qwen3.8-27B is left out.
- **8-bit wherever it fits with room to spare** (Itay, 2026-12-22), so that a model isn't
  marked down for being compressed. The two largest don't fit at 8-bit: Qwen3.5-122B is
  130 GB and Flash-Next 188 GB. If Qwen3.5-122B does well at 4-bit, its 5-bit version
  (92 GB) is worth a try.
- If the best local model is one that ran at 8-bit, it also runs once at 4-bit. If the
  scores are the same, 4-bit is used for the whole archive because it is faster. If not,
  8-bit stays.
- They run one at a time, never during a transcription run, in Ollama or in llama.cpp.
  Qwen4 at 8-bit needs llama.cpp, because Ollama doesn't read files split in two. Flash-Next is the
  doubtful one: Ollama's own 4-bit version is probably too big, so it needs one of the
  smaller files from Hugging Face. It is tried first with a single window, and dropped if it
  doesn't fit.
- Every model runs with thinking on. The best local one also runs with it low or off, to
  see what that costs in quality.
- Gemma at 7 tokens/s or less could need many hours for the seven lessons, so it runs overnight.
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

Claude splits seven lessons (6 hours), reading both transcripts, before any other model has
run:

| Lesson | Series | Why | Used for |
| --- | --- | --- | --- |
| 1886 | הליכות עולם | דעת ותורה from about 48:40 to 65:30, news, adverts | adjusting the prompt |
| 2191 | הרב אליהו | poor phone sound, the transcripts disagree | adjusting the prompt |
| 4441 | שמור וזכור | a series no one has checked yet | adjusting the prompt |
| 1932 | שיחת חולין | personal advice, long calls | final score |
| 2210 | הרב אליהו | several questions in one call, a return to an earlier caller | final score |
| 4795 | דרך חיים | a long talk at the start, the question ivrit.ai's turbo skipped | final score |
| 2102 | הרב אליהו | poor sound; added 2026-12-24 because Itay wants at least two such lessons | final score |

Of the 31 transcribed lessons in the five programs and lesson 13, the two transcripts differ
most in 13 (49% of the words, not one of the five programs), 2191 (28%) and 2102 (19%). In
4441 it is 6%.

For each question the reference also records the ruling (yes, no, depends, unclear) and its
conditions. This test doesn't use them. The next one does: whether an LLM ever turns a
"no, but" into a "yes".

**The reference is not the truth.** Claude reads the same faulty transcripts. So Itay
decides:

- every place where at least two models agree with each other against the reference;
- anything Claude marked as doubtful.

The reference is corrected and all models are scored again.

## 6. Scoring

Measured by code, per model, on the four lessons kept for the final score. The other three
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

**Two local models and a judge** (Itay, 2026-12-24): the hoped-for setup for the archive is
two local models, each dividing every lesson, and gpt-6 deciding only where they disagree.
So the test also measures pairs:

- how often the two agree, and how often they agree on something wrong. Nobody would look
  at those, so this matters more than either model's own score;
- how much of a lesson is in dispute, which is what gpt-6 would read;
- the pair's score once gpt-6 has decided, against each model alone and gpt-6 alone.

Models from different families are preferred for the pair, because they are less likely to
make the same mistake.

**The aim is a measured accuracy, not 100%** (Itay, 2026-12-24). The references Itay has
confirmed are what it is measured with, so a lesson counts only once he has gone over it.

**A possible second pass** (Itay, 2026-12-24; an option, not a decision): divide first, then
ask separately, for neighbouring questions of the same caller, whether they are one subject
or two. To be weighed once the references are confirmed, by how many of the mistakes are
questions joined or split. Before that, on seven lessons with 248 questions: Qwen 9 joined
and 10 split against 2 missed and 2 invented, Gemma 18 and 6 against 4 and 0.

### 6.1 The page for checking

"חלוקה לשאלות" in the admin site, one lesson at a time:

- every model's division as a strip along the lesson, one above the other, so differences
  are seen at once. Claude's reference is one of them;
- the chosen division as a list. Clicking an item plays it from its start and shows its
  lines in the transcript, with question, circumstances and answer in different colours;
- each item is marked right, or wrong and how: not a question, several questions joined,
  part of another question, wrong start, answer cut short, wrong kind. With a note if
  wanted;
- a question nobody found is marked on its line in the transcript;
- what the code noticed: lines in no item, a caller announced with no question after.

A mark belongs to the item's lines, not to the model. If another model gives the same item,
it is already marked.

## 7. Code

`src/data_pipelines/splitting/`, apart from the pipeline, plus one API router and one page.
Building the combined text, cutting, merging and scoring are plain functions with tests,
because stage 7 will want them. Models are called through LiteLLM, a new dependency.

| What | Where | In git |
| --- | --- | --- |
| Combined texts, and each run with its raw replies, token counts, cost, time and settings | `data/splitting/` | No |
| Instructions, programs, Claude's references, Itay's marks | `evaluation/qa/` | Yes |

Items refer to line numbers, so every run names the exact text it read. Building the texts
again never changes an old one.

## 8. Steps

| # | Step | Done when |
| --- | --- | --- |
| 1 | Combined transcript, windows, merging, scoring | Tests pass, and the combined text of 2210 and 4795 reads well |
| 2 | The page for checking (§6.1) | Itay can go over a lesson in it |
| 3 | Claude's six reference splits. Itay goes over one | The kinds and the hard cases are agreed |
| 4 | Instructions adjusted on three lessons with Qwen4 and Luna low: form A against B, English against Hebrew | One form and one text, used by every model from here on |
| 5 | Every model on all seven lessons, twice | Each has a score, or a recorded reason why not |
| 6 | Itay decides the disputes and scores are recomputed. Pairs of local models, with gpt-6 as the judge (§6). The best model on whole lessons, and the check of question 4 in §1 | A best local and a best hosted setting |
| 7 | Both on all 30 lessons. Itay checks random questions from every series | Model and input written into `qa-preprocessing-plan.md` |

If another pair is chosen for the archive (§2), the texts and the runs are made again, and the references are gone over again.

The Luna runs wait for the key (§10).

## 9. Not in this test

- Wording the question for the site, and summarizing the answer. The "no, but" test comes
  right after this one and uses the same references.
- Topics, database tables, screens in the admin app.
- Giving a model all four transcripts. Two first.
- **Crossed answers** (Itay, 2026-12-24: note them, don't fix them yet). A caller asks several
  questions at once and the rabbi answers afterwards, so a question and its answer are apart
  with another question's lines between them. In Claude's references, not yet confirmed: 13
  places with 33 of the 248 questions. Ten places and 27 questions are in 2210, two places
  in 2191, one in 4441 (27:47). In two places the answers come in the reverse order (4441 at
  27:47, 2210 at 7:49). Playing one such question on the site means skipping the middle.
- **What to do with the rabbi's own talks** (`teaching`), in all the lessons (Itay,
  2026-12-24). Some are complete short lessons: the opening of שמור וזכור is close to four
  minutes on נטילת ידיים, like Rav Butbul's daily halacha or דעת ותורה, and could be
  published by itself. Others are a closing word of half a minute. The division already
  marks them, so nothing is lost by deciding later. The daily halacha programs are also a
  source of questions: one question and one answer a day.
- **Different prompts for different programs** (Itay, 2026-12-24: to think about once there
  are enough checked examples). Today the instructions are shared, and only the program's
  description differs (`programs.toml`). Itay expects Rav Butbul's to be the easiest. 2102
  (Rav Eliyahu) is probably the hardest: the rabbi doesn't always hear the question, so it is
  repeated a lot; some answers are only "לא"; there is music now and then, and beeps from a
  computer.
- **Questions that aren't halachic**, such as the ceasefire (2102 at 9:37), and questions the
  transcript leaves unclear (2020). They stay questions in the division; what to do with them
  belongs to the summary step.

## 10. Needed from Itay

- Which transcripts to use for the whole archive (§2). Not needed for the test.
- In §3: are the hard cases decided the way you would?
- An OpenAI key as `OPENAI_API_KEY` in `.env`, added when the plan is run (Itay,
  2026-12-22). Only the Luna runs need it.
- About 290 GB of downloads for the local models. The disk has 3.1 TB free.
