# Status

Read at the start of every task. Update `Latest Changes` at the end.

## Current Focus

Day-0 setup is complete. Next: build step 2 in [SPEC.md](SPEC.md) (database, config, profile, deduplication).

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

## Known Issues / Tech Debt

- The Audric Serador template source and licence are needed before the LaTeX step.
- The only known base resume is a PDF; it needs a one-time import to JSON.
- A `profile.json` must be collected from the user before profile checks can work.
- Existing data in `~/.job-copilot` predates this repo. Do not modify it; import it in step 2.
- Its saved cookies are unencrypted until the session vault exists.
- Groq limits are unconfirmed for this account. One table shows 100 requests/day, which would cap jobs.
- Portal terms restrict automation, so accounts carry some risk of restriction.
- `.env` deny rules cover Claude's file tools, not every script that could open the file.
- The API has no token yet. Add it before any endpoint beyond health.

## Latest Changes

- 2026-12-22: Added the walking skeleton: `--check`, `GET /api/health`, smoke test.
- 2026-12-22: Added CLAUDE.md, two skills, `.env` deny rules and the ruff/mypy Stop hook.
- 2026-12-22: Wrote the v1 spec and this status file.
