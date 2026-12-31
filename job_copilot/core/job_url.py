"""Recognise job sites and reduce job links to one stable form."""

import re
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

PORTAL_DOMAINS = {
    "hirist": ("hirist.com", "hirist.tech"),
    "instahyre": ("instahyre.com",),
    "cutshort": ("cutshort.io",),
    "weekday": ("weekday.works",),
    "wellfound": ("wellfound.com",),
    "naukri": ("naukri.com",),
    "linkedin": ("linkedin.com",),
    "indeed": ("indeed.com",),
    "glassdoor": ("glassdoor.com", "glassdoor.co.in"),
    "foundit": ("foundit.in",),
    "internshala": ("internshala.com",),
    "unstop": ("unstop.com",),
    "ycombinator": ("workatastartup.com", "ycombinator.com"),
}
# Sites that add too few suitable jobs for now. They are not listed, and only searched when named.
SET_ASIDE = {
    "cutshort",
    "weekday",
    "wellfound",
    "internshala",
    "glassdoor",  # shows the same jobs as Indeed
    "foundit",  # mostly copies of LinkedIn jobs
}
ATS_DOMAINS = {
    "greenhouse": ("greenhouse.io",),
    "lever": ("lever.co",),
    "ashby": ("ashbyhq.com",),
    "workday": ("myworkdayjobs.com",),
    "keka": ("keka.com",),
    "smartrecruiters": ("smartrecruiters.com",),
    "icims": ("icims.com",),
    "taleo": ("taleo.net",),
}

_TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "gh_src",
    "lever-source",
    "msclkid",
    "refid",
    "trackingid",
    "trk",
    "trkinfo",
}
# Where each site keeps the job's number: in the path, where the words before it can change, or in
# the query. On a page of search results, that is the job shown beside them.
_JOB_PATHS = {
    "linkedin": re.compile(r"/jobs/view/(?:[^/]*-)?(\d+)/?"),
    "hirist": re.compile(r"/j/(?:[^/]*-)?(\d+)(?:\.html)?/?"),
    "instahyre": re.compile(r"/job-(\d+)-[^/]*/?"),
    "cutshort": re.compile(r"/job/(?:[^/]*-)?([A-Za-z0-9]{8})/?"),
    "greenhouse": re.compile(r"/[^/]+/jobs/(\d+)/?"),
    "workday": re.compile(r"/(?:[^/]+/)*job/(?:[^/]+/)*[^/]*_([A-Za-z0-9-]+)(?:/apply(?:/.*)?)?/?"),
    "unstop": re.compile(r"/(?:jobs|internships)/(?:[^/]*-)?(\d+)/?"),
    # The company's page on ycombinator.com, or a number on workatastartup.com.
    "ycombinator": re.compile(
        r"/(?:companies/[^/]+/jobs/(?=\w{7}\b)|jobs/(?=\d+/?$))(\w+)(?:-[^/]*)?/?"
    ),
    "keka": re.compile(r"/(?:careers/)?(?:jobdetails|applyjob)/(\d+)/?", re.I),
    "smartrecruiters": re.compile(r"/[^/]+/(\d+)(?:-[^/]*)?/?"),
}
_JOB_QUERIES = {
    "linkedin": ("currentJobId",),
    "indeed": ("vjk", "jk"),
    "greenhouse": ("token",),
    "taleo": ("job",),
}
_JOB_LINKS = {
    "linkedin": "https://linkedin.com/jobs/view/{}",
    "hirist": "https://hirist.com/j/{}",
    "instahyre": "https://instahyre.com/job-{}",
    "cutshort": "https://cutshort.io/job/{}",
    "indeed": "https://indeed.com/viewjob?jk={}",
    "greenhouse": "https://greenhouse.io/jobs/{}",
    "workday": "https://{host}/job/{}",  # each employer has numbers of its own
    "unstop": "https://unstop.com/jobs/{}",
    "ycombinator": "https://{host}/jobs/{}",
    "keka": "https://{host}/careers/jobdetails/{}",
    "smartrecruiters": "https://{host}/{employer}/{}",
    "taleo": "https://{host}/job/{}",
}
# Employers' forms with an address of their own, so that nobody has to press Apply. On Greenhouse
# the form is on the page of the job.
_FORMS = {
    "greenhouse": re.compile(r"/(?:[^/]+/jobs/\d+|embed/job_app)/?"),
    "lever": re.compile(r"/[^/]+/[0-9a-f-]{36}(?:/apply)?/?"),
    "ashby": re.compile(r"/[^/]+/[0-9a-f-]{36}(?:/application)?/?"),
}
_FORM_PATHS = {"greenhouse": "", "lever": "/apply", "ashby": "/application"}
_SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu", "gen", "ind", "firm"}
# Sites that only serve to log in.
LOGIN_HOSTS = {"account.ycombinator.com"}


def _host(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
    except ValueError:
        host = None
    if not host or parts.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Not a web address: {url!r}")
    return host.removeprefix("www.")


def belongs_to(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def main_domain(host: str) -> str:
    """The part that somebody registered: careers.acme.co.in belongs to acme.co.in."""
    labels = host.casefold().split(".")
    is_long = len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL
    return ".".join(labels[-3 if is_long else -2 :])


def identify_site(url: str) -> str:
    """Key of the portal or ATS that owns the link, or "other"."""
    host = _host(url)
    for key, domains in (PORTAL_DOMAINS | ATS_DOMAINS).items():
        if any(belongs_to(host, domain) for domain in domains):
            return key
    return "other"


def employer_host(url: str) -> str:
    return _host(url)


def external_id_from_url(url: str) -> str | None:
    """The site's own job ID, where the link format is known."""
    site = identify_site(url)
    parts = urlsplit(url.strip())
    if site in _JOB_PATHS and (match := _JOB_PATHS[site].fullmatch(parts.path)):
        return match[1]
    query = parse_qs(parts.query)
    return next((query[name][0] for name in _JOB_QUERIES.get(site, ()) if name in query), None)


def application_form(url: str) -> str | None:
    """The address of the application form, for employers' sites where the job's link tells it."""
    site = identify_site(url)
    parts = urlsplit(url.strip())
    if site not in _FORMS or not _FORMS[site].fullmatch(parts.path):
        return None
    end = _FORM_PATHS[site]
    path = parts.path.rstrip("/").removesuffix(end) + end
    return parts._replace(path=path, fragment="").geturl()


def canonical_url(url: str) -> str:
    """One stable form per job link, for comparing. Open the original link instead."""
    host = _host(url)
    if job_id := external_id_from_url(url):
        employer = urlsplit(url.strip()).path.split("/")[1:2]
        return _JOB_LINKS[identify_site(url)].format(job_id, host=host, employer="".join(employer))

    parts = urlsplit(url.strip())
    params = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMS and not key.lower().startswith("utm_")
    )
    query = f"?{urlencode(params)}" if params else ""
    # Some single-page sites keep the job in the fragment (#/job/7); others are just anchors.
    fragment = f"#{parts.fragment}" if parts.fragment.startswith(("/", "!/")) else ""
    port = f":{parts.port}" if parts.port else ""
    path = parts.path.rstrip("/") or ("/" if fragment else "")
    return f"https://{host}{port}{path}{query}{fragment}"
