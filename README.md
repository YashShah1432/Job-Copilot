# JobCopilot

A desktop assistant that finds jobs, checks each job description against your profile, tailors your
resume to it, and fills in the application. **You always review and submit it yourself.**

It finds jobs on LinkedIn, Naukri, Hirist, Instahyre, Indeed, Unstop and Y Combinator. From a link, it also
reads jobs on Greenhouse, Workday, Keka, SmartRecruiters, Taleo and many company sites, and it fills in forms on Greenhouse, Lever,
Ashby and Keka.

## Open the dashboard

```powershell
uv run job-copilot
```

It opens in its own window. When you close it, JobCopilot goes on and stays as an icon near the clock: click it to open
the window, or right-click it to end JobCopilot. The Phone page has a switch for that. After an update, a bar at the top of the page
offers to restart it.

To start it without PowerShell, build it once as a Windows program (see [below](#windows-program)).

1. **Accounts:** log in to the job sites you want to use, once each.
   Connect Gmail if you like.
2. **Resume:** check the texts that were drafted for you, and confirm them. Each resume picks from them what
   is closest to the job.
3. **Settings:** choose your roles, cities, sites and limits.
4. **Today:** press **Find new jobs**, then **Start applying**. JobCopilot asks you here whenever it needs
   you, and fills in forms in a second browser window. You check everything and submit.

### On your phone

JobCopilot can also be opened on an Android phone (version 13 or newer). The laptop still does the work, so it has to be on.

1. Install [Tailscale](https://tailscale.com/download) on the laptop and on the phone, and log in to both with the same account.
2. Open the **Phone** page on the laptop and press **Let my phone reach this laptop**. Tailscale may ask you once to allow HTTPS.
   The name of your laptop then appears in a public list of secure addresses. To show another one, rename the laptop in Tailscale first.
3. Press **Connect a phone**, scan the code with the phone's camera and open it in Chrome.
4. On the phone, switch the lock on, switch notifications on and add JobCopilot to the home screen.

The phone then tells you about new jobs, questions, applications, answers from companies and the AI limit, and you can answer what a
form still asks right there. Checking and sending an application, logins and robot checks still need the laptop.

If you lose the phone, press **Remove** next to it on the laptop. All features and changes are listed in the
[project log](docs/PROJECT_LOG.md).

If Windows cannot show the window, the dashboard opens in your browser instead. Then keep the PowerShell
window open, and press Ctrl+C there to end it.

Everything below does the same from the command line.

## Check a job description

In PowerShell, open a text file, paste the description into it, save and close:

```powershell
notepad jd.txt
```

Then check it, using the job's real title:

```powershell
uv run job-copilot --verify jd.txt --title "Software Engineer"
```

Use `--tailor` instead of `--verify` to also make a resume for it. This needs MiKTeX or TeX Live, and
your resume in `~/.job-copilot/base_resumes/main.json`.

## Try it on a practice form

```powershell
uv run job-copilot --practice
```

This opens a made-up application form and fills it in. Nothing is sent and no answers are remembered.

## Find and apply to jobs

Log in once. A browser window opens. JobCopilot uses the login saved on the Accounts page, or you log in yourself,
with your email (Google sign-in may refuse an automated browser). The window closes by itself, and the login is saved in encrypted
form. Do the same for `naukri`, `hirist`, `instahyre`, `indeed`, `unstop` and
`ycombinator`. All but LinkedIn and Naukri can be searched without a login; you need it there only to apply.
Indeed often checks for robots. Do the check in the browser window yourself, and JobCopilot goes on.
Windows shows you a message when a site needs you.

```powershell
uv run job-copilot --login linkedin
```

Then look for new jobs, and go through what was found:

```powershell
uv run job-copilot --search
```

```powershell
uv run job-copilot --next
```

`--search` looks for 5 of your `job_titles` per site, and continues with the others next time. It keeps
the jobs that fit your titles, cities and age limit. `--next` opens them one by one, checks the full
description, and asks before it makes a resume and helps you apply.

To have the resumes ready before you start, prepare the best jobs first. It asks nothing:

```powershell
uv run job-copilot --prepare
```

`--next` then fills in several forms on company sites at once, each in its own tab. Check and submit them in
any order; JobCopilot notices which ones were sent.

To let JobCopilot do both by itself every day, turn on the daily search in Settings. Windows then starts it
at the time you choose and tells you when there is something new. It never applies to anything.

To also follow the career pages of single companies, add them under Settings, Companies to watch. This works
for companies that use Greenhouse, Lever, Ashby or SmartRecruiters, and needs no login. To look only there:

```powershell
uv run job-copilot --search companies
```

You can also start from the link of one job:

```powershell
uv run job-copilot --apply "https://www.linkedin.com/jobs/view/123456"
```

It reads the job, checks it against your filters, makes a tailored resume, and fills in the form after you
press Apply. You check everything and submit.

- **Jobs on the company's own site:** many jobs on LinkedIn and Naukri are applied for there. JobCopilot shows you the
  address, opens it if you agree, presses "Apply now" until the form is open, and fills it in step by step. It
  stops before the last button.
- **Accounts:** many companies want an account of their own. Save one email address and password on the Accounts
  page, and JobCopilot logs in there by itself, creates an account if you allowed that, and types in the code that
  the site sends to your Gmail. Without a saved login you do it in the browser window, and JobCopilot goes on after it.
- **Answers:** what you type or correct in a form is remembered on this computer. It is used again when a question means
  the same, and JobCopilot works out answers to new questions from it. It lists what it worked out, so check those.
- **Left to you:** checks for robots, codes sent to your phone, and the last button.
- **LinkedIn** takes a separate resume for each application, so the tailored one is attached to the form.
- **Naukri** sends the resume in your profile, as soon as you press Apply. JobCopilot offers to replace it
  with the tailored one first.
- **Hirist** and **Instahyre** may do the same, so put the tailored resume in your profile there before
  you press Apply.
- **Unstop** may send your application as soon as you press Quick Apply, with the resume in your profile. If the
  company takes applications on its own page, JobCopilot offers to open and fill in that page.
- **Old jobs** are skipped. Set the limit on the Settings page, where single sites can also have their own.
- **Daily limit:** at most 50 applications a day can be started on LinkedIn and on Naukri, and 5 on every other
  site. Naukri allows 50. LinkedIn does not say how many, and most people report 50. It also pauses accounts
  that apply very quickly, and both sites may restrict accounts that use automation, so spread them over the day.
  The numbers are on the Settings page.

## Jobs that want an email

If a job has no form but asks for an email, `--apply` writes one and attaches the tailored resume. You
check it and press Send. To find it in your Gmail drafts, do this once:

```powershell
uv run job-copilot --gmail
```

It opens Google's [app password](https://myaccount.google.com/apppasswords) page, which needs 2-Step
Verification. Paste the password in the terminal. It is tested and saved in encrypted form. Never share it.

Without it, the email is shown in the terminal and saved in `~/.job-copilot/emails`.

## Cover letter and interview

A form that asks for a cover letter gets one, made only from what your resume says. Read it before you submit.
On the Jobs page you can also write one yourself, change it, and get ready for an interview: likely questions,
what to talk about, and what the job asks for that your resume does not show.

## Insights

The Insights page of the dashboard shows which skills you miss most often, which sites and kinds of jobs bring
answers, and why jobs were left out.

## Answers from companies

With Gmail connected, JobCopilot can look for interview calls, tests and rejections:

```powershell
uv run job-copilot --replies
```

It only reads emails that name a company you applied to, on your computer and without changing them. The
dashboard shows the result with each job. If nobody answers for a week, it offers to write a short reminder.
It is put in your drafts, and you send it.

## Fill in an application form directly

First confirm the resume points that were drafted for you. Until then every resume is marked `DRAFT_`
and cannot be attached.

```powershell
uv run job-copilot --confirm-points
```

Then open the form:

```powershell
uv run job-copilot --fill "https://jobs.lever.co/company/job/apply" --resume-file "C:\path\Resume.pdf"
```

It fills in what it knows and lists what is left for you. It never accepts terms or
declarations of an application, never fills in Aadhaar, PAN or bank details, and never presses the submit button. Some sites save your answers while they are being typed,
before you submit, so only open forms for jobs you want.

## Setup

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run job-copilot --check
uv run job-copilot --init     # then fill in ~/.job-copilot/profile.json
uv run job-copilot --status
uv run job-copilot          # open the dashboard
uv run pytest
```

The browser it fills in forms with is downloaded the first time it is needed.

### Windows program

This makes a program that needs neither Python nor PowerShell:

```powershell
uv run pyinstaller packaging/job_copilot.spec --noconfirm
```

Open `dist\JobCopilot\JobCopilot.exe`. Keep the whole `JobCopilot` folder together; you can move it where you
like and pin the program to the taskbar. It uses the same data and logins as before. After a change to the
code, close it and build it again. If something fails, `~/.job-copilot/errors.log` has the details. Making
resumes needs MiKTeX or TeX Live.

Your data stays in `~/.job-copilot`, outside this repository. Set `JOB_COPILOT_DATA_DIR` to move it.

See [docs/SPEC.md](docs/SPEC.md) for the design and [docs/STATUS.md](docs/STATUS.md) for progress.

## Credits

Resume layout based on the [SWE Resume Template](https://www.overleaf.com/latex/templates/swe-resume-template/bznbzdprjfyy) by Audric Serador (MIT).
