# Status

Read at the start of every task. Update `Latest Changes` at the end.

## Current Focus

Build step 4 (resume tailoring and LaTeX) is complete. Next: step 5 in [SPEC.md](SPEC.md) (saved logins,
form filler, click guard), where the visible browser first appears.

## Architecture Decisions

| Date | Decision | Why |
| --- | --- | --- |
| 2026-12-22 | SQLite is the source of truth; JSON/CSV are exports | Safe concurrent writes, real queries |
| 2026-12-22 | Click allowlist, not a submit-button blocklist | Unknown labels fail safe |
| 2026-12-22 | JD is verified against filters and profile; it wins over portal metadata | Portal cards are often wrong |
| 2026-12-22 | Optional fresher mode skips seniority-tagged titles | User requirement |
| 2026-12-22 | Dedupe on company + title + location, with dates telling reposts apart | Dates differ between portals |
| 2026-12-22 | Sessions encrypted; ATS sessions keyed by exact host | Tenants have separate accounts |
| 2026-12-22 | `openai/gpt-oss-20b` for matching, `gpt-oss-120b` for tailoring | Cheap, strict JSON output |
| 2026-12-22 | 12 portals; Hirect dropped | User decision |
| 2026-12-22 | AI spend capped at $1/day by reserving worst-case cost first | User requirement; safe with parallel calls and crashes |
| 2026-12-22 | AI must quote the JD; code drops unsupported claims and makes the decision | An AI mistake must not skip a good job |
| 2026-12-22 | Full-time years are stored apart from total years | Internships meet minimums but still count as fresher |
| 2026-12-22 | Resume header omits the city when the job is in another city | User decision; truthful, and avoids a location mismatch |
| 2026-12-22 | AI proposes resume wording; code keeps the original where a claim is unsupported | No invented facts |
| 2026-12-22 | Rewrites are matched to originals by wording, not by the AI's numbering | The AI mixed up numbers, which repeated one point and lost another |
| 2026-12-22 | Duplicates become extra sources of one job, so no `SKIPPED_DUPLICATE` status | One record per real job |

## Known Issues / Tech Debt

- Some base resume points are drafts waiting for the user to confirm them (`confirmed: false`).
- The grounding check compares words, not meaning. Users must read each resume before sending it.
- `tailored_resumes` rows are not written yet; the orchestrator will do it once jobs flow through.
- Only `pdflatex` is supported, not `tectonic`.
- Not confirmed: that Groq counts reasoning tokens within `max_completion_tokens`. If it does not, one
  request could pass the daily limit by a fraction of a cent.
- Groq's docs conflict on limits for paid accounts (one table: 100 requests/day, 8K tokens/minute).
- The $1 limit cannot see spending by other apps on the same Groq key.
- Title matching is by words only; there is no AI check for equivalent titles.
- There is no minimum-pay filter yet.
- Existing data in `~/.job-copilot` predates this repo. Import only reads it.
  The 40 imported entries are failed LinkedIn links with no company or title.
- Its saved cookies are unencrypted until the session vault exists.
- Model prices are fixed in `core/budget.py`; update them if Groq changes its prices.
- Portal terms restrict automation, so accounts carry some risk of restriction.
- `.env` deny rules cover Claude's file tools, not every script that could open the file.
- The API has no token yet. Add it before any endpoint beyond health.

## Latest Changes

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
