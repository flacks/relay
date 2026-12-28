"""Detached Git copies for fixtures and operator-registered projects."""

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import isolated_build as blood
import parcel
import project_bundle
import subq_checks

DOCS = "Relay docs"
DOC_PATHS = ("README.md", "peek/README.md")
CODE = "Relay code"
PINNED = (DOCS, CODE)


class CodeScope(NamedTuple):
    label: str
    files: tuple[str, ...]
    checks: str
    run: Callable

    def describe(self, key):
        return {
            "id": key,
            "label": self.label,
            "files": self.files,
            "checks": self.checks,
        }


# Operators pair edit access with a fixed test runner. A client may only
# select a key. The remaining package files are private compiler inputs.
DEFAULT_SCOPE = "markdown"
SCOPES = {
    DEFAULT_SCOPE: CodeScope(
        "Markdown checker",
        ("docs.blood",),
        "Release build and Markdown link checks",
        lambda tree: blood.relay_tests(tree),
    ),
    "navigation": CodeScope(
        "Task search and reading",
        ("navigation.blood", "tools.blood"),
        "Release build, search results and line reads",
        lambda tree: blood.navigation_tests(tree),
    ),
    "context": CodeScope(
        "Worker prompts",
        ("context.blood", "contracts.blood"),
        "Release build and prompt checks for both provider formats",
        lambda tree: blood.context_tests(tree),
    ),
}

# Bit positions are stored with tasks. A new layout needs a new key format.
# Scope reviews may promote individual files, never an entire sibling preset.
EXPANDABLE = (
    "docs.blood",
    "navigation.blood",
    "tools.blood",
    "source.blood",
    "context.blood",
    "contracts.blood",
)


def expansion_key(paths):
    paths = tuple(paths)
    if (
        not paths
        or any(path not in EXPANDABLE for path in paths)
        or len(set(paths)) != len(paths)
    ):
        raise ValueError("Choose distinct Relay files with registered checks.")
    return "expanded-" + "".join("1" if path in paths else "0" for path in EXPANDABLE)


def expanded(key):
    return (
        isinstance(key, str)
        and "1" in key
        and bool(re.fullmatch("expanded-[01]{6}", key))
    )


def _expanded_scope(key):
    paths = tuple(
        sorted(
            name
            for name, bit in zip(EXPANDABLE, key.removeprefix("expanded-"), strict=True)
            if bit == "1"
        )
    )
    suites = [
        name
        for name, scope in SCOPES.items()
        if any(path in paths for path in scope.files)
        or (name == "navigation" and "source.blood" in paths)
    ]
    labels = [SCOPES[name].label for name in suites]
    if "source.blood" in paths:
        suites.append("source")
        labels.append("Range permissions")
    return CodeScope(
        "Approved files",
        paths,
        "Release build and checks for " + ", ".join(labels),
        lambda tree: blood.run_engine_cases(tree, suites),
    )


# A profile is implemented by the host, never by the submitted snapshot.
# Keep old profiles available for historical reviews after a pin changes.
EXTERNAL = {
    "subq-routing": CodeScope(
        "Request routing",
        ("policy/routing.blood",),
        "Blood build and offline routing checks",
        lambda tree: subq_checks.tests(tree),
    ),
}


def selected(scope):
    return isinstance(scope, str) and bool(
        re.fullmatch("(files|ranges)-[0-9a-f]{16}", scope)
    )


def ranged(scope):
    return (
        expanded(scope)
        or scope == "context"
        or (selected(scope) and scope.startswith("ranges-"))
    )


def external(scope):
    return selected(scope) or scope in EXTERNAL


def selection(scope, files):
    # Bind the allowlist to the saved task, even after bundle replacement.
    expected = (
        project_bundle.ranges_scope if ranged(scope) else project_bundle.files_scope
    )
    if expected(files) != scope:
        raise ValueError("Selected paths differ from the saved project scope.")
    return project_bundle.file_paths(files)


def _invalid_constant(value):
    raise ValueError("Nonstandard JSON number.")


def file_checks(tree, paths):
    """Check static data only. No scripts, imports or repository-defined hooks."""
    results = []
    for path in paths:
        text = (tree / path).read_text()
        suffix = Path(path).suffix.lower()
        error = ""
        detail = "Text checked for conflict markers"
        try:
            if any(
                line.startswith(("<<<<<<< ", ">>>>>>> ")) for line in text.splitlines()
            ):
                error = "Resolve conflict markers"
            elif suffix == ".json":
                json.loads(text, parse_constant=_invalid_constant)
                detail = "JSON syntax checked"
            elif suffix == ".toml":
                tomllib.loads(text)
                detail = "TOML syntax checked"
        except (ValueError, RecursionError):
            error = f"Invalid or deeply nested {suffix[1:].upper()}"
        results.append({"name": path, "pass": not error, "detail": error or detail})
    return results


def selected_scope(scope, files):
    paths = selection(scope, files)
    return CodeScope(
        "Selected ranges" if ranged(scope) else "Selected files",
        paths,
        "Text checks and JSON/TOML syntax only",
        lambda tree: file_checks(tree, paths),
    )


def is_code(task):
    return task["project"] == CODE or external(task.get("scope"))


def is_pinned(task):
    return task["project"] == DOCS or is_code(task)


def code_scope(key):
    if expanded(key):
        return _expanded_scope(key)
    if not isinstance(key, str) or (key or DEFAULT_SCOPE) not in SCOPES:
        raise ValueError("Choose a registered Relay code scope.")
    return SCOPES[key or DEFAULT_SCOPE]


def scope_id(task):
    return (task.get("scope") or DEFAULT_SCOPE) if is_code(task) else None


def scope_info(task, files):
    key = scope_id(task)
    return task_scope(task, files).describe(key) if key else None


def task_scope(task, files):
    key = task.get("scope", "")
    if task["project"] == CODE:
        if expanded(key) and expansion_key(files) != key:
            raise ValueError("Paths differ from the approved Relay scope.")
        return code_scope(key)
    if selected(key):
        return selected_scope(key, files)
    if key not in EXTERNAL:
        raise ValueError("No registered checks for this scope.")
    return EXTERNAL[key]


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
READ_ONLY = {blood.PROJECT: blood.FIXED, parcel.PROJECT: parcel.FIXED}
if os.environ.get("RELAY_BUILD_TOOLS"):
    REGISTERED[blood.PROJECT] = {blood.FILE: blood.INITIAL}
    REGISTERED[parcel.PROJECT] = parcel.SOURCES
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


def repository(state, project=PROJECT, source_rev="", scope=""):
    if project in PINNED or external(scope):
        if not re.fullmatch("[0-9a-f]{40}", source_rev):
            raise ValueError("No pinned source revision.")
        if external(scope):
            # Never use a display name as a filesystem path.
            return state / f"project-{project.encode().hex()}-{scope}-{source_rev}"
        return state / (("docs-" if project == DOCS else "code-") + source_rev)
    if project not in REGISTERED:
        raise ValueError("Project not registered.")
    return state / project.lower()


def task_repository(state, task):
    return repository(
        state, task["project"], task.get("sourceRev", ""), task.get("scope", "")
    )


def writable(project, scope="", files=None):
    if selected(scope):
        return selection(scope, files)
    if project == CODE:
        return code_scope(scope).files
    if project == DOCS:
        return DOC_PATHS
    if scope in EXTERNAL:
        return EXTERNAL[scope].files
    return REGISTERED[project].keys()


def pinned_inputs(project, scope="", files=None):
    if selected(scope):
        return selection(scope, files)
    if scope in EXTERNAL:
        return project_bundle.PROFILES[scope]
    if project == CODE:
        return blood.RELAY_SOURCES
    return writable(project)


def seed(state, project, source_rev="", snapshot=None, scope=""):
    """Initialise only under the lab state directory. No discovery or remotes."""
    repo = repository(state, project, source_rev, scope)
    pinned = project in PINNED or external(scope)
    if pinned:
        if not snapshot or set(snapshot) != set(
            pinned_inputs(project, scope, snapshot)
        ):
            raise ValueError("Incomplete source snapshot.")
        sources = snapshot
    else:
        sources = {**REGISTERED[project], **READ_ONLY.get(project, {})}
    if not repo.exists():
        with tempfile.TemporaryDirectory(dir=state) as staging:
            tmp = Path(staging) / "seed"
            tmp.mkdir()
            git(tmp, "init", "-q", "--initial-branch=main", "--object-format=sha1")
            for name, body in sources.items():
                (tmp / name).parent.mkdir(parents=True, exist_ok=True)
                (tmp / name).write_text(body)
            code = [
                p
                for p in sources
                if project != parcel.PROJECT or not p.startswith("docs/")
            ]
            git(tmp, "add", "--", *code)
            subject = (
                f"{project} from {source_rev}"
                if pinned
                else f"Initial {project} fixture"
            )
            git(tmp, "commit", "-qm", subject)
            if project == parcel.PROJECT:
                git(tmp, "add", "--", "docs/shipping.md")
                git(
                    tmp,
                    "commit",
                    "-qm",
                    "Clarify free shipping from 5000 cents, inclusive",
                )
            tmp.rename(repo)
    base = git(repo, "rev-parse", "--verify", "refs/heads/main").strip()
    for name, body in sources.items():
        if git(repo, "show", base + ":" + name) != body:
            raise ValueError(f"{project} seed has changed.")
    return base


def history(state, task):
    """Only the task tip and ancestors. Never enumerate other refs or identities."""
    if not task.get("base"):
        return []
    project = task["project"]
    repo = task_repository(state, task)
    key = task.get("scope", "")
    if selected(key):
        paths = selection(
            key,
            git(repo, "ls-tree", "-r", "--name-only", "refs/heads/main").splitlines(),
        )
    else:
        paths = sorted([*writable(project, key), *READ_ONLY.get(project, {})])
    tip = task.get("commit") or task["base"]
    if not re.fullmatch("[0-9a-f]{40}", tip):
        raise ValueError("Missing task revision.")
    return recent_commits(repo, tip, paths)


def recent_commits(repo, tip, paths):
    log = git(
        repo,
        "log",
        "-8",
        "--format=%H%x00%s",
        "--name-only",
        tip,
        "--",
        *paths,
    )
    rows = []
    for line in log.splitlines():
        if "\x00" in line:
            oid, subject = line.split("\x00", 1)
            rows.append({"oid": oid, "title": subject[:240], "paths": []})
        elif line in paths and rows:
            rows[-1]["paths"].append(line)
    return rows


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


def verify(state, task, files, docs_suite=None):
    """Test a detached checkout. Return a tree ID, never a mutable path."""
    repo = task_repository(state, task)
    project = task["project"]
    if project == DOCS:
        if not docs_suite:
            raise ValueError("No Markdown checks configured.")
        return compare(repo, task, files, docs_suite, "Markdown checks")
    if is_code(task):
        scope = task_scope(task, files)
        if selected(task.get("scope")):
            return compare(
                repo, task, files, scope.run, "static file checks (no build)"
            )
        label = (
            "isolated Relay checks" if project == CODE else "isolated project checks"
        )
        with BUILD_SLOT:
            return compare(repo, task, files, scope.run, label)
    if project in READ_ONLY:
        with BUILD_SLOT:
            return compare(
                repo, task, files, lambda wt: blood.tests(wt, project), "Blood checks"
            )
    return compare(repo, task, files, tests, "timer tests")


def verify_source_base(repo, base, names, inputs):
    """Follow-ups may inherit edits, never a new harness or build input."""
    entries = git(repo, "ls-tree", "-r", base).splitlines()
    modes = {line.split("\t", 1)[1]: line.split()[0] for line in entries}
    if modes != {name: "100644" for name in inputs}:
        raise ValueError("Unexpected project build files.")
    fixed = [name for name in inputs if name not in names]
    if fixed and git(
        repo, "diff", "--name-only", "refs/heads/main", base, "--", *fixed
    ):
        raise ValueError("Pinned build inputs changed.")


def compare(repo, task, files, suite, suite_name):
    names = sorted(writable(task["project"], task.get("scope", ""), files))
    base = task["base"]
    if not re.fullmatch("[0-9a-f]{40}", base) or sorted(files) != names:
        raise ValueError("Unregistered snapshot.")
    if is_code(task):
        verify_source_base(
            repo,
            base,
            names,
            pinned_inputs(task["project"], task.get("scope", ""), files),
        )
    with tempfile.TemporaryDirectory(prefix=f"{repo.name}-{task['id']}-") as parent:
        wt = Path(parent) / "checkout"
        git(repo, "worktree", "add", "--quiet", "--detach", wt, base)
        try:
            for name in names:
                if git(wt, "ls-tree", "HEAD", "--", name).split()[:2] != [
                    "100644",
                    "blob",
                ]:
                    raise ValueError("Expected a tracked regular file.")
            before = suite(wt)
            for name in names:
                (wt / name).write_bytes(files[name].encode())
            git(wt, "add", "--", *names)
            tree = git(wt, "write-tree").strip()
            patches = []
            for name in names:
                patch = git(
                    wt, "diff", "--no-ext-diff", "--cached", "--no-color", "--", name
                )
                if patch:
                    patches.append({"path": name, "diff": patch})
            diff = "".join(p["diff"] for p in patches)
            after = before if not diff and is_code(task) else suite(wt)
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
                "patches": patches,
                "before": before,
                "tests": after,
                "passed": ok,
                "summary": report,
                "commit": "",
            }
        finally:
            # Restore only the registered paths in this temporary checkout.
            git(wt, "restore", "--staged", "--worktree", "--source=HEAD", "--", *names)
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
    repo = task_repository(state, task)
    title = " ".join(task["title"].split())
    oid = git(
        repo, "commit-tree", result["tree"], "-p", task["base"], message=title + "\n"
    ).strip()
    git(repo, "update-ref", review_ref(task["id"], run), oid, "0" * 40)
    result["commit"] = oid


def confirm(state, task, run, result, expected):
    repo = task_repository(state, task)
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


def approved_patch(state, task, run, result, expected):
    """Derive the download from the exact accepted Git objects."""
    if (
        task["stage"] != "Done"
        or not task.get("edit")
        or not result
        or not result["passed"]
    ):
        raise ValueError("Accept this tested edit before exporting it.")
    confirm(state, task, run, result, expected)
    diff = git(
        task_repository(state, task),
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--no-renames",
        task["base"],
        expected,
        "--",
    )
    if (
        not diff
        or diff != result["diff"]
        or diff != "".join(row["diff"] for row in result["patches"])
    ):
        raise ValueError("Patch differs from the reviewed changes.")
    return diff
