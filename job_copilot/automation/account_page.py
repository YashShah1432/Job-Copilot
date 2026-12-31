"""Recognise pages that ask for a login, a new account or a code. Reads only."""

import re
from dataclasses import dataclass, field
from enum import StrEnum

from playwright.sync_api import ElementHandle, Frame, Page

from job_copilot.automation.click_guard import account_button, lone_button
from job_copilot.automation.form_reader import Field, is_own_frame, read_form
from job_copilot.core.text import normalise


class AccountPage(StrEnum):
    LOG_IN = "log_in"
    SIGN_UP = "sign_up"
    EMAIL = "email"  # the email address comes first, alone
    SEND_CODE = "send_code"  # only a button that has a code sent
    CODE = "code"
    PHONE = "phone"  # only a phone number is accepted, so the user has to do it


_EMAIL = re.compile(r"\b(?:e ?mail|user ?name|user id|login id)\b")
_CODE = re.compile(
    r"\b(?:(?:verification|security|one time|confirmation|access|login|authentication)"
    r" (?:code|pin|passcode|password)|otp|passcode|enter (?:the )?(?:\w+ )?code|\d digit code)\b"
)
_SENT_CODE = re.compile(
    r"\b(?:the|a|your|this) (?:\w+ ){0,2}code\b|\bcode (?:we|was) (?:just )?sent\b"
)
_PHONE = re.compile(r"\b(?:mobile|phone|cell|whats ?app)\b")
_FOR_LOGIN = re.compile(
    r"\b(?:(?:sign|log) ?in|sign ?up|register|otp|one time|verif(?:y|ication)"
    r"|create (?:an )?account)\b"
)
_SENDS_CODE = re.compile(r"(?:send|get|request|email) (?:me )?(?:an? |the )?(?:\w+ )?(?:code|otp)")
_CHECKS_CODE = re.compile(r"(?:verify|confirm|validate) (?:the )?(?:\w+ )?(?:code|otp)")
_NEW_ACCOUNT = re.compile(r"\b(?:create (?:an |your |a )?(?:account|profile)|sign ?up|register)\b")
_LOGS_IN = re.compile(r"\b(?:sign|log) ?in\b")
_TERMS = re.compile(r"\b(?:terms|privacy|polic(?:y|ies)|conditions|data protection|consent)\b")
_AGREES = re.compile(r"(?:yes )?(?:i )?(?:have read and )?(?:agree|accept|consent)")
_ADVERTS = re.compile(
    r"\b(?:newsletters?|marketing|offers|promotion\w*|alerts?|sms|whats ?app|text messages"
    r"|similar|future|recommend\w*|updates|talent (?:community|network|pool)|partners)\b"
)
_ABOUT = """el => ({
  type: el.type, auto: el.autocomplete || '', max: el.maxLength,
  top: el.getBoundingClientRect().top, width: el.getBoundingClientRect().width,
  name: `${el.name} ${el.id}`.replace(/([a-z])([A-Z])/g, '$1 $2'),
  form: [...document.forms].indexOf(el.form),
})"""
_IS_SHOWN = """el => {
  const box = el.getBoundingClientRect();
  return box.width > 1 && box.height > 1 && box.right + scrollX > 0 && box.bottom + scrollY > 0
    && !el.disabled && !el.readOnly && !el.closest('[aria-hidden=true], [inert]')
    && el.checkVisibility({visibilityProperty: true, opacityProperty: true});
}"""
# An upload is often hidden behind its button. In a later step, everything around it is hidden too.
_IN_HIDDEN_STEP = """el => {
  let box = el.parentElement;
  while (box && getComputedStyle(box).display === 'contents') box = box.parentElement;
  return Boolean(box) && !box.checkVisibility();
}"""
_OLD_PASSWORD = re.compile(r"\b(?:current|old|existing) password\b")
MIN_CODE_BOXES = 4
MAX_CODE_BOXES = 10
MAX_BOX_WIDTH = 110
# Some sites draw boxes over a single field that cannot be seen itself.
_COVERED_CODE = "input[autocomplete=one-time-code], input[inputmode=numeric][maxlength]"
_HAS_SIZE = """el => {
  const box = el.getBoundingClientRect();
  return box.width > 20 && box.height > 10 && !el.disabled && !el.readOnly && el.maxLength !== 1
    && !el.closest('[inert]') && el.checkVisibility({visibilityProperty: true});
}"""


@dataclass
class AccountForm:
    kind: AccountPage
    email: ElementHandle | None = None
    email_again: list[ElementHandle] = field(default_factory=list)
    passwords: list[ElementHandle] = field(default_factory=list)
    code: list[ElementHandle] = field(default_factory=list)
    terms: list[ElementHandle] = field(default_factory=list)
    others: list[Field] = field(default_factory=list)

    @property
    def fields(self) -> list[ElementHandle]:
        """What the button beside them sends."""
        return [*self.code, *([self.email] if self.email else []), *self.passwords]

    @property
    def length(self) -> int:
        """How many characters the code has, if the page tells it by its boxes."""
        return len(self.code) if len(self.code) > 1 else 0


def is_application(page: Page) -> bool:
    return _asks_for_application(_open_fields(page))


def _open_fields(page: Page) -> list[Field]:
    return [
        f
        for f in read_form(page, everywhere=True)
        if f.kind != "file" or not f.element.evaluate(_IN_HIDDEN_STEP)
    ]


def _asks_for_application(fields: list[Field]) -> bool:
    return any(f.kind in ("file", "long_text") for f in fields)


def read_account_form(page: Page) -> AccountForm | None:
    """The login, sign-up, email or code form that is open, if the page is one."""
    fields = _open_fields(page)
    if _asks_for_application(fields):
        return None
    passwords = [
        p for p in page.locator("input[type=password]").element_handles() if p.evaluate(_IS_SHOWN)
    ]
    about = {id(f): f.element.evaluate(_ABOUT) for f in fields}
    typed = [f for f in fields if f.kind == "text"]
    if len(passwords) >= MIN_CODE_BOXES and not typed and _asks_for_code(page):
        return AccountForm(AccountPage.CODE, code=passwords)  # boxes that show dots
    if len(passwords) != 1 and (stage := _stage(typed, about)):
        return stage
    if passwords:
        first = passwords[0].evaluate(_ABOUT)
        near = [f for f in fields if about[id(f)]["form"] == first["form"]]
        return _with_password(page, near, about, passwords)

    if not typed and (covered := _covered_code(page)):
        return AccountForm(AccountPage.CODE, code=[covered])
    if not fields:
        return AccountForm(AccountPage.SEND_CODE) if lone_button(page, "send_code") else None

    boxes = _code_boxes(page, typed, about)
    code = boxes or [f for f in typed if _is_code(f, about)]
    # An address that is there already is the one that the code went to.
    sent_to = [f for f in typed if f not in code and _is_email(f, about) and "@" in f.value]
    others = [f for f in typed if f not in code and f not in sent_to]
    if code and not others and len(sent_to) < 2 and (len(code) == 1 or code is boxes):
        email = sent_to[0].element if sent_to else None
        return AccountForm(AccountPage.CODE, email, code=[f.element for f in code])
    questions = [f for f in fields if f.kind != "checkbox"]
    if len(questions) == 1 and typed and _is_email(typed[0], about):
        return AccountForm(
            AccountPage.EMAIL, typed[0].element, terms=_terms(fields), others=_unticked(fields)
        )
    if len(typed) == 1 and len(questions) <= 2 and _is_phone(typed[0], about):
        # The second one can be the country code. In an application it is an ordinary question.
        texts = page.locator("h1, h2, h3, button, [role=button], input[type=submit]")
        shown = texts.evaluate_all(
            "all => all.filter(e => e.checkVisibility()).map(e => e.innerText || e.value || '')"
        )
        if any(_FOR_LOGIN.search(normalise(text)) for text in shown):
            return AccountForm(AccountPage.PHONE, others=typed)
    return None


def _code_boxes(page: Page, typed: list[Field], about: dict[int, dict[str, object]]) -> list[Field]:
    """Boxes for one character each.

    Some sites do not say so, or let the first box take a whole code. Then their looks count.
    """
    single = [f for f in typed if about[id(f)]["max"] == 1]
    if len(single) >= MIN_CODE_BOXES and len(single) == len(typed):
        return single
    places = [(float(str(about[id(f)]["top"])), float(str(about[id(f)]["width"]))) for f in typed]
    if not MIN_CODE_BOXES <= len(typed) <= MAX_CODE_BOXES:
        return single if len(single) >= MIN_CODE_BOXES else []
    is_row = all(
        abs(top - places[0][0]) < 5 and abs(width - places[0][1]) < 3 and width <= MAX_BOX_WIDTH
        for top, width in places
    )
    return typed if is_row and _asks_for_code(page) else single * (len(single) >= MIN_CODE_BOXES)


def _covered_code(page: Page) -> ElementHandle | None:
    found = page.locator(_COVERED_CODE).element_handles()
    shown = [element for element in found if element.evaluate(_HAS_SIZE)]
    return shown[0] if len(shown) == 1 and _asks_for_code(page) else None


def _asks_for_code(page: Page) -> bool:
    text = normalise(" ".join(frame.locator("body").inner_text() for frame in _frames(page)))
    return bool(_CODE.search(text) or _SENT_CODE.search(text))


def _frames(page: Page) -> list[Frame]:
    return [frame for frame in page.frames if is_own_frame(frame, page)]


def _stage(typed: list[Field], about: dict[int, dict[str, object]]) -> AccountForm | None:
    """Microsoft's sign-up has the email address checked first, on a page with more questions."""
    codes = [f.element for f in typed if _is_code(f, about)]
    emails = [f.element for f in typed if _is_email(f, about)]
    if len(codes) > 1 or len(emails) != 1:
        return None
    if codes and _CHECKS_CODE.fullmatch(account_button("code", [*codes, *emails])):
        return AccountForm(AccountPage.CODE, emails[0], code=codes)
    if not codes and _SENDS_CODE.fullmatch(account_button("email", emails)):
        return AccountForm(AccountPage.EMAIL, emails[0])
    return None


def _with_password(
    page: Page,
    fields: list[Field],
    about: dict[int, dict[str, object]],
    passwords: list[ElementHandle],
) -> AccountForm | None:
    details = [p.evaluate(_ABOUT) for p in passwords]
    names = [normalise(f"{about['name']} {about['auto']}") for about in details]
    # Browsers call the password of a login "current-password". Beside a second one it is the old
    # one, and then somebody changes their password.
    olds = names if len(passwords) > 1 else [normalise(about["name"]) for about in details]
    if len(passwords) > 2 or any(_OLD_PASSWORD.search(name) for name in olds):
        return None
    emails = [f for f in fields if f.kind == "text" and _is_email(f, about)]
    form = AccountForm(
        AccountPage.LOG_IN,
        emails[0].element if emails else None,
        [f.element for f in emails[1:]],
        passwords,
        terms=_terms(fields),
        others=[f for f in fields if f not in emails],
    )
    if len(passwords) == 2 or _is_sign_up(page, form, names[0]):
        form.kind = AccountPage.SIGN_UP
        form.terms += _bare_terms(form.others, passwords[0])
    return form


def _is_sign_up(page: Page, form: AccountForm, password_name: str) -> bool:
    """With a single password, the button tells whether an account is made or used."""
    if _LOGS_IN.search(account_button("log_in", form.fields)):
        return False
    heading = normalise(" ".join(page.locator("h1, h2").all_inner_texts()[:3]))
    is_named = bool(_NEW_ACCOUNT.search(heading))
    if "current password" in password_name and not is_named:
        return False  # the button that was found may only lead to the sign-up
    if _NEW_ACCOUNT.search(account_button("sign_up", form.fields)):
        return True
    return "new password" in password_name or is_named


def _is_email(field: Field, about: dict[int, dict[str, object]]) -> bool:
    details = about[id(field)]
    if details["type"] == "email" or str(details["auto"]).startswith(("email", "username")):
        return True
    return bool(_EMAIL.search(normalise(field.question)))


def _is_phone(field: Field, about: dict[int, dict[str, object]]) -> bool:
    details = about[id(field)]
    is_phone = details["type"] == "tel" or str(details["auto"]).startswith("tel")
    return is_phone or bool(_PHONE.search(normalise(f"{field.question} {details['name']}")))


def _is_code(field: Field, about: dict[int, dict[str, object]]) -> bool:
    details = about[id(field)]
    if details["auto"] == "one-time-code":
        return True
    return bool(_CODE.search(normalise(f"{field.question} {details['name']}")))


def _unticked(fields: list[Field]) -> list[Field]:
    return [f for f in fields if f.kind == "checkbox" and not f.value]


def _terms(fields: list[Field]) -> list[ElementHandle]:
    """The boxes for the site's own terms, never those for adverts or messages."""
    found = []
    for box in _unticked(fields):
        text = normalise(box.question)
        if _TERMS.search(text) and not _ADVERTS.search(text):
            found.append(box.element)
    return found


def _bare_terms(fields: list[Field], password: ElementHandle) -> list[ElementHandle]:
    """A single "I agree", if the form around it tells that this is about the site's terms."""
    bare = [f.element for f in _unticked(fields) if _AGREES.fullmatch(normalise(f.question))]
    around = normalise(password.evaluate("el => el.form?.innerText || ''"))
    return bare if len(bare) == 1 and _TERMS.search(around) else []
