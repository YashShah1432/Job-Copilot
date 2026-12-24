"""Find the pay a job description states. Plain code: asking the AI as well made it fail often."""

import re
from typing import NamedTuple

LAKH = 100_000

_ABOUT_PAY = re.compile(
    r"\b(?:ctc|lpa|salary|stipend|pay|pays|package|compensation|remuneration|per annum)\b"
    r"|\d\s*lpa\b|\bp\.a\b",
    re.I,
)
# What follows these is not the pay itself.
_EXTRAS = re.compile(r"\b(?:plus|bonus|variable|insurance|raised|funding|revenue|turnover)\b", re.I)
_AMOUNT = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(k\b|thousand|l(?:pa|akhs?|acs?)?\b|cr(?:ores?)?\b)?", re.I
)
_UNITS = {"k": 1_000, "t": 1_000, "l": LAKH, "c": 100 * LAKH}
_FOREIGN = re.compile(r"[$€£]|\b(?:usd|eur|gbp|aed|sgd|dollars?|euros?)\b", re.I)
_MONTHLY = re.compile(r"month|\bp\.?\s?m\b|/\s?mo\b", re.I)
_SHORTER = re.compile(r"\b(?:hour|hourly|hr|day|daily|week|weekly)\b", re.I)
_SENTENCES = re.compile(r"\n|(?<=[a-z0-9).])[.!?;]\s+(?=[A-Z][a-z])")


class Pay(NamedTuple):
    lakhs_per_year: float
    quote: str


def find_pay(jd_text: str) -> Pay | None:
    """The highest yearly pay in rupees that the text states, or None if it is not clear."""
    found = []
    for sentence in _SENTENCES.split(jd_text):
        text = _EXTRAS.split(sentence)[0]
        if _ABOUT_PAY.search(text) and (lakhs := _lakhs_per_year(text)) is not None:
            found.append(Pay(lakhs, " ".join(text.split())[:200]))
    return max(found, default=None)


def _lakhs_per_year(text: str) -> float | None:
    if _FOREIGN.search(text) or _SHORTER.search(text):
        return None
    amounts, unit = [0.0], ""
    for number, own_unit in reversed(_AMOUNT.findall(text)):
        unit = own_unit or unit  # in "8 to 12 lakhs" the unit counts for both
        amounts.append(float(number.replace(",", "")) * _UNITS.get(unit[:1].lower(), 1))
    yearly = max(amounts) * (12 if _MONTHLY.search(text) else 1)
    # "50,000" without a period can be a month's pay, and "12" can be anything.
    return yearly / LAKH if yearly >= LAKH else None
