"""Notice that the user has sent an application, from what the page shows afterwards.

Only reads. A page counts as a confirmation if it says so in words or in its address, did not do
so before, and no longer shows the form.
"""

import contextlib
import re
from collections.abc import Iterator
from urllib.parse import urlsplit

from playwright.sync_api import Error, Page

from job_copilot.automation.form_reader import read_form
from job_copilot.core.text import plain

_SAYS_SENT = re.compile(
    r"\b(?:thank you|thanks) for (?:applying|(?:submitting )?your application)\b"
    r"|\bapplication (?:has been |was )?(?:successfully )?(?:submitted|sent|received)\b"
    r"|\b(?:received|submitted) your application\b"
    r"|\bsuccessfully (?:applied|submitted|registered)\b"
    r"|\b(?:applied|submitted|registered) successfully\b"
    r"|\byou(?:'ve| have) applied\b",
    re.IGNORECASE,
)
# "Once your application has been submitted, ..." and "Your application was not submitted".
_NOT_YET = re.compile(
    r"\b(?:once|after|when|if|until|unless|before|not|cannot|can't|unable|will|would|please|every"
    r"|any|all)\b",
    re.IGNORECASE,
)
_SENT_ADDRESS = re.compile(
    r"/(?:confirmation|thanks|thank[-_]you|post-apply|application-submitted)/?$"
    r"|/completed/application/?$|/saveApply$",
    re.IGNORECASE,
)
_MAX_TEXT = 30_000


class SentCheck:
    """Compares a page with how it was when this was made."""

    def __init__(self, page: Page) -> None:
        self._page = page
        self._questions = _questions(page)
        self._before = set(_confirmations(page))

    def is_sent(self) -> bool:
        """Whether the application on this page was sent since. Never raises."""
        try:
            new = set(_confirmations(self._page)) - self._before
            if not new:
                return False
            shown = _questions(self._page)
        except Error:  # closed, or between two pages
            return False
        # A form that is still there was not sent, whatever else the page says.
        return not self._questions or len(self._questions & shown) * 2 < len(self._questions)


def _questions(page: Page) -> set[str]:
    with contextlib.suppress(Error):
        return {f.question for f in read_form(page)}
    return set()


def _confirmations(page: Page) -> Iterator[str]:
    if _SENT_ADDRESS.search(urlsplit(page.url).path):
        yield page.url
    for frame in page.frames:
        with contextlib.suppress(Error):
            text = frame.evaluate(
                "max => (document.body?.innerText ?? '').slice(0, max)", _MAX_TEXT
            )
            for sentence in re.split(r"[.!?\n]+", text):
                sentence = plain(sentence.replace("\u2019", "'"))
                if _SAYS_SENT.search(sentence) and not _NOT_YET.search(sentence):
                    yield sentence
