---
name: verify-and-review
description: Check JobCopilot changes before committing. Runs tests and linters, audits the git diff for secrets, debug code and edge cases, and drafts a Conventional Commit message.
---

# Verify and review

1. **Run the checks.** Report failures with their output; never skip or weaken a test to pass.
   ```bash
   uv run pytest
   uv run ruff check .
   uv run ruff format --check .
   uv run mypy
   ```
2. **Audit the diff:** `git status --short`, `git diff HEAD`, and read new untracked files.
   - Secrets: keys, tokens, cookies, `.env`, personal data, real resumes
   - Leftovers: `print`, `breakpoint`, commented-out code, TODOs without a note in STATUS
   - Edge cases: missing or empty values, Unicode, Windows paths, timeouts, partial writes
   - Safety: no path to a final submit; no overwrite of user data; server still loopback only
   - Tests cover the change, and `docs/STATUS.md` is up to date
3. **Fix** what you find and rerun the checks.
4. **Draft the commit message** as a Conventional Commit:
   ```text
   <type>(<scope>): <what changed, imperative, under 72 characters>

   <why, if it is not obvious>
   ```
   Types: feat, fix, docs, test, refactor, build, chore. No co-author or "Generated with" lines.
5. **Commit and push** if this completes a major step. Stage files by name, not `git add -A`.
