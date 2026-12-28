import pytest

from job_copilot.core.application_link import find_application_link

PORTAL = "https://www.workatastartup.com/jobs/1"
FORM = "https://forms.gle/AbC123"


@pytest.mark.parametrize(
    "text",
    [
        f"Apply here first: {FORM}\n\nApplications are reviewed only there.",
        f"Interested candidates can apply at {FORM}.",
        f"To apply, please visit ({FORM})",
        f"Python and SQL.\nApplication form:\n{FORM}\nThank you",
        f"Fill in this form: {FORM}",
        f"Fill out the Google form {FORM}",
        f"Read https://acme.example.com first. Submit your application via {FORM}",
        f"Apply now - {FORM}",
    ],
)
def test_a_page_to_apply_on_is_found(text: str) -> None:
    assert find_application_link(text, PORTAL) == FORM


@pytest.mark.parametrize(
    "text",
    [
        "Python and SQL, no links at all. Apply now!",
        "Visit our website: https://acme.example.com",
        "You apply AI to real problems. More about us: https://acme.example.com",
        "We build AI applications. See https://acme.example.com",
        "By applying you accept our privacy policy at https://acme.example.com/privacy",
        "Before you apply, read our privacy notice at https://acme.example.com/privacy",
        "To apply with a disability, ask for an accommodation at https://acme.example.com/help",
        # The site's own page, which the user is on already.
        "Apply here: https://www.workatastartup.com/jobs/1",
        "Apply here: https://workatastartup.com/companies/acme",
        "Apply here: http://[broken",
    ],
)
def test_other_links_are_left_alone(text: str) -> None:
    assert find_application_link(text, PORTAL) is None
