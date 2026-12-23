import sys
from pathlib import Path
from typing import Any

import pytest

from job_copilot.core.vault import SessionVault, VaultError, only_site_data, session_key

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="uses Windows encryption")


def cookie(domain: str, name: str = "sid") -> dict[str, Any]:
    return {"name": name, "value": "secret-value", "domain": domain, "path": "/"}


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://www.linkedin.com/jobs/view/1", "linkedin"),
        ("https://in.linkedin.com/feed", "linkedin"),
        ("https://www.glassdoor.co.in/Job", "glassdoor"),
        # Employers on one system have separate accounts.
        ("https://acme.keka.com/careers", "acme.keka.com"),
        ("https://other.keka.com/careers", "other.keka.com"),
        ("https://careers.example.com/x", "careers.example.com"),
    ],
)
def test_each_site_has_its_own_login(url: str, key: str) -> None:
    assert session_key(url) == key


def test_only_the_sites_own_data_is_kept() -> None:
    state = {
        "cookies": [
            cookie(".linkedin.com"),
            cookie("www.linkedin.com"),
            cookie(".google.com"),
            cookie("notlinkedin.com"),
        ],
        "origins": [
            {"origin": "https://www.linkedin.com", "localStorage": []},
            {"origin": "https://accounts.google.com", "localStorage": []},
        ],
    }
    kept = only_site_data("linkedin", state)
    assert [c["domain"] for c in kept["cookies"]] == [".linkedin.com", "www.linkedin.com"]
    assert [o["origin"] for o in kept["origins"]] == ["https://www.linkedin.com"]


def test_one_employers_login_never_includes_anothers() -> None:
    state = {
        "cookies": [cookie("acme.keka.com"), cookie(".keka.com"), cookie("other.keka.com")],
        "origins": [],
    }
    kept = only_site_data("acme.keka.com", state)
    assert [c["domain"] for c in kept["cookies"]] == ["acme.keka.com", ".keka.com"]


@windows_only
def test_logins_are_encrypted_and_come_back_unchanged(tmp_path: Path) -> None:
    vault = SessionVault(tmp_path)
    state = {"cookies": [cookie(".naukri.com")], "origins": []}
    assert vault.load("naukri") is None
    vault.save("naukri", state)
    assert vault.load("naukri") == state

    (file,) = (tmp_path / "cookies").iterdir()
    assert b"secret-value" not in file.read_bytes()


@windows_only
def test_a_damaged_or_swapped_file_is_reported(tmp_path: Path) -> None:
    vault = SessionVault(tmp_path)
    vault.save("naukri", {"cookies": [], "origins": []})
    file = tmp_path / "cookies" / "naukri.session"
    file.rename(tmp_path / "cookies" / "linkedin.session")
    with pytest.raises(VaultError, match="--login linkedin"):
        vault.load("linkedin")


def test_a_key_cannot_leave_the_folder(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="site"):
        SessionVault(tmp_path).load("../.env")
