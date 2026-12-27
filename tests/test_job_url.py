import pytest

from job_copilot.core.job_url import (
    application_form,
    canonical_url,
    external_id_from_url,
    identify_site,
)

LEVER = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-444455556666"
ASHBY = "https://jobs.ashbyhq.com/Acme%20AI/0c1d2e3f-1111-2222-3333-444455556666"


@pytest.mark.parametrize(
    ("link", "form"),
    [
        (LEVER, f"{LEVER}/apply"),
        (f"{LEVER}/apply?lever-source=x", f"{LEVER}/apply?lever-source=x"),
        (ASHBY, f"{ASHBY}/application"),
        (
            "https://job-boards.greenhouse.io/acme/jobs/123#app",
            "https://job-boards.greenhouse.io/acme/jobs/123",
        ),
        (
            "https://boards.greenhouse.io/embed/job_app?for=acme&token=1",
            "https://boards.greenhouse.io/embed/job_app?for=acme&token=1",
        ),
        ("https://jobs.lever.co/acme", None),
        ("https://acme.example/jobs?gh_jid=123", None),
        ("https://www.naukri.com/job-listings-1", None),
    ],
)
def test_forms_with_an_address_of_their_own(link: str, form: str | None) -> None:
    assert application_form(link) == form


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://in.linkedin.com/jobs/view/sde-at-acme-42?trk=x",
            "https://linkedin.com/jobs/view/42",
        ),
        ("https://www.linkedin.com/jobs/view/42/", "https://linkedin.com/jobs/view/42"),
        (
            "https://www.linkedin.com/jobs/search/?currentJobId=42&refId=z",
            "https://linkedin.com/jobs/view/42",
        ),
        (
            " HTTP://WWW.Example.com/Jobs/1/?utm_source=a&b=2&a=1#top ",
            "https://example.com/Jobs/1?a=1&b=2",
        ),
        ("https://acme.com/careers?gh_jid=7&gh_src=q", "https://acme.com/careers?gh_jid=7"),
        ("https://boards.greenhouse.io/acme/jobs/7?gh_src=q", "https://greenhouse.io/jobs/7"),
        ("https://job-boards.greenhouse.io/acme/jobs/7#app", "https://greenhouse.io/jobs/7"),
        (
            "https://acme.wd1.myworkdayjobs.com/en-US/Careers/job/Pune-India/AI-Engineer_R-7?q=ai",
            "https://acme.wd1.myworkdayjobs.com/job/R-7",
        ),
        (
            "https://acme.wd1.myworkdayjobs.com/Careers/job/AI-Engineer_R-7/apply/applyManually",
            "https://acme.wd1.myworkdayjobs.com/job/R-7",
        ),
        ("https://acme.wd1.myworkdayjobs.com/Jobs", "https://acme.wd1.myworkdayjobs.com/Jobs"),
        (
            "https://jobs.smartrecruiters.com/Acme/744000168700409-ai-engineer?oga=true",
            "https://jobs.smartrecruiters.com/Acme/744000168700409",
        ),
        ("https://jobs.smartrecruiters.com/Acme", "https://jobs.smartrecruiters.com/Acme"),
        (
            "https://acme.taleo.net/careersection/ex/jobdetail.ftl?job=7&lang=en&tz=x",
            "https://acme.taleo.net/job/7",
        ),
        (
            "https://unstop.com/jobs/ai-engineer-acme-1893778?ref=x",
            "https://unstop.com/jobs/1893778",
        ),
        (
            "https://www.ycombinator.com/companies/acme/jobs/a8q0HAf-ai-engineer",
            "https://ycombinator.com/jobs/a8q0HAf",
        ),
        (
            "https://www.workatastartup.com/jobs/122585",
            "https://workatastartup.com/jobs/122585",
        ),
        (
            "https://acme.keka.com/JobDetails/42?source=linkedin",
            "https://acme.keka.com/careers/jobdetails/42",
        ),
        (
            "https://acme.keka.com/careers/applyjob/42",
            "https://acme.keka.com/careers/jobdetails/42",
        ),
        (
            "https://boards.greenhouse.io/embed/job_app?for=acme&token=7",
            "https://greenhouse.io/jobs/7",
        ),
        ("https://acme.com/#/job/7", "https://acme.com/#/job/7"),
        ("https://www.hirist.com/j/acme-ai-engineer-7?ref=sp&jobPos=1", "https://hirist.com/j/7"),
        ("https://www.hirist.tech/j/ai-engineer-7.html", "https://hirist.com/j/7"),
        ("https://www.instahyre.com/job-7-ml-at-a-2-pune/", "https://instahyre.com/job-7"),
        ("https://www.hirist.com/k/ai-jobs", "https://hirist.com/k/ai-jobs"),
        (
            "https://cutshort.io/job/AI-Engineer-Pune-Acme-ahxBpCtX?utm_source=x",
            "https://cutshort.io/job/ahxBpCtX",
        ),
        ("https://cutshort.io/jobs/startup-jobs", "https://cutshort.io/jobs/startup-jobs"),
        (
            "https://in.indeed.com/viewjob?jk=a8e233114fad765e&from=serp",
            "https://indeed.com/viewjob?jk=a8e233114fad765e",
        ),
        (
            "https://in.indeed.com/jobs?q=AI+Engineer&l=India&vjk=a8e233114fad765e",
            "https://indeed.com/viewjob?jk=a8e233114fad765e",
        ),
    ],
)
def test_canonical_url(url: str, expected: str) -> None:
    assert canonical_url(url) == expected


@pytest.mark.parametrize("url", ["", "not a url", "javascript:alert(1)", "file:///C:/x"])
def test_rejects_non_web_urls(url: str) -> None:
    with pytest.raises(ValueError, match="web address"):
        canonical_url(url)


def test_identify_site() -> None:
    assert identify_site("https://in.linkedin.com/jobs/view/1") == "linkedin"
    assert identify_site("https://www.glassdoor.co.in/job/1") == "glassdoor"
    assert identify_site("https://acme.wd3.myworkdayjobs.com/x") == "workday"
    assert identify_site("https://notlinkedin.com/jobs/view/1") == "other"


def test_external_id_only_for_known_formats() -> None:
    assert external_id_from_url("https://www.linkedin.com/jobs/view/sde-ii-at-acme-42") == "42"
    assert external_id_from_url("https://example.com/jobs/42") is None
