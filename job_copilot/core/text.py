"""Text comparison helpers."""

import re
import unicodedata

_PLAIN = str.maketrans(
    {
        **dict.fromkeys("\u2010\u2011\u2212", "-"),
        **dict.fromkeys("\u00a0\u2007\u2009\u202f", " "),
        **dict.fromkeys("\u00ad\u200b\u200c\u200d\u2060\ufeff"),
    }
)


def plain(text: str) -> str:
    """Replace look-alike hyphens and spaces, which AI models often write, with ordinary ones."""
    text = " ".join(text.translate(_PLAIN).split())
    return re.sub(r"(?<=\d) %", "%", text)


def normalise(text: str) -> str:
    """Lower-case words separated by single spaces, ignoring punctuation."""
    text = unicodedata.normalize("NFKC", text).casefold()
    # Keep + and # so that C, C++ and C# stay different.
    return " ".join(re.sub(r"[^\w+#]+", " ", text).split())


def contains_phrase(text: str, phrase: str) -> bool:
    """Whether normalised `text` contains normalised `phrase` as whole words."""
    return bool(phrase) and f" {phrase} " in f" {text} "
