"""Answers to application questions: facts about the user, and answers they gave earlier."""

import re
import sqlite3
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from job_copilot.core.company_boards import is_in_india
from job_copilot.core.database import transaction, utc_text
from job_copilot.core.history import work_history
from job_copilot.core.job_url import PORTAL_DOMAINS
from job_copilot.core.jobs import normalise_company
from job_copilot.core.places import state_names
from job_copilot.core.ranges import NUMBER, fits
from job_copilot.core.resume import Contact, Resume, current_job
from job_copilot.core.settings import Profile
from job_copilot.core.skills import SkillChoice
from job_copilot.core.text import contains_phrase, normalise

# Secrets, numbers of official documents, and statements that are made anew in each application.
_NEVER_KEPT = re.compile(
    r"\b(?:consent\w*|agree|agreements?|acknowledge\w*|certify|declar\w+|privacy|terms|signature"
    r"|aadha+r|pan|passport|ssn|social security|(?:voter|national|tax) id|uan|bank|ifsc|upi|cvv"
    r"|(?:credit|debit) card|password|passcode|otp|captcha"
    r"|(?:verification|security|confirmation|access|one time) code"
    # A box that adds one skill after the other: no single answer is right.
    r"|(?:type to )?add (?:your )?skills?)\b"
)
# About the user as a person. The answers stay on this computer and are never sent to the AI.
_PERSONAL = re.compile(
    r"\b(?:gender|sex|sexual|orientation|transgender|pronouns?|race|racial|ethnic\w*|hispanic|latin[oax]"
    r"|disab\w+|veterans?|military|religio\w+|castes?|category|marital|married|nationality|citizen\w*"
    r"|visas?|sponsor\w*|authori[sz]\w+|legally|work permit|criminal|convict\w+|felony|divers\w+"
    r"|date of birth|birth ?date|dob|age|blood group|health|medical)\b"
)
_UNHELPFUL = re.compile(
    r"\b(?:middle name|preferred (?:first |last )?name|known as|nick ?name|maiden name|suffix"
    r"|salutation|prefix|name title|father\w*|mother\w*|spouse|emergency"
    r"|(?:alternat\w+|secondary|other|second) (?:phone|mobile|contact|number|e ?mail)"
    r"|fax|extension|phone (?:device )?type|type of phone|device type|(?<!mail )address|street"
    r"|apartment|landmark|(?:pin|zip|postal|area) ?code|zip|county|district|hear about|heard about"
    r"|hear of|how did you (?:find|learn|come)|(?<!open )source|referr\w+|refer code|twitter"
    r"|facebook|instagram|skype|telegram|tik ?tok|hobbies|interests|anything else"
    r"|additional (?:information|comments?|notes?)|comments?|newsletter|marketing)\b"
    r"|^(?:title|mr ms)$"
)
_MONEY = re.compile(r"\b(?:salary|ctc|compensation|pay|stipend|remuneration|lpa|package|wages?)\b")
# What a text about the user's own reasons or words looks like. Nothing to work out there.
_OPEN = re.compile(r"\b(?:why|describe|explain|tell (?:us|me)|share|elaborate)\b")
# A question that yes, no or a number answers.
_CLOSED = re.compile(
    r"^(?:are|do|does|did|have|has|is|will|would|can|could|how many)\b"
    r"|\b(?:are|do|have|will|would|can|could|does|is) (?:you|that|this)\b"
)
MAX_CLOSED_WORDS = 30
# A longer answer in a box for long texts was written for the company.
MAX_FACT_WORDS = 3
# Whether the user was at the company before. Not about relatives, and not about "work with us".
_WORKED_HERE = re.compile(
    r"\b(?:worked|work|employed|employee|employment|interned|contract\w*)\b.*\b(?:at|by|for|with|of|here)\b"
)
_BEFORE = re.compile(r"\b(?:ever|previously|currently|before|former|formerly|past|prior)\b")
_SOMEONE_ELSE = re.compile(
    r"\b(?:relatives?|family|friends?|spouse|anyone|someone|members?|partner|government|competitors?"
    r"|referr\w+|clients?|customers?|vendors?|visa|years|non compete)\b"
)
_EXAMPLE = re.compile(r"\((?:e\.? ?g|i\.? ?e|for example|ex)\b[^)]*\)?", re.IGNORECASE)
_CONTACT = re.compile(r"@|https?:|www\.|\d{7}")
_MAY_WORK = re.compile(
    r"^(?:are|do|can|have) you\b.*\b(?:authori[sz]ed|eligible|permitted|allowed|right|permission"
    r"|permit)\b.*\bwork\b"
)
_WHERE_THEY_LIVE = re.compile(
    r"\bcountry (?:in which |where |that )?you (?:currently |presently )?"
    r"(?:reside|live|are (?:residing|living|located|based))\b"
)
_ABOUT_COMPANY = re.compile(r"\b(?:why|us|our|this (?:role|position|job|company|team))\b")
# Mentions the company, but the answer is the same everywhere.
_REFERRAL = re.compile(
    r"(?:how|where) did you (?:first )?(?:hear|find|learn|(?:get|come) to know)\b"
)

_LINK = r"(?: profile| account| id)?(?: url| link)*"
_YOU = r"(?:your |candidate |applicant )?"
# The whole question must match, so that "Manager's name" is not taken for "Name".
_ASKING = (
    r"(?:(?:what is|what s|which is|(?:(?:please|kindly) )?"
    r"(?:enter|provide|share|mention|indicate|specify|state|select|confirm)) )?(?:the )?"
)
_IF_ANY = r"(?: if (?:available|applicable|any|you have one))?"
_FACTS = {
    "name": _YOU + r"(?:full |full legal |legal |preferred full )?name",
    "first_name": _YOU + r"(?:(?:legal |preferred )?(?:first|given) names?(?: s)?|preferred name)",
    "last_name": _YOU + r"(?:legal )?(?:last|family) names?|surname",
    "email": _YOU + r"(?:(?:work|personal|primary) )?(?:e ?mail)(?: address| id)?",
    "phone": _YOU + r"(?:(?:mobile|phone|contact|telephone)(?: phone)?(?: number| no)?|mobile)",
    "dial_code": r"(?:(?:phone|mobile|telephone) )?(?:country(?: phone)?|dial(?:l?ing)?|isd)"
    r" (?:phone )?code",
    "linkedin": _YOU + "linked ?in" + _LINK + r"(?: or (?:portfolio|website)(?: url| link)?)?",
    "github": _YOU + "github" + _LINK,
    "leetcode": _YOU + "leetcode" + _LINK,
    "city": _YOU + r"(?:current )?(?:city|location|location city|city of residence"
    r"|(?:city|town|village)(?: or)? (?:city|town|village))"
    r"|where are you (?:currently )?(?:based|located|living)(?: out of)?",
    "region": r"(?:in )?(?:what|which) city and state (?:is your (?:primary |current )?residence"
    r"|do you (?:currently )?(?:live|reside)(?: in)?)"
    r"|" + _YOU + r"(?:current )?city (?:and )?state(?: of residence)?",
    "state": _YOU + r"(?:current |home )?(?:state|province)(?:(?: or)? (?:state|province|region))?"
    r"(?: of residence)?",
    "country": _YOU + r"(?:current )?country(?: (?:or )?region)?(?: of residence)?",
    "employer": r"(?:name of )?"
    + _YOU
    + r"(?:current|present) (?:company|employer|organi[sz]ation)"
    r"(?: name)?",
    "designation": _YOU + r"(?:current|present) (?:designation|job title|title|role|position)",
    "skills": _YOU + r"(?:(?:key|technical|top|primary|main|core) )?skills?(?: set| sets)?",
    "notice": _YOU
    + r"(?:current |official )?notice period(?: in days| days)?|available to join in days",
    "start": r"(?:your )?(?:(?:current )?notice period (?:and |or )?)?(?:your )?"
    r"(?:earliest|expected|preferred|possible|available)(?: possible)? (?:start|joining) date"
    r"|(?:when|how soon|how early) (?:can|could|are) you (?:able to |available to )?(?:start|join)"
    r"(?: us)?|date available|available from|availability",
    "years": _YOU
    + r"(?:(?:total )?(?:(?:number of )?years of (?:(?:work|professional) )?experience"
    r"|(?:(?:work|professional) )?experience in (?:number of )?years)"
    r"|how many (?:total )?years of (?:(?:total|overall|work|professional) )*experience do you have"
    r"|total (?:(?:work|professional) )?experience(?:(?: in)? (?:years|yrs))?)",
    "degree": r"(?:highest )?(?:degree|qualification|education|education level|level of education)",
    "field": _YOU + r"(?:(?:field|area|branch|course) of study|(?:academic |college )?major"
    r"|(?:field of study|major) (?:or|and) (?:major|speciali[sz]ation)"
    r"|(?:academic )?speciali[sz]ation)(?: name)?",
    "college": r"(?:college|university|institution|school)(?: name)?",
    "graduation": r"(?:graduation year|(?:year of )(?:graduation|passing)|passing year)",
}
_HERE = r"(?:(?:current|present|home|residential) )?"
_POST = r"(?:pin|post|postal|zip)"
_POST_CODE = _POST + r" ?codes?"
# Common questions that neither the resume nor the profile answers. Once the user has answered one,
# it is known in all these wordings.
_TOPICS = {
    "postal_code": _YOU
    + _HERE
    + rf"(?:(?:address|area|city|6 digit) )?(?:zip|(?:{_POST}(?: or)? )*{_POST_CODE}"
    rf"(?:(?: or)? (?:{_POST_CODE}|zip))*)(?: number| no)?"
    r"(?: of (?:your )?(?:(?:current|present) )?(?:address|location|residence|city))?",
    "street": r"(?:street )?address(?: line)? (?:1|one)|street address"
    r"|house (?:number|no)(?: and)? street(?: name)?|street(?: name)? and house (?:number|no)",
    "address": _YOU + r"(?:(?:full|complete|current|present|home|residential) )?address",
    "gender": _YOU + r"(?:gender|sex)|gender or sex",
    "birth_date": _YOU + r"(?:date of birth|birth ?date|dob|d o b)(?: dob| d o b)?",
    "marital": _YOU + r"marital status",
    "nationality": _YOU + r"(?:nationality|citizenship|country of (?:citizenship|nationality))",
    "father": r"(?:your )?fathers?(?: s)? (?:full )?name",
    "phone_type": r"(?:phone|mobile|telephone)(?: number)?(?: device)? type|device type"
    r"|type of (?:phone|device|telephone)",
    "current_pay": _YOU + r"(?:current|present) (?:annual |yearly )?(?:ctc|salary|compensation)"
    r"(?: per (?:annum|year))?",
    "expected_pay": _YOU + r"(?:expected|desired) (?:annual |yearly )?(?:ctc|salary|compensation)"
    r"(?: per (?:annum|year))?|(?:annual )?(?:salary|ctc|compensation) expectations?"
    r"|what are your salary expectations",
    "relocate": r"(?:are you |would you be )?(?:willing|open|ready|able|prepared|comfortable)"
    r" (?:to|with|for) (?:relocate|relocating|relocation)",
    "heard": r"(?:how|where) did you (?:first )?(?:hear|find out|learn|(?:come|get) to know)"
    r" (?:about|of) (?:us|our company|(?:this|the) (?:job|role|position|opening|opportunity"
    r"|vacancy|company))|how did you hear (?:about|of) \w+(?: \w+){0,5}",
}
# Where the user found the job, as far as that names a page of the company itself.
_COMPANY_PAGE = re.compile(r"\b(?:careers?|jobs?|web ?site|site|pages?|portal)\b")


# How the facts are named when an answer is worked out from them. Contact details are left out.
_FACT_NAMES = {
    "city": "Current city",
    "country": "Country of residence",
    "employer": "Current employer",
    "designation": "Current job title",
    "skills": "Skills the applicant has used",
    "notice": "Notice period in days",
    "start": "When can you start?",
    "years": "Total years of experience",
    "degree": "Highest degree",
    "field": "Field of study",
    "college": "College",
    "graduation": "Year of graduation",
}
# A corrected fact makes the other one doubtful, so that one is not used any more.
_GOES_WITH = {"region": "city", "state": "city", "start": "notice", "notice": "start"}
_FACT = "fact:"
MAX_KNOWN_LENGTH = 200
# Many forms only ask for the level.
_LEVELS = (
    (re.compile(r"b ?(?:tech|e|sc|ca|com|a|s)?|bachelor.*"), "Bachelor's"),
    (re.compile(r"m ?(?:tech|e|sc|ca|com|a|s|ba)|master.*"), "Master's"),
)


@dataclass(frozen=True)
class Unknown:
    """A question nobody answered yet, with what can be chosen."""

    question: str
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class Known:
    question: str
    answer: str


# Finds, for new questions, the saved questions that mean the same.
type Match = Callable[[list[str], list[str]], dict[str, str]]
# Finds the answers that follow from what is known.
type WorkOut = Callable[[list[Unknown], list[Known]], dict[str, str]]


def is_never_kept(question: str) -> bool:
    """Whether only the user may answer this, each time."""
    return bool(_NEVER_KEPT.search(normalise(question)))


def is_personal(question: str) -> bool:
    """Whether the answer is about the user as a person."""
    return bool(_PERSONAL.search(normalise(question)))


def is_unhelpful(question: str) -> bool:
    """Whether an answer that a form does not require would hardly help the application."""
    text = normalise(question)
    if _MAY_WORK.search(text) or re.search(r"\b(?:visas?|sponsor\w*|authori[sz]\w+)\b", text):
        return False
    return is_personal(question) or bool(_MONEY.search(text) or _UNHELPFUL.search(text))


def is_closed(question: str) -> bool:
    """Whether a short answer is enough, also if the form has room for a long one."""
    text = normalise(question)
    is_short = len(text.split()) <= MAX_CLOSED_WORDS and not _OPEN.search(text)
    return is_short and bool(_CLOSED.search(text))


class AnswerBook:
    def __init__(
        self,
        conn: sqlite3.Connection,
        contact: Contact,
        profile: Profile,
        match: Match | None = None,
        resume: Resume | None = None,
        work_out: WorkOut | None = None,
        wishes: Mapping[str, str] | None = None,
        skills: Sequence[SkillChoice] = (),
        tell: Callable[[str], None] = lambda _: None,
    ) -> None:
        self._conn = conn
        join_answers(conn)
        self._facts = facts_known(contact, profile, resume)
        self.full_name = contact.name
        self.dial_code = next(iter(self._facts.get("dial_code", [])), "")
        self._tell = tell
        # For the parts of a form that take a list. Without a resume or a job they are not known.
        self.jobs = work_history(resume) if resume else []
        self.skills = list(skills)
        # What was entered there once, so that changes by the user stay.
        self.entered: set[str] = set()
        self._match = match
        # New question to the saved one with the same meaning, or None if there is none.
        self._same: dict[tuple[str, str], str | None] = {}
        self._work_out = work_out
        # What the user looks for in a job, as questions and answers.
        self._wishes = dict(wishes or {})
        self._worked_out: dict[tuple[str, str], str | None] = {}
        # Without a resume it is not known where the user worked.
        self._employers = (
            {normalise_company(job.company) for job in resume.experience} if resume else None
        )
        self._may_work_in = [normalise(c) for c in profile.work_authorised_countries]

    def prepare(self, questions: list[str], company: str = "") -> None:
        """Compare the questions that are not known with the saved ones, all in one go."""
        employer = normalise_company(company)
        new = {
            normalise(q): q
            for q in questions
            if not is_never_kept(q) and (normalise(q), employer) not in self._same
        }
        new = {text: q for text, q in new.items() if text and not self.find(q, company)}
        rows = self._conn.execute(
            "SELECT question FROM qa_memory WHERE company_norm IN ('', ?) ORDER BY updated_at DESC",
            (employer,),
        )
        saved = [row["question"] for row in rows]
        if not (self._match and new and saved):
            return
        found = self._match(list(new.values()), saved)
        for text, question in new.items():
            self._same[text, employer] = found.get(question)

    def work_out(self, questions: Iterable[Unknown], company: str = "") -> None:
        """Let the AI conclude answers from what the user said before, all in one go."""
        employer = normalise_company(company)
        new: dict[str, Unknown] = {}
        for unknown in questions:
            text = normalise(unknown.question)
            is_private = is_never_kept(text) or is_personal(text) or _MONEY.search(text)
            if not text or is_private or _OPEN.search(text) or (text, employer) in self._worked_out:
                continue
            if not self.find(unknown.question, company):
                new[text] = unknown
        known = self._known(employer) if new and self._work_out else []
        if not (self._work_out and known):
            return
        found = self._work_out(list(new.values()), known)
        for text, unknown in new.items():
            self._worked_out[text, employer] = found.get(unknown.question)

    def _known(self, employer: str) -> list[Known]:
        """What may be sent to the AI: nothing personal, no pay and no contact details."""
        rows = self._conn.execute(
            "SELECT question, answer FROM qa_memory WHERE company_norm IN ('', ?)"
            " ORDER BY updated_at DESC",
            (employer,),
        )
        named = {fact: self._fact(fact, employer) for fact in _FACT_NAMES}
        facts = [Known(_FACT_NAMES[fact], values[0]) for fact, values in named.items() if values]
        facts += [Known(question, answer) for question, answer in self._wishes.items() if answer]
        for row in rows:
            text = normalise(row["question"])
            is_private = is_never_kept(text) or is_personal(text) or _MONEY.search(text)
            if (
                is_private
                or len(row["answer"]) > MAX_KNOWN_LENGTH
                or _CONTACT.search(row["answer"])
            ):
                continue
            facts.append(Known(row["question"], row["answer"]))
        return facts

    def is_certain(self, question: str, company: str = "") -> bool:
        """Whether the user need not look at this answer again. False for what was worked out,
        and for personal answers, since visas for example depend on where the job is."""
        if is_personal(question):
            return False
        text, employer = normalise(question), normalise_company(company)
        if self._saved(text, employer):
            return True
        return not (self._worked_out.get((text, employer)) or self._worked_at(text, employer))

    def find(self, question: str, company: str = "") -> list[str]:
        """Possible wordings of the answer, best first. Empty if it is not known."""
        text, employer = normalise(question), normalise_company(company)
        if not text or is_never_kept(question):
            return []
        asked = _facts_asked(question)
        if saved := self._saved(text, employer):
            # Lists have "Maharashtra", "MH" or both.
            return saved + (state_names(saved[0]) if "state" in asked else [])
        for fact in asked:
            if known := self._fact(fact, employer):
                return known + (state_names(known[0]) if fact == "state" else [])
        same = self._same.get((text, employer))
        if same and (saved := self._saved(normalise(same), employer)):
            return saved
        if _MAY_WORK.search(text) and "sponsor" not in text and " not " not in text:
            home = normalise(next(iter(self._facts.get("country", [])), ""))
            place = f"{text} {home}" if _WHERE_THEY_LIVE.search(text) else text
            named = [country for country in self._may_work_in if contains_phrase(place, country)]
            return ["Yes"] if named else []
        if was_there := self._worked_at(text, employer):
            return [was_there]
        worked_out = self._worked_out.get((text, employer))
        return [worked_out] if worked_out else []

    def _fact(self, fact: str, employer: str) -> list[str]:
        """What the user corrected it to, or else what the resume or profile says."""
        if corrected := self._corrected(fact, employer):
            return corrected
        other = _GOES_WITH.get(fact)
        if other and self._corrected(other, employer):
            return []
        return self._facts.get(fact, [])

    def _corrected(self, fact: str, employer: str) -> list[str]:
        row = self._conn.execute(
            "SELECT answer FROM qa_memory WHERE meaning = ? AND company_norm IN ('', ?)"
            " ORDER BY company_norm DESC, updated_at DESC LIMIT 1",
            (_FACT + fact, employer),
        ).fetchone()
        return [row["answer"]] if row else []

    def _worked_at(self, text: str, employer: str) -> str | None:
        """Whether the user has worked at this company, by the jobs in their resume."""
        if self._employers is None or not employer or _SOMEONE_ELSE.search(text):
            return None
        is_here = contains_phrase(text, employer) or bool(
            re.search(r"\b(?:us|here|our company|this company|(?:us|company) before)$", text)
        )
        if not (is_here and is_closed(text) and _BEFORE.search(text) and _WORKED_HERE.search(text)):
            return None
        return "Yes" if employer in self._employers else "No"

    def _saved(self, text: str, employer: str) -> list[str]:
        row = self._conn.execute(
            "SELECT answer FROM qa_memory WHERE question_norm = ? AND company_norm IN ('', ?)"
            " ORDER BY company_norm DESC LIMIT 1",
            (text, employer),
        ).fetchone()
        return [row["answer"]] if row else []

    def remember(
        self,
        question: str,
        answer: str,
        company: str = "",
        *,
        long_text: bool = False,
        instead_of: str = "",
    ) -> bool:
        """Store the user's answer. Returns whether it was stored.

        `instead_of` is what was filled in, if the user changed that. The new answer then counts for
        every wording of the question, so that the old one does not come back.
        """
        text, employer = normalise(question), normalise_company(company)
        if not text or not answer.strip() or is_never_kept(question):
            return False
        about = re.sub(r"\bthe us\b", "", text)  # the country, not the company
        is_essay = long_text and len(answer.split()) > MAX_FACT_WORDS
        specific = not _REFERRAL.match(text) and (
            is_essay or bool(_ABOUT_COMPANY.search(about)) or contains_phrase(text, employer)
        )
        specific = specific or _names_company_page(question, answer, employer)
        if specific and not employer:
            return False
        answer, scope = answer.strip(), employer if specific else ""
        known = self.find(question, company)
        meaning = self._meaning(question, employer)
        is_linked = self._own_meaning(text, scope) not in (None, text)
        is_new = bool(known) and normalise(answer) not in map(normalise, known)
        is_correction = is_new and (is_linked or _contradicts(question, known, instead_of, answer))
        # Another form may offer other choices, so this may only count for this wording. But the
        # same answer to the same question in other words is one answer.
        is_repeated = bool(known) and not is_new and meaning.removeprefix(_FACT) not in self._facts
        if known and not (is_correction or is_linked or is_repeated):
            meaning = text
        with transaction(self._conn):
            self._conn.execute(
                "INSERT INTO qa_memory (question_norm, question, answer, company_norm, source,"
                " updated_at, meaning) VALUES (?, ?, ?, ?, 'user', ?, ?)"
                " ON CONFLICT (question_norm, company_norm) DO UPDATE SET answer = excluded.answer,"
                " updated_at = excluded.updated_at, meaning = excluded.meaning",
                (text, question, answer, scope, utc_text(), meaning),
            )
            if is_correction:
                self._correct_others(meaning, scope, answer)
        if is_correction:
            shown = "" if is_personal(question) else f": {answer}"
            self._tell(f'Learned your new answer to "{question}"{shown}')
        return True

    def _meaning(self, question: str, employer: str) -> str:
        """What stands for all wordings of this question."""
        if fact := next(iter(_facts_asked(question)), None):
            return _FACT + fact
        text = normalise(question)
        own = self._own_meaning(text, employer) or self._own_meaning(text, "")
        same = normalise(self._same.get((text, employer)) or "")
        if own in (None, text) and same:
            own = self._own_meaning(same, employer) or self._own_meaning(same, "")
        return own or text

    def _own_meaning(self, text: str, scope: str) -> str | None:
        row = self._conn.execute(
            "SELECT meaning FROM qa_memory WHERE question_norm = ? AND company_norm = ?",
            (text, scope),
        ).fetchone()
        return str(row["meaning"]) if row else None

    def _correct_others(self, meaning: str, scope: str, answer: str) -> None:
        rows = self._conn.execute(
            "SELECT id, question, meaning FROM qa_memory WHERE company_norm = ?", (scope,)
        ).fetchall()
        for row in rows:
            facts = [_FACT + fact for fact in _facts_asked(row["question"])]
            if meaning in (row["meaning"], *facts):
                self._conn.execute(
                    "UPDATE qa_memory SET answer = ?, updated_at = ?, meaning = ? WHERE id = ?",
                    (answer, utc_text(), meaning, row["id"]),
                )


def _names_company_page(question: str, answer: str, employer: str) -> bool:
    """Whether the job was found on this company's own page: "Acme Careers Page"."""
    said, first = normalise(answer), employer.partition(" ")[0]
    if first in PORTAL_DOMAINS:
        return False  # "LinkedIn Jobs" is true for every company, also when LinkedIn is one
    is_there = contains_phrase(said, first) and bool(_COMPANY_PAGE.search(said))
    return bool(_REFERRAL.match(normalise(question))) and is_there


def join_answers(conn: sqlite3.Connection) -> None:
    """Join answers saved earlier that belong to one question, such as "Pin Code" and "Postal Code".

    Only the same answers are joined, since a form may have offered other choices.
    """
    rows = conn.execute(
        "SELECT id, question, question_norm, answer, company_norm, meaning FROM qa_memory"
        " ORDER BY updated_at DESC, id DESC"
    ).fetchall()
    answers: dict[tuple[str, str], str] = {}
    changes = []
    for row in rows:
        topic = next((fact for fact in _facts_asked(row["question"]) if fact in _TOPICS), None)
        if topic is None:
            continue
        # The newest one counts for new wordings.
        newest = answers.setdefault((topic, row["company_norm"]), normalise(row["answer"]))
        if row["meaning"] == row["question_norm"] and normalise(row["answer"]) == newest:
            changes.append((_FACT + topic, row["id"]))
    companies = [row[0] for row in conn.execute("SELECT DISTINCT company_norm FROM jobs")]
    moves = {
        row["id"]: company
        for row in rows
        if not row["company_norm"] and _REFERRAL.match(row["question_norm"])
        for company in companies
        if _names_company_page(row["question"], row["answer"], company)
    }
    if changes or moves:
        with transaction(conn):
            conn.executemany("UPDATE qa_memory SET meaning = ? WHERE id = ?", changes)
            conn.executemany(
                "UPDATE OR IGNORE qa_memory SET company_norm = ? WHERE id = ?",
                [(company, answer_id) for answer_id, company in moves.items()],
            )


def saved_answers(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """What the user answered, one entry for each question however often it was worded."""
    join_answers(conn)
    entries: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in conn.execute(
        "SELECT id, question, answer, company_norm, meaning FROM qa_memory ORDER BY id"
    ):
        key = (row["meaning"] or row["question"], row["company_norm"], normalise(row["answer"]))
        if entry := entries.get(key):
            entry["also"].append(row["question"])
        else:
            entries[key] = {
                "id": row["id"],
                "question": row["question"],
                "also": [],
                "answer": row["answer"],
                "company": row["company_norm"],
                "personal": is_personal(row["question"]),
            }
    return sorted(entries.values(), key=lambda entry: entry["question"].casefold())


def forget_answer(conn: sqlite3.Connection, answer_id: int) -> None:
    """Forget an answer in every wording of its question, so that it does not come back."""
    conn.execute(
        "DELETE FROM qa_memory WHERE id = ? OR (meaning != '' AND (meaning, company_norm) ="
        " (SELECT meaning, company_norm FROM qa_memory WHERE id = ?))",
        (answer_id, answer_id),
    )


def change_answer(conn: sqlite3.Connection, answer_id: int, answer: str) -> bool:
    """Change a saved answer and those to other wordings of its question. False if it is gone."""
    changed = conn.execute(
        "UPDATE qa_memory SET answer = ?, updated_at = ? WHERE id = ? OR (meaning, company_norm) ="
        " (SELECT meaning, company_norm FROM qa_memory WHERE id = ?)",
        (answer.strip(), utc_text(), answer_id, answer_id),
    )
    return bool(changed.rowcount)


def facts_known(
    contact: Contact, profile: Profile, resume: Resume | None = None
) -> dict[str, list[str]]:
    """What the resume and the profile say about the user."""
    return _facts(contact, profile, resume) | (_resume_facts(resume) if resume else {})


def forget_corrections(
    conn: sqlite3.Connection, before: dict[str, list[str]], now: dict[str, list[str]]
) -> None:
    """The user changed these facts in the profile or resume, which is newer than a correction."""
    changed = {fact for fact in before | now if before.get(fact) != now.get(fact)}
    for fact in sorted(changed):
        conn.execute("DELETE FROM qa_memory WHERE meaning = ?", (_FACT + fact,))


def _facts_asked(question: str) -> list[str]:
    """The facts that this question asks for, if it asks for nothing else."""
    plain = normalise(_EXAMPLE.sub(" ", question))
    return [
        fact
        for fact, pattern in (_FACTS | _TOPICS).items()
        if re.fullmatch(f"{_ASKING}(?:{pattern}){_IF_ANY}", plain)
    ]


def _contradicts(question: str, known: list[str], before: str, now: str) -> bool:
    """Whether the user replaced what was known, and did not just pick another wording of it."""
    if not before:
        return False
    if normalise(before) in map(normalise, known):
        return True
    number = next((answer for answer in known if NUMBER.fullmatch(answer)), None)
    # "1-3 years" goes with 1 year, but not "3-5 years".
    return bool(number and NUMBER.search(now)) and not fits(now, question, number or "", ())


def _resume_facts(resume: Resume) -> dict[str, list[str]]:
    skills = dict.fromkeys(skill for group in resume.skills for skill in group.skills)
    facts = {"skills": [", ".join(skills)]} if skills else {}
    if job := current_job(resume):
        # "Junior Engineer - Internship" is a title with the kind of work behind it.
        title = re.split(r"\s+[-\u2013\u2014]\s+", job.role)[0]
        facts |= {"employer": [job.company], "designation": [title]}
    return facts


def _region(city: str | None, resume: Resume | None) -> str | None:
    """The city with its state, as the resume has it for a job there."""
    places = [job.location for job in resume.experience] if resume else []
    named = (place for place in places if city and place.startswith(f"{city}, "))
    return next(named, None)


def _level(degree: str) -> list[str]:
    for pattern, level in _LEVELS:
        if pattern.fullmatch(normalise(degree)):
            names = [f"{level} Degree", level, level.replace("'", "")]
            is_technology = normalise(degree).endswith("tech")
            return [*names, f"{level[:-2]} of Technology"] if is_technology else names
    return []


def _facts(contact: Contact, profile: Profile, resume: Resume | None) -> dict[str, list[str]]:
    first, _, last = contact.name.partition(" ")
    links = {link.text.casefold(): link.url for link in contact.links}
    facts: dict[str, list[str | None]] = {
        "name": [contact.name],
        "first_name": [first],
        "last_name": [last.rpartition(" ")[2]],
        "email": [contact.email],
        "phone": [contact.phone],
        "city": [profile.current_location or contact.city],
    }
    if region := _region(facts["city"][0], resume):
        facts["city"].append(region)  # tells it apart from places with the same name
        facts["region"] = [region]
        facts["state"] = [region.partition(", ")[2]]
    if is_in_india(facts["city"][0] or ""):
        facts["country"] = ["India"]
        facts["dial_code"] = ["+91"]
    if written := re.match(r"\+\d{1,3}(?=[\s-])", contact.phone):
        facts["dial_code"] = [written[0]]
    facts |= {site: [links.get(site)] for site in ("linkedin", "github", "leetcode")}
    if (days := profile.notice_period_days) is not None:
        facts["notice"] = [str(days), f"{days} days"]
        if days == 0:
            facts["start"] = ["Immediately", "Immediate", "Immediate joiner", "0", "0 days"]
            facts["notice"] += ["Immediate", "Immediately", "Immediate joiner", "No notice period"]
            facts["notice"] += ["Immediately available", "Available immediately"]
    if (years := profile.years_experience) is not None:
        facts["years"] = [f"{years:g}", f"{years:g} year" + ("" if years == 1 else "s")]
    if profile.education:
        latest = profile.education[0]
        facts["degree"] = [latest.degree, *_level(latest.degree)]
        facts["field"] = [latest.field]
        if latest.field.startswith("Computer Science "):  # many lists only have the short name
            facts["field"].append("Computer Science")
        facts["college"] = [latest.institution]
        facts["graduation"] = [str(latest.graduation_year or "")]
    return {fact: [v for v in values if v] for fact, values in facts.items()}
