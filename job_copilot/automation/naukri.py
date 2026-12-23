"""Naukri sends the resume in the user's profile, so the tailored one has to be put there first."""

from pathlib import Path

from playwright.sync_api import BrowserContext, Error

from job_copilot.automation.form_filler import upload_file

PROFILE_PAGE = "https://www.naukri.com/mnjuser/profile"
UPLOAD_WAIT_MS = 15_000


def replace_profile_resume(context: BrowserContext, resume: Path, full_name: str) -> str | None:
    """Choose the file in a new profile tab, which stays open for the user to check.

    Returns the name to look for, or None if the page has no upload.
    """
    page = context.new_page()
    page.goto(PROFILE_PAGE, wait_until="domcontentloaded")
    upload = page.locator(".resume-upload-container input[type=file]")
    file = upload_file(resume, full_name)
    try:
        upload.set_input_files(file, timeout=UPLOAD_WAIT_MS)
    except Error:
        return None
    return file["name"]
