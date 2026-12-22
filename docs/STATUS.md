# Status

Read at the start of every task. Update `Latest Changes` at the end.

## Current Focus

Build step 2 (database) is complete. Next: step 3 in [SPEC.md](SPEC.md) (JD extraction and verification).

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
| 2026-12-22 | Duplicates become extra sources of one job, so no `SKIPPED_DUPLICATE` status | One record per real job |

## Known Issues / Tech Debt

- Resume template: only its main file is shown on Overleaf; section files must be recreated to match
  the sample PDF. Overleaf lists CC BY 4.0, the source header says MIT. Credit the author.
- The only known base resume is a PDF; it needs a one-time import to JSON.
- The user still has to fill in `~/.job-copilot/profile.json` before profile checks can work.
- Filters are stored but not applied until step 3. `AiBudget` is ready for the Groq client to use.
- Existing data in `~/.job-copilot` predates this repo. Import only reads it.
  The 40 imported entries are failed LinkedIn links with no company or title.
- Its saved cookies are unencrypted until the session vault exists.
- Model prices are fixed in `core/budget.py`; update them if Groq changes its prices.
- Portal terms restrict automation, so accounts carry some risk of restriction.
- `.env` deny rules cover Claude's file tools, not every script that could open the file.
- The API has no token yet. Add it before any endpoint beyond health.

## Latest Changes

- 2026-12-22: Added the SQLite database, deduplication, config and profile, the daily AI budget, and
  `--init` / `--status`, including import of earlier applications.
- 2026-12-22: Added the walking skeleton: `--check`, `GET /api/health`, smoke test.
- 2026-12-22: Added CLAUDE.md, two skills, `.env` deny rules and the ruff/mypy Stop hook.
- 2026-12-22: Wrote the v1 spec and this status file.
