"""Claude Code PreToolUse hook: run the privacy check before an agent commits, pushes or opens a PR.

Registered in .claude/settings.json for the Bash tool. It reads the hook's JSON on stdin and looks at
the shell command only:
- `git commit`: `python -m prep.privacy --staged` (also catches `--no-verify`, which skips the git hook);
- `git push`, `dev3 pr create`, `gh pr create`: `python -m prep.privacy` (every tracked file).
Any other command passes untouched. A failed check exits 2, which blocks the command and shows the
check's message to the agent. Standard library only; never prints the command or file contents.
"""

import json
import os
import re
import subprocess
import sys

COMMIT = re.compile(r"\bgit\b(?:\s+-\S+(?:\s+\S+)?)*\s+commit(?![\w-])")
PUBLISH = re.compile(r"\bgit\b(?:\s+-\S+(?:\s+\S+)?)*\s+push(?![\w-])|\b(?:dev3|gh)\s+pr\s+create\b")


def checks_for(command: str) -> list[list[str]]:
    """The privacy checks to run before this shell command (empty: none)."""
    checks = []
    if COMMIT.search(command):
        checks.append(["--staged"])
    if PUBLISH.search(command):
        checks.append([])
    return checks


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    command = (event.get("tool_input") or {}).get("command") or ""
    root = os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or "."
    for args in checks_for(command):
        result = subprocess.run([sys.executable, "-m", "prep.privacy", *args], cwd=root,
                                capture_output=True, text=True)
        if result.returncode != 0:
            sys.stderr.write(result.stderr or "Privacy check failed.\n")
            sys.stderr.write("Blocked by scripts/claude_privacy_hook.py: fix this before committing or publishing.\n")
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
