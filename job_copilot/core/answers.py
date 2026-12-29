"""Answers to application questions: facts about the user, and answers they gave earlier."""

import re
import sqlite3
from collections.abc import Callable

from job_copilot.core.company_boards import is_in_india
from job_copilot.core.database import transaction, utc_text
from job_copilot.core.jobs import normalise_company
from job_copilot.core.resume import Contact, Resume, current_job
from job_copilot.core.settings import Profile
from job_copilot.core.text import contains_phrase, normalise

# Legal, consent and diversity questions. The user always answers these.
_PERSONAL = re.compile(
    r"\b(?:gender|sex|sexual|orientation|transgender|pronouns?|race|racial|ethnic\w*|hispanic|latin[oax]"
    r"|disab\w+|veterans?|military|religio\w+|castes?|marital|nationality|citizen\w*"
    r"|visas?|sponsor\w*|authori[sz]\w+|legally|work permit|criminal|convict\w+|felony"
    r"|consent\w*|agree|agreements?|divers\w+|acknowledge\w*|certify|declar\w+|privacy|terms"
    r"|date of birth|dob|age|aadha+r|pan|passport|ssn|social security|bank|password|otp|captcha)\b"
)
_ABOUT_COMPANY = re.compile(r"\b(?:why|us|our|this (?:role|position|job|company|team))\b")
# Mentions the company, but the answer is the same everywhere.
_REFERRAL = re.compile(
    r"(?:how|where) did you (?:first )?(?:hear|find|learn|(?:get|come) to know)\b"
)

_LINK = r"(?: profile| account| id)?(?: url| link)*"
_YOU = r"(?:your |candidate |applicant )?"
# The whole question must match, so that "Manager's name" is not taken for "Name".
_ASKING = r"(?:(?:what is|what s|please enter|please provide|please share|enter) )?(?:the )?"
_FACTS = {
    "name": _YOU + r"(?:full |full legal |legal )?name",
    "first_name": _YOU + r"(?:legal )?(?:first|given) name",
    "last_name": _YOU + r"(?:legal )?(?:last|family) name|surname",
    "email": _YOU + r"(?:(?:work|personal|primary) )?(?:e ?mail)(?: address| id)?",
    "phone": _YOU + r"(?:(?:mobile|phone|contact|telephone)(?: phone)?(?: number| no)?|mobile)",
    "linkedin": _YOU + "linked ?in" + _LINK + r"(?: or (?:portfolio|website)(?: url| link)?)?",
    "github": _YOU + "github" + _LINK,
    "leetcode": _YOU + "leetcode" + _LINK,
    "city": _YOU + r"(?:current )?(?:city|location|location city|city of residence)"
    r"|where are you (?:currently )?(?:based|located|living)(?: out of)?",
    "country": _YOU + r"(?:current )?country(?: of residence)?",
    "employer": r"(?:name of )?"
    + _YOU
    + r"(?:current|present) (?:company|employer|organi[sz]ation)"
    r"(?: name)?",
    "designation": _YOU + r"(?:current|present) (?:designation|job title|title|role|position)",
    "skills": _YOU + r"(?:(?:key|technical|top|primary|main|core) )?skills?(?: set| sets)?",
    "notice": _YOU + r"(?:current )?notice period(?: in days| days)?|available to join in days",
    "start": r"(?:your )?(?:(?:current )?notice period (?:and |or )?)?(?:your )?"
    r"(?:earliest|expected|preferred|possible|available)(?: possible)? (?:start|joining) date"
    r"|(?:when|how soon|how early) (?:can|could|are) you (?:able to |available to )?(?:start|join)"
    r"(?: us)?|date available|available from|availability",
    "years": _YOU + r"(?:(?:total )?(?:years of (?:work )?experience|(?:work )?experience in years)"
    r"|total (?:(?:work|professional) )?experience(?:(?: in)? (?:years|yrs))?)",
    "degree": r"(?:highest )?(?:degree|qualification|education|education level|level of education)",
    "college": r"(?:college|university|institution|school)(?: name)?",
    "graduation": r"(?:graduation year|(?:year of )(?:graduation|passing)|passing year)",
}


# Finds, for new questions, the saved questions that mean the same.
type Match = Callable[[list[str], list[str]], dict[str, str]]


def is_personal(question: str) -> bool:
    """Whether only the user may answer this."""
    return bool(_PERSONAL.search(normalise(question)))


class AnswerBook:
    def __init__(
        self,
        conn: sqlite3.Connection,
        contact: Contact,
        profile: Profile,
        match: Match | None = None,
        resume: Resume | None = None,
    ) -> None:
        self._conn = conn
        self._facts = _facts(contact, profile) | (_resume_facts(resume) if resume else {})
        self.full_name = contact.name
        self._match = match
        # New question to the saved one with the same meaning, or None if there is none.
        self._same: dict[tuple[str, str], str | None] = {}

    def prepare(self, questions: list[str], company: str = "") -> None:
        """Compare the questions that are not known with the saved ones, all in one go."""
        employer = normalise_company(company)
        new = {
            normalise(q): q
            for q in questions
            if not is_personal(q) and (normalise(q), employer) not in self._same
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

    def find(self, question: str, company: str = "") -> list[str]:
        """Possible wordings of the answer, best first. Empty if it is not known for certain."""
        text, employer = normalise(question), normalise_company(company)
        if not text or is_personal(question):
            return []
        if saved := self._saved(text, employer):
            return saved
        for fact, pattern in _FACTS.items():
            if re.fullmatch(f"{_ASKING}(?:{pattern})", text):
                return self._facts.get(fact, [])
        same = self._same.get((text, employer))
        return self._saved(normalise(same), employer) if same else []

    def _saved(self, text: str, employer: str) -> list[str]:
        row = self._conn.execute(
            "SELECT answer FROM qa_memory WHERE question_norm = ? AND company_norm IN ('', ?)"
            " ORDER BY company_norm DESC LIMIT 1",
            (text, employer),
        ).fetchone()
        return [row["answer"]] if row else []

    def remember(
        self, question: str, answer: str, company: str = "", *, long_text: bool = False
    ) -> bool:
        """Store the user's answer. Returns whether it was stored."""
        text, employer = normalise(question), normalise_company(company)
        if not text or not answer.strip() or is_personal(question):
            return False
        specific = not _REFERRAL.match(text) and (
            long_text or bool(_ABOUT_COMPANY.search(text)) or contains_phrase(text, employer)
        )
        if specific and not employer:
            return False
        with transaction(self._conn):
            self._conn.execute(
                "INSERT INTO qa_memory (question_norm, question, answer, company_norm, source,"
                " updated_at) VALUES (?, ?, ?, ?, 'user', ?)"
                " ON CONFLICT (question_norm, company_norm) DO UPDATE SET"
                " answer = excluded.answer, updated_at = excluded.updated_at",
                (text, question, answer.strip(), employer if specific else "", utc_text()),
            )
        return True


def _resume_facts(resume: Resume) -> dict[str, list[str]]:
    skills = dict.fromkeys(skill for group in resume.skills for skill in group.skills)
    facts = {"skills": [", ".join(skills)]} if skills else {}
    if job := current_job(resume):
        # "Junior Engineer - Internship" is a title with the kind of work behind it.
        title = re.split(r"\s+[-\u2013\u2014]\s+", job.role)[0]
        facts |= {"employer": [job.company], "designation": [title]}
    return facts


def _facts(contact: Contact, profile: Profile) -> dict[str, list[str]]:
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
    if is_in_india(facts["city"][0] or ""):
        facts["country"] = ["India"]
    facts |= {site: [links.get(site)] for site in ("linkedin", "github", "leetcode")}
    if (days := profile.notice_period_days) is not None:
        facts["notice"] = [str(days), f"{days} days"]
        if days == 0:
            facts["start"] = ["Immediately", "Immediate", "Immediate joiner", "0", "0 days"]
            facts["notice"] += ["Immediate", "Immediately", "Immediate joiner", "No notice period"]
    if (years := profile.years_experience) is not None:
        facts["years"] = [f"{years:g}", f"{years:g} year" + ("" if years == 1 else "s")]
    if profile.education:
        latest = profile.education[0]
        facts["degree"] = [latest.degree]
        facts["college"] = [latest.institution]
        facts["graduation"] = [str(latest.graduation_year or "")]
    return {fact: [v for v in values if v] for fact, values in facts.items()}
