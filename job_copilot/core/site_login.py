"""The login the user saved for job sites, and the sites where it was used."""

import json
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path

from job_copilot.core.database import transaction, utc_text
from job_copilot.core.job_url import PORTAL_DOMAINS, belongs_to, employer_host, identify_site
from job_copilot.core.vault import VaultError, read_encrypted, write_encrypted

LOGIN_FILE = "site_login.secret"

# Systems on which many companies take applications, and where their emails come from. A page there
# belongs to the company, so the login can be used without asking.
ACCOUNT_SYSTEMS = {
    "myworkdayjobs.com": ("myworkday.com", "myworkdayjobs.com", "workday.com"),
    "myworkdaysite.com": ("myworkday.com", "myworkdaysite.com", "workday.com"),
    "oraclecloud.com": ("oracle.com", "oraclecloud.com"),
    "taleo.net": ("taleo.net", "oracle.com"),
    "successfactors.com": ("successfactors.com", "successfactors.eu", "sap.com"),
    "successfactors.eu": ("successfactors.com", "successfactors.eu", "sap.com"),
    "icims.com": ("icims.com",),
    "smartrecruiters.com": ("smartrecruiters.com",),
    "avature.net": ("avature.net",),
    "brassring.com": ("brassring.com", "infinite.com"),
    "jobvite.com": ("jobvite.com",),
    "keka.com": ("keka.com",),
    "greenhouse.io": ("greenhouse.io", "greenhouse-mail.io"),
    "lever.co": ("lever.co",),
    "ashbyhq.com": ("ashbyhq.com",),
}
# "Sign in with Google" and the like lead here. The saved login is not for these accounts.
_OTHER_ACCOUNTS = (
    "google.com",
    "microsoftonline.com",
    "live.com",
    "microsoft.com",
    "apple.com",
) + ("facebook.com", "github.com", "yahoo.com", "okta.com", "x.com", "twitter.com")


@dataclass(frozen=True)
class SiteLogin:
    email: str
    password: str = field(repr=False)
    # Whether to create accounts where there is none, which accepts the site's terms for them.
    creates_accounts: bool = False
    # Whether to ask once before the login is typed at an address that is not known.
    asks_first: bool = True


def load_site_login(data_dir: Path) -> SiteLogin | None:
    path = data_dir / LOGIN_FILE
    if not path.exists():
        return None
    try:
        return SiteLogin(**json.loads(read_encrypted(path, LOGIN_FILE)))
    except (OSError, TypeError, ValueError) as error:
        raise VaultError(
            "The saved login for company sites cannot be read. Save it again on the Accounts page."
        ) from error


def save_site_login(data_dir: Path, login: SiteLogin) -> None:
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", login.email):
        raise ValueError("Enter a complete email address.")
    if not login.password:
        raise ValueError("Enter the password.")
    write_encrypted(data_dir / LOGIN_FILE, LOGIN_FILE, json.dumps(asdict(login)).encode())


def forget_site_login(data_dir: Path) -> None:
    (data_dir / LOGIN_FILE).unlink(missing_ok=True)


def is_for_other_account(url: str) -> bool:
    return any(belongs_to(employer_host(url), domain) for domain in _OTHER_ACCOUNTS)


def is_known_system(url: str) -> bool:
    host = employer_host(url)
    is_shared = any(belongs_to(host, domain) for domain in ACCOUNT_SYSTEMS)
    return is_shared or identify_site(url) in PORTAL_DOMAINS


class AccountState(StrEnum):
    ALLOWED = "ALLOWED"  # the user said that the login may be used there
    USED = "USED"
    CREATED = "CREATED"
    REFUSED = "REFUSED"  # not tried there again until the user saves the login again


class SiteAccounts:
    """Where the saved login was used, by the exact address: employers have separate accounts."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def state(self, host: str) -> AccountState | None:
        row = self._conn.execute(
            "SELECT state FROM site_accounts WHERE site = ?", (host,)
        ).fetchone()
        return AccountState(row["state"]) if row else None

    def record(self, host: str, email: str, state: AccountState) -> None:
        """An account that JobCopilot created stays marked as such while the login works."""
        if self.state(host) is AccountState.CREATED and state is not AccountState.REFUSED:
            state = AccountState.CREATED
        with transaction(self._conn):
            self._conn.execute(
                "INSERT INTO site_accounts (site, email, state, used_at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (site) DO UPDATE SET email = excluded.email, state = excluded.state,"
                " used_at = excluded.used_at",
                (host, email, state, utc_text()),
            )

    def try_again(self) -> None:
        """The user saved the login again, so it may work now where it was refused."""
        with transaction(self._conn):
            self._conn.execute(
                "UPDATE site_accounts SET state = ? WHERE state = ?",
                (AccountState.ALLOWED, AccountState.REFUSED),
            )

    def all(self) -> list[dict[str, str]]:
        rows = self._conn.execute(
            "SELECT site, email, state, used_at FROM site_accounts ORDER BY used_at DESC, site"
        )
        return [dict(row) for row in rows]
