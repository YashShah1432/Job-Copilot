"""Notice how an application ended, from what the site shows: sent, closed, refused or broken.

Only reads. Sites have no common way to say it, so several signs count: words, the address, the
answer to what the page sent, and whether the form is gone. One clear sign is enough, and of the
weak ones two are needed. What a page says is only compared with patterns, never followed.
"""

import contextlib
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlsplit

from playwright.sync_api import Error, Frame, Page, Response

from job_copilot.automation.form_reader import Field, has_form, is_own_frame, read_form, site_of
from job_copilot.core.job_url import ATS_DOMAINS, PORTAL_DOMAINS, main_domain
from job_copilot.core.text import normalise, plain


class How(StrEnum):
    SENT = "SENT"
    CLOSED = "CLOSED"  # nobody can apply to this job any more
    REFUSED = "REFUSED"  # the site did not take this application
    BROKEN = "BROKEN"  # the site does not work
    BLOCKED = "BLOCKED"  # the site lets nobody in from here


@dataclass(frozen=True)
class Ending:
    how: How
    words: str  # what the site says, or what else gave it away


def describe(ending: Ending) -> str:
    """For the user, in one sentence and with what the site says."""
    return f'{_MEANINGS[ending.how]}: "{ending.words}"'


class ApplicationEndedError(Exception):
    """There is nothing left to do for this application."""

    def __init__(self, ending: Ending) -> None:
        super().__init__(f"{ending.how}: {ending.words}")
        self.ending = ending


_MEANINGS = {
    How.SENT: "Sent",
    How.CLOSED: "This job is closed",
    How.REFUSED: "The site did not take the application",
    How.BROKEN: "The site does not work",
    How.BLOCKED: "The site did not let this computer in",
}
# How long a page has to show it. An error can be gone after a moment.
STEADY_SECONDS = {
    How.SENT: 0.0,
    How.CLOSED: 1.0,
    How.REFUSED: 3.0,
    How.BROKEN: 8.0,
    How.BLOCKED: 3.0,
}
SURE_SECONDS = 2.0  # for an application that only seems to be sent
PAUSE_SECONDS = 1.0  # between two looks, so that a large form stays quick while the user types
MAX_WORDS = 200
_MAX_TEXT = 30_000
_MAX_BLOCK_TEXT = 3_000  # a longer page has something else to say


def _any(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(patterns), re.IGNORECASE)


_SENT = _any(
    r"\b(?:thank you|thanks) for (?:applying|(?:submitting |completing )?(?:your|the|this)"
    r" (?:job )?application)\b",
    r"\bapplication (?:(?:has been|have been|was|is) )?(?:now )?(?:successfully )?"
    r"(?:submitted|sent|received|completed?|recorded|delivered)\b",
    r"\b(?:received|submitted|got|recorded) your (?:job )?application\b",
    r"\bsuccessfully applied\b|\bapplied successfully\b",
    r"\byou(?:'ve| have) (?:already |just |now )?applied(?:\W*$| (?:to|for|on|with|here)\b)",
)
_ALREADY = _any(
    r"\byou(?:'ve| have) already (?:applied(?! your)|submitted (?:an|your) application)\b"
)
# Only once no form is left, since a resume can be "submitted successfully" too.
_SENT_SOMETHING = _any(
    r"\bsuccessfully submitted\b|\bsubmitted successfully\b",
    r"\b(?:response|submission) (?:has been |was )(?:successfully )?"
    r"(?:recorded|received|submitted)\b",
    r"\bthank(?:s| you) for (?:your submission|submitting)\b",
)
_REGISTERED = _any(r"\bsuccessfully registered\b|\bregistered successfully\b")  # on Unstop
_BADGE = _any(r"^(?:already )?applied(?: (?:just now|today|on .{4,20}|.{1,15} ago))?$")
_MAYBE_SENT = _any(
    r"\b(?:thank you|thanks|congratulations|success|successful|successfully|all set)\b",
    r"\b(?:will|'ll) (?:be in touch|review|get back|contact you|reach out)\b",
    r"\bunder (?:review|consideration)\b|\bin review\b|\bnext steps\b|\bwhat happens next\b",
    r"\b(?:confirmation|reference) (?:number|id|code|e-?mail)\b",
    r"^(?:status:? )?submitted$",
)

_JOB = (
    r"(?:job|position|role|vacancy|post|posting|opening|requisition|opportunity|listing"
    r"|advert(?:isement)?)"
)
_IS = r"(?:is|are|has|have|was|were)(?: (?:now|been|already|since|currently|unfortunately))*"
_MISSING = (
    r"(?:no longer exists?|(?:does not|doesn't) exist"
    r"|(?:(?:was|is|has|could|can|been) ?)*(?:not|n't)(?: be| been)? found)"
)
_CLOSED = _any(
    r"\b(?:no longer|not (?:currently |presently )?|stopped )(?: ?)(?:accepting|taking|receiving"
    r"|open (?:for|to)) (?:any )?(?:new |further |more |online )?(?:applications|applicants"
    r"|candidates|submissions)\b",
    r"\bapplications?(?: for this \w+)?(?: (?:are|is|have|has|been|now|already))* closed\b",
    r"\b(?:deadline|application (?:window|period))\b.{0,60}\b(?:has|is) (?:now |already )?"
    r"(?:passed|closed|expired|ended|over)\b",
    rf"\b{_JOB}\b[^,;]{{0,90}}\b{_IS} (?:no longer (?:available|open|active|posted|listed|live"
    r"|advertised|online|valid|vacant|accepting)|filled(?! with)|closed(?! to)|expired|removed"
    r"|taken down|deleted|cancell?ed|withdrawn|unavailable|inactive|not (?:available|active)$)",
    rf"\b{_JOB}\b[^,;]{{0,90}}{_MISSING}",
    rf"\b(?:could not|couldn't|can't|cannot|unable to) find (?:the|this|that|your)"
    rf" (?:\w+ ){{0,2}}(?:{_JOB}|page)\b",
    r"\bno (?:job )?(?:listings|openings|vacancies|(?:open|available|current) (?:jobs|roles"
    r"|positions|openings|vacancies))\b.{0,20}\b(?:at (?:the|this) (?:moment|time)|right now"
    r"|available|currently)\b",
    rf"\b(?:can't|cannot) view this {_JOB} (?:because|as|since) (?:it's|it is) (?:not|no longer)\b",
    r"\bcurrently (?:have )?no (?:job )?(?:openings|vacancies|open (?:jobs|roles|positions))\b",
    rf"\bpage\b[^,;]{{0,90}}(?:{_MISSING}|no longer available|been removed)",
    r"^\W?(?:error )?404(?:\W*(?:$|error|not|page)| [|\u2013\u2014-] )",
)
_REFUSED = _any(
    r"\b(?:application|submission) (?:could not|couldn't|cannot|can't|was not|wasn't|has not been"
    r"|failed to) (?:be )?(?:submit(?:ted)?|process(?:ed)?|sent|send|completed?|accepted)\b",
    r"\b(?:failed|unable|could not|couldn't|cannot|can't)(?: to)?"
    r" (?:submit|process|complete|accept) (?:your|this|the) (?:application|submission)\b",
    r"\byou(?:'re| are) (?:not|no longer) (?:eligible|able|allowed|permitted) to (?:re-?)?apply\b",
    r"\byou (?:cannot|can't|can not|may not) (?:re-?)?apply\b",
    r"\byou (?:do not|don't) meet the\b.{0,40}\b(?:requirements|criteria|qualifications)\b",
    r"\breached the (?:maximum|limit)\b.{0,40}\bapplications\b",
)
_BROKEN = _any(
    r"\bsomething went wrong\b|\b(?:internal )?server error\b",
    r"\bbad gateway\b|\bgateway time-?out\b",
    r"\bservice (?:is )?(?:temporarily )?unavailable\b|\btemporarily (?:unavailable|down)\b",
    r"\b(?:under|down for|scheduled) maintenance\b",
    r"\b(?:unexpected|unknown|technical|application) (?:error|problem) (?:has )?occurr?ed\b",
    r"\b(?:an error|exception) (?:has )?occurr?ed\b|\bwe(?:'ve| have) encountered a problem\b",
    r"\bthis site can(?:no|')t be reached\b",
    r"^\W?(?:error )?50[0-4]\W*(?:$|error|internal|bad|service|gateway|server)",
)
# From services such as Cloudflare, Akamai and CloudFront, which guard many company sites.
_BLOCKED = _any(
    r"\byou(?:'ve| have) been (?:blocked|banned)\b",
    r"\byour (?:ip(?: address)?|access|network|request)\b.{0,40}\b(?:has been|was|is)"
    r" (?:temporarily |permanently )?(?:blocked|banned|limited|denied|restricted)\b",
    r"\bhas banned\b.{0,80}\b(?:country|region|ip address|access)\b",
    r"\bblock access from your country\b",
    r"\bpermission to access [\"']?https?:",
    r"\brequest could not be satisfied\b|^request blocked$",
    r"^access (?:is )?denied$|^\W?(?:error )?403\W*(?:$|error|forbidden)",
)
# A check that the user can pass, unlike a shut door.
_CHECK = _any(
    r"\bsecurity check\b|\bcaptcha\b|\bpress (?:&|and) hold\b|\bnot a robot\b",
    r"\b(?:verify|confirm)(?:ing)? (?:that )?you(?:'re| are)\b",
)
_CHECK_FRAME = _any(r"captcha|challenges\.cloudflare\.com|arkoselabs\.com|perimeterx|px-cloud\.net")
# "Once your application has been submitted", "How do I know that my application was received".
_IF = _any(
    r"\b(?:once|after|when|if|until|unless|before|not|cannot|can't|unable|will|would|please|every"
    r"|any|all|how|whether|why|where|should|may|might|could|has your|only)\b"
)
# "This job may have been filled". The other endings are said with "not" and the like.
_IF_AT_ALL = _any(r"\b(?:once|when|if|until|unless|how|whether|may|might|in case|some|other)\b")

_FILTERS = _any(
    r"\b(?:search|keywords?|locations?|departments?|offices?|categor(?:y|ies)|teams?|countr(?:y|ies)"
    r"|cit(?:y|ies)|sort|filters?|radius|distance|functions?|(?:job|work) types?|employment"
    r"|brands?)\b"
)
_LIST_ADDRESS = _any(
    r"^/?$|/(?:(?:job|career)?[-_]?search(?:[-_]?(?:jobs?|results?))?|(?:all[-_]?)?jobs?|careers?"
    r"|(?:current[-_]?)?openings?|vacancies|job[-_]?list(?:ings?)?|positions?)/?$"
)
# "/jobs/rust-engineer", for links that have no number.
_NAMED_JOB = _any(
    r"/(?:jobs?|careers?|positions?|openings?|vacanc(?:y|ies)|roles?)/((?:[a-z0-9]+[-_])+[a-z0-9]+)/?$"
)
# How the address of a company's own page names the job that its embedded board shows.
_EMBEDDED_JOB = _any(r"\b(?:ashby_jid|gh_jid)=([\w-]+)")
_LOST_QUERY = _any(r"\b(?:error|not_?found)=(?:true|1)\b")
# Naukri and Foundit lead to a search instead of the job.
_EXPIRED_QUERY = _any(r"(?:^|&)(?:expJD|expired_job)=true\b")
_NO_SUCH_PAGE = _any(
    r"^(?:.{0,40}\W)?(?:page|job|opportunity|internship) not found\W*$",
    r"^(?:.{0,30}\W)?(?:error )?404\b(?: error)?(?: found)?\W*$",
)
_BUSY = (403, 429, 503)
_TRACKS = _any(r"^(?:utm_\w+|src|source|ref|referrer|campaign|date)=")
_SENT_ADDRESS = re.compile(
    r"/(?:confirmation|thanks|thank[-_]?you|post-apply)/?$"
    r"|/application[-_]?(?:submitted|success|sent|received|confirmation|complete)/?$"
    r"|/completed/application/?$|/saveApply$",
    re.IGNORECASE,
)
_MAYBE_SENT_ADDRESS = _any(
    r"\b(?:success|submitted|applied|completed?|confirmation|thank\w*|done)\b"
)
# What a page sends when an application is handed in, and not while it is written.
_HANDS_IN = _any(r"submit|apply|application|candida(?:te|cy)|complete|finali[sz]e|jobs?/")
_ONLY_KEEPS = _any(
    r"draft|auto-?save|upload|parse|attachment|track|analytics|telemetry|\blogs?\b|event|metric"
    r"|search|login|sign-?in|session|token|valid|captcha|cookie|consent|collect|beacon"
)
# A page with one of these is a step on the way, such as the last look at all the answers.
_GOES_ON = _any(
    r"^(?:submit|send|apply|next|continue|save|review|confirm|finish|complete|back|previous|edit)\b"
)
_APPLY = _any(r"^(?:easy |quick |1-click )?apply(?: now| with indeed| on company site)?$")
_BUTTONS = "button, a, input[type=button], input[type=submit], [role=button]"
_ASKS = """all => all.some(e => e.checkVisibility() && e.type !== 'hidden' && !/search|keyword/i
  .test([e.type, e.name, e.id, e.placeholder, e.ariaLabel, e.labels?.[0]?.innerText].join()))"""
_STATUS = "performance.getEntriesByType('navigation')[0]?.responseStatus ?? 0"


def page_ending(page: Page, *, by_words: bool = False) -> Ending | None:
    """What a page without an application says about the job, such as that it is closed.

    `by_words` leaves out error numbers, which some sites send with pages that work.
    """
    if page.url.startswith("chrome-error:"):
        return Ending(How.BROKEN, "The page could not be opened")
    if not page.url.startswith("http") or site_of(page.url) in PORTAL_DOMAINS:
        return None  # a portal's page is about other jobs too
    status = 0 if by_words else page.evaluate(_STATUS)
    for how, words in _signs(_sentences(page)):
        if how in (How.REFUSED, How.BROKEN, How.BLOCKED) and _has_inputs(page):
            continue  # a message above a login or a form that can be tried again
        if how is How.BLOCKED and not _is_shut(page):
            continue
        if not has_form(page) or _only_searches(read_form(page)):
            return Ending(how, words)
    for frame in boards(page):
        for how, words in _signs(_said(frame)):
            fields = [f for f in read_form(page, everywhere=True) if f.frame == frame]
            if how is How.CLOSED and _only_searches(fields):
                return Ending(how, words)
    if status in (400, 404, 410) or status >= 500:
        if has_form(page) or _has_inputs(page):
            return None
        how = How.CLOSED if status in (404, 410) else How.BROKEN
        return Ending(how, f"The site answers with error {status}")
    return None


def portal_gone(page: Page) -> Ending | None:
    """Whether a portal has no such job any more. Only for a page on which no job can be read."""
    parts = urlsplit(page.url)
    if not parts.scheme.startswith("http") or page.evaluate(_STATUS) in _BUSY:
        return None  # LinkedIn says "Page not found" as well if there were too many visits
    if _EXPIRED_QUERY.search(parts.query):
        return Ending(How.CLOSED, "The site shows other jobs, as this one has expired")
    for sentence in _sentences(page):
        if _NO_SUCH_PAGE.search(sentence):
            return Ending(How.CLOSED, sentence)
    status = page.evaluate(_STATUS)
    if status in (404, 410):
        return Ending(How.CLOSED, f"The site answers with error {status}")
    return None


def shows_embedded_job(asked: str) -> bool:
    return bool(_EMBEDDED_JOB.search(urlsplit(asked).query))


def lost_job(page: Page, asked: str) -> Ending | None:
    """Whether a site answers with its list of jobs, as some do without a word for closed ones.

    `asked` is the address of the job that was opened.
    """
    lost = Ending(How.CLOSED, "The site shows its other jobs instead of this one")
    then, now = urlsplit(asked), urlsplit(page.url)
    if embedded := _EMBEDDED_JOB.search(then.query):
        shown = [frame.url for frame in boards(page)]
        return lost if shown and not any(embedded[1] in url for url in shown) else None
    if now.path == then.path:
        return None
    is_board = site_of(page.url) in ATS_DOMAINS and now.path.strip("/").count("/") == 0
    is_list = is_board or _LIST_ADDRESS.search(now.path) or _LOST_QUERY.search(now.query)
    query = "&".join(part for part in then.query.split("&") if not _TRACKS.match(part))
    if numbers := re.findall(r"\d{2,}", f"{then.path}?{query}"):
        return lost if is_list and not any(number in page.url for number in numbers) else None
    named = _NAMED_JOB.search(then.path)
    if not (named and is_list) or named[1] in page.url:
        return None
    if main_domain(now.hostname or "") != main_domain(then.hostname or ""):
        return None
    # The link can be old while the job is still in the list.
    words = set(re.split(r"[-_]", named[1].casefold()))
    lines = page.locator("body").inner_text().splitlines()
    return None if any(words <= set(normalise(line).split()) for line in lines) else lost


def steady_ending(page: Page, *, by_words: bool = False) -> Ending | None:
    """What `page_ending` says, if the page still shows it after a while."""
    found = page_ending(page, by_words=by_words)
    deadline = time.monotonic() + (STEADY_SECONDS[found.how] if found else 0)
    while found and time.monotonic() < deadline:
        page.wait_for_timeout(250)
        now = page_ending(page, by_words=by_words)
        if now is None or now.how is not found.how:
            return None
    return found


class Watch:
    """Follows a page from how it was when this was made, while the user works on it."""

    def __init__(self, page: Page, *, can_be_sent: bool = True) -> None:
        self.ending: Ending | None = None
        # Looks for an email that confirms the application, if one can have been sent.
        self.look_in_mail: Callable[[], Ending | None] | None = None
        self._page = page
        self._tabs: list[Page] = []
        self._can_be_sent = can_be_sent
        self._address = page.url
        self._questions = _questions(page)
        self._before = {page.url, *_sentences(page)}
        self._apply_buttons = _count_buttons(page, _APPLY)
        self._handed_in = False
        self._seen: tuple[How, float] | None = None
        self._next_look = 0.0
        self._follow(page)

    def _follow(self, page: Page) -> None:
        """Only this page and what it opens. Other tabs can have other applications."""
        self._tabs.append(page)
        page.on("popup", self._follow)
        page.on("response", self._note)

    def look(self) -> Ending | None:
        """How the application ended, if it has. Never raises."""
        if self.ending or time.monotonic() < self._next_look:
            return self.ending
        self._look()
        self._next_look = time.monotonic() + PAUSE_SECONDS
        return self.ending

    def _look(self) -> None:
        found, seconds, is_gone = None, 0.0, self._page.is_closed()
        with contextlib.suppress(Error):  # closed, or between two pages
            found, seconds = self._find()
            is_gone = bool(self._questions) and self._is_first_done() or is_gone
        if found is None:
            self._seen = None
            if self._can_be_sent and self.look_in_mail and (is_gone or self._handed_in):
                self.ending = self.look_in_mail()
            return
        if self._seen is None or self._seen[0] is not found.how:
            self._seen = (found.how, time.monotonic())
        if time.monotonic() - self._seen[1] >= seconds:
            self.ending = found

    def stop_if_over(self) -> None:
        if self.ending:
            raise ApplicationEndedError(self.ending)

    def _find(self) -> tuple[Ending | None, float]:
        for page in [tab for tab in self._tabs if not tab.is_closed()]:
            if page != self._page and not self._is_first_done():
                continue  # such as the privacy policy, opened beside the form
            new = [said for said in _sentences(page) if said not in self._before]
            if self._can_be_sent and (sent := self._sent(page, new)):
                return Ending(How.SENT, sent), STEADY_SECONDS[How.SENT]
            over = page_ending(page)
            if over and over.words not in self._before:
                return over, STEADY_SECONDS[over.how]
            if self._can_be_sent and (sent := self._seems_sent(page, new)):
                return Ending(How.SENT, sent), SURE_SECONDS
        return None, 0.0

    def _sent(self, page: Page, new: list[str]) -> str | None:
        """What says clearly that the application was sent."""
        clear = _first(new, _SENT)
        if clear is None and page.url not in self._before:
            clear = page.url if _SENT_ADDRESS.search(urlsplit(page.url).path) else None
        if clear:
            # A form that is still there was not sent, whatever else the page says.
            return clear if self._is_form_gone(page) else None
        is_portal_page = not self._questions and page.url == self._address
        if is_portal_page and (badge := _first(new, _BADGE)):
            # Other jobs on the page can have one too, but this job's button is still there then.
            is_this_job = _count_buttons(page, _APPLY) < self._apply_buttons
            return badge if is_this_job else None
        something = _first(new, _SENT_SOMETHING)
        if something is None and site_of(page.url) == "unstop":
            something = _first(new, _REGISTERED)
        is_over = something and self._is_form_gone(page) and not has_form(page)
        return something if is_over else None

    def _seems_sent(self, page: Page, new: list[str]) -> str | None:
        """Signs that mean little alone, once the form is gone and nothing else is asked."""
        if not self._questions or not self._is_form_gone(page):
            return None
        if _has_inputs(page) or _count_buttons(page, _GOES_ON):
            return None
        words = _first(new, _MAYBE_SENT)
        parts = urlsplit(page.url)
        is_new = page.url != self._address
        by_address = is_new and _MAYBE_SENT_ADDRESS.search(f"{parts.path}?{parts.query}")
        if bool(words) + bool(by_address) + self._handed_in < 2:
            return None
        return words or "The site took the form and shows another page"

    def _is_first_done(self) -> bool:
        return self._page.is_closed() or self._is_form_gone(self._page)

    def _is_form_gone(self, page: Page) -> bool:
        if not self._questions:
            return True
        return len(self._questions & _questions(page)) * 2 < len(self._questions)

    def _note(self, response: Response) -> None:
        """Remember that the site took something that looks like the finished application."""
        request = response.request
        if request.method not in ("POST", "PUT", "PATCH") or not 200 <= response.status < 400:
            return
        parts = urlsplit(request.url)
        address = f"{parts.path}?{parts.query}"
        own = urlsplit(self._address).hostname or ""
        is_own = main_domain(parts.hostname or "") == main_domain(own)
        if is_own and _HANDS_IN.search(address) and not _ONLY_KEEPS.search(address):
            self._handed_in = True


def _questions(page: Page) -> set[str]:
    with contextlib.suppress(Error):
        return {f.question for f in read_form(page)}
    return set()


def boards(page: Page) -> list[Frame]:
    """The job systems that a company shows on its own page."""
    frames = [frame for frame in page.frames[1:] if site_of(frame.url) in ATS_DOMAINS]
    return [frame for frame in frames if is_own_frame(frame, page)]


def _only_searches(fields: list[Field]) -> bool:
    """Lists of jobs have a search with several filters, which is no application."""
    asked = [f for f in fields if f.kind != "checkbox"]
    others = [f for f in asked if f.in_popup or not _FILTERS.search(f.question)]
    # One more can be a newsletter.
    is_newsletter = len(others) == 1 and len(asked) > 2 and "mail" in others[0].question.casefold()
    return not others or (is_newsletter and not others[0].in_popup)


def _has_inputs(page: Page) -> bool:
    """Whether the page asks anything, apart from what to search for."""
    return bool(page.locator("input, textarea, select").evaluate_all(_ASKS))


def _count_buttons(page: Page, pattern: re.Pattern[str]) -> int:
    texts = "all => all.filter(e => e.checkVisibility()).map(e => e.innerText || e.value || '')"
    with contextlib.suppress(Error):
        found: list[str] = page.locator(_BUTTONS).evaluate_all(texts)
        return sum(bool(pattern.search(text.strip())) for text in found)
    return 0


_PATTERNS = (
    (How.CLOSED, _CLOSED),
    (How.REFUSED, _REFUSED),
    (How.BLOCKED, _BLOCKED),
    (How.BROKEN, _BROKEN),
)


def _signs(sentences: list[str]) -> Iterator[tuple[How, str]]:
    """What a page says about how it ended, the surest first."""
    if words := _first(sentences, _ALREADY):
        yield How.SENT, words
    for how, pattern in _PATTERNS:
        for sentence in sentences:
            found = pattern.search(sentence)
            if found and not _IF_AT_ALL.search(sentence[: found.end()]):
                yield how, sentence
                break


def _is_shut(page: Page) -> bool:
    """Whether a page that denies access says little else and has no check to pass."""
    if any(_CHECK_FRAME.search(frame.url) for frame in page.frames[1:]):
        return False
    text = page.locator("body").inner_text()
    return len(text) <= _MAX_BLOCK_TEXT and not _CHECK.search(plain(text.replace("\u2019", "'")))


def _first(sentences: list[str], pattern: re.Pattern[str]) -> str | None:
    """The first sentence with this meaning that does not only talk about it."""
    for sentence in sentences:
        if (found := pattern.search(sentence)) and not _IF.search(sentence[: found.start()]):
            return sentence
    return None


def _sentences(page: Page) -> list[str]:
    frames = [frame for frame in page.frames if is_own_frame(frame, page)]
    return [sentence for frame in frames for sentence in _said(frame)]


def _said(frame: Frame) -> list[str]:
    said: list[str] = []
    with contextlib.suppress(Error):
        text = frame.evaluate(
            "max => `${document.title}\\n${document.body?.innerText ?? ''}`.slice(0, max)",
            _MAX_TEXT,
        )
        said = [plain(part.replace("\u2019", "'")) for part in re.split(r"[.!?\n]+", text)]
    # Page text is untrusted: no control characters for the terminal.
    said = ["".join(c for c in sentence if c.isprintable()) for sentence in said]
    return [sentence for sentence in said if 0 < len(sentence) <= MAX_WORDS]
