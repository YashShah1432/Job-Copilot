"""A field that holds several skills: take out what does not suit the job, add what does."""

import contextlib
import re
import time
from collections.abc import Sequence

from playwright.sync_api import ElementHandle, Error, Page

from job_copilot.automation.click_guard import (
    choose_option,
    leave_list,
    open_list,
    remove_entry,
    search_list,
)
from job_copilot.automation.form_reader import ENTRIES, Field
from job_copilot.core.skills import SkillChoice
from job_copilot.core.text import normalise

ACTION_TIMEOUT_MS = 3000
MAX_SKILLS = 10
LOOKUP_SECONDS = 4  # many sites look skills up on a server
STALE_SECONDS = 1.5  # until then a list can still be that of the search before
PAUSE_MS = 150
MIN_SEARCH_LENGTH = 2
_SKILLS = re.compile(
    r"(?:(?:please )?(?:select|choose|add|enter|list|type to add|what are) )?"
    r"(?:(?:your|the|all|any|top|key|core|primary|main|relevant|professional|technical|it|other"
    r"|additional|my|\d+) )*skills?(?: ?sets?)?(?: .*)?"
)
_OTHER_SKILLS = re.compile(r"\b(?:language|soft|how|rate|years?|level|describe|why|do you)\b")
_LIMIT = re.compile(
    r"\b(?:up to|max(?:imum)?(?: of)?|at most|no more than|top)\s+(\d{1,2}|[a-z]+)\b", re.IGNORECASE
)
_WORDS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_IS_MULTIPLE = (
    "el => {"
    + ENTRIES
    + """
  if (el.tagName === 'SELECT') return el.multiple;
  const list = document.getElementById(el.getAttribute('aria-controls') || '');
  return Boolean(buttonsOfEntries(el).length
    || el.closest('.ng-select-multiple, [class*=is-multi]')
    || el.closest('[data-automation-id=multiSelectContainer]')
    || el.closest('[class*=multi i][class*=select i]')
    || el.getAttribute('aria-multiselectable') === 'true'
    || list?.getAttribute('aria-multiselectable') === 'true');
}"""
)
_BUTTONS = "el => {" + ENTRIES + " return buttonsOfEntries(el).map(e => e.button); }"
_TEXTS = "el => {" + ENTRIES + " return buttonsOfEntries(el).map(e => e.text); }"
_LIST_OF = "el => el.getAttribute('aria-controls') || el.getAttribute('aria-owns') || ''"
_IS_WORKDAY = "el => Boolean(el.closest('[data-automation-id=multiSelectContainer]'))"


def is_skills_field(field: Field) -> bool:
    """Whether it asks for the user's skills and takes several, each as an entry of its own."""
    words = normalise(field.question)
    if field.kind not in ("combobox", "text", "select") or not _SKILLS.fullmatch(words):
        return False
    if _OTHER_SKILLS.search(words):
        return False
    with contextlib.suppress(Error):
        return bool(field.element.evaluate(_IS_MULTIPLE))
    return False


def fill_skills(page: Page, field: Field, choices: Sequence[SkillChoice]) -> bool:
    """Hold the skills that suit the job best, as many as fit. Returns whether any is there now."""
    limit = _limit(field.question)
    if not choices:
        return bool(field.value)
    if field.kind == "select":
        return _select(field, choices, limit)
    element = field.element
    _remove_others(page, element, choices[:limit])
    for choice in choices:
        held = _entries(element)
        if len(held) >= limit:
            break
        if any(choice.fits(text) for text in held):
            continue
        with contextlib.suppress(Error):
            _add(page, field, choice, len(held))
    with contextlib.suppress(Error):
        if element.input_value():
            element.fill("", timeout=ACTION_TIMEOUT_MS)
        leave_list(element)
        element.evaluate("el => el.blur()")
    held = _entries(element)
    field.value = ", ".join(held)
    return bool(held)


def _limit(question: str) -> int:
    if found := _LIMIT.search(question):
        number = found[1].casefold()
        if number.isdigit():
            return max(1, int(number))
        if number in _WORDS:
            return _WORDS.index(number) + 1
    return MAX_SKILLS


def _entries(element: ElementHandle) -> list[str]:
    texts: list[str] = element.evaluate(_TEXTS)
    return texts


def _remove_others(page: Page, element: ElementHandle, wanted: Sequence[SkillChoice]) -> None:
    for _ in range(30):
        buttons, texts = element.evaluate_handle(_BUTTONS), _entries(element)
        position = next(
            (n for n, text in enumerate(texts) if not any(w.fits(text) for w in wanted)), None
        )
        if position is None:
            return
        button = buttons.evaluate_handle("(all, n) => all[n]", position).as_element()
        if button is None:
            return
        try:
            remove_entry(button)
        except Error:  # cannot be taken out
            return
        page.wait_for_timeout(PAUSE_MS)
        if len(_entries(element)) >= len(texts):
            return


def _select(field: Field, choices: Sequence[SkillChoice], limit: int) -> bool:
    fitting = [next((o for o in field.options if choice.fits(o)), None) for choice in choices]
    labels = [label for label in dict.fromkeys(fitting) if label][:limit]
    if labels:
        field.element.select_option(label=labels, timeout=ACTION_TIMEOUT_MS)
        field.value = ", ".join(labels)
    return bool(labels)


def _add(page: Page, field: Field, choice: SkillChoice, before: int) -> bool:
    """Search for the skill in each of its wordings, until the list has it."""
    element = field.element
    is_workday = element.evaluate(_IS_WORKDAY)
    for text in _searches(choice):
        open_list(element)
        element.fill("", timeout=ACTION_TIMEOUT_MS)
        element.type(text, delay=20, timeout=ACTION_TIMEOUT_MS)
        if is_workday:
            search_list(element)
        option = _find(page, field, choice)
        if option is None:
            continue
        try:
            choose_option(option)
        except Error:  # drawn anew just now, so look again
            if (option := _find(page, field, choice)) is None:
                continue
            choose_option(option)
        for _ in range(10):
            page.wait_for_timeout(PAUSE_MS)
            if len(_entries(element)) > before:
                return True
    return False


def _searches(choice: SkillChoice) -> list[str]:
    """ "Cascading Style Sheet (CSS)" is looked up as CSS, and then under its full name."""
    found = []
    for name in choice.names:
        before, _, inside = name.partition("(")
        found += [inside.partition(")")[0], before]
    texts = dict.fromkeys(text.strip() for text in found)
    return [text for text in texts if len(text) >= MIN_SEARCH_LENGTH or text == choice.names[0]]


def _find(page: Page, field: Field, choice: SkillChoice) -> ElementHandle | None:
    """The entry of the open list that is this skill. Waits while the site still looks it up."""
    start = time.monotonic()
    last: list[str] = []
    while (passed := time.monotonic() - start) < LOOKUP_SECONDS:
        page.wait_for_timeout(PAUSE_MS * 2)
        with contextlib.suppress(Error):  # redrawn
            shown = _options(field)
            texts = [option.inner_text().strip() for option in shown]
            exact = {normalise(name) for name in choice.names}
            fitting = [n for n, text in enumerate(texts) if choice.fits(text)]
            fitting.sort(key=lambda n: normalise(texts[n]) not in exact)
            if fitting:
                return shown[fitting[0]]
            if texts and texts == last and passed > STALE_SECONDS:  # complete, without it
                return None
            last = texts
    return None


def _options(field: Field) -> list[ElementHandle]:
    list_id = field.element.evaluate(_LIST_OF)
    scope = f'[id="{list_id}"] ' if list_id and '"' not in list_id else ""
    found = field.frame.locator(f"{scope}[role=option]").element_handles()
    return [option for option in found if option.is_visible()]
