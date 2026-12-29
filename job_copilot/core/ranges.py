"""Numbers in the options of a form, such as "1-3 years", "5+" or "less than 30 days"."""

import re

from job_copilot.core.text import normalise

NUMBER = re.compile(r"\d+(?:\.\d+)?")
_BELOW = re.compile(
    r"\b(?:less than|under|below|fewer than|up to|upto|or less|or fewer|or below)\b|<", re.I
)
_UP_TO = re.compile(r"\b(?:up ?to|or less|or fewer|or below)\b", re.IGNORECASE)
_ABOVE = re.compile(r"\b(?:more than|over|above|at least|or more|and above|plus)\b|[+>]", re.I)
_UNITS = {"day": 1.0, "week": 7.0, "month": 365 / 12, "(?:year|yr)": 365.0}
_HAS_UNIT = re.compile(r"(?:day|week|month|year|yr)s?\b", re.IGNORECASE)


def fits(option: str, question: str, answer: str, options: tuple[str, ...]) -> bool:
    """Whether the number of a known answer lies in this option and in no other one."""
    numbers = NUMBER.findall(answer)
    if len(numbers) != 1:
        return normalise(option) == normalise(answer)
    value, days = float(numbers[0]), _days(f"{question} {answer}")
    if not options:
        return _contains(option, value, days)
    return [other for other in options if _contains(other, value, days)] == [option]


def _days(text: str) -> float | None:
    """The unit of time in a text, in days. None if there is none, or several."""
    units = {
        length for unit, length in _UNITS.items() if re.search(rf"(?:\b|\d){unit}s?\b", text, re.I)
    }
    return units.pop() if len(units) == 1 else None


def _contains(option: str, value: float, days: float | None) -> bool:
    """Whether the number is in this range. In doubt it is, so that no option is certain."""
    numbers = [float(number) for number in NUMBER.findall(option)]
    if not numbers:
        return False
    unit = _days(option)
    if len(numbers) > 2 or (unit is None and _HAS_UNIT.search(option)):
        return True
    if unit and days:
        value *= days / unit
    if len(numbers) == 2:
        return numbers[0] <= value <= numbers[1]
    [limit] = numbers
    if _BELOW.search(option):
        return value <= limit if _UP_TO.search(option) else value < limit
    if _ABOVE.search(option):
        is_without = re.search(r"\b(?:more than|over)\b|(?<!and )\babove\b|>", option, re.I)
        return value > limit if is_without else value >= limit
    return value == limit
