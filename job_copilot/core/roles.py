"""Job titles to choose from, and those that are close to what the user already looks for."""

from collections.abc import Iterable
from itertools import zip_longest

from job_copilot.core.filters import title_words, usual_name

# Titles that belong together, the most common first. "(Java)" is a skill one must have for it,
# so such a title is only suggested to somebody with that skill.
_KINDS = (
    """
    AI Engineer, Machine Learning Engineer, Generative AI Engineer, LLM Engineer, NLP Engineer,
    Prompt Engineer (Prompt Engineering), Computer Vision Engineer, Deep Learning Engineer,
    Agentic AI Engineer (AI Agents), MLOps Engineer, Conversational AI Engineer, AI Automation
    Engineer, Applied Scientist, AI Research Engineer, AI Consultant, Data Scientist, AIML
    Engineer, AI Developer, Artificial Intelligence Engineer
    """,
    """
    Data Analyst, Data Scientist, Business Analyst, Data Engineer, Business Intelligence Analyst,
    Power BI Developer (Power BI), SQL Developer (SQL), Product Analyst, Reporting Analyst, MIS
    Analyst, Analytics Engineer, ETL Developer (ETL), Decision Scientist, Database Developer,
    Tableau Developer (Tableau), Database Administrator, Data Science, Research Analyst,
    Operations Analyst
    """,
    """
    Software Engineer, Python Developer (Python), Backend Developer, Application Developer,
    Product Engineer, API Developer, Integration Engineer, Solutions Engineer, Graduate Engineer
    Trainee, Associate Engineer, Programmer Analyst, Forward Deployed Engineer, Technology
    Analyst, Automation Engineer, Java Developer (Java), Golang Developer (Go), Django Developer
    (Django), .NET Developer (.NET), C++ Developer (C++), PHP Developer (PHP), Salesforce
    Developer (Salesforce), SAP ABAP Developer (SAP), Embedded Engineer (Embedded C), Blockchain
    Developer (Solidity), Software Development Engineer
    """,
    """
    Full Stack Developer, Frontend Developer, Web Developer, React Developer (React.js), Node.js
    Developer (Node.js), MERN Stack Developer (React.js), JavaScript Developer (JavaScript), UI
    Developer, Next.js Developer (Next.js), Angular Developer (Angular), Vue.js Developer
    (Vue.js), WordPress Developer (WordPress), Shopify Developer (Shopify), MEAN Stack Developer
    (Angular)
    """,
    """
    Mobile App Developer, Android Developer, iOS Developer (Swift), Flutter Developer (Flutter),
    React Native Developer (React Native)
    """,
    """
    DevOps Engineer, Cloud Engineer, Site Reliability Engineer, Platform Engineer, System
    Engineer, Infrastructure Engineer, Build and Release Engineer, Network Engineer, System
    Administrator, AWS Engineer (AWS), Azure Engineer (Azure)
    """,
    """
    QA Engineer, Software Tester, Automation Test Engineer, SDET, Test Engineer, Quality Analyst,
    Performance Test Engineer
    """,
    """
    Security Analyst, Cyber Security Analyst, Security Engineer, SOC Analyst, Penetration Tester,
    Information Security Analyst
    """,
    """
    UI UX Designer, Product Designer, UX Researcher, Graphic Designer, Web Designer, Visual
    Designer, Motion Designer
    """,
    """
    Associate Product Manager, Product Manager, Project Coordinator, Program Manager, Scrum
    Master, Project Manager, Product Owner, Management Trainee
    """,
    """
    Technical Support Engineer, Application Support Engineer, IT Support Engineer, Implementation
    Engineer, Customer Success Engineer, Technical Writer, Developer Advocate
    """,
)


def _read(kind: str) -> list[tuple[str, str]]:
    listed = (" ".join(title.split()).rstrip(")") for title in kind.split(","))
    return [(name, skill) for name, _, skill in (title.partition(" (") for title in listed)]


KINDS = [_read(kind) for kind in _KINDS]


def all_roles() -> list[str]:
    return list(dict.fromkeys(name for kind in KINDS for name, _ in kind))


def suggest_roles(chosen: Iterable[str], skills: Iterable[str]) -> list[str]:
    """Titles like the chosen ones, best first. The kinds with the most chosen titles take turns."""
    wanted = [title_words(title) for title in chosen]
    held = {usual_name(skill) for skill in skills}

    def is_open(name: str, skill: str) -> bool:
        # Somebody who looks for "AI Engineer" finds an "AI Research Engineer" anyway.
        is_covered = any(target <= title_words(name) for target in wanted if target)
        return not is_covered and (not skill or usual_name(skill) in held)

    counts = [sum(title_words(name) in wanted for name, _ in kind) for kind in KINDS]
    ranked = sorted(zip(counts, KINDS, strict=True), key=lambda pair: -pair[0])
    # Without any title in the list, the usual ones are as good a start as any.
    close = [kind for count, kind in ranked if count] or KINDS
    left = [[name for name, skill in kind if is_open(name, skill)] for kind in close]
    turns = (name for turn in zip_longest(*left) for name in turn if name)
    different: dict[frozenset[str], str] = {}
    for name in turns:
        different.setdefault(frozenset(title_words(name)), name)
    return list(different.values())
