"""The part of a form that asks for the jobs somebody had, with a group of fields for each.

The newest job comes first. Sites that read the resume themselves often get the order wrong or know
an old profile, so what they filled in is replaced where it is about the user's own jobs.
"""

import contextlib
import re
import time
from dataclasses import dataclass, field

from playwright.sync_api import ElementHandle, Error, Page

from job_copilot.automation.click_guard import (
    add_job,
    can_add_job,
    choose_option,
    close_calendar,
    open_calendar,
    open_list,
    press_in_calendar,
    set_works_there,
)
from job_copilot.automation.form_reader import Field, read_form
from job_copilot.core.history import Month, PastJob, is_same_company
from job_copilot.core.text import normalise

ACTION_TIMEOUT_MS = 3000
LIST_WAIT_SECONDS = 5  # companies are looked up on a server
EMPTY_WAIT_SECONDS = 2.5  # many lists show nothing at all if they know no such company
PAUSE_MS = 150
REDRAW_MS = 400
MAX_JOBS = 6

_NUMBER = r"(?: \d{1,2})?"
_PARTS = {
    "title": r"(?:(?:job|position|role|work|your) )?(?:title|designation|position|role)"
    r"(?: (?:held|name))?",
    "other": r"(?:please )?(?:specify|enter|type|provide)(?: the| your)?(?: other)?"
    r"(?: (?:company|employer|organi[sz]ation))?(?: name)?"
    r"|other (?:company|employer|organi[sz]ation)(?: name)?",
    "company": r"(?:name of (?:the |your )?)?(?:previous |past |current )?(?:company|employer"
    r"|organi[sz]ation)(?: name)?(?: select others if your company is not listed)?",
    "current": r"(?:i |you )?(?:currently|still|presently) (?:work|working|employed)(?: .*)?"
    r"|(?:this is )?(?:my |your )?(?:current|present)(?: (?:job|employer|employment|role|position"
    r"|company))?|(?:till|to) (?:date|now|present)",
    "start_month": r"(?:start|from|joining)(?: date)? month|month (?:from|started)",
    "start_year": r"(?:start|from|joining)(?: date)? year|year (?:from|started)",
    "end_month": r"(?:end|to|leaving)(?: date)? month|month (?:to|ended)",
    "end_year": r"(?:end|to|leaving)(?: date)? year|year (?:to|ended)",
    "start": r"(?:from|start|starting|joining|employed from|date of joining|date joined)(?: date)?"
    r"(?: (?:mm|dd|yyyy|month|year)[a-z ]*)?",
    "end": r"(?:to|end|ending|leaving|employed (?:to|until)|date of (?:leaving|exit)|last working"
    r"|until|till)(?: (?:date|day))?(?: (?:mm|dd|yyyy|month|year)[a-z ]*)?",
    "points": r"(?:(?:role|job|work|position) )?(?:description|responsibilit(?:y|ies)|duties"
    r"|summary|details|achievements)(?: (?:and|of) .*)?",
    "month": r"month|mm",
    "year": r"year|yyyy",
}
_ROLES = {name: re.compile(f"(?:{pattern}){_NUMBER}") for name, pattern in _PARTS.items()}
_DATE_FORMAT = re.compile(r"\b(?:mmm+|mm|dd|yyyy|yy)(?:[ /.\-,]+(?:mmm+|mm|dd|yyyy|yy)){1,2}\b")
_SHOWN_FORMAT = """el => [el.placeholder, el.getAttribute('data-format'),
  el.getAttribute('format')].filter(Boolean).join(' ')"""
_IS_INVALID = """el => el.matches(':invalid, [aria-invalid=true], .ng-invalid.ng-dirty')"""
_LIST_OF = """el => el.getAttribute('aria-controls') || el.getAttribute('aria-owns') || ''"""
_CALENDAR_BUTTON = """el => {
  for (let box = el.parentElement, n = 0; box && n < 3; box = box.parentElement, n++) {
    const button = [...box.querySelectorAll('button')].find(b =>
      /calendar|date/i.test(`${b.getAttribute('aria-label') || ''} ${b.className}`));
    if (button) return button;
  }
  return null;
}"""


@dataclass
class JobFields:
    """The fields for one job, by what they ask for."""

    fields: dict[str, Field] = field(default_factory=dict)

    def value(self, name: str) -> str:
        return self.fields[name].value if name in self.fields else ""

    @property
    def company(self) -> str:
        """The name, also where the list only says "Others". That alone is no name."""
        listed = self.value("company")
        return self.value("other") or ("" if _is_others(listed) else listed)

    @property
    def is_empty(self) -> bool:
        return not any(f.value for name, f in self.fields.items() if name != "current")


def job_fields(fields: list[Field]) -> list[JobFields]:
    """The groups of fields that each ask for one job, in page order."""
    groups: list[JobFields] = []
    group = JobFields()
    for item in fields:
        role = _role(item, group)
        if role is None:
            continue
        begins = role in ("title", "company") and role in group.fields
        if begins:
            groups.append(group)
            group = JobFields()
        group.fields.setdefault(role, item)
    groups.append(group)
    return [group for group in groups if _is_job(group)]


def _role(item: Field, group: JobFields) -> str | None:
    """What a field asks for within a job. None for everything else."""
    words = normalise(item.question)
    name = next((name for name, role in _ROLES.items() if role.fullmatch(words)), None)
    if item.kind == "checkbox":
        return "current" if name == "current" else None
    if item.kind == "file" or name == "current":
        return None
    if name in ("month", "year"):  # Workday only says that much, first for the start
        return f"start_{name}" if f"start_{name}" not in group.fields else f"end_{name}"
    return name


def _is_job(group: JobFields) -> bool:
    """Not a reference or a school, which have a name and a title but no such dates."""
    has_dates = any(name.startswith(("start", "current")) for name in group.fields)
    return {"title", "company"} <= group.fields.keys() and has_dates


def begin_jobs(page: Page) -> bool:
    """Open the first group where a part for jobs is still empty. Returns whether it was tried."""
    if job_fields(read_form(page, with_locked=True)) or not add_job(page, is_first=True):
        return False
    _wait_for_group(page, 0)
    return True


def lacks_jobs(page: Page, jobs: list[PastJob]) -> bool:
    """Whether there is room for more of the jobs, such as after a button that was still off."""
    groups = job_fields(read_form(page, with_locked=True))
    has_room = 0 < len(groups) < min(len(jobs), MAX_JOBS)
    return has_room and all(_may_replace(g, jobs) for g in groups) and can_add_job(page)


def fill_jobs(page: Page, jobs: list[PastJob], start: int = 0) -> list[Field]:
    """Fill in the jobs, the newest first. Returns the fields that were filled.

    A group with a company that is not the user's stays, since somebody wrote it there on purpose.
    With `start`, so do the groups before it.
    """
    filled: list[Field] = []
    groups = job_fields(read_form(page, with_locked=True))
    if not groups:
        return filled
    for number, job in list(enumerate(jobs[:MAX_JOBS]))[start:]:
        if number >= len(groups):
            if not add_job(page) or not _wait_for_group(page, len(groups)):
                break
            groups = job_fields(read_form(page, with_locked=True))
            if number >= len(groups):
                break
        if not _may_replace(groups[number], jobs):
            break
        filled += _fill_job(page, number, job)
        groups = job_fields(read_form(page, with_locked=True))
    return filled


def _wait_for_group(page: Page, before: int) -> bool:
    deadline = time.monotonic() + ACTION_TIMEOUT_MS / 1000
    while time.monotonic() < deadline:
        page.wait_for_timeout(PAUSE_MS)
        if len(job_fields(read_form(page, with_locked=True))) > before:
            return True
    return False


def _may_replace(group: JobFields, jobs: list[PastJob]) -> bool:
    return not group.company or any(is_same_company(group.company, job.company) for job in jobs)


def _fill_job(page: Page, number: int, job: PastJob) -> list[Field]:
    """Ticking a box or picking a company can change the fields, so each is looked up anew."""
    filled: list[Field] = []

    def now(name: str) -> Field | None:
        groups = job_fields(read_form(page, with_locked=True))
        return groups[number].fields.get(name) if number < len(groups) else None

    def enter(name: str, answer: str, *others: str) -> None:
        item = now(name)
        if item is None or _is_right(item, answer, *others):
            return
        with contextlib.suppress(Error):  # covered or redrawn, which the user then sees
            if _put(page, item, [answer, *others]):
                filled.append(item)

    title, short = job.title, re.split(r" - ", job.title)[0]
    enter("title", title, title.replace(" - ", " "), short)
    if (box := now("current")) and (box.value == "yes") != job.is_current:
        with contextlib.suppress(Error):
            set_works_there(box.element, box.question, is_true=job.is_current)
            page.wait_for_timeout(REDRAW_MS)  # the end date comes or goes
    if (item := now("company")) and not (
        is_same_company(item.value, job.company) or is_same_company(_other_name(now), job.company)
    ):
        if not (_is_others(item.value) and now("other")):
            with contextlib.suppress(Error):
                if _enter_company(page, item, job.company):
                    filled.append(item)
            page.wait_for_timeout(REDRAW_MS)
        if other := now("other"):
            with contextlib.suppress(Error):
                if _enter_other(page, other, job.company):
                    filled.append(other)
    for when, name in ((job.start, "start"), (job.end, "end")):
        if when is None:
            continue
        enter(f"{name}_month", f"{when.month:02}", when.name, when.name[:3], str(when.month))
        enter(f"{name}_year", str(when.year))
        item = now(name)
        if item and not _shows(item, when):
            with contextlib.suppress(Error):
                if _enter_month(page, item, when, is_end=name == "end"):
                    filled.append(item)
    if (item := now("points")) and job.points:
        enter("points", "\n".join(f"\u2022 {point}" for point in job.points))
    return filled


def _is_others(company: str) -> bool:
    return normalise(company) in ("other", "others")


def _other_name(now: object) -> str:
    item = now("other") if callable(now) else None
    return item.value if isinstance(item, Field) else ""


def _is_right(item: Field, *answers: str) -> bool:
    return normalise(item.value) in map(normalise, answers)


def _put(page: Page, item: Field, answers: list[str]) -> bool:
    """Type the first answer that the field takes, or pick it from its list."""
    element = item.element
    if item.kind == "select":
        names = {normalise(option): option for option in item.options}
        for answer in answers:
            if option := names.get(normalise(answer)):
                element.select_option(label=option, timeout=ACTION_TIMEOUT_MS)
                return True
        return False
    if item.kind == "combobox":
        return any(_pick(page, item, answer, [answer]) for answer in answers)
    if item.is_locked:
        return False
    for answer in answers:
        element.fill(answer, timeout=ACTION_TIMEOUT_MS)
        element.evaluate("el => el.blur()")
        page.wait_for_timeout(PAUSE_MS)
        if element.input_value() and not element.evaluate(_IS_INVALID):
            return True
    return bool(element.input_value())


def _enter_company(page: Page, item: Field, company: str) -> bool:
    if item.kind != "combobox":
        return _put(page, item, [company])
    short = re.sub(r"\b(?:pvt|private|ltd|limited|inc|llp|corp)\b\.?", " ", company, flags=re.I)
    words = " ".join(short.split())
    searched = dict.fromkeys([words, words.split()[0]])  # the rest would find no more
    for text in searched:
        if len(text) > 2 and _pick(page, item, text, [company, words]):
            return True
    if any(_pick(page, item, text, [text]) for text in ("Others", "Other")):
        return True
    with contextlib.suppress(Error):  # some lists only make suggestions
        item.element.fill(company, timeout=ACTION_TIMEOUT_MS)
        item.element.evaluate("el => el.blur()")
        page.wait_for_timeout(REDRAW_MS)
        return bool(item.element.input_value()) and not item.element.evaluate(_IS_INVALID)
    return False


def _enter_other(page: Page, item: Field, company: str) -> bool:
    """The name of a company that is not in the list.

    On Accenture's form this field searches the list too, although the name cannot be there.
    """
    if item.kind != "combobox":
        return _put(page, item, [company])
    if _pick(page, item, company, [company], keeps_text=True):
        return True
    page.wait_for_timeout(REDRAW_MS)  # some check the name on their server
    return bool(item.element.input_value())


def _pick(
    page: Page, item: Field, text: str, accepted: list[str], *, keeps_text: bool = False
) -> bool:
    """Search a list for the text, and choose the one entry that is the same.

    Without one, the field is empty again, or keeps the text if that is an answer too.
    """
    element = item.element
    open_list(element)
    element.fill("", timeout=ACTION_TIMEOUT_MS)
    element.type(text, delay=20, timeout=ACTION_TIMEOUT_MS * 3)
    wanted = {normalise(name) for name in accepted}
    start = time.monotonic()
    seen = ""
    while (passed := time.monotonic() - start) < LIST_WAIT_SECONDS:
        page.wait_for_timeout(PAUSE_MS * 2)
        shown = [(option, normalise(option.inner_text())) for option in _options(item)]
        for option, name in shown:
            if name in wanted or any(is_same_company(name, other) for other in accepted[:1]):
                with contextlib.suppress(Error):  # drawn anew just now, so look again
                    choose_option(option)
                    return True
        names = "|".join(name for _, name in shown)
        if names == seen and (shown or passed > EMPTY_WAIT_SECONDS):  # complete, without it
            break
        seen = names
    if not keeps_text:
        element.fill("", timeout=ACTION_TIMEOUT_MS)
    element.evaluate("el => el.blur()")
    return False


def _options(item: Field) -> list[ElementHandle]:
    list_id = item.element.evaluate(_LIST_OF)
    scope = f'[id="{list_id}"] ' if list_id and '"' not in list_id else ""
    found = item.frame.locator(f"{scope}[role=option]").element_handles()
    return [option for option in found if option.is_visible()]


def _shows(item: Field, when: Month) -> bool:
    """Whether a date field already has this month, in whatever way it writes it."""
    words = normalise(item.value)
    numbers = [int(number) for number in re.findall(r"\d+", words)]
    named = when.name[:3].casefold() in words
    return when.year in numbers and (named or when.month in numbers)


def _enter_month(page: Page, item: Field, when: Month, *, is_end: bool) -> bool:
    element = item.element
    kind = element.evaluate("el => el.type")
    # Without a day on the resume, the first or last of the month is what people write.
    day = (30 if when.month in (4, 6, 9, 11) else 28 if when.month == 2 else 31) if is_end else 1
    if kind == "month":
        element.fill(f"{when.year}-{when.month:02}", timeout=ACTION_TIMEOUT_MS)
        return bool(element.input_value())
    if kind == "date":
        element.fill(f"{when.year}-{when.month:02}-{day:02}", timeout=ACTION_TIMEOUT_MS)
        return bool(element.input_value())
    if item.is_locked:
        return _pick_in_calendar(page, item, when)
    if item.kind in ("select", "combobox"):
        name = when.name
        return _put(page, item, [f"{name} {when.year}", f"{name[:3]} {when.year}"])
    shown = f"{element.evaluate(_SHOWN_FORMAT)} {item.question}".casefold()
    text = f"{when.month:02}/{when.year}"
    if wanted := _DATE_FORMAT.search(shown):
        text = wanted[0].replace("yyyy", str(when.year)).replace("yy", f"{when.year % 100:02}")
        text = text.replace("mmmm", when.name).replace("mmm", when.name[:3])
        text = text.replace("dd", f"{day:02}").replace("mm", f"{when.month:02}")
    return _put(page, item, [text])


def _pick_in_calendar(page: Page, item: Field, when: Month) -> bool:
    """A calendar of Angular Material that wants a year and then a month."""
    opener = item.element.evaluate_handle(_CALENDAR_BUTTON).as_element() or item.element
    with contextlib.suppress(Error):  # the site may open it from the field itself
        open_calendar(opener)
    calendar = page.locator("mat-calendar, .mat-calendar").last
    calendar.wait_for(state="visible", timeout=ACTION_TIMEOUT_MS)
    for wanted in (str(when.year), when.name[:3]):
        if not _press_cell(page, wanted):
            close_calendar(_calendar_cell(page))
            return False
        page.wait_for_timeout(REDRAW_MS)
    return bool(item.element.input_value())


def _calendar_cell(page: Page) -> ElementHandle:
    cells = page.locator(":is(mat-calendar, .mat-calendar) .mat-calendar-body-cell")
    return cells.first.element_handle(timeout=ACTION_TIMEOUT_MS)


def _press_cell(page: Page, wanted: str) -> bool:
    calendar = page.locator("mat-calendar, .mat-calendar").last
    for turn in range(4):
        cells = calendar.locator(".mat-calendar-body-cell").element_handles()
        for cell in cells:
            text = normalise(cell.inner_text())
            is_off = cell.get_attribute("aria-disabled") == "true"
            is_wanted = text.startswith if wanted.isalpha() else text.__eq__
            if is_wanted(wanted.casefold()):
                if is_off:
                    return False
                press_in_calendar(cell)
                return True
        # A calendar that starts with days shows years after its heading was pressed.
        way = ".mat-calendar-period-button" if turn == 0 else ".mat-calendar-previous-button"
        button = calendar.locator(way).first.element_handle(timeout=ACTION_TIMEOUT_MS)
        press_in_calendar(button)
        page.wait_for_timeout(REDRAW_MS)
    return False
