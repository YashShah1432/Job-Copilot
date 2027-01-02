"""Answering what a form still asks in the dashboard or on the phone."""

import sqlite3
import threading
from collections.abc import Callable
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import Page, expect

from job_copilot import browser_commands
from job_copilot.automation.assistant import Report, RunState, fill_open_form
from job_copilot.automation.open_fields import OpenFields, open_fields, unanswered
from job_copilot.browser_commands import show_report
from job_copilot.console import ANSWERED, ask_user, use_console
from job_copilot.core.answers import AnswerBook
from job_copilot.core.phone_messages import Kind, PhoneMessage
from job_copilot.ui import runs
from job_copilot.ui.runs import Runner
from tests.test_answers import CONTACT, PROFILE
from tests.test_dashboard import client, data_dir, runner, wait_for  # noqa: F401
from tests.test_phone_page import (  # noqa: F401
    FAR,
    Laptop,
    certificate,
    connect,
    laptop,
    open_phone,
)

URL = "https://jobs.example.com/apply/7"
CITIES = ["Pune", "Mumbai", "Nagpur"]
FORM = """<form onsubmit="window.sent = 1; return false">
<label>Notice period*<input id=notice required></label>
<label>Why us?<textarea id=why></textarea></label>
<label>Source*<select id=source required><option value="">Select</option>
  <option>LinkedIn</option><option>Naukri</option></select></label>
<fieldset><legend>Can you relocate?*</legend>
  <label><input type=radio name=move value=y required> Yes</label>
  <label><input type=radio name=move value=n required> No</label></fieldset>
<label for=city>City*</label><input id=city role=combobox aria-controls=cities required>
<div id=cities role=listbox></div>
<label><input type=checkbox id=terms required> I agree to the privacy policy</label>
<label>Certificate*<input type=file id=proof required></label>
<button>Submit application</button></form>
<script>
const city = document.getElementById('city'), list = document.getElementById('cities');
const all = ['Pune', 'Mumbai', 'Nagpur'];
function draw(names) {
  list.replaceChildren(...names.map(name => {
    const option = document.createElement('div');
    option.setAttribute('role', 'option'); option.textContent = name;
    option.onclick = () => { city.value = name; list.replaceChildren(); };
    return option;
  }));
}
city.onclick = () => draw(all);
city.oninput = () => {
  const found = all.filter(n => n.toLowerCase().startsWith(city.value.toLowerCase()));
  draw(found.length ? found : all);
};
city.onblur = () => setTimeout(() => { list.replaceChildren();
  if (!all.includes(city.value)) city.value = ''; }, 50);
</script>"""


def by_question(fields: OpenFields) -> dict[str, dict[str, Any]]:
    return {item["question"]: item | {"at": n} for n, item in enumerate(fields.shown())}


def test_every_kind_of_question_can_be_answered(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    fields = open_fields([(page, "")])
    assert fields
    asked = by_question(fields)
    terms = next(name for name in asked if "privacy" in name)
    relocate = next(name for name in asked if "relocate" in name)
    source, why, notice, city = (
        next(name for name in asked if name.startswith(start))
        for start in ("Source", "Why", "Notice", "City")
    )
    kinds = {name: item["kind"] for name, item in asked.items()}
    assert kinds[source] == kinds[relocate] == "choice"
    assert (kinds[why], kinds[notice], kinds[terms]) == ("long_text", "text", "checkbox")
    assert asked[relocate]["options"] == ["Yes", "No"]
    assert asked[notice]["required"] and not asked[why]["required"]
    proof = next(item for item in asked.values() if item["kind"] == "file")
    assert "laptop" in proof["note"]

    answers = {source: "Naukri", relocate: "No", why: "I like it.", notice: "15 days"}
    answers |= {city: "Mumbai", terms: "yes"}
    assert not fields.enter({asked[name]["at"]: text for name, text in answers.items()})
    assert page.locator("#notice").input_value() == "15 days"
    assert page.locator("#why").input_value() == "I like it."
    assert page.locator("#source").input_value() == "Naukri"
    assert page.locator("input[value=n]").is_checked()
    assert page.locator("#city").input_value() == "Mumbai"
    assert page.locator("#terms").is_checked()
    assert [item["kind"] for item in fields.shown()] == ["file"]  # only that is left
    assert page.evaluate("window.sent") is None


def test_an_entry_the_list_lacks_comes_back_with_those_it_has(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    fields = open_fields([(page, "")])
    assert fields
    fields.enter({by_question(fields)["City"]["at"]: "Gotham"})
    city = by_question(fields)["City"]
    assert city["note"] == "The form's list has no such entry."
    assert city["kind"] == "choice"
    assert city["options"] == CITIES
    fields.enter({city["at"]: "Nagpur"})
    assert page.locator("#city").input_value() == "Nagpur"
    assert "City" not in by_question(fields)


def test_a_step_goes_on_once_the_needed_answers_are_in(site: Callable[..., Page]) -> None:
    page = site({URL: "<label>A*<input id=a required></label><label>B<input id=b></label>"})
    fields = OpenFields(page, unanswered(page))
    assert not fields.enter({1: "two"})
    assert [item["question"] for item in fields.shown()] == ["A"]
    assert not fields.enter({0: "  ", 9: "x"})  # nothing for it
    assert fields.enter({0: "one"})
    assert page.locator("#a").input_value() == "one"


def test_a_field_that_was_drawn_anew_is_found_again(site: Callable[..., Page]) -> None:
    page = site({URL: "<div id=box><label>A*<input id=a required></label></div>"})
    fields = OpenFields(page, unanswered(page))
    page.evaluate("const b = document.getElementById('box'); b.innerHTML = b.innerHTML + ''")
    assert fields.enter({0: "one"})
    assert page.locator("#a").input_value() == "one"


def test_a_page_that_is_gone_breaks_nothing(site: Callable[..., Page]) -> None:
    page = site({URL: "<label>A*<input required></label>"})
    other = page.context.new_page()
    other.goto(URL)
    fields = open_fields([(page, "One"), (other, "Two")])
    assert fields
    assert [item["form"] for item in fields.shown()] == ["One", "Two"]
    other.close()
    assert not fields.enter({0: "x", 1: "y"})
    assert fields.shown() == []


class Answers(Runner):
    """Somebody who answers each form once, as the page would."""

    def __init__(self, *typed: dict[str, str]) -> None:
        super().__init__()
        self.todo = list(typed)
        self.shown: list[list[str]] = []

    def show_fields(self, fields: list[dict[str, Any]]) -> None:
        super().show_fields(fields)
        names = [item["question"] for item in fields]
        self.shown.append(names)
        if self._question and self.todo:
            answers = self.todo.pop(0)
            typed = {names.index(name): text for name, text in answers.items()}
            assert self.fill(self._question["id"], typed)

    def reply(self) -> str | None:
        """A question that asks for nothing in the form is only confirmed."""
        if self._question and not self._question["fields"]:
            return ""
        return super().reply()


def test_an_application_goes_on_by_itself_after_the_answers(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    second = "<h1>Step 2</h1><label>Team*<input id=team required></label><button>Submit</button>"
    first = f"""<h1>Step 1</h1><label>Shoe size*<input id=size required></label>
<button type=button onclick="document.body.innerHTML = '{second}'">Next</button>"""
    page = site({URL: first})
    book = AnswerBook(db, CONTACT, PROFILE)
    seen: list[RunState] = []

    def ask(tab: Page, report: Report) -> None:
        seen.append(report.state)
        show_report(tab, report)

    user = Answers({"Shoe size": "42"}, {"Team": "Data"})
    with use_console(user):
        fill_open_form(page.context, book, ask, company="Acme")
    assert seen == [
        RunState.PAUSED_UNKNOWN_FIELD,
        RunState.PAUSED_UNKNOWN_FIELD,
        RunState.PAUSED_REVIEW,
    ]
    assert user.shown == [["Shoe size"], ["Team"]]
    assert page.locator("#team").input_value() == "Data"
    saved = {row["question"]: row["answer"] for row in db.execute("SELECT * FROM qa_memory")}
    assert "42" in saved.values() and "Data" in saved.values()  # known the next time


class Form:
    """Takes the place of `OpenFields` where no browser is needed."""

    def __init__(self, *fields: dict[str, Any]) -> None:
        self.fields = list(fields)
        self.entered: list[dict[int, str]] = []
        self.may_go_on = threading.Event()
        self.may_go_on.set()

    def shown(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self.fields]

    def enter(self, answers: dict[int, str]) -> bool:
        self.may_go_on.wait(10)
        self.entered.append(answers)
        for number, text in answers.items():
            if text == "Gotham":
                self.fields[number] |= {"note": "No such entry.", "kind": "choice"}
                self.fields[number]["options"] = CITIES
            else:
                self.fields[number]["done"] = True
        self.fields = [item for item in self.fields if "done" not in item]
        return not self.fields


def question(text: str, kind: str = "text", *options: str, **more: Any) -> dict[str, Any]:
    plain = {"form": "", "number": False, "required": True, "note": ""}
    return plain | {"question": text, "kind": kind, "options": list(options)} | more


def asks(form: Form, given: list[str], kind: Kind = Kind.QUESTION) -> Callable[[], int]:
    def work() -> int:
        fields = cast(OpenFields, form)
        given.append(ask_user(None, "Some answers.", kind=kind, job="Acme", fields=fields))
        return 0

    return work


def test_answers_reach_the_form_through_the_server(client: TestClient) -> None:  # noqa: F811
    form, given = Form(question("Notice"), question("City")), list[str]()
    runner(client).start("next", asks(form, given))
    for _ in range(100):
        asked = wait_for(client, "WAITING")["question"]
        if asked["fields"]:
            break
    assert [item["question"] for item in asked["fields"]] == ["Notice", "City"]
    send = {"question": asked["id"], "answers": {"0": "15 days"}}
    wrongs: list[dict[str, Any]] = [{"question": 99}, {"answers": {"7": "x"}}, {"answers": {}}]
    for wrong in wrongs:
        assert client.post("/api/run/fields", json=send | wrong).status_code == 409
    form.may_go_on.clear()
    assert client.post("/api/run/fields", json=send).json()["question"]["is_entering"]
    assert client.post("/api/run/fields", json=send).status_code == 409  # one at a time
    form.may_go_on.set()
    for _ in range(200):
        asked = wait_for(client, "WAITING")["question"]
        if len(asked["fields"]) == 1 and not asked["is_entering"]:
            break
    assert client.post(
        "/api/run/fields", json={"question": asked["id"], "answers": {"0": "Pune"}}
    ).is_success
    wait_for(client, "IDLE")
    assert form.entered == [{0: "15 days"}, {0: "Pune"}]
    assert given == [ANSWERED]


def test_the_phone_answers_a_form(
    laptop: Laptop,  # noqa: F811
    open_phone: Callable[..., Page],  # noqa: F811
) -> None:
    page = open_phone(360, 740)
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    connect(laptop, page)
    page.goto(f"{FAR}/#today")
    form = Form(
        question("Notice period in days", number=True),
        question("Can you relocate?", "choice", "Yes", "No"),
        question("Source", "choice", *(f"Site {n}" for n in range(8))),
        question("Why us?", "long_text", required=False),
        question("City"),
        question("I agree to the privacy policy", "checkbox"),
    )
    given: list[str] = []
    laptop.app.state.runner.start("next", asks(form, given))
    enter = page.get_by_role("button", name="Put these into the form")
    enter.click()
    expect(page.locator("#toast")).to_contain_text("Answer at least one")
    page.get_by_label("Notice period in days").fill("15")
    page.get_by_text("No", exact=True).click()
    page.get_by_label("Source").select_option("Site 5")
    page.get_by_label("Why us?").fill("I like it.")
    page.get_by_label("City").fill("Gotham")
    page.get_by_label("I agree").check()
    wide = "document.body.scrollWidth - document.body.clientWidth"
    assert page.evaluate(wide) <= 0
    enter.click()
    expect(page.get_by_text("No such entry.")).to_be_visible()
    assert form.entered == [{0: "15", 1: "No", 2: "Site 5", 3: "I like it.", 4: "Gotham", 5: "yes"}]
    expect(page.get_by_label("Notice period in days")).to_have_count(0)
    page.get_by_text("Nagpur", exact=True).click()
    enter.click()
    expect(page.locator(".ask")).to_have_count(0)
    assert form.entered[1] == {0: "Nagpur"}
    assert given == [ANSWERED]
    assert problems == []


def test_the_phone_says_what_has_to_be_done_on_the_laptop(
    laptop: Laptop,  # noqa: F811
    open_phone: Callable[..., Page],  # noqa: F811
) -> None:
    page = open_phone()
    connect(laptop, page)
    page.goto(f"{FAR}/#today")
    given: list[str] = []
    laptop.app.state.runner.start("next", asks(Form(), given, Kind.APPLICATION))
    expect(page.get_by_text("It has to be checked and sent there.")).to_be_visible()
    expect(page.locator(".open-fields")).to_be_hidden()
    expect(page.locator(".ask")).to_contain_text("Acme")
    page.get_by_role("button", name="Done, continue").click()
    expect(page.locator(".ask")).to_have_count(0)


def test_the_notification_names_what_is_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runs, "UNANSWERED_SECONDS", 0)
    monkeypatch.setattr(runs, "seconds_unused", lambda: 3600.0)
    told: list[PhoneMessage] = []
    asking = Runner(told.append)
    asking.ask("Some answers are needed.", (), Kind.QUESTION, "Acme")
    asking.show_fields([question("Notice period"), question("Why us?", required=False)])
    asking.reply()
    assert told[0].text == "Still to answer: Notice period"


def test_only_forms_can_be_answered_away_from_the_browser(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Passwords and codes on a login page are never asked for on the phone."""
    page = site({URL: "<label>Password*<input type=password required></label>"})
    offered: list[object] = []

    def ask(*_: object, fields: object = None, **__: object) -> str:
        offered.append(fields)
        return ""

    monkeypatch.setattr(browser_commands, "ask_user", ask)
    for state in (RunState.PAUSED_LOGIN, RunState.PAUSED_BLOCKED, RunState.PAUSED_REVIEW):
        show_report(page, Report(state))
    assert offered == [None, None, None]
