import sqlite3

import pytest

from job_copilot.core.answers import (
    AnswerBook,
    Known,
    Unknown,
    change_answer,
    facts_known,
    forget_answer,
    forget_corrections,
    is_closed,
    is_never_kept,
    is_personal,
    saved_answers,
)
from job_copilot.core.jobs import JobPosting, JobStore
from job_copilot.core.resume import Link, current_job
from job_copilot.core.settings import Education, Profile
from job_copilot.core.text import normalise
from tests.resume_data import RESUME

PROFILE = Profile(
    years_experience=1,
    notice_period_days=0,
    current_location="Pune",
    education=[Education(degree="B.Tech", institution="City College", graduation_year=2026)],
)
CONTACT = RESUME.contact.model_copy(
    update={
        "links": [
            Link(text="GitHub", url="https://github.com/example"),
            Link(text="LinkedIn", url="https://linkedin.com/in/example"),
        ]
    }
)


@pytest.fixture
def book(db: sqlite3.Connection) -> AnswerBook:
    return AnswerBook(db, CONTACT, PROFILE)


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("Full name", "Asha Rao"),
        ("Name", "Asha Rao"),
        ("First Name", "Asha"),
        ("Given Name(s)", "Asha"),
        ("Country code", "+91"),
        ("Country Phone Code", "+91"),
        ("Dial code", "+91"),
        ("Which is your current location?", "Pune"),
        (
            "Please share your LinkedIn profile URL (if available)",
            "https://linkedin.com/in/example",
        ),
        ("Last name", "Rao"),
        ("E-mail address", "asha@example.com"),
        ("Phone", "5550100"),
        ("Mobile Number", "5550100"),
        ("LinkedIn Profile", "https://linkedin.com/in/example"),
        ("Github Url", "https://github.com/example"),
        ("Location (City)", "Pune"),
        ("Current location", "Pune"),
        ("Notice Period (In days)", "0"),
        ("Total Years of experience", "1"),
        ("College name", "City College"),
        ("Year of graduation", "2026"),
        ("What is your total experience?", "1"),
        ("What is your current location?", "Pune"),
        ("Where are you based out of?", "Pune"),
        ("Country", "India"),
        ("Country of residence", "India"),
    ],
)
def test_basic_facts_come_from_the_resume_and_profile(
    book: AnswerBook, question: str, answer: str
) -> None:
    assert book.find(question)[0] == answer


@pytest.mark.parametrize(
    "question",
    [
        "Manager's name",
        "Emergency contact phone number",
        "Reference email",
        "Years of experience in React",
        "Company name",
        "What's the name you'd prefer us to use?",
        "Preferred location",
        "LinkedIn profile of a colleague",
        "Portfolio URL",
        "Current company",  # not known here
        "Which country do you want to work in?",
        "Where are you willing to relocate?",
        "",
    ],
)
def test_similar_questions_are_not_guessed(book: AnswerBook, question: str) -> None:
    assert book.find(question) == []


@pytest.mark.parametrize(
    ("question", "is_known"),
    [
        ("What is the name of your current employer?", True),
        ("Current Company", True),
        ("Current company name", True),
        ("Are you currently employed by Acme?", False),
        ("Company name", False),
        ("Previous employer", False),
    ],
)
def test_the_current_employer_comes_from_the_resume(
    db: sqlite3.Connection, question: str, is_known: bool
) -> None:
    resume = RESUME.model_copy(deep=True)
    assert current_job(resume) is None  # that job has ended
    resume.experience[0].dates = "Jun 2026 - Present"
    book = AnswerBook(db, CONTACT, PROFILE, resume=resume)
    assert book.find(question) == (["Acme & Sons"] if is_known else [])


def test_only_a_place_in_india_tells_the_country(db: sqlite3.Connection) -> None:
    abroad = PROFILE.model_copy(update={"current_location": "Berlin"})
    assert AnswerBook(db, CONTACT, abroad).find("Country") == []


def test_an_answer_is_remembered_for_next_time(book: AnswerBook) -> None:
    book.remember("Expected salary?", "6 LPA", company="Acme")
    assert book.find("expected salary", company="Other") == ["6 LPA"]
    book.remember("Expected salary", "7 LPA", company="Acme")
    assert book.find("Expected salary") == ["7 LPA"]


@pytest.mark.parametrize("question", ["Why us?", "Why do you want this role?", "Why Acme?"])
def test_answers_about_one_company_stay_with_it(book: AnswerBook, question: str) -> None:
    book.remember(question, "Because of the team.", company="Acme Pvt Ltd")
    assert book.find(question, company="Acme") == ["Because of the team."]
    assert book.find(question, company="Other") == []


@pytest.mark.parametrize(
    "question", ["How did you hear about us?", "How did you get to know about this role?"]
)
def test_where_the_job_was_found_is_remembered_everywhere(book: AnswerBook, question: str) -> None:
    book.remember(question, "LinkedIn", company="Acme")
    assert book.find(question, company="Other") == ["LinkedIn"]


def test_long_answers_stay_with_the_company(book: AnswerBook) -> None:
    book.remember("Tell us about yourself", "I like Acme.", company="Acme", long_text=True)
    assert book.find("Tell us about yourself", company="Other") == []


def test_answers_are_found_by_meaning(db: sqlite3.Connection) -> None:
    asked: list[tuple[list[str], list[str]]] = []

    def match(new: list[str], saved: list[str]) -> dict[str, str]:
        asked.append((new, saved))
        return {"Willing to relocate?": "Are you open to relocating?"}

    book = AnswerBook(db, CONTACT, PROFILE, match)
    questions = ["Willing to relocate?", "Shift timing?", "Full name", "I agree", ""]
    book.prepare(questions, "Acme")
    assert asked == []  # nothing saved yet, so nothing to compare
    book.remember("Are you open to relocating?", "Yes")
    book.remember("Why us?", "The team.", company="Other")

    book.prepare(questions, "Acme")
    # Only unknown questions are sent, never statements or the questions of other companies.
    # Moving is asked for so often that the AI is not needed for it.
    assert asked == [(["Shift timing?"], ["Are you open to relocating?"])]
    assert book.find("Willing to relocate?", "Acme") == ["Yes"]
    assert book.find("Shift timing?", "Acme") == []
    book.prepare(questions, "Acme")
    assert len(asked) == 1  # each question is paid for once


NEVER_KEPT = [
    "I agree to the privacy policy",
    "I hereby declare that the details are correct",
    "Aadhaar number",
    "PAN card number",
    "Voter ID",
    "Bank account number",
    "Enter the verification code",
    "Are you subject to any employment agreements?",
]
PERSONAL = [
    "Gender",
    "What is your race/ethnicity?",
    "Do you have a disability?",
    "Veteran Status",
    "Will you now or in the future require visa sponsorship?",
    "Have you ever been convicted of a crime?",
    "Date of birth",
    "Nationality",
    "Pronouns",
    "Marital status",
]


@pytest.mark.parametrize("question", NEVER_KEPT)
def test_secrets_and_statements_are_never_answered_or_stored(
    book: AnswerBook, db: sqlite3.Connection, question: str
) -> None:
    assert is_never_kept(question)
    assert not book.remember(question, "Yes", company="Acme")
    assert db.execute("SELECT count(*) FROM qa_memory").fetchone()[0] == 0
    assert book.find(question, company="Acme") == []


@pytest.mark.parametrize("question", PERSONAL)
def test_personal_answers_are_remembered_but_to_be_checked(book: AnswerBook, question: str) -> None:
    assert is_personal(question) and not is_never_kept(question)
    assert book.find(question) == []  # never guessed
    book.remember(question, "My answer", company="Acme")
    assert book.find(question, company="Other") == ["My answer"]
    assert not book.is_certain(question)


def test_nothing_personal_is_sent_to_work_out_answers(db: sqlite3.Connection) -> None:
    asked: list[tuple[list[Unknown], list[Known]]] = []

    def work_out(questions: list[Unknown], known: list[Known]) -> dict[str, str]:
        asked.append((questions, known))
        return {"Can you work from our Pune office?": "Yes"}

    wishes = {"Cities": "Pune, Mumbai", "Empty": ""}
    book = AnswerBook(db, CONTACT, PROFILE, work_out=work_out, wishes=wishes)
    book.remember("Gender", "Female")
    book.remember("Expected CTC", "6 LPA")
    book.remember("Portfolio", "https://asha.example.com")
    book.remember("A second phone number", "98765 43210 or 9876543210")
    book.remember("Shifts?", "Any shift")
    office = Unknown("Can you work from our Pune office?", ("Yes", "No"))
    questions = ["Full name", "Nationality", "Current salary?", "Why us?", "I agree", "", "Hobby"]
    book.work_out([office, *map(Unknown, questions)], "Acme")
    [(sent, known)] = asked
    assert sent == [office, Unknown("Hobby")]
    said = " ".join(f"{fact.question} {fact.answer}" for fact in known)
    assert "Pune, Mumbai" in said and "Any shift" in said and "Empty" not in said
    for private in ("Asha", "@", "5550100", "Female", "6 LPA", "https", "98765"):
        assert private not in said

    assert book.find(office.question, "Acme") == ["Yes"]
    assert not book.is_certain(office.question, "Acme")
    assert book.find("Hobby", "Acme") == []
    book.work_out([office, Unknown("Hobby")], "Acme")
    assert len(asked) == 1  # each question is paid for once
    book.remember(office.question, "No", "Acme")  # the user corrected it
    assert book.find(office.question, "Acme") == ["No"]
    assert book.is_certain(office.question, "Acme")


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("Are you legally authorized to work in India?", ["Yes"]),
        ("Do you have the right to work in India?", ["Yes"]),
        ("Are you authorised to work in Germany?", []),
        ("Are you authorized to work in India without sponsorship?", []),
        ("Are you legally authorized to work in this country?", []),
        ("Are you legally authorized to work in the country you reside?", ["Yes"]),
        ("Are you authorized to work in the country you are applying to?", []),
        ("What kind of permit to work in India do you have?", []),
    ],
)
def test_the_right_to_work_needs_a_named_country(
    db: sqlite3.Connection, question: str, answer: list[str]
) -> None:
    profile = PROFILE.model_copy(update={"work_authorised_countries": ["India"]})
    assert AnswerBook(db, CONTACT, profile).find(question) == answer


def test_the_us_is_a_country_and_not_the_company(book: AnswerBook) -> None:
    book.remember("Do you need a visa to work in the US?", "Yes", company="Acme")
    assert book.find("Do you need a visa to work in the US?", company="Other") == ["Yes"]


@pytest.mark.parametrize("question", ["Languages you know", "Company name", "Engagement model"])
def test_ordinary_questions_are_not_mistaken_for_personal_ones(question: str) -> None:
    assert not is_personal(question)


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("Total Experience (Years)", "1"),
        ("Total professional experience in years", "1"),
        ("What is your current notice period/your preferred start date?", "Immediately"),
        ("When can you start?", "Immediately"),
        ("How soon can you join us?", "Immediately"),
        ("Earliest possible start date", "Immediately"),
        ("Notice period (in days)", "0"),
        ("Total experience with Java", None),
        ("Start date of your last job", None),
    ],
)
def test_experience_and_start_are_asked_in_many_ways(
    db: sqlite3.Connection, question: str, answer: str | None
) -> None:
    book = AnswerBook(db, CONTACT, PROFILE)
    assert next(iter(book.find(question)), None) == answer
    # Somebody with a notice period has to work out the day themselves.
    busy = AnswerBook(db, CONTACT, PROFILE.model_copy(update={"notice_period_days": 30}))
    assert busy.find("When can you start?") == []


def test_title_and_skills_come_from_the_resume(db: sqlite3.Connection) -> None:
    resume = RESUME.model_copy(deep=True)
    book = AnswerBook(db, CONTACT, PROFILE, resume=resume)
    assert book.find("Current designation") == []  # that job has ended
    [skills] = book.find("Key Skills")
    assert skills.split(", ") == [skill for group in resume.skills for skill in group.skills]
    resume.experience[0].dates, resume.experience[0].role = "Jun 2026 - Present", "Tester - Intern"
    book = AnswerBook(db, CONTACT, PROFILE, resume=resume)
    assert book.find("Current Job Title") == ["Tester"]
    assert book.find("Rate your skills in Python") == book.find("Position applied for") == []


def test_other_names_for_the_same_details(book: AnswerBook) -> None:
    assert book.find("Work email") == [CONTACT.email]
    assert book.find("LinkedIn or portfolio") == ["https://linkedin.com/in/example"]
    assert book.find("Manager's work email") == []


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("Number of years of experience", "1"),
        ("Please indicate your experience in number of years", "1"),
        ("How many years of work experience do you have?", "1"),
        ("What is your official notice period?", "0"),
        ("Preferred Name", "Asha"),
        ("In what city and state is your primary residence? (e.g. San Jose, CA)", "Pune, India"),
        ("Current location (e.g. Mumbai)", "Pune"),
    ],
)
def test_wordings_seen_on_real_forms(db: sqlite3.Connection, question: str, answer: str) -> None:
    resume = RESUME.model_copy(deep=True)
    resume.experience[0].location = "Pune, India"
    assert AnswerBook(db, CONTACT, PROFILE, resume=resume).find(question)[0] == answer


@pytest.mark.parametrize(
    "question",
    [
        "How many years of experience do you have working with a SaaS firm?",
        "How many years of Python experience do you have?",
        "In which city and state is this job?",
    ],
)
def test_wordings_that_ask_for_something_else(book: AnswerBook, question: str) -> None:
    assert book.find(question) == []


def test_a_degree_is_known_by_its_level(book: AnswerBook) -> None:
    known = book.find("Degree")
    assert known[0] == "B.Tech"
    assert {"Bachelor's Degree", "Bachelor of Technology"} < set(known)


@pytest.mark.parametrize(
    "question",
    [
        "Have you ever worked at Initech before?",
        "Do you currently work for, or have you previously worked for Initech?",
        "Are you currently or have you ever been employed by Initech or contracted to provide "
        "services to Initech?",
        "Have you previously been employed by us?",
    ],
)
def test_the_resume_tells_whether_the_user_was_at_the_company(
    db: sqlite3.Connection, question: str
) -> None:
    book = AnswerBook(db, CONTACT, PROFILE, resume=RESUME)
    assert book.find(question, "Initech Pvt. Ltd.") == ["No"]
    assert not book.is_certain(question, "Initech Pvt. Ltd.")
    book.remember(question, "Yes", "Initech Pvt. Ltd.")
    assert book.find(question, "Initech Pvt. Ltd.") == ["Yes"]
    assert book.is_certain(question, "Initech Pvt. Ltd.")
    # A former employer, and a book that does not know the jobs.
    company = RESUME.experience[0].company
    assert book.find(question.replace("Initech", company), company) == ["Yes"]
    assert AnswerBook(db, CONTACT, PROFILE).find(question, "Umbrella") == []


@pytest.mark.parametrize(
    "question",
    [
        "Are any of your family members currently employed by Initech?",
        "Have you ever worked with a client of Initech?",
        "Why do you currently want to work for Initech?",
        "Have you ever worked at Umbrella?",
        "Are you currently bound by a non-compete that affects your work for Initech?",
    ],
)
def test_similar_questions_about_the_company_are_left(
    db: sqlite3.Connection, question: str
) -> None:
    assert AnswerBook(db, CONTACT, PROFILE, resume=RESUME).find(question, "Initech") == []


@pytest.mark.parametrize(
    ("question", "short"),
    [
        ("Are you open to relocating to Pune?", True),
        ("This is a 5 day work from office from BLR. Would that be comfortable for you?", True),
        ("What excites you about Acme?", False),
        ("What was the hardest problem you faced?", False),
    ],
)
def test_some_large_boxes_only_need_a_short_answer(question: str, short: bool) -> None:
    assert is_closed(question) is short


def saved(book: AnswerBook) -> dict[str, str]:
    return dict(book._conn.execute("SELECT question, answer FROM qa_memory").fetchall())


def test_a_corrected_fact_counts_for_every_wording(db: sqlite3.Connection) -> None:
    said: list[str] = []
    sent: list[dict[str, str]] = []

    def work_out(_: list[Unknown], known: list[Known]) -> dict[str, str]:
        sent.append({fact.question: fact.answer for fact in known})
        return {}

    book = AnswerBook(db, CONTACT, PROFILE, work_out=work_out, tell=said.append)
    assert book.find("When can you start?")[0] == "Immediately"
    book.remember("Notice Period (in days)", "30", "Acme", instead_of="0")
    assert said == ['Learned your new answer to "Notice Period (in days)": 30']
    for wording in ("Notice period", "What is your official notice period?"):
        assert book.find(wording, "Other") == ["30"]
        assert book.is_certain(wording, "Other")
    assert book.find("When can you start?") == []  # "Immediately" may be wrong now
    book.work_out([Unknown("Can you join within a week?", ("Yes", "No"))])
    assert sent[0]["Notice period in days"] == "30"
    assert "When can you start?" not in sent[0]

    book.remember("Your current notice period", "45", instead_of="30")  # and once more
    assert saved(book) == {"Notice Period (in days)": "45", "Your current notice period": "45"}
    assert book.find("Notice period") == ["45"]


@pytest.mark.parametrize(
    ("before", "now", "years"),
    [
        ("0-1 years", "1-3 years", "1"),  # both go with 1 year, so that is still right
        ("0-1 years", "3-5 years", "3-5 years"),
        ("1", "2", "2"),
        ("", "1-3 years", "1"),  # nothing had been filled in
    ],
)
def test_picking_another_range_does_not_change_the_number(
    book: AnswerBook, before: str, now: str, years: str
) -> None:
    question = "Total years of experience"
    book.remember(question, now, instead_of=before)
    assert book.find(question) == [now]
    assert book.find("How many years of experience do you have?")[0] == years


def test_a_fact_that_was_missing_is_learned_for_every_wording(db: sqlite3.Connection) -> None:
    contact = CONTACT.model_copy(update={"links": []})
    book = AnswerBook(db, contact, PROFILE)
    book.remember("GitHub URL", "https://github.com/asha")
    assert book.find("Your GitHub profile link") == ["https://github.com/asha"]


def test_a_correction_reaches_the_question_the_answer_came_from(db: sqlite3.Connection) -> None:
    first, second, third = (
        "Are you open to relocating?",
        "Would you move to another city?",
        "Can you relocate for a role?",
    )

    def match(new: list[str], known: list[str]) -> dict[str, str]:
        return {question: known[0] for question in new}

    book = AnswerBook(db, CONTACT, PROFILE, match)
    book.remember(first, "Yes")
    book.prepare([second])
    assert book.find(second) == ["Yes"]
    book.remember(second, "No", instead_of="Yes")
    assert book.find(first) == ["No"]

    later = AnswerBook(db, CONTACT, PROFILE, match)
    later.prepare([third])
    assert later.find(third) == ["No"]
    later.remember(first, "Only to Pune", instead_of="No")
    assert later.find(second) == ["Only to Pune"]
    assert later.find(third) == ["Only to Pune"]


def test_a_correction_for_one_company_stays_there(book: AnswerBook) -> None:
    book.remember("Why do you want to work here?", "The team", "Acme")
    book.remember("Why do you want to work here?", "The product", "Acme", instead_of="The team")
    book.remember("Why do you want to work with us?", "The city", "Initech")
    assert book.find("Why do you want to work here?", "Acme") == ["The product"]
    assert book.find("Why do you want to work with us?", "Initech") == ["The city"]


def test_a_personal_answer_is_not_shown_when_it_changes(db: sqlite3.Connection) -> None:
    said: list[str] = []
    book = AnswerBook(db, CONTACT, PROFILE, tell=said.append)
    book.remember("Gender", "Female")
    book.remember("Gender", "Prefer not to say", instead_of="Female")
    assert said == ['Learned your new answer to "Gender"']


def test_a_newer_profile_wins_over_an_older_correction(book: AnswerBook) -> None:
    book.remember("Notice period", "30", instead_of="0")
    book.remember("Current city", "Nashik", instead_of="Pune")
    before = facts_known(CONTACT, PROFILE)
    changed = facts_known(CONTACT, PROFILE.model_copy(update={"notice_period_days": 60}))
    forget_corrections(book._conn, before, changed)
    assert saved(book) == {"Current city": "Nashik"}


def test_state_and_field_of_study_are_known(db: sqlite3.Connection) -> None:
    job = RESUME.experience[0].model_copy(update={"location": "Pune, Maharashtra"})
    resume = RESUME.model_copy(update={"experience": [job]})
    school = PROFILE.education[0].model_copy(update={"field": "Computer Science and Engineering"})
    profile = PROFILE.model_copy(update={"education": [school]})
    book = AnswerBook(db, CONTACT, profile, resume=resume)
    for question in ("State", "Current state", "State / Province", "Please select your state"):
        assert book.find(question) == ["Maharashtra", "MH"], question
    for question in ("Field of Study", "Major", "Your specialization", "Field of study or major"):
        assert book.find(question) == ["Computer Science and Engineering", "Computer Science"]
    assert book.find("State the reason for leaving") == []
    assert book.find("Bank branch") == []

    book.remember("City", "Kochi", instead_of="Pune")
    assert book.find("State") == []  # it was the state of the other city


def test_other_fields_of_study_are_not_shortened(db: sqlite3.Connection) -> None:
    school = PROFILE.education[0].model_copy(update={"field": "Information and Communication"})
    book = AnswerBook(db, CONTACT, PROFILE.model_copy(update={"education": [school]}))
    assert book.find("Major") == ["Information and Communication"]


def test_a_short_fact_in_a_large_box_counts_everywhere(book: AnswerBook) -> None:
    book.remember("Enter the roll number of your degree", "AB 12345", "Acme", long_text=True)
    assert book.find("Enter the roll number of your degree", "Initech") == ["AB 12345"]
    book.remember("Your motivation", "I like to build AI tools", "Acme", long_text=True)
    assert book.find("Your motivation", "Initech") == []


def test_a_box_that_adds_skills_has_no_single_answer(book: AnswerBook) -> None:
    assert not book.remember("Type to Add Skills", "JavaScript")
    assert book.find("Type to Add Skills") == []
    assert book.remember("Skills", "Python, SQL")


@pytest.mark.parametrize(
    ("saved", "answer", "asked"),
    [
        (
            "Postal Code",
            "411001",
            [
                "Pin Code",
                "PINCODE",
                "Pin code *",
                "Zip",
                "ZIP Code",
                "Zip/Postal Code",
                "Postal / Zip Code",
                "Postcode",
                "Current address PIN code",
                "Enter your pin code",
                "Pin code of your current address",
            ],
        ),
        (
            "Address Line 1",
            "12 Lake Road",
            ["Street Address", "Address 1", "Street address line 1"],
        ),
        ("Gender", "Female", ["Sex", "What is your gender?", "Please select your gender"]),
        ("Date of Birth", "01/02/2004", ["DOB", "Birth Date", "Date of Birth (DOB)"]),
        ("Phone Device Type", "Mobile", ["Phone type", "Device Type", "Type of phone"]),
        ("Expected CTC", "600000", ["Expected salary", "What is your expected annual salary?"]),
        ("Willing to relocate?", "Yes", ["Are you open to relocation?", "Ready to relocate"]),
        (
            "How Did You Hear About Us?",
            "LinkedIn",
            ["How did you hear about this job?", "Where did you find out about this role?"],
        ),
    ],
)
def test_one_answer_is_enough_for_a_common_question(
    db: sqlite3.Connection, saved: str, answer: str, asked: list[str]
) -> None:
    def match(_: list[str], __: list[str]) -> dict[str, str]:
        raise AssertionError("The AI is not needed for this.")

    book = AnswerBook(db, CONTACT, PROFILE, match)
    assert book.remember(saved, answer)
    book.prepare(asked, "Acme")
    assert {question: book.find(question, "Acme") for question in asked} == dict.fromkeys(
        asked, [answer]
    )
    # Answered again in other words, it is still one question with one answer.
    assert book.remember(asked[0], answer)
    [entry] = saved_answers(db)
    assert (entry["question"], entry["also"], entry["answer"]) == (saved, [asked[0]], answer)
    # And a change counts for all of them.
    assert book.remember(asked[0], "something else", instead_of=answer)
    assert book.find(saved) == book.find(asked[-1]) == ["something else"]


@pytest.mark.parametrize(
    ("saved", "other"),
    [
        ("Postal Code", "Permanent address pin code"),
        ("Postal Code", "PIN"),
        ("Postal Code", "Code"),
        ("Address", "Permanent address"),
        ("Address Line 1", "Address Line 2"),
        ("Address Line 1", "House number"),
        ("Current CTC", "Expected CTC"),
        ("Expected CTC", "Expected CTC (in lakhs)"),
        ("Father's name", "Mother's name"),
        ("Willing to relocate?", "Are you willing to relocate to Chennai?"),
        ("Phone type", "Phone extension"),
        ("How did you hear about us?", "Why did you hear about us?"),
    ],
)
def test_questions_that_only_look_alike_stay_apart(
    book: AnswerBook, saved: str, other: str
) -> None:
    assert book.remember(saved, "first")
    assert book.find(other) == []


def add_answer(db: sqlite3.Connection, question: str, answer: str, at: str) -> None:
    """An answer as an older version saved it, with no other wording known."""
    db.execute(
        "INSERT INTO qa_memory (question_norm, question, answer, source, updated_at, meaning)"
        " VALUES (?, ?, ?, 'user', ?, ?)",
        (normalise(question), question, answer, at, normalise(question)),
    )


def test_answers_saved_apart_are_joined_later(db: sqlite3.Connection) -> None:
    add_answer(db, "Postal Code", "411001", "2026-12-29")
    add_answer(db, "Pin Code", "411001", "2026-12-30")
    add_answer(db, "Zip", "10001", "2026-12-28")  # another place, so not joined
    add_answer(db, "Shifts?", "Any", "2026-12-28")
    listed = {entry["question"]: (entry["also"], entry["answer"]) for entry in saved_answers(db)}
    assert listed == {
        "Postal Code": (["Pin Code"], "411001"),
        "Zip": ([], "10001"),
        "Shifts?": ([], "Any"),
    }
    book = AnswerBook(db, CONTACT, PROFILE)
    assert book.find("Zip or postal code") == ["411001"]
    first = saved_answers(db)[0]
    assert change_answer(db, first["id"], "411002")
    assert book.find("Pin Code") == ["411002"]
    assert book.find("Zip") == ["10001"]
    forget_answer(db, first["id"])
    assert [entry["question"] for entry in saved_answers(db)] == ["Shifts?", "Zip"]


def test_questions_the_ai_found_alike_are_listed_once(db: sqlite3.Connection) -> None:
    def match(new: list[str], _: list[str]) -> dict[str, str]:
        return {question: "Shifts?" for question in new if "timing" in question}

    book = AnswerBook(db, CONTACT, PROFILE, match)
    book.remember("Shifts?", "Any")
    book.prepare(["Which work timing suits you?"])
    book.remember("Which work timing suits you?", "Any")
    [entry] = saved_answers(db)
    assert entry["also"] == ["Which work timing suits you?"]


def test_the_page_of_one_company_is_not_named_to_another(db: sqlite3.Connection) -> None:
    question = "How Did You Hear About Us?"
    book = AnswerBook(db, CONTACT, PROFILE)
    book.remember(question, "LinkedIn", "Beta")
    book.remember(question, "Acme Careers Page", "Acme Industries", instead_of="LinkedIn")
    assert book.find(question, "Acme Industries") == ["Acme Careers Page"]
    assert book.find(question, "Beta") == ["LinkedIn"]
    # A general choice still counts everywhere.
    book.remember(question, "Company website", "Beta", instead_of="LinkedIn")
    assert book.find(question, "Gamma") == ["Company website"]


def test_a_company_page_saved_for_all_is_moved_to_its_company(db: sqlite3.Connection) -> None:
    JobStore(db).record(
        JobPosting(portal="naukri", url="https://a.example/1", company="Acme Industries", title="A")
    )
    add_answer(db, "How Did You Hear About Us?", "Acme Careers Page", "2026-12-31")
    book = AnswerBook(db, CONTACT, PROFILE)
    assert book.find("How did you hear about us?", "Acme Industries") == ["Acme Careers Page"]
    assert book.find("How did you hear about us?", "Beta") == []


def test_a_job_site_is_named_to_every_company(db: sqlite3.Connection) -> None:
    JobStore(db).record(
        JobPosting(portal="naukri", url="https://a.example/1", company="LinkedIn", title="A")
    )
    book = AnswerBook(db, CONTACT, PROFILE)
    book.remember("How did you hear about us?", "LinkedIn Jobs", "LinkedIn")
    assert [entry["company"] for entry in saved_answers(db)] == [""]
    assert book.find("How did you hear about us?", "Beta") == ["LinkedIn Jobs"]


def test_a_state_is_known_by_its_code(db: sqlite3.Connection) -> None:
    add_answer(db, "State", "MH", "2026-12-30")
    assert AnswerBook(db, CONTACT, PROFILE).find("State") == ["MH", "Maharashtra"]
