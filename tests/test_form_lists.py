"""The parts of a form that take a list: the user's jobs and skills."""

import sqlite3
from collections.abc import Callable

import pytest
from playwright.sync_api import Page

from job_copilot.automation.assistant import Typed
from job_copilot.automation.click_guard import (
    UnsafeClickError,
    add_job,
    close_calendar,
    leave_list,
    open_calendar,
    press_in_calendar,
    remove_entry,
    set_works_there,
)
from job_copilot.automation.form_filler import add_missing_jobs, fill_form
from job_copilot.automation.form_reader import read_form
from job_copilot.automation.skill_fields import fill_skills, is_skills_field
from job_copilot.core.answers import AnswerBook, is_unhelpful
from job_copilot.core.history import Month, is_same_company, work_history
from job_copilot.core.requirements import AnyOfSkills
from job_copilot.core.resume import Experience, SkillGroup
from job_copilot.core.skills import SkillChoice, skills_to_enter
from tests.resume_data import RESUME
from tests.test_answers import CONTACT, PROFILE

URL = "https://jobs.example.com/apply"


def _job(company: str, role: str, dates: str, location: str = "Pune") -> Experience:
    return Experience(
        company=company, role=role, dates=dates, location=location, bullets=["Did it."]
    )


JOBS = [
    _job(
        "Acme Technologies India Pvt. Ltd.",
        "Engineer \u2013 Internship",
        "Jan 2026 \u2013 Jun 2026",
    ),
    _job("Initech Academy", "AI Intern \u2013 Virtual", "Dec 2025 \u2013 Feb 2026", "Virtual"),
    _job("Globex India Pvt. Ltd.", "Software Intern", "Oct 2026 \u2013 Present"),
]
WORKER = RESUME.model_copy(update={"experience": JOBS})


def test_newest_job_comes_first() -> None:
    jobs = work_history(WORKER)
    assert [job.company.split()[0] for job in jobs] == ["Globex", "Acme", "Initech"]
    assert jobs[0].is_current and jobs[0].start == Month(2026, 10)
    assert jobs[1].title == "Engineer - Internship" and jobs[1].end == Month(2026, 6)
    assert jobs[2].title == "AI Intern - Virtual"  # the title says what it was


@pytest.mark.parametrize("dates", ["2026", "Summer 2026", "Jan 2026", "2025 - 2026", ""])
def test_jobs_without_clear_months_are_left_out(dates: str) -> None:
    resume = RESUME.model_copy(update={"experience": [_job("Acme", "Intern", dates)]})
    assert work_history(resume) == []


def test_companies_are_the_same_under_their_full_name() -> None:
    assert is_same_company("Acme India Pvt. Ltd.", "Acme India (OPC) Private Limited")
    assert is_same_company("Globex", "Globex India Pvt. Ltd.")
    assert not is_same_company("Acme", "Acmeware")
    assert not is_same_company("", "Acme")


GROUPS = [
    SkillGroup(name="Languages", skills=["Python", "SQL"]),
    SkillGroup(name="Web", skills=["React.js", "HTML", "CSS"]),
    SkillGroup(name="Data", skills=["Excel", "Power BI"]),
]
SKILLS = [skill for group in GROUPS for skill in group.skills]


def _choices(jd: str, *needs: str, related: dict[str, str] | None = None) -> list[str]:
    profile = PROFILE.model_copy(update={"skills": SKILLS})
    profile.related = related or {}
    groups = [AnyOfSkills(any_of=[need]) for need in needs]
    return [choice.names[0] for choice in skills_to_enter(groups, jd, GROUPS, profile)]


def test_skills_of_the_job_come_first_and_then_what_goes_with_them() -> None:
    jd = "You build pages with HTML and CSS, and read data with SQL."
    found = _choices(jd, "Cascading Style Sheet (CSS)", "Adobe Experience Manager (AEM)", "HTML")
    assert found == ["Cascading Style Sheet (CSS)", "HTML", "SQL", "React.js", "Python"]
    assert _choices("", "VLOOKUP", related={"vlookup": "Excel"}) == ["VLOOKUP", "Power BI"]
    assert _choices("Nothing named") == SKILLS


def test_a_skill_is_recognised_in_other_words() -> None:
    css = SkillChoice(("Cascading Style Sheet (CSS)", "CSS"))
    assert css.fits("CSS") and css.fits("Cascading Style Sheets") and css.fits("CSS3")
    assert not css.fits("Sass") and not css.fits("CSS Grid Layout Design")
    assert SkillChoice(("Excel",)).fits("Microsoft Excel")
    assert SkillChoice(("Python",)).fits("Python (Programming Language)")
    assert not SkillChoice(("SQL",)).fits("SQL Data Analysis")


# Like ng-select on Accenture's form, with the chosen skills below the field.
SKILLS_FORM = """
<form><div id=part>
 <label for=sk>Skills</label><span>(You can choose up to three skills)</span>
 <div class="ng-select ng-select-multiple" id=box>
  <input id=sk role=combobox aria-label="Skills (You can choose up to three skills)"
    aria-controls=panel>
  <div id=panel role=listbox hidden></div></div>
 <div id=badges></div></div>
 <label>First name*<input name=first required></label>
 <button type=submit>Save and continue</button></form>
<script>
const known = ['HTML5', 'CSS Modules', 'CSS', 'Microsoft Excel', 'Power BI', 'SQL Data Analysis',
  'React.js', 'Python (Programming Language)'];
const box = document.getElementById('sk'), panel = document.getElementById('panel');
const badges = document.getElementById('badges');
window.sent = 0;
document.querySelector('form').addEventListener('submit',
  e => { e.preventDefault(); window.sent++; });
let chosen = START;
function draw() {
  badges.innerHTML = '';
  for (const name of chosen) {
    const badge = badges.appendChild(document.createElement('span'));
    badge.className = 'badge'; badge.textContent = name + ' ';
    const button = badge.appendChild(document.createElement('button'));
    button.type = 'button'; button.setAttribute('aria-label', name + ' clear ');
    button.textContent = 'x';
    button.onclick = () => { chosen = chosen.filter(c => c !== name); draw(); };
  }
}
box.addEventListener('input', () => setTimeout(() => {
  panel.innerHTML = ''; panel.hidden = box.value.length < 3;
  for (const name of known.filter(k => k.toLowerCase().includes(box.value.toLowerCase()))) {
    const option = panel.appendChild(document.createElement('div'));
    option.setAttribute('role', 'option');
    option.innerHTML = '<input type=checkbox tabindex=-1> ';
    option.append(name);
    option.onclick = () => {
      if (chosen.length < 3 && !chosen.includes(name)) chosen.push(name);
      draw(); };
  }
}, 200));
draw();
</script>"""


def _skills_page(site: Callable[..., Page], start: str) -> Page:
    return site({URL: SKILLS_FORM.replace("START", start)})


def _shown(page: Page) -> list[str]:
    return [text.split(" x")[0].strip() for text in page.locator(".badge").all_inner_texts()]


def test_skills_for_the_job_replace_those_the_site_chose(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    page = _skills_page(site, "['Microsoft Excel', 'Power BI', 'SQL Data Analysis']")
    wanted = [
        SkillChoice(("Cascading Style Sheet (CSS)", "CSS")),
        SkillChoice(("Adobe XD",)),
        SkillChoice(("HTML",)),
        SkillChoice(("React", "React.js")),
        SkillChoice(("Python",)),
    ]
    book = AnswerBook(db, CONTACT, PROFILE, skills=wanted)
    result = fill_form(page, book, "Acme", None)
    assert _shown(page) == ["CSS", "HTML5", "React.js"]
    field = read_form(page)[0]
    assert field.value == "CSS, HTML5, React.js"
    assert field.question in [f.question for f in result.filled]
    assert page.evaluate("window.sent") == 0

    page.get_by_label("HTML5 clear").click()  # by the user, which stays
    fill_form(page, book, "Acme", None)
    assert _shown(page) == ["CSS", "React.js"]


def test_skills_stay_if_nothing_is_known_about_the_job(site: Callable[..., Page]) -> None:
    page = _skills_page(site, "['Power BI']")
    field = read_form(page)[0]
    assert is_skills_field(field)
    assert fill_skills(page, field, [])
    assert _shown(page) == ["Power BI"]


@pytest.mark.parametrize("question", ["How do you rate your skills?", "Language skills", "Name"])
def test_other_questions_are_no_list_of_skills(site: Callable[..., Page], question: str) -> None:
    page = site({URL: f"<div class=is-multi><input role=combobox aria-label='{question}'></div>"})
    assert not is_skills_field(read_form(page)[0])


# Like Accenture's form: a list of companies, dates in a calendar and a button for further jobs.
JOBS_FORM = """
<h1>Apply</h1><form><div id=jobs></div>
<button id=more disabled>Add Organization</button>
<label>Notice<input name=notice></label><button>Submit application</button></form>
<script>
window.sent = 0;
document.querySelector('form').addEventListener('submit',
  e => { e.preventDefault(); window.sent++; });
const companies = ['Acme Technologies India (OPC) Private Limited', 'Acme Foods', 'Others'];
const months = ['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC'];
function calendar(field) {
  document.querySelector('mat-calendar')?.remove();
  const box = document.body.appendChild(document.createElement('mat-calendar'));
  const fill = (texts, next) => { box.innerHTML = ''; for (const text of texts) {
    const cell = box.appendChild(document.createElement('button'));
    cell.type = 'button'; cell.className = 'mat-calendar-body-cell'; cell.textContent = text;
    cell.onclick = () => next(text); } };
  fill([2024, 2025, 2026, 2027], year => fill(months, month => {
    const number = String(months.indexOf(month) + 1).padStart(2, '0');
    field.value = number + '/' + year; box.remove(); }));
}
// It searches the same list, and only counts what was typed with real keys.
const OTHER = `<label>Please specify the name*<input class=named role=combobox
  aria-autocomplete=list aria-expanded=false required></label>`;
function keepName(field) {
  if (!field) return;
  field.addEventListener('input', () => { field.dataset.kept = ''; });
  field.addEventListener('keyup', () => { field.dataset.kept = field.value; });
}
let n = 0;
function add(title, company, from, to) {
  n++;
  const box = document.getElementById('jobs').appendChild(document.createElement('div'));
  box.innerHTML = `<h2>${n}) Experience</h2>
   ${n === 1 ? '<label><input type=checkbox class=now> I currently work here</label>' : ''}
   <label for=t${n}>Job Title*</label><input id=t${n} required>
   <div><label for=c${n}>Company (Select "Others" if your company is not listed)*</label>
   <input id=c${n} role=combobox aria-controls=l${n} autocomplete=off required>
   <div id=l${n} role=listbox></div></div><div class=other></div>
   <label for=f${n}>From*</label><div><input id=f${n} readonly required>
   <button type=button aria-label="Open calendar">o</button></div>
   <div class=to><label for=e${n}>To*</label><div><input id=e${n} readonly required>
   <button type=button aria-label="Open calendar">o</button></div></div>`;
  const get = s => box.querySelector(s);
  get(`#t${n}`).value = title; get(`#c${n}`).value = company;
  get(`#f${n}`).value = from; get(`#e${n}`).value = to;
  if (company === 'Others') { get('.other').innerHTML = OTHER; keepName(get('.named')); }
  for (const button of box.querySelectorAll('[aria-label="Open calendar"]'))
    button.onclick = () => calendar(button.previousElementSibling);
  get('.now')?.addEventListener('change', e => { get('.to').hidden = e.target.checked; });
  const list = get('[role=listbox]'), input = get('[role=combobox]');
  input.addEventListener('input', () => setTimeout(() => {
    list.innerHTML = '';
    if (input.value.length < 3) return;
    const found = companies.filter(c => c.toLowerCase().startsWith(input.value.toLowerCase()));
    for (const name of found) {
      const option = list.appendChild(document.createElement('button'));
      option.type = 'button'; option.setAttribute('role', 'option'); option.textContent = name;
      option.onclick = () => { input.value = name; list.innerHTML = '';
        get('.other').innerHTML = name === 'Others' ? OTHER : '';
        keepName(get('.named')); };
    }
  }, 50));
}
add(...FIRST);
const more = document.getElementById('more');
more.onclick = () => add('', '', '', '');
// Off until all that is asked about the jobs is there.
setInterval(() => { more.disabled = [...document.querySelectorAll('#jobs input[required]')]
  .some(field => field.checkVisibility()
    && !(field.matches('.named') ? field.dataset.kept : field.value)); }, 50);
</script>"""


def _jobs_page(site: Callable[..., Page], first: str) -> Page:
    return site({URL: JOBS_FORM.replace("FIRST", first)})


def _filled(page: Page) -> list[list[str]]:
    rows: list[list[str]] = page.evaluate(
        """() => [...document.querySelectorAll('#jobs > div')].map(b =>
          [...b.querySelectorAll('input:not([type=checkbox])')]
            .filter(e => e.checkVisibility()).map(e => e.value))"""
    )
    return rows


NEWEST = ["Software Intern", "Others", "Globex India Pvt. Ltd.", "10/2026"]
BEFORE = [
    "Engineer - Internship",
    "Acme Technologies India (OPC) Private Limited",
    "01/2026",
    "06/2026",
]


FIRST_ONE = ["AI Intern - Virtual", "Others", "Initech Academy", "12/2025", "02/2026"]


@pytest.mark.parametrize(
    "first",
    [
        "['', '', '', '']",
        # What Accenture's own reader made of the resume.
        "['Engineer', 'Acme Technologies India Pvt. Ltd.', '01/2026', '06/2026']",
        # Saved there by a run that could not enter the name.
        "['Software Intern', 'Others', '10/2026', '']",
    ],
)
def test_newest_job_is_filled_in_first(
    site: Callable[..., Page], db: sqlite3.Connection, first: str
) -> None:
    page = _jobs_page(site, first)
    result = fill_form(page, AnswerBook(db, CONTACT, PROFILE, resume=WORKER), "Umbrella", None)
    assert page.locator(".now").is_checked()
    assert _filled(page) == [NEWEST, BEFORE, FIRST_ONE]
    assert not [f.question for f in result.left if f.required]
    assert page.evaluate("window.sent") == 0


def test_what_the_user_corrects_in_a_job_is_no_answer_for_other_forms(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    page = _jobs_page(site, "['', '', '', '']")
    book = AnswerBook(db, CONTACT, PROFILE, resume=WORKER)
    left = fill_form(page, book, "Umbrella", None).left
    assert [f.question for f in left] == ["Notice"]
    typed = Typed(page, read_form(page))
    page.locator(".named").last.fill("Initech Academy of Technology")
    page.locator("#t2").fill("Trainee")
    page.fill("[name=notice]", "None")
    typed.look()
    typed.remember(book, "Umbrella")
    learned = [row["question"] for row in db.execute("SELECT question FROM qa_memory")]
    assert learned == ["Notice"]


def test_further_jobs_follow_once_the_user_completed_the_first(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    html = JOBS_FORM.replace("FIRST", "['', '', '', '']")
    wanted = "<label>Team*<input id=team required></label><div id=jobs>"
    html = html.replace("<div id=jobs>", wanted).replace("'#jobs input[", "'#team, #jobs input[")
    page = site({URL: html})
    book = AnswerBook(db, CONTACT, PROFILE, resume=WORKER)
    fill_form(page, book, "Umbrella", None)
    assert _filled(page) == [NEWEST]  # the button for more is still off
    assert not add_missing_jobs(page, book)
    page.fill("#team", "Sales")
    page.wait_for_timeout(100)
    assert add_missing_jobs(page, book)
    assert _filled(page) == [NEWEST, BEFORE, FIRST_ONE]
    assert not add_missing_jobs(page, book)
    assert page.evaluate("window.sent") == 0


def test_another_company_that_somebody_entered_stays(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    page = _jobs_page(site, "['Cook', 'Hooli', '01/2024', '02/2024']")
    fill_form(page, AnswerBook(db, CONTACT, PROFILE, resume=WORKER), "Umbrella", None)
    assert _filled(page) == [["Cook", "Hooli", "01/2024", "02/2024"]]


def test_guard_refuses_other_buttons_for_lists_and_jobs(site: Callable[..., Page]) -> None:
    page = site(
        {
            URL: "<form><button>Remove and submit</button><a href=/out>Remove Python</a>"
            "<button type=button>Apply now</button><input type=checkbox aria-label='I agree'>"
            "<input type=text><h2>Education</h2><button type=button>Add</button></form>"
        }
    )
    elements = page.locator("button, a, input").element_handles()
    for element in elements:
        for act in (remove_entry, open_calendar, press_in_calendar, close_calendar, leave_list):
            with pytest.raises(UnsafeClickError):
                act(element)
    with pytest.raises(UnsafeClickError):
        set_works_there(page.locator("input").first.element_handle(), "I agree", is_true=True)
    assert not add_job(page)  # that one is about schools


# Like Workday: nothing to fill in before "Add" was pressed, and the same button for schools.
EMPTY_PARTS = """<h1>My Experience for this job</h1><form>
<div><h3>Work Experience</h3><div class=all></div><a href="#" class=add>+ Add</a></div>
<div><h3>Education</h3><button type=button class=add>Add</button></div>
<div><h3>Websites</h3><button type=button class=add>Add</button></div><button>Save</button></form>
<script>
window.pressed = [];
for (const button of document.querySelectorAll('.add')) button.onclick = () => {
  const part = button.parentElement; pressed.push(part.querySelector('h3').textContent);
  part.querySelector('.all')?.insertAdjacentHTML('beforeend', `<div class=job>
    <label>Job Title* <input required></label><label>Company* <input required></label>
    <label><input type=checkbox> I currently work here</label>
    <label>From* <input placeholder="MM/YYYY" required></label>
    <label>To <input placeholder="MM/YYYY"></label></div>`); };
</script>"""


def test_an_empty_part_for_jobs_is_opened(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    page = site({URL: EMPTY_PARTS})
    fill_form(page, AnswerBook(db, CONTACT, PROFILE, resume=WORKER), "Umbrella", None)
    assert page.evaluate("window.pressed") == ["Work Experience"] * 3
    rows = page.locator(".job").evaluate_all(
        "all => all.map(b => [...b.querySelectorAll('input:not([type=checkbox])')]"
        ".map(e => e.value))"
    )
    assert [row[1:] for row in rows] == [
        ["Globex India Pvt. Ltd.", "10/2026", ""],
        ["Acme Technologies India Pvt. Ltd.", "01/2026", "06/2026"],
        ["Initech Academy", "12/2025", "02/2026"],
    ]


@pytest.mark.parametrize("heading", ["Job application", "Work samples", "Skills for this job"])
def test_other_parts_are_not_opened_for_jobs(site: Callable[..., Page], heading: str) -> None:
    page = site({URL: f"<form><h2>{heading}</h2><button type=button>Add</button></form>"})
    assert not add_job(page, is_first=True)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("Middle Name", True),
        ("How did you hear about us?", True),
        ("Expected salary", True),
        ("Gender", True),
        ("Postal Code", True),
        ("Phone Device Type", True),
        ("Email address", False),
        ("LinkedIn Profile", False),
        ("Open source contributions", False),
        ("Are you legally authorized to work in India?", False),
        ("Will you require visa sponsorship?", False),
        ("Years of experience with Python", False),
        ("Notice period", False),
    ],
)
def test_which_optional_questions_are_of_no_use(question: str, expected: bool) -> None:
    assert is_unhelpful(question) is expected


@pytest.mark.parametrize(("mark", "expected"), [("required", ""), ("", "411001")])
def test_optional_questions_of_no_use_stay_empty(
    site: Callable[..., Page], db: sqlite3.Connection, mark: str, expected: str
) -> None:
    page = site(
        {
            URL: f"<label>Email<input name=mail {mark}></label>"
            "<label>Postal Code<input name=post></label>"
            "<label>GitHub<input name=git></label>"
        }
    )
    book = AnswerBook(db, CONTACT, PROFILE)
    book.remember("Postal Code", "411001")
    result = fill_form(page, book, "Acme", None)
    assert page.locator("[name=post]").input_value() == expected
    assert [f.question for f in result.skipped] == ([] if expected else ["Postal Code"])
    fill_form(page, book, "Acme", None, everything=True)
    assert page.locator("[name=post]").input_value() == "411001"


def test_an_answer_that_the_site_loses_once_is_entered_again(
    site: Callable[..., Page], db: sqlite3.Connection
) -> None:
    lose = "setTimeout(() => { this.value = ''; this.onblur = null }, 50)"
    page = site({URL: f'<label>Email <input id=email required onblur="{lose}"></label>'})
    page.goto(URL)
    result = fill_form(page, AnswerBook(db, CONTACT, PROFILE), "Acme", None)
    assert page.locator("#email").input_value() == "asha@example.com"
    assert ([f.question for f in result.filled], result.left) == (["Email"], [])
