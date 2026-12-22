---
name: feature-workflow
description: Build or change a JobCopilot feature, from plan to tests to implementation. Use for any new feature, behaviour change or bug fix in this repo.
---

# Feature workflow

1. **Read** `docs/STATUS.md`, then the relevant parts of `docs/SPEC.md`.
2. **Share a brief plan:** files to change, tests to write, and any conflict with the spec.
   Wait for approval only if it changes the spec, adds a dependency or touches user data.
3. **Write tests first** and run them to see them fail for the right reason.
   Cover the main path, edge cases, and any safety rule involved. Use `tmp_path`; no network.
4. **Implement** the smallest change that passes. No stubs for future work.
5. **Check** and fix until all pass:
   ```bash
   uv run pytest
   uv run ruff check . --fix
   uv run ruff format .
   uv run mypy
   ```
6. **Update** `docs/STATUS.md`. If the design changed, update `docs/SPEC.md` too.
7. **Finish** with the `verify-and-review` skill.
