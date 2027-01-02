"""Text comparison helpers."""

import html
import re
import unicodedata
from functools import lru_cache
from html.parser import HTMLParser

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


def plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def shortened(text: str, length: int) -> str:
    """On one line, and cut between two words if it is too long."""
    text = " ".join(text.split())
    if len(text) <= length:
        return text
    return f"{text[:length].rsplit(' ', 1)[0].rstrip(' ,;:.')}\u2026"[:length]


@lru_cache(maxsize=2048)  # the same descriptions and skills are compared again and again
def normalise(text: str) -> str:
    """Lower-case words separated by single spaces, ignoring punctuation."""
    text = unicodedata.normalize("NFKC", text).casefold()
    # Keep + and # so that C, C++ and C# stay different.
    return " ".join(re.sub(r"[^\w+#]+", " ", text).split())


def without_accents(text: str) -> str:
    """Normalised text in which "Mah\u0101r\u0101shtra" and "Maharashtra" are the same."""
    letters = unicodedata.normalize("NFD", normalise(text))
    return unicodedata.normalize("NFC", re.sub("[\u0300-\u036f]", "", letters))


def contains_phrase(text: str, phrase: str) -> bool:
    """Whether normalised `text` contains normalised `phrase` as whole words."""
    return bool(phrase) and f" {phrase} " in f" {text} "


class _TextParser(HTMLParser):
    _BREAKS = frozenset(("br", "p", "div", "li", "ul", "ol", "tr", "h1", "h2", "h3", "h4"))

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._is_code = False

    def handle_starttag(self, tag: str, attrs: object) -> None:
        self._is_code = tag in ("style", "script")
        if tag in self._BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        self.handle_starttag("" if tag in ("style", "script") else tag, None)

    def handle_data(self, data: str) -> None:
        if not self._is_code:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    """The words of a page or description, one line per paragraph."""
    if re.search(r"&lt;/?\w+", markup):  # LinkedIn encodes its text twice
        markup = html.unescape(markup)
    parser = _TextParser()
    parser.feed(markup)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)
