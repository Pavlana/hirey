import importlib.util
import unittest
from pathlib import Path

_PATH = Path(__file__).resolve().parent.parent / "scripts" / "claude_privacy_hook.py"
_spec = importlib.util.spec_from_file_location("claude_privacy_hook", _PATH)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)


class ChecksForTest(unittest.TestCase):
    def test_commit_checks_staged_files(self):
        self.assertEqual(hook.checks_for('git commit -m "x"'), [["--staged"]])
        self.assertEqual(hook.checks_for("git -C /tmp/w commit --no-verify -am x"), [["--staged"]])
        self.assertEqual(hook.checks_for("git add -A && git commit -m x"), [["--staged"]])

    def test_push_and_pr_check_tracked_files(self):
        self.assertEqual(hook.checks_for("git push -u origin feat/x"), [[]])
        self.assertEqual(hook.checks_for('dev3 pr create --title "T" --description "D"'), [[]])
        self.assertEqual(hook.checks_for("gh pr create --fill"), [[]])

    def test_commit_then_push_runs_both(self):
        self.assertEqual(hook.checks_for("git commit -m x && git push"), [["--staged"], []])

    def test_other_commands_pass(self):
        for command in ("git status", "git log --oneline", "python -m unittest", "git commit-tree abc",
                        "echo pushing", "dev3 pr watch"):
            self.assertEqual(hook.checks_for(command), [], command)


if __name__ == "__main__":
    unittest.main()
