# Status

Read at the start of every task. Update `Latest Changes` at the end.

## Current Focus

**The phone (SPEC.md, section 10), one step at a time.** Steps 1 and 2 are built and wait for the user to try them with
Tailscale and their phone. Do not start step 3 (swiping, sharing, queue) before they say so.

Step 11 of [SPEC.md](SPEC.md) is nearly done: twelve features the user approved on 2026-12-28, built one at a
time. Only iCIMS is missing, whose company pages could not be reached. The earlier steps are done. Of the 13 portals, seven are searched (LinkedIn,
Naukri, Hirist, Instahyre, Indeed, Unstop and Y Combinator) and six are set aside for the user to look at in
the end, because they add few suitable jobs. Greenhouse links, Workday and Keka are done too,
and JobCopilot can be built as a Windows program with its own window.

What is left is for the user: decide about the sites that were set aside, and try the parts under Known
Issues that need their accounts.
The user has accounts on Hirist, Instahyre, Indeed, Unstop and Y Combinator, with profiles filled in from the
general resume. They applied to the two jobs prepared on Hirist; the four on Instahyre wait until that site
lets them in. JobCopilot has their login on Unstop and Y Combinator too, but the forms that open there after
Apply were not seen yet. All three internships are on their Unstop profile (2026-12-29). Their login is saved on the
Accounts page, and with it the first account was created and the first application sent (2026-12-29). Next they try a
second company, where the emailed code and the end of the application should need nothing from them.

Suitable jobs of the last day or so, counted on Saturday, 2026-12-26, right after Christmas. On a normal
weekday there may be more, so count again before deciding:

| Site | Found |
| --- | --- |
| Cutshort | none in 24 hours, 1 in 72 hours |
| Weekday | none for 8 titles; most of its jobs arrive in batches some days late |
| Wellfound | 3 on 17 pages; cannot be sorted by date |
| Internshala | 1 to 3 for 6 topics |
| Unstop | none among the newest 180 jobs; built on 2026-12-28 at the user's request |
| Y Combinator | 25 jobs in India, the newest 11 days old; built on 2026-12-28 at the user's request |
| Indeed | 11 for 2 titles, first page only |
| Instahyre | 25 a day in the last 7 days, 21 a day in the last 14, without repeated posts |
| FoundIt | 20 of 31 for 2 titles on 2026-12-27, but 27 of the 31 were copies of LinkedIn jobs; it refuses a second search |
| Glassdoor | 4 of 26 for 1 title on 2026-12-27; 14 of the 15 jobs on Indeed's page were there too |

## Architecture Decisions

| Date | Decision | Why |
| --- | --- | --- |
| 2026-12-22 | SQLite is the source of truth; JSON/CSV are exports | Safe concurrent writes, real queries |
| 2027-01-02 | The phone shows the same dashboard through the user's own Tailscale network; no cloud and no app from a store | One program and one database, so both always show the same; logins stay on the laptop |
| 2027-01-02 | Closing the window hides it; JobCopilot goes on near the clock | User approved it; the phone needs it running |
| 2026-12-31 | Cookies are accepted as the last resort, the location shared only with a site that demands it | User decision |
| 2027-01-02 | Liquid glass only where things float above the page; tinted glass behind text | User wants the current look; clear glass is hard to read on |
| 2027-01-01 | As few questions as possible; the user stops a run instead of agreeing to each job | User request |
| 2026-12-22 | Click allowlist, not a submit-button blocklist | Unknown labels fail safe |
| 2026-12-22 | JD is verified against filters and profile; it wins over portal metadata | Portal cards are often wrong |
| 2026-12-22 | Optional fresher mode skips seniority-tagged titles | User requirement |
| 2026-12-22 | Dedupe on company + title + location, with dates telling reposts apart | Dates differ between portals |
| 2026-12-22 | Sessions encrypted; ATS sessions keyed by exact host | Tenants have separate accounts |
| 2026-12-22 | `openai/gpt-oss-20b` for matching, `gpt-oss-120b` for tailoring | Cheap, strict JSON output |
| 2026-12-30 | Four AI providers with a model per kind of work; expensive models only if the user picks them | User request; they pay for it, so cost comes first |
| 2026-12-24 | 13 portals, with Indeed; Hirect dropped | User decision |
| 2026-12-22 | AI spend capped at $1/day by reserving worst-case cost first | User requirement; safe with parallel calls and crashes |
| 2026-12-22 | AI must quote the JD; code drops unsupported claims and makes the decision | An AI mistake must not skip a good job |
| 2026-12-22 | Full-time years are stored apart from total years | Internships meet minimums but still count as fresher |
| 2026-12-22 | Resume header omits the city when the job is in another city | User decision; truthful, and avoids a location mismatch |
| 2026-12-23 | Playwright's sync API in its own thread, not asyncio | Simpler; one application at a time |
| 2026-12-23 | Buttons are judged by wording and by whether they submit a form | Lever's submit is a plain button; Ashby's upload is a submit button |
| 2026-12-23 | Playwright pinned to 1.64 | Matches the Chromium already installed |
| 2026-12-23 | LinkedIn and Naukri before Greenhouse, Lever and Ashby | User decision; they have accounts there |
| 2026-12-23 | Jobs are read from schema.org `JobPosting` data first | One reader for many sites; survives redesigns |
| 2026-12-23 | JobCopilot never presses Apply on a portal | On Naukri it can submit at once |
| 2026-12-24 | Portal jobs over 24 hours old (2 days before) are always skipped; dates on company sites are ignored | User decision |
| 2026-12-23 | At most 5 applications started per portal and day | User agreed to go slowly; protects their accounts |
| 2026-12-29 | 50 a day on LinkedIn and Naukri, 5 elsewhere | User decision; 50 is what Naukri's FAQ is quoted with and what most LinkedIn users report |
| 2026-12-23 | Emails go to Gmail's drafts over IMAP, never SMTP | The user sends; drafts can carry the attachment |
| 2026-12-23 | One search per job title, a few per run, no paging | Few visits; Naukri ignores its filters for combined titles |
| 2026-12-23 | Search saves only jobs that pass the free checks; `--next` reads each description | Few visits, and AI is paid only for likely jobs |
| 2026-12-23 | The Gmail app password is saved encrypted by `--gmail` | Safer than plain text in `.env` |
| 2026-12-24 | The dashboard asks for news every second instead of using an event stream | Simpler, survives reloads |
| 2026-12-24 | The dashboard opens in the system browser until packaging | No new dependency yet |
| 2026-12-27 | Own window with pywebview; one folder built with PyInstaller | Uses the Edge parts Windows already has; a folder starts faster than a single file |
| 2026-12-24 | Pay is read by code, not AI | One more AI field made half of the requests fail |
| 2026-12-24 | AI only links a form question to a saved one; code checks the details | A wrong match would give a wrong answer |
| 2026-12-24 | Sites that show their search to visitors are searched without the login | Spares the user's account; same page for everyone |
| 2026-12-24 | After an update the user presses Restart; it never happens by itself | It could lose unsaved text or a run |
| 2026-12-25 | For a resume the AI only chooses and sorts; it writes none of the text | A check of words let false claims through, such as "3 backend services" for "3 AI features" |
| 2026-12-25 | Resumes change per job by picking among wordings, projects and skills the user confirmed | User wants resumes that sound like the JD, with nothing they have not done |
| 2026-12-26 | A site with very few suitable jobs is set aside until the end; count its jobs before building it | User decision |
| 2026-12-28 | Twelve new features, among them a daily search, cover letters and interview sheets, which were non-goals before | User decision; submitting and sending stay with the user |
| 2026-12-28 | Watched companies are read from the public data of four job boards, never by reading pages | Made for programs, needs no browser, and has the full text at once |
| 2026-12-22 | Duplicates become extra sources of one job, so no `SKIPPED_DUPLICATE` status | One record per real job |
| 2026-12-29 | One login for all sites, typed by JobCopilot, with new accounts and emailed codes | User decision; waiting at every company's login took too long |
| 2026-12-29 | Personal answers are remembered, and earlier answers are sent to the AI, except personal ones, pay and contact details | User asked for answers by meaning, not only by wording |
| 2026-12-29 | Checks for robots stay with the user | Solving them is evasion, and it risks the user's accounts |

## Known Issues / Tech Debt

- **The saved login was used on five real sites so far:** a Workday, where the account was created, Accenture's
  Microsoft login, where the user still had to type the emailed code (changed since, and tested only on a page built
  like it), and American Express and Oracle itself (both Oracle) and Virtusa (Phenom), where the emailed code was entered. Read-only,
  the real login pages of LinkedIn, Naukri, Unstop, Indeed and Y Combinator and the sign-up page of Oracle are
  recognised, with their buttons. Unstop shows its
  button only after typing, so that one was not seen. Hirist's login opens over its home page and is not recognised;
  there, the user logs in by hand.
- **Whether an application was sent is not certain on every site.** Real pages after sending were seen on few sites,
  so most wordings come from experience with such pages. If JobCopilot sees nothing, the user is asked as before.
- "How did you hear about us?" is remembered for every company, whichever site the job was found on, so the user has to
  check it.
- **One password for every site** means that a leak at one of them opens the others. The user decided so on 2026-12-29 and
  was told that Gmail needs another one.
- Naukri, Hirist and Unstop show only the day of posting, so there a job from yesterday counts as within 24 hours. It can
  be up to 47 hours old. LinkedIn shows hours, so there the limit is exact.
- **Indeed checks for robots often:** on 2026-12-26 mostly from the second page on, and after about 15 visits
  in half an hour on the first one too. Sometimes the check ends by itself. If not, the user does it in the
  window; whether Indeed then lets the browser go on is not tested. Neither are logging in, filling its
  application form, and opening a job from a link outside a search.
- The first sentence of the summary never changes (user decision), so for a data analyst job it still starts
  with "AI software engineer".
- In the second sentence, the tools after "using" come from the same job or project as the things built, but
  not always from the same piece of work.
- Resumes sound like a job only as far as the confirmed wordings allow: at most four per point.
- Only `pdflatex` is supported, not `tectonic`.
- Not confirmed: that Groq counts reasoning tokens within `max_completion_tokens`. If it does not, one
  request could pass the daily limit by a fraction of a cent.
- Groq's docs conflict on limits for paid accounts (one table: 100 requests/day, 8K tokens/minute).
- The $1 limit cannot see spending by other apps on the same keys.
- OpenAI, Anthropic and Gemini are built from their documentation and tested with made-up replies, not yet with a
  real key. Saving a key makes a tiny real request, which shows at once whether it works.
- Title matching is by words only; there is no AI check for equivalent titles.
- Pay is found by wording, so an unusual way of writing it is missed. Such jobs are kept.
- Existing data in `~/.job-copilot` predates this repo. Import only reads it.
  The 40 imported entries are failed LinkedIn links with no company or title.
- Cookies saved there by the earlier tool are not encrypted, and this app does not use them.
  The user can delete them after logging in again with `--login`.
- Filling can send data before the user submits: Ashby saves each answer and the resume at once.
- `--fill` does not check the job first; `--apply` does.
- **Not tested on the real site:** replacing the resume in a Naukri profile.
- **Indeed's form was not seen.** After two visits within minutes (2026-12-29) Indeed asked for a check for robots,
  which is left to the user. Reading the job and making its resume worked.
- Some companies' systems turn away browsers that a program runs (Darwinbox, seen on 2026-12-29). JobCopilot stops
  there, and the user applies in their own browser.
- If LinkedIn or Naukri change how they give the company's address, the user is asked to press Apply instead.
- The user has connected Gmail. Looking for answers works there, but no company had answered yet (2026-12-28).
  Not tested there: saving a draft.
- The Restart button does not install new dependencies. After an update that adds one, close JobCopilot and
  start it with `uv run job-copilot`.
- The Windows program is not signed, so Windows may warn about it on another computer. It must be built again
  after a change to the code. It was not tried with the user's real logins, nor on a computer without MiKTeX.
- LinkedIn's search is read in its new "AI-powered" layout only. If the user is moved back to the old
  one, or a site changes its cards, the search reports "no results".
- A first resume must still be made as a file, and job entries can only be added there. The AI models are
  set in `.env`.
- A run that is reading a slow page stops only when that page has loaded.
- LinkedIn does not show the needed experience in its results, so such jobs are ruled out by `--next`.
- **Emails and letters are written by the AI**, and their check compares words, not meaning. It notices a skill
  named with the wrong company, but not "3 backend services" for "3 AI features". The user reads each one.
- **SmartRecruiters and Taleo forms were not seen**, only what comes before them: a slider check on SmartRecruiters
  (again on 2026-12-30),
  a login or "Apply as Guest" on Taleo. The slider is left to the user.
- Greenhouse jobs on its European server (`eu.greenhouse.io`) are not read; its interface was not found.
- **Workday:** its first page was filled in at an employer that needs no account (Clio, 2026-12-30, made-up applicant,
  a draft that was never submitted). "How did you hear about us?", the type of phone and the lists of jobs and schools are
  left to the user. After about ten visits in an hour Workday asked for a check for robots.
- **Left to the user on real forms:** a cookie notice that wipes the form until it is answered (Channable, not tried
  since pop-ups are cleared), and forms in other languages than English.
- A login saved for a Workday employer is used when the link itself leads there, not when Apply on LinkedIn
  or another portal opens it.
- **Company logins were followed on the real pages up to the last button of the sign-up** (2026-12-29), with nothing
  typed: Workday (Fractal, Fidelity), Oracle (American Express), SuccessFactors (Black & Veatch), Taleo (Optum),
  Microsoft (Accenture) and Eightfold (Qualcomm). What each shows after that button was not seen.
- A "Continue" button that sends the application by script, without a form, would pass the click
  guard. None is known.
- Google may refuse sign-in in an automated browser. Log in with email and password instead.
- Not tested: a site's own "Are you sure?" box while the user submits.
- `gpt-oss-20b` answered about half of all requests with nothing once the JD schema got one more field.
  Test any change to `Requirements` or its instructions with repeated real requests.
- **Hirist, Instahyre and Cutshort were only tried without an account.** Not tested: their logins in the
  app. They are assumed to send the resume saved in the user's profile there, so the user is told to check
  that. The user has applied on Hirist in their own browser, where the job then shows "Applied".
- **Unstop and Y Combinator were tried with the user's login up to the Apply button** (2026-12-28). Not seen yet: what
  follows after the user presses Quick Apply or Apply, and whether a sent application is noticed there. Few jobs pass
  the age limit: the newest on Y Combinator's page for India was 12 days old.
- **Cutshort is set aside** (user decision): it lists about 30 new jobs a day, and few suit the user. Its list
  can also be over a day old. On 2026-12-26 it still showed the copy made the day before, so with the 24-hour
  limit nothing was left. The search then says how old the list is.
- Instahyre sends the user back to its profile setup from every job page while they are logged in, although
  it saved all four steps without an error (2026-12-26, tried twice; logging in again did not help). Its own
  data says the setup was completed in August, so only its support can tell. Until then they cannot apply there.
- The same description can be read a little differently each time, so a job near the skill limit may pass once
  and not the next time. The first reading is kept.
- Instahyre's dates rely on job numbers rising with time. That held for all 14 jobs compared. `--next` checks
  the real date again.
- Only the first 20 results per title are read on Instahyre, which cannot sort by date. So most new jobs are
  missed: on 2026-12-26 the first pages of all 16 titles held 13 of the 31 suitable jobs. The page after the
  first opens only with its own buttons, not through the address. The site answered 429 after about 200 pages
  in 15 minutes.
- Hirist can only be asked for the last 3 days, so most of its results are then dropped by the age limit.
- On Indeed and the sites without a search, the user says when they are logged in. FoundIt and Glassdoor
  refused a background browser on 2026-12-25, but open in a visible window.
- Saved logins work on Windows only.
- Model prices are fixed in `core/ai_models.py`; update them if a provider changes its prices. Google may end
  `gemini-3.1-flash-lite` from 2027-05-07 on.
- Portal terms restrict automation, so accounts carry some risk of restriction.
- `.env` deny rules cover Claude's file tools, not every script that could open the file.

## Latest Changes

- 2027-01-02: **Phone, step 2 is built: notifications and answers.** Seven kinds of notifications, each with its own switch on the phone
  (SPEC.md, section 10), and what a form still asks can be answered on the phone or in the dashboard (`automation/open_fields.py`).
  A test message went through Google's real service to a desktop Chrome, which showed it. Not tried yet: a real phone. Answers from
  companies are only noticed when Gmail is read: in the daily search, before applying, and with "Check my mail".
- 2027-01-02: **Phone, step 1 is built: pairing, the way through Tailscale, the layout, the home screen icon and the lock.**
  Tested with a real Chromium at phone size over HTTPS, under a made-up Tailscale name and with a virtual fingerprint reader. Not tried
  yet: a real phone and the real Tailscale, which the user installs.
  [PROJECT_LOG.md](PROJECT_LOG.md) now lists all features and changes in plain words.
- 2027-01-02: **Phone, step 1a: JobCopilot goes on without its window.** An icon near the clock opens or ends it; it can start with
  Windows, and it keeps the laptop awake during a run or while plugged in. The plan for the phone is in SPEC.md, section 10.
- 2027-01-02: **Starting JobCopilot a second time no longer freezes its window.** Since the new top bar, bringing the window to the
  front from another thread made both wait for each other for good.
- 2027-01-02: **First application sent at Accenture**, and JobCopilot recognised its confirmation by itself. Two faults of
  that run: a name corrected in the second or third job was learned as an answer for other forms (dates from a calendar
  were not seen, so those jobs did not count as jobs), and the user was called while a step was still being saved under a
  turning circle. Questions that a form shows more than once are not learned either. `login_steps.log` now tells how
  many jobs are in the form and what the user is asked for (questions only, never answers).
- 2027-01-02: **Slow pages.** A list that the site draws anew just before the click is read again; it ended the whole run
  before. Fields that come just after the filling are filled too. Both came up as tests that failed on a busy computer.
- 2027-01-02: **The bar at the top of the window is 40 pixels high, like a browser's** (user's request; Windows' own was 23
  in a full window and cannot be changed). `ui/top_bar.py` draws logo, name and the three buttons natively above the page, so
  they work while a dialog is open. Moving, double click, pulling the edges, the window menu and a taskbar that hides
  itself work as before. If it fails, the bar of Windows stays. The choice of layouts when the mouse rests on the
  Maximize button is gone; Win+Z and dragging to an edge still arrange windows.
- 2027-01-02: **Accenture's "Please specify the name" is filled, so "Add Organization" works** (user's report). That field
  searches a list too, and JobCopilot emptied it when the company was not in there; the button stays off without the name.
  The name is now typed with real keys and stays. An entry saved as "Others" without a name counts as empty. Jobs the
  form did not take follow once the user completed the one above. A page that still shows a turning circle and no fields
  is waited for (20 s) before the user is asked. Checked on the real search box component; not yet behind Accenture's login.
- 2027-01-02: **Accenture's card "you agree that the information is complete, accurate" is confirmed by JobCopilot** (user's
  request), and no other agreement. Before the final submit the user still checks everything.
- 2027-01-02: **Closing the window asks nothing any more**, also while JobCopilot works (user's request). The work ends in the
  background, and a new start within those seconds waits for it.
- 2027-01-02: **Cards such as Accenture's "Complete Your Application!" need nobody any more, and all jobs are entered** (user's
  test at Accenture, where the login and its code worked). "Add Organization" was refused because it counts as a button that
  sends the form; it is now pressed while nothing can be sent. Virtual internships are entered too, and empty parts for jobs are
  opened. Tested on pages built after Accenture's public code, not behind its login. Workday's were not tried live yet.
- 2027-01-02: **New look of the whole dashboard** (user's request): liquid glass over a moving aurora, by night or by day, a
  floating bar instead of the list at the side, and pages that fill any window. The contrast of 623 texts was measured in both looks.
- 2027-01-02: **The window opens as large as the screen**, and **Full-time is chosen at first**. What the user ticks or unticks is
  kept. Settings from before, with no kind ticked, count as never chosen and get Full-time too.
- 2027-01-02: **Far fewer questions** (user's request: 90 to 95% without them). Gone are "Make a resume and apply?",
  "Continue with the next job?", "Apply anyway?", "Did you submit it earlier?", "Fill in side by side?", "Open the company's
  page?", "Prepare the email?" and "Did you send the email?". JobCopilot notices when the user has pressed Apply on a portal.
  What is left is listed in SPEC, "One link from start to finish". "I don't want this job" is a new answer at the final check.
- 2027-01-02: **Forms get the newest job and the skills this job asks for**, and optional questions that hardly help stay empty
  (user's test at Accenture, where an older internship and unsuitable skills were entered). Built after the public code of
  Accenture's page and tested on pages that imitate it. Workday's lists were built from what is known of them and not tried yet.
  Real forms of Quest Global, FlexTrade, Harman and Cisco were opened with made-up data. Cisco's emptied the email while it
  drew the form anew, so what a site loses is entered once more.
- 2027-01-01: **AI costs of a whole month**, day by day and per model, on a page of their own.
- 2027-01-01: **Skills that are part of the user's own count too**, such as VLOOKUP for Excel, in the check, and the resume names
  them if the job does. The AI is asked once per skill, and the user can refuse each on the Resume page.
- 2027-01-01: **An emailed code that clearly fits is entered without asking** (user's test at Accenture).
- 2026-12-31: **Questions that mean the same are one answer now** (user's request: "Pin Code" and "Postal Code" were listed
  twice). Common questions are known in their usual wordings without the AI, the others are compared by it as before.
  Two checks behind the AI were wrong: "House No." counted as "not", and "per year" as years of experience. With the
  real AI, 16 of 18 made-up pairs came out right, two were left open and none was wrong. "Medline Careers Page" as the
  place where a job was found had been saved for every company; such an answer now stays with its company.
- 2026-12-31: **The settings suggest Indian cities and similar roles**, while typing and as buttons. More old city names
  count as the same city ("Trivandrum" and "Thiruvananthapuram"), which the filter needs once those can be picked.
- 2026-12-31: **Medline's login works** (the user's third test): the account was recognised, the login typed and the form
  filled in.
- 2026-12-31: **The dashboard has a new look and simpler pages** (user's request; described in SPEC section 2). Today
  has one main button and a rising path with the number of jobs at each step, instead of the totals of all time. A job's
  match is a dial, the job sites are one list instead of a card each, and Accounts and Settings list their parts beside
  the page. Insights opens in under a second instead of five to ten, with the same numbers on the user's jobs, because
  texts that are compared again and again are cleaned up only once.
- 2026-12-31: **Cookie notices and other pop-ups are cleared before applying**, and the browser's question about the
  location is refused. Cookies are accepted only where a site offers nothing else (user's decision; before, never). On 16
  real career sites, 14 notices were refused or switched off in their settings, and Qualcomm's "I Understand" was pressed.
  Siemens's came later than the check waited, but was recognised. At Quest Global, Cisco and FlexTrade the way from the
  advert to the form was followed with it. No site that demands the location was found, so
  allowing it once was only tried on a made-up page.
- 2026-12-31: **Kinds of jobs can be ticked** on the Today page and in the settings: full-time, internship, contract,
  part-time, temporary, freelance. Only those are searched for, listed and prepared; none ticked means every kind. The
  database has a new column for it (version 8). Tried on 381 known jobs without a wrong hit, and on six real postings.
- 2026-12-31: **Workday's login and sign-up are told apart where a link leads from one to the other.** The user's second
  test at Medline got to the login form behind "Sign in with email", but an unseen "Submit" lies over its button, so the
  "Create Account" link below counted as the button: the login was typed and then the link pressed. No account was made,
  so no code or email came. Also: a bare "I Agree" on a sign-up counts as its terms if the form speaks of them, "Already
  have an account?" no longer means that there is one, a new account is logged in if the site asks for it, and the log
  and the user get to see why a site did not create an account. All four pages checked at Medline without typing.
- 2026-12-31: **A job that is clicked in the dashboard stays open.** The first job of a list opens by itself, and if its
  answer came after the click, it replaced the job that was clicked.
- 2026-12-31: **Pages that only offer ways to log in are recognised.** The user's test at Medline (Workday) stopped there:
  the page has no field yet, only "Sign in with Google", "with LinkedIn" and "with email", so it did not count as a
  login. The earlier check had pressed that button directly and missed this. Now the whole login path was followed on the
  real pages of Medline, Qualcomm, Accenture, Milestone (Taleo) and L&T, up to where the login would be typed.
- 2026-12-31: **Oracle's own careers site confirmed with the user's real login**, including the "Before you apply"
  notice: the code was found 6 seconds into the search and accepted. A whole application is no longer written to the
  login log as an "unknown page about a code".
- 2026-12-31: **Emailed code confirmed with the user's real login** at Virtusa (Phenom), the second system after Oracle.
  The code was found 6 seconds after the search for the email began and typed into six boxes, and the page went on.
  Before that JobCopilot waited 20 seconds too long after "Get OTP", most likely because of a countdown to the next
  code. Such a countdown no longer counts as a page that is still changing.
- 2026-12-31: **More company logins are found, tried on real pages without logging in.** Followed Apply at Oracle,
  L&T (PeopleStrong), Virtusa (Phenom), Medline (Workday), Accenture, Qualcomm (Eightfold), Harman (Avature) and
  Milestone (Taleo). New: "Register and Apply"; a notice after Apply ("Before you apply", "Please log in to apply") is
  passed; a form that begins with a code to the email address ("Get OTP") is recognised although later steps with an
  upload are already in the page; "Verify OTP" is pressed before "Next". Harman needs no login, and Taleo's arrow
  without words is left to the user. Still open: real logins there, which the user starts.
- 2026-12-31: **A pasted link to a company's own page is read directly** (`automation/job_page.py`): title, company and
  description, without other jobs listed below it. Tried at Honeywell, Oracle, Accenture, L&T and Harman.
- 2026-12-30: **Five conditions of the user to skip a job.** Closed, match below 50% (a setting), asks for more
  years than the user has (now also in the title), no description, or none of skills, experience, education and notice
  stated. Closed jobs are recognised by the words of each portal and by its "not found" page, and jobs read earlier
  are looked at again after 6 hours. Tried without a login on 15 real pages of 9 portals: 9 closed and 4 open ones
  were told apart, 2 were LinkedIn's error 429, which counts as neither. The words of Indeed, Glassdoor and Instahyre
  could not be seen on a closed job. On a copy of the user's list 7 of 25 suitable jobs drop out.
- 2026-12-30: **Company sites that block the visit no longer hold up JobCopilot.** BairesDev's page answers "Sorry, you
  have been blocked" (Cloudflare, error 403), also to an empty browser. JobCopilot took it for a check that the user can
  pass and waited without end. Such a page now ends the application like a closed job: marked `FAILED` with the site's
  words, window closed, next job. A real check is waited for, but at most 3 minutes if nothing was filled in yet.
- 2026-12-30: **Emailed code confirmed with the user's real login** at American Express (Oracle). The email was found 6
  seconds after the search began, the code was accepted, the user submitted, and the sent application was recognised by
  its page. Still to try the same way: other login systems. Asking 22 Workday job lists at once led to error 429 for this
  network, so read them one at a time.
- 2026-12-30: **An email with a login code no longer counts as a confirmation.** American Express's code email starts
  with "Thank you for your interest in working at", so the job was marked as applied when the window was closed.
  Emails that ask who the user is are now ignored, and thanks for the interest alone prove nothing.
- 2026-12-30: **More AI providers.** OpenAI, Anthropic and Google Gemini can be used besides Groq. Each kind of work
  has its own model: automatically the cheapest one that was tried for it, or the one the user picks on the Accounts
  page, where prices are shown. If a provider does not work, a cheap model of another one steps in. All share the
  daily limit. With only a Groq key nothing changes; two real runs with made-up data cost $0.0009 together.
- 2026-12-30: **Jobs are judged by what the company itself asks for.** The user found jobs in the lists that ask for
  far more years and skills than they have. Reasons: a search listed jobs whose description nobody had read (all 160),
  only the portal's text was checked if a company takes applications itself, and "To confirm" did not say that a job
  had failed the check before the user answered "Apply anyway?" with yes. Now the company's own page is read too, only
  read and suitable jobs are Waiting, the others are "Not checked", and "To confirm" shows the reason. Tried on 16
  real postings of 15 companies (Oracle, SuccessFactors, Avature, Teamtailor, Recruitee, Amazon and others): nine
  descriptions read, seven closed jobs recognised. iCIMS could not be reached from this network.
- 2026-12-30: **Emailed codes at Oracle**, as at American Express. A cookie notice covered the button, the six boxes
  were not recognised, and "Send new code" was pressed too early. `login_steps.log` in the data folder now records each
  step of a login, without the code, the password or the address.
- 2026-12-30: **Tried on real postings instead of made-up pages**, with a made-up applicant, no login, no AI and
  nothing submitted. About 150 real postings were opened, the oldest from April, and the forms of 57 companies were
  filled in (Greenhouse, Lever, Ashby, Workable, Recruitee, Rippling, Deel, Workday, Teamtailor and companies' own).
  No filled form was taken for a finished one. Fixed from that:
  - Closed jobs are now noticed too when a company shows its job system inside its own page, answers with its list of
    jobs, or words it differently ("No open roles right now", "404 | Acme").
  - More wordings of the button to the form ("Apply for Position"), and the one beside the heading if a page has two.
  - The country code beside a phone number was left at the employer's country. It is now the user's own.
  - Deel's hidden application, what is already chosen in Workday's lists, "Given Name(s)", chat windows.
  - A site that checks for robots no longer ends the whole run. After 3 minutes without an answer its jobs are left for
    later, and the other sites go on.
- 2026-12-30: **JobCopilot notices by itself how an application ends.** Sent ones are marked as applied. Closed jobs,
  refused applications and broken sites are marked "Closed or failed" with the reason, and the next job follows without a
  question. It also looks for the company's confirmation in Gmail. Tried read-only on ten real pages (Greenhouse, Lever,
  Ashby, Workable, Workday, SmartRecruiters, Accenture): nine ended ones were recognised, the open one was left alone.
  None of 1,689 texts of open jobs was taken for a closed one.
- 2026-12-30: **Codes from Microsoft's logins**, as at Accenture. JobCopilot now presses "Send verification code", finds
  the email from Microsoft's shared address if it names the company, enters the code and continues.
- 2026-12-29: **First real account made by JobCopilot**, on a company's Workday, started by the user, and the application
  sent by them. From what they had to type there: state and field of study now come from the resume and profile, names
  match with and without accents, a short fact in a large box counts for every company, and a box that adds one skill
  after the other is left to the user each time.
- 2026-12-29: **Corrected answers replace the old ones everywhere.** What the user changes in a form, or on the Answers
  page, now counts for every wording of that question, and for facts such as the notice period too. JobCopilot says
  what it learned. New column `meaning` in `qa_memory` (database version 7), so older programs cannot open the
  database any more.
- 2026-12-29: **Finds the way to more company logins and sign-ups.** Tried on seven real systems (see Known Issues).
  New: Apply buttons that open a menu, pages that load again after cookies are declined, slow empty pages in between,
  "New User" and "Start Application" beside a login, a privacy statement in a window, an email address asked twice, and
  sign-ups that check the address first.
- 2026-12-29: **Logins that only take a phone number** call the user with a Windows message and wait.
- 2026-12-29: **Company forms filled better.** 16 real forms on Greenhouse, Lever and Ashby were filled with the user's
  data and the general resume; nothing was sent. New: Ashby's yes and no buttons, Lever's location search, ranges such
  as "1-3 years", waiting for a site that reads the resume, and more wordings that companies use. Every answer that was
  filled in was checked and right. Pay, consent, "How did you hear about us?" and texts in own words stay with the user.
- 2026-12-29: **Less waiting at checks for robots.** The check stays with the user, but Windows now shows a message when
  one needs them, or when a question comes up after JobCopilot worked alone for a while. Once the site lets the browser
  in, JobCopilot goes on without a press on Continue.
- 2026-12-29: **More answers without the user.** JobCopilot remembers personal answers too, on this computer only, learns
  from corrections, and works out answers to new questions from earlier ones. Those are listed for the user to check.
  With the real AI, 19 of 20 made-up questions came out right and one was left blank; none was wrong.
- 2026-12-29: **Logins without waiting for the user.** One email address and password, saved encrypted on the Accounts
  page, is used wherever a site asks for a login. If the user allowed it, JobCopilot creates missing accounts too. Codes
  and confirmation links come from the user's Gmail, only from emails of the site that asks. A site that refuses the
  login is not tried again. Tested with made-up logins on pages built like the real ones, and the real pages were
  only looked at.
- 2026-12-29: Up to 50 applications a day on LinkedIn and on Naukri instead of 5, and each site can have its own number on
  the Settings page. LinkedIn publishes no number; it also pauses accounts that apply very quickly.
- 2026-12-29: **From LinkedIn and Naukri to the end of a company's form.** JobCopilot opens the company's page itself,
  presses "Apply now" there until the form is open, fills in each step, and stops before the last button. Before, the
  user had to open the form. Where only the user can go on (a login, a code by email, an answer), it waits and then
  goes on by itself. Tried on three jobs from LinkedIn and five from Naukri, without sending
  anything: six forms were filled as far as they go without the user, one led to a login and one refused the browser.
- 2026-12-29: An Unstop job led to the company's form on Ashby, which was filled completely. Workday was tried up to its
  login, Oracle up to the code it sends by email, SmartRecruiters up to a slider check, and Unstop's own jobs,
  Hirist and Indeed up to Apply. JobCopilot now says that the slider is a check for robots.
- 2026-12-29: An address "that does not process resumes" is no longer taken for a way to apply. If a job has both an
  email address and a page at the company, the user can choose.
- 2026-12-29: Some next buttons cannot be recognised, or appear only after an upload (seen at MetLife). If the user
  presses one, JobCopilot now goes on with the next step, even if it took the step before for the last one. Tested with
  pages built like it, since "Continue" sends the resume there.
- 2026-12-29: LinkedIn's Easy Apply was tried on two real jobs up to "Submit application". Its new way to upload a resume
  and its yes/no questions were not recognised before.
- 2026-12-29: More answers are known: skills and current job title from the resume, start date without a notice period,
  and more wordings for years of experience, email and LinkedIn.
- 2026-12-29: Slow company pages get 40 seconds instead of 15, and pages that forward several times are waited for.
- 2026-12-28: "Continue applying" works after the age limit too: for an application that was already started, the user is
  asked instead of being turned away.
- 2026-12-28: Tried on real Unstop jobs with the user's login. For a job that Unstop only passes on (4 of 7 looked at),
  JobCopilot now offers the company's own page and fills in its form. It warns that Quick Apply can send at once. If the
  job is gone at the company, it says so. It no longer takes a sign-up for job alerts for the application form.
- 2026-12-28: Single sites can have their own age limit (`posted_within_hours_by_site`, also on the Settings page). The
  user chose 48 hours for Unstop and Y Combinator, 24 for all others. Counted right after Christmas: of 89 Unstop jobs
  none was under 48 hours old, 25 suitable ones were under 7 days; the newest on Y Combinator was 12 days old.
- 2026-12-28: A job for "2 to 4 years" that adds "people with 1 to 2 years will also be considered", or that freshers
  can apply, is no longer skipped. Code looks for such words, not the AI. Found on a real Hirist job.
- 2026-12-28: A missing or ended login no longer stops an application: JobCopilot offers to log in right there, saves
  the login and goes on with the job. `--prepare` and `--daily` still ask nothing.
- 2026-12-28: Some adverts on portals ask to apply on another page ("Apply here first: https://..."). JobCopilot now
  says so, shows the address, and opens and fills that page if the user chooses to. Seen on a real Y Combinator job.
- 2026-12-28: "Distinguished" counts as a senior word. Lists of senior words that were never changed get it too.
- 2026-12-28: The user's profiles on Unstop and Y Combinator are filled in from the general resume, and the one on
  Hirist has the current numbers and resume.
- 2026-12-28: Filled two real forms with the user's details, on Greenhouse and Lever, without submitting: resume,
  cover letter and known answers went in. Country, current employer, "What is your ...?" and cities in long
  lists are now answered too. Privacy notices, agreements and identity questions stay with the user.
- 2026-12-28: Tried with the user's real data: search on LinkedIn, Naukri, Hirist, Unstop, Y Combinator and Indeed, then
  12 jobs read, 5 resumes for $0.015. Jobs with an almost empty description now come last and get no resume in
  advance: they were 4 of the 5 best before.
- 2026-12-28: Jobs on SmartRecruiters and Taleo can be read, so `--apply` works with their links. Fields that a site
  builds as components are read too. SmartRecruiters shows a slider check before its form, and Taleo a login or
  "Apply as Guest": both are for the user. What comes after them was not seen, only tested on made-up pages. iCIMS
  could not be looked at: the addresses of its companies' pages did not exist that day.
- 2026-12-28: Emails and letters can no longer credit a company with a skill that was used elsewhere. The AI gets a
  second try with the reasons, so the plain version is needed less often (0 of 6 real jobs, before 2 of 3).
- 2026-12-28: Cover letters, filled in where a form asks for one, and interview sheets with likely questions and the
  resume points to talk about. Both on the Jobs page, or with `--letter` and `--interview`.
- 2026-12-28: The new Insights page shows missing skills, results per site and kind of job, and why jobs were left
  out.
- 2026-12-28: `--replies` finds answers from companies in Gmail (read-only, by fixed rules) and shows them per job.
  After a week without one, the dashboard offers to write a reminder into the drafts.
- 2026-12-28: Daily search: Windows starts `--daily` at a time from Settings. It searches, prepares the best jobs
  and shows a notification. Off by default. Only one run at a time now, also between dashboard and terminal.
- 2026-12-28: Jobs can be prepared in advance (`--prepare`, or Prepare resumes): checked and given a resume without
  questions. Forms on Greenhouse, Lever and Ashby are then filled side by side in several tabs. JobCopilot notices
  what was sent and marks it as applied, which the user can take back. One question less per application.
- 2026-12-28: Match score: waiting jobs are listed and offered with the best match first, with the reasons. It is
  worked out by code, without AI. "ReactJS" in a description now counts as React.
- 2026-12-28: Companies to watch: their own career pages are read with every search, and JobCopilot opens
  their forms itself. Tried live with the 26 suggested companies: 2,606 openings read, 6 suitable at first sight.
- 2026-12-28: Added Unstop and Y Combinator at the user's request: search, job pages and login. Tried on the
  real sites without an account: 61 jobs read on Unstop and 25 on Y Combinator. Titles that share a search
  page now need one visit. Remote jobs only for people in another country, such as "Remote (US)", are left out.
- 2026-12-28: Tried the newer sites live without an account: search on Hirist, Indeed, Unstop and Y Combinator,
  and one job page each on Greenhouse, Workday, Keka, Unstop and Y Combinator. Fixed what turned up: closed
  Unstop jobs looked open, an unfinished login on Unstop or Y Combinator could be saved, and Workday
  employers can leave their name out. Indeed checked for robots on the second title. Instahyre was left out.
- 2026-12-27: Step 10: the dashboard has its own window, a missing Chromium is downloaded, and
  `packaging/job_copilot.spec` builds `JobCopilot.exe`. Resumes are now shown inside the page. The program was
  tried on this computer with made-up data: start, second start, resume view, practice form, Stop, closing,
  and a first start that had to download Chromium (80 seconds).
- 2026-12-27: Added Keka: jobs are read from the page, closed jobs are reported, and the form is filled up to
  its captcha, which is left to the user. Tried on real pages of three employers without filling anything in.
  An answer that is too long for a field is now left to the user instead of being cut off.
- 2026-12-27: Added Workday: all places, remote or hybrid, the company's name without codes, one record per
  job however the link looks, dropdown buttons, and saved logins per employer. Reading was tried on
  Mastercard's real pages.
- 2026-12-27: Greenhouse jobs can be read, on its own site and on company sites. Tried with real jobs of
  HackerRank, MongoDB and Databricks. On Greenhouse's newer forms the resume is attached again: the field
  was taken for one called "Dropbox".
- 2026-12-27: Set FoundIt aside without building it. Nearly all its new jobs are copies that lead to LinkedIn,
  and it refused every second search, even 25 seconds later.
- 2026-12-27: Set Glassdoor aside without building it. For the same title and day it showed nearly the same jobs
  as Indeed, and it checked for robots from the second page on.
- 2026-12-27: Counted Instahyre's suitable jobs per day by title, seniority, place and 1 year of experience.
  Dates come from 69 opened job pages and the job numbers between them. No code changed.
- 2026-12-27: Added Indeed: search and job pages. Its search was tried on the real site: 15 jobs read with
  exact times, 5 of them suitable. When a site checks for robots, the user can now do the check in the window.
- 2026-12-27: Counted the jobs on the sites that are left, and set Weekday, Wellfound, Internshala, Unstop and
  Y Combinator aside without building them.
- 2026-12-26: Set Cutshort aside. It is no longer listed in the dashboard or searched with the other sites.
  `--search cutshort` still works.
- 2026-12-26: Added Cutshort: search, job pages and login. One visit reads the 50 newest jobs for all titles.
  Tried on the real site without an account. Results that ask for more years than the user has are now left
  out where a site shows them.
- 2026-12-26: Fewer good jobs are skipped by mistake. Examples of one thing ("AWS, Azure or GCP") count as one
  skill, and more names for the same skill are known ("PowerQuery", "GenAI", "NoSQL"). An AI Engineer job that
  had 13 of 33 skills now has 9 of 12. Checked on 18 real descriptions; all were read, 16 at the first try.
- 2026-12-26: When the AI's answer is broken, it is asked again with more reasoning: 10 of 10 tries worked,
  against 4 of 10 with only a higher temperature. A job it still cannot read is marked as failed, and
  `--next` goes on. Test postings ("at Test_Flipkart") are no longer offered.
- 2026-12-26: Brought the JobCopilot project in the user's resume up to date with the code: 4 portals searched,
  13 rules, 450+ tests, form filling. Update these numbers when more portals are done.
- 2026-12-26: Corrected the user's LinkedIn link, which came from their old resume. The profile links can now be
  edited on the Resume page, and in the PDF the icons in the header are part of the links. The email link was
  already right, but on the user's PC it goes to Chrome, which has to be allowed to open Gmail once.
- 2026-12-25: Switching pages quickly in the dashboard no longer draws a page twice, which could lose text just
  typed, and a slow page no longer replaces a newer one.
- 2026-12-25: The user confirmed all 68 texts for different jobs. The Accounts page now has a login for all 13
  sites, so the user can log in to the nine that are still to be built.
- 2026-12-25: Resumes now change with the job: the wording of the points, the end of the summary, the two
  projects and the skills. Everything comes from texts the user confirms once, on the Resume page or with
  `--confirm-points`. New texts were drafted from the user's points and public GitHub projects. Tried with
  real requests for nine kinds of jobs and one long job description; all fit on one page.
- 2026-12-25: The AI no longer writes any text for a resume. It sorts points, projects and skills and picks
  what one sentence of the summary names; code writes that sentence from what the resume says the user made.
  Before, some false claims passed the check. Tried with 28 real requests for seven kinds of jobs.
- 2026-12-24: The user confirmed all resume points, so applications are no longer held back by them.
- 2026-12-24: The dashboard notices when JobCopilot was updated while it was open, and offers a Restart button.
  A second start had only reopened the old page. Starting is 3.5 seconds faster, and Ctrl+C no longer
  prints an error. Tried with a real update and restart on a separate copy.
- 2026-12-24: The drafted resume points now have real numbers from the user. A tailored point must keep every
  number as written, so 5 cannot become 5+ or 5%. Tried with ten real requests.
- 2026-12-24: Added Instahyre, with posting dates worked out from job numbers. Hirist and Instahyre are now
  searched without a login. Tried with real searches on both sites.
- 2026-12-24: Added Hirist, now at `hirist.com`: search, job pages, login and duplicates that only show once
  the company is known. A job skipped on one site is not offered again from another. Tried on its real
  public pages without an account.
- 2026-12-24: Closed the gaps in steps 1 to 8 before starting step 9: minimum pay, saved answers found by
  meaning, everything in the resume and profile editable in the dashboard, the Groq key on the Accounts
  page, short titles such as "ML", and a clear message when JobCopilot is already open. Tried with real AI
  requests on made-up text.
- 2026-12-24: Added the dashboard: Today, Jobs, Resume, Answers, Accounts and Settings, with live messages
  and buttons for every question. The local API is protected by a one-time launch token, a cookie and an
  Origin check. `priority_urls` are now done first by `--next`. Tried in a real browser with made-up data,
  including the practice form from start to stop.
- 2026-12-24: The age limit is now in hours (`posted_within_hours`, 24 for the user) and posting times are
  stored exactly. Added Indeed to the portals. An experience requirement without a number is ignored, and
  titles such as "Data Scientist 2" count as senior. Tried with a real search on both sites.
- 2026-12-23: Added `--search`, `--next` and `--gmail`. A real search read 133 listings on LinkedIn and
  Naukri in about a minute and kept 70; one was then read and checked on Naukri. Nothing was applied to.
- 2026-12-23: Added the 2-day rule, a daily limit per portal, applications by email, the Naukri profile
  resume, neutral resume names and automatic login detection. Redesigned the practice form and added
  `--practice`. LinkedIn and Naukri jobs were read on the real sites while logged in.
- 2026-12-23: Added `--apply` for LinkedIn and Naukri links: reads and checks the job, skips earlier
  applications, tailors the resume, fills pop-up forms and tracks the result. Reading and checking
  tried on live public pages.
- 2026-12-23: Added `--login`, `--fill` and `--confirm-points`: visible browser, encrypted logins, form
  reader and filler, answer memory and click guard. Tried on real Greenhouse, Lever and Ashby forms
  with a made-up person and all sending blocked.
- 2026-12-23: Tailoring no longer overstates the user's role, shortens points or exceeds a three-line
  summary. The base resume now focuses on AI engineering.
- 2026-12-22: Added the base resume format, LaTeX template, strict one-page PDF, and AI tailoring with a
  grounding check (`--resume`, `--tailor`). Tested on a real job: about $0.002 each. Moved commands to
  `commands.py`.
- 2026-12-22: Confirmed JD checking with the real Groq API on two job descriptions (about $0.0003 and
  7 seconds each). `--verify` now shows what the AI read; skills in the role summary are now included,
  and a location the AI gives without a quote is kept if the JD names it.
- 2026-12-22: Decided the resume location rule; simplified the instructions for trying `--verify`.
- 2026-12-22: Added the Groq client, JD reader, filters (including fresher mode) and verifier, plus
  `--verify` to check one JD from a file or the clipboard.
- 2026-12-22: Added the SQLite database, deduplication, config and profile, the daily AI budget, and
  `--init` / `--status`, including import of earlier applications.
- 2026-12-22: Added the walking skeleton: `--check`, `GET /api/health`, smoke test.
- 2026-12-22: Added CLAUDE.md, two skills, `.env` deny rules and the ruff/mypy Stop hook.
- 2026-12-22: Wrote the v1 spec and this status file.
