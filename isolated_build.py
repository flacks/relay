"""Bounded, two-stage Blood builds for the fixtures and pinned Relay sources."""

import json
import os
import stat
import tempfile
from pathlib import Path

import parcel
import worker_pipe

PROJECT = "Folio"
FILE = "pages.blood"
INITIAL = """namespace folio

// Each page holds 20 items. Empty input needs zero pages.
// Count a partially filled page too, including near the u64 limit.
fn page_count(items: u64) -> u64 {
    items / 20
}
"""
FIXED = {
    "package.blood": """Package {
    name: "folio"
    version: "0.1.0"
    entry: "folio.main"
}
""",
    "main.blood": r"""namespace folio

pub fn main() needs { std.sys.Stdio, std.sys.Env } fails { std.sys.IoError } {
    let args = std.os.args()
    let count = std.num.parse_u64(args[0]) ?? 0
    let pages = page_count(count)
    std.sys.Stdio.write_out("$pages\n")?
}
""",
}
# Only reviewed package inputs are mounted in the compiler namespace.
RELAY_SOURCES = (
    "archive.blood",
    "context.blood",
    "contracts.blood",
    "docs.blood",
    "domain.blood",
    "engine.blood",
    "guides.blood",
    "investigation.blood",
    "library.blood",
    "main.blood",
    "navigation.blood",
    "package.blood",
    "source.blood",
    "tests.blood",
    "tools.blood",
)
ROOT = Path(__file__).resolve().parent


def configuration():
    path = os.environ.get("RELAY_BUILD_TOOLS")
    if not path:
        raise ValueError("No isolated build toolchain configured.")
    # The private runner reads and verifies the manifest itself on every call.
    return Path(path).absolute()


def _runner(config, action, **request):
    binary = ROOT / "relay-runner"
    if not binary.is_file():
        binary = ROOT / "build" / "relay-runner"
    if not binary.is_file():
        raise ValueError("Build relay-runner before using isolated checks.")
    # Last-resort watchdog. Each child also has an independent wall deadline
    # in Blood. Scratch output never shares the compiler's writable mount.
    timeout = {"build": 40, "fixtures": 60, "policy": 75}.get(action, 8)
    with (
        tempfile.TemporaryDirectory(prefix="relay-capture-") as capture,
        worker_pipe.channel([binary, config], {}, timeout=timeout) as send,
    ):
        reply = send({"action": action, "capture": capture, **request})
    if reply.get("op") != "done" or not isinstance(reply.get("result"), dict):
        raise ValueError("Incomplete isolated check.")
    return reply["result"]


def namespace(config, *, compile_stage):
    """Inspect the same prefixes the runner uses for the isolation probes."""
    return _runner(
        config, "inspect", target="compiler" if compile_stage else "runtime"
    )["prefix"]


def _status(result):
    return result["status"], result["stdout"], result["stderr"]


def build(config, src, dest, sources=(FILE, *FIXED)):
    profiles = {
        (FILE, *FIXED): "folio",
        (*parcel.SOURCES, "package.blood", "main.blood"): "parcel",
        RELAY_SOURCES: "relay",
    }
    target = profiles.get(tuple(sources))
    if not target:
        raise ValueError("No isolated build registered for these sources.")
    return _status(
        _runner(
            config,
            "build",
            target=target,
            source=str(src.absolute()),
            dest=str(dest.absolute()),
        )
    )


def execute(config, program, *args, payload=None, timeout_ms=4000):
    if payload is not None and len(payload) > 4096:
        raise ValueError("Engine input too large.")
    return _status(
        _runner(
            config,
            "case",
            program=str(program.absolute()),
            args=list(map(str, args)),
            input=(payload or b"").decode(),
            timeout=timeout_ms,
        )
    )


def tests(worktree, project=PROJECT):
    if project == parcel.PROJECT:
        target, fixed = "parcel", parcel.FIXED
    elif project == PROJECT:
        target, fixed = "folio", FIXED
    else:
        raise ValueError("No build registered.")
    for name, body in fixed.items():
        path = worktree / name
        if (
            path.resolve(strict=True) != path.absolute()
            or not stat.S_ISREG(path.lstat().st_mode)
            or path.read_bytes() != body.encode()
        ):
            raise ValueError("Blood harness differs from its registered version.")
    with tempfile.TemporaryDirectory(prefix="relay-blood-") as dest:
        return _runner(
            configuration(),
            "fixtures",
            target=target,
            source=str(worktree.absolute()),
            dest=dest,
        )["checks"]


DOC_CHECKS = (
    "Documentation files",
    "Page titles",
    "Code fences",
    "Local links",
    "Whitespace",
)
RELAY_CASES = (
    ("Ordinary link", "[Peek](peek/README.md)", True),
    ("Broken link", "[Bad](missing.md)", False),
    (
        "Inline code example",
        "Écrire `[foo](missing.md)` → [Aperçu](peek/README.md)",
        True,
    ),
    ("Double backtick example", "Try ``a` [foo](missing.md)``", True),
    ("Broken link before code", "[Bad](missing.md) and `example`", False),
    ("Broken link after code", "`example` and [Bad](missing.md)", False),
    ("Mismatched closing run", "Try `[Bad](missing.md)``", False),
    ("Unclosed code span", "An unmatched ` before [Bad](missing.md)", False),
    ("Fenced example", "```md\n[foo](missing.md)\n```", True),
)


def valid_doc_reply(raw, links_ok):
    # Treat the candidate's report as untrusted. A malformed reply is never
    # evidence that the engine rejected a broken link.
    try:
        rows = json.loads(
            raw,
            object_pairs_hook=lambda pairs: dict(pairs) if len(pairs) == 3 else None,
        )
    except (ValueError, RecursionError):
        return False
    return (
        isinstance(rows, list)
        and len(rows) == len(DOC_CHECKS)
        and all(
            isinstance(row, dict)
            and row.get("name") == label
            and row.get("pass") is (links_ok if label == "Local links" else True)
            and isinstance(row.get("detail"), str)
            and row["detail"].strip()
            for row, label in zip(rows, DOC_CHECKS, strict=True)
        )
    )


def doc_cases():
    for name, body, links_ok in RELAY_CASES:
        yield (
            name,
            {
                "snapshots": [
                    {"path": "README.md", "text": f"# Relay\n{body}\n"},
                    {"path": "peek/README.md", "text": "# Peek\n"},
                ]
            },
            links_ok,
            "Expected valid links" if links_ok else "Expected broken link detection",
        )


def relay_tests(worktree):
    """Exercise the pinned package's documentation checks."""
    return run_engine_cases(worktree, ("markdown",))


NAV_FILE = "src/demo"


def navigation_cases():
    body = "earlier\n\nCafé NeEdLe here\nlast"

    def case(name, detail, step, match=None, text=body, *, exact=None):
        editing = step["action"] in ("replace", "patch")
        payload = {
            "op": "answer",
            "task": {"stage": "Working", "edit": editing, "turn": 1},
            "text": json.dumps(step),
            "snapshots": [{"path": NAV_FILE, "text": text, "opened": editing}],
        }
        if exact:
            payload["snapshots"].append({"path": exact, "text": "archive"})
        return name, payload, (step["action"], exact or NAV_FILE, match), detail

    def read(path):
        return {"action": "read", "path": path}

    yield case(
        "Plain read",
        "Keep the original file header and text",
        read(NAV_FILE),
        lambda r: r == f"{NAV_FILE}\n{body}",
    )
    for name, path in (
        ("Archived range", f"{NAV_FILE}:12-20"),
        ("Exact path first", f"{NAV_FILE}:2"),
    ):
        yield case(
            name,
            "Prefer the exact registered path over a line selector",
            read(path),
            lambda r, path=path: r == f"{path}\narchive",
            exact=path,
        )
    yield case(
        "First line",
        "Use one-based line numbers",
        read(f"{NAV_FILE}:1"),
        lambda r: r.startswith(f"{NAV_FILE}:1: earlier\n"),
    )
    yield case(
        "Numbered excerpt",
        "Count blank lines and start at line 3",
        read(f"{NAV_FILE}:3"),
        lambda r: (
            r.rstrip("\n") == f"{NAV_FILE}:3: Café NeEdLe here\n{NAV_FILE}:4: last"
        ),
    )
    yield case(
        "Bounded excerpt",
        "Keep numbered excerpts within 2400 UTF-8 bytes",
        read(f"{NAV_FILE}:2"),
        lambda r: (
            r.startswith(f"{NAV_FILE}:2: " + "桜" * 32)
            and "earlier" not in r
            and len(r.encode()) <= 2400
        ),
        "earlier\n" + "桜" * 920,
    )
    for name, path in (
        ("Zero line", f"{NAV_FILE}:0"),
        ("Invalid number", f"{NAV_FILE}:2x"),
        ("Overflow", f"{NAV_FILE}:18446744073709551617"),
        ("Past end", f"{NAV_FILE}:5"),
        ("Unknown file", "missing:1"),
    ):
        yield case(name, "Block a read with an invalid line or path", read(path))
    edit = {"path": f"{NAV_FILE}:3", "before": "NeEdLe", "after": "changed"}
    yield case(
        "Replace alias",
        "Require exact file paths for replacements",
        {"action": "replace", **edit},
    )
    yield case(
        "Patch alias",
        "Require exact file paths in patches",
        {"action": "patch", "edits": [edit]},
    )
    search = {"action": "search", "query": "nEEdle"}
    yield case(
        "Ordinary search",
        "Keep the matching line and original case",
        search,
        lambda r: r.rstrip("\n") == f"{NAV_FILE}:3: Café NeEdLe here",
    )
    yield case(
        "Late search match",
        "Show context around a late match without splitting UTF-8",
        search,
        lambda r: (
            r.startswith(f"{NAV_FILE}:2: ")
            and "near NeEdLe here" in r
            and len(r.encode()) <= 980
        ),
        "earlier\n" + "桜" * 660 + " near NeEdLe here " + "ø" * 260,
    )


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError
    return data


def valid_navigation_reply(raw, expected):
    action, path, match = expected
    try:
        reply = json.loads(raw, object_pairs_hook=_unique)
        if (
            not isinstance(reply, dict)
            or reply["error"] != ""
            or reply["changes"] != []
            or reply["opened"] != []
        ):
            return False
        result = reply["result"]
        if not isinstance(result, str) or "\ufffd" in result:
            return False
        if match is None:
            return (
                reply["task"]["stage"] == "Blocked"
                and reply["kind"] == "blocked"
                and reply["effect"] == ""
                and not result
            )
        if reply["task"]["stage"] != "Working" or reply["kind"] != action:
            return False
        if action == "read":
            if reply["effect"] != "read" or reply["step"]["path"] != path:
                return False
        elif reply["effect"] != "inspect":
            return False
        return match(result)
    except (KeyError, ValueError, TypeError, RecursionError):
        return False


def navigation_tests(worktree):
    """Check snapshot-only reads and search through the normal answer path."""
    return run_engine_cases(worktree, ("navigation",))


def source_cases():
    for name, writable in [("Editable excerpt", True), ("Reference excerpt", False)]:
        step = {"action": "read", "path": NAV_FILE, "line": 2, "end": 2}
        yield (
            name,
            {
                "op": "answer",
                "task": {"stage": "Working", "scope": "context", "edit": True},
                "text": json.dumps(step),
                "snapshots": [
                    {"path": NAV_FILE, "text": "a\nb\nc", "writable": writable}
                ],
            },
            [2] if writable else [],
            "Grant access only to complete, writable lines in the requested range",
        )


def valid_source_reply(raw, visible):
    try:
        reply = json.loads(raw, object_pairs_hook=_unique)
        return (
            reply["task"]["stage"] == "Working"
            and reply["kind"] == "read"
            and reply["effect"] == "inspect"
            and reply["step"]["path"] == NAV_FILE
            and reply["result"] == f"{NAV_FILE}:2: b\n"
            and reply["visible"] == visible
            and all(type(i) is int for i in reply["visible"])
            and reply["changes"] == []
            and reply["opened"] == []
            and reply["error"] == ""
        )
    except (KeyError, TypeError, ValueError, RecursionError):
        return False


def context_cases():
    # Real request shapes, synthetic content only. A snapshot is available to
    # local tools but its text must never be copied into the range prompt.
    for name, worker, scope, files, kind, result in [
        (
            "Selected evidence",
            "openai",
            "ranges-0123456789abcdef",
            ["src/grid.ts"],
            "evidence",
            "Reading row 17",
        ),
        (
            "Repair direction",
            "strata",
            "context",
            ["context.blood", "contracts.blood"],
            "repair",
            "Syntax check failed",
        ),
    ]:
        request = {
            "op": "request",
            "task": {
                "project": "Relay code" if scope == "context" else "Sample",
                "scope": scope,
                "edit": True,
                "worker": worker,
                "model": "fixture",
                "effort": "medium",
                "title": "Fix row sizing",
                "turn": 3,
            },
            "files": files,
            "snapshots": [
                {"path": files[0], "text": "UNREQUESTED body"},
                {"path": "other.ts", "text": "UNREQUESTED sibling", "writable": False},
            ],
            "events": [
                {"kind": "guide", "text": "UNREQUESTED previous direction"},
                {"kind": "guide", "text": "Preserve units"},
                {"kind": kind, "text": result},
            ],
        }
        required = (*files, '"read"', "Preserve units", result)
        yield (
            name,
            request,
            (worker, required),
            "Keep requested evidence and direction without copying file bodies",
        )


def valid_context_reply(raw, expected):
    worker, required = expected
    try:
        reply = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(reply, dict) or reply.pop("model") != "fixture":
            return False
        if worker == "openai":
            prompt = reply.pop("input")
            limit = reply.pop("max_output_tokens")
            if reply.pop("store") is not False or reply != {
                "effort": "medium",
                "speed": "standard",
            }:
                return False
        else:
            messages = reply.pop("messages")
            limit = reply.pop("max_tokens")
            if reply.pop("stream") is not False or reply:
                return False
            prompt = messages[0]["content"]
            if messages != [{"role": "user", "content": prompt}]:
                return False
        return (
            type(limit) is int
            and limit == 1800
            and isinstance(prompt, str)
            and len(prompt.encode()) <= 20_000
            and "UNREQUESTED" not in prompt
            and all(text in prompt for text in required)
        )
    except (KeyError, IndexError, ValueError, TypeError, RecursionError):
        return False


def context_tests(worktree):
    return run_engine_cases(worktree, ("context",))


ENGINE_SUITES = {
    "markdown": (("engine", "docs"), doc_cases, valid_doc_reply),
    "navigation": (("engine",), navigation_cases, valid_navigation_reply),
    "context": (("engine",), context_cases, valid_context_reply),
    "source": (("engine",), source_cases, valid_source_reply),
}


def run_engine_cases(worktree, suites):
    """Compile once for all selected suites. Isolate each synthetic request."""
    suites = tuple(suites)
    if not suites or any(key not in ENGINE_SUITES for key in suites):
        raise ValueError("Expected registered Relay checks.")
    cases = []
    for key in suites:
        args, make_cases, validate = ENGINE_SUITES[key]
        cases.extend((args, validate, case) for case in make_cases())
    config = configuration()
    for name in RELAY_SOURCES:
        if not stat.S_ISREG((worktree / name).lstat().st_mode):
            raise ValueError("Expected regular Relay source files.")
    with tempfile.TemporaryDirectory(prefix="relay-package-") as tmp:
        dest = Path(tmp)
        status, _, _ = build(config, worktree, dest, RELAY_SOURCES)
        exe = dest / "folio"
        compiled = status == 0 and not exe.is_symlink() and exe.is_file()
        # Reports can be sent to a worker on retry. Never include diagnostics
        # or candidate output, which may contain source outside its edit scope.
        detail = "Release build succeeded" if compiled else "Release build failed"
        if status == -1:
            detail = "Release build timed out"
        checks = [{"name": "Blood build", "pass": compiled, "detail": detail}]
        for args, validate, (name, request, expected, detail) in cases:
            if not compiled:
                checks.append(
                    {
                        "name": name,
                        "pass": False,
                        "skipped": True,
                        "detail": "Skipped after build failure",
                    }
                )
                continue
            payload = json.dumps(request, ensure_ascii=False).encode()
            status, out, err = execute(config, exe, *args, payload=payload)
            ok = status == 0 and not err and validate(out, expected)
            if status == -1:
                detail = "Engine check timed out"
            elif status or err:
                detail = "Engine check failed to run"
            checks.append({"name": name, "pass": ok, "detail": detail})
        return checks
