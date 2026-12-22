# JobCopilot

A desktop assistant that finds jobs, checks each job description against your profile, tailors your
resume to it, and fills in the application. **You always review and submit it yourself.**

Early development: it can check a job description against your filters and profile, and make a one-page
resume tailored to it, within a daily AI budget. Job search and form filling do not exist yet.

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

## Setup

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run job-copilot --check
uv run job-copilot --init     # then fill in ~/.job-copilot/profile.json
uv run job-copilot --status
uv run job-copilot          # then open http://127.0.0.1:8765/api/health
uv run pytest
```

Your data stays in `~/.job-copilot`, outside this repository. Set `JOB_COPILOT_DATA_DIR` to move it.

See [docs/SPEC.md](docs/SPEC.md) for the design and [docs/STATUS.md](docs/STATUS.md) for progress.

## Credits

Resume layout based on the [SWE Resume Template](https://www.overleaf.com/latex/templates/swe-resume-template/bznbzdprjfyy) by Audric Serador (MIT).
