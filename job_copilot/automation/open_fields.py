"""The questions of a form that are still open, for answering them away from its browser window.

What the user types there is entered by the code that fills in forms. Nothing here sends one.
"""

import contextlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from playwright.sync_api import Error, Page

from job_copilot.automation.click_guard import submissions_blocked
from job_copilot.automation.form_filler import enter_as_typed, offered_entries
from job_copilot.automation.form_reader import Field, read_form
from job_copilot.core.answers import is_unhelpful

_NOT_IN_LIST = "The form's list has no such entry."
_NOT_TAKEN = "The form did not take that. Try it in another way."
_NEEDS_LAPTOP = "A file can only be chosen on the laptop."


def unanswered(page: Page) -> list[Field]:
    """What a form still asks, without the optional questions that are of no use."""
    fields = read_form(page)
    return [f for f in fields if not f.value and (f.required or not is_unhelpful(f.question))]


@dataclass
class _Open:
    page: Page
    form: str
    asked: Field
    note: str = ""
    entries: list[str] = field(default_factory=list)  # of a list that opens only when it is used


class OpenFields:
    """Used by the thread that has the browser."""

    def __init__(self, page: Page, fields: Iterable[Field]) -> None:
        """The questions of one step. Once they are answered, the application goes on."""
        self._pages: list[tuple[Page, str]] = []
        self._open = [_Open(page, "", f) for f in fields]
        self._look_up()

    @classmethod
    def of_pages(cls, pages: Iterable[tuple[Page, str]]) -> "OpenFields":
        """All that is open in these forms, each with a name. The user says when they are done."""
        every = cls.__new__(cls)
        every._pages, every._open = list(pages), []
        every._read_again()
        return every

    def shown(self) -> list[dict[str, Any]]:
        """For the dashboard. The place in this list is the number to answer with."""
        return [
            {
                "form": item.form,
                "question": item.asked.question or "A field without a label",
                "kind": _kind(item),
                "options": item.asked.options or item.entries,
                "number": item.asked.number,
                "required": item.asked.required,
                "note": _NEEDS_LAPTOP if item.asked.kind == "file" else item.note,
            }
            for item in self._open
        ]

    def enter(self, answers: Mapping[int, str]) -> bool:
        """Type the answers into the browser. Returns whether the application can go on."""
        failed = False
        for number, answer in answers.items():
            if not 0 <= number < len(self._open) or not answer.strip():
                continue
            item = self._open[number]
            with contextlib.suppress(Error):  # the page changed meanwhile
                if _enter(item, answer.strip()):
                    item.asked.value = answer
                    continue
            failed, item.note = True, item.note or _NOT_TAKEN
        if self._pages:
            self._read_again()
            return False
        self._open = [item for item in self._open if not item.asked.value]
        return not failed and not any(item.asked.required for item in self._open)

    def _read_again(self) -> None:
        """An answer can lead to more questions. What went wrong before is still said."""
        before = {(item.form, item.asked.question): item for item in self._open}
        self._open = []
        for page, form in self._pages:
            fields: list[Field] = []
            with contextlib.suppress(Error):  # closed, or between two pages
                fields = unanswered(page)
            for asked in fields:
                known = before.get((form, asked.question))
                item = _Open(page, form, asked)
                if known:
                    item.note, item.entries = known.note, known.entries
                self._open.append(item)
        self._look_up()

    def _look_up(self) -> None:
        for item in self._open:
            if item.asked.kind == "list" and not item.entries:
                with contextlib.suppress(Error), submissions_blocked(item.page):
                    item.entries = offered_entries(item.asked)


def _enter(item: _Open, answer: str) -> bool:
    item.note = ""
    if not item.asked.element.evaluate("el => el.isConnected"):  # the site drew it anew
        same = [f for f in read_form(item.page) if f.question == item.asked.question]
        if len(same) != 1:
            return False
        item.asked = same[0]
    with submissions_blocked(item.page):
        if enter_as_typed(item.asked, answer):
            return True
        if item.asked.kind in ("combobox", "list"):
            item.note = _NOT_IN_LIST
            item.entries = offered_entries(item.asked, answer) or item.entries
    return False


def _kind(item: _Open) -> str:
    kind = item.asked.kind
    if kind in ("select", "radio", "buttons") or item.entries:
        return "choice"
    return kind if kind in ("long_text", "checkbox", "file") else "text"


def open_fields(pages: Iterable[tuple[Page, str]]) -> OpenFields | None:
    """Like `OpenFields.of_pages`, or None if nothing is open."""
    every = OpenFields.of_pages(pages)
    return every if every.shown() else None
