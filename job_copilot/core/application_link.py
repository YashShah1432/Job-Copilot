"""Adverts on a portal that ask to apply on another page, such as a form of the company."""

import re

from job_copilot.core.job_url import identify_site

_LINK = re.compile(r"https?://[^\s<>\"')\]}]+", re.I)
# The invitation has to lead straight to the link: "Apply here first: https://..."
_INVITES = re.compile(
    r"\b(?:apply|(?:your|an) application|application (?:form|link|page|portal)"
    r"|fill (?:in|out|up) (?:\w+ ){0,3}form)\b"
    r"(?:\W+(?:here|now|first|today|online|directly|only|please|visit|click|go|to|at|on|in|via"
    r"|through|using|by|with|the|this|our|following|official|company|careers?|google|link|form"
    r"|page|website|site|portal|url|below|is))*\W*$",
    re.I,
)
_OTHER_PURPOSE = re.compile(r"privacy|policy|terms|accommodat|disabilit|fraud|scam", re.I)


def find_application_link(text: str, job_link: str) -> str | None:
    """The page that a posting names for applications, unless it is on the same site."""
    for match in _LINK.finditer(text):
        link = match[0].rstrip(".,;:!?")
        before = re.split(r"[.!?]\s|\n\s*\n", text[max(0, match.start() - 200) : match.start()])[-1]
        if not _INVITES.search(before) or _OTHER_PURPOSE.search(before + link):
            continue
        try:
            is_elsewhere = identify_site(link) != identify_site(job_link)
        except ValueError:  # not a usable address
            continue
        if is_elsewhere:
            return link
    return None
