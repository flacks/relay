"""Git adapter for disposable projects registered by the host."""

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import isolated_build as blood

PROJECT = "Cadence"
FILE = "presets.json"
CHECK = Path(__file__).with_name("cadence_check.py").resolve()
INITIAL = """{
  "focus_seconds": 25,
  "short_break_seconds": 300,
  "long_break_seconds": 900
}
"""
# Only an operator-provided manifest enables executable builds.
REGISTERED = {PROJECT: {FILE: INITIAL}}
if os.environ.get("RELAY_BUILD_TOOLS"):
    REGISTERED[blood.PROJECT] = {blood.FILE: blood.INITIAL}
BUILD_SLOT = threading.Lock()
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


def repository(state, project=PROJECT):
    if project not in REGISTERED:
        raise ValueError("Project not registered.")
    return state / project.lower()


def seed(state, project):
    """Initialise only under the lab state directory. No discovery or remotes."""
    repo = repository(state, project)
    sources = REGISTERED[project].copy()
    if project == blood.PROJECT:
        sources.update(blood.FIXED)
    if not repo.exists():
        with tempfile.TemporaryDirectory(dir=state) as staging:
            tmp = Path(staging) / project.lower()
            tmp.mkdir()
            git(tmp, "init", "-q", "--initial-branch=main", "--object-format=sha1")
            for name, body in sources.items():
                (tmp / name).write_text(body)
            git(tmp, "add", "--", *sources)
            git(tmp, "commit", "-qm", f"Initial {project} fixture")
            tmp.rename(repo)
    base = git(repo, "rev-parse", "--verify", "refs/heads/main").strip()
    for name, body in sources.items():
        if git(repo, "show", base + ":" + name) != body:
            raise ValueError(f"{project} seed has changed.")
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
    repo = repository(state, task["project"])
    executable = task["project"] == blood.PROJECT
    filename = next(iter(REGISTERED[task["project"]]))
    if executable:
        with BUILD_SLOT:
            return compare(repo, task, files, filename, blood.tests, "Blood checks")
    return compare(repo, task, files, filename, tests, "timer tests")


def compare(repo, task, files, filename, suite, suite_name):
    base = task["base"]
    if not re.fullmatch("[0-9a-f]{40}", base) or set(files) != {filename}:
        raise ValueError("Unregistered snapshot.")
    with tempfile.TemporaryDirectory(prefix=f"{repo.name}-{task['id']}-") as parent:
        wt = Path(parent) / "checkout"
        git(repo, "worktree", "add", "--quiet", "--detach", wt, base)
        try:
            if git(wt, "ls-tree", "HEAD", "--", filename).split()[:2] != [
                "100644",
                "blob",
            ]:
                raise ValueError("Expected the registered file to be a regular file.")
            before = suite(wt)
            (wt / filename).write_bytes(files[filename].encode())
            git(wt, "add", "--", filename)
            tree = git(wt, "write-tree").strip()
            diff = git(
                wt, "diff", "--no-ext-diff", "--cached", "--no-color", "--", filename
            )
            after = suite(wt)
            passed = sum(t["pass"] for t in after)
            ok = passed == len(after)
            report = f"{passed} of {len(after)} {suite_name} passed."
            if task["edit"] and not diff:
                ok = False
                report += " No changes to review."
            if not task["edit"] and diff:
                ok = False
                report += " Pending changes require an edit run."
            return {
                "base": base,
                "suite": suite_name,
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
            git(
                wt, "restore", "--staged", "--worktree", "--source=HEAD", "--", filename
            )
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
    repo = repository(state, task["project"])
    title = " ".join(task["title"].split())
    oid = git(
        repo, "commit-tree", result["tree"], "-p", task["base"], message=title + "\n"
    ).strip()
    git(repo, "update-ref", review_ref(task["id"], run), oid, "0" * 40)
    result["commit"] = oid


def confirm(state, task, run, result, expected):
    repo = repository(state, task["project"])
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
