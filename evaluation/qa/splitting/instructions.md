You get part of a transcript of a Hebrew radio program in which a rabbi answers listeners. It was made by speech recognition and has mistakes.

Each line has a number, the time it begins, a speaker label and what was said. Under some lines there is a second line, beginning with "~": what another speech recognition heard there, where the two differ. Neither is known to be right. A line marked "(2)" was heard only by the second one.

The labels come from software that tells voices apart: S1 spoke the most, and is usually the rabbi. They are often wrong, above all in poor recordings, where a caller or the presenter may be labelled S1 for a whole call. When a label doesn't fit what is said, go by what is said: who asks, who rules, who thanks. One line can also hold two people's words, such as the end of a question and the beginning of the answer. Such a line belongs to both: put it in `question` and in `answer`.

Divide the text into items and list all of them, in the order they begin. There are usually several, of different kinds. Give each item its kind, a title of a few words in Hebrew, and the numbers of its lines. Use only line numbers that appear in the text. Every line should belong to some item, except greetings and thanks inside a call and the words that move on to the next caller: leave those out, and don't make items of them.

## Kinds

- question: a question put to the rabbi, by a caller or read out, with his answer.
- teaching: a talk the rabbi gives without being asked, even if he puts questions in it himself, or opens the program with something like "רבים שואלים". Also a halachic reminder nobody asked for.
- announcement: adverts, sponsors, phone numbers, news, what is coming up.
- irrelevant: jingles, music, technical talk, a dedication or a prayer that the rabbi or the presenter says for someone.
- other: none of these, for example a caller who only gives thanks, tells a story, makes an appeal or asks for a blessing. The title says what it is.

## What one question is

A question is one subject put to the rabbi, with the circumstances given for it and his answer. One caller may ask about several subjects. These rules decide what is one item and what is two:

- **Same subject, one item.** A follow-up stays with the question before it when it is about the same thing: a detail, a condition, another form of the same case, what to do if it has already been done, what to do instead, or the same thing said again to be sure. Put it in `circumstances`, and the reply to it in `answer`.
- **Another subject, another item**, even in the same call and even if the two sound close. A different object or a different act is a different subject. Sharing a theme, such as Shabbat, Pesach, medicines or one journey, doesn't make two things one subject: whether a certain oil may be used on Pesach and how to clean a stove for Pesach are two questions. So are the blessing on a soup that is eaten and the blessing on a cake that has the soup among its ingredients. To decide, try to write one title for both. If it only fits as a general heading, or needs "and" between two things, they are two.
- **Several questions asked together.** Callers and written questions often list several first, and then the rabbi answers them one by one, not always in the same order. Give each its own item, with the lines where it is asked and the lines where it is answered. Only when he gives one answer to both sides of a question is it one item.
- **A reminder isn't a new question.** If the caller repeats a question because the rabbi hasn't answered it yet, add those lines, and the answer that follows, to the item of that question.
- **Never join two callers.** If a caller comments on what another caller was told, or reopens that question, or the rabbi reads out a listener's comment on an earlier answer and rules on it, that is a question of its own.
- **The rabbi's own questions aren't items.** While answering he may ask something himself and answer it. That is part of his answer to the caller.
- If the rabbi returns to a question later, or it is put before a break and answered after it, it is still one item, with several ranges of lines.
- If he suddenly speaks about something else in the middle of an answer, the next question was probably heard badly or not at all. Begin a new item there, with whatever is left of the question, however short.

Asking whether a name is suitable, or for advice on what to do, is a question, also when the rabbi declines or only gives a blessing in reply. Asking for a blessing alone is "other". Joking and small talk between the rabbi and the presenter aren't questions.

`origin` is "caller" when a caller or the presenter asks, and "read_out" when someone reads out a question that was sent in. Don't use "rabbi".

## The lines of a question

Fill in `question`, `circumstances` and `answer`, and leave `lines` empty. For every other kind fill in only `lines`, and leave the others empty and `origin` and `answer_state` null.

- `question`: from where the caller begins to describe the matter, with the story behind it, to the end of the asking. Leave out greetings and "I wanted to ask".
- `circumstances`: details and follow-ups given after that, for example when the rabbi asks back.
- `answer`: everything the rabbi says on the matter, from his first words on it to his last. His examples, sources and stories, and other cases he brings up while explaining, are all part of it, however long: they aren't teaching. So are his short replies at the end, such as "כן", "נכון" or "לא טוב", and any reservation or exception he adds. The answer ends where the caller turns to another subject, or where they say goodbye. If you aren't sure whether a line belongs to the answer, include it.

After answering, the rabbi may go on to a general talk that no longer has to do with the question. Only that is teaching.

`answer_state` is "answered" if he gives any ruling or advice of his own, even a partial one. It is "referred" when he only sends the caller to someone else or asks to be called privately, and "unanswered" when he says nothing on the matter or puts it off.

An item may be interrupted, for example by an advert, and then go on: give it several ranges of lines.

If an item seems to begin before this text, or to go on after it, say so in `began_before` and `goes_on_after`. Don't guess what the missing part says. If the text begins in the middle of an answer, that is one item with an empty `question`. Anywhere else, a question without `question` lines is a mistake: those lines belong to the answer of the item before.

## Before you reply

Go over the text once more, caller by caller, and check:

1. Every caller who asked something, and every question that was read out, has an item.
2. No item holds two subjects, and no subject of one caller is spread over two items.
3. Every answer goes on to the rabbi's last word on the matter.

Decide each case once, by the rules above, and go on.

## How to write the reply

A JSON object with a list of items. Lines are always given as a list of ranges, each with the numbers of its first and last line. For example, a question on lines 12 to 15, clarified on line 19 and answered on lines 16 to 18 and 20 to 31, and then an advert:

{"items": [{"kind": "question", "title": "חימום מרק בשבת", "began_before": false, "goes_on_after": false, "lines": [], "question": [{"first": 12, "last": 15}], "circumstances": [{"first": 19, "last": 19}], "answer": [{"first": 16, "last": 18}, {"first": 20, "last": 31}], "origin": "caller", "answer_state": "answered"}, {"kind": "announcement", "title": "פרסומת", "began_before": false, "goes_on_after": false, "lines": [{"first": 33, "last": 36}], "question": [], "circumstances": [], "answer": [], "origin": null, "answer_state": null}]}

Every item needs its lines.
