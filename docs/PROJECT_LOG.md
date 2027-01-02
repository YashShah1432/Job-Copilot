# Project log

Everything JobCopilot can do, and what changed when, in plain words. The newest day comes first.
How it is built is in [SPEC.md](SPEC.md); what is open or being worked on is in [STATUS.md](STATUS.md).

After each finished piece of work, add one line under today's date. If it is a new feature, add it to the list
of features too.

## What it can do

**Find jobs**
- Searches LinkedIn, Naukri, Hirist, Instahyre, Indeed, Unstop and Y Combinator for the chosen roles and cities.
- Watches the career pages of chosen companies.
- Windows can run the search every day by itself.
- Reads a job from any pasted link, also on the company's own page.
- Shows a job once, even if several sites have it.
- Leaves out old, closed, senior, test and unsuitable jobs, and says why.

**Check jobs**
- Reads the whole description and compares it with the profile, skills, cities, pay and experience.
- Shows how well each job fits, and starts with the best one.
- Counts skills that are part of the user's own, such as VLOOKUP for Excel.

**Resume and letters**
- Makes a one-page resume for each job from texts the user confirmed. It never makes anything up.
- Writes cover letters, application emails (as drafts only) and interview sheets.

**Apply**
- Goes from the job link to the company's form, logs in or signs up with the saved login, and enters the code sent by email.
- Fills in forms, with all jobs, education, skills and the resume.
- Remembers answers, and knows when two questions mean the same.
- Closes cookie notices and pop-ups, and never shares the location unless a site demands it.
- Notices when an application was sent, closed or failed.
- **The user checks everything and submits.** Robot checks, phone codes and government IDs stay with the user too.

**Follow up**
- Finds answers from companies in Gmail and shows them next to the job.
- Writes reminders for applications nobody answered.
- Shows which skills are missing most often, and which sites lead to answers.

**Costs and safety**
- Stays within $1 of AI a day. Uses the cheapest tested model for each kind of work, from four providers.
- Shows the cost of each month, day by day.
- Logins and keys are encrypted on the laptop.

**Window**
- A Windows program with its own window, by night or by day.
- Goes on near the clock when its window is closed. It can start with Windows and keep the laptop awake.

**Phone** (Android 13 or newer; being built step by step)
- Shows the same JobCopilot on the phone, through the user's own private Tailscale network.
- A phone is connected once with a code on the laptop, and can be removed there at any time.
- Can be put on the home screen, and locked with a fingerprint, a face or the screen lock.
- What is changed on one device shows on the other within seconds.
- Says so when the laptop is away, and comes back by itself.
- Gets notifications: new jobs that suit, a question, an application that is ready or sent, a login that is needed,
  an interview or test, other answers from companies, and the AI limit. Each kind can be switched off.
- Answers what a form still asks. JobCopilot types it into the form on the laptop and remembers it.
- Still to come:
  1. Swiping through jobs, sharing a link to JobCopilot, and a queue that goes on while a job waits for the user.
  2. Reviewing an application and seeing the laptop's browser live, with taking over by tap and typing, also for
     robot checks. Then summaries and quiet hours.

## What changed

### 2027-01-02
- New: notifications on the phone, with a switch for each kind. Questions come only if nobody has used the laptop for a
  minute and JobCopilot is not open on the phone.
- New: questions that a form still asks can be answered on the phone or in the dashboard, without going to the browser window.
- New: JobCopilot on the phone, first step: connecting a phone, a layout for small screens, an icon for the home
  screen, a lock with fingerprint or face, and a page for when the laptop is away.
- New: it goes on near the clock after its window is closed, starts with Windows if wanted, and keeps the laptop awake
  while it works.
- New: this log.
- New: the AI costs of a whole month on a page of their own.
- New look: liquid glass, by night or by day, in a window as large as the screen with a higher bar at the top.
- Better: far fewer questions. Most runs need the user only at the end.
- Better: all jobs are entered in a form, also at Accenture, and its message cards are passed.
- Fixed: starting JobCopilot a second time froze its window.
- Fixed: a corrected company name was learned as an answer for other forms.
- First application sent at Accenture, and JobCopilot noticed it by itself.

### 2027-01-01
- New: suggestions for Indian cities and similar roles in the settings.
- New: skills that are part of the user's own count, and the resume names them if the job does.
- Better: one answer for questions that mean the same, such as pin code and postal code.
- Better: an emailed code that clearly fits is entered without asking.

### 2026-12-31
- New: a choice of job types, such as full-time and internship.
- New: cookie notices, pop-ups and location questions are dealt with before applying.
- New look for the dashboard, with a path from found to applied.
- Better: login pages of more companies are understood.

### 2026-12-30
- New: notices by itself when an application was sent, closed or failed.
- New: OpenAI, Anthropic and Gemini besides Groq.
- New: jobs are checked with the description on the company's own page.
- New: jobs with a low match, without a description or with nothing stated are skipped.
- Better: emailed codes of more companies, also from the spam folder.

### 2026-12-29
- New: one encrypted login for company sites, used to log in or sign up, with codes from Gmail.
- New: remembers personal answers and corrections, and works out answers to new questions.
- New: a Windows message when a page needs the user.
- New: goes from LinkedIn and Naukri through the company's own form. Up to 50 applications a day on each of them.

### 2026-12-28
- New: Unstop and Y Combinator.
- New: watched companies, a daily search, resumes made ahead of time, and a match for each job.
- New: cover letters, interview sheets, answers from companies and insights.
- New: reads jobs on SmartRecruiters and Taleo.

### 2026-12-27
- New: Indeed, Greenhouse, Workday and Keka.
- New: a Windows program with its own window.
- Changed: sites with few suitable jobs were set aside for later: Cutshort, Weekday, Wellfound, Internshala, FoundIt
  and Glassdoor.

### 2026-12-26
- New: clickable icons in the resume header, and links that can be edited.
- Better: more names for the same skill, and test postings are skipped.

### 2026-12-25
- Changed: the AI only chooses among confirmed resume texts and writes none of them.
- New: wording, projects and skills of the resume follow the job.

### 2026-12-24
- New: the dashboard.
- New: Hirist and Instahyre, a minimum pay, and answers by meaning.
- Changed: only jobs of the last 24 hours.

### 2026-12-23
- New: fills in applications in a visible browser.
- New: LinkedIn and Naukri, email applications as drafts, and daily limits.

### 2026-12-22
- Start: the plan, the database, the check of job descriptions, the one-page resume, and the $1 limit.
