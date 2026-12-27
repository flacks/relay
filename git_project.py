"""Git adapter for a single disposable project registered by the host."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = "Cadence"
FILE = "presets.json"
CHECK = Path(__file__).with_name("cadence_check.py").resolve()
INITIAL = """{
  "focus_seconds": 25,
  "short_break_seconds": 300,
  "long_break_seconds": 900
}
"""
GIT_ENV = {
    "PATH": os.environ["PATH"],
    "LANG": "C.UTF-8",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "Relay Lab",
    "GIT_AUTHOR_EMAIL": "lab@example.test",
    "GIT_COMMITTER_NAME": "Relay Lab",
    "GIT_COMMITTER_EMAIL": "lab@example.test",
}


def git(repo, *args, message=None):
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", repo, *args],
        input=message,
        env=GIT_ENV,
        text=True,
        capture_output=True,
        timeout=10,
        check=True,
    ).stdout


def repository(state):
    return state / "cadence"


def seed(state):
    """Initialise only under the lab state directory. No discovery or remotes."""
    repo = repository(state)
    if not repo.exists():
        with tempfile.TemporaryDirectory(dir=state) as staging:
            tmp = Path(staging) / "cadence"
            tmp.mkdir()
            git(tmp, "init", "-q", "--initial-branch=main", "--object-format=sha1")
            (tmp / FILE).write_text(INITIAL)
            git(tmp, "add", "--", FILE)
            git(tmp, "commit", "-qm", "Set initial timer presets")
            tmp.rename(repo)
    base = git(repo, "rev-parse", "--verify", "refs/heads/main").strip()
    if git(repo, "show", base + ":" + FILE) != INITIAL:
        raise ValueError("Cadence seed has changed.")
    return base


def tests(worktree):
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", CHECK],
        cwd=worktree,
        env={"LANG": "C.UTF-8"},
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if result.returncode not in (0, 1) or not result.stdout:
        raise ValueError("Test runner failed.")
    checks = json.loads(result.stdout)
    if len(checks) != 3 or (result.returncode == 0) != all(t["pass"] for t in checks):
        raise ValueError("Invalid test result.")
    return checks


def verify(state, task, files):
    """Test a detached checkout. Return a tree ID, never a mutable path."""
    repo = repository(state)
    base = task["base"]
    if not re.fullmatch("[0-9a-f]{40}", base) or set(files) != {FILE}:
        raise ValueError("Unregistered snapshot.")
    with tempfile.TemporaryDirectory(prefix=f"cadence-{task['id']}-") as parent:
        wt = Path(parent) / "checkout"
        git(repo, "worktree", "add", "--quiet", "--detach", wt, base)
        try:
            if git(wt, "ls-tree", "HEAD", "--", FILE).split()[:2] != ["100644", "blob"]:
                raise ValueError("Expected a regular timer configuration file.")
            before = tests(wt)
            (wt / FILE).write_bytes(files[FILE].encode())
            git(wt, "add", "--", FILE)
            tree = git(wt, "write-tree").strip()
            diff = git(
                wt, "diff", "--no-ext-diff", "--cached", "--no-color", "--", FILE
            )
            after = tests(wt)
            passed = sum(t["pass"] for t in after)
            ok = passed == len(after)
            report = f"{passed} of {len(after)} timer tests passed."
            if task["edit"] and not diff:
                ok = False
                report += " No changes to review."
            if not task["edit"] and diff:
                ok = False
                report += " Pending changes require an edit run."
            return {
                "base": base,
                "tree": tree,
                "diff": diff,
                "before": before,
                "tests": after,
                "passed": ok,
                "summary": report,
                "commit": "",
            }
        finally:
            # Only our disposable worktree's one registered file can be dirty.
            git(wt, "restore", "--staged", "--worktree", "--source=HEAD", "--", FILE)
            git(repo, "worktree", "remove", wt)


def review_ref(tid, run):
    return f"refs/relay/reviews/{tid}/{run}"


def pin(state, task, run, result):
    if not (
        task["edit"]
        and result["passed"]
        and result["diff"]
        and result["base"] == task["base"]
    ):
        raise ValueError("Expected a tested edit.")
    repo = repository(state)
    title = " ".join(task["title"].split())
    oid = git(
        repo, "commit-tree", result["tree"], "-p", task["base"], message=title + "\n"
    ).strip()
    git(repo, "update-ref", review_ref(task["id"], run), oid, "0" * 40)
    result["commit"] = oid


def confirm(state, task, run, result, expected):
    repo = repository(state)
    ref = review_ref(task["id"], run)
    if (
        not expected
        or not result
        or result["commit"] != expected
        or task["commit"] != expected
    ):
        raise ValueError("Reopen the exact commit before accepting.")
    try:
        resolved = git(repo, "show", "-s", "--format=%H %P %T", ref).split()
    except subprocess.CalledProcessError:
        resolved = []
    if resolved != [expected, task["base"], result["tree"]]:
        raise ValueError("The reviewed commit has changed or disappeared.")
