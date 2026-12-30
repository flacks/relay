"""Offline contract checks for the SubQ routing export. Use synthetic metadata only."""

import json
import stat
import tempfile
from pathlib import Path

import isolated_build as build

POLICY_FILES = ("package.blood", "routing.blood")
SAVANT = "subq-savant-1.5"
LEGACY = "subq-savant-1.4"
SNAP = "subq-snap-1.3"


def cases():
    request = {"model": SAVANT}
    upstream = {
        **request,
        "stream": True,
        "stream_options": {"include_usage": True},
        "store": False,
    }
    yield "Optional flags omitted", "responses", request, upstream
    yield (
        "Null flags",
        "responses",
        {**request, "background": None, "parallel_tool_calls": None},
        upstream,
    )
    yield "Foreground", "responses", {**request, "background": False}, upstream
    yield (
        "No background jobs",
        "responses",
        {**request, "background": True},
        ("background",),
    )
    yield "No stored responses", "responses", {**request, "store": True}, ("storage",)
    for enabled in (True, False):
        flag = {"parallel_tool_calls": enabled}
        yield (
            f"Parallel tools {str(enabled).lower()}",
            "responses",
            {**request, **flag},
            {**upstream, **flag},
        )
    for field in ("background", "parallel_tool_calls"):
        for label, value in (
            ("string", "false"),
            ("number", 0),
            ("object", {}),
            ("array", []),
        ):
            yield (
                f"{field} as {label}",
                "responses",
                {**request, field: value},
                (field, "bool"),
            )
    yield "Savant chat", "chat", request, upstream
    yield "Retired Savant", "responses", {"model": LEGACY}, (SAVANT,)
    yield "No SNAP generation", "chat", {"model": SNAP}, (SAVANT,)
    decision = {
        "state": "fixture",
        "questions": {"ready": {"type": "noul", "instructions": "Is it ready?"}},
    }
    yield "SNAP decision", "decisions", decision, {"model": SNAP}
    model = {"id": SAVANT, "owned_by": "fixture"}
    legacy = [{"id": LEGACY}, {"id": SNAP}]
    yield (
        "Savant catalog",
        "catalog",
        {"data": [*legacy, model, model]},
        {"object": "list", "data": [model]},
    )
    yield (
        "Catalog without access",
        "catalog",
        {"data": legacy},
        {"object": "list", "data": []},
    )


def valid(raw, expected):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError
        return data

    try:
        value = json.loads(raw, object_pairs_hook=unique)
        if isinstance(expected, tuple):
            # The export returns a client-facing JSON string on rejection.
            return isinstance(value, str) and all(
                term in value.lower() for term in expected
            )
        # Compare JSON types too. Python treats booleans as 0 and 1.
        return json.dumps(value, sort_keys=True, allow_nan=False) == json.dumps(
            expected, sort_keys=True
        )
    except (ValueError, RecursionError):
        return False


def compile_policy(config, src, tmp) -> Path | None:
    result = build._runner(
        config, "policy", source=str(src.absolute()), dest=str(tmp.absolute())
    )
    return tmp / "client" / "check" if result["status"] == 0 else None


def tests(worktree: Path) -> list[dict]:
    src = worktree / "policy"
    if not stat.S_ISDIR(src.lstat().st_mode) or any(
        not stat.S_ISREG((src / name).lstat().st_mode) for name in POLICY_FILES
    ):
        raise ValueError("Expected regular policy sources.")
    config = build.configuration()
    with tempfile.TemporaryDirectory(prefix="relay-subq-") as directory:
        tmp = Path(directory)
        program = compile_policy(config, src, tmp)
        compiled = program is not None
        checks = [
            {
                "name": "Blood build",
                "pass": compiled,
                "detail": "Static policy and runner built"
                if compiled
                else "Policy build failed",
            }
        ]
        skip = "" if compiled else "Skipped after build failure"
        for name, route, request, expected in cases():
            if skip:
                checks.append(
                    {"name": name, "pass": False, "detail": skip, "skipped": True}
                )
                continue
            status, stdout, stderr = build.execute(
                config,
                program,
                route,
                payload=json.dumps(request).encode(),
            )
            passed = status == 0 and not stderr and valid(stdout, expected)
            # The review may reach a worker on retry. Expose no compiler or
            # candidate output, including validation strings.
            if status == -1:
                detail = "Policy check timed out"
                skip = "Skipped after timeout"
            elif status or stderr:
                detail = "Policy check failed to run"
            elif isinstance(expected, tuple):
                detail = (
                    f"Reject with a boolean error naming {expected[0]}"
                    if "bool" in expected
                    else "Reject the unsupported request"
                )
            else:
                detail = f"Preserve the expected {route} fields and types"
            checks.append({"name": name, "pass": passed, "detail": detail})
        return checks
