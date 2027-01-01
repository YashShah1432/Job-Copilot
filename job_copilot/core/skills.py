"""Which skills of a job are the same as, or covered by, those the user has.

"Cascading Style Sheets" is CSS, and whoever knows Excel knows VLOOKUP. Common cases are known here.
The AI judges the others once, and the answer is kept for every later job (table `skill_links`).
"""

import hashlib
import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from job_copilot.core.database import transaction, utc_text
from job_copilot.core.filters import asks_for, has_skill, skill_spellings, usual_name
from job_copilot.core.requirements import AnyOfSkills
from job_copilot.core.resume import SkillGroup
from job_copilot.core.settings import Profile, load_settings
from job_copilot.core.text import contains_phrase, normalise

MAX_LENGTH, MAX_WORDS = 45, 5


class Relation(StrEnum):
    SAME = "same"  # another name for it
    PART = "part"  # a function or topic that belongs to it
    GENERAL = "general"  # what it is an example of, such as relational databases for MySQL
    NONE = "none"
    REFUSED = "refused"  # the user said no


@dataclass(frozen=True)
class SkillLink:
    wanted: str  # as the job writes it
    held: str  # one of the user's skills, or "" if none covers it
    relation: Relation


# Tools of their own. Knowing something similar does not count for them, so nobody is asked.
_SEPARATE_NAMES = """
Agile,Airflow,Alteryx,Android,Angular,Ansible,ASP.NET,AWS,Azure,Azure DevOps,Bash,Bitbucket,C,C#,
C++,Cassandra,Celery,CI/CD,CI/CD pipelines,Databricks,Django,Docker,Elasticsearch,Figma,Firebase,
Flask,Flutter,GCP,GitLab,Go,Google Cloud,Google Cloud Platform,GraphQL,Hadoop,Hibernate,IAM,iOS,
Java,Jenkins,Jira,jQuery,Kafka,Keras,Kotlin,Kubernetes,LangGraph,Laravel,Linux,LlamaIndex,Looker,
MATLAB,Microsoft Azure,MLflow,NestJS,.NET,Next.js,Oracle,PHP,Power Apps,Power Automate,PySpark,
PyTorch,Qlik Sense,R,RabbitMQ,Redis,Redux,Ruby,Rust,SAP,Salesforce,SAS,Scala,Selenium,
Semantic Kernel,ServiceNow,SharePoint,Snowflake,Spark,Spring,Spring Boot,SPSS,Swift,Tableau,
TensorFlow,Terraform,TypeScript,Vertex AI,Vue.js
"""
_SEPARATE = frozenset(usual_name(name) for name in _SEPARATE_NAMES.split(","))
_PARTS = {
    "Excel": "VLOOKUP,HLOOKUP,XLOOKUP,INDEX MATCH,Pivot Tables,Pivot Charts,Conditional Formatting,"
    "Excel formulas,Excel functions,Spreadsheets",
    "SQL": "SQL queries,Joins,Subqueries,CTEs,Window Functions,Aggregations,Stored Procedures",
    "Power BI": "Power BI dashboards,Power BI reports,Power BI Desktop,DAX measures",
    "Python": "Python scripting,Python programming,List comprehensions",
    "JavaScript": "ES6,JSON,DOM,DOM manipulation,AJAX,Fetch API",
    "React.js": "React Hooks,JSX,React components",
    "HTML": "Semantic HTML,HTML forms",
    "CSS": "Flexbox,CSS Grid,Media Queries,Responsive Design,Responsive Web Design",
    "Machine Learning": "Supervised Learning,Unsupervised Learning,Classification,Regression,"
    "Clustering,Model Evaluation",
    "RAG": "Retrieval Augmented Generation,Semantic Search,Vector Search,Document Chunking",
    "Git": "Version Control,Version control systems,Source control",
    "REST APIs": "API integration,API integrations,Web APIs",
}
_GENERAL = {
    "MySQL": "Relational Databases,RDBMS,Databases,Database,DBMS,Database Management",
    "PostgreSQL": "Relational Databases,RDBMS,Databases,Database,DBMS,Database Management",
    "MongoDB": "NoSQL,NoSQL Databases",
    "GitHub": "Version Control,Version control systems",
}
_KNOWN: dict[str, list[tuple[str, Relation]]] = {}
for _relation, _table in ((Relation.PART, _PARTS), (Relation.GENERAL, _GENERAL)):
    for _held, _names in _table.items():
        for _name in _names.split(","):
            _KNOWN.setdefault(usual_name(_name), []).append((_held, _relation))


def known_link(wanted: str, skills: Iterable[str]) -> SkillLink | None:
    """What is certain without the AI, if the user has such a skill."""
    by_name = {usual_name(skill): skill for skill in skills}
    for spelling in skill_spellings(wanted):
        for held, relation in _KNOWN.get(spelling, ()):
            if mine := by_name.get(usual_name(held)):
                return SkillLink(wanted, mine, relation)
    return None


def is_skill_name(text: str) -> bool:
    """Whether a text from a job can be the name of a skill. Anything else never gets further."""
    is_short = len(text) <= MAX_LENGTH and len(text.split()) <= MAX_WORDS
    return is_short and bool(re.fullmatch(r"\w[\w .,+#/&()'-]*", text))


# Words of a wish that is too vague for a resume.
_VAGUE = re.compile(
    r"\btools?$|\b(?:and|or|tools|frameworks?|technolog(?:y|ies)|techniques?|technical|modern|large|various"
    r"|similar|other|related|basic|knowledge|experience|understanding|skills?|strong|good)\b",
    re.IGNORECASE,
)
MAX_RESUME_WORDS = 4


@dataclass(frozen=True)
class Covered:
    """What a job wants that the user's skills cover, by the user's own skill."""

    inside: Mapping[str, Sequence[str]] = field(default_factory=dict)  # Excel (VLOOKUP)
    beside: Mapping[str, Sequence[str]] = field(default_factory=dict)  # HTML, Web Development


def for_resume(needs: Iterable[AnyOfSkills], profile: Profile) -> Covered:
    """What a job wants that the user's skills cover, to be named with them on the resume.

    Only what the job names itself, and only a real name of a skill.
    """
    own = {normalise(skill) for skill in profile.skills}
    inside: dict[str, list[str]] = {}
    beside: dict[str, list[str]] = {}
    for text in (skill for group in needs for skill in group.any_of):
        held, wanted = profile.related.get(usual_name(text)), text
        if not held:
            wanted = text.partition("(")[0].strip()
            held = _other_wording(wanted, profile.skills)
        is_name = is_skill_name(wanted) and len(wanted.split()) <= MAX_RESUME_WORDS
        if not held or not is_name or _VAGUE.search(wanted) or normalise(wanted) in own:
            continue
        names = (beside if usual_name(text) in profile.general else inside).setdefault(held, [])
        if usual_name(wanted) not in map(usual_name, names):
            is_plain = wanted == wanted.casefold()
            names.append(wanted[0].upper() + wanted[1:] if is_plain else wanted)
    return Covered(inside, beside)


def _other_wording(wanted: str, skills: Iterable[str]) -> str | None:
    """The user's skill that is only called differently, such as EDA. Not "HTML" for "HTML5"."""
    letters = re.sub(r"[\W\d]", "", wanted).casefold()
    for skill in skills:
        own = re.sub(r"[\W\d]", "", skill).casefold()
        if usual_name(skill) == usual_name(wanted) and letters[:4] != own[:4]:
            return skill
    return None


@dataclass(frozen=True)
class SkillChoice:
    """A skill to enter in a form, in the words it may have there. The job's own come first."""

    names: tuple[str, ...]

    def fits(self, shown: str) -> bool:
        """Whether an entry of a form is this skill, such as "Microsoft Excel" for Excel."""
        mine = {spelling for name in self.names for spelling in skill_spellings(name)}
        return bool(mine & set(skill_spellings(shown)))


def skills_to_enter(
    needs: Iterable[AnyOfSkills], jd_text: str, groups: Iterable[SkillGroup], profile: Profile
) -> list[SkillChoice]:
    """The user's skills for a form that takes only some, the most useful for the job first.

    First what the job requires, then what else it mentions, then skills that go with these.
    `groups` are the skills as the resume has them. Without any mention, they come in its order.
    """
    # Without what stands in brackets there, as in "Vector Databases (Chroma, FAISS)".
    lines = [[skill.partition(" (")[0] for skill in group.skills] for group in groups]
    found: dict[str, SkillChoice] = {}
    used: set[str] = set()

    def add(held: str, *wanted: str) -> None:
        used.add(usual_name(held))
        names = tuple(dict.fromkeys([*wanted, held]))
        found.setdefault(usual_name(names[0]), SkillChoice(names))

    for text in (skill for group in needs for skill in group.any_of):
        named = (skill for skill in profile.skills if SkillChoice((skill,)).fits(text))
        if held := next(named, None) or profile.related.get(usual_name(text)):
            add(held, text)
    for skill in profile.skills:
        if usual_name(skill) not in used and asks_for(jd_text, skill):
            add(skill)
    matches = [sum(usual_name(skill) in used for skill in line) for line in lines]
    for count, line in sorted(zip(matches, lines, strict=True), key=lambda pair: -pair[0]):
        for skill in line if count or not any(matches) else ():
            if usual_name(skill) not in used:
                add(skill)
    return list(found.values())


class SkillLinks:
    """The judgements so far. Those that found nothing count until the user has new skills."""

    def __init__(self, conn: sqlite3.Connection, skills: Iterable[str]) -> None:
        self._conn = conn
        self.skills = list(skills)
        names = "\n".join(sorted({usual_name(skill) for skill in self.skills}))
        self._checked_with = hashlib.sha256(names.encode()).hexdigest()[:16]

    def related(self) -> dict[str, str]:
        """The user's skill that covers a wanted one, by the wanted one's usual name."""
        return {usual_name(link.wanted): link.held for link in self.all()}

    def tell(self, profile: Profile) -> None:
        """Let the profile know them."""
        profile.related = self.related()
        general = (link.wanted for link in self.all() if link.relation is Relation.GENERAL)
        profile.general = frozenset(map(usual_name, general))

    def all(self) -> list[SkillLink]:
        """Those that count, the newest first."""
        by_name = {usual_name(skill): skill for skill in self.skills}
        rows = self._conn.execute(
            "SELECT shown, held, relation FROM skill_links WHERE relation NOT IN (?, ?)"
            " ORDER BY created_at DESC, shown",
            (Relation.NONE, Relation.REFUSED),
        )
        return [
            SkillLink(row["shown"], mine, Relation(row["relation"]))
            for row in rows
            if (mine := by_name.get(usual_name(row["held"])))
        ]

    def open(self, wanted: Iterable[str]) -> list[str]:
        """Those that nobody has judged yet, without what the user has anyway."""
        rows = self._conn.execute("SELECT wanted, held, relation, checked_with FROM skill_links")
        held = {usual_name(skill) for skill in self.skills}
        judged = {
            row["wanted"]
            for row in rows
            if row["relation"] == Relation.REFUSED
            or row["checked_with"] == self._checked_with
            or usual_name(row["held"]) in held
        }
        found = {
            name: text
            for text in wanted
            if (name := usual_name(text)) not in judged
            and name not in _SEPARATE
            and is_skill_name(text)
            and not has_skill(text, self.skills)
        }
        return list(found.values())

    def save(self, links: Iterable[SkillLink]) -> None:
        with transaction(self._conn):
            for link in links:
                self._conn.execute(
                    "INSERT INTO skill_links (wanted, shown, held, relation, checked_with,"
                    " created_at) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (wanted) DO UPDATE SET"
                    " held = excluded.held, relation = excluded.relation,"
                    " checked_with = excluded.checked_with, created_at = excluded.created_at"
                    " WHERE relation != ?",
                    (
                        usual_name(link.wanted),
                        link.wanted,
                        link.held,
                        link.relation,
                        self._checked_with,
                        utc_text(),
                        Relation.REFUSED,
                    ),
                )

    def refuse(self, wanted: str) -> None:
        """The user does not know this skill, whatever it is close to."""
        with transaction(self._conn):
            self._conn.execute(
                "UPDATE skill_links SET relation = ?, created_at = ? WHERE wanted = ?",
                (Relation.REFUSED, utc_text(), usual_name(wanted)),
            )


def was_refused_since(conn: sqlite3.Connection, moment: str, text: str) -> bool:
    """Whether the user refused a skill after this moment that the text names."""
    rows = conn.execute(
        "SELECT shown FROM skill_links WHERE relation = ? AND created_at >= ?",
        (Relation.REFUSED, moment),
    )
    said = normalise(text)
    return any(contains_phrase(said, normalise(row["shown"])) for row in rows)


def load_profile(data_dir: Path, conn: sqlite3.Connection) -> Profile:
    """The user's profile, which also knows the skills that theirs cover."""
    profile = load_settings(data_dir / "profile.json", Profile)
    SkillLinks(conn, profile.skills).tell(profile)
    return profile
