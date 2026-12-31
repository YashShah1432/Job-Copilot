"""Reading a job's description on the company's own page, and joining it with the portal's."""

from collections.abc import Callable

import pytest
from playwright.sync_api import Page

from job_copilot.automation import job_page
from job_copilot.automation.company_text import joined, posting_address, read_company_text
from job_copilot.automation.job_page import JobClosedError, JobPageError, read_job
from tests.test_job_page import job_data


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(job_page, "JOB_WAIT_SECONDS", 0.5)


START = "https://www.linkedin.com/jobs/view/123/"
ACME = "https://careers.acme.example/jobs/7"
WORK = (
    "<h1>AI Engineer</h1><h2>Job description</h2><p>You will build agents for our customers and"
    " look after them in production, together with a small team in Pune.</p><h3>Requirements</h3>"
    "<ul><li>5+ years of experience with Python</li><li>Kubernetes and Terraform</li></ul>"
) + "<p>We care about clear code, honest reviews and calm releases.</p>" * 8


@pytest.mark.parametrize(
    ("address", "posting"),
    [
        (f"{ACME}/apply/email", ACME),
        (f"{ACME}/apply?utm_source=LinkedIn", f"{ACME}?utm_source=LinkedIn"),
        ("https://jobs.ashbyhq.com/acme/1a2b/application", "https://jobs.ashbyhq.com/acme/1a2b"),
        (
            "https://acme.example/application-engineer/9",
            "https://acme.example/application-engineer/9",
        ),
        ("https://acme.example/careers/apply-now-7", "https://acme.example/careers/apply-now-7"),
    ],
)
def test_the_form_leads_back_to_the_description(address: str, posting: str) -> None:
    assert posting_address(address) == posting


@pytest.mark.parametrize("link", [ACME, f"{ACME}/apply"])
def test_the_description_is_read_in_a_tab_of_its_own(site: Callable[..., Page], link: str) -> None:
    around = "<nav>Jobs About us Life at Acme</nav><footer>Privacy</footer>"
    other = "<aside>Similar: Staff Engineer, 12+ years</aside>"
    page = site({START: "<p>LinkedIn</p>", ACME: f"{around}<main>{WORK}{other}</main>"})
    text = read_company_text(page.context, link, "AI Engineer")
    assert "5+ years of experience with Python\nKubernetes and Terraform" in text
    assert not any(word in text for word in ("Life at Acme", "Privacy", "12+ years"))
    assert page.context.pages == [page]
    assert page.url == START


def test_what_the_data_for_search_engines_leaves_out_is_read_too(site: Callable[..., Page]) -> None:
    """As at Amazon, whose data has no qualifications."""
    long = "<p>You will build agents, and gain experience and skills with Python.</p>" * 30
    page = site({START: "", ACME: job_data(description=long) + f"<main>{WORK}{long}</main>"})
    assert "5+ years" in read_company_text(page.context, ACME, "AI Engineer")


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ("<h1>This job is no longer available.</h1>", JobClosedError),
        ("<h1>Sorry, this position has been filled</h1>", JobClosedError),
        ("<h1>Welcome</h1><p>See our open jobs.</p>", JobPageError),
        (f"<main>{WORK.replace('AI Engineer', 'Nurse')}</main>", JobPageError),
        ("<h1>Log in</h1><form><input type=email><input type=password></form>", JobPageError),
    ],
)
def test_pages_without_the_description(
    site: Callable[..., Page], content: str, error: type[Exception]
) -> None:
    page = site({START: "", ACME: content})
    with pytest.raises(JobPageError) as raised:
        read_company_text(page.context, ACME, "Data Scientist" if "Nurse" in content else "")
    assert type(raised.value) is error
    assert page.context.pages == [page]


@pytest.mark.parametrize(
    ("link", "head", "company"),
    [
        # As on real pages of Oracle, Accenture and PeopleStrong on 2026-12-31.
        (
            "https://eeho.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/7",
            "<meta property='og:title' content='AI Engineer'>"
            "<meta property='og:site_name' content='Acme Careers'>",
            "Acme",
        ),
        (
            "https://www.acme.com/in-en/careers/jobdetails?id=7_en",
            "<meta property='og:title' content='AI Engineer'>",
            "Acme",
        ),
        (
            "https://acmecareers.peoplestrong.com/job/detail/ACME_7",
            "<title>Candidate Portal</title><meta name=title content='AI Engineer'>",
            "Acme",
        ),
    ],
)
def test_a_link_to_a_companys_own_page_is_read_directly(
    site: Callable[..., Page], quick: None, link: str, head: str, company: str
) -> None:
    others = "<h2>Similar jobs</h2><p>Lead Engineer, 12+ years</p>"
    job = read_job(site({link: f"{head}<nav>Jobs</nav><main>{WORK}{others}</main>"}), link)
    assert (job.posting.title, job.posting.company) == ("AI Engineer", company)
    assert "5+ years of experience with Python" in job.description
    assert "12+ years" not in job.description
    assert job.posting.url == link


@pytest.mark.parametrize(
    "content",
    [
        f"<meta property='og:title' content='Jobs at Acme'><main>{WORK}</main>",  # another heading
        f"<main>{WORK}</main>",
        "<meta property='og:title' content='AI Engineer'><h1>AI Engineer</h1><p>Loading</p>",
    ],
)
def test_a_page_that_does_not_name_one_job_is_not_taken_for_one(
    site: Callable[..., Page], quick: None, content: str
) -> None:
    with pytest.raises(JobPageError, match="could not be read"):
        read_job(site({ACME: content}), ACME)


def test_a_company_that_cannot_show_the_job_has_closed_it(
    site: Callable[..., Page], quick: None
) -> None:
    text = "<p>You can’t view this job because it's not available at this time.</p>"
    with pytest.raises(JobClosedError):
        read_job(site({ACME: f"<title>Job Details | Acme</title>{text}"}), ACME)


def test_a_company_that_lets_nobody_in_is_named_as_such(site: Callable[..., Page]) -> None:
    shut = "<title>Attention Required!</title><h1>Sorry, you have been blocked</h1>"
    page = site({START: "", ACME: shut})
    with pytest.raises(JobPageError, match="did not let this computer in") as raised:
        read_company_text(page.context, ACME, "AI Engineer")
    assert not isinstance(raised.value, JobClosedError)


def test_a_company_that_does_not_answer_is_not_closed(site: Callable[..., Page]) -> None:
    page = site({START: ""})
    with pytest.raises(JobPageError, match="did not open") as raised:
        read_company_text(page.context, ACME, "AI Engineer")
    assert not isinstance(raised.value, JobClosedError)
    assert page.context.pages == [page]


def test_the_companys_own_words_come_first() -> None:
    company = "Build agents with Python in Pune.\nNeeds 5+ years of experience."
    portal = "Build agents with Python.\nExperience: 0 to 2 years\nWork from home, night shift"
    text = joined(portal, company)
    assert text.startswith(company)
    assert "night shift" in text
    assert "0 to 2 years" not in text  # the company says it itself
    assert text.count("Build agents") == 1
    assert "0 to 2 years" in joined(portal, "Build agents with Python in Pune.")
    assert joined("Build agents with Python.", company) == company
