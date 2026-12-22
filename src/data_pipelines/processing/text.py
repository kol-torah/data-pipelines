"""Hebrew text cleanup for transcripts and comparisons."""

import re
import unicodedata

# Direction marks and embeddings. ivrit.ai's Whisper emits U+202B (right-to-left
# embedding) at the start of many segments, learned from its training subtitles. They are
# invisible, and they break equality and search, so stored text never has them.
_BIDI_CONTROLS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")

# Niqqud and cantillation marks.
_POINTS = re.compile("[\u0591-\u05c7]")
_GERESH = str.maketrans({"\u05f3": "'", "`": "'", "\u2019": "'", "\u05f4": '"', "\u201c": '"', "\u201d": '"'})
_NOT_WORD = re.compile(r"[^\w'\"]+")


def clean(text: str) -> str:
    """Transcript text as stored: no direction controls, single spaces."""
    return " ".join(_BIDI_CONTROLS.sub("", text).split())


def words(text: str) -> list[str]:
    """Normalised words for comparing texts: no niqqud, one geresh and one gershayim,
    no punctuation, lower case (for Latin)."""
    text = unicodedata.normalize("NFC", _BIDI_CONTROLS.sub("", text))
    text = _POINTS.sub("", text).translate(_GERESH).lower()
    return [w.strip("'\"") for w in _NOT_WORD.split(text) if w.strip("'\"")]


def comparable_words(text: str) -> list[str]:
    """`words`, for comparing models: without gershayim, which one model writes and
    another doesn't, and with a maqaf taken as a space."""
    return [w.replace('"', "").replace("'", "") for w in words(text.replace("\u05be", " "))]
