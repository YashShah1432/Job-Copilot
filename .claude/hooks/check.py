"""Stop hook: run the linter, format check and type checker.

Exit code 2 sends the errors back to Claude to fix before it finishes.
"""

import json
import subprocess
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
CHECKS = (
    ["ruff", "check", "."],
    ["ruff", "format", "--check", "."],
    ["mypy"],
)


def main() -> int:
    # Already continuing because of this hook: let Claude stop rather than loop.
    if json.load(sys.stdin).get("stop_hook_active"):
        return 0

    failures = []
    for check in CHECKS:
        result = subprocess.run(
            [sys.executable, "-m", *check],
            cwd=PROJECT_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode != 0:
            failures.append(f"$ {' '.join(check)}\n{result.stdout}{result.stderr}")

    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
