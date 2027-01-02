"""Fill in the answers that are known for certain and leave everything else blank."""

import contextlib
import logging
import re
import time
from dataclasses import dataclass
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import Protocol

from playwright.sync_api import ElementHandle, Error, FilePayload, Page

from job_copilot.automation.click_guard import (
    choose_option,
    close_list,
    open_list,
    press_choice,
    submissions_blocked,
    tick_for_user,
)
from job_copilot.automation.form_reader import Field, read_form
from job_copilot.automation.history_fields import begin_jobs, fill_jobs, job_fields, lacks_jobs
from job_copilot.automation.skill_fields import fill_skills, is_skills_field
from job_copilot.core.answers import AnswerBook, Unknown, is_closed, is_personal, is_unhelpful
from job_copilot.core.ranges import NUMBER, fits
from job_copilot.core.text import contains_phrase, normalise, without_accents

_LOG = logging.getLogger("job_copilot.login_steps")

ACTION_TIMEOUT_MS = 3000
LIST_WAIT_SECONDS = 3
PLACES_WAIT_SECONDS = 8  # looked up on a server while the user types
# Some sites read the uploaded resume and fill in fields themselves.
UPLOAD_WAIT_MS = 2000
READING_WAIT_SECONDS = 20
_READING = re.compile(
    r"\b(?:analy[sz]ing|parsing|reading|scanning|processing) (?:your |the )?(?:resume|cv)\b", re.I
)
SETTLE_MS = 300
MAX_ENTRIES = 300  # of a list, such as all countries
_DIAL_CODE = re.compile(r"\+\d{1,4}\b")
# The code that a phone field has already, or the country that stands beside it.
_SHOWN_COUNTRY = """el => {
  const flag = el.closest('.iti')?.querySelector('[class*=iti__selected]');
  return `${el.value} ${flag ? [flag.title, flag.ariaLabel, flag.innerText].join(' ') : ''}`;
}"""
_PHONE = re.compile(r"\b(?:phone|mobile|telephone|contact number|whatsapp)\b", re.I)


@dataclass
class FillResult:
    filled: list[Field]
    left: list[Field]
    # Not required, and of no use for the application.
    skipped: list[Field]


class Letter(Protocol):
    """A cover letter that is only written once a form asks for it. None if there is none."""

    def text(self) -> str | None: ...
    def pdf(self) -> Path | None: ...


def fill_form(
    page: Page,
    book: AnswerBook,
    company: str,
    resume: Path | None,
    letter: Letter | None = None,
    *,
    everything: bool = False,
) -> FillResult:
    """Answer what is known. Questions of no use stay empty, unless required or `everything`."""
    filled = []
    with submissions_blocked(page):
        # Upload first: a site that reads the resume may replace what was typed before.
        if resume:
            uploads = [f for f in read_form(page) if is_resume_upload(f) and not f.value]
            filled = [f for f in uploads if _upload(f, resume, book.full_name)]
            if filled:
                page.wait_for_timeout(UPLOAD_WAIT_MS)
                _wait_until_read(page)

        left: list[Field] = []
        done = {field.question for field in filled}
        filled += _fill_lists(page, book)
        every = read_form(page, with_locked=True)
        fields = [f for f in every if not f.is_locked]
        of_lists = [f for f in fields if is_in_list(f, every)] if book.jobs or book.skills else []
        left += [f for f in of_lists if f.required and not f.value]
        fields = [f for f in fields if f not in of_lists]
        # Only where the form tells them apart.
        is_marked = any(f.required for f in fields) and not everything
        skipped = [f for f in fields if is_marked and not f.required and _is_unhelpful(f)]
        fields = [f for f in fields if f not in skipped]
        for field in fields:
            if field.kind == "text" and _DIAL_CODE.fullmatch(field.value.strip()):
                field.value = ""  # "+31" is where a site expects its users, and no number yet
        dial_codes = _wrong_dial_codes(fields, book.dial_code)
        for field in dial_codes:
            is_right = _answer(field, [book.dial_code])
            field.value = book.dial_code if is_right else ""
            (filled if is_right else left).append(field)
        typed = [f for f in fields if not f.value and f.kind not in ("file", "checkbox")]
        book.prepare([f.question for f in typed], company)
        # Longer texts are in the user's own words, so there is nothing to work out. But some
        # forms give every question a large box.
        short = [f for f in typed if f.kind != "long_text" or is_closed(f.question)]
        book.work_out([Unknown(f.question, tuple(f.options)) for f in short], company)
        for field in fields:
            if field.value or field in left or (field.kind == "file" and field.question in done):
                continue
            answers = book.find(field.question, company)
            if not answers and letter and is_letter_field(field):
                if field.kind == "file":
                    pdf = letter.pdf()
                    uploaded = pdf and _upload(field, pdf, book.full_name, "Cover_Letter")
                    (filled if uploaded else left).append(field)
                    continue
                answers = [text] if (text := letter.text()) else []
            is_phone = field.kind == "text" and _PHONE.search(field.question)
            enter = partial(_enter_phone, dial_code=book.dial_code) if is_phone else _answer
            if answers and enter(field, answers):
                if not book.is_certain(field.question, company):
                    # A personal answer is not repeated in messages.
                    shown = "" if is_personal(field.question) else f": {answers[0]}"
                    field.to_check = f"{field.question}{shown}"
                filled.append(field)
            else:
                left.append(field)

        # Some sites clear what was not picked from their own list, so look again. An upload can
        # look empty although the site has taken the file.
        page.wait_for_timeout(SETTLE_MS)
        every = read_form(page, with_locked=True)
        if _enter_again(every, filled, book, company):
            page.wait_for_timeout(SETTLE_MS)
            every = read_form(page, with_locked=True)
        now = [f for f in every if not f.is_locked]
        listed = [f for f in now if is_in_list(f, every)] if of_lists else []
        blank = {f.question for f in now if not f.value and f.kind != "file" and f not in listed}
    left += [f for f in filled if f.question in blank]
    filled = [f for f in filled if f.question not in blank]
    return FillResult(filled, left, skipped)


def _enter_again(now: list[Field], filled: list[Field], book: AnswerBook, company: str) -> bool:
    """Once more what a site emptied while it drew the form anew. Returns whether there was any."""
    gone = {f.question for f in filled if f.kind == "text" and not _PHONE.search(f.question)}
    empty = [f for f in now if not f.value and not f.is_locked]
    again = [f for f in empty if f.question in gone and f.kind == "text"]
    # A job's date has no answer of its own, such as the end of the one the user still has.
    known = [(f, answers) for f in again if (answers := book.find(f.question, company))]
    return any([_answer(f, answers) for f, answers in known if not is_in_list(f, now)])


def _fill_lists(page: Page, book: AnswerBook) -> list[Field]:
    """The user's jobs and skills. Each only once, so that what the user changes there stays."""
    filled: list[Field] = []
    if book.jobs and "jobs" not in book.entered:
        if "first job" not in book.entered and begin_jobs(page):
            book.entered.add("first job")
        if done := fill_jobs(page, book.jobs):
            book.entered.add("jobs")
            filled += done
            count = len(job_fields(read_form(page, with_locked=True)))
            _LOG.info("%d of %d jobs are in the form", count, len(book.jobs))
            if lacks_jobs(page, book.jobs):
                book.entered.add("jobs to add")
    if book.skills:
        for field in read_form(page):
            if field.question not in book.entered and is_skills_field(field):
                book.entered.add(field.question)
                with contextlib.suppress(Error):  # covered or redrawn
                    if fill_skills(page, field, book.skills):
                        filled.append(field)
    return filled


def add_missing_jobs(page: Page, book: AnswerBook) -> bool:
    """Add the jobs that the form did not take before the user completed the one above them."""
    if "jobs to add" not in book.entered or not lacks_jobs(page, book.jobs):
        return False
    count = len(job_fields(read_form(page, with_locked=True)))
    with submissions_blocked(page):
        filled = fill_jobs(page, book.jobs, start=count)
    if filled and not lacks_jobs(page, book.jobs):
        book.entered.discard("jobs to add")
    return bool(filled)


def is_in_list(field: Field, fields: list[Field]) -> bool:
    """Whether it belongs to the list of jobs or skills, where no single answer is right.

    `fields` also has to have the locked ones: dates from a calendar tell that it is about a job.
    """
    jobs = [item for group in job_fields(fields) for item in group.fields.values()]
    return field in jobs or is_skills_field(field)


def _is_unhelpful(field: Field) -> bool:
    return field.kind != "file" and not field.value and is_unhelpful(field.question)


def _wait_until_read(page: Page) -> None:
    """What is typed while the site still reads the resume could be replaced."""
    deadline = time.monotonic() + READING_WAIT_SECONDS
    with contextlib.suppress(Error):
        while _READING.search(page.locator("body").inner_text()) and time.monotonic() < deadline:
            page.wait_for_timeout(SETTLE_MS)


def is_resume_upload(field: Field) -> bool:
    words = normalise(field.question)
    wanted = any(contains_phrase(words, name) for name in ("resume", "cv", "curriculum vitae"))
    return field.kind == "file" and wanted and not contains_phrase(words, "autofill")


def is_letter_field(field: Field) -> bool:
    words = normalise(field.question)
    named = any(contains_phrase(words, name) for name in ("cover letter", "covering letter"))
    return field.kind in ("long_text", "file") and named


def upload_file(pdf: Path, full_name: str, kind: str = "Resume") -> FilePayload:
    """The file under a neutral name: ours shows which company it was made for."""
    name = "_".join([*full_name.split(), f"{kind}.pdf"])
    return FilePayload(name=name, mimeType="application/pdf", buffer=pdf.read_bytes())


def _upload(field: Field, pdf: Path, full_name: str, kind: str = "Resume") -> bool:
    with contextlib.suppress(Error):
        payload = upload_file(pdf, full_name, kind)
        field.element.set_input_files(payload, timeout=ACTION_TIMEOUT_MS)
        return True
    return False


def _wrong_dial_codes(fields: list[Field], own: str) -> list[Field]:
    """Lists beside an empty phone number that show the code of another country."""
    lists = [
        field
        for field, following in pairwise(fields)
        if field.kind in ("select", "combobox", "list")
        and _PHONE.search(following.question)
        and not following.value
    ]
    shown = [(field, _DIAL_CODE.search(field.value)) for field in lists]
    return [field for field, code in shown if own and code and code[0] != own]


def _enter_phone(field: Field, answers: list[str], dial_code: str) -> bool:
    """In the way the field takes it: with the country code, or without where a list has that."""
    number = answers[0].removeprefix(dial_code).strip(" -")
    international = f"{dial_code} {number}"
    shown = ""
    with contextlib.suppress(Error):
        shown = field.element.evaluate(_SHOWN_COUNTRY)
    code = _DIAL_CODE.search(shown)
    if dial_code and code and (code[0] != dial_code or shown.strip() == dial_code):
        return _answer(field, [international])
    if not _answer(field, answers):
        return number != answers[0] and _answer(field, [number])
    with contextlib.suppress(Error):
        taken = field.element.input_value()
        if number != answers[0] and "+" not in taken:  # the code would now be there twice
            return _answer(field, [number])
        if dial_code and taken.startswith("+") and not taken.startswith(dial_code):
            return _answer(field, [international])  # Teamtailor adds the employer's code
    return True


def enter_as_typed(field: Field, answer: str) -> bool:
    """Enter what the user typed for this very field. Returns whether the site took it."""
    if field.kind == "checkbox":
        with contextlib.suppress(Error):
            return tick_for_user(field.element)
        return False
    return _answer(field, [answer])


def offered_entries(field: Field, typed: str = "") -> list[str]:
    """What a list offers for a text, or else all that it shows. Nothing is picked."""
    entries: list[str] = []
    with contextlib.suppress(Error):
        field.frame.wait_for_timeout(SETTLE_MS)  # it may just be closing
        open_list(field.element)
        if field.kind == "list":
            entries = _shown_entries(field)
            close_list(field.element)
        else:
            for text in dict.fromkeys((typed, "")):
                field.element.fill(text, timeout=ACTION_TIMEOUT_MS)
                if entries := _shown_entries(field):
                    break
            field.element.fill("", timeout=ACTION_TIMEOUT_MS)
            field.element.evaluate("el => el.blur()")
    return entries


def _shown_entries(field: Field) -> list[str]:
    deadline = time.monotonic() + LIST_WAIT_SECONDS
    while time.monotonic() < deadline:
        field.frame.wait_for_timeout(SETTLE_MS)
        shown = [option for option in _open_options(field) if option.is_visible()]
        if texts := [text for o in shown if (text := " ".join(o.inner_text().split()))]:
            return list(dict.fromkeys(texts))[:MAX_ENTRIES]
    return []


def _answer(field: Field, answers: list[str]) -> bool:
    # A field that is covered or redrawn meanwhile is left to the user.
    with contextlib.suppress(Error):
        return _enter(field, answers)
    return False


def _enter(field: Field, answers: list[str]) -> bool:
    element = field.element
    if field.kind in ("text", "long_text"):
        answer = answers[0]
        if field.kind == "long_text":  # room for "1 year" and not only "1"
            answer = next((a for a in answers if not a.isdigit()), answer)
        element.fill(answer, timeout=ACTION_TIMEOUT_MS)
        # Leave the field, as a user would, because that is when a site checks it.
        element.evaluate("el => el.blur()")
        value = element.input_value()
        if len(value) < len(answer) and answer.startswith(value):  # it was cut off
            element.fill("", timeout=ACTION_TIMEOUT_MS)
            return False
        return bool(value)
    if field.kind == "select":
        choice = _match(answers, field.options, field.question)
        if choice is None:
            return False
        element.select_option(label=field.options[choice], timeout=ACTION_TIMEOUT_MS)
        return True
    if field.kind in ("radio", "buttons"):
        choice = _match(answers, field.options, field.question)
        if choice is None:
            return False
        if field.kind == "radio":
            _radio(element, choice).check(timeout=ACTION_TIMEOUT_MS)
        else:
            press_choice(_neighbour(element, choice))
        return True
    if field.kind in ("combobox", "list"):
        return any(_pick_from_list(field, answer) for answer in answers)
    # Checkboxes are nearly always consent, and other uploads need the user's choice.
    return False


# Forms word the same choice differently.
_SAME_CHOICE = (
    re.compile(r"male|man|boy|m"),
    re.compile(r"female|woman|girl|f"),
    re.compile(
        r"(?:i )?(?:prefer|choose|decline|(?:do not|don t) (?:want|wish))(?: not)? to"
        r" (?:say|answer|disclose|specify|self identify|provide)(?: this| it)?"
        r"|not specified|rather not say"
    ),
)


def _match(answers: list[str], options: list[str], question: str = "") -> int | None:
    names = [without_accents(option) for option in options]
    wanted = [without_accents(answer) for answer in answers]
    for answer in wanted:
        if names.count(answer) == 1:
            return names.index(answer)
    for answer in wanted:
        alike = [n for n, name in enumerate(names) if _is_same_choice(answer, name)]
        if len(alike) == 1:
            return alike[0]
    if codes := [answer for answer in wanted if _DIAL_CODE.fullmatch(answer)]:
        same = [n for n, name in enumerate(names) if codes[0] in name.split()]
        return same[0] if len(same) == 1 else None
    if len(options) > 1 and all(NUMBER.search(option) for option in options):
        ranges = tuple(options)
        for answer in answers:
            # "1" is in "1-3 years", if the other choices are clearly different.
            if NUMBER.search(answer):
                inside = [n for n, o in enumerate(options) if fits(o, question, answer, ranges)]
                return inside[0] if len(inside) == 1 else None
    return None


def _is_same_choice(one: str, other: str) -> bool:
    """Whether two choices mean the same, such as "Yes" and "Yes, I am willing to relocate"."""
    words = (one.split(" ")[0], other.split(" ")[0])
    if words[0] == words[1] and words[0] in ("yes", "no"):
        return words[0] in (one, other)
    return any(same.fullmatch(one) and same.fullmatch(other) for same in _SAME_CHOICE)


def _radio(first: ElementHandle, index: int) -> ElementHandle:
    handle = first.evaluate_handle(
        """(el, index) => {
          const choice = [...el.getRootNode().querySelectorAll('input[type=radio]')]
            .filter(other => other.name === el.name && other.form === el.form)[index];
          // One without any size is drawn by its label.
          return choice?.getBoundingClientRect().width ? choice : choice?.labels[0] || choice;
        }""",
        index,
    ).as_element()
    if handle is None:
        raise Error("The choice disappeared")
    return handle


def _neighbour(first: ElementHandle, index: int) -> ElementHandle:
    button = first.evaluate_handle(
        """(el, index) => [...el.parentElement.children]
          .filter(e => e.matches('button[aria-pressed]'))[index]""",
        index,
    ).as_element()
    if button is None:
        raise Error("The choice disappeared")
    return button


def _pick_from_list(field: Field, answer: str) -> bool:
    """Open a list, type into it if it can be searched, and choose the one entry that fits."""
    element, wanted = field.element, without_accents(answer)
    open_list(element)
    if field.kind == "combobox":
        element.fill(answer, timeout=ACTION_TIMEOUT_MS)
    finds_places = element.evaluate("el => el.matches('.location-input')")
    wait = PLACES_WAIT_SECONDS if finds_places else LIST_WAIT_SECONDS
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        shown = [option for option in _open_options(field) if option.is_visible()]
        texts = [option.inner_text() for option in shown]
        options = dict(zip(map(without_accents, texts), shown, strict=True))
        close = [name for name in options if f"{name} ".startswith(f"{wanted} ")]
        if len(close) > 1:  # "Pune, Maharashtra, India" is Pune, and "Pune Purwa, India" is not
            exact = {
                without_accents(t) for t in texts if without_accents(t.split(",")[0]) == wanted
            }
            close = [name for name in close if name in exact] or close
        if wanted.startswith("+"):  # a country, by its phone code
            close = [name for name in options if wanted in name.split()]
        if not close and (index := _match([answer], texts, field.question)) is not None:
            close = [without_accents(texts[index])]
        if name := wanted if wanted in options else close[0] if len(close) == 1 else None:
            with contextlib.suppress(Error):  # drawn anew just now, so look again
                choose_option(options[name])
                return True
        if len(close) > 1:
            break
        field.frame.wait_for_timeout(100)
    if field.kind == "list":
        close_list(element)
        return False
    element.fill("", timeout=ACTION_TIMEOUT_MS)
    element.evaluate("el => el.blur()")
    return False


def _open_options(field: Field) -> list[ElementHandle]:
    list_id = field.element.evaluate(
        "el => el.getAttribute('aria-controls') || el.getAttribute('aria-owns')"
    )
    scope = f'[id="{list_id}"] ' if list_id and '"' not in list_id else ""
    wanted = f"{scope}[role=option]" if scope else "[role=option], .dropdown-location"
    return field.frame.locator(wanted).element_handles()
