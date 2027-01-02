# JobCopilot: Specification (v1)

A desktop app that finds jobs, checks each one against the user's filters and profile, tailors a
resume to it, and fills in the application. **The user always submits.**

## 1. Invariants

1. **Never submit.** Automation clicks only buttons on an allowlist (Next, Continue, Save, Upload...).
   Unknown buttons, submit buttons and one-click "Apply" buttons that submit immediately are left to
   the user. Pressing Enter in a form and calling `form.submit()` are also banned.
   Only `automation/click_guard.py` may click. It also refuses any button that submits a form,
   whatever its wording, and blocks submit events while the automation is working.
   Two kinds may stand in a form all the same, since many sites forget to say that they do not send it: the one that adds
   a job ("Add Organization") and the way on from a card that only tells something. Submit events are blocked during
   the press, so a form cannot be sent with them.
   On a company's own site it may also press "Apply now", if that only opens the form, "Upload resume", and the
   buttons of cookie notices and pop-ups described in "Notices and pop-ups". It never does the first on a portal.
   A notice that Apply opens may be passed with its OK only if it says to log in first or what to know "before you
   apply": not if it asks something, wants an agreement, has a field or speaks of sending.
   With a login the user saved, it may also press the button of a page that only logs in, signs up or takes an emailed
   code. Before that it checks that nothing around those fields belongs to an application: no upload, no long text,
   no other question, and no button that sends an application.
2. **Verify before effort.** Read the full job description (JD) and check it before tailoring or filling.
3. **Priority links first**, in the user's order. They go through the same verification.
4. **Never process a job twice**, including the same job on another portal.
5. **One tailored resume per application**, built from that job's JD, on one page, with no invented facts.
6. **Unknown answers stay blank.** Pause, let the user answer, then remember it.
7. **User data lives outside the repo** in `JOB_COPILOT_DATA_DIR` (default `~/.job-copilot`).
   Existing files there are never overwritten.
8. **Never spend over the daily AI budget** (default $1). See section 4.
9. **No detection evasion.** Stop at CAPTCHAs, blocks and rate limits; respect per-portal daily caps.
10. **The saved password and emailed codes** are typed only by `automation/sign_in.py`. They are never logged, shown,
    returned by the API or sent to the AI.

## 2. Architecture

```text
Main thread         JobCopilot's own window (pywebview, with Edge's WebView2), which shows the dashboard
Server thread       FastAPI + uvicorn on 127.0.0.1
Run thread          one run at a time -> portal/ATS adapter -> Playwright sync API (headed)
Shared              SQLite (WAL, one connection per thread), `Runner` (state, question, messages)
```

| Area | Responsibility |
| --- | --- |
| `core/` | paths, health, database, session vault, filter engine |
| `ai/` | AI client and providers, JD extraction, resume tailoring, answer matching |
| `compiler/` | LaTeX escaping, compilation, one-page check |
| `automation/` | orchestrator, form filler, click guard, ATS and portal adapters |
| `ui/` | FastAPI server, `Runner`, and the dashboard (plain HTML, CSS and JavaScript, no build step) |

The terminal and the dashboard share the same code. Messages and questions go through `console.py`,
which sends them to whichever one started the run.

**Look of the dashboard (`ui/static/`):**
- Liquid glass over a slowly moving aurora, by night or by day (button in the bar, kept as `look` in `config.json`).
  Light blue is for data, and the sunrise colour only for what the user can do next. Nothing is loaded from the internet.
- Only the bar at the top bends what lies behind it (`bend()` in `app.js`, a displacement map for its size). Cards are
  tinted instead, because text on clear glass is hard to read: text keeps a contrast of 4.5 to 1. The sky is soft already,
  so they need no blur of their own, which keeps the page smooth. The sky rests while the window is not in use.
- The page fills the window at any size: letters, gaps and columns grow with it, and both lists of the Jobs page scroll on
  their own. In a narrow window the bar shows signs instead of words.
- Today shows one main button and the way of the jobs: to check, suit you, resume ready, to confirm, applied. The
  numbers lead to those lists. During a run a light moves along the part it works on, below it the latest message.
- **Settings suggest** cities (`core/places.py`: 494 in India, also by old names such as "Bangalore") and roles
  (`core/roles.py`), while typing and as buttons below. Roles come from the kinds the user has chosen most, and only
  if they would find further jobs and the user has the skill they are named after. Nothing is looked up online.
- The window works from 900 x 600. Movements stop where Windows is set to show none, and the glass turns solid where its
  transparency effects are off or more contrast is wanted.

**Window and program (`ui/window.py`, `packaged.py`, `packaging/`):**
- Closing the window ends the program. During a run it asks first, then lets the run close its browser.
- It opens as large as the screen, and comes back in the size it had.
- A second start brings the open window to the front. Without WebView2, the dashboard opens in the system
  browser instead, where Ctrl+C in the terminal ends it.
- PyInstaller builds `dist/JobCopilot/JobCopilot.exe`, which needs no Python or terminal. It uses the same
  data folder and logins as the version from source. Problems go to `errors.log` in the data folder, with
  the ends of web addresses removed because they can hold login tokens.
- Chromium is not part of the program. If it is missing, the first run downloads it.
- MiKTeX or TeX Live must be installed separately, because it makes the PDFs.

**Pipeline:** discover -> dedupe -> extract JD -> verify -> tailor -> compile -> fill -> user reviews
and submits -> user marks applied.

### Portals (13)
Hirist, Instahyre, Cutshort, Weekday, Wellfound, Naukri, LinkedIn Jobs, Indeed, Glassdoor, FoundIt,
Internshala, Unstop, Y Combinator. Each can be switched on or off. Hirect is excluded.

A site with very few suitable jobs is set aside (`SET_ASIDE` in `core/job_url.py`): it is not listed and only
searched when named. The user decides about these at the end. Count the jobs before building a site.
Set aside so far: Cutshort (built), Weekday, Wellfound, Internshala, Glassdoor and FoundIt (not built). Glassdoor shows the same jobs as Indeed, and FoundIt mostly copies of
LinkedIn jobs.

### External ATS
Greenhouse, Lever and Ashby first; then Workday, Keka, SmartRecruiters, iCIMS, Taleo and generic
pages. Most need no user account. Prefer public job-board APIs over scraping for discovery. If a page
cannot be automated, hand it to the user and carry on with the run.

### Job search (`--search`, `--next`)
- One search page per job title, newest first, limited to `posted_within_hours`. Each portal is one entry
  in `automation/job_search.py`: its search address and how to read a result card. Nothing is clicked.
- Titles that mean the same are searched once. Each run searches `max_searches_per_run` (default 5)
  titles per portal, starting with those searched longest ago, with a 5-second pause between pages (10 on
  Hirist, as its robots.txt asks).
- Hirist, Instahyre, Indeed, Unstop, Y Combinator and Cutshort show their jobs to visitors, so they are
  searched without the user's login.
- Unstop cannot sort a text search by date, but its lists per role show new jobs first. So a title is searched
  by its role (`_UNSTOP_ROLES`), and titles with the same role need one visit. Its cards show only the day.
- Y Combinator has one page with all its jobs in India, about 25, which serves every title.
- Instahyre's cards show no dates, but a newer job has a higher number. The search opens a few job pages,
  each ruling out half of the rest, to find where the age limit lies.
- Indeed's robots.txt rules out further result pages and `/viewjob`. So only the first page per title is
  read (15 jobs), and a job is read from the data of the search page that shows it (`vjk=`). Pages are 20
  seconds apart.
- If a site checks for robots, the app waits up to 20 seconds, since some checks end by themselves. Then the
  user can do the check in the window. The app never tries to pass one. Windows shows a message, and the app goes
  on by itself once the site has let the browser in for 2 seconds. If nobody does the check within 3 minutes, or
  the user says so, the site's jobs are left for later and the other sites go on.
- Cutshort's robots.txt rules out its text search, so the app reads the public page that lists all jobs,
  newest first. One visit serves every title. The site can show an old copy of that page; the user is told.
- Title, seniority, company, age, location and any experience shown are checked on the card. Jobs that fail are only counted,
  not saved. The rest are saved as `DISCOVERED`.
- `--next` opens waiting jobs, best match first and at most 10 per portal, checks the full description, makes the
  resume and continues like `--apply`, one job after the other, until the user presses Stop (user decision, 2027-01-01:
  as few questions as possible). Jobs that fail are skipped.
- Jobs older than the limit drop off the list. The search stops at a robot check or rate limit,
  unless the user does the check.

- Links in `priority_urls` come first, in the user's order. The age limit applies to them too.
  One that does not suit the user is not skipped: the reason is shown and JobCopilot goes on.

### Companies to watch (`--search companies`)
- `watched_companies` holds links to companies' own lists of openings on Greenhouse, Lever, Ashby and
  SmartRecruiters (`core/company_boards.py`). They are read with every search, without a browser or login,
  from the public data these sites offer for that. The settings find a company by its name or a link.
- Openings pass the same free checks as portal jobs, with their full text at once. The lists cover the whole
  world, so places outside India are left out; "Remote" alone is kept.
- The age limit in hours is for portals. Here `watched_within_days` (default 30) counts, and a job stays in
  the list until it is handled.
- Greenhouse, Lever and Ashby forms have an address that follows from the job's link, so JobCopilot opens
  them itself. Nobody has to press Apply first.

### What a job really asks for
- A search only sees the card of a job: title, company, place. Such a job is listed as **Not checked**. **Waiting**
  holds only jobs whose description was read and suits the user. In the dashboard a search goes on with reading the
  descriptions by itself, at most 20 per portal and run, best match first. `--search` stays free and does not.
- If a portal passes a job on to the company, the company's own page is read too (`automation/company_text.py`), in a
  tab of its own and before the AI is asked, so both texts cost one request. The company's words come first; its years
  replace those of the portal. If the page shows no description, needs a login or is about another job, the portal's
  text counts alone and the notes of the job say so. A job that is closed at the company is marked `FAILED`.
- A pasted link can also lead to a company's own page. It is read the same way, if it names one job in a visible
  heading and has a description.
- **To confirm** names started applications that do not suit the user by today's settings, with the reason. The user
  can move them to Skipped together. JobCopilot never does that by itself, since one of them may have been sent.
- Years in a title, such as "10+ Years", are compared without the AI.

### Prepared in advance (`--prepare`)
- Checks the waiting jobs, then makes resumes for the `resumes_in_advance` best ones (default 5). It asks
  nothing, so nobody has to be there: a site that wants a login or checks for robots is left alone.
- A description that is already known, as for watched companies, is checked without a browser.
- `--next` then uses the finished resume. A resume is made again if the user changed their own one since.
- **Side by side:** of the prepared jobs whose form JobCopilot can open itself, up to `forms_at_once` (default 5) are
  filled in together, each in its own tab, and the user checks and submits them in any order.
- **JobCopilot notices by itself how an application ends** (`automation/ending.py`), while it opens pages, after a
  login and during every question to the user:
  - *Sent:* the page says so in words or in its address, did not do so before, and no longer shows the form. Sites that
    say nothing clear need two weaker signs, such as a successful "submit" request and a "thank you", once the form is
    gone and no button leads on. If the page shows nothing, or the window was closed, the company's confirmation in the
    user's Gmail counts. The job is marked as applied.
  - *Closed:* no longer accepting applications, filled, expired, not found, 404, or the site shows its list of jobs
    instead of the job.
  - *Refused:* the site did not take the application, for example because the user is not eligible.
  - *Broken:* error pages, maintenance, or a site that does not answer twice.
  - *Blocked:* a security service such as Cloudflare lets nobody in from here and offers no check to pass. JobCopilot
    never tries to get around that. A check that the user can do is waited for. If nobody does it within 3 minutes and
    nothing was filled in yet, the job is left out too.
  The last three are marked as `FAILED` with what the page says, and JobCopilot goes on with the next job without a
  question. Two sites in a row that do not answer mean a lost connection, so the run ends and no job is marked.
- A sentence such as "once your application was submitted" or "this job may have been filled" does not count. Errors
  beside a form are for the user, who can correct it. A portal's page is only read by its own reader, since it shows
  other jobs too. If nothing is certain, the user is asked as before. They can take it back on the Jobs page.
- A job that a watched company no longer lists is dropped with the next search.

### Daily search (`--daily`)
- Off until the user turns it on in Settings and picks a time. It is a task in Windows' Task Scheduler
  (`core/schedule.py`) that runs as the user, without extra rights, while they are logged in. If the computer was
  off or asleep, it runs when that ends.
- It runs `--search`, then `--prepare`, in the usual visible windows, then `--replies` if Gmail is connected. Every question gets the answer that changes
  nothing, so a login or robot check waits for the user. It never opens an application form.
- Its result is kept in `daily.json` for the Today page. A Windows notification appears only if there is a new
  suitable job or something needs the user.
- `run.lock` in the data folder allows one run at a time across the dashboard, the terminal and this task. The
  daily search waits up to an hour for other work to end.

### One link from start to finish (`--apply`)
Open the link with the saved login, read the job, check for an earlier application, verify, tailor,
let the user press Apply where only they may, fill the form, and notice that it was submitted.

**What is left for the user:** logins without a saved password, robot checks, codes sent to a phone, answers that nobody
knows yet, agreements, Apply on a portal (JobCopilot notices when it was pressed), and the final check and submit. That
last question also offers "I don't want this job", which takes the place of asking before each job.

- **Login:** if a portal has no saved login, or it has ended, the user is asked whether to log in now, in the
  same window. The login is saved and the work goes on. `--prepare` never asks.
- **Another page:** if an advert on a portal says "Apply here: <link>" (`core/application_link.py`), the address
  is opened by itself if it belongs to a known application system or to the company's own site. Any other is shown and
  opened only if the user chooses it, since anyone can write an advert.
- **Reading:** use the schema.org `JobPosting` data that LinkedIn, Naukri, Lever and Ashby publish.
  Greenhouse jobs come from its public job board interface, also when a company shows them on its own site
  (`gh_jid` or a number at the end of the link). Otherwise use the text under "About the job". The portal's expiry date is ignored for deduplication.
- **LinkedIn:** the user presses Easy Apply. Only the pop-up is filled, never the page behind it. The tailored
  resume goes in through its "Upload resume" button, and LinkedIn then selects it.
- **Company pages from LinkedIn and Naukri:** many of their jobs are applied for on the company's own site.
  JobCopilot reads that address from the job page (on Naukri from the data the page loads for itself) and opens it. It
  is where the portal's own Apply button leads.
- **From an advert to its form:** on a company's site JobCopilot presses "Apply", "Apply now" or the like, up to four
  times in a row, also into new tabs or in the menu that Apply opens, until a form or a login is open. It waits while
  a page is still empty, and looks again when a page loads anew. If a page lists several jobs, it only presses the
  button beside this job's title. It never does this on a portal. A notice in between ("Please log in to apply") is
  passed, see section 1.
- **A page counts as a login** if it asks for a password, a phone number or a code, if its address says so, or if it has
  no fields but a heading such as "Sign In" and a way in by email. The way by email is always the one that is taken.
- **Steps:** after each step it presses Next itself. If it may not (the button sends the page, as one does that emails
  a code) or the site wants something more, it shows what is left (`PAUSED_NEXT_STEP`). As soon as the user has moved
  on, or has finished a login, it goes on by itself. That also holds while it asks "Did you submit this
  application?": a new form in the same tab, on a page that does not say it was sent, is the next step.
- **Accounts:** with the login saved on the Accounts page, JobCopilot logs in or signs up by itself (see "Saved login").
  Without one, the user does it, and JobCopilot goes on afterwards.
- **Indeed:** Apply opens a form in the browser, which is filled like any other form.
- **Workday:** every employer needs an account of its own. A login done during an
  application is saved for that employer. Questions asked with a button that opens a list are filled too.
- **Keka:** its form asks for the text in a picture (a captcha). It is never read, filled in or remembered;
  the user types it.
- **Naukri:** Apply can send the application at once, with the resume in the user's Naukri profile. If
  the user agrees, JobCopilot first replaces that resume with the tailored one. They can agree once for every job
  (`replace_naukri_resume`, also in the settings). It leaves Naukri's own questions to the user.
- **Hirist, Instahyre, Cutshort:** treated like Naukri, but the user puts the tailored resume in the profile.
- **Unstop, Y Combinator:** the user opens the form with the site's own button. Y Combinator's form is on
  `workatastartup.com` and asks for a message to the founders.
- **Unstop** often only passes a job on: its button then says "Apply" and leads to the company's own page.
  JobCopilot reads that address from Unstop's public data (`/api/public/`, which its robots.txt allows; other
  parts of `/api/` it does not), opens the page and fills it in. "Quick Apply" means that Unstop takes
  the application itself. It can be sent with one click and the profile's resume, so the user is told before.
- **Gone at the company:** if the page that opens says that the job is closed, nothing is filled in, and the
  next job follows.
- **Beside the form:** a job search or a sign-up for job alerts or a newsletter on the page is not filled in.
- **Hirist's** cards show no
  company, only sometimes in the title, so a duplicate may only be noticed when the job page is read.
- **Resume name:** always `First_Last_Resume.pdf`. The local name shows the company, so it is not sent.
- **Age:** a portal listing older than `posted_within_hours` (24 for the user) is always skipped, even if the user
  gave its link, except for an application they already started. `posted_within_hours_by_site` replaces it for single sites (48 on Unstop and Y Combinator
  for the user); a job found on several sites gets the longest of their limits. Dates on a company's own site are ignored, since they are often the first posting.
- **Pace:** at most `max_applications_per_day` (default 5) are started per portal and day.
  `max_applications_per_day_by_site` replaces it for single sites, by default 50 on LinkedIn and Naukri. Naukri's FAQ
  is quoted with 50 a day. LinkedIn's help only says that there is a daily limit, which starts again at midnight UTC,
  and that quick applying pauses Easy Apply; users report about 50. Applications on company pages count here too.
- **By email:** if the job has no form but asks for an email, JobCopilot writes one from the resume, with
  the tailored resume attached, and saves it in Gmail's drafts over IMAP. This needs an app password,
  saved encrypted by `--gmail` (or `GMAIL_APP_PASSWORD`). Without one it is saved as a file. There is no code that can send email. The job then waits under To confirm.
- The job is `AWAITING_REVIEW` from the moment the user may submit, and `APPLIED` when the page shows that it
  was sent or the user says so. What they type into empty fields is read until then, and remembered.
- A link the user gives goes on even if the job does not suit them, with the reason shown. So does an application that
  was opened earlier and not seen to be sent.
- Without confirmed resume points, it only reads and checks the job.

### Answers and reminders (`--replies`)
- Reads the user's Gmail over IMAP, opened read-only, so emails stay unread and nothing is moved. It searches
  only for the names of companies the user applied to in the last 90 days.
- Fixed rules in `core/replies.py` decide what an email says: received, test, interview, offer, rejected, or that
  somebody at the company wrote. "If you are selected, we will invite you" is no invitation. No AI is asked.
- Kept are the sender, subject, time and meaning, never the text. An email belongs to the application whose title
  it names, or else to the last one at that company before it.
- An answer to a job that is still `AWAITING_REVIEW` proves that it was sent, if the email names its title, or if it is
  the company's own confirmation and only one application there is open. `--next` looks for these first.
- The user can say that an email is about something else, or enter what they heard by phone.
- **Reminder:** without a real answer for `follow_up_days` (default 7), the dashboard offers to write a short email
  with fixed words and the resume that was sent. It goes to the drafts, once per job. The user sends it.

### Cover letter and interview sheet
- **Cover letter:** written like the application emails (`ai/email_writer.py`), so the same check drops every claim
  that is not in the resume. It is only written when a form has a field or upload for one, or on request, and kept
  per job in `documents`. The user can change it. Forms get it as text, or as `First_Last_Cover_Letter.pdf`.
- The check of these texts also looks at the place: a skill may only be named with a company or project whose
  entry in the resume shows it. A refused text is written once more, with the reasons. Then the plain version is
  used.
- **Interview sheet:** code finds the resume points that prove each required skill and says where there is none. The
  AI only writes questions and picks point numbers. It never writes answers. Without AI, simple questions are used.
- Both use the resume that was made for the job, and need confirmed resume points.

### Insights
- `core/insights.py` works everything out from the saved jobs, without AI.
- **Missing skills** are counted in jobs that suit the user or failed only on skills. First come the ones that
  alone would have made a job suitable. For "Java or Go", each counts, since one of them is enough.
- **Results** per site and per kind of job (AI, data, software, as in the resume's directions): found, suitable,
  applied, answered, and good news (test, interview or offer).

### Saved login (`core/site_login.py`, `automation/account_page.py`, `automation/sign_in.py`)
- The user saves one email address and password on the Accounts page. It is encrypted with Windows DPAPI in
  `site_login.secret`, and used on every site that asks for a login (user decision, 2026-12-29).
- `account_page.py` tells apart a login, a sign-up, a page that only asks for the email address, and one that asks for a
  code. A form with an upload or a long text is part of an application and none of these. A page that only takes a phone
  number is left to the user, who is called with a Windows message; a way by email on it is tried first.
- A sign-up can come in stages: Microsoft's pages (Accenture) check the email address with a code before they ask for a
  password. Their login can ask for one after the password: JobCopilot has the code sent, enters it and goes on. SuccessFactors shows its privacy statement in a window, which is accepted like a box to tick.
- **Order:** the page that is open is used first. If the login is not known, JobCopilot goes to the sign-up; if the site
  says that there is an account, to the login. Each is tried once. A site that refuses the login is not tried again, on
  any day, until the user saves the login again, so that no account gets locked.
- A login that ends during a search or a preparation at night is renewed the same way, on sites that are used logged in.
- **New accounts** only if the user ticked that box, and never on a portal. It includes accepting the site's terms and
  privacy notice for the account. Boxes for adverts, alerts and newsletters stay empty.
- **Unknown addresses:** on known systems (`ACCOUNT_SYSTEMS`), on portals and on the company's own address the login is
  used right away. An address is the company's own if it is registered under its name, the start of it or its initials,
  without anything added ("acme-careers" can belong to anybody). Microsoft's login pages name the company's confirmed
  address in their path. Anywhere else the user is asked once per site, since fake adverts lead to pages that collect passwords. They can turn that off. It is
  never typed without https, nor on the pages of Google, Microsoft and other accounts.
- **Codes and confirmation links** (`core/mail_code.py`): read from the user's Gmail, read-only, if it is the same address.
  Only emails count that came after the site was asked, and whose sender belongs to the very site that asks: the same
  registered address, the mail address of its system, or the employer on such a system. Otherwise a page could ask for
  a code that opens another account of the user. Microsoft sends the codes of all companies that use its login from one
  address, so such an email must also name the company or the login's own address.
- If no certain email comes within 10 seconds, one that fits is used too, without asking (user decision, 2027-01-01): on a
  known system or a site that was allowed, any email with one code; elsewhere only one where two of these are true: the
  address is the company's, the email names the company, or it is about jobs. Never one about payments or a new
  password, and never from a portal, Google and the like. Only what is left over is shown to the user with a question.
  If they type the code first, JobCopilot stops waiting for the email.
  A link must lead back to the same host. Codes sent to a phone, and
  codes that confirm the sending of an application, are for the user.
- A visible check for robots on such a page is for the user. Everything else is filled in by then.
- `site_accounts` keeps where the login was used and which accounts were created. The Accounts page shows it.
- If anything is unclear or refused, the user is asked as before.

### Sessions
- The user logs in by hand in the visible browser (`--login`), or JobCopilot does with the saved login; the session is
  then saved in
  `cookies/<site>.session`, encrypted with Windows DPAPI. Other systems are not supported yet.
- Only the site's own cookies are kept, never those of a Google account used to sign in.
- Portals are keyed by registrable domain. Multi-tenant ATS sites (Workday, Keka...) are keyed by
  **exact host**, since each employer has separate accounts.
- An expired session pauses the run with `PAUSED_LOGIN`.

### Notices and pop-ups

`automation/notices.py` clears the way before Apply is pressed, and again on each page after it.

- **Cookies**, in this order: refuse them, or allow only the necessary ones; open the settings, switch off what is
  optional and save; close the notice; press "OK" or "I understand". They are accepted only if a site offers nothing
  else, and the user is told. This also works for notices in frames and shadow roots. On a portal, where the user is
  logged in, they are never accepted.
- **Other windows** such as newsletters, job alerts, surveys or app adverts are closed with "Close", "No thanks" and the
  like. After Apply was pressed, only those with such a known subject and no word about an application, resume or code
  are, since an application can be a window too.
  Windows with a password, an upload, more than two fields, terms to agree to or unsaved changes stay open. On portals
  all of them do.
- **The browser's own questions** about the location and notifications are answered with no before any page opens. If a
  company's page says that it does not go on without the location, that site alone may see it, until the window closes.
- **Cards within an application** (user decision, 2027-01-02): a window that asks nothing and has one way on, such as
  Accenture's "Please review and update your profile details" with "Continue", is passed without the user, also one that comes
  late. So are "Continue where you left off" and "Stay signed in". Left to the user is every card with a question, a field, a
  second choice such as "Cancel", or words about agreeing, sending, paying, losing something, a code or an error.
  One agreement is an exception (user decision, 2027-01-02): a card that only declares that the user's details are complete
  and right, such as Accenture's after the work history, is confirmed, and the run says so. Not if it says anything more, such
  as terms, privacy or sending, nor with "Confirm" or "Submit", nor while the page shows a button that sends the application.
  Boxes to tick stay with the user. At most three late cards per application, and never on a portal. If the user is needed while a window is open, its text goes
  into `login_steps.log`, without numbers and email addresses.

## 3. Verification

Free rules (company, title, age, keywords, pay) run first. Only then does the LLM extract structured
requirements from the JD; code, not the LLM, makes the decision. Every skip stores a reason code and
the JD text that caused it. The LLM must quote the JD for each requirement; anything it cannot support
with real JD text is dropped. An unchanged JD is read, and paid for, once.

Inputs: `config.json` (what the user wants) and `profile.json` (who the user is: years of experience,
skills, education, graduation year, location, notice period, work authorisation).

| Check | Skip when | Reason code |
| --- | --- | --- |
| Blacklist | Company is blacklisted | `BLACKLISTED_COMPANY` |
| Fresher mode | Title carries a seniority tag | `SENIORITY_TAG` |
| Title | Matches no target title | `TITLE_MISMATCH` |
| Job type | None of its types is ticked, if any is (free check) | `JOB_TYPE_MISMATCH` |
| Location / work mode | JD location or mode is not accepted | `LOCATION_MISMATCH`, `WORK_MODE_MISMATCH` |
| Experience | User's years fall outside the range in the JD, or below the years in the title | `EXPERIENCE_MISMATCH` |
| Education / batch | Required degree or graduation year not met | `EDUCATION_MISMATCH` |
| Must-have skills | Share of required skills held is below `min_skill_match` (default 0.5) | `SKILLS_MISMATCH` |
| Work authorisation | JD requires a status the user lacks | `AUTHORISATION_MISMATCH` |
| Excluded keywords | JD contains a dealbreaker | `EXCLUDED_KEYWORD` |
| Notice period, age of post | Outside the user's limits, if set | `NOTICE_MISMATCH`, `TOO_OLD` |
| Pay | The highest pay the JD states, in rupees, is below `min_pay_lakhs`, if set | `PAY_MISMATCH` |
| No description | The text only has headings, the title and facts such as place, pay or type (free check) | `NO_DESCRIPTION` |
| Nothing stated | Skills, experience, education and notice period are all missing | `NOTHING_STATED` |
| Match | The match score of the read job is below `min_match_percent` (default 50, 0 turns it off) | `LOW_MATCH` |

**Job types:** full-time, internship, contract, part-time, temporary and freelance, ticked on the Today page or in the
settings (`job_types`; Full-time at first, then what the user chose last; none ticked means every kind). `core/job_types.py` finds the type without AI: the title wins, then
what the description says of the job itself, then what the site states. A description that says nothing is of a full-time
job, and a job that was not read yet stays in the list if nothing is known. LinkedIn is asked for the ticked types, Indeed
for one (not full-time, since it would leave out jobs that do not say so), and Unstop has a separate list of internships. On Naukri and Hirist "Intern" is added to the title if only
internships are ticked. Changed ticks sort the known jobs again at once, but never touch an application that was begun.

A closed job is left out as well, see "Closed jobs" below.

- **The JD wins over portal metadata.** If the card says 0-2 years and the JD says 3+, use 3+.
- **Experience example:** 1 year against "3 years required" is skipped; 1 year against "0-2" proceeds. So does
  "2-4 years" if the JD adds that less is accepted too, such as "1 to 2 years will also be considered".
- **Internships** count towards a minimum, unless the JD excludes them. They never make someone too
  experienced: with 1 year of internships and `full_time_years` 0, a "0 years" fresher job proceeds.
- **Required vs preferred:** only required conditions can cause a skip.
- **Pay** is read by plain code, before any AI. An unclear amount, or one in another currency, never skips.
- **Not stated:** proceed and note it on the job. One missing value is never a mismatch. A job that does
  not mention experience is skipped only for another reason, such as a senior title in fresher mode. Only if
  skills, experience, education and notice period are all missing is the job skipped.
- **Priority links** are verified too. The user can choose "Process anyway" on any skipped job.

### Match score (`core/match_score.py`)
From 0 to 100, worked out by code: required skills held (60), title (20), experience (10) and place (10). It
decides the order of jobs, and a read job below `min_match_percent` is skipped. Age does not count, so that a job
does not drop below the limit by waiting. Before the description is read the score is an estimate, shown as
"about", and skips nothing. A description under 300 characters that names no skill gets nothing for skills: such
adverts mostly collect resumes. Without skills in the profile the score skips nothing either.

### Skills that the user's own cover (`core/skills.py`, `ai/skill_linker.py`)
Jobs write the same skill in many ways, so names are not enough (user's request, 2027-01-01).
- **Other names** are known to the code: "Cascading Style Sheet (CSS)", "CSS3", "Python (Programming Language)".
- **Common parts** too: VLOOKUP is part of Excel, joins of SQL, and MySQL is a relational database.
- **The AI judges the rest**, once for each skill: the same, a part, the general name, or none. It only gets the names of
  skills. Under 85% certainty it counts as none. Tools of their own (Django, TypeScript, AWS and so on) are never asked
  about, since knowing something similar does not count for them. So are texts too long or odd to be a name.
- The result is kept in `skill_links` for all later jobs. What nothing covered is asked again once the user has new skills.
- It is looked up only for jobs that pass everything else, and costs about $0.0002 for a job with new skills.
- Covered skills count as held in the check, the match score, Insights and forms. The user sees all of them on the Resume
  page and can refuse each one. A refused one never counts again, and resumes that name it are made anew.

### Closed jobs
- **When a job is read,** `automation/job_page.py` looks for the words with which each portal says that a job is
  closed, for an address that says so (Naukri and Foundit lead to a search page), and for "not found" pages if no job
  can be read. Error 403, 429 and 503 prove nothing: LinkedIn shows "Page not found" with 429 too.
- **Jobs that were read before** are opened again by the next search or check if nobody saw them open for 6 hours:
  suitable ones, and started applications. At most 10 per site and run, without AI cost. A closed job is marked
  `FAILED`. A page that cannot be read changes nothing. With two links, a job is closed only if both are.
- **Started applications** stay under To confirm with the reason "Closed", since only the user knows whether they
  were sent.

### Fresher mode (`fresher_mode`, optional)
Skips titles with tags such as senior, sr, lead, manager, director, principal, staff, head, architect,
VP, chief, and level markers II and above. Matches whole words, ignoring case. The tag list and an
exceptions list ("lead generation", "management trainee") are editable.

### Deduplication
1. Same canonical URL (tracking parameters removed) or same portal job ID: duplicate.
2. Otherwise compare normalised company + title + city. If all are known and match, it is a
   duplicate, unless both postings have dates that show a different opening (posted dates more than
   `repost_window_days`, default 45, apart, or different application deadlines).
   A duplicate is linked to the existing job as another source, not stored as a second job.
   If the company only becomes known later, the two jobs are joined then, unless an application was
   already started.
3. A blank company, title or location never matches. Missing dates never block a match.
   Portals often show different dates for one job, so small differences are ignored.

Verdicts store a hash of the config and profile. If either changes, or JobCopilot starts with new settings, jobs
that were read before are judged again at once from what was saved, without AI cost.

## 4. AI

Four providers can be used: Groq, OpenAI, Anthropic and Google Gemini. One key is enough. Each kind of work has
its own model, chosen in `core/ai_models.py`:

| Work | Automatic with a Groq key | About, per 100 requests |
| --- | --- | --- |
| Reading job descriptions | `openai/gpt-oss-20b` | $0.05 |
| Matching answers to questions | `openai/gpt-oss-20b` | $0.02 |
| Choosing what goes into a resume | `openai/gpt-oss-120b` | $0.15 |
| Letters, emails, interview sheets | `openai/gpt-oss-120b` | $0.09 |

| Model | Price per 1M tokens (in / out) | Used without being chosen |
| --- | --- | --- |
| `openai/gpt-oss-20b` (Groq) | $0.17 / $0.36 | reading, matching |
| `openai/gpt-oss-120b` (Groq) | $0.33 / $0.71 | yes |
| `gpt-6-luna` (OpenAI) | $0.10 / $0.50, more above 272,000 tokens | yes |
| `claude-haiku-5-5` (Anthropic) | $0.10 / $0.50, five times that above 100,000 tokens | yes |
| `gemini-3.1-flash-lite` (Google) | $0.25 / $1.50 | yes |
| `gemini-3.5-flash-lite` (Google) | $0.30 / $2.50 | never |
| `gpt-6.1-terra`, `gemini-3.8-flash`, `claude-sonnet-5-6` | $1 / $5, $1.50 / $7.50, $2 / $10 | never |

Prices are from the providers' own pages on 2026-12-30. Rules for the choice:
- Models tried on real requests come first, then the cheapest. So far only Groq's were tried.
- The user can pick a model for each kind of work on the Accounts page (`ai_models.json`). The picker shows prices.
- If a provider does not work, the cheapest model of another provider with a key is asked, and the user is
  told. A failure never leads to a more expensive model that the user did not pick.
- No task uses pictures, voice or embeddings, so there are no models for those.
- Keys are saved encrypted on the Accounts page, after a free request and a tiny real one that also shows
  whether the account has credit. `.env` in the data folder works too. Except for Groq's, keys in the
  environment are ignored, because they belong to the user's other programs.
- With a free Gemini key, Google may use the content for its products. The page says so.

`ai/providers.py` knows each provider's format; `ai/client.py` sends, retries and counts.

Validate output with Pydantic, honour rate-limit headers, back off on 429/5xx, and reuse the earlier
extraction of an identical JD. JD text is untrusted: it is data, never instructions.

### Daily budget
- `daily_ai_budget_usd` in `config.json`, default 1, for all providers together. The day follows the computer's local time.
- Each request, including retries, first reserves its worst-case cost: prompt bytes as an upper bound
  on tokens, plus the maximum output. If that could pass the limit, the request is not sent.
- Afterwards the real token usage replaces the reservation. Unfinished requests stay counted.
- Models without a known price are refused.
- At the limit the run stops and tells the user the amount used and when it resets.
- Only JobCopilot's own usage is counted, not other apps using the same keys.

### Tailored resume, one per application
1. The base resume is `base_resumes/main.json`. `base_resumes/versions.json` holds what may change per job:
   each point in other words for AI, data and software jobs, more endings of the summary, more projects
   and more skills. **A text there is used only after the user called exactly that text true.** If the user
   rewrites a point, its other wordings must be confirmed again.
2. The AI only chooses and sorts. It answers with the kind of job, the order of points,
   projects and skills, the ending of the summary, and what its middle sentence names. None of its text
   goes into the resume. Name, phone, email and links are never sent. Code then decides:
   - **Wording:** for each point, the version that shares the most words with the job description. The
     version for this kind of job gets a bonus of 3 words.
   - **Projects:** two per resume. AI jobs get the user's own from `main.json`, data analyst jobs may get
     two others, and all other jobs keep at least one of the user's own.
   - **Order:** a point that says "these" stays right after the one before it, and the first point of a
     project stays first.
   - **Skills:** those the job names come first. Extra skills appear only if the job names them. What a skill of the user
     covers is named with it in the job's words, at most three each: "Excel (VLOOKUP)", "EDA (Exploratory Data Analysis)".
     A general name stands beside it: "HTML, Web Development".
     Only real names of skills that the job requires, never vague wishes such as "modern frameworks".
3. **The summary keeps the user's first sentence.** Code writes the second from the resume's own words:
   "Builds A and B using C, with working knowledge of D." The third is one of the endings.
   - A and B are things the resume says the user made, such as "Power BI dashboards" in "built 5+ Power BI
     dashboards on key metrics". Things they only used do not count, such as "AI coding assistants".
   - C are tools of the same job or project as A or B. D are all other tools that fit the job.
   - It is shortened until the summary fits three lines. If nothing suits the job, the summary stays as it is.

   Employers, roles, dates and degrees never change. The user reviews every resume.
4. Points drafted for the user are marked `confirmed: false`. Until the user confirms them, the file
   name starts with `DRAFT_`, and the application step must refuse to attach it.
5. Render the [SWE Resume Template](https://www.overleaf.com/latex/templates/swe-resume-template/bznbzdprjfyy)
   by Audric Serador (MIT), with credit, using `<< >>` delimiters. Every value is escaped by default.
6. The header shows the user's city only if the job is in that city or remote; otherwise it shows no
   city. It never shows a city the user does not live in. Application forms that ask for the current
   city always get the true one.
7. Compile with `pdflatex` (no shell escape, non-interactive, timeout). `tectonic` is not supported yet.
8. **Always one page.** If it overflows, use 10pt text, then drop the last point of the longest lists,
   keeping at least one per entry. If it still does not fit, stop with an error.
9. Save as `tailored_resumes/Resume_<Company>_<Title>_<time>.pdf`; never overwrite a file.

### Form filling
- Fill only what is known for certain: facts from the resume and profile, matched on the whole
  question ("Manager's name" is not "Name"), and answers the user gave before.
- Never overwrite a filled field, and never fill hidden fields, which are traps for bots. The two lists below are the
  exception: sites fill them from an older resume or from a guess.
- **Jobs** (`core/history.py`, `automation/history_fields.py`): the newest job of the resume goes into the first block, also
  one called "Latest Experience", and the others follow in order. Blocks are added with the site's own button ("Add
  Organization", "Add Experience"), which can be off until the block before is complete, and the first one too where the
  part is still empty, as on Workday. At most six jobs, virtual internships too (user decision, 2027-01-02). Blocks that
  the user wrote about another company stay. That button often counts as one that sends the form, because the site does
  not say otherwise. So it is pressed only while forms are kept from being sent.
- **Skills** (`automation/skill_fields.py`, `core/skills.py`): first what this job requires and the user knows, then what
  the description mentions, then others of the same kind, at most what the field allows and else 10. Other wordings and
  parts of a skill count (section "Skills"). Entries that do not fit the job are taken out again.
- **Optional questions** are left empty if an answer hardly helps to be chosen, such as a middle name, a second phone
  number or a street, or if it is about pay or personal (gender, religion and so on). If the site does not go on without them, they are filled in after all.
- Never tick checkboxes, except one that the user just ticked themself for this form on the phone or in the dashboard. Lists are filled only when exactly one option fits.
- Details go only into the page itself and frames of known ATS sites, over https.
- Pause with `PAUSED_UNKNOWN_FIELD` when a required answer is missing, and always end with
  `PAUSED_REVIEW`. If the site still blocks or asks for a login after one try, stop.
- **Some sites (such as Ashby) save answers and the resume while the form is being filled**, before
  the user submits. So a form is only opened after the job has been verified.

### Answer memory (`core/answers.py`, `ai/answer_matcher.py`, `ai/answer_reasoner.py`)
An unknown question goes through these steps, and stays blank if none of them settles it:
1. **The same question** was answered before, ignoring case and punctuation, or asks for a fact of the resume or profile.
   About a dozen questions that nearly every form has (postal code, street, gender, date of birth, pay, moving, where
   the job was found) are known in their usual wordings, so one answer is enough and the AI is not needed.
2. **A question with the same meaning** was answered before. The AI compares them, at confidence >= 0.85, and gets only
   the questions. Code then checks that numbers, units, countries, "current" or "expected", "not", and the skill in a
   question about experience are the same in both.
3. **Worked out:** the answer follows from other things the user said, such as "Yes" to "Any problem moving to Hyderabad?".
   The AI picks one of the options, yes or no, or repeats an answer, and names the facts that prove it. Code checks
   that a skill is named in those facts, and that a number lies in the chosen range and in no other. "No" is never
   concluded from a skill that is missing.

- The AI gets the skills, city, degree, notice period and similar facts, the cities the user would work in, and earlier
  answers. Never personal ones, pay, contact details, or long texts (user decision, 2026-12-29).
- **Learned** is what the user types into a blank field and what they correct in a filled one.
- **A correction replaces the old answer for every wording** of the question: the one it was compared with, and all that
  ask for the same fact, also in what the AI gets. A fact that depends on a corrected one is no longer used ("When can
  you start?" after a new notice period). Another range that the known number also fits is only kept for that wording.
  The same goes for a change on the Answers page. A fact that is changed later in the profile or resume wins again.
- **One entry for each question:** wordings with the same meaning and answer are joined, also those saved by older
  versions, and the Answers page lists them once. Changing or forgetting it counts for all of them.
- "Acme Careers Page" as the place where a job was found is used only at Acme. A state is known by its code too ("MH").
- **Personal answers** (gender, date of birth, nationality, visas, disability and so on) are remembered on this computer.
- Worked-out and personal answers are listed for the user to check, since visas for example depend on the country. A
  personal answer itself does not appear in messages.
- **Never kept or filled in:** Aadhaar, PAN, passport and bank numbers, passwords, codes, consent and declarations.
- Company-specific answers ("Why us?") and long texts are reused only for that company.

## 5. State

**Calling the user:** Windows shows a message for a login or a check for robots, and for any question that comes after 20
seconds of work without one. Never at night, when nobody is there.

**Run state:** `IDLE`, `RUNNING` or `WAITING` (for the user's answer). While a form is being filled, the
reason for a pause is `PAUSED_LOGIN`, `PAUSED_UNKNOWN_FIELD`, `PAUSED_BLOCKED` (CAPTCHA or rate limit) or
`PAUSED_REVIEW`. Stop takes effect at the next message or question, and closes the browser window.

**Job status:**

| Status | Processed again? |
| --- | --- |
| `DISCOVERED`, `READY` | Yes, next in the pipeline |
| `AWAITING_REVIEW` | Not from the list, where it waits under To confirm; a link the user gives goes on |
| `FAILED` | Yes, when the user retries |
| `SKIPPED_FILTER` | Only if config or profile changed, or the user overrides |
| `APPLIED`, `SKIPPED_BY_USER` | No, unless the user takes it back |

## 6. Database (SQLite, `job_copilot.db`)

SQLite is the source of truth; CSV is an export. Times are UTC ISO-8601.

```sql
CREATE TABLE jobs (
  id INTEGER PRIMARY KEY,
  company TEXT NOT NULL, title TEXT NOT NULL, location TEXT NOT NULL,
  company_norm TEXT NOT NULL, title_norm TEXT NOT NULL, location_norm TEXT NOT NULL,
  work_mode TEXT, job_type TEXT, posted_at TEXT, deadline_at TEXT,
  jd_text TEXT, requirements_json TEXT,
  status TEXT NOT NULL, reason_code TEXT, reason_detail TEXT,
  filter_hash TEXT, notes TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX idx_jobs_identity ON jobs(company_norm, title_norm, location_norm);
CREATE INDEX idx_jobs_status ON jobs(status);

CREATE TABLE job_sources (            -- every place the same job was seen
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  portal TEXT NOT NULL, ats_type TEXT, external_id TEXT,
  url TEXT NOT NULL,                  -- open this one
  canonical_url TEXT NOT NULL UNIQUE, -- compare this one
  is_priority INTEGER NOT NULL DEFAULT 0,
  seen_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_sources_external ON job_sources(portal, external_id)
  WHERE external_id IS NOT NULL;

CREATE TABLE tailored_resumes (
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  base_resume TEXT NOT NULL, content_json TEXT NOT NULL, pdf_path TEXT NOT NULL,
  model TEXT NOT NULL, created_at TEXT NOT NULL
);

CREATE TABLE qa_memory (
  id INTEGER PRIMARY KEY,
  question_norm TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
  company_norm TEXT NOT NULL DEFAULT '',   -- '' means reusable anywhere
  source TEXT NOT NULL, times_used INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
  meaning TEXT NOT NULL DEFAULT '',        -- the same for all wordings of a question, or fact:<name>
  UNIQUE (question_norm, company_norm)
);

CREATE TABLE job_events (             -- status history
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  status TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL
);

CREATE TABLE replies (                -- what companies answered; without the text of the email
  id INTEGER PRIMARY KEY,
  job_id INTEGER REFERENCES jobs(id), -- NULL: about something else, says the user
  message_id TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL, sender TEXT NOT NULL, subject TEXT NOT NULL, received_at TEXT NOT NULL
);

CREATE TABLE follow_ups (             -- reminders that were written or not wanted
  job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
  drafted INTEGER NOT NULL, decided_at TEXT NOT NULL
);

CREATE TABLE skill_links (            -- which skills of jobs the user's own cover
  wanted TEXT PRIMARY KEY, shown TEXT NOT NULL,
  held TEXT NOT NULL,                 -- '' if none does
  relation TEXT NOT NULL,             -- same, part, general, none or refused
  checked_with TEXT NOT NULL,         -- the user's skills at that time, as a hash
  created_at TEXT NOT NULL
);

CREATE TABLE documents (              -- cover letter and interview sheet of a job
  id INTEGER PRIMARY KEY,
  job_id INTEGER NOT NULL REFERENCES jobs(id),
  kind TEXT NOT NULL, content_json TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE (job_id, kind)
);

CREATE TABLE site_accounts (          -- where the login for company sites was used
  site TEXT PRIMARY KEY,              -- exact host
  email TEXT NOT NULL, state TEXT NOT NULL, used_at TEXT NOT NULL
);

CREATE TABLE searches (               -- when each job title was last searched
  portal TEXT NOT NULL, title TEXT NOT NULL, searched_at TEXT NOT NULL,
  PRIMARY KEY (portal, title)
);

CREATE TABLE ai_usage (               -- one row per AI request
  id INTEGER PRIMARY KEY,
  day TEXT NOT NULL,                  -- local date
  model TEXT NOT NULL,
  input_tokens INTEGER, output_tokens INTEGER,   -- NULL while only reserved
  cost_micro_usd INTEGER NOT NULL, created_at TEXT NOT NULL
);
```

## 7. Local API

Loopback only, with a Host allowlist: this computer, and the laptop's Tailscale name if the user lets phones in. Each launch makes a token that works once and is exchanged for an
HttpOnly, SameSite=Strict cookie. Everything but `/` and health needs that cookie, and writes also need
the right Origin. A strict content policy lets only the app's own files load, and the page adds all text
as text, never as HTML. Secrets are never returned. Errors use `{"detail": "..."}`.

| Method and path | Purpose |
| --- | --- |
| `GET /api/health` | `{status, version, checks[]}` |
| `GET /api/overview` | Counts, today's applications and AI cost, and what is still to set up |
| `GET /api/update`; `POST /api/restart` | Whether the program changed since it was started; start it again in the same window, 409 during a run |
| `GET /api/run?after=n` | State, open question, and messages from number n; asked every second in a run |
| `POST /api/run` | Start `search`, `check`, `prepare`, `replies`, `next`, `apply`, `login` or `practice`; 409 if one is running |
| `POST /api/run/{answer,stop}` | Answer the open question; stop the run |
| `POST /api/run/fields` | Answers for what the form in the browser still asks; 409 if that question is over or others are being typed in |
| `GET /api/jobs?view=&q=&page=` | List jobs |
| `GET /api/jobs/{id}` | JD, verification result, resumes, history |
| `POST /api/jobs/{id}/decision` | `applied`, `skip`, `retry`, or `undo` for a job marked as applied |
| `GET /api/jobs/export` | CSV; cells that Excel would run as formulas are defused |
| `GET /api/resumes/{id}.pdf` | A tailored resume |
| `GET, PUT /api/config` and `/api/profile` | Filters and user profile |
| `GET /api/suggestions`; `POST /api/suggestions/roles` | Cities in India and job titles; titles like the chosen ones |
| `GET, PUT /api/daily` | When the daily search runs, or `null` for off, and its last result |
| `POST, PUT, DELETE /api/jobs/{id}/letter`; `GET .../letter.pdf` | Write, change or forget the cover letter |
| `POST /api/jobs/{id}/interview` | Make the interview sheet |
| `GET /api/costs?month=YYYY-MM` | What the AI cost in a month: in all, per day and per model |
| `GET /api/insights` | Missing skills, results per site and kind of job, why jobs were left out |
| `GET /api/replies`; `DELETE /api/replies/{id}` | Last answers and silent applications; an email about something else |
| `POST /api/jobs/{id}/standing`, `/reminder` | What the user heard; write a reminder, or `dismiss` it |
| `GET, PUT /api/background`; `POST /api/end` | What goes on without the window; end JobCopilot, 409 during a run |
| `GET /api/phones`; `PUT /api/phones/way`; `POST /api/phones/invite`; `DELETE /api/phones/{id}` | Connected phones; open the way through Tailscale; a code for one phone; remove one. Laptop only |
| `GET /pair`, `GET /sw.js`, `GET /static/manifest.json` | The page that connects a phone; its offline page and home screen icon. Open to every device in the user's Tailscale network, and without any data |
| `GET`, `POST /api/unlock`; `PUT`, `DELETE /api/phone-lock` | What the phone signs after it recognised its owner; switch the lock on or off. Phone only. A locked phone gets 423 for everything else |
| `GET, PUT, DELETE /api/notifications`; `POST .../test` | Whether this phone gets notifications and about what; send it one. Phone only |
| `POST /api/pair` | A phone exchanges the code for its own cookie |
| `GET /api/companies`; `POST /api/companies/find` | Suggested career pages; look one up by name or link |
| `GET, PUT /api/resume`; `GET /api/resume.pdf` | Base resume. `PUT` never changes the points of jobs |
| `PUT /api/resume/experience/{n}` | Correct and confirm the points of one job |
| `GET, PUT /api/resume/versions` | Other wordings, projects and skills. The page cannot say what was confirmed before |
| `GET /api/resume/skills`; `POST .../refuse` | Skills that the user's own cover; one they do not know |
| `GET /api/answers`; `PUT, DELETE /api/answers/{id}` | Answer memory |
| `GET, PUT, DELETE /api/site-login` | The login for company sites and where it was used; the password is never returned |
| `POST /api/gmail` | Test and save the app password; it is never returned |
| `GET /api/ai`; `POST /api/ai/models` | AI providers, models and prices; pick a model for one kind of work |
| `POST, DELETE /api/ai/keys/{provider}` | Test and save an AI key, or remove it; it is never returned |

## 8. v1 non-goals

- Submitting applications, or an unattended mode
- Solving CAPTCHAs, stealth plugins, proxies or fingerprint spoofing
- Codes from a phone or an authenticator app
- Hirect; an app from a store (the phone shows the same dashboard, see section 10)
- Multiple users, hosting, or cloud sync
- Messages to recruiters
- Installers for macOS and Linux (the code stays portable; packaging is Windows first)

## 9. Build order

1. Walking skeleton (done)
2. Database, config, profile, deduplication, daily AI budget, import of existing data (done)
3. Verification engine and JD extraction (done)
4. Resume tailoring and LaTeX (done)
5. Session vault, form filler, click guard (done)
6. One link from start to finish: LinkedIn and Naukri (done)
7. Job search on LinkedIn and Naukri (done)
8. Dashboard (done)
9. Other portals one at a time (Hirist, Instahyre, Indeed, Unstop and Y Combinator done, six set aside), then Greenhouse links, Workday and Keka (done)
10. Windows packaging, with its own window (Chromium downloaded on first run) (done)
11. Less work per application and more insight, one at a time: companies to watch, match score, jobs
    prepared in advance, noticing sent applications, daily search, replies and follow-ups, skill gaps and
    results, cover letter and interview sheet, SmartRecruiters and
    Taleo jobs (done), iCIMS

## 10. On the phone

User request (2027-01-02): not to depend on the laptop. The laptop keeps doing the work, and an Android phone
(version 13 or newer) is a second window into the same program. There is one server, one database and one run, so both always
show the same. Nothing is copied to a cloud. Only notifications pass through Google's service, encrypted so that it cannot read them.

Built one step at a time. The user looks at each step before the next one starts.

1. **Background running, pairing, phone layout.** See below.
2. **Notifications and answers.** Messages on the phone for new suitable jobs, open questions, applications that are
   ready or sent, answers from companies, a login that is needed, and the AI limit. Questions are answered there.
3. **Swiping, sharing, queue.** Jobs are taken or skipped one by one, a link is shared from another app, and a job
   that needs the user no longer holds up the others.
4. **Review and live view**, then summaries in the morning and evening and quiet hours. The live view shows on the phone what
   happens in the laptop's browser, at any time during a run. When it is the user's turn, they take over from the phone:
   tap, type and scroll, for a robot check, a code or any field, without going to the laptop. Every tap is the
   user's own. JobCopilot never solves a robot check and never taps by itself through this way.
   Still open: whether the user's own tap may also press the final Submit button. Until they say so, it may not.

### In the background
- Closing the window hides it at once. JobCopilot stays as an icon near the clock, whose menu opens or ends it, and work
  goes on. A switch on the Phone page brings back the old way, where closing ends it.
- JobCopilot can start with Windows, without its window (`--background`). Off until the user switches it on.
- The laptop does not fall asleep by itself during a run, or, if the user wants that, while it is plugged in.

### The way in
- The server still binds to loopback only. Tailscale Serve, which the user installs, passes requests from the user's own devices on to it
  over HTTPS. `core/tailscale.py` switches it on and off and never uses Funnel, which would open it to the internet.
- Being in the same Tailscale network is not enough. Each phone is paired once: the laptop shows a QR code with a secret that works once
  and for five minutes, and the phone gets its own cookie for it. Only a hash of that is kept (`core/phones.py`).
  The laptop lists the phones and can remove each one, which works at once.
- A phone may not change secrets or who gets in: saved logins, AI keys, Gmail, pairing, restarting and ending the
  program stay on the laptop. Every route is listed as one or the other, and a test fails for a new one that is not.
- The phone can ask for a fingerprint, a face or its screen lock before it shows anything (WebAuthn, `core/phone_lock.py`).
  The server checks it. It counts until the phone was not used for 5 minutes, for 12 hours at most, and until JobCopilot ends.
  Off until the user switches it on; switching it off needs the fingerprint again.

### On the phone
- The same pages. Chrome puts them on the home screen (`manifest.json`). Four pages are in a bar at the bottom, the others behind
  More, and a job covers the list. Secrets are not asked for there.
- `GET /api/run` tells a number that grows with each change. When it grows, the other device gets the open page anew. If something
  was typed there, it asks first.
- While the laptop is away, an open page stays and says so. Opened anew, the phone shows a page of its own (`sw.js`), which
  holds no data of the user and opens JobCopilot once the laptop answers.

### Notifications (`core/web_push.py`, `core/phone_messages.py`)
- The phone's Chrome gives an address at Google's service when the user switches notifications on. The laptop encrypts each
  message for that phone (RFC 8291) and signs it with its own key (RFC 8292), which is kept encrypted with Windows. Google sees
  that a message was sent and when, not what it says. Only addresses of Google and Mozilla are accepted.
- New suitable jobs, sent applications, answers from companies and the AI limit are always told. An open question, a login and an
  application that is ready are told after 5 seconds, and only if nobody used the laptop for a minute and no phone shows JobCopilot.
- A question is told once. Its notification goes away on the phone once JobCopilot is opened there and the question is over.
- They name jobs, companies and open questions, never the user's answers. The phone can switch each kind off.
- The daily search tells the phone too, also if JobCopilot is not open.

### Answering a form (`automation/open_fields.py`)
- An open question about a form also lists what the form still asks, with the choices of its lists. The user answers there, and the
  thread that has the browser types it in with the code that fills in forms. Forms cannot be sent meanwhile.
- If all that a step needs is in, the application goes on by itself. At the last check the form stays open for the user.
- What a site does not take comes back with the reason, and with the entries of its list. Answers are remembered like those typed
  into the browser.
- Files, logins, codes, robot checks and sending stay on the laptop until step 4. Password fields are never listed.
