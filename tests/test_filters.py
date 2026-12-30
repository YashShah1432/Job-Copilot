from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from job_copilot.core.filters import Listing, Reason, check_listing, check_requirements
from job_copilot.core.pay import find_pay
from job_copilot.core.requirements import (
    AnyOfSkills,
    Authorisation,
    EducationNeeds,
    Experience,
    Notice,
    Requirements,
    Workplace,
)
from job_copilot.core.settings import Config, Education, Profile

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
CONFIG = Config(job_titles=["Software Engineer"], preferred_locations=["Pune"], max_experience=3)
# One year of internships and no full-time work.
INTERN = Profile(
    years_experience=1,
    full_time_years=0,
    skills=["Python", "SQL", "REST APIs", "React.js", "LLMs"],
    education=[Education(degree="B.Tech", graduation_year=2026)],
    notice_period_days=30,
    work_authorised_countries=["India"],
)


def listing(**changes: Any) -> Listing:
    values: dict[str, Any] = {"company": "Acme", "title": "Software Engineer"}
    return Listing(**(values | changes))


def listing_reason(config: Config = CONFIG, jd: str = "", **changes: Any) -> Reason | None:
    return check_listing(listing(**changes), jd, config, NOW).reason


def jd_reason(
    config: Config = CONFIG, profile: Profile = INTERN, card: Listing | None = None, **needs: Any
) -> Reason | None:
    return check_requirements(
        card or listing(location="Pune"), Requirements(**needs), config, profile
    ).reason


@pytest.mark.parametrize(
    ("title", "matches"),
    [
        ("Software Engineer", True),
        ("SDE - Backend", True),
        ("Python Software Developer (Remote)", True),
        ("Software Development Engineer", True),
        ("Sales Engineer", False),
        ("", True),
    ],
)
def test_title(title: str, matches: bool) -> None:
    assert listing_reason(title=title) == (None if matches else Reason.TITLE_MISMATCH)


@pytest.mark.parametrize(
    ("title", "skipped"),
    [
        ("Senior Software Engineer", True),
        ("Sr. Software Engineer", True),
        ("Software Engineer - Team Lead", True),
        ("Software Engineer II", True),
        ("SDE-2", True),
        ("Distinguished Software Engineer", True),
        ("Software Engineer, Lead Generation", False),
        ("Software Engineer I", False),
        ("Software Engineer - 2 openings", False),
        ("Leadership Tools Software Engineer", False),
    ],
)
def test_fresher_mode(title: str, skipped: bool) -> None:
    fresher = CONFIG.model_copy(update={"fresher_mode": True})
    assert listing_reason(fresher, title=title) == (Reason.SENIORITY_TAG if skipped else None)
    assert listing_reason(title=title) is None


def test_blacklist_keywords_and_age() -> None:
    config = CONFIG.model_copy(
        update={
            "blacklisted_companies": ["Acme Ltd"],
            "excluded_keywords": ["unpaid"],
            "posted_within_hours": 24,
        }
    )
    assert listing_reason(config, company="ACME Pvt. Ltd.") == Reason.BLACKLISTED_COMPANY
    assert listing_reason(config, company="Acmetric") is None
    assert listing_reason(config, "This is an UNPAID role.", company="B") == Reason.EXCLUDED_KEYWORD
    assert (
        listing_reason(config, company="B", posted_at=NOW - timedelta(hours=24)) == Reason.TOO_OLD
    )
    assert listing_reason(config, company="B", posted_at=NOW - timedelta(hours=23)) is None


@pytest.mark.parametrize(
    ("low", "high", "no_internships", "passes"),
    [
        (3, None, False, False),
        (0, 2, False, True),
        (1, None, False, True),
        (0, 0, False, True),
        (1, 3, True, False),
        (0, 1, True, True),
        (None, None, False, True),
    ],
)
def test_experience(
    low: float | None, high: float | None, no_internships: bool, passes: bool
) -> None:
    needs = Experience(
        min_years=low, max_years=high, excludes_internships=no_internships, quote="q"
    )
    assert jd_reason(experience=needs) == (None if passes else Reason.EXPERIENCE_MISMATCH)


@pytest.mark.parametrize("title", ["Software Engineer", "Associate Software Engineer"])
def test_missing_experience_is_never_a_reason_to_skip(title: str) -> None:
    fresher = CONFIG.model_copy(update={"fresher_mode": True, "max_experience": 0})
    assert listing_reason(fresher, "Python and SQL.", title=title) is None
    verdict = check_requirements(
        listing(title=title, location="Pune"), Requirements(), fresher, INTERN
    )
    assert verdict.passed
    assert "Experience is not stated." in verdict.notes


@pytest.mark.parametrize(
    "title",
    [
        "Senior Software Engineer",
        "Lead Software Engineer",
        "Software Engineer Manager",
        "Software Engineer / Data Scientist 2",
    ],
)
def test_a_senior_title_is_skipped_for_freshers_only(title: str) -> None:
    fresher = CONFIG.model_copy(update={"fresher_mode": True})
    assert listing_reason(fresher, title=title) == Reason.SENIORITY_TAG
    assert listing_reason(title=title) is None


@pytest.mark.parametrize(
    ("title", "is_kept"),
    [
        ("Software Engineer | 10+ Years", False),
        ("Software Engineer (4 to 6 yrs)", False),
        ("Software Engineer - 5 Years Exp", False),
        ("Software Engineer 3-6 years", True),  # three years are within the limit
        ("Software Engineer (0-2 Years)", True),
        ("Software Engineer, 24 openings", True),
        ("Software Engineer, 2026 batch", True),
    ],
)
def test_the_years_in_a_title_need_no_description(title: str, is_kept: bool) -> None:
    expected = None if is_kept else Reason.EXPERIENCE_MISMATCH
    assert listing_reason(title=title) == expected
    assert listing_reason(CONFIG.model_copy(update={"max_experience": None}), title=title) is None


def test_experience_is_limited_by_the_users_own_range() -> None:
    veteran = INTERN.model_copy(update={"years_experience": 6, "full_time_years": 6})
    needs = Experience(min_years=5, quote="5+ years")
    assert jd_reason(profile=veteran, experience=needs) == Reason.EXPERIENCE_MISMATCH


def test_education() -> None:
    assert jd_reason(education=EducationNeeds(minimum_degree="bachelor", quote="q")) is None
    masters = EducationNeeds(minimum_degree="master", quote="q")
    assert jd_reason(education=masters) == Reason.EDUCATION_MISMATCH
    batch = EducationNeeds(graduation_years=[2027], quote="q")
    assert jd_reason(education=batch) == Reason.EDUCATION_MISMATCH
    assert jd_reason(education=EducationNeeds(graduation_years=[2025, 2026], quote="q")) is None


def test_skills_use_alternatives_and_spelling_variants() -> None:
    def skills(*groups: list[str]) -> list[AnyOfSkills]:
        return [AnyOfSkills(any_of=group) for group in groups]

    assert jd_reason(required_skills=skills(["Java", "Python"], ["ReactJS"], ["REST API"])) is None
    assert jd_reason(required_skills=skills(["Python"], ["Go"])) is None
    lacking = skills(["Python"], ["Go"], ["Kubernetes"])
    assert jd_reason(required_skills=lacking) == Reason.SKILLS_MISMATCH
    assert jd_reason(required_skills=skills(["Java"])) == Reason.SKILLS_MISMATCH


@pytest.mark.parametrize(
    ("wanted", "held"),
    [
        ("PowerQuery", "Power Query"),
        ("Beautiful Soup", "BeautifulSoup"),
        ("beautifulsoup4", "BeautifulSoup"),
        ("RESTful API design", "REST APIs"),
        ("NoSQL databases", "MongoDB"),
        ("Generative AI", "LLMs"),
        ("GenAI", "LLMs"),
        ("unit testing", "Pytest"),
    ],
)
def test_other_names_for_a_skill_the_user_has(wanted: str, held: str) -> None:
    def reason(skill: str) -> Reason | None:
        profile = INTERN.model_copy(update={"skills": [skill]})
        return jd_reason(profile=profile, required_skills=[AnyOfSkills(any_of=[wanted])])

    assert reason(held) is None
    assert reason("Kotlin") == Reason.SKILLS_MISMATCH


def test_location_and_work_mode() -> None:
    def place(mode: Any = None, *locations: str) -> Workplace:
        return Workplace(work_mode=mode, locations=list(locations), quote="q")

    assert jd_reason(workplace=place("Onsite", "Mumbai", "Pune, India")) is None
    # The JD wins over the card, which says Pune.
    assert jd_reason(workplace=place("Onsite", "Delhi")) == Reason.LOCATION_MISMATCH
    assert jd_reason(workplace=place("Remote", "Delhi")) is None
    assert jd_reason(workplace=place(None, "Pan India")) is None
    office_only = CONFIG.model_copy(update={"work_modes": ["Onsite"]})
    assert jd_reason(office_only, workplace=place("Remote")) == Reason.WORK_MODE_MISMATCH
    # Without a JD location, the card decides.
    assert jd_reason(card=listing(location="Chennai")) == Reason.LOCATION_MISMATCH
    assert jd_reason(card=listing(location="Chennai", work_mode="Work from home")) is None


@pytest.mark.parametrize(
    ("location", "fits"),
    [
        ("Remote (US)", False),
        ("Remote (US; CA) / Remote (San Francisco, CA, US)", False),
        ("India / Remote (US)", True),
        ("Remote (US) / Remote (Bengaluru, KA, India)", True),
        ("Remote (IN)", True),
        ("Remote (Pune)", True),
        ("Remote", True),
    ],
)
def test_remote_jobs_only_for_people_in_another_country(location: str, fits: bool) -> None:
    card = listing(location=location, work_mode="Remote")
    assert jd_reason(card=card) == (None if fits else Reason.LOCATION_MISMATCH)


def test_authorisation_and_notice() -> None:
    usa = Authorisation(countries=["United States"], quote="q")
    assert jd_reason(authorisation=usa) == Reason.AUTHORISATION_MISMATCH
    assert jd_reason(authorisation=Authorisation(countries=["India"], quote="q")) is None
    assert jd_reason(notice=Notice(max_days=15, quote="q")) == Reason.NOTICE_MISMATCH
    assert jd_reason(notice=Notice(max_days=30, quote="q")) is None


@pytest.mark.parametrize(
    ("text", "lakhs"),
    [
        ("CTC: 3 - 4 LPA", 4),
        ("CTC: 3.5 - 6 LPA plus bonus up to 9 lakh. We raised 40 crore.", 6),
        ("Salary: 8 to 12 lakhs per annum", 12),
        ("Salary up to 4.5L", 4.5),
        ("Package ₹4,50,000 p.a. Know Selenium.", 4.5),
        ("Pay: 300000 to 600000 INR per year", 6),
        ("Salary Rs. 25,000 per month", 3),
        ("Stipend 15k-20k p.m.", 2.4),
        ("Stipend of 10k per month for 3 months. Then a CTC of 6 LPA.", 6),
        ("Salary 90k to 1.2 lakh per year", 1.2),
        ("Pay is Rs. 500 per hour", None),
        ("Salary Rs. 50,000", None),
        ("Salary: $60,000 per year", None),
        ("Salary: best in the industry", None),
        ("We serve 5 lakh customers in 2026.\nPackage design skills.", None),
        ("3 years of experience. 12 months contract.", None),
        ("", None),
    ],
)
def test_pay_is_read_from_the_description(text: str, lakhs: float | None) -> None:
    pay = find_pay(f"We build apps.\n{text}\nApply now.")
    assert (pay and pay.lakhs_per_year) == (None if lakhs is None else pytest.approx(lakhs))


def test_only_a_stated_lower_pay_is_skipped() -> None:
    picky = CONFIG.model_copy(update={"min_pay_lakhs": 5})
    assert listing_reason(picky, "CTC: 3 - 4 LPA") == Reason.PAY_MISMATCH
    assert listing_reason(picky, "CTC: 4 - 6 LPA") is None
    assert listing_reason(picky, "Python and SQL.") is None
    assert listing_reason(CONFIG, "CTC: 3 - 4 LPA") is None  # no minimum set


@pytest.mark.parametrize(
    ("wanted", "title"),
    [
        ("Machine Learning Engineer", "AI/ML Engineer"),
        ("ML Engineer", "Machine Learning Developer"),
        ("Generative AI Engineer", "GenAI Engineer"),
        ("Gen AI Developer", "Generative AI Engineer"),
    ],
)
def test_short_and_long_titles_are_the_same(wanted: str, title: str) -> None:
    assert listing_reason(Config(job_titles=[wanted]), title=title) is None


def test_unknowns_never_cause_a_skip_but_are_noted() -> None:
    needs = Requirements(
        experience=Experience(min_years=5, quote="q"),
        education=EducationNeeds(minimum_degree="master", graduation_years=[2020], quote="q"),
        required_skills=[AnyOfSkills(any_of=["Go"])],
        authorisation=Authorisation(countries=["Germany"], quote="q"),
        notice=Notice(max_days=0, quote="q"),
    )
    verdict = check_requirements(listing(), needs, Config(), Profile())
    assert verdict.reason is None
    assert len(verdict.notes) >= 5


def test_skip_explains_itself_with_the_jd_text() -> None:
    needs = Requirements(experience=Experience(min_years=3, quote="3+ years of experience"))
    verdict = check_requirements(listing(location="Pune"), needs, CONFIG, INTERN)
    assert "3+ years of experience" in verdict.detail
    assert "you have 1" in verdict.detail
