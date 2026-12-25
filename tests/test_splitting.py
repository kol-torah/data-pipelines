"""Dividing lessons into questions: text, windows, merging, checks, scoring (splitting/)."""

import pytest

from data_pipelines.config import get_settings
from data_pipelines.processing.transcript import TimedText
from data_pipelines.processing.turns import DiarizationTurn
from data_pipelines.splitting import split
from data_pipelines.splitting.checks import check
from data_pipelines.splitting.items import Item, Kind, LineRange, Origin, Reply, problems, tidy
from data_pipelines.splitting.pair import Difference, places, shared_mistakes
from data_pipelines.splitting.programs import Program, load_programs
from data_pipelines.splitting.score import score
from data_pipelines.splitting.settings import ModelSetting
from data_pipelines.splitting.store import Attempt
from data_pipelines.splitting.text import LessonText, Line, build_lines
from data_pipelines.splitting.windows import Window, cut, merge

MINUTE = 60_000
CALLERS = Program(description="", caller="לשואל הבא", reliable=True)
NO_PHRASE = Program(description="", caller="לשואל הבא", reliable=False)


def ranges(*pairs: tuple[int, int]) -> list[LineRange]:
    return [LineRange(first=a, last=b) for a, b in pairs]


def item(
    kind: Kind = Kind.TEACHING,
    lines: list[LineRange] | None = None,
    question: list[LineRange] | None = None,
    answer: list[LineRange] | None = None,
    before: bool = False,
    after: bool = False,
    origin: Origin | None = None,
    title: str = "",
) -> Item:
    return Item(
        kind=kind, title=title, began_before=before, goes_on_after=after, lines=lines or [],
        question=question or [], circumstances=[], answer=answer or [], origin=origin, answer_state=None,
    )  # fmt: skip


def asked(question: tuple[int, int], answer: tuple[int, int], **more: bool | str | Origin) -> Item:
    return item(Kind.QUESTION, question=ranges(question), answer=ranges(answer), **more)  # type: ignore[arg-type]


def every(ms: int, count: int, said: dict[int, str] | None = None) -> list[Line]:
    """Lines one after the other, `ms` long."""
    return [
        Line(number=n, start_ms=(n - 1) * ms, end_ms=n * ms, speaker="S1", text=(said or {}).get(n, "דבר"))
        for n in range(1, count + 1)
    ]


# --- the combined text


def test_a_line_carries_the_second_wording_only_where_it_differs() -> None:
    main = [TimedText(0, 2000, "מותר לאכול, עוגה"), TimedText(2000, 4000, "מחוץ לתעודה בחג")]
    second = [TimedText(0, 4000, "מותר לאכול עוגה מחוץ לסוכה בחג.")]
    first, last = build_lines(main, second, [DiarizationTurn(start_ms=0, end_ms=4000, speaker="A")])
    # Punctuation isn't a difference.
    assert (first.number, first.text, first.other, first.speaker) == (1, "מותר לאכול, עוגה", None, "S1")
    assert (last.text, last.other) == ("מחוץ לתעודה בחג", "מחוץ לסוכה בחג.")


def test_what_only_the_second_heard_is_a_line_of_its_own() -> None:
    main = [TimedText(0, 3000, "בבקשה כבודו"), TimedText(20_000, 22_000, "זו שאלה חמורה")]
    second = [TimedText(0, 3000, "בבקשה כבודו"), TimedText(4000, 18_000, "נכנס שלג לנעל"), TimedText(20_000, 22_000, "זו שאלה חמורה")]
    turns = [DiarizationTurn(start_ms=0, end_ms=3000, speaker="A"), DiarizationTurn(start_ms=4000, end_ms=18_000, speaker="B")]
    lines = build_lines(main, second, turns)
    assert [(x.number, x.text, x.from_second, x.speaker) for x in lines] == [
        (1, "בבקשה כבודו", False, "S2"),
        (2, "נכנס שלג לנעל", True, "S1"),
        (3, "זו שאלה חמורה", False, None),
    ]
    assert all(x.other is None for x in lines)


def test_a_short_word_timed_a_little_apart_is_the_same_word() -> None:
    lines = build_lines([TimedText(67_000, 68_000, "כן.")], [TimedText(66_000, 67_000, "כן")], [])
    assert [(x.text, x.other) for x in lines] == [("כן.", None)]


def test_no_words_of_the_second_are_lost() -> None:
    main = [TimedText(0, 1000, "אחד שתיים"), TimedText(1000, 2000, "שלוש"), TimedText(2000, 3000, "ארבע חמש")]
    second = [TimedText(0, 3000, "אפס אחד שתיים וחצי שלוש ארבע חמש שש")]
    lines = build_lines(main, second, [])
    assert " ".join(x.other or x.text for x in lines) == "אפס אחד שתיים וחצי שלוש ארבע חמש שש"


def test_text_id_changes_with_the_text() -> None:
    text = LessonText(lesson_id=7, series_slug="s", main="a", second=None, lines=every(1000, 2))
    other = text.model_copy(update={"lines": every(1000, 2, {2: "אחר"})})
    assert text.text_id == text.model_copy().text_id != other.text_id and text.text_id.startswith("7-")


# --- the programs


def test_every_program_in_the_audio_stages_is_described() -> None:
    assert set(load_programs()) == set(get_settings().audio.series)


@pytest.mark.parametrize(
    ("slug", "said"),
    [
        ("r-butbul-halichot-olam", "תודה רבה, שבת שלום, נעבור לשואל הבא."),
        ("r-butbul-sichat-hulin", "ועתה נעבור לשואל הראשון, בבקשה."),
        ("r-avraham-yosef-shamor-vezachor", "כן, לשיחה הבאה, בבקשה."),
        ("r-chaim-eideles-derech-chaim", "ערב שבת שלום מבורכת למאזין, בבקשה."),
        ("r-chaim-eideles-derech-chaim", "ערב מבורך למאזין נוסף, בבקשה."),
        ("r-eliyaho-q-a", "הלו? בבקשה מאזין."),
    ],
)
def test_callers_are_announced(slug: str, said: str) -> None:
    program = load_programs()[slug]
    assert [x.number for x in program.announcements(every(10_000, 3, {2: said}))] == [2]
    assert not program.announcements(every(10_000, 3))


# --- windows


def test_a_window_ends_at_the_last_caller_in_reach_or_at_the_next() -> None:
    callers = {5: "נעבור לשואל הבא", 12: "נעבור לשואל הבא", 40: "נעבור לשואל הבא", 44: "נעבור לשואל הבא"}
    windows = cut(every(MINUTE, 50, callers), CALLERS)
    # Lines are a minute long; nobody is announced between 12 and 40.
    assert [(w.first, w.last) for w in windows] == [(1, 12), (12, 40), (40, 50)]
    assert all(w.clean_start for w in windows)


def test_without_a_phrase_windows_share_three_minutes() -> None:
    windows = cut(every(MINUTE, 30), NO_PHRASE)
    assert [(w.first, w.last, w.clean_start) for w in windows] == [(1, 15, True), (13, 27, False), (25, 30, False)]
    assert [(w.first, w.last) for w in cut(every(MINUTE, 30), NO_PHRASE, None)] == [(1, 30)]


def together(first: list[Item], second: list[Item], clean: bool = False) -> list[Item]:
    windows = [Window(first=1, last=15, clean_start=True), Window(first=13, last=27, clean_start=clean)]
    return merge(windows, [first, second])


def test_an_item_cut_by_the_edge_comes_from_the_window_that_has_it_whole() -> None:
    whole = asked((13, 14), (15, 20))
    assert together([asked((13, 14), (15, 15), after=True)], [whole]) == [whole]
    ends = asked((5, 6), (7, 14))
    assert together([ends], [asked((13, 13), (14, 14), before=True)])[0] == ends


def test_an_item_cut_in_both_windows_is_joined() -> None:
    [joined] = together(
        [asked((9, 10), (11, 15), after=True)], [item(Kind.QUESTION, answer=ranges((13, 22)), before=True)]
    )
    assert joined.question == ranges((9, 10)) and joined.answer == ranges((11, 22))
    assert not joined.goes_on_after


def test_the_end_of_an_answer_goes_to_the_window_that_has_the_question() -> None:
    whole = asked((5, 6), (7, 14))
    assert together([whole], [item(Kind.QUESTION, answer=ranges((11, 14)), before=True)]) == [whole]


def test_the_same_item_is_kept_once_and_others_all_stay() -> None:
    a, b, c = asked((1, 2), (3, 4)), asked((13, 13), (14, 15)), asked((20, 21), (22, 23))
    assert together([a, b], [asked((13, 13), (14, 14)), c]) == [a, b, c]


def test_questions_asked_together_are_not_taken_for_one() -> None:
    two = [asked((13, 13), (15, 15), title="א"), asked((14, 14), (15, 15), title="ב")]
    assert [i.title for i in together(two, [i.model_copy() for i in two])] == ["א", "ב"]


def test_nothing_is_joined_across_a_caller() -> None:
    one, two = asked((10, 12), (13, 15), after=True), asked((13, 15), (16, 18), before=True)
    assert together([one], [two], clean=True) == [one, two]


# --- a model's reply


def test_unusable_replies() -> None:
    assert not problems(Reply(items=[asked((3, 4), (5, 9))]), 3, 9)
    assert problems(Reply(items=[]), 3, 9) == ["no items"]
    bad = Reply(items=[asked((3, 4), (5, 10)), item(lines=ranges((6, 5))), item(), item(Kind.QUESTION, lines=ranges((3, 4)))])
    assert len(problems(bad, 3, 9)) == 4


def test_a_question_keeps_only_its_parts() -> None:
    given = item(Kind.QUESTION, lines=ranges((3, 20)), question=ranges((3, 4)), answer=ranges((15, 20)))
    assert tidy(given) == asked((3, 4), (15, 20))
    talk = item(lines=ranges((3, 20)))
    assert tidy(talk) == talk


def test_an_unusable_reply_is_asked_for_again(monkeypatch: pytest.MonkeyPatch) -> None:
    good = Reply(items=[asked((1, 1), (2, 3))]).model_dump_json()
    replies = iter(["not json", good, '{"items": [{}]}', '{"items": [{}]}'])

    def ask(*_: object) -> tuple[str, Attempt]:
        return next(replies), Attempt(problems=[], elapsed_s=1, input_tokens=1, output_tokens=1, cost_usd=0, raw={})

    monkeypatch.setattr(split, "ask", ask)
    text = LessonText(lesson_id=1, series_slug="s", main="a", second=None, lines=every(5 * MINUTE, 4))
    setting = ModelSetting(model="m", window_minutes=None)
    run = split.split_lesson(text, NO_PHRASE, "x", setting, "", progress=lambda _: None)
    assert [bool(a.problems) for a in run.windows[0].attempts] == [True, False] and len(run.items) == 1
    failed = split.split_lesson(text, NO_PHRASE, "x", setting, "", progress=lambda _: None)
    assert failed.windows[0].items is None and failed.items == [] and len(failed.windows[0].attempts) == 2


# --- checks and scores


def test_checks_notice_lines_in_no_item_and_callers_with_no_question() -> None:
    lines = every(10_000, 12, {2: "נעבור לשואל הבא", 6: "נעבור לשואל הבא"})
    found = check(lines, [item(lines=ranges((1, 1))), asked((3, 3), (4, 5)), item(lines=ranges((6, 9), (11, 11)))], CALLERS)
    # Line 2 alone and 10 alone are too short to matter; 12 too.
    assert found.uncovered == [] and found.callers_without_question == [6]
    assert check(lines, [asked((3, 3), (4, 5))], CALLERS).uncovered == ranges((1, 2), (6, 12))


def test_scores() -> None:
    lines = every(3_000, 60)
    reference = [
        asked((1, 2), (3, 9)),
        asked((10, 11), (12, 15)),
        asked((16, 17), (18, 20)),
        asked((30, 31), (32, 35)),
        asked((33, 33), (34, 35), origin=Origin.RABBI),
        item(lines=ranges((40, 60))),
    ]
    assert (same := score(lines, reference, reference)).found == same.questions == 4
    assert (same.missed, same.invented, same.joined, same.split, same.start_off, same.answer_cut) == (0,) * 6
    given = [
        asked((1, 2), (3, 6)),  # the answer is cut short
        asked((10, 11), (12, 20)),  # two joined
        asked((45, 45), (46, 50)),  # from the talk
        # and 30–35 is missed
    ]
    got = score(lines, reference, given)
    assert (got.found, got.missed, got.joined, got.invented, got.answer_cut, got.split) == (2, 1, 1, 1, 1, 0)
    halves = score(lines, reference[:1], [asked((1, 2), (3, 5)), item(Kind.QUESTION, answer=ranges((6, 9)))])
    assert (halves.found, halves.split, halves.invented) == (1, 1, 0)


def test_two_models_disagree() -> None:
    lines = every(3_000, 60)
    first = [asked((1, 2), (3, 9)), asked((10, 11), (12, 20)), asked((30, 31), (32, 35)), asked((40, 41), (42, 45))]
    second = [
        asked((1, 2), (3, 9)),
        asked((10, 11), (12, 15)),
        asked((16, 17), (18, 20)),
        asked((33, 33), (34, 35), origin=Origin.RABBI),  # part of the first's 30-35
        asked((44, 45), (46, 50)),  # a third of its lines are the first's
        asked((55, 55), (56, 56), origin=Origin.RABBI),  # only the rabbi's: left out
    ]
    found = places(lines, first, second)
    assert [(p.lines[0].first, p.differences) for p in found] == [
        (1, []),
        (10, [Difference.DIVIDED]),
        (30, [Difference.START]),
        (40, [Difference.ONLY_ONE]),
        (44, [Difference.ONLY_ONE]),
    ]


def test_mistakes_two_models_share() -> None:
    lines = every(3_000, 60)
    reference = [asked((1, 2), (3, 9)), asked((10, 11), (12, 15)), asked((16, 17), (18, 20)), asked((30, 31), (32, 35))]
    both = [asked((1, 2), (3, 6)), asked((10, 11), (12, 20)), asked((45, 45), (46, 50))]
    found = shared_mistakes(lines, reference, places(lines, both, both))
    assert sorted(m.what for m in found) == ["answer cut", "invented", "joined", "missed"]
    assert not shared_mistakes(lines, reference, places(lines, reference, reference))
