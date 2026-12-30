import html
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from playwright.sync_api import Page

from job_copilot.automation import job_page
from job_copilot.automation.assistant import RunState, find_problem
from job_copilot.automation.job_page import (
    JobClosedError,
    JobPageError,
    company_page,
    is_logged_out,
    loaded_data,
    needs_login,
    page_address,
    posted_time,
    read_job,
    stays_logged_out,
)

LINKEDIN = "https://www.linkedin.com/jobs/view/123/"
NAUKRI = "https://www.naukri.com/job-listings-ai-engineer-acme-pune-0-to-3-years-171226930212"
EASY_APPLY = (Path(__file__).parent / "pages" / "easy_apply.html").read_text(encoding="utf-8")


def job_data(**changes: Any) -> str:
    data = {
        "@context": "http://schema.org",
        "@type": "JobPosting",
        "title": "AI Engineer",
        "description": "<p>Build agents.</p><ul><li>Python</li><li>SQL &amp; Pandas</li></ul>",
        "datePosted": "2026-12-17",
        "validThrough": "2027-03-17",
        "hiringOrganization": {"@type": "Organization", "name": "Acme"},
        "jobLocation": {"address": {"addressLocality": ["Pune", "Bengaluru"]}},
    }
    return f"<script type='application/ld+json'>{json.dumps(data | changes)}</script>"


def test_cutshort_names_only_the_first_city_in_its_data(site: Callable[..., Page]) -> None:
    link = "https://cutshort.io/job/AI-Engineer-Chennai-Pune-Acme-ahxBpCtX"
    place = {"address": {"addressLocality": "Chennai"}}
    data = job_data(jobLocation=place, experienceRequirements={"monthsOfExperience": 24})
    title = "<title>Acme is hiring AI Engineer job in Chennai, Pune{} | Cutshort</title>"
    for remote in ("", " (Remote friendly)"):
        job = read_job(site({link: title.format(remote) + data}), link)
        assert job.posting.location == "Chennai, Pune"
        assert job.description.endswith("Experience: 2+ years")
    assert is_logged_out(site({link: "<button>Candidate login</button>"}), link)


def indeed_page(key: str = "a8e233114fad765e", **changes: Any) -> str:
    head = {
        "jobTitle": "AI Engineer",
        "companyName": "Acme",
        "formattedLocation": "Gurugram, Haryana",
        "remoteWorkModel": {"type": "REMOTE_HYBRID"},
    }
    text = "<p>Build agents &amp; tools.</p><ul><li>Python</li></ul>"
    job = {"jobInfoHeaderModel": head | changes, "sanitizedJobDescription": text}
    body = {
        "jobKey": key,
        "jobInfoWrapperModel": {"jobInfoModel": job},
        "salaryInfoModel": {"salaryText": "₹5,00,000 a year"},
        "hiringInsightsModel": {"age": "3 days ago"},
    }
    data = json.dumps({"autoOpenTwoPaneViewjobResponse": {"body": body}})
    return f"<script>window._initialData={data}</script><p>Other jobs</p>"


def test_unstop_publishes_the_day_as_midnight(site: Callable[..., Page]) -> None:
    link = "https://unstop.com/jobs/ai-engineer-acme-1893778"
    data = job_data(
        datePosted="2026-12-17T00:00:00+05:30",
        experienceRequirements={"monthsOfExperience": 12},
        jobLocation=[{"address": {"addressLocality": "Pune"}}],
    )
    job = read_job(site({link: data}), link)
    assert job.posting.posted_at is not None
    # At any time of that day, so the end of it.
    assert job.posting.posted_at.isoformat() == "2026-12-17T23:59:59.999999+05:30"
    assert "Experience: 1+ years" in job.description
    unknown = job_data(experienceRequirements={"monthsOfExperience": "NaN"})
    assert "Experience" not in read_job(site({link: unknown}), link).description


def test_unstop_says_closed_on_the_button_only(site: Callable[..., Page]) -> None:
    link = "https://unstop.com/jobs/ai-engineer-acme-1893778"
    with pytest.raises(JobPageError, match="closed"):
        read_job(site({link: job_data() + "<button>Application Closed</button>"}), link)
    # Words like these inside a description mean nothing.
    text = job_data() + "<p>The last application closed a big deal.</p>"
    assert read_job(site({link: text}), link).posting.title == "AI Engineer"


UNSTOP = "https://unstop.com/jobs/ai-engineer-acme-1893778"
UNSTOP_DATA = "https://unstop.com/api/public/competition/1893778"


def unstop_data(address: object) -> str:
    return json.dumps({"data": {"competition": {"title": "AI Engineer", "regn_url": address}}})


def test_unstop_tells_where_a_company_takes_applications(site: Callable[..., Page]) -> None:
    acme = "https://careers.acme.example.com/job/7?utm_source=unstop"
    page = site({UNSTOP: job_data(), UNSTOP_DATA: unstop_data(acme)})
    assert company_page(page, UNSTOP) == acme
    # Without an address, or with one that makes no sense, Unstop takes the applications itself.
    for other in (None, "", 7, "javascript:alert(1)", "ftp://acme.example.com/", UNSTOP):
        assert company_page(site({UNSTOP: "", UNSTOP_DATA: unstop_data(other)}), UNSTOP) is None
    for broken in ("<p>Busy</p>", "[]", '{"data": null}'):
        assert company_page(site({UNSTOP: "", UNSTOP_DATA: broken}), UNSTOP) is None


def test_only_unstop_is_asked_for_the_company_page(site: Callable[..., Page]) -> None:
    assert company_page(site({UNSTOP: job_data()}), UNSTOP) is None  # it does not answer
    page = site({LINKEDIN: job_data()})
    page.on("request", lambda request: pytest.fail(f"asked for {request.url}"))
    assert company_page(page, LINKEDIN) is None


def test_workday_employers_without_a_name_are_named_after_their_address(
    site: Callable[..., Page],
) -> None:
    link = "https://acme.wd1.myworkdayjobs.com/en-US/Careers/job/Pune/AI-Engineer_R-287694"
    page = site({link: job_data(hiringOrganization={"@type": "Organization", "name": ""})})
    assert read_job(page, link).posting.company == "Acme"


def test_the_login_button_of_unstop_is_not_a_real_button(site: Callable[..., Page]) -> None:
    link = "https://unstop.com/jobs/ai-engineer-acme-1893778"
    assert is_logged_out(site({link: "<div role=button> Login </div>"}), link)
    assert not is_logged_out(site({link: "<div role=button>Quick Apply</div>"}), link)


def test_the_login_of_ycombinator_is_recognised(site: Callable[..., Page]) -> None:
    form = "<h1>Log in or sign up</h1><input name=username>"
    login = "https://account.ycombinator.com/?continue=https%3A%2F%2Fwww.workatastartup.com%2F"
    page = site({login: form})
    assert needs_login(page, login)
    assert find_problem(page) is RunState.PAUSED_LOGIN
    home = "https://www.workatastartup.com/"
    assert needs_login(site({home: "<a href=/x>Log in</a>"}), home)
    assert not needs_login(site({home: "<a href=/x>My profile</a>"}), home)
    # The public pages are not known to change once the user is logged in.
    job = "https://www.ycombinator.com/companies/acme/jobs/a8q0HAf-ai-engineer"
    assert not needs_login(site({job: "<a href=/x>Log in</a>"}), job)


def ycombinator_page(job: dict[str, Any], more: str = "") -> str:
    props = {"props": {"job": job, "company": {"name": "Acme"}}}
    return f"<div data-page='{html.escape(json.dumps(props))}'></div>{more}"


@pytest.mark.parametrize(
    "link",
    [
        "https://www.ycombinator.com/companies/acme/jobs/a8q0HAf-ai-engineer",
        "https://www.workatastartup.com/jobs/122585",
    ],
)
def test_both_sites_of_ycombinator_are_read(site: Callable[..., Page], link: str) -> None:
    job = {"title": "AI Engineer", "location": "IN / Remote (IN)", "minExperience": "3+ years"}
    if "workatastartup" in link:
        page = ycombinator_page(job | {"descriptionHtml": "<p>Build agents.</p><p>SQL</p>"})
    else:
        published = job_data(
            description="<p>Build agents.</p><p>SQL</p>",
            datePosted="2026-11-13T15:16:49Z",
            jobLocation=[{"address": {"addressLocality": None, "addressCountry": "IN"}}],
        )
        page = ycombinator_page(job | {"description": "Build *agents*."}, published)
    found = read_job(site({link: page}), link)
    posting = found.posting
    assert (posting.title, posting.company) == ("AI Engineer", "Acme")
    assert (posting.location, posting.work_mode) == ("India / Remote (India)", "Remote")
    assert found.description.splitlines() == ["Build agents.", "SQL", "", "Experience: 3+ years"]
    if "workatastartup" not in link:
        assert posting.posted_at == datetime(2026, 11, 13, 15, 16, 49, tzinfo=UTC)


def test_a_job_that_ycombinator_no_longer_has_is_closed(site: Callable[..., Page]) -> None:
    link = "https://www.ycombinator.com/companies/acme/jobs/a8q0HAf-ai-engineer"
    with pytest.raises(JobPageError, match="closed"):
        read_job(site({link: "<h1>Page not found</h1>"}), link)


def test_indeed_shows_the_job_beside_the_search_results(site: Callable[..., Page]) -> None:
    link = "https://in.indeed.com/viewjob?jk=a8e233114fad765e&from=serp"
    opened = page_address(link)
    assert opened.startswith("https://in.indeed.com/jobs?")  # programs may not open /viewjob
    job = read_job(site({opened: indeed_page()}), link)
    assert (job.posting.title, job.posting.company) == ("AI Engineer", "Acme")
    assert (job.posting.location, job.posting.work_mode) == ("Gurugram, Haryana", "Hybrid")
    assert job.posting.posted_at is not None
    assert (datetime.now(UTC) - job.posting.posted_at).days == 3
    assert job.description.splitlines() == [
        "Build agents & tools.",
        "Python",
        "",
        "Pay: ₹5,00,000 a year",
    ]
    assert is_logged_out(site({link: "<a href=/auth>Sign in</a>"}), link)


def test_another_job_that_indeed_selects_is_not_taken_for_this_one(
    site: Callable[..., Page],
) -> None:
    link = "https://in.indeed.com/viewjob?jk=ffffffffffffffff"
    with pytest.raises(JobPageError, match="could not be read"):
        read_job(site({page_address(link): indeed_page()}), link)


GREENHOUSE = {
    "title": "AI Engineer ",
    "company_name": "Acme Careers",
    "location": {"name": "Hybrid in Bangalore, India"},
    "first_published": "2026-10-14T07:32:28-04:00",
    "content": "&lt;p&gt;Build agents &amp;amp; tools.&lt;/p&gt;&lt;li&gt;Python&lt;/li&gt;",
}


@pytest.mark.parametrize(
    ("link", "page"),
    [
        ("https://job-boards.greenhouse.io/acme/jobs/7", "<p>Apply for this job</p>"),
        ("https://boards.greenhouse.io/embed/job_app?for=acme&token=7", "<p>Apply</p>"),
        (
            "https://acme.com/careers?gh_jid=7",
            "<p>Hi</p><iframe src='https://job-boards.greenhouse.io/embed/job_app?for=acme&v=x'>",
        ),
        (
            "https://acme.com/careers?gh_jid=7",
            "<script src='https://boards.greenhouse.io/embed/job_board/js?for=acme'></script>",
        ),
        (
            "https://acme.com/careers/ai-engineer--7000007",
            "<iframe src='https://job-boards.greenhouse.io/embed/job_app?for=acme'></iframe>",
        ),
    ],
)
def test_greenhouse_tells_about_its_jobs_itself(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch, link: str, page: str
) -> None:
    asked: list[tuple[str, str]] = []

    def answer(_: Page, board: str, number: str) -> dict[str, Any]:
        asked.append((board, number))
        return GREENHOUSE

    monkeypatch.setattr(job_page, "_ask_greenhouse", answer)
    job = read_job(site({link: page}), link)
    assert asked == [("acme", "7000007" if "--" in link else "7")]
    assert (job.posting.title, job.posting.company) == ("AI Engineer", "Acme")
    assert job.posting.location == "Hybrid in Bangalore, India"
    # Companies keep the date of the first posting for months, so it does not count.
    assert job.posting.posted_at is None
    assert job.description.splitlines() == ["Build agents & tools.", "Python"]


def test_a_company_is_not_called_after_its_job_board(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    link = "https://job-boards.greenhouse.io/acme/jobs/7"
    job = GREENHOUSE | {"company_name": "Acme Job Board"}
    monkeypatch.setattr(job_page, "_ask_greenhouse", lambda *_: job)
    assert read_job(site({link: "<p>Hi</p>"}), link).posting.company == "Acme"


def test_smartrecruiters_tells_about_its_jobs_itself(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, str]] = []

    def answer(_: Page, employer: str, number: str) -> dict[str, Any]:
        asked.append((employer, number))
        return {
            "name": "AI Engineer",
            "company": {"name": "Acme Labs"},
            "location": {"city": "Pune", "fullLocation": "Pune, , India", "hybrid": True},
            "jobAd": {"sections": {"a": {"title": "Qualifications", "text": "<p>Python</p>"}}},
        }

    monkeypatch.setattr(job_page, "_ask_smartrecruiters", answer)
    link = "https://jobs.smartrecruiters.com/AcmeLabs/744-ai-engineer"
    job = read_job(site({link: "<h1>AI Engineer</h1>"}), link)
    assert asked == [("AcmeLabs", "744")]
    assert (job.posting.title, job.posting.company) == ("AI Engineer", "Acme Labs")
    assert (job.posting.location, job.posting.work_mode) == ("Pune, India", "Hybrid")
    assert job.description == "Qualifications\nPython"


def test_taleo_jobs_are_read_from_the_page(site: Callable[..., Page]) -> None:
    link = "https://acme.taleo.net/careersection/ex/jobdetail.ftl?job=7"
    part = "requisitionDescriptionInterface"
    page = f"""<p>JOB SEARCH</p><div id="{part}.descRequisitionContainer">
      <span id="{part}.reqTitleLinkAction.row1">AI Engineer</span>
      <div><span>Build agents with Python.</span></div>
      <div><span>Primary Location</span><span>:</span> <span>India-Maharashtra-Pune</span></div>
      </div><div id="{part}.reqTitleLinkAction.row2">Another job</div>"""
    job = read_job(site({link: page}), link)
    assert (job.posting.title, job.posting.company) == ("AI Engineer", "Acme")
    assert job.posting.location == "Pune, Maharashtra, India"
    assert "Build agents with Python." in job.description
    assert "Another job" not in job.description


@pytest.mark.parametrize(
    "company", ["India: Acme Technology Private Limited", "0042 Acme Technology Private Limited"]
)
def test_workday_shows_more_on_the_page_than_in_its_data(
    site: Callable[..., Page], company: str
) -> None:
    link = "https://acme.wd1.myworkdayjobs.com/en-US/Careers/job/Pune-India/AI-Engineer_R-7"

    def fact(name: str, *values: str) -> str:
        shown = "".join(f"<dd>{value}</dd>" for value in values)
        return f"<div data-automation-id={name}><dl><dt>{name}</dt>{shown}</dl></div>"

    page = (
        job_data(hiringOrganization={"name": company}, jobLocation={"address": "Pune, India"})
        + "<div data-automation-id=job-posting-details>"
        + fact("remoteType", "Hybrid")
        + fact("locations", "Pune, India", "Hyderabad, India")
        + "</div><div data-automation-id=similarJobsCard>"
        + fact("locations", "Tokyo, Japan")
        + "</div>"
    )
    job = read_job(site({link: page}), link).posting
    assert job.company == "Acme Technology Private Limited"
    assert (job.location, job.work_mode) == ("Pune, India, Hyderabad, India", "Hybrid")


@pytest.mark.parametrize(
    ("experience", "shown"),
    [("0-1", "Experience: 0-1 years"), ("3 Years", "Experience: 3 Years"), ("", None)],
)
def test_keka_jobs_are_read_from_the_page(
    site: Callable[..., Page], experience: str, shown: str | None
) -> None:
    link = "https://acme.keka.com/careers/jobdetails/42"

    def fact(icon: str, text: str) -> str:
        return f"<div><span class='icon {icon}'></span> <span>{text}</span></div>" if text else ""

    page = (
        "<a href='http://www.linkedin.com/shareArticle?mini=true&url=https://acme.keka.com/42"
        "&title=Acme%20Pvt.%20Ltd%20is%20hiring%20for%20AI%20Engineer'></a>"
        "<div class=job-details-container><span>ACME/7</span><h1> AI Engineer </h1>"
        + fact("ki-user-tie", experience)
        + fact("ki-location", "Pune, Mumbai")
        + fact("ki-briefcase", "Full-Time")
        + "<div class='job-description-container '><p>Build chatbots.</p><p>Python</p></div>"
        "<button>Apply for this job</button></div>"
        "<p>SIMILAR OPENINGS</p><h1>Sales Manager</h1>"
    )
    job = read_job(site({link: page}), link)
    assert job.posting.title == "AI Engineer"
    assert (job.posting.company, job.posting.location) == ("Acme Pvt. Ltd", "Pune, Mumbai")
    lines = [line for line in job.description.splitlines() if line]
    assert lines == ["Build chatbots.", "Python", *([shown] if shown else [])]


@pytest.mark.parametrize(
    ("link", "message"),
    [
        (
            "https://acme.wd1.myworkdayjobs.com/Careers/job/AI-Engineer_R-7",
            "The page you are looking for doesn't exist.",
        ),
        (
            "https://acme.keka.com/careers/jobdetails/1",
            "The Job posting is not available anymore",
        ),
        (
            "https://acme.taleo.net/careersection/ex/jobdetail.ftl?job=1",
            "The job is no longer available.",
        ),
    ],
)
def test_a_missing_job_is_reported_as_closed(
    site: Callable[..., Page], link: str, message: str
) -> None:
    page = site({link: f"<p>{message}</p>"})
    with pytest.raises(JobPageError, match="closed"):
        read_job(page, link)


def test_a_company_page_without_greenhouse_is_read_as_usual(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(job_page, "_ask_greenhouse", lambda *_: pytest.fail("asked"))
    link = "https://acme.com/careers?gh_jid=7"
    assert read_job(site({link: job_data()}), link).posting.title == "AI Engineer"


def test_the_published_job_data_is_used(site: Callable[..., Page]) -> None:
    job = read_job(site({NAUKRI: job_data()}), NAUKRI)
    assert job.posting.portal == "naukri"
    assert (job.posting.title, job.posting.company) == ("AI Engineer", "Acme")
    assert job.posting.location == "Pune, Bengaluru"
    assert job.posting.posted_at is not None
    assert job.posting.posted_at.date() == date(2026, 12, 17)
    assert job.description.splitlines() == ["Build agents.", "Python", "SQL & Pandas"]
    # Each portal makes up its own expiry date, which would hide duplicates.
    assert job.posting.deadline_at is None


def test_the_date_on_a_companys_own_site_does_not_count(site: Callable[..., Page]) -> None:
    link = "https://jobs.lever.co/acme/1"
    job = read_job(site({link: job_data(datePosted="2026-01-01")}), link)
    assert job.posting.title == "AI Engineer"
    assert job.posting.posted_at is None


@pytest.mark.parametrize(
    ("shown", "hours"),
    [
        ("Reposted 1 day ago", 24),
        ("3 days ago", 72),
        ("30 minutes ago", 0.5),
        ("5 hours ago", 5),
        ("2 weeks ago", 14 * 24),
        ("1 month ago", 30 * 24),
        ("Just now", 0),
        ("Over 100 applicants", None),
    ],
)
def test_the_age_shown_on_a_page_becomes_a_time(shown: str, hours: float | None) -> None:
    now = datetime(2026, 12, 23, 12, tzinfo=UTC)
    expected = None if hours is None else now - timedelta(hours=hours)
    assert posted_time(shown, "linkedin", now) == expected


def test_a_day_on_naukri_counts_until_its_end() -> None:
    now = datetime(2026, 12, 23, 12, tzinfo=UTC)
    posted = posted_time("1 day ago", "naukri", now)
    assert posted is not None
    assert posted.astimezone().date() == now.astimezone().date() - timedelta(days=1)
    assert timedelta(0) < now - posted < timedelta(hours=24)


def test_linkedin_descriptions_are_encoded_twice(site: Callable[..., Page]) -> None:
    text = "&lt;p&gt;R&amp;amp;D role&lt;br&gt;in Python&lt;/p&gt;"
    page = site({LINKEDIN: job_data(description=text, title="R&amp;D Engineer")})
    job = read_job(page, LINKEDIN)
    assert job.description == "R&D role\nin Python"
    assert job.posting.title == "R&D Engineer"


def test_job_data_can_be_nested_or_broken(site: Callable[..., Page]) -> None:
    inner = job_data(jobLocation=[], jobLocationType="TELECOMMUTE", datePosted="soon")
    inner = inner.removeprefix("<script type='application/ld+json'>").removesuffix("</script>")
    html = (
        "<script type='application/ld+json'>{broken</script>"
        f"<script type='application/ld+json'>{{\"@graph\": [{inner}]}}</script>"
    )
    job = read_job(site({NAUKRI: html}), NAUKRI)
    assert job.posting.work_mode == "Remote"
    assert job.posting.location == ""
    assert job.posting.posted_at is None


def test_naukri_shows_the_experience_only_beside_the_description(site: Callable[..., Page]) -> None:
    title = "<title>AI Engineer - Pune - Acme - 0 to 3 years of experience</title>"
    job = read_job(site({NAUKRI: title + job_data()}), NAUKRI)
    assert job.description.endswith("Experience: 0 to 3 years")
    # The description wins if it says something itself.
    stated = job_data(description="<p>Needs 5+ years.</p>")
    job = read_job(site({NAUKRI: title + stated}), NAUKRI)
    assert job.description == "Needs 5+ years."


def test_hirist_writes_dates_places_and_experience_in_its_own_way(
    site: Callable[..., Page],
) -> None:
    link = "https://www.hirist.com/j/acme-ai-engineer-7"
    data = job_data(
        title="Acme - AI Engineer",
        datePosted="17-12-2026",
        jobLocation=[{"address": {"addressLocality": "Gurgaon/Pune/Others"}}],
        experienceRequirements={"monthsOfExperience": 36},
    )
    job = read_job(site({link: data}), link)
    assert (job.posting.title, job.posting.company) == ("AI Engineer", "Acme")
    assert job.posting.location == "Gurgaon, Pune"
    assert job.posting.posted_at is not None
    assert job.posting.posted_at.astimezone().date() == date(2026, 12, 17)
    assert job.description.endswith("Experience: 3+ years")


def test_a_page_may_need_a_moment_to_notice_the_login(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    link = "https://www.hirist.com/j/ai-engineer-7"
    button = "<button id=b>Login</button>"
    late = "<script>setTimeout(() => document.getElementById('b').remove(), 600)</script>"
    assert not stays_logged_out(site({link: button + late}), link)
    monkeypatch.setattr(job_page, "LOGIN_CHECK_SECONDS", 0.3)
    assert stays_logged_out(site({link: button}), link)


@pytest.mark.parametrize(
    ("salary", "shown"),
    [
        (
            {"currency": "INR", "value": {"minValue": 300000, "maxValue": "6,00,000"}},
            "Pay: 300000 to 600000 INR per year",
        ),
        ({"currency": "INR", "value": {"value": "Not disclosed"}}, None),
        ({"currency": "INR", "value": {"minValue": 0, "maxValue": 0}}, None),
        ("hidden", None),
    ],
)
def test_published_pay_becomes_part_of_the_description(
    site: Callable[..., Page], salary: object, shown: str | None
) -> None:
    lines = read_job(site({NAUKRI: job_data(baseSalary=salary)}), NAUKRI).description.splitlines()
    assert (lines[-1] == shown) if shown else not any("Pay" in line for line in lines)


def test_the_more_link_is_not_part_of_the_description(site: Callable[..., Page]) -> None:
    html = (
        "<title>ML Engineer | Acme | LinkedIn</title><p>About the job</p><p>Python</p><p>… more</p>"
    )
    assert read_job(site({LINKEDIN: html}), LINKEDIN).description == "Python"


def test_a_logged_in_linkedin_page_is_read_from_its_text(site: Callable[..., Page]) -> None:
    job = read_job(site({LINKEDIN: EASY_APPLY}), LINKEDIN)
    assert (job.posting.title, job.posting.company) == ("AI Engineer", "Acme")
    assert job.posting.location == "Pune, Maharashtra, India"
    assert job.posting.posted_at is not None
    assert (datetime.now(UTC) - job.posting.posted_at).days == 14
    assert "Python and SQL" in job.description
    assert "0-2 years" in job.description
    assert "anvils" not in job.description


def test_a_description_that_loads_late_is_waited_for(site: Callable[..., Page]) -> None:
    page = site({LINKEDIN: "<div id=app></div>"})
    page.evaluate(
        "html => setTimeout(() => document.getElementById('app').innerHTML = html, 300)",
        job_data(),
    )
    assert read_job(page, LINKEDIN).posting.title == "AI Engineer"


@pytest.mark.parametrize(
    ("html", "message"),
    [
        ("<p>Hello</p>", "could not be read"),
        (f"<p>No longer accepting applications</p>{job_data()}", "closed"),
        (job_data(description="Join our dynamic team at Test_Flipkart. Python."), "test posting"),
        (job_data(description="<p>Company Name: Test_Acme</p>Python"), "test posting"),
    ],
)
def test_pages_without_an_open_job_are_reported(
    site: Callable[..., Page], html: str, message: str
) -> None:
    with pytest.raises(JobPageError, match=message):
        read_job(site({LINKEDIN: html}), LINKEDIN)


# What these sites really showed for closed jobs on 2026-12-30.
CLOSED = {
    "https://www.linkedin.com/jobs/view/4505511910/": "<h1>Page not found</h1>",
    "https://www.linkedin.com/jobs/view/4505511911/": "<p>No longer accepting applications</p>"
    f"{job_data()}",
    "https://www.naukri.com/job-listings-x-1": "<p>Job you are looking for is expired</p>"
    "<h2>Software Engineer Jobs In Gurugram</h2>",
    "https://www.foundit.in/job/x-1": "<p>Job you are looking for is expired</p>",
    "https://www.hirist.com/j/x-1200000": "<title>hirist.com - 404 Error Found</title>"
    "<p>Page not found</p>",
    "https://cutshort.io/job/x-1": "<h1>Error 404</h1>",
    "https://wellfound.com/jobs/2000000-x": "<h1>Job not found</h1>",
    "https://internshala.com/job/detail/x1": "<h1>ERROR 404</h1>",
    "https://internshala.com/job/detail/x2": "<p>Applications are closed for this internship</p>"
    f"{job_data()}",
    "https://unstop.com/jobs/x-1894985": f"{job_data()}<b>Closed</b><p>Application Closed</p>",
    "https://jobs.weekday.works/x": "<h1>Job no longer available</h1><p>This job is no longer "
    "available</p>",
    "https://www.workatastartup.com/jobs/40000": "<title>Y Combinator | Page not found</title>"
    "<h1>Page not found</h1>",
    "https://in.indeed.com/viewjob?jk=a8e233114fad765e": "<p>This job has expired on Indeed</p>",
    "https://www.instahyre.com/job-1-x/": "<p>This opportunity is no longer available</p>",
}


@pytest.mark.parametrize("link", CLOSED)
def test_each_platform_says_in_its_own_way_that_a_job_is_closed(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch, link: str
) -> None:
    monkeypatch.setattr(job_page, "GONE_SECONDS", 0)
    with pytest.raises(JobClosedError):
        read_job(site({link: CLOSED[link]}), link)


STILL_OPEN = [
    "We are not closed to new ideas. This position is closed to nobody.",
    "Fix 404 errors and build a page not found view.",
    "This role has been filled with energy since 2015.",
    "The last application closed a big deal.",
    "We are not accepting applications from agencies or by email.",
    "Applications are reviewed weekly. The deadline is 12 January.",
]


@pytest.mark.parametrize("text", STILL_OPEN)
def test_a_description_with_such_words_is_an_open_job(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    monkeypatch.setattr(job_page, "GONE_SECONDS", 0)
    page = site({LINKEDIN: job_data(description=f"Python. {text}") + f"<p>{text}</p>"})
    assert text in read_job(page, LINKEDIN).description


def test_a_job_that_appears_after_a_not_found_page_is_open(site: Callable[..., Page]) -> None:
    late = json.dumps(job_data())
    script = f"setTimeout(() => {{ document.body.innerHTML = {late} }}, 400)"
    script = script.replace("</", "<\\/")
    page = site({LINKEDIN: f"<h1>Page not found</h1><script>{script}</script>"})
    assert read_job(page, LINKEDIN).posting.title == "AI Engineer"


def test_code_names_do_not_make_it_a_test_posting(site: Callable[..., Page]) -> None:
    html = job_data(description="Look at test_cases and Test_Runner. Good at testing.")
    assert "Test_Runner" in read_job(site({LINKEDIN: html}), LINKEDIN).description


@pytest.mark.parametrize(
    ("link", "opened"),
    [
        ("https://in.linkedin.com/jobs/view/ai-engineer-at-acme-123?trk=x", LINKEDIN),
        ("https://www.linkedin.com/jobs/collections/recommended/?currentJobId=123", LINKEDIN),
        (NAUKRI, NAUKRI),
    ],
)
def test_linkedin_links_open_the_job_itself(link: str, opened: str) -> None:
    assert page_address(link) == opened


def test_linkedin_tells_where_a_company_takes_applications(site: Callable[..., Page]) -> None:
    acme = "https://careers.acme.example.com/jobs/7?utm_source=LinkedIn"
    leave = "https://www.linkedin.com/safety/go/?" + urlencode({"url": acme, "mt": "x"})
    blog = "https://www.linkedin.com/safety/go/?url=https%3A%2F%2Fblog.example.com"
    other = f"<a href='{blog}'>Blog</a>"
    page = site({LINKEDIN: f"{other}<a href='{leave}'><span>Apply</span></a>"})
    assert company_page(page, LINKEDIN) == acme
    easy = "<button aria-label='Easy Apply to this job'>Easy Apply</button>"
    assert company_page(site({LINKEDIN: other + easy}), LINKEDIN) is None


def test_naukri_tells_where_a_company_takes_applications(site: Callable[..., Page]) -> None:
    acme = "http://careers.acme.example.com/jobs/7"
    data = "https://www.naukri.com/jobapi/v4/job/171226930212"
    for told, wanted in (
        ({"jobDetails": {"applyRedirectUrl": acme}}, acme.replace("http:", "https:")),
        ({"jobDetails": {"applyRedirectUrl": ""}}, None),
        ({"jobDetails": {}}, None),
        ([], None),
    ):
        page = site({NAUKRI: "", data: json.dumps(told)})
        with loaded_data(page.context) as loaded:
            page.evaluate("address => fetch(address).then(answer => answer.text())", data)
        assert [answer.url for answer in loaded] == [data]
        assert company_page(page, NAUKRI, loaded) == wanted
    assert company_page(page, NAUKRI) is None
