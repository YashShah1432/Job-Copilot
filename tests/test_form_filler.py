import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Error, Page

from job_copilot.automation import assistant, form_filler
from job_copilot.automation.assistant import (
    Report,
    RunState,
    Typed,
    assist,
    fill_open_form,
    find_problem,
    open_page,
)
from job_copilot.automation.click_guard import choose_option
from job_copilot.automation.form_filler import fill_form, is_resume_upload
from job_copilot.automation.form_reader import read_form
from job_copilot.browser_commands import PRACTICE_FORM
from job_copilot.core.answers import AnswerBook, Known, Unknown
from tests.resume_data import RESUME
from tests.test_answers import CONTACT, PROFILE

URL = "https://jobs.example.com/apply"
FORM = PRACTICE_FORM.read_text(encoding="utf-8")


@pytest.fixture
def book(db: sqlite3.Connection) -> AnswerBook:
    return AnswerBook(db, CONTACT, PROFILE)


@pytest.fixture
def resume(tmp_path: Path) -> Path:
    path = tmp_path / "Resume_Acme.pdf"
    path.write_bytes(b"%PDF-1.4 test")
    return path


def test_ways_to_upload_are_not_taken_for_the_question(
    site: Callable[..., Page], book: AnswerBook, resume: Path
) -> None:
    def upload(name: str, label: str, other: str) -> str:
        return (
            f"<div role=group aria-labelledby=l-{name}><div id=l-{name}>{label}</div><div>"
            f"<button type=button>Attach</button><label for={name}>Attach</label>"
            f"<input id={name} type=file style='opacity:0'><button type=button>{other}</button>"
            "<button type=button>Enter manually</button></div><p>Accepted file types: pdf</p></div>"
        )

    # As on Greenhouse, where each button stands on its own line.
    form = "<style>button, label { display: block }</style>"
    form += upload("cover", "Cover Letter", "Google Drive") + upload("cv", "Resume/CV*", "Dropbox")
    page = site({URL: form})
    assert [field.question for field in read_form(page)] == ["Cover Letter", "Resume/CV"]
    fill_form(page, book, "Acme", resume)
    files = page.locator("input").evaluate_all("all => all.map(e => e.files.length)")
    assert files == [0, 1]


def test_searches_and_sign_ups_beside_an_advert_are_no_questions(
    site: Callable[..., Page],
) -> None:
    email = "<label>Email <input type=email></label>"
    html = f"""
        <form id='search-form-15' class='search-form expandable'><input placeholder=Keyword></form>
        <form role=search><input placeholder=City></form>
        <form class='data-form job-alerts' data-form-type='Job Alert'>{email}</form>
        <form id=newsletterSignup>{email}</form>
        <form id=application class='research-form'><label>Name <input></label></form>
        <form class=job-search-apply><label>Resume <input type=file></label></form>"""
    assert [field.question for field in read_form(site({URL: html}))] == ["Name", "Resume"]


def test_questions_are_read_from_every_layout(site: Callable[..., Page]) -> None:
    fields = {field.question: field for field in read_form(site({URL: FORM}))}
    assert list(fields) == [
        "Full name",
        "First Name",
        "Last Name",
        "Email",
        "Phone number",
        "LinkedIn Url",
        "GitHub URL",
        "Resume/CV",
        "Autofill from resume",
        "Location (City)",
        "Current location",
        "Notice Period (In days)",
        "Total Years of experience",
        "Are you open to relocating?",
        "Gender",
        "How did you hear about us?",
        "Will you require visa sponsorship?",
        "Why do you want to work here?",
        "I agree to the privacy policy",
    ]
    assert fields["Are you open to relocating?"].options == ["Yes", "No"]
    assert fields["How did you hear about us?"].options == ["LinkedIn", "Naukri"]
    assert fields["Location (City)"].kind == "combobox"
    assert fields["Resume/CV"].required
    assert fields["Notice Period (In days)"].required
    assert not fields["LinkedIn Url"].required


def test_known_answers_are_filled_and_the_rest_is_left(
    site: Callable[..., Page], book: AnswerBook, resume: Path
) -> None:
    page = site({URL: FORM})
    result = fill_form(page, book, company="Acme", resume=resume)

    def value(selector: str) -> str:
        return page.locator(selector).input_value()

    assert value("[name=name]") == "Asha Rao"
    assert value("#first") == "Asha"
    assert value("#email") == "asha@example.com"
    assert value("#linkedin") == "https://linkedin.com/in/example"
    assert value("#city") == "Pune, Maharashtra, India"
    assert value("[name=notice]") == "0"
    assert value("[name=years]") == "1"
    assert page.evaluate("document.getElementById('resume').files[0].name") == "Asha_Rao_Resume.pdf"

    # The site cleared this one again, so it must not be reported as filled.
    assert "Current location" in [f.question for f in result.left]
    assert "Current location" not in [f.question for f in result.filled]

    # Never overwritten, never guessed, never seen.
    assert value("#github") == "https://github.com/typed-by-user"
    assert page.evaluate("document.getElementById('autofill').files.length") == 0
    assert value("#visa") == value("#why") == value("#trap") == value("#mirror") == ""
    assert not page.locator("#terms").is_checked()
    assert page.locator("input[type=radio]:checked").count() == 0

    assert [f.question for f in result.left if f.required] == [
        "Are you open to relocating?",
        "How did you hear about us?",
        "Will you require visa sponsorship?",
        "I agree to the privacy policy",
    ]
    assert page.evaluate("window.submitted") == 0


def test_remembered_choices_are_selected(site: Callable[..., Page], book: AnswerBook) -> None:
    book.remember("Are you open to relocating?", "Yes")
    book.remember("How did you hear about us?", "naukri")
    page = site({URL: FORM})
    fill_form(page, book, company="", resume=None)
    assert page.locator("[name=relocate]:checked").input_value() == "Yes"
    assert page.locator("#source").input_value() == "Naukri"


def test_a_choice_shown_beside_its_text_box_is_read(site: Callable[..., Page]) -> None:
    # Greenhouse empties and hides the text box once something is picked.
    html = """<label id=l>Country*</label><div class=select__control>
      <div class=select__single-value>India +91</div>
      <input role=combobox aria-labelledby=l style="opacity: 0"></div>"""
    (field,) = read_form(site({URL: html}))
    assert (field.question, field.value, field.required) == ("Country", "India +91", True)


def test_a_city_is_told_apart_from_one_with_a_longer_name(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    page = site({URL: FORM.replace("Punta Arenas, Chile", "Pune Purwa, Uttar Pradesh, India")})
    fill_form(page, book, company="", resume=None)
    assert page.locator("#city").input_value() == "Pune, Maharashtra, India"


def test_an_unclear_list_choice_is_left_blank(site: Callable[..., Page], book: AnswerBook) -> None:
    html = FORM.replace("Punta Arenas, Chile", "Pune, Other State, India")
    page = site({URL: html})
    result = fill_form(page, book, company="", resume=None)
    assert page.locator("#city").input_value() == ""
    assert "Location (City)" in [f.question for f in result.left]


def test_details_are_not_typed_into_frames_from_other_sites(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    field = "<label>Email <input></label>"
    ats = "https://boards.greenhouse.io/embed/job_app"
    page = site(
        {
            URL: f"<iframe src='https://ads.example.net/'></iframe><iframe src='{ats}'></iframe>",
            "https://ads.example.net/": field,
            ats: field,
        }
    )
    fill_form(page, book, company="", resume=None)
    values = {f.url: f.locator("input").input_value() for f in page.frames if f != page.main_frame}
    assert values == {"https://ads.example.net/": "", ats: "asha@example.com"}


STEP = """
<div id=steps><label>Email <input id=email></label>
<button type=button
 onclick="document.getElementById('steps').innerHTML =
 '<label>Expected salary <input id=salary required></label>' +
 '<button type=button onclick=&quot;window.submitted=1&quot;>Submit application</button>'"
>Next</button></div>
"""


def test_it_moves_through_the_steps_asks_and_remembers(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    page = site({URL: STEP})
    seen: list[RunState] = []

    def user(page: Page, report: Report) -> None:
        seen.append(report.state)
        if report.state is RunState.PAUSED_UNKNOWN_FIELD:
            assert [f.question for f in report.left] == ["Expected salary"]
            page.locator("#salary").fill("6 LPA")

    assist(page.context, URL, book, user, company="Acme")
    assert seen == [RunState.PAUSED_UNKNOWN_FIELD, RunState.PAUSED_REVIEW]
    assert book.find("Expected salary") == ["6 LPA"]
    assert page.evaluate("window.submitted") is None


def test_it_stops_at_a_login_page_and_saves_the_login(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    page = site({URL: "<label>Email <input id=e></label><input type=password id=p>"})
    seen: list[RunState] = []
    saved: list[str] = []

    def user(page: Page, report: Report) -> None:
        seen.append(report.state)
        if report.state is RunState.PAUSED_LOGIN:
            assert page.locator("#e").input_value() == ""
            body = "<label>Name <input id=n></label>"
            page.context.route(URL, lambda r: r.fulfill(body=body, content_type="text/html"))

    assist(page.context, URL, book, user, on_login=lambda: saved.append("yes"))
    assert seen == [RunState.PAUSED_LOGIN, RunState.PAUSED_REVIEW]
    assert saved == ["yes"]
    assert page.context.pages[-1].locator("#n").input_value() == "Asha Rao"


WORKDAY = "https://acme.wd1.myworkdayjobs.com/Careers/job/AI-Engineer_R-7/apply/applyManually"
# As on Workday: the choices open in a list elsewhere on the page, and nothing is in a <form>.
WORKDAY_STEP = """
<label for=first>First Name<abbr>*</abbr></label><input id=first>
<label for=device>Phone Device Type<abbr>*</abbr></label>
<button id=device type=button aria-haspopup=listbox aria-label="Phone Device Type Select One">
Select One</button>
<label for=source>Shoe size<abbr>*</abbr></label>
<button id=source type=button aria-haspopup=listbox>Select One</button>
<div><h4>Resume/CV</h4><div><div>Drop file here</div><div>or</div>
<button type=button>Select file</button><input id=cv type=file hidden></div>
<div>Upload a file (5MB max)</div></div>
<button id=next>Save and Continue</button>
<script>
for (const button of document.querySelectorAll('[aria-haspopup]')) button.onclick = () => {
  const list = document.createElement('ul');
  list.role = 'listbox';
  for (const name of button.id === 'device' ? ['Home', 'Mobile', 'Mobile (work)'] : ['41', '42']) {
    const item = list.appendChild(document.createElement('li'));
    item.role = 'option';
    item.textContent = name;
    item.onclick = () => { button.textContent = name; list.remove(); };
  }
  document.onkeydown = e => { if (e.key === 'Escape') list.remove(); };
  document.body.append(list);
};
next.onclick = () => {
  document.body.innerHTML = '<button onclick="window.sent=1">Submit</button>';
};
</script>"""


def test_a_workday_step_is_filled_and_never_submitted(
    site: Callable[..., Page], book: AnswerBook, resume: Path
) -> None:
    book.remember("Phone Device Type", "Mobile", "", long_text=False)
    page = site({WORKDAY: WORKDAY_STEP})
    fields = {field.question: field for field in read_form(page)}
    assert list(fields) == ["First Name", "Phone Device Type", "Shoe size", "Resume/CV"]
    assert fields["Phone Device Type"].required
    assert fields["Phone Device Type"].value == ""

    result = fill_form(page, book, "Acme", resume)
    assert [f.question for f in result.left] == ["Shoe size"]
    assert page.locator("#device").inner_text() == "Mobile"
    assert page.locator("[role=listbox]").count() == 0
    assert page.locator("#cv").evaluate("e => e.files.length") == 1

    states: list[RunState] = []
    page.locator("#source").evaluate("e => { e.textContent = '42' }")
    fill_open_form(page.context, book, lambda _, report: states.append(report.state))
    assert page.locator("button").inner_text() == "Submit"
    assert states[-1] is RunState.PAUSED_REVIEW
    assert page.evaluate("window.sent") is None


# As on Keka: a hidden <select> behind a styled one, a second upload that is not shown, and a
# picture to read.
KEKA_FORM = """
<style>.hidden-select { position: absolute; width: 1px; height: 1px; overflow: hidden }</style>
<form onsubmit="window.sent = 1; return false">
<div><a>Upload resume</a> <span>*</span><p>10MB max file size</p><input id=cv type=file></div>
<div style="display:none"><a>Upload Resume/CV<input id=copy type=file></a></div>
<div><label for=phone>Mobile Phone <span>*</span></label>
  <div><div><select id=code class="hidden-select select2-hidden-accessible" aria-hidden=true
    onchange="shown.textContent = this.value"><option></option><option>+93</option>
    <option>+91</option></select><span class=select2><span id=shown>Select</span></span></div>
  <div><input id=number maxlength=13 required placeholder="Mobile Phone"></div></div></div>
<div><label for=join>Available To Join (in days)</label><input id=join></div>
<img alt=Captcha><div><input id=captcha placeholder=Captcha required></div>
<input type=submit value="Apply Now"></form>"""


def test_a_keka_form_leaves_the_captcha_to_the_user(
    site: Callable[..., Page], book: AnswerBook, resume: Path
) -> None:
    page = site({"https://acme.keka.com/careers/applyjob/42": KEKA_FORM})
    questions = [field.question for field in read_form(page)]
    assert questions == [
        "Upload resume",
        "Country code",
        "Mobile Phone",
        "Available To Join (in days)",
        "Captcha",
    ]
    assert not book.remember("Captcha", "x7Kp2", "", long_text=False)
    assert book.remember("Country code", "+91", "", long_text=False)

    result = fill_form(page, book, "Acme", resume)
    assert [f.question for f in result.left] == ["Captcha"]
    assert page.locator("#shown").inner_text() == "+91"
    assert page.locator("#cv").evaluate("e => e.files.length") == 1
    assert page.locator("#copy").evaluate("e => e.files.length") == 0
    assert page.evaluate("window.sent") is None


CODES = "<option>US (+1)</option><option>India (+91)</option><option>Fiji (+679)</option>"
# As on Rippling: a list that shows another country, and a number that loses its plus sign.
RIPPLING = """
<input role=combobox aria-label=Search aria-controls=codes value="+1 US"
  onfocus="codes.hidden = false">
<ul id=codes role=listbox hidden>
  <li role=option onclick="document.querySelector('[role=combobox]').value = '+1 US'">
    +1 US - United States</li>
  <li role=option onclick="document.querySelector('[role=combobox]').value = '+91 IN'">
    +91 IN - India</li></ul>
<label>Phone number
  <input id=phone oninput="this.value = this.value.replace(/\\D/g, '')"></label>"""


@pytest.mark.parametrize("phone", ["98765 43210", "+91 98765 43210"])
@pytest.mark.parametrize(
    ("form", "code", "number"),
    [
        (
            f"<select id=code>{CODES}</select><label>Mobile <input id=phone></label>",
            "India (+91)",
            "",
        ),
        (RIPPLING, "+91 IN", "9876543210"),
        ("<label>Phone <input id=phone type=tel value='+31'></label>", "", "+91 98765 43210"),
        (
            "<div class=iti><button class=iti__selected-country title='United States: +1'></button>"
            "<input id=phone placeholder=Phone></div>",
            "",
            "+91 98765 43210",
        ),
        (  # as on Teamtailor
            "<label>Phone <input id=phone oninput='if (this.value[0] != `+`)"
            " this.value = `+48` + this.value'></label>",
            "",
            "+91 98765 43210",
        ),
        ("<label>Phone <input id=phone></label>", "", ""),
    ],
)
def test_a_phone_number_gets_the_code_of_its_own_country(
    db: sqlite3.Connection,
    site: Callable[..., Page],
    phone: str,
    form: str,
    code: str,
    number: str,
) -> None:
    book = AnswerBook(db, CONTACT.model_copy(update={"phone": phone}), PROFILE)
    page = site({URL: form})
    result = fill_form(page, book, "Acme", None)
    assert result.left == []
    assert page.locator("#phone").input_value() == (number or phone)
    shown = "els => els.map(e => e.selectedOptions?.[0].text || e.value).join()"
    assert page.locator("#code, [role=combobox]").evaluate_all(shown) == code


def test_a_phone_number_that_is_there_keeps_its_code(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    typed = "<label>Phone <input value='415 555 0100'></label>"
    page = site({URL: f"<select id=code>{CODES}</select>{typed}"})
    fill_form(page, book, "Acme", None)
    assert page.locator("#code").input_value() == "US (+1)"


@pytest.mark.parametrize(
    "page",
    [
        "<body class=ph-chatbot-parent-body><input aria-label=Name>%s",
        "<html class=chatbot-on><input aria-label=Name>%s",
        "<div class=with-chatbot><h1>Analyst</h1><input aria-label=Name>%s</div>",
    ],
)
def test_a_chat_window_is_no_form(site: Callable[..., Page], page: str) -> None:
    chat = "<aside id=PhenomChatbotMain><div role=dialog><input aria-label=Chatbot></div></aside>"
    assert [field.question for field in read_form(site({URL: page % chat}))] == ["Name"]


def test_what_was_chosen_beside_a_workday_field_counts(site: Callable[..., Page]) -> None:
    page = site(
        {
            URL: """<label for=code>Country Phone Code</label>
            <div data-automation-id=multiSelectContainer><input id=code>
            <ul><li data-automation-id=selectedItem>India (+91)</li></ul></div>"""
        }
    )
    assert [(f.question, f.value) for f in read_form(page)] == [
        ("Country Phone Code", "India (+91)")
    ]


def test_an_application_that_is_still_hidden_is_no_form(site: Callable[..., Page]) -> None:
    upload = "<form><label>Resume <input type=file style='display:none'></label></form>"
    page = site({URL: f"<button>Apply</button><div style='display:none'>{upload}</div>"})
    assert read_form(page) == []
    page.set_content(upload)
    assert [field.kind for field in read_form(page)] == ["file"]


def test_an_answer_that_does_not_fit_is_left_to_the_user(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    page = site({URL: "<label>Email <input maxlength=5></label>"})
    result = fill_form(page, book, "", None)
    assert [f.question for f in result.left] == ["Email"]
    assert page.locator("input").input_value() == ""


def test_list_buttons_on_other_sites_are_not_questions(site: Callable[..., Page]) -> None:
    page = site({URL: "<button type=button aria-haspopup=listbox>English</button>"})
    assert read_form(page) == []


def test_a_check_that_ends_by_itself_is_only_waited_for(site: Callable[..., Page]) -> None:
    done = "setTimeout(() => { document.title = 'Jobs' }, 300)"
    page = site({URL: f"<title>Just a moment...</title><script>{done}</script>"})
    assert open_page(page.context, URL) is None


def test_it_stops_when_the_site_blocks_it(
    site: Callable[..., Page], book: AnswerBook, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assistant, "CHECK_WAIT_SECONDS", 0)
    page = site({URL: "<title>Just a moment...</title><label>Email <input id=e></label>"})
    seen: list[RunState] = []
    assist(page.context, URL, book, lambda _, report: seen.append(report.state))
    # Still blocked after the user looked at it: give up instead of trying again.
    assert seen == [RunState.PAUSED_BLOCKED]
    assert page.locator("#e").input_value() == ""


def test_a_slider_check_is_left_to_the_user(site: Callable[..., Page]) -> None:
    check = "https://geo.captcha-delivery.com/captcha/"
    frame = f"<iframe src='{check}'></iframe>"
    page = site({check: "<p>Slide right to secure your access</p>", URL: frame})
    assert open_page(page.context, URL) is RunState.PAUSED_BLOCKED
    page.set_content("<style>iframe { display: none }</style>" + frame)
    assert find_problem(page) is None


@pytest.mark.parametrize("url", ["http://jobs.example.com/apply", "file:///C:/x.html", "apply"])
def test_details_are_only_sent_over_a_secure_connection(
    site: Callable[..., Page], book: AnswerBook, url: str
) -> None:
    page = site({URL: "<p>Hi</p>"})
    with pytest.raises(ValueError, match="https"):
        assist(page.context, url, book, lambda *_: None)


COMPONENTS = """
<h1>AI Engineer</h1>
<x-field label="First name"></x-field>
<div><p>Last name *</p><x-bare></x-bare></div>
<div><p>Your details</p><x-bare id=a></x-bare><x-bare id=b></x-bare></div>
<x-labelled></x-labelled>
<div aria-hidden=true><x-field label="Email"></x-field></div>
<x-outer></x-outer>
<script>
const define = (name, html) => customElements.define(name, class extends HTMLElement {
  constructor() { super(); this.attachShadow({mode: 'open'}).innerHTML = html; }
});
define('x-field', '<div><input></div>');
define('x-bare', '<input>');
define('x-labelled', '<label for=i>Email</label><input id=i>');
define('x-outer', '<section><p>Mobile number</p><x-bare></x-bare></section>');
</script>
"""


def test_fields_built_as_components_are_read_and_filled(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    link = "https://jobs.example.com/"
    page = site({link: COMPONENTS})
    questions = [field.question for field in read_form(page)]
    # Two fields share "Your details", so it is the question of neither.
    assert questions == ["First name", "Last name", "", "", "Email", "Mobile number"]
    result = fill_form(page, book, "Acme", None)
    assert [field.question for field in result.filled] == [
        "First name",
        "Last name",
        "Email",
        "Mobile number",
    ]
    assert page.locator("x-labelled input").input_value() == CONTACT.email


ADVERT = "https://careers.acme.example.com/jobs/7"
STEPS = {
    ADVERT: f"<input placeholder='Search'><h1>AI Engineer</h1><a href='{ADVERT}/apply'>Apply</a>",
    f"{ADVERT}/apply": f"""<form action='{ADVERT}/details'><label>Email* <input required></label>
      <button>Next</button></form>""",
    f"{ADVERT}/details?": """<form><label>First name <input id=first></label>
      <label>Phone <input></label><button>Submit application</button></form>""",
}


def test_it_goes_from_an_advert_to_the_last_step(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    page = site(STEPS)
    seen: list[RunState] = []

    def user(page: Page, report: Report) -> None:
        seen.append(report.state)
        if report.state is RunState.PAUSED_NEXT_STEP:
            assert not report.is_done()
            page.get_by_text("Next").click()  # this button sends something, so it is the user's
            page.wait_for_url("**/details?")
            assert report.is_done()

    assert fill_open_form(page.context, book, user) is RunState.PAUSED_REVIEW
    assert seen == [RunState.PAUSED_NEXT_STEP, RunState.PAUSED_REVIEW]
    assert page.locator("#first").input_value() == "Asha"


# Like Accenture: a card lies over the first step, and its button says the same as the page's.
CARD = """<div id=card role=dialog style="position:fixed;inset:20%">Complete Your Application !
  Please review and update your profile details.
  <button type=button onclick="card.remove(); passed++">Continue</button></div>"""
CARD_STEPS = f"""<main><h1>1. My Information</h1><label>First name* <input required></label>
<button type=button id=next>Continue</button></main><script>
window.passed = 0;
const show = () => document.body.insertAdjacentHTML('beforeend', `{CARD}`);
document.getElementById('next').onclick = () => {{
  document.querySelector('main').innerHTML = `<h1>2. Review</h1><label>Email* <input required>
    </label><button type=button>Submit</button>`; }};
SHOW;
</script>"""


@pytest.mark.parametrize(
    "when",
    [
        "show()",
        # only once the step was filled in
        "document.querySelector('input').addEventListener('input', show, {once: true})",
    ],
)
def test_a_card_over_a_step_needs_nobody(
    site: Callable[..., Page], book: AnswerBook, when: str
) -> None:
    page = site({URL: CARD_STEPS.replace("SHOW", when)})
    seen: list[RunState] = []
    fill_open_form(page.context, book, lambda _, report: seen.append(report.state))
    assert seen == [RunState.PAUSED_REVIEW]
    assert page.evaluate("window.passed") == 1
    assert page.locator("h1").inner_text() == "2. Review"


def test_a_page_that_still_loads_is_no_reason_to_ask(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    """Like Accenture's, with a turning circle over a page that has no fields yet."""
    circle = (
        "<div id=busy style='position:fixed;inset:0'><i></i></div><main><h1>Profile</h1></main>"
    )
    form = "<label>First name* <input required></label><button type=button>Submit</button>"
    page = site(
        {
            URL: f"""{circle}<script>setTimeout(() => {{
        busy.remove(); document.querySelector('main').innerHTML = `{form}`; }}, 2500)</script>"""
        }
    )
    seen: list[RunState] = []
    fill_open_form(page.context, book, lambda _, report: seen.append(report.state))
    assert seen == [RunState.PAUSED_REVIEW]
    assert page.locator("input").input_value()


def test_the_step_before_stays_while_the_next_one_loads(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    """Accenture covers the page with a turning circle while it saves a step."""
    html = """<main><label>First name* <input required></label>
      <button type=button id=next>Continue</button></main><script>
      document.getElementById('next').onclick = () => {
        document.body.insertAdjacentHTML('beforeend',
          '<div id=busy style="position:fixed;inset:0"><i></i></div>');
        setTimeout(() => { busy.remove(); document.querySelector('main').innerHTML =
          `<h1>Review</h1><label>Email* <input required></label>
           <button type=button>Submit</button>`; }, 2500); };</script>"""
    page = site({URL: html})
    seen: list[RunState] = []
    fill_open_form(page.context, book, lambda _, report: seen.append(report.state))
    assert seen == [RunState.PAUSED_REVIEW]
    assert page.locator("h1").inner_text() == "Review"


def test_fields_that_come_just_after_the_filling_are_filled(
    site: Callable[..., Page], book: AnswerBook, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = site({URL: "<main></main>"})
    form = "<label>First name* <input required></label><button type=button>Submit</button>"
    fill = fill_form
    calls: list[int] = []

    def fill_and_show(*args: Any, **options: Any) -> Any:
        result = fill(*args, **options)
        calls.append(len(result.filled))
        if len(calls) == 1:
            page.evaluate("html => { document.querySelector('main').innerHTML = html; }", form)
        return result

    monkeypatch.setattr(assistant, "fill_form", fill_and_show)
    seen: list[RunState] = []
    fill_open_form(page.context, book, lambda _, report: seen.append(report.state))
    assert (seen, calls) == ([RunState.PAUSED_REVIEW], [0, 1])


def test_a_list_drawn_anew_before_the_click_is_read_again(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    form = """<label>City <input role=combobox aria-controls=all></label>
      <div id=all role=listbox></div><script>
      const draw = () => { all.innerHTML = '<div role=option>Pune</div>';
        all.firstChild.onclick = () => { document.querySelector('input').value = 'Pune!'; }; };
      draw(); </script>"""
    page = site({URL: form})
    [field] = read_form(page)
    choose = choose_option
    tries: list[Any] = []

    def choose_late(option: Any) -> None:
        tries.append(option)
        if len(tries) == 1:
            page.evaluate("draw()")
        choose(option)

    monkeypatch.setattr(form_filler, "choose_option", choose_late)
    assert form_filler._pick_from_list(field, "Pune")
    assert len(tries) == 2
    assert page.locator("input").input_value() == "Pune!"


def test_a_declaration_between_two_steps_needs_nobody(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    card = CARD.replace(
        "Please review and update your profile details.",
        "By clicking Continue, you agree that the information is complete, accurate and to the"
        " best of your knowledge.",
    ).replace("passed++", "setTimeout(go, 1500)")
    html = CARD_STEPS.replace(CARD, card).replace("SHOW", "")
    html = html.replace(
        "getElementById('next').onclick =", "getElementById('next').onclick = show;"
    )
    html = html.replace("show; () =>", "show; const go = () =>")
    html = html.replace("<label>First", "<label>Middle name <input id=middle></label><label>First")
    page = site(
        {
            URL: html.replace(
                "document.querySelector('main').innerHTML",
                "window.middle = document.getElementById('middle').value;"
                "document.querySelector('main').innerHTML",
            )
        }
    )
    seen: list[RunState] = []
    fill_open_form(page.context, book, lambda _, report: seen.append(report.state))
    assert seen == [RunState.PAUSED_REVIEW]
    assert page.locator("h1").inner_text() == "2. Review"
    assert page.evaluate("window.middle") == ""  # the card was no sign that it was wanted


def test_an_unfinished_step_is_the_last_one(site: Callable[..., Page], book: AnswerBook) -> None:
    page = site(STEPS)
    seen: list[RunState] = []
    fill_open_form(page.context, book, lambda _, report: seen.append(report.state))
    assert seen == [RunState.PAUSED_NEXT_STEP, RunState.PAUSED_REVIEW]
    assert page.url == f"{ADVERT}/apply"


def test_what_the_user_types_before_moving_on_is_remembered(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    ask = "<form><label>Shoe size* <input id=size required></label><button>Next</button></form>"
    page = site({URL: ask, f"{URL}?": "<label>Hat size <input></label>"})

    def user(page: Page, report: Report) -> None:
        if report.state is RunState.PAUSED_UNKNOWN_FIELD and page.locator("#size").count():
            page.locator("#size").fill("42")
            assert not report.is_done()
            page.get_by_text("Next").click()
            page.wait_for_url("**?")
            assert report.is_done()

    fill_open_form(page.context, book, user)
    assert book.find("Shoe size") == ["42"]


def test_a_finished_login_is_noticed(site: Callable[..., Page], book: AnswerBook) -> None:
    login = (
        "<input type=password><button type=button onclick='document.body.innerHTML = window.form'>"
    )
    page = site(
        {URL: f"<script>window.form = '<label>Email <input id=mail></label>'</script>{login}"}
    )

    def user(page: Page, report: Report) -> None:
        if report.state is RunState.PAUSED_LOGIN:
            assert not report.is_done()
            page.locator("button").click()
            assert report.is_done()

    assert fill_open_form(page.context, book, user) is RunState.PAUSED_REVIEW
    assert page.locator("#mail").input_value() == "asha@example.com"


def test_a_login_beside_the_upload_is_optional(site: Callable[..., Page]) -> None:
    login = "<form><input type=password></form>"
    assert find_problem(site({URL: login})) is RunState.PAUSED_LOGIN
    assert (
        find_problem(site({f"{URL}/2": f"{login}<label>Resume <input type=file></label>"})) is None
    )


def test_a_page_that_goes_on_by_itself_is_waited_for(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    page = site({URL: "<input type=password>"})
    tries = iter(
        [
            Error("Execution context was destroyed, most likely because of a navigation"),
            Error("Protocol error (DOM.describeNode): Cannot find context with specified id"),
        ]
    )

    def look(_: Page) -> RunState | None:
        if error := next(tries, None):
            raise error
        return RunState.PAUSED_LOGIN

    monkeypatch.setattr(assistant, "_find_problem", look)
    assert find_problem(page) is RunState.PAUSED_LOGIN
    tries = iter([Error("The browser was closed")])
    with pytest.raises(Error):
        find_problem(page)


@pytest.mark.parametrize(
    ("label", "name", "is_resume"),
    [
        ("From Device", "resumeFile", True),
        ("Choose a document", "candidate_cv", True),
        ("Photo", "resume_photo", False),
        ("Cover letter", "resume2", False),
        ("From Device", "cvsImport", False),
        ("From Device", "attachment", False),
    ],
)
def test_the_name_of_an_upload_can_tell_what_it_is_for(
    site: Callable[..., Page], label: str, name: str, is_resume: bool
) -> None:
    [field] = read_form(site({URL: f"<label>{label} <input type=file name={name}></label>"}))
    assert is_resume_upload(field) is is_resume


EASY_APPLY = """<main><button type=button>Next</button></main>
<div role=dialog><div id=step></div><button type=button id=go></button></div>
<script>
  const steps = [
    '<label>Phone* <input required></label>',
    '<h3>Resume</h3><p>Old.pdf</p><button type=button onclick="pick()">Upload resume</button>',
    '<label>Expected salary* <input required></label>',
    '<h3>Review your application</h3>',
  ];
  let at = 0;
  const show = () => {
    step.innerHTML = steps[at];
    go.innerText = at < 3 ? 'Next' : 'Submit application';
  };
  const pick = () => {
    const file = document.createElement('input');
    file.type = 'file';
    file.onchange = () => setTimeout(() => {
      window.uploaded = file.files[0].name;
      step.insertAdjacentHTML('beforeend', `<p>${window.uploaded}</p>`);
    }, 300);
    file.click();
  };
  go.onclick = () => {
    if (at === 1) window.sentWith = window.uploaded;
    if (at < 3) { at++; show(); } else window.submitted = true;
  };
  show();
</script>"""


def test_easy_apply_gets_the_resume_and_goes_on_where_nothing_is_asked(
    site: Callable[..., Page], book: AnswerBook, resume: Path
) -> None:
    link = "https://www.linkedin.com/jobs/view/1/"
    page = site({link: EASY_APPLY})
    seen: list[tuple[RunState, list[str]]] = []

    def user(page: Page, report: Report) -> None:
        seen.append((report.state, [f.question for f in report.left]))
        if report.state is RunState.PAUSED_UNKNOWN_FIELD:
            page.locator("#step input").fill("6 LPA")

    fill_open_form(page.context, book, user, resume=resume)
    assert seen == [
        (RunState.PAUSED_UNKNOWN_FIELD, ["Expected salary"]),
        (RunState.PAUSED_REVIEW, []),
    ]
    assert page.evaluate("window.sentWith") == "_".join([*CONTACT.name.split(), "Resume.pdf"])
    assert page.locator("#go").inner_text() == "Submit application"
    assert page.evaluate("window.submitted") is None


def test_choices_drawn_by_an_empty_label_are_read_and_picked(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    question = "Are you comfortable commuting to this job's location?"
    choices = "".join(
        f"""<div><div><input type=radio name=r id=r{answer} aria-label="{question}"
          style='position:absolute;width:0;height:0;margin:0;opacity:0'>
          <label for=r{answer} style='display:block;width:24px;height:20px'></label></div>
          <p>{answer}</p></div>"""
        for answer in ("Yes", "No")
    )
    page = site({URL: f"<div><p>{question}*</p><fieldset>{choices}</fieldset></div>"})
    [field] = read_form(page)
    assert (field.question, field.kind, field.options) == (question, "radio", ["Yes", "No"])
    assert field.required and not field.value
    book.remember(question, "No", company="Acme")
    fill_form(page, book, "Acme", None)
    assert page.locator("#rNo").is_checked()
    assert read_form(page)[0].value == "No"


def test_a_resume_that_does_not_appear_is_mentioned(
    site: Callable[..., Page], book: AnswerBook, resume: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assistant, "UPLOAD_WAIT_MS", 300)
    lost = EASY_APPLY.replace("insertAdjacentHTML('beforeend', `<p>${window.uploaded}</p>`)", "id")
    page = site({"https://www.linkedin.com/jobs/view/1/": lost})
    notes: list[str] = []
    fill_open_form(page.context, book, lambda _, report: notes.append(report.note), resume=resume)
    assert "did not show the new resume" in notes[0]
    assert not any(notes[1:])


def test_a_button_that_appears_after_the_upload_is_noticed(
    site: Callable[..., Page], book: AnswerBook, resume: Path
) -> None:
    show = "setTimeout(() => go.hidden = false, 200)"
    page = site(
        {
            URL: f"""<form><label>Resume* <input type=file onchange="{show}"></label>
              <button id=go hidden>Continue</button></form>"""
        }
    )
    seen: list[RunState] = []
    fill_open_form(page.context, book, lambda _, report: seen.append(report.state), resume=resume)
    assert seen[0] is RunState.PAUSED_NEXT_STEP  # it sends the page, so it is the user's


@pytest.mark.parametrize(
    ("saved", "options", "picked"),
    [
        ("Male", ("Man", "Woman", "I prefer not to say"), "Man"),
        ("Female", ("Male", "Female"), "Female"),
        ("Prefer not to say", ("Yes", "No", "I do not want to answer"), "I do not want to answer"),
        ("No", ("Yes, I have one", "No, I do not have one"), "No, I do not have one"),
        ("No, I am not", ("Yes", "No"), "No"),
        ("Maharashtra", ("Kerala", "Mahārāshtra"), "Mahārāshtra"),
        ("Mahārāshtra", ("Kerala", "Maharashtra"), "Maharashtra"),
        ("Yes", ("Yes, now", "Yes, later", "No"), None),  # two could be meant
        ("Yes, now", ("Yes, later", "No"), None),
        ("Maybe", ("Yes", "No"), None),
    ],
)
def test_a_choice_is_found_in_other_words(
    site: Callable[..., Page],
    book: AnswerBook,
    saved: str,
    options: tuple[str, ...],
    picked: str | None,
) -> None:
    book.remember("Personal question on gender?", saved)
    choices = "".join(f"<option>{option}</option>" for option in ("", *options))
    form = f"<label>Personal question on gender? <select>{choices}</select></label>"
    page = site({URL: form})
    result = fill_form(page, book, "Acme", None)
    assert page.locator("select").input_value() == (picked or "")
    # Personal answers are checked by the user each time, and not repeated in messages.
    shown = [field.to_check for field in result.filled]
    assert shown == (["Personal question on gender?"] if picked else [])


def test_what_was_worked_out_is_shown_to_the_user(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    asked: list[Unknown] = []

    def work_out(questions: list[Unknown], known: list[Known]) -> dict[str, str]:
        asked.extend(questions)
        return {"Office in Pune?": "Yes, any day"}

    book = AnswerBook(db, CONTACT, PROFILE, work_out=work_out)
    options = "<option></option><option>Yes, any day</option><option>No</option>"
    form = f"""<label>Office in Pune? <select>{options}</select></label>
        <label>Full name <input></label><label>Hobby <input></label>
        <label>About you <textarea></textarea></label>"""
    result = fill_form(site({URL: form}), book, "Acme", None)
    assert asked == [Unknown("Office in Pune?", ("Yes, any day", "No")), Unknown("Hobby")]
    assert [(f.question, f.to_check) for f in result.filled] == [
        ("Office in Pune?", "Office in Pune?: Yes, any day"),
        ("Full name", ""),
    ]


def test_corrections_are_learned(site: Callable[..., Page], book: AnswerBook) -> None:
    form = """<label>Full name <input id=name></label><label>City <input id=city></label>
        <label>Notice period <input id=notice></label><label>Hobby <input id=hobby></label>
        <label>Phone <input id=phone></label><label>Company <input id=company value=Acme></label>
        <label>PAN <input id=pan></label>"""
    page = site({URL: form})
    fill_form(page, book, "Acme", None)
    typed = Typed(page, read_form(page))
    page.locator("#notice").fill("15")
    typed.look()
    page.locator("#notice").fill("30")
    page.locator("#name").fill("Wrong")
    typed.look()
    page.locator("#name").fill("Asha Rao")  # taken back
    page.locator("#hobby").fill("Chess")
    page.locator("#city").fill("Pune, Maharashtra")  # as a site may complete it
    page.locator("#phone").fill("555-0100")
    page.locator("#pan").fill("ABCDE1234F")
    typed.look()
    typed.remember(book, "Acme")
    rows = db_rows(book)
    assert rows == {"Notice period": "30", "Hobby": "Chess"}


def db_rows(book: AnswerBook) -> dict[str, str]:
    return dict(book._conn.execute("SELECT question, answer FROM qa_memory").fetchall())


def _yes_no(question: str, name: str) -> str:
    """As on Ashby: two buttons, a box nobody sees, and a star that only the style draws."""
    button = (
        '<button type=button aria-pressed=false onclick="[...this.parentElement.children]'
        ".forEach(b => b.setAttribute('aria-pressed', b === this))\">"
    )
    return (
        "<style>.required::after { content: '*' } .none { width: 0; height: 0; opacity: 0 }</style>"
        f"<div><label class=required for={name}>{question}</label><div role=group>{button}Yes"
        f"</button>{button}No</button><input type=checkbox class=none name={name}></div></div>"
    )


def test_yes_and_no_buttons_are_read_pressed_and_learned(
    site: Callable[..., Page], book: AnswerBook
) -> None:
    book.remember("Are you willing to relocate?", "No")
    form = _yes_no("Are you willing to relocate?", "one") + _yes_no("Can you work nights?", "two")
    toolbar = (
        "<p>Text</p><div role=group><button type=button aria-pressed=false>Bold</button></div>"
    )
    page = site({URL: f"{form}{toolbar}<button type=submit>Submit Application</button>"})
    first, second = read_form(page)
    assert (first.question, first.kind, first.options) == (
        "Are you willing to relocate?",
        "buttons",
        ["Yes", "No"],
    )
    assert first.required
    typed = Typed(page, [first, second])
    result = fill_form(page, book, "Acme", None)
    assert [f.question for f in result.filled] == ["Are you willing to relocate?"]
    pressed = "all => all.map(b => b.getAttribute('aria-pressed'))"
    buttons = page.locator("[role=group] > button")
    assert buttons.evaluate_all(pressed) == ["false", "true", "false", "false", "false"]
    fill_form(page, book, "Acme", None)  # pressing it again could take the answer back
    assert buttons.evaluate_all(pressed)[1] == "true"
    page.get_by_role("button", name="Yes").nth(1).click()
    typed.look()
    typed.remember(book, "Acme")
    assert book.find("Can you work nights?") == ["Yes"]


def test_a_place_is_picked_from_the_list_below(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    form = """<label>Current location <div><input class=location-input id=location-input>
      <input type=hidden id=picked><div><div class=dropdown-results></div></div></div></label>
      <script>
        const [box, picked] = document.querySelectorAll('input');
        const list = document.querySelector('.dropdown-results');
        box.addEventListener('input', () => setTimeout(() => {
          list.innerHTML = box.value ? ['Pune, Maharashtra, IND', 'Pune, Phungyar, Manipur, IND',
            'Puna, Una, IND'].map(t => `<div class=dropdown-location>${t}</div>`).join('') : '';
          for (const e of list.children) e.onclick = () => {
            box.value = picked.value = e.innerText; list.innerHTML = ''; };
        }, 300));
        box.addEventListener('blur', () => { if (!picked.value) box.value = ''; });
      </script>"""
    page = site({URL: form})
    [field] = read_form(page)
    assert field.kind == "combobox"
    resume = RESUME.model_copy(deep=True)
    resume.experience[0].location = "Pune, Maharashtra"
    result = fill_form(page, AnswerBook(db, CONTACT, PROFILE, resume=resume), "Acme", None)
    assert [f.question for f in result.filled] == ["Current location"]
    assert page.locator("#picked").input_value() == "Pune, Maharashtra, IND"


@pytest.mark.parametrize(
    ("options", "picked"),
    [
        (["1-3", "3-5", "5+"], "1-3"),
        (["Less than 1 year", "1 to 2 years", "3 or more years"], "1 to 2 years"),
        (["0-1", "1-2", "2+"], None),  # it could be either
        (["1 year or less", "2 to 4 years"], "1 year or less"),
        (["1 year or less", "2 years or less"], None),
        (["Fresher", "Experienced"], None),
    ],
)
def test_a_number_is_found_in_a_range(
    site: Callable[..., Page], book: AnswerBook, options: list[str], picked: str | None
) -> None:
    choices = "".join(f"<option>{o}</option>" for o in ["", *options])
    label = "Total years of experience"
    page = site(
        {URL: f"<label>{label} <select><option value=''></option>{choices}</select></label>"}
    )
    result = fill_form(page, book, "Acme", None)
    assert bool(result.filled) is bool(picked)
    assert page.locator("select").input_value() == (picked or "")


def test_it_waits_until_the_site_has_read_the_resume(
    site: Callable[..., Page], book: AnswerBook, resume: Path
) -> None:
    page = site(
        {
            URL: """<label>Resume/CV <input type=file onchange="go()"></label><p id=note></p>
      <label>Full name <input id=name></label><script>function go() {
        note.innerText = 'Analyzing resume...';
        const box = document.getElementById('name');
        setTimeout(() => { note.innerText = 'Success'; box.value = ''; }, 3500); }</script>"""
        }
    )
    fill_form(page, book, "Acme", resume)
    assert page.locator("#name").input_value() == "Asha Rao"


def test_a_short_question_with_a_large_box_is_worked_out(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    asked: list[str] = []

    def work_out(questions: list[Unknown], known: list[Known]) -> dict[str, str]:
        asked.extend(q.question for q in questions)
        return {"Are you open to relocating to Pune?": "Yes"}

    book = AnswerBook(db, CONTACT, PROFILE, work_out=work_out)
    form = "<label>{} <textarea></textarea></label>"
    page = site({URL: form.format("Are you open to relocating to Pune?") + form.format("Why us?")})
    result = fill_form(page, book, "Acme", None)
    assert asked == ["Are you open to relocating to Pune?"]
    assert [f.to_check for f in result.filled] == ["Are you open to relocating to Pune?: Yes"]
