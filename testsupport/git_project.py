"""Detached Git copies for fixtures and operator-registered projects."""

import os
import re
import subprocess
import tempfile
import threading
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import project_bundle
from testsupport import isolated_build as blood
from testsupport import parcel, worker_pipe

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
            "files": list(self.files),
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


@lru_cache(maxsize=128)
def _plan(project, scope, files=()):
    # Only fixed presets and saved identifiers cross this pipe. Project
    # contents and results never enter the plan cache.
    return _review(
        Path(__file__).resolve().parents[1],
        "plan",
        {
            "project": project,
            "scope": scope,
            "files": files,
            "expandable": EXPANDABLE,
            "presets": [s.describe(k) for k, s in SCOPES.items()],
        },
    )


def expansion_key(paths):
    return _plan(CODE, "", tuple(paths))["key"]


def expanded(key):
    return (
        isinstance(key, str)
        and "1" in key
        and bool(re.fullmatch("expanded-[01]{6}", key))
    )


# A profile is implemented by the host, never by the submitted snapshot.
# Keep old profiles available for historical reviews after a pin changes.
EXTERNAL = {
    "subq-routing": CodeScope(
        "Request routing",
        ("policy/routing.blood",),
        "Blood build and offline routing checks",
        lambda tree: blood.policy_tests(tree),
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


def file_checks(tree, paths):
    return _review(tree, "checks", {"files": list(paths)})["tests"]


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
        plan = _plan(CODE, key)
        return CodeScope(
            "Approved files",
            tuple(plan["files"]),
            plan["checks"],
            lambda tree: blood.run_engine_cases(tree, plan["suites"]),
        )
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
        scope = code_scope(key)
        if expanded(key) and tuple(sorted(files)) != scope.files:
            raise ValueError("Paths differ from the approved Relay scope.")
        return scope
    if selected(key):
        return selected_scope(key, files)
    if key not in EXTERNAL:
        raise ValueError("No registered checks for this scope.")
    return EXTERNAL[key]


PROJECT = "Cadence"
FILE = "presets.json"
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
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_NO_LAZY_FETCH": "1",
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
    """The host chooses registered inputs and owns staging cleanup."""
    repo = repository(state, project, source_rev, scope)
    pinned = project in PINNED or external(scope)
    if pinned and not snapshot:
        raise ValueError("Incomplete source snapshot.")
    with tempfile.TemporaryDirectory(dir=state) as parent:
        return _review(
            repo,
            "seed",
            {
                "parent": str(Path(parent).absolute()),
                "project": project,
                "revision": source_rev if pinned else "",
                "inputs": sorted(pinned_inputs(project, scope, snapshot))
                if pinned
                else [],
                "sources": snapshot
                if pinned
                else {**REGISTERED[project], **READ_ONLY.get(project, {})},
                "parcel": not pinned and project == parcel.PROJECT,
            },
        )["base"]


def history(state, task):
    """Only the task tip and ancestors. Never enumerate other refs or identities."""
    if not task.get("base"):
        return []
    project = task["project"]
    key = task.get("scope", "")
    selection = key if selected(key) else ""
    paths = (
        []
        if selection
        else sorted([*writable(project, key), *READ_ONLY.get(project, {})])
    )
    return recent_commits(
        task_repository(state, task),
        task.get("commit") or task["base"],
        paths,
        selection,
    )


def recent_commits(repo, tip, paths, selection=""):
    return _review(
        repo, "history", {"tip": tip, "paths": paths, "selection": selection}
    )["history"]


def expand(state, task, files, refs, bundle, offer, **request):
    """Build or recheck an edit preview against this task's Git checkout."""
    fields = (
        "id",
        "project",
        "sourceRev",
        "base",
        "scope",
        "repository",
        "registration",
    )
    return _review(
        task_repository(state, task),
        "scope",
        {
            "task": {k: task[k] for k in fields if k in task},
            "files": files,
            "references": refs,
            "registered": offer["scopes"][0]["id"] if offer else "",
            "revision": offer["revision"] if offer else "",
            "originals": bundle["files"] | bundle.get("references", {})
            if bundle
            else {},
            "expandable": EXPANDABLE,
            "presets": [s.describe(k) for k, s in SCOPES.items()],
            **request,
        },
    )


def tests(worktree):
    return _review(worktree, "timer", {"files": [FILE]})["tests"]


def verify(state, task, files, docs_suite=None):
    """Test a detached checkout. Return a tree ID, never a mutable path."""
    repo = task_repository(state, task)
    project = task["project"]
    scope = scope_id(task) or ""
    # The host binds selected file names to their saved fingerprint in
    # writable(). A check plan only needs the profile, never the project name.
    if project not in PINNED and external(scope):
        plan = _plan("", scope.partition("-")[0] if selected(scope) else scope)
    else:
        plan = _plan(project, scope)
    runner, title = plan["runner"], plan["suite"]
    if runner == "docs":
        if not docs_suite:
            raise ValueError("No Markdown checks configured.")
        return compare(repo, task, files, docs_suite, title)
    if runner in ("fixture", "scope"):
        suite = (
            (lambda tree: blood.tests(tree, project))
            if runner == "fixture"
            else task_scope(task, files).run
        )
        with BUILD_SLOT:
            return compare(repo, task, files, suite, title)
    return compare(repo, task, files, None, title, checker=runner)


def _review(repo, action, request, *, checkout=None, suite=None):
    root = Path(__file__).resolve().parents[1]
    binary = root / "relay-git"
    if not binary.is_file():
        binary = root / "build" / "relay-git"
    if not binary.is_file():
        raise ValueError(
            "Build relay-git with native/build.sh before using project snapshots."
        )
    # Git has its own deadline per command. Waiting on the fixed test suite
    # never counts against the pipe deadline, just like a worker model call.
    with worker_pipe.channel(
        [binary, repo.absolute(), action], GIT_ENV, timeout=30
    ) as send:
        reply = send(request)
        if suite is not None:
            for phase in ("before", "after"):
                if reply.get("op") == "done":
                    break
                if reply != {"op": "check", "phase": phase}:
                    raise ValueError("Unexpected verification request.")
                reply = send({"tests": suite(checkout)})
        if reply.get("op") != "done" or not isinstance(reply.get("result"), dict):
            raise ValueError("Incomplete review.")
        result = reply["result"]
        if result.get("error"):
            raise ValueError(result["error"])
        return result


def compare(repo, task, files, suite, suite_name, *, checker="host"):
    project, scope = task["project"], task.get("scope", "")
    names = sorted(writable(project, scope, files))
    inputs = sorted(pinned_inputs(project, scope, files)) if is_code(task) else []
    with tempfile.TemporaryDirectory(prefix="relay-check-") as parent:
        return _review(
            repo,
            "compare",
            {
                "parent": parent,
                "base": task["base"],
                "edit": task.get("edit", False),
                "suite": suite_name,
                "checker": checker,
                "names": names,
                "inputs": inputs,
                "files": files,
            },
            checkout=Path(parent) / "checkout",
            suite=suite,
        )


def review_ref(tid, run):
    return f"refs/relay/reviews/{tid}/{run}"


def _objects(action, state, task, run, result, expected=""):
    return _review(
        task_repository(state, task),
        action,
        {"task": task, "run": run, "result": result, "expected": expected},
    )


def pin(state, task, run, result):
    result["commit"] = _objects("pin", state, task, run, result)["commit"]


def confirm(state, task, run, result, expected):
    _objects("confirm", state, task, run, result, expected)


def approved_patch(state, task, run, result, expected):
    return _objects("patch", state, task, run, result, expected)["diff"]
