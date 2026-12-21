# קול תורה phase one: open questions for product and design

Written: 28 November 2026, by Claude Code, for discussion between Itay and ChatGPT.

Purpose: the questions the preprocessing work raised that are for the product and design
side to answer. Claude Code's plan for that work is
`data-pipelines/documents/plans/qa-preprocessing-plan.md`. It is not needed to read this
document, but it holds the detail behind each point.

Design reference: Figma version 11, "היכל של תורה / שמונת המסכים" (file
`klF053gihKKvF2YvofvJ2a`, page node `118-2`), reviewed on 22 November 2026.

## 1. Already decided (28 November 2026)

For context. These are not open.

| Topic | Decision |
| --- | --- |
| Rabbis | **Four, not five.** הרב יעקב אריאל is not part of the Q&A launch: his recordings are classes with students, not call-in programs. |
| Programs | הליכות עולם and שיחת חולין של תלמידי חכמים (Butbul), שאלות ותשובות (Eliyahu), שמור וזכור (Avraham Yosef), דרך חיים (Eideles). |
| Publication bar and launch size | Decided after seeing how question extraction works. Itay reviews personally, but probably not every question. |
| Reviewer | Itay, for now. |
| Personal material | The programs were broadcast on public radio, so what was broadcast may be republished. Nothing personal that wasn't broadcast is added. |
| Questions without a reliable start time | Not published at launch. |
| MP3 playback | Played in our page if the MP3 can be streamed from the original site. Never served from our own storage. Otherwise, a link to the source. |
| Topics | Extracted from the questions once there are enough of them, then assigned. Each question gets one primary topic. |
| Dates | Only the broadcast date is shown. If it isn't known, no date is shown. |
| AI | Transcripts may be processed by local or hosted LLMs. No AI-written answers, as the scope already says. |

## 2. Design questions (Figma version 11)

1. **There is no place for a question's circumstances.** Every screen shows only a short
   headline, and real questions carry conditions that change the answer (who is asking,
   when, whether it already happened, illness). These must not be dropped to fit a
   headline. The question page needs an optional paragraph under the headline, and every
   screen should be tried with long questions.
2. **Only a YouTube player is designed.** 1,327 of the 1,796 launch episodes (74%, about
   1,120 of 1,688 hours) are MP3, covering three of the four rabbis: Eliyahu, Avraham
   Yosef and Eideles. Needed: an audio player with "to the start of the question", and a
   state for a source that can only be linked to.
3. **The mobile player is too small for YouTube.** Its video area is 322×181 px, and
   YouTube requires an embedded player of at least 200×200 px
   ([source](https://developers.google.com/youtube/terms/required-minimum-functionality)).
   Filling the existing 350×209 frame would be enough.
4. **Questions without a date.** None of Eliyahu's 137 episodes has a known broadcast
   date. Question cards and the question page need a no-date state.
5. **The question of the day names no rabbi or program.** Is that intentional?
6. **The search heading mixes two things:** a typed query ("הדלקת נרות שבת") and a topic
   path ("עיון בשאלות / שבת ומועדים"). Is there a separate topic page? Desktop home's
   "נושאים" link has no designed destination.
7. **The rabbi page assumes Butbul.** The other three rabbis have one program each, and
   the "בהמשך: גם שיעורים שבועיים" block applies only to him.
8. **Desktop home lacks two things mobile has:** "איך זה עובד?", which the scope requires
   ("הסבר קצר"), and the "דיווח על טעות" link.
9. **Ariel is still in the design and the scope.** The home page lists five rabbis, and
   `phase-1-scope.md` names five.
10. **The topics on mobile home are placeholders.** The real list will come from the
    questions, so its names and size aren't known yet. The design should not depend on
    exactly five top-level topics.

## 3. Product discussion

11. **Reviewed and unreviewed questions.** If some questions are published without a
    person listening, should the site show which ones were reviewed?
12. **States that aren't designed:** loading, errors, no results, and a question that was
    withdrawn after its link was shared.
13. **Pages that are linked but not designed:** the rabbis list, about, and topics.
14. **Report an error:** what the reader fills in, where the report goes (to Itay for
    now), and what the reader sees afterwards.
15. **Sharing:** what a shared link shows in a preview (text, image).
16. **Related questions ("עוד שאלות בנושא"):** is "questions in the same subtopic" enough
    for the launch?
17. **Question of the day:** pool size (about 30 was suggested), how it rotates, whether
    it follows the calendar and holidays.
18. **Portraits:** permission to publish Butbul's, which is based on a frame from a
    video, and the three portraits still missing.

### Decisions from the follow-up

| Item | Outcome |
| --- | --- |
| 5 | Show the rabbi name beneath the question. On the next line, show the program name and, when known, the broadcast date. |
| 11 | Human review status is internal. The public site displays a general notice that errors may occur. |
| 14 | Store a report in the database against its question. Error description is required, name and email are optional. Reports appear in an admin screen. |
| 15 | Share previews show the question title, rabbi and program, with a single branded Kol Torah image. |
| 16 | Related questions use the same subtopic for launch. |
| 17 | Start with a few questions and expand the pool over time. Use the calendar to favor an approaching holiday, Shabbat before Shabbat, and topics such as Havdalah or Rabbeinu Tam after Shabbat. Display the question wording directly, without a separate intro. |
| 18 | The four rabbi portraits are prepared for design. Verify the usage terms before publication. |

Items 12 and 13 are covered in the [Figma review page](https://www.figma.com/design/klF053gihKKvF2YvofvJ2a?node-id=156-140).

### Resolved by Figma page 12 (checked 30 November 2026)

| Item | How |
| --- | --- |
| 1 | The question page has a circumstances paragraph under the headline. |
| 2 | MP3 player and "link to source" states are designed for the question page. |
| 3 | The mobile YouTube area is 304×209, above the 200×200 minimum. |
| 4 | The MP3 version of the question page shows source details without a date. |
| 6 | Topic and subtopic pages exist; search filters are rabbi and topic. |
| 7 | Separate rabbi pages for Eliyahu, Avraham Yosef and Eideles, one program each. |
| 8 | Desktop home has "איך זה עובד?". |
| 9 | Home and scope show four rabbis. |
| 12, 13 | Designed (as noted above). |

Item 10 stands as a caution: the design names three top-level topics with their own icons
(שבת ומועדים, ברכות, תפילה). The plan treats them as seeds, not a closed list.

## 4. Answered on 30 November 2026

| Item | Outcome |
| --- | --- |
| 19. Error reports | Stored in the website's database. Itay reads them and decides what to do with the question in the pipeline. The pipeline doesn't store or read them. |
| 20. Topic structure | Two levels to start: a main topic (שבת) and subtopics (מלאכות, נרות שבת). Designed once there are enough questions. **Revised 21 December 2026:** a subtopic that grows large may be split into sub-subtopics, so the tree may reach three levels and no more. This raises a design question: the question page's topic path gets a third part, and a split subtopic's page needs to list its sub-subtopics (the existing section headings could do it). |
| 21. Topic images and descriptions | Every topic gets an image, with a placeholder for now. Descriptions are drafted by an LLM or written by Itay. |
| 22. Motzaei Shabbat | The question of the day changes at the end of Shabbat, not at midnight. |

Still open:

23. **Order of question cards** on search, rabbi and topic pages. Possibly a relevance
    score. Newest broadcast first would leave undated Eliyahu questions at the end.

## 5. Documentation follow-up

Done on 30 November 2026: four rabbis in the scope, version 11 in all current documents,
portrait status and update dates aligned, and the decisions above added to
`product-management/decisions-and-open-questions.md`.
