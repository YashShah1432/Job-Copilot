"""Text comparison helpers."""

import re
import unicodedata


def normalise(text: str) -> str:
    """Lower-case words separated by single spaces, ignoring punctuation."""
    text = unicodedata.normalize("NFKC", text).casefold()
    # Keep + and # so that C, C++ and C# stay different.
    return " ".join(re.sub(r"[^\w+#]+", " ", text).split())


def contains_phrase(text: str, phrase: str) -> bool:
    """Whether normalised `text` contains normalised `phrase` as whole words."""
    return bool(phrase) and f" {phrase} " in f" {text} "
