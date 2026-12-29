"""Single-operator loopback host. Run the Blood engine on each state transition."""

import gzip
import hashlib
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
from contextlib import contextmanager, suppress
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import batched
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import adapters
import continuity
import git_project
import guides
import learning
import library
import project_bundle
import project_plan
import related
import reviews
import source_ask
from adapters import (
    PROJECTS,
    check,
    completion,
    matrix_preview,
    memory_preview,
    memory_search,
)

ROOT = Path(__file__).resolve().parent


def native(name):
    return next((p for p in (ROOT / name, ROOT / "build" / name) if p.is_file()), None)


PEEK_READER = native("relay-peek")
WORKER = native("relay-worker")
DB = Path(os.environ.get("STATE_DIRECTORY", ROOT / ".state")) / "relay.sqlite3"
# Set only from an offline, operator-supplied source export.
SOURCE = None
LIBRARY = None
LIBRARY_EDITOR = None
LIBRARY_LOCK = threading.Lock()
LIBRARY_REVIEWS = {}
EDIT_ROUTES = {
    "/api/library/" + action for action in ("history", "version", "preview", "commit")
}
PROJECT_BUNDLES = {}
ALERTS = threading.Event()
MATRIX_LOCK = threading.Lock()
WORKER_LOCK = threading.Lock()
MATRIX_ROUTES = {"/api/matrix/devices": "devices", "/api/matrix/approve": "approve"}


def load_projects(directory):
    """Only operator-installed bundles can register external projects."""
    bundles = {}
    reserved = {
        name.casefold()
        for name in (*PROJECTS, *git_project.READ_ONLY, *git_project.PINNED, "Relay")
    }
    for path in sorted(directory.glob("relay-project-*")):
        bundle = project_bundle.load(path)
        name = bundle["project"]
        key = bundle["profile"]
        if name.casefold() in reserved or key not in project_bundle.PROFILE_NAMES:
            raise ValueError("Duplicate project name or missing project checks.")
        reserved.add(name.casefold())
        bundles[name] = bundle
    return bundles


def load_source(path):
    # A systemd credential has a fixed name. Detect gzip by content and
    # bound the expanded input as well as the bytes on disk.
    limit = 2 * 1024 * 1024
    if path.stat().st_size > limit:
        raise ValueError("Oversized snapshot.")
    with path.open("rb") as stream:
        if stream.peek(2)[:2] == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=stream, mode="rb") as src:
                raw = src.read(limit + 1)
        else:
            raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Oversized snapshot.")
    data = json.loads(raw)
    if (
        set(data) != {"name", "files", "revision", "routes", "history"}
        or data["name"] != "Relay"
        or not data["files"]
    ):
        raise ValueError("Unexpected snapshot format.")
    return data


PUBLIC = {
    "memory",
    "note",
    "checkpoint",
    "priority",
    "assign",
    "start",
    "resume",
    "stop",
    "accept",
    "guide",
    "revise",
}


def dump(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def ask_source(data):
    return source_ask.investigate(SOURCE, data, engine, completion)


def engine(*mode, **data):
    return invoke([ROOT / "relay", "engine", *mode], data)


def invoke(command, data):
    out = subprocess.run(
        command,
        input=dump(data),
        capture_output=True,
        text=True,
        env={"LANG": "C.UTF-8"},
        timeout=8,
        check=True,
    )
    result = json.loads(out.stdout)
    if isinstance(result, dict) and result.get("error"):
        raise ValueError(result["error"])
    return result


@contextmanager
def transaction(write=False):
    c = sqlite3.connect(DB, timeout=8, isolation_level=None)
    c.row_factory = sqlite3.Row
    try:
        c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield c
        c.commit()
    finally:
        c.close()


def task(c, tid):
    row = c.execute("SELECT data FROM tasks WHERE id=?", (tid,)).fetchone()
    if not row:
        raise ValueError("Unknown task")
    return decode_task(row[0])


def decode_task(raw):
    record = json.loads(raw)
    if record["worker"] == "openai" and not record.get("effort"):
        record["effort"] = "medium"
    record.setdefault("speed", "standard")
    return record


def event(c, tid, kind, text):
    return c.execute(
        "INSERT INTO events(task,kind,text) VALUES(?,?,?)", (tid, kind, text)
    ).lastrowid


def activity_text(t, event):
    # Older static reviews used the generic build label. Preserve the stored log.
    if event["kind"] == "testing" and git_project.selected(t.get("scope")):
        event["text"] = event["text"].replace(
            "Building and running isolated checks against ",
            "Running static file checks against ",
            1,
        )
    return event


def log(c, t, before):
    rows = c.execute(
        "SELECT * FROM events WHERE task=? AND seq<? ORDER BY seq DESC LIMIT 61",
        (t["id"], before),
    ).fetchall()
    events = [activity_text(t, dict(e)) for e in reversed(rows[:60])]
    if any(e["kind"] == "suggestion" for e in events):
        link = c.execute(
            """SELECT s.suggestion, k.lesson FROM lesson_sources s
                        JOIN lesson_keys k ON k.id=s.rule AND k.current=1
                        WHERE s.task=?""",
            (t["id"],),
        ).fetchone()
        if link:
            for e in events:
                if e["seq"] == link["suggestion"]:
                    e["skill"] = link["lesson"]
    return events, len(rows) > 60


def worker_start(c, t):
    # Activity stays searchable by the operator across forks. A worker on a
    # pinned fork gets the inherited files and its own instructions only.
    if not t["parent"] or not git_project.is_pinned(t):
        return 0
    seq = c.execute(
        "SELECT max(seq) FROM events WHERE task=? AND kind='fork'", (t["id"],)
    ).fetchone()[0]
    if seq is None:
        raise ValueError("Fork boundary missing.")
    return seq


def matches(c, tid, phrase, limit, first=0):
    # Return citations and full events for the UI. The model receives only
    # an excerpt around each match, including hits late in a long event.
    phrase = phrase.strip()
    if not 2 <= len(phrase) <= 100:
        raise ValueError("Use 2–100 characters.")
    return [
        dict(r)
        for r in c.execute(
            """
        SELECT seq,kind,text,at,instr(lower(text),lower(?)) AS idx
        FROM events WHERE task=? AND seq>=? AND kind NOT IN ('recall','skill','suggestion','reference')
        AND instr(lower(text),lower(?))>0 ORDER BY seq DESC LIMIT ?
    """,
            (phrase, tid, first, phrase, limit),
        )
    ]


def import_transcript(project, title, raw):
    if len(raw) > 7500000:
        raise ValueError("Choose a JSONL export under 7.5 MB.")
    result = subprocess.run(
        [ROOT / "relay", "engine", "archive"],
        input=raw,
        env={"LANG": "C.UTF-8"},
        capture_output=True,
        timeout=30,
        check=True,
    )
    messages = json.loads(result.stdout)
    if not messages:
        raise ValueError("No visible messages in export.")
    with transaction(True) as c:
        t = new(c, project, title)
        for msg in messages:
            text = msg["text"]
            for i in range(0, len(text), 4000):
                event(c, t["id"], msg["kind"], text[i : i + 4000])
        event(
            c,
            t["id"],
            "import",
            f"{len(messages)} visible messages. No native session state or tools.",
        )
        return t


def pinned_snapshot(project, scope=""):
    # A trusted offline export supplies the only project files. Neither a
    # browser request nor a worker may supply checkout names or contents.
    if not SOURCE or not re.fullmatch("[0-9a-f]{40}", SOURCE["revision"]):
        return None
    if project == git_project.CODE and not os.environ.get("RELAY_BUILD_TOOLS"):
        return None
    paths = git_project.pinned_inputs(project)
    rows = [f for f in SOURCE.get("files", []) if f["path"] in paths]
    files = {row["path"]: row["text"] for row in rows}
    if (
        len(rows) != len(paths)
        or set(files) != set(paths)
        or not valid_edit(
            project, {p: files[p] for p in git_project.writable(project, scope)}, scope
        )
    ):
        return None
    return files


def repository_version(project, revision, scope, files):
    # A path list alone is not a binding if an offline export is replaced.
    data = dump([project, revision, scope, files])
    return hashlib.sha256(data.encode()).hexdigest()


def repository_info(version, files):
    return {
        "version": version,
        "files": list(files),
        "bytes": sum(len(body.encode()) for body in files.values()),
    }


def repository_candidate(project, revision, scope, targets):
    if project == git_project.CODE:
        rows = SOURCE["files"]
        files = {r["path"]: r["text"] for r in rows if r["path"] not in targets}
    else:
        files = PROJECT_BUNDLES[project].get("references", {})
    if not files:
        return "", {}
    files = dict(sorted(files.items()))
    return repository_version(project, revision, scope, files), files


def describe_scope(project, revision, key, scope, targets):
    info = scope.describe(key)
    if fits_repository(targets, key):
        version, extra = repository_candidate(project, revision, key, targets)
        if version:
            info["repository"] = repository_info(version, extra)
    return info


def fits_repository(files, scope):
    size = sum(len(path.encode()) + len(body.encode()) for path, body in files.items())
    return size <= (
        project_bundle.MAX_RANGES
        if git_project.ranged(scope)
        else project_bundle.MAX_WITH_REFERENCES
    )


def saved_repository(c, task):
    version = task.get("repository")
    if not version:
        return {}
    row = c.execute(
        "SELECT files FROM repository_snapshots WHERE version=?", (version,)
    ).fetchone()
    if row:
        files = json.loads(row[0])
        if (
            repository_version(task["project"], task["sourceRev"], task["scope"], files)
            == version
        ):
            return files
    raise ValueError("The saved repository snapshot is unavailable.")


def available_scopes():
    result = []
    for key, scope in git_project.SCOPES.items():
        snapshot = pinned_snapshot(git_project.CODE, key)
        if snapshot:
            targets = {path: snapshot[path] for path in scope.files}
            result.append(
                describe_scope(
                    git_project.CODE, SOURCE["revision"], key, scope, targets
                )
            )
    return result


def bundle_key(bundle):
    if bundle["profile"] == "ranges":
        return project_bundle.ranges_scope(bundle["files"])
    if bundle["profile"] == "files":
        return project_bundle.files_scope(bundle["files"])
    return bundle["profile"]


def available(bundle):
    return bundle["profile"] in project_bundle.SELECTED_PROFILES or bool(
        os.environ.get("RELAY_BUILD_TOOLS")
    )


def registered_projects():
    """The catalog discloses file names and test policy, never source text."""
    scopes = available_scopes()
    result = []
    if scopes:
        result.append(
            {
                "project": git_project.CODE,
                "revision": SOURCE["revision"],
                "scopes": scopes,
            }
        )
    for project, bundle in PROJECT_BUNDLES.items():
        if available(bundle):
            key = bundle_key(bundle)
            scope = git_project.task_scope(
                {"project": project, "scope": key}, bundle["files"]
            )
            result.append(
                {
                    "project": project,
                    "revision": bundle["revision"],
                    "scopes": [
                        describe_scope(
                            project, bundle["revision"], key, scope, bundle["files"]
                        )
                    ],
                }
            )
    return result


def valid_edit(project, files, scope=""):
    limit = project_bundle.MAX_SOURCE
    if git_project.ranged(scope):
        limit = project_bundle.MAX_RANGES - sum(map(len, files))
    elif git_project.selected(scope):
        limit -= sum(map(len, files))
    return (
        set(files) == set(git_project.writable(project, scope, files))
        and not any(re.search(r"[\x00-\x08\x0b-\x1f\x7f]", v) for v in files.values())
        and sum(len(v.encode()) for v in files.values()) <= limit
    )


def registration_matches(t, bundle, files):
    if not bundle or not available(bundle):
        return False
    if bundle_key(bundle) != (t.get("registration") or t["scope"]):
        return False
    if t.get("registration"):
        # Keep access pinned to the original grant. Withdrawing a reference
        # from the registration also disables new runs that would edit it.
        return all(
            name in bundle["files"] or name in bundle.get("references", {})
            for name in files
        )
    return True


def expansion(c, t, paths, reason):
    """Resolve names only against the saved task and trusted check profiles."""
    refs = saved_repository(c, t)
    files = json.loads(
        c.execute("SELECT files FROM tasks WHERE id=?", (t["id"],)).fetchone()[0]
    )
    if (
        not 1 <= len(paths) <= 4
        or len(set(paths)) != len(paths)
        or not set(paths) <= refs.keys() - files.keys()
    ):
        raise ValueError("Choose distinct read-only files from this task.")
    paths = sorted(paths)
    additions = {p: refs[p] for p in paths}
    targets = files | additions
    project = t["project"]
    repo = git_project.task_repository(DB.parent, t)
    if project == git_project.CODE:
        if not set(targets) <= set(git_project.EXPANDABLE):
            raise ValueError("No isolated checks registered for this file.")
        key = git_project.expansion_key(targets)
        if any(
            git_project.git(repo, "show", t["base"] + ":" + p) != refs[p] for p in paths
        ):
            raise ValueError("Additional files must match this task's build inputs.")
        seed = None
    elif git_project.selected(t["scope"]):
        key = project_bundle.ranges_scope(targets)
        bundle = PROJECT_BUNDLES.get(project)
        if (
            not registration_matches(t, bundle, files)
            or bundle["revision"] != t["sourceRev"]
        ):
            raise ValueError(
                "Registration changed. Create a task on the current snapshot."
            )
        originals = bundle["files"] | bundle.get("references", {})
        if any(originals.get(p) != body for p, body in refs.items()):
            raise ValueError("The registered reference files changed.")
        # An expanded checkout has a different path set. Never silently
        # include a prior fork's accepted commit in its next review diff.
        if any(
            git_project.git(repo, "show", t["base"] + ":" + p) != originals.get(p)
            for p in files
        ):
            raise ValueError(
                "Expand from the registered revision before committing this fork."
            )
        seed = {p: originals[p] for p in sorted(targets)}
    else:
        raise ValueError("This project has fixed edit targets.")
    if not valid_edit(project, targets, key):
        raise ValueError("Keep the combined edit targets within 128 KiB of LF text.")
    preview = {
        "paths": [{"path": p, "bytes": len(refs[p].encode())} for p in paths],
        "reason": reason,
        "scope": git_project.scope_info({**t, "scope": key}, targets),
        "totalBytes": sum(
            len(p.encode()) + len(text.encode()) for p, text in targets.items()
        ),
    }
    binding = [t["id"], t["base"], t["scope"], t["repository"], targets, preview]
    preview["version"] = hashlib.sha256(dump(binding).encode()).hexdigest()
    return preview, targets, seed, {p: v for p, v in refs.items() if p not in additions}


def pending_scope(c, t):
    if not t.get("pendingScope"):
        return None
    row = c.execute(
        "SELECT data FROM scope_requests WHERE task=?", (t["id"],)
    ).fetchone()
    if not row:
        raise ValueError("Missing scope request.")
    preview = json.loads(row[0])
    if preview["version"] != t["pendingScope"]:
        raise ValueError("Scope request changed.")
    return preview


def decide_scope(c, t, data):
    preview = pending_scope(c, t)
    if (
        not preview
        or set(data) != {"op", "id", "rev", "version"}
        or type(data["id"]) is not int
        or type(data["rev"]) is not int
        or data["version"] != preview["version"]
    ):
        raise ValueError("Reopen the task and check the current scope request.")
    paths = [row["path"] for row in preview["paths"]]
    direction = "Declined. Keep these files read-only and do not request them again"
    if data["op"] == "approve-scope":
        project, revision = t["project"], t["sourceRev"]
        fresh, files, seed, remaining = expansion(c, t, paths, preview["reason"])
        if fresh["version"] != preview["version"]:
            raise ValueError("Scope changed. Review the request again.")
        key = fresh["scope"]["id"]
        if seed is not None:
            t["base"] = git_project.seed(DB.parent, project, revision, seed, key)
            t["registration"] = t.get("registration") or t["scope"]
        t["scope"] = key
        t["repository"] = ""
        if remaining:
            t["repository"] = repository_version(project, revision, key, remaining)
            c.execute(
                "INSERT OR IGNORE INTO repository_snapshots VALUES(?,?)",
                (t["repository"], dump(remaining)),
            )
        c.execute("UPDATE tasks SET files=? WHERE id=?", (dump(files), t["id"]))
        direction = (
            "Approved as additional targets. Read again before editing in edit mode"
        )
    c.execute("DELETE FROM scope_requests WHERE task=?", (t["id"],))
    return apply(c, t, data["op"], text=direction + " — " + ", ".join(paths))["task"]


def new(
    c,
    project,
    title,
    parent=0,
    *,
    investigation=None,
    assignment=None,
    source_rev="",
    scope="",
    repository="",
):
    snapshot = None
    bundle = PROJECT_BUNDLES.get(project)
    tracked = project in git_project.PINNED or bundle is not None
    pinned = project == "Relay" and (bool(parent) or investigation is not None)
    if (project not in PROJECTS and not pinned and not tracked) or not 1 <= len(
        title.strip()
    ) <= 240:
        raise ValueError("Choose a project and a short task title.")
    files = PROJECTS.get(project)
    if bundle is not None:
        if not available(bundle):
            raise ValueError("Project checks unavailable.")
        if not parent and (
            scope != bundle_key(bundle) or source_rev != bundle["revision"]
        ):
            raise ValueError("Project snapshot changed. Refresh the project list.")
    elif project == git_project.CODE and not parent:
        scope = scope or git_project.DEFAULT_SCOPE
        if scope not in git_project.SCOPES:
            raise ValueError("Choose a registered Relay code scope.")
    elif scope:
        raise ValueError("Select a scope only when creating a code task.")
    if tracked and not parent:
        snapshot = (
            bundle["files"] if bundle is not None else pinned_snapshot(project, scope)
        )
        if not snapshot or (bundle is None and SOURCE["revision"] != source_rev):
            raise ValueError("Source snapshot changed. Reload the board.")
        files = {
            path: snapshot[path]
            for path in git_project.writable(project, scope, snapshot)
        }
    elif not tracked and source_rev:
        raise ValueError("This project has no source snapshot.")
    choice = assignment or adapters.DEFAULT
    if investigation:
        info, files, key = investigation
        previous = c.execute(
            "SELECT task,data FROM investigations WHERE request_key=?", (key,)
        ).fetchone()
        if previous:
            saved = task(c, previous["task"])
            if saved["title"] != title.strip() or json.loads(previous["data"]) != info:
                raise ValueError("This answer already has a task. Check the board.")
            return saved
    if parent:
        source = task(c, parent)
        if source.get("pendingScope"):
            raise ValueError("Decide the pending scope request before forking.")
        if source["stage"] == "Working" or source["project"] != project:
            raise ValueError("Stop the parent first.")
        source_rev = source.get("sourceRev", "")
        if git_project.is_code(source):
            scope = source.get("scope") or git_project.DEFAULT_SCOPE
        choice = {k: source[k] for k in adapters.DEFAULT if k in source}
        files = json.loads(
            c.execute("SELECT files FROM tasks WHERE id=?", (parent,)).fetchone()[0]
        )
        if bundle is not None and not registration_matches(source, bundle, files):
            raise ValueError("Project policy changed. Start a new task.")
    if tracked and not valid_edit(project, files, scope):
        raise ValueError("These files do not match the selected scope.")
    if parent:
        repository = source.get("repository", "")
    if repository:
        if not scope or not tracked or not fits_repository(files, scope):
            raise ValueError(
                "Repository access requires a registered scope within its byte limit."
            )
        if parent:
            saved_repository(c, source)
        else:
            version, extra = repository_candidate(project, source_rev, scope, files)
            if not extra or version != repository or files.keys() & extra.keys():
                raise ValueError(
                    "Repository changed. Review the read-only files again."
                )
            c.execute(
                "INSERT OR IGNORE INTO repository_snapshots VALUES(?,?)",
                (version, dump(extra)),
            )
    base = ""
    if tracked or project in git_project.REGISTERED:
        if parent and source.get("commit"):
            run = last_start(c, parent)
            base = source["commit"]
            git_project.confirm(DB.parent, source, run, receipt(c, run), base)
        else:
            base = (
                source["base"]
                if parent
                else git_project.seed(DB.parent, project, source_rev, snapshot, scope)
            )
    tid = c.execute("INSERT INTO tasks(files) VALUES(?)", (dump(files),)).lastrowid
    record = {
        "id": tid,
        "title": title.strip(),
        "stage": "Ready",
        **choice,
        "project": project,
        "sourceRev": source_rev,
        "scope": scope,
        "parent": parent,
        "rev": 0,
        "brief": "",
        "priority": False,
        "turn": 0,
        "budget": 6,
        "paused": False,
        "progress": "",
        "edit": False,
        "base": base,
        "commit": "",
    }
    if parent and source.get("registration"):
        record["registration"] = source["registration"]
    if repository:
        record["repository"] = repository
    if investigation:
        c.execute(
            "INSERT INTO investigations(task,request_key,data) VALUES(?,?,?)",
            (tid, key, dump(info)),
        )
    if parent:
        if pinned:
            c.execute(
                "INSERT INTO investigations(task,data) SELECT ?,data FROM investigations WHERE task=?",
                (tid, parent),
            )
        if not tracked:
            record["brief"] = source["brief"]
        c.execute(
            "INSERT INTO events(task,kind,text,at) SELECT ?,kind,text,at FROM events WHERE task=? ORDER BY seq",
            (tid, parent),
        )
    c.execute("UPDATE tasks SET data=? WHERE id=?", (dump(record), tid))
    event(c, tid, "fork" if parent else "created", title.strip())
    return record


def init(seed=False, recover=True):
    DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with transaction(True) as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS scope_requests(task INTEGER PRIMARY KEY, data TEXT NOT NULL)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS repository_snapshots(version TEXT PRIMARY KEY, files TEXT NOT NULL)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, data TEXT, files TEXT)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, task INTEGER, kind TEXT, text TEXT, at INTEGER DEFAULT (unixepoch()))"
        )
        c.execute("CREATE INDEX IF NOT EXISTS by_task ON events(task,seq)")
        # One receipt per task identifies a committed native start even when
        # the worker process exits before its reply reaches this host.
        c.execute(
            "CREATE TABLE IF NOT EXISTS worker_launches(task INTEGER PRIMARY KEY, run INTEGER NOT NULL, receipt TEXT NOT NULL)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS lessons(id INTEGER PRIMARY KEY, task INTEGER, project TEXT, state TEXT, text TEXT, rev INTEGER DEFAULT 0)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS previews(id INTEGER PRIMARY KEY, task INTEGER, channel TEXT, data TEXT)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS matrix_runs(task INTEGER PRIMARY KEY REFERENCES tasks(id))"
        )
        c.execute("""CREATE TABLE IF NOT EXISTS matrix_outbox(
            preview INTEGER PRIMARY KEY REFERENCES previews(id),
            attempts INTEGER NOT NULL DEFAULT 0, due INTEGER DEFAULT 0)""")
        c.execute(
            "CREATE INDEX IF NOT EXISTS pending_alerts ON matrix_outbox(due) WHERE due IS NOT NULL"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS git_reviews(run INTEGER PRIMARY KEY, result TEXT NOT NULL)"
        )
        c.execute(
            "CREATE TABLE IF NOT EXISTS investigations(task INTEGER PRIMARY KEY, request_key TEXT UNIQUE, data TEXT NOT NULL)"
        )
        c.execute("""
            CREATE TABLE IF NOT EXISTS codex_sessions(
                task INTEGER PRIMARY KEY REFERENCES tasks(id),
                model TEXT NOT NULL, thread TEXT, turn TEXT,
                turns INTEGER NOT NULL DEFAULT 0,
                mode TEXT NOT NULL DEFAULT 'starting',
                CHECK ((mode='starting' AND turns=0 AND thread IS NULL AND turn IS NULL)
                    OR (mode IN ('saved','fork') AND turns>0 AND thread IS NOT NULL AND turn IS NOT NULL))
            )""")
        project_plan.init(c)
        reviews.init(c)
        guides.init(c)
        learning.init(c, engine)
        related.init(c)
        if seed and not c.execute("SELECT 1 FROM tasks LIMIT 1").fetchone():
            new(
                c,
                "Sundial",
                "Fix clock overflow on narrow screens",
                assignment=adapters.LOCAL,
            )
            new(
                c,
                "Fieldnotes",
                "Review the installation guide",
                assignment=adapters.LOCAL,
            )
            new(c, "Canopy", "Check card sizing on mobile", assignment=adapters.LOCAL)
        if not recover:
            return
        if WORKER is None:
            # Source checkout without the native SQLite package.
            for row in c.execute("SELECT data FROM tasks").fetchall():
                t = decode_task(row[0])
                if t["stage"] == "Working":
                    apply(
                        c,
                        t,
                        "interrupted",
                        text="Service restarted. Check the last saved step before resuming.",
                    )
            return
    # Release the schema transaction first. Recovery pauses all incomplete
    # runs in one native commit before the host accepts requests.
    if invoke([WORKER, DB, "recover"], matrix_projects()):
        ALERTS.set()


def session_head(c, tid):
    return c.execute("SELECT * FROM codex_sessions WHERE task=?", (tid,)).fetchone()


def session_info(c, tid):
    head = session_head(c, tid)
    if head:
        return {key: head[key] for key in ("model", "mode", "turns")}


def abandon_turn(c, tid, *, stopped):
    # The provider may have persisted a reply we cannot accept. Keep the
    # last confirmed cutoff, but never append to an uncertain thread head.
    c.execute("UPDATE codex_sessions SET mode='fork' WHERE task=? AND turns>0", (tid,))
    if stopped:
        c.execute("DELETE FROM codex_sessions WHERE task=? AND turns=0", (tid,))


def recent_tools(c, tid):
    rows = c.execute(
        """SELECT kind, CASE WHEN kind IN ('read','edit') THEN substr(text,1,96)
                              ELSE '' END AS text FROM events
           WHERE task=? AND seq>? AND kind IN ('list','read','search','recall','history','edit')
           ORDER BY seq DESC LIMIT 24""",
        (tid, last_start(c, tid)),
    )
    return [dict(row) for row in rows]


def apply(c, t, op, **kw):
    if op in ("observed", "redirect"):
        kw["events"] = recent_tools(c, t["id"])
    d = engine(op=op, task=t, rev=t["rev"], **kw)
    return record(c, t, op, d)


def record(c, t, op, d, inspected=()):
    tid = t["id"]
    if d["effect"] == "scope-request":
        step = d["step"]
        try:
            if not set(step["paths"]) <= set(inspected):
                raise ValueError(
                    "Read each additional target during this run before requesting it."
                )
            preview, *_ = expansion(c, t, step["paths"], step["summary"])
        except ValueError as exc:
            return apply(c, t, "failed", text=str(exc))
        d["task"]["pendingScope"] = preview["version"]
        c.execute("INSERT INTO scope_requests VALUES(?,?)", (tid, dump(preview)))
    if d["uncertainTurn"]:
        abandon_turn(c, tid, stopped=d["task"]["stage"] != "Working")
    c.execute("UPDATE tasks SET data=? WHERE id=?", (dump(d["task"]), tid))
    seq = event(c, tid, d["kind"], d["text"])
    for extra in d["following"]:
        event(c, tid, extra["kind"], extra["text"])
    if op == "revise":
        c.execute("DELETE FROM guide_feedback WHERE task=?", (tid,))
    if d["kind"] == "guide":
        learning.direction(c, t, d, seq)
    if d["kind"] == "accepted":
        learning.accept(c, engine, t, last_start(c, tid), seq, related.enabled())
    if op == "memory" and d["task"]["recall"]:
        req, _ = memory_search(t["project"], t["title"])
        c.execute(
            "INSERT INTO previews(task,channel,data) VALUES(?,'memory-mcp',?)",
            (tid, dump(req)),
        )
    # Capture the route at start. Recovery can run under different settings
    # and must never promote an interrupted simulation to a live alert.
    if d["launch"]:
        if d["kind"] != "started" or op not in ("start", "resume"):
            raise ValueError("Unexpected worker launch.")
        d["runId"] = seq
        if t["project"] in matrix_projects() and adapters.live(t["worker"]):
            c.execute("INSERT INTO matrix_runs VALUES(?)", (tid,))
    elif op == "stop":
        c.execute("DELETE FROM matrix_runs WHERE task=?", (tid,))
    if d["alert"]:
        a = matrix_preview(t["project"], d["alert"], f"relay-{seq}")
        preview = c.execute(
            "INSERT INTO previews(task,channel,data) VALUES(?,'Matrix',?)",
            (tid, dump(a)),
        ).lastrowid
        eligible = c.execute("DELETE FROM matrix_runs WHERE task=?", (tid,)).rowcount
        if eligible and t["project"] in matrix_projects():
            c.execute("INSERT INTO matrix_outbox(preview) VALUES(?)", (preview,))
            ALERTS.set()
    return d


def matrix_projects():
    if not os.getenv("RELAY_MATRIX_SOCKET"):
        return []
    return [*git_project.PINNED, *PROJECT_BUNDLES]


def matrix_request(path, body):
    sender = os.getenv("RELAY_MATRIX_SOCKET")
    if not sender or not MATRIX_LOCK.acquire(blocking=False):
        raise ValueError("Matrix sender busy or unavailable. Try again shortly.")
    try:
        action = MATRIX_ROUTES[path]
        review = adapters.matrix_devices(sender, action, body)
        if action == "approve":
            with transaction(True) as c:
                c.execute("UPDATE matrix_outbox SET due=0 WHERE due IS NOT NULL")
            ALERTS.set()
        return review
    except (KeyError, TypeError, ValueError, OSError, RecursionError, sqlite3.Error):
        raise ValueError(
            "Matrix devices changed or unavailable. Refresh the list."
        ) from None
    finally:
        MATRIX_LOCK.release()


def next_alert():
    """One sender, one durable ticket per opted-in preview. Return seconds to wait."""
    # A wake-up can arrive before apply commits. Wait for that transaction,
    # then release the database before touching the sender.
    with transaction(True) as c:
        row = c.execute("""SELECT preview,attempts,due-unixepoch() AS delay,data
            FROM matrix_outbox JOIN previews ON id=preview
            WHERE due IS NOT NULL AND channel='Matrix' ORDER BY due,preview LIMIT 1""").fetchone()
    if row is None:
        return None
    if row["delay"] > 0:
        return row["delay"]
    sent = False
    try:
        alert = json.loads(row["data"])
        if alert["Project"] in matrix_projects():
            sent = adapters.send_matrix(os.environ["RELAY_MATRIX_SOCKET"], alert)
    except (OSError, KeyError, TypeError, ValueError):
        # An unconfirmed result may already have reached the room. Reuse the
        # exact transaction ID after a timeout, crash or lost acknowledgment.
        pass
    retry = None if sent else min(900, 15 << min(6, row["attempts"]))
    with transaction(True) as c:
        c.execute(
            "UPDATE matrix_outbox SET attempts=attempts+1,due=unixepoch()+? WHERE preview=?",
            (retry, row["preview"]),
        )
    return 0


def deliver_alerts():
    while True:
        ALERTS.clear()
        try:
            # An old failed attempt must not overwrite an approval's immediate retry.
            with MATRIX_LOCK:
                delay = next_alert()
        except sqlite3.OperationalError:
            delay = 5
        ALERTS.wait(delay)


def find_guides(tid, rev, query=""):
    if type(tid) is not int or not 0 < tid < 2**63 or type(rev) is not int:
        raise ValueError("Choose a Ready task.")
    if LIBRARY_EDITOR:
        refresh_library()
    with transaction() as c:
        t = task(c, tid)
        if t["rev"] != rev or t["stage"] != "Ready":
            raise ValueError("Task changed. Refresh before choosing a skill.")
        if reviews.slots(c, tid) >= 2:
            return []
        ratings = (
            guides.counts(c, t["project"])
            if isinstance(query, str) and not query.strip()
            else []
        )
        selected = {r["id"] for r in guides.attached(c, tid)}
        plan = project_plan.snapshot(c, tid)
        paths = list(
            json.loads(
                c.execute("SELECT files FROM tasks WHERE id=?", (tid,)).fetchone()[0]
            )
        )
    return guides.find(
        LIBRARY,
        t,
        paths,
        plan["title"] if plan else "",
        selected,
        query,
        engine,
        ratings,
    )


def find_reviews(tid, query=""):
    if (
        type(tid) is not int
        or not 0 < tid < 2**63
        or not isinstance(query, str)
        or len(query) > 120
    ):
        raise ValueError("Choose a task and search with up to 120 characters.")
    with transaction() as c:
        t = task(c, tid)
        reviews.ready(t)
        plan = project_plan.snapshot(c, tid)
        paths = list(
            json.loads(
                c.execute("SELECT files FROM tasks WHERE id=?", (tid,)).fetchone()[0]
            )
        )
        # Stream only the displayable excerpts to the local Blood ranker.
        # Stable sorting keeps equal scores in acceptance order across batches.
        best = []
        for batch in batched(reviews.candidates(c, t["project"]), 128):
            scores = engine(
                "reviews",
                title=t["title"],
                query=query,
                files=paths,
                milestone=plan["title"] if plan else "",
                reviews=batch,
            )
            best.extend(
                (score, row) for score, row in zip(scores, batch, strict=True) if score
            )
            best.sort(key=lambda entry: entry[0], reverse=True)
            del best[8:]
        return [row for _, row in best]


def handoff(project=None, tid=None):
    with transaction() as c:
        target = None
        if tid is not None:
            if type(tid) is not int or not 0 < tid < 2**63 or project is not None:
                raise ValueError("Choose a Ready task.")
            target = task(c, tid)
            project = target["project"]
        if not any(row["project"] == project for row in registered_projects()):
            raise ValueError("Choose a registered code project.")
        return continuity.preview(c, engine, project, target)


def change(data):
    op = data["op"]
    for key in ("text", "project", "worker", "model", "action", "effort", "speed"):
        if key in data and not isinstance(data[key], str):
            raise ValueError("Expected text.")
    for key in ("confirm", "edit", "repair"):
        if key in data and not isinstance(data[key], bool):
            raise ValueError("Expected a boolean.")
    dispatch = op in ("start", "resume")
    if "session" in data and (
        not dispatch or data["session"] not in ("save", "continue", "temporary")
    ):
        raise ValueError("Select a session option at launch.")
    if "inheritSession" in data and (
        op != "fork" or type(data["inheritSession"]) is not bool
    ):
        raise ValueError("Only a new fork can inherit a Codex session.")
    if "budget" in data and (
        not dispatch
        or type(data["budget"]) is not int
        or data["budget"] not in (6, 12, 24)
    ):
        raise ValueError("Choose a budget of 6, 12 or 24 calls.")
    for field, allowed in (
        ("repository", op == "add"),
        ("expectedRepository", dispatch),
    ):
        if field in data and (
            not allowed
            or not isinstance(data[field], str)
            or not re.fullmatch("[0-9a-f]{64}", data[field])
        ):
            raise ValueError("Confirm the read-only repository selection.")
    if "scope" in data and (
        op != "add" or not isinstance(data["scope"], str) or not data["scope"]
    ):
        raise ValueError("Select an available scope when creating a code task.")
    if "planRev" in data and (op != "add" or type(data["planRev"]) is not int):
        raise ValueError("Only new tasks can include a saved plan.")
    if (op in ("plan", "close-milestone") or "planRev" in data) and not any(
        r["project"] == data["project"] for r in registered_projects()
    ):
        raise ValueError("Choose a registered code project.")
    if op == "from-source":
        if (
            set(data) != {"op", "query", "refs", "text", "key"}
            or not isinstance(data.get("key"), str)
            or not re.fullmatch(
                "[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", data["key"]
            )
        ):
            raise ValueError("Invalid source task. Reopen the answer.")
        selected = source_ask.provider(data["query"])
        info, files = source_ask.handoff(SOURCE, data["query"], data["refs"], engine)
        with transaction(True) as c:
            return new(
                c,
                "Relay",
                data["text"],
                investigation=(info, files, data["key"]),
                assignment=selected,
            )
    if op == "include-guide" and LIBRARY_EDITOR:
        refresh_library()
    if op == "assign":
        data = {**data, **adapters.selection(data)}
    if dispatch:
        with transaction() as check_db:
            current = task(check_db, data["id"])
            if data.get("expectedRepository", "") != current.get("repository", ""):
                raise ValueError(
                    "Reopen the task and confirm the read-only repository."
                )
            saved_repository(check_db, current)
            if git_project.scope_id(current) and current["project"] != git_project.CODE:
                active = PROJECT_BUNDLES.get(current["project"])
                files = json.loads(
                    check_db.execute(
                        "SELECT files FROM tasks WHERE id=?", (current["id"],)
                    ).fetchone()[0]
                )
                if not registration_matches(current, active, files):
                    raise ValueError("This project is no longer registered.")
        # A tab from before scopes were introduced describes every code
        # task as docs.blood. It cannot confirm a different set of files.
        scope = git_project.scope_id(current)
        if scope and data.get("expectedScope", git_project.DEFAULT_SCOPE) != scope:
            raise ValueError("Refresh the task and confirm its edit scope.")
        adapters.selection(current)
        adapters.check_route(current["worker"], data)
        return schedule(data, current)
    with transaction(True) as c:
        if op in ("plan", "close-milestone"):
            return project_plan.change(c, data)
        if op == "add":
            created = new(
                c,
                data["project"],
                data["text"],
                source_rev=data.get("sourceRev", ""),
                scope=data.get("scope", ""),
                repository=data.get("repository", ""),
            )
            if "planRev" in data:
                project_plan.attach(
                    c, created["id"], created["project"], data["planRev"]
                )
            return created
        if op == "related":
            return related.decide(c, engine, data)
        if op == "skill":
            row = c.execute(
                "SELECT * FROM lessons WHERE id=?", (data["id"],)
            ).fetchone()
            if not row or row["rev"] != data["rev"]:
                raise ValueError("Refresh this skill.")
            action = data["action"]
            if action == "memory" and row["state"] == "Enabled":
                payload = memory_preview(
                    row["project"], row["text"], f"relay-{row['id']}-{row['rev']}"
                )
                c.execute(
                    "INSERT INTO previews(task,channel,data) VALUES(?,'memory-mcp',?)",
                    (row["task"], dump(payload)),
                )
                return payload
            out = engine(
                op="lesson",
                rev=row["rev"],
                state=row["state"],
                action=action,
                text=data["text"] if action == "save" else row["text"],
            )
            learning.check_change(c, engine, row, action, out["text"])
            c.execute(
                "UPDATE lessons SET text=?,state=?,rev=? WHERE id=?",
                (out["text"], out["state"], out["rev"], row["id"]),
            )
            event(c, row["task"], "skill", out["state"] + " · " + out["text"])
            return out
        tid = data["id"]
        t = task(c, tid)
        if data["rev"] != t["rev"]:
            raise ValueError("Task changed. Refresh and try again.")
        if op in ("approve-scope", "deny-scope"):
            return decide_scope(c, t, data)
        if op == "rate-guide":
            guides.rate(c, t, data)
            return t
        if op in ("include-guide", "remove-guide"):
            guides.change(c, t, LIBRARY, data, engine)
            return apply(c, t, op)["task"]
        if op in ("include-handoff", "remove-handoff"):
            continuity.change(c, engine, t, data)
            return apply(c, t, op)["task"]
        if op in ("include-review", "remove-review"):
            reviews.change(c, t, data)
            return apply(c, t, op, text=str(data["source"]))["task"]
        if op == "fork":
            child = new(c, t["project"], data["text"], tid)
            if data.get("inheritSession"):
                # Freeze the cutoff now. Only an explicit launch creates the child in Codex.
                head = session_head(c, tid)
                if (
                    not head
                    or head["mode"] != "saved"
                    or t["worker"] != "openai"
                    or t["model"] != head["model"]
                ):
                    raise ValueError(
                        "Choose a task with a confirmed Codex turn and its original model."
                    )
                c.execute(
                    """INSERT INTO codex_sessions(task,model,thread,turn,turns,mode)
                          SELECT ?,model,thread,turn,turns,'fork' FROM codex_sessions WHERE task=?""",
                    (child["id"], tid),
                )
            return child
        if op == "learn":
            text = data["text"].strip()
            if not 1 <= len(text.encode()) <= 1200:
                raise ValueError("Keep the rule under 1,200 bytes.")
            suggest(c, t, text)
            return t
        if op not in PUBLIC:
            raise ValueError("Unknown action.")
        extra = {}
        if op == "accept" and t.get("commit"):
            run = last_start(c, tid)
            git_project.confirm(DB.parent, t, run, receipt(c, run), data.get("oid"))
            extra = {"oid": data["oid"]}
        d = apply(
            c,
            t,
            op,
            **extra,
            **{
                k: data[k]
                for k in [
                    "worker",
                    "model",
                    "effort",
                    "speed",
                    "text",
                ]
                if k in data
            },
        )
    if op == "accept" and related.enabled():
        related.WAKE.set()
    return d["task"]


def schedule(data, current):
    # Scope, project and route were confirmed against this exact revision.
    # Only the host can mark a route live or eligible for notifications.
    tid = current["id"]
    if data["rev"] != current["rev"]:
        raise ValueError("Task changed. Refresh and try again.")
    options = {
        "session": data.get("session", ""),
        "live": adapters.live(current["worker"]),
        **{k: data[k] for k in ("confirm", "budget", "edit", "repair") if k in data},
    }
    if WORKER:
        request = {"task": current, "rev": current["rev"], "op": data["op"], **options}
        receipt = secrets.token_hex(16)
        try:
            with WORKER_LOCK:
                d = invoke(
                    [WORKER, DB, "launch"],
                    {
                        "request": request,
                        "notify": current["project"] in matrix_projects(),
                        "receipt": receipt,
                    },
                )
            if type(d["runId"]) is not int or d["runId"] <= 0 or d["task"]["id"] != tid:
                raise ValueError("Invalid launch reply.")
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            with transaction(True) as c:
                row = c.execute(
                    "SELECT run FROM worker_launches WHERE task=? AND receipt=?",
                    (tid, receipt),
                ).fetchone()
                if not row:
                    raise
                return pause_launch(c, tid, row[0])
    else:
        with transaction(True) as c:
            if task(c, tid) != current:
                raise ValueError("Task changed. Refresh and try again.")
            info = session_info(c, tid) or {}
            d = apply(
                c,
                current,
                data["op"],
                **options,
                sessionMode=info.get("mode", ""),
                sessionModel=info.get("model", ""),
            )
            if d["launch"] == "save":
                c.execute(
                    "INSERT INTO codex_sessions(task,model) VALUES(?,?)",
                    (tid, current["model"]),
                )
            elif d["launch"] == "temporary":
                c.execute("DELETE FROM codex_sessions WHERE task=?", (tid,))
    run_id = d["runId"]
    try:
        threading.Thread(target=work, args=(tid, run_id), daemon=True).start()
    except (OSError, RuntimeError):
        with transaction(True) as c:
            return pause_launch(c, tid, run_id)
    return d["task"]


def pause_launch(c, tid, run_id):
    # Never pause a replacement run if the operator already stopped and resumed.
    active = task(c, tid)
    if active["stage"] != "Working" or last_start(c, tid) != run_id:
        return active
    return apply(
        c, active, "interrupted", text="Worker could not start. Resume to try again."
    )["task"]


def suggest(c, t, text, run=None, tests=()):
    learning.propose(c, engine, event, t, text, run, tests)


def last_start(c, tid):
    return c.execute(
        "SELECT max(seq) FROM events WHERE task=? AND kind='started'", (tid,)
    ).fetchone()[0]


def receipt(c, run):
    row = c.execute("SELECT result FROM git_reviews WHERE run=?", (run,)).fetchone()
    return json.loads(row[0]) if row else None


def markdown_checks(wt):
    docs = [
        {"path": name, "text": (wt / name).read_text()}
        for name in git_project.DOC_PATHS
    ]
    return engine("docs", snapshots=docs)


def verify_checkout(t, run_id, files, lesson):
    # Run the host's fixed suite outside the DB lock. Stop and steering must
    # still work here, and a result can only be pinned for this exact run.
    result = git_project.verify(DB.parent, t, files, markdown_checks)
    with transaction(True) as c:
        current = task(c, t["id"])
        if current["stage"] != "Working" or last_start(c, t["id"]) != run_id:
            return
        if current["rev"] != t["rev"]:
            apply(
                c,
                current,
                "failed",
                text="Direction changed during testing. Review the edits before retrying.",
            )
            return
        if result["passed"] and t["edit"]:
            git_project.pin(DB.parent, t, run_id, result)
        decision = apply(
            c,
            t,
            "checkout",
            oid=result["commit"],
            verification={
                "passed": result["passed"],
                "changed": bool(result["diff"]),
                "summary": result["summary"],
                "before": result["before"],
                "tests": result["tests"],
            },
        )
        result["summary"] = decision["summary"]
        if decision["effect"] == "retry":
            return True
        c.execute(
            "INSERT INTO git_reviews(run,result) VALUES(?,?)", (run_id, dump(result))
        )
        if result["passed"]:
            suggest(c, t, lesson, run_id, result["tests"])


def packet(c, t):
    files = json.loads(
        c.execute("SELECT files FROM tasks WHERE id=?", (t["id"],)).fetchone()[0]
    )
    skills = [
        s[0]
        for s in c.execute(
            "SELECT text FROM lessons WHERE project=? AND state='Enabled' ORDER BY id DESC LIMIT 3",
            (t["project"],),
        )
    ]
    # UI paging and worker history are independent. Never pipe an entire
    # multi-megabyte thread through the engine just to display the last page.
    first = worker_start(c, t)
    base = "SELECT seq,kind,substr(text,1,3000) AS text FROM events WHERE task=? AND seq>=? AND kind NOT IN ('suggestion','skill','reference')"

    def recent(extra, params, limit):
        return c.execute(
            base + extra + " ORDER BY seq DESC LIMIT ?",
            (t["id"], first, *params, limit),
        )

    pool = {r["seq"]: dict(r) for r in recent("", [], 12)}
    # A tool and its result occupy two rows. Give the prompt builder the
    # current run's evidence before it spends the byte budget. Never extend
    # this window into an earlier run or inherited fork activity.
    budget = t.get("budget", 6)
    if t["stage"] == "Working" and budget in (12, 24):
        run = last_start(c, t["id"])
        for r in recent(" AND seq>=?", [run], 2 * budget + 4):
            pool[r["seq"]] = dict(r)
    for r in recent(" AND kind='guide'", [], 1):
        pool[r["seq"]] = dict(r)
    for word in dict.fromkeys(re.findall(r"[a-z0-9_-]{4,}", t["title"].lower())):
        for r in recent(" AND instr(lower(text),?)>0", [word], 12):
            pool[r["seq"]] = dict(r)
    for r in recent(" AND kind IN ('scope-approved','scope-denied')", [], 1):
        pool[r["seq"]] = dict(r)
    # On a fresh resume, retain the pause note even after a long discussion.
    # Keep it on the task side of the fork boundary and out of the board list.
    pause_note = ""
    if t.get("paused") or (
        t["stage"] == "Working" and t["turn"] == 1 and t.get("progress")
    ):
        for row in recent(" AND kind='paused'", [], 1):
            pause_note = row["text"]
            pool.pop(row["seq"], None)
    history = [activity_text(t, pool[i]) for i in sorted(pool)]
    memories = memory_search(t["project"], t["title"])[1] if t.get("recall") else []
    pinned = t["project"] == "Relay"
    source = {}
    if git_project.is_pinned(t):
        if (
            t.get("repository") and not fits_repository(files, t["scope"])
        ) or not valid_edit(t["project"], files, t.get("scope", "")):
            raise ValueError("Saved task files no longer match the project.")
        if not git_project.ranged(t.get("scope")):
            source["snapshots"] = snapshots(t, files, set(files))
        if git_project.is_code(t):
            source["references"] = [row["text"] for row in reviews.attached(c, t["id"])]
            saved = reviews.handoff(c, t["id"])
            if saved:
                source["references"].append(saved["text"])
        plan = project_plan.snapshot(c, t["id"])
        if plan:
            source["projectBrief"] = plan["brief"]
            source["milestone"] = plan["title"]
    if pinned:
        info = investigation(c, t["id"])
        focus = info.get("focus")
        source = {
            "focus": f"{focus['path']}:{focus['line']}" if focus else "",
            "question": info["question"],
            "revision": info["revision"],
            "snapshots": [
                {
                    "path": r["name"],
                    "writable": False,
                    "text": source_ask.numbered(files[r["name"]], r["first"]),
                }
                for r in info["ranges"]
            ],
        }
    readonly = git_project.READ_ONLY.get(t["project"], {})
    return files, {
        **source,
        "pauseNote": pause_note,
        "task": t,
        "files": list(files) + list(readonly),
        "readonly": list(files if pinned else readonly),
        "events": history,
        "skills": skills,
        "guides": [g["text"] for g in guides.attached(c, t["id"])],
        "memory": memories,
    }


def investigation(c, tid):
    data = c.execute("SELECT data FROM investigations WHERE task=?", (tid,)).fetchone()
    return json.loads(data[0]) if data else None


def tool_inputs(c, t, files, opened, visible=None):
    # Only local tool execution gets the additional files. The model request
    # always uses packet(), which includes only editable snapshots and events.
    result = snapshots(t, files, opened)
    if visible:
        for row in result:
            row["visible"] = sorted(visible.get(row["path"], ()))
    for name, text in saved_repository(c, t).items():
        if name in files:
            raise ValueError("Editable and read-only paths must be distinct.")
        result.append({"path": name, "text": text, "writable": False})
    return result


def snapshots(t, files, opened):
    readonly = git_project.READ_ONLY.get(t["project"], {})
    return [
        {
            "path": name,
            "text": text,
            "opened": name in opened,
            "writable": t["project"] != "Relay" and name not in readonly,
        }
        for name, text in {**files, **readonly}.items()
    ]


def commit_summary(t):
    rows = git_project.history(DB.parent, t)
    return (
        "\n".join(
            f"{r['oid'][:9]} {r['title']}  ({', '.join(r['paths'])})" for r in rows
        )
        or "No Git history."
    )


def inspect_task(args):
    action, tid = args[0], int(args[1])
    with transaction() as c:
        t = task(c, tid)
        files, _ = packet(c, t)
        inputs = tool_inputs(c, t, files, set())
    if action == "history":
        return commit_summary(t)
    value = args[2] if len(args) > 2 else ""
    request = {
        "action": "list" if action == "files" else action,
        "query": value,
        "path": "" if action == "search" else value,
    }
    paged = t.get("repository") or git_project.ranged(t.get("scope"))
    if len(args) > 3 and paged and action in ("files", "search"):
        if len(args) != 4 or not re.fullmatch("[0-9]{1,7}", args[3]):
            raise ValueError("Use a nonnegative result offset.")
        request["offset"] = int(args[3])
    if request["action"] not in ("list", "read", "search"):
        raise ValueError("Unknown tool.")
    if action == "read" and len(args) > 3:
        if not paged:
            raise ValueError("End lines require targeted edits or repository access.")
        if len(args) != 4 or not re.fullmatch("[1-9][0-9]{0,6}", args[3]):
            raise ValueError("Use a positive final line.")
        request["end"] = int(args[3])
    decision = engine(
        op="answer",
        task={**t, "stage": "Working", "turn": 1, "edit": False},
        rev=t["rev"],
        text=dump(request),
        snapshots=inputs,
    )
    if decision["effect"] not in ("read", "inspect"):
        raise ValueError(decision["text"])
    return decision["result"]


def check_before_turn(tid, run_id):
    def check_active(_target):
        # Recheck after opening the provider, outside any long-held DB lock.
        with transaction() as c:
            if task(c, tid)["stage"] != "Working" or last_start(c, tid) != run_id:
                raise ValueError("Run stopped.")

    return check_active


def saved_reply(tid, run_id, request, head):
    return adapters.saved_completion(request, head, check_before_turn(tid, run_id))


def worker_reply(t, run_id, raw, files, opened, visible, checkpoint):
    # Release the snapshot before asking Blood to acquire a writer lease.
    # A host effect is rechecked under BEGIN IMMEDIATE before applying it.
    tid = t["id"]
    with transaction() as c:
        if task(c, tid) != t or last_start(c, tid) != run_id:
            return "stale", None
        request = {
            "op": "worker",
            "task": t,
            "rev": t["rev"],
            "text": raw,
            "snapshots": tool_inputs(c, t, files, opened, visible),
            "events": recent_tools(c, tid),
        }
    if WORKER is None:
        # Standalone source checkout without the optional native build.
        return "host", engine(**request)
    try:
        # Only one rollback-journal writer can acquire the board at a time.
        # Queue these short turns without holding a host connection. Provider
        # requests and detached project checks stay parallel.
        with WORKER_LOCK:
            reply = invoke(
                [WORKER, DB],
                {"request": request, "run": run_id, "checkpoint": checkpoint},
            )
    except subprocess.CalledProcessError as error:
        if error.returncode == 75:
            raise sqlite3.OperationalError("Worker database busy.") from None
        if error.returncode == 3:
            raise sqlite3.IntegrityError("Worker transaction rejected.") from None
        raise
    state, d = reply["state"], reply["decision"]
    if state == "stale":
        return state, None
    if (
        state not in ("host", "saved")
        or d["error"]
        or (
            (state == "saved") != (d["effect"] in ("read", "inspect", "recall", "edit"))
        )
    ):
        raise ValueError("Unexpected worker response.")
    return state, d


def grant(d, opened, visible, inspected):
    if d["effect"] == "edit" and git_project.ranged(d["task"].get("scope")):
        for row in d["changes"]:
            visible.pop(row["path"], None)
            opened.discard(row["path"])
    opened.update(d["opened"])
    if d["inspected"]:
        inspected.add(d["inspected"])
    if d["visible"]:
        visible.setdefault(d["inspected"], set()).update(d["visible"])


def work(tid, run_id, opened=None):
    if opened is None:
        opened = set()
    # Grants exist only for this run and this version of each file. Never
    # reconstruct them from a provider reply, a task log or a parent task.
    visible = {}
    inspected = set()
    try:
        while True:
            with transaction() as c:
                t = task(c, tid)
                if t["stage"] != "Working" or last_start(c, tid) != run_id:
                    return
                files, params = packet(c, t)
                ranged = git_project.ranged(t.get("scope"))
                if git_project.is_pinned(t) and not ranged:
                    opened.update(files)
                head = session_head(c, tid)
            # Rendering a prompt needs no database lease. Let a concurrent
            # observation commit while the model request is being built.
            request = engine(op="request", **params)
            with transaction() as c:
                current = task(c, tid)
                if current["stage"] != "Working" or last_start(c, tid) != run_id:
                    return
                if current["rev"] != t["rev"]:
                    continue  # Guidance arrived before dispatch. Rebuild for free.
            checkpoint = {}
            if head:
                if t["worker"] != "openai" or request["model"] != head["model"]:
                    raise ValueError("Saved session model mismatch.")
                raw, thread, turn = saved_reply(tid, run_id, request, head)
                checkpoint = {
                    "model": head["model"],
                    "mode": head["mode"],
                    "turns": head["turns"],
                    "thread": head["thread"] or "",
                    "turn": head["turn"] or "",
                    "newThread": thread,
                    "newTurn": turn,
                }
            elif t["worker"] == "openai" and adapters.live("openai"):
                raw = completion(
                    "openai", request, on_open=check_before_turn(tid, run_id)
                )
            else:
                raw = completion(t["worker"], request)
            state, d = worker_reply(t, run_id, raw, files, opened, visible, checkpoint)
            if state == "saved":
                grant(d, opened, visible, inspected)
                continue
            with transaction(True) as c:
                t = task(c, tid)
                if t["stage"] != "Working" or last_start(c, tid) != run_id:
                    return
                if t["rev"] != params["task"]["rev"]:
                    apply(c, t, "redirect")
                    continue
                if state == "stale" or session_head(c, tid) != head:
                    raise ValueError("Worker checkpoint changed.")
                if head:
                    # Commit the boundary together with the Relay action. A late
                    # answer must never move the checkpoint of a different run.
                    c.execute(
                        """UPDATE codex_sessions SET mode='saved',thread=?,turn=?,
                              turns=turns+1 WHERE task=?""",
                        (thread, turn, tid),
                    )
                d = record(c, t, "worker", d, inspected)
                t, step, effect = d["task"], d["step"], d["effect"]
                if effect == "retry":
                    continue  # Blood already charged the next call. No edits applied.
                if effect == "check":
                    if t["base"]:
                        break
                    if t["project"] == "Relay":
                        apply(
                            c,
                            t,
                            "passed",
                            text="Read-only review of saved excerpts. No edits or tests ran.",
                        )
                        return
                    ok, report = check(t["project"], files, t["edit"])
                    apply(c, t, "passed" if ok else "failed", text=report)
                    if ok:
                        suggest(c, t, step["lesson"])
                    return
                if effect == "recall":
                    hits = matches(c, tid, step["path"], 4, worker_start(c, t))
                    excerpts = []
                    for hit in hits:
                        pos = max(0, hit["idx"] - 100)
                        excerpts.append(
                            f"[#{hit['seq']} {hit['kind']}] {hit['text'][pos : pos + 210]}"
                        )
                    text = "\n".join(excerpts)
                    apply(c, t, "observed", text=text or "No matching event.")
                    continue
                if effect == "history":
                    result = commit_summary(t)
                elif effect in ("read", "inspect"):
                    grant(d, opened, visible, inspected)
                    continue
                elif effect == "edit":
                    # Only source checkouts without relay-worker reach here.
                    stored = c.execute(
                        "SELECT files FROM tasks WHERE id=?", (tid,)
                    ).fetchone()[0]
                    if list(json.loads(stored).items()) != list(files.items()):
                        raise ValueError("Worker files changed.")
                    changes = {row["path"]: row["text"] for row in d["changes"]}
                    if (
                        not changes
                        or len(changes) != len(d["changes"])
                        or not changes.keys() <= files.keys() & opened
                    ):
                        raise ValueError("Invalid edit target.")
                    c.execute(
                        "UPDATE tasks SET files=? WHERE id=?",
                        (dump(files | changes), tid),
                    )
                    grant(d, opened, visible, inspected)
                    continue
                else:
                    return
                apply(c, t, "observed", text=result)
        if verify_checkout(t, run_id, files, step["lesson"]):
            work(tid, run_id, opened)
    except Exception as error:  # noqa: BLE001 - never strand a task on worker failure
        with transaction(True) as c:
            t = task(c, tid)
            if t["stage"] == "Working" and last_start(c, tid) == run_id:
                apply(
                    c,
                    t,
                    "failed",
                    text="Worker stopped ("
                    + type(error).__name__
                    + "). Review before retrying.",
                )


def cli(args):
    op = args[0]
    if op == "related" and len(args) == 4:
        return {
            "op": op,
            "left": int(args[1]),
            "right": int(args[2]),
            "choice": args[3],
        }
    if op == "skill":
        if not (
            (len(args) == 5 and args[3] == "save")
            or (len(args) == 4 and args[3] in ("enable", "disable", "dismiss"))
        ):
            raise ValueError("Choose save TEXT, enable, disable or dismiss.")
        return {
            "op": op,
            "id": int(args[1]),
            "rev": int(args[2]),
            "action": args[3],
            "text": args[4] if len(args) == 5 else "",
        }
    if op == "rate-guide":
        if len(args) != 7:
            raise ValueError("Use ID REV SKILL VERSION PREVIOUS RATING.")
        return {
            "op": op,
            "id": int(args[1]),
            "rev": int(args[2]),
            "skill": args[3],
            "version": args[4],
            "previous": "" if args[5] == "none" else args[5],
            "rating": "" if args[6] == "clear" else args[6],
        }
    if op in ("include-guide", "remove-guide"):
        if len(args) != 6:
            raise ValueError("Use ID REV SKILL LINE VERSION from a guide preview.")
        return {
            "op": op,
            "id": int(args[1]),
            "rev": int(args[2]),
            "skill": args[3],
            "line": int(args[4]),
            "version": args[5],
        }
    if op in ("include-handoff", "remove-handoff", "approve-scope", "deny-scope"):
        if len(args) != 4:
            raise ValueError("Use a task ID, revision and preview version.")
        return {"op": op, "id": int(args[1]), "rev": int(args[2]), "version": args[3]}
    if op in ("include-review", "remove-review") and len(args) == 5:
        return {
            "op": op,
            "id": int(args[1]),
            "rev": int(args[2]),
            "source": int(args[3]),
            "sourceRev": int(args[4]),
        }
    if op == "assign" and len(args) in (5, 7):
        mode = {"effort": args[5], "speed": args[6]} if len(args) == 7 else {}
        return dict(
            op=op,
            id=int(args[1]),
            rev=int(args[2]),
            worker=args[3],
            model=args[4],
            **mode,
        )
    if op == "fork":
        if len(args) == 5 and args[4] == "--inherit-session":
            return {
                "op": op,
                "id": int(args[1]),
                "rev": int(args[2]),
                "text": args[3],
                "inheritSession": True,
            }
        if len(args) != 4:
            raise ValueError("Use fork ID REV TITLE [--inherit-session].")
    if op in ("start", "resume"):
        flags = args[3:]
        options = {}
        if "--session" in flags:
            i = flags.index("--session")
            if i + 1 >= len(flags) or flags[i + 1] not in (
                "save",
                "continue",
                "temporary",
            ):
                raise ValueError("Use --session save, continue or temporary.")
            options["session"] = flags[i + 1]
            del flags[i : i + 2]
        if "--budget" in flags:
            i = flags.index("--budget")
            if i + 1 >= len(flags) or flags[i + 1] not in ("6", "12", "24"):
                raise ValueError("Use --budget 6, 12 or 24.")
            options["budget"] = int(flags[i + 1])
            del flags[i : i + 2]
        allowed = {"--confirm-cloud", "--repository"}
        if op == "resume":
            allowed.add("--edit")
            options["edit"] = "--edit" in flags
        if len(args) < 3 or len(set(flags)) != len(flags) or set(flags) - allowed:
            raise ValueError(
                "Use ID REV [--budget 6|12|24] [--confirm-cloud] [--session save|continue|temporary] [--repository]. Only edit resumes take --edit."
            )
        with transaction() as c:
            current = task(c, int(args[1]))
            worker = current["worker"]
            scope = git_project.scope_id(current)
            version = current.get("repository", "")
        if bool(version) != ("--repository" in flags):
            raise ValueError(
                "Use --repository only to confirm an attached read-only repository."
            )
        return {
            "op": op,
            "id": int(args[1]),
            "rev": int(args[2]),
            "confirm": "--confirm-cloud" in flags,
            **options,
            **({"expectedRepository": version} if version else {}),
            "expectedLive": adapters.live(worker),
            **({"expectedScope": scope} if scope else {}),
        }
    if op == "accept" and len(args) == 4:
        return {"op": op, "id": int(args[1]), "rev": int(args[2]), "oid": args[3]}
    if op == "add":
        result = {"op": op, "project": args[1], "text": args[2]}
        options = args[3:]
        repository = options[-1:] == ["--repository"]
        if repository:
            options = options[:-1]
        if len(options) % 2:
            raise ValueError(
                "Use add PROJECT TITLE [--scope NAME] [--plan REV] [--repository]."
            )
        for flag, value in zip(options[::2], options[1::2], strict=True):
            if flag == "--scope" and "scope" not in result:
                result["scope"] = value
            elif (
                flag == "--plan"
                and "planRev" not in result
                and isinstance(value, str)
                and re.fullmatch("[1-9][0-9]{0,17}", value)
            ):
                result["planRev"] = int(value)
            else:
                raise ValueError(
                    "Use add PROJECT TITLE [--scope NAME] [--plan REV] [--repository]."
                )
        if args[1] in PROJECT_BUNDLES:
            bundle = PROJECT_BUNDLES[args[1]]
            result["sourceRev"] = bundle["revision"]
            result.setdefault("scope", bundle_key(bundle))
        if args[1] in git_project.PINNED and pinned_snapshot(
            args[1], result.get("scope", "")
        ):
            result["sourceRev"] = SOURCE["revision"]
        if repository:
            key = result.get("scope", git_project.DEFAULT_SCOPE)
            for project in registered_projects():
                if project["project"] == args[1]:
                    for item in project["scopes"]:
                        if item["id"] == key and "repository" in item:
                            result["repository"] = item["repository"]["version"]
            if not result.get("repository"):
                raise ValueError(
                    "No read-only repository is registered for this scope."
                )
        return result
    return {
        "op": op,
        "id": int(args[1]),
        "rev": int(args[2]),
        "text": args[3] if len(args) > 3 else "",
    }


def download(tid, expected):
    with transaction() as c:
        t = task(c, tid)
        run = last_start(c, tid)
        return git_project.approved_patch(DB.parent, t, run, receipt(c, run), expected)


def milestone(project, mid=None):
    if not any(row["project"] == project for row in registered_projects()):
        raise ValueError("Choose a registered code project.")
    with transaction() as c:
        if mid is None:
            current = project_plan.read(c, project)["current"]
            if not current:
                raise ValueError("No current milestone.")
            mid = current["id"]
        return project_plan.summary(c, project, mid)


def lesson_guides(data, draft=False):
    extra = {"revision", "id"} if draft else {"query"}
    if not LIBRARY_EDITOR:
        raise ValueError("No skill editor available.")
    if not isinstance(data, dict) or set(data) != {"lesson", "rev", "accepted"} | extra:
        raise ValueError("Choose a reviewed lesson and a skill.")
    with transaction() as c:
        lesson = learning.verified(c, {k: v for k, v in data.items() if k not in extra})
        if not draft and lesson["corrections"] and not data["query"]:
            lesson["used"] = learning.repeated_guides(c, lesson["id"])
    refresh_library()
    current = LIBRARY
    if not draft:
        return guides.destinations(current, lesson, data["query"], engine)
    target = current.read(data["revision"], data["id"])
    proposal = engine("lesson-draft", rule=lesson["text"], body=target["text"])
    if proposal["included"]:
        raise ValueError("This guide already contains that rule.")
    if len(proposal["text"].encode()) > library.MAX_DOC or library.CONTROL.search(
        proposal["text"]
    ):
        raise ValueError(
            "This draft exceeds the guide limit or contains control characters."
        )
    return {
        **target,
        "project": lesson["project"],
        "accepted": lesson["accepted"],
        "text": proposal["text"],
        "line": proposal["line"],
    }


def edit_library(path, data):
    global LIBRARY
    if not LIBRARY_EDITOR or not isinstance(data, dict):
        raise ValueError("No skill editor available.")
    action = path.rsplit("/", 1)[1]
    data = dict(data)
    ref = data.pop("lesson", None)
    if ref is not None and (
        action not in ("preview", "commit") or data.get("path") != "SKILL.md"
    ):
        raise ValueError("Choose a skill guide for this lesson.")
    with LIBRARY_LOCK:
        # In addition to the helper's content check, require a real preview
        # in this process. The board keeps no draft or diff in its database.
        if action == "commit":
            proof = data.get("token")
            if not isinstance(proof, str) or proof not in LIBRARY_REVIEWS:
                raise ValueError("Review this change again before committing.")
            token, reviewed = LIBRARY_REVIEWS.pop(proof)
            if reviewed != ref:
                raise ValueError("Review the change with its original lesson.")
            data["token"] = token
        if ref is None:
            result = LIBRARY_EDITOR(action, data)
        else:
            # Keep the evidence stable through the helper's Git transaction.
            # Nothing about the task or project is sent to the helper.
            with transaction(write=action == "commit") as c:
                learning.verified(c, ref)
                result = LIBRARY_EDITOR(action, data)
        if action == "preview":
            if len(LIBRARY_REVIEWS) >= 32:
                LIBRARY_REVIEWS.pop(next(iter(LIBRARY_REVIEWS)))
            proof = secrets.token_urlsafe()
            LIBRARY_REVIEWS[proof] = result["token"], ref
            return {**result, "token": proof}
        if action == "commit":
            LIBRARY = library.Library(result)
            LIBRARY_REVIEWS.clear()
            return {**LIBRARY.catalog, "editable": True}
        return result


def refresh_library():
    global LIBRARY
    with LIBRARY_LOCK:
        if (
            LIBRARY is None
            or LIBRARY_EDITOR("head", {})["revision"] != LIBRARY.revision
        ):
            LIBRARY = library.Library(LIBRARY_EDITOR("snapshot", {}))
            LIBRARY_REVIEWS.clear()


def library_request(path, data=None):
    if path == "/api/library/lesson":
        return lesson_guides(data, draft=True)
    if path in EDIT_ROUTES:
        return edit_library(path, data)
    if LIBRARY_EDITOR and path in ("/api/library", "/api/cli"):
        refresh_library()
    current = LIBRARY
    if current is None:
        raise ValueError("No skill library installed.")
    if path == "/api/library" or (path == "/api/cli" and data == ["library"]):
        return (
            {**current.catalog, "editable": True} if LIBRARY_EDITOR else current.catalog
        )
    if path == "/api/cli":
        if len(data) == 3 and data[1] == "search":
            return current.search(current.revision, data[2], engine)
        if len(data) in (3, 4) and data[1] == "read":
            return current.read(current.revision, *data[2:])
        if len(data) in (3, 4) and data[1] == "history":
            return edit_library(
                "/api/library/history",
                {
                    "revision": current.revision,
                    "id": data[2],
                    "path": data[3] if len(data) == 4 else "SKILL.md",
                },
            )
        raise ValueError(
            "Use library, library search TEXT or library read/history CATEGORY/SKILL [PATH]."
        )
    if isinstance(data, dict):
        if path == "/api/library/search" and set(data) == {"revision", "query"}:
            return current.search(data["revision"], data["query"], engine)
        if path == "/api/library/read" and set(data) == {"revision", "id", "path"}:
            return current.read(data["revision"], data["id"], data["path"])
    raise ValueError("Choose a document or a search from the library.")


class PeekUnavailable(Exception):
    pass


def read(path, before=2**63 - 1):
    if path == "/api/library":
        return library_request(path)
    if path == "/api/peek":
        if PEEK_READER is not None:
            # An installed native reader owns this projection. Propagate a
            # failed read so the client retains its last successful snapshot.
            try:
                result = subprocess.run(
                    [PEEK_READER, DB.absolute()],
                    env={"LANG": "C.UTF-8"},
                    capture_output=True,
                    check=True,
                    timeout=5,
                )
                return json.loads(result.stdout)
            except (OSError, ValueError, subprocess.SubprocessError):
                raise PeekUnavailable from None
        # Source checkouts can still run the CLI without a native build.
        return {
            "tasks": [
                {
                    **{k: t[k] for k in ("id", "priority", "title", "project")},
                    "stage": "Paused" if t.get("paused") else t["stage"],
                }
                for t in read("/api/board")
                if t["stage"] != "Done"
            ]
        }
    if path == "/api/providers":
        return adapters.catalog()
    if path == "/api/source":
        if SOURCE is None:
            raise ValueError("No source snapshot loaded.")
        return SOURCE
    providers = adapters.catalog() if path == "/api/settings" else None
    with transaction() as c:
        if path == "/api/board":
            return [
                decode_task(r[0])
                for r in c.execute(
                    "SELECT data FROM tasks ORDER BY json_extract(data,'$.priority') DESC,id"
                )
            ]
        if path == "/api/settings":
            registered = registered_projects()
            pinned = {row["project"]: row["revision"] for row in registered}
            if pinned_snapshot(git_project.DOCS):
                pinned[git_project.DOCS] = SOURCE["revision"]
            scopes = next(
                (
                    row["scopes"]
                    for row in registered
                    if row["project"] == git_project.CODE
                ),
                [],
            )
            return {
                "providers": providers,
                "peek": (PEEK / "surface.wasm").is_file(),
                "projects": list(PROJECTS) + list(pinned),
                "matrixProjects": matrix_projects(),
                "docs": pinned.get(git_project.DOCS),
                "code": pinned.get(git_project.CODE),
                "scopes": scopes,
                "registered": registered,
                "plans": [project_plan.read(c, row["project"]) for row in registered],
                "source": SOURCE["revision"] if SOURCE else None,
                "live": os.environ.get("RELAY_STRATA") == "live",
                "skills": learning.skills(c),
                "related": related.read(c),
                "guideFeedback": guides.recent(c),
                "library": {
                    "revision": LIBRARY.revision,
                    "count": len(LIBRARY.catalog["skills"]),
                    **({"editable": True} if LIBRARY_EDITOR else {}),
                }
                if LIBRARY
                else ({"count": "…"} if LIBRARY_EDITOR else None),
            }
        if path.startswith("/api/commits/"):
            return git_project.history(DB.parent, task(c, int(path.split("/")[-1])))
        if path.startswith("/api/task/"):
            tid = int(path.split("/")[-1])
            t = task(c, tid)
            files, params = packet(c, t)
            events, more = log(c, t, before)
            scope = git_project.scope_info(t, files)
            if t.get("repository"):
                scope["repository"] = repository_info(
                    t["repository"], saved_repository(c, t)
                )
            return {
                "task": t,
                "session": session_info(c, tid),
                "scope": scope,
                "scopeRequest": pending_scope(c, t),
                "guides": guides.for_display(c, t),
                "references": reviews.attached(c, tid)
                if git_project.is_code(t)
                else None,
                "plan": project_plan.snapshot(c, tid),
                "handoff": reviews.handoff(c, tid) if git_project.is_code(t) else None,
                "files": {**files, **git_project.READ_ONLY.get(t["project"], {})},
                "investigation": investigation(c, tid)
                if t["project"] == "Relay"
                else None,
                "readonly": params["readonly"],
                "events": events,
                "more": more,
                "review": receipt(c, last_start(c, tid)) if t.get("base") else None,
                "context": engine(op="context", **params),
                "previews": [
                    dict(r)
                    for r in c.execute(
                        """SELECT channel,data,CASE
                            WHEN preview IS NULL THEN NULL WHEN due IS NULL THEN 'sent'
                            WHEN attempts=0 THEN 'queued' ELSE 'retrying' END AS delivery
                            FROM previews LEFT JOIN matrix_outbox ON preview=id
                            WHERE task=? ORDER BY id DESC LIMIT 5""",
                        (tid,),
                    )
                ],
            }
        raise ValueError("Unknown view.")


PEEK = ROOT / "web" / "peek"
if not PEEK.is_dir():
    PEEK = ROOT / "build" / "peek"
PEEK_ASSETS = {
    "index.html": "text/html",
    "peek.css": "text/css",
    "surface.wasm": "application/wasm",
    "BLOOD-LICENSE.txt": "text/plain",
    **{
        name + ".js": "text/javascript"
        for name in ("peek", "window", "render", "trap", "abi")
    },
}


# Only the fixed, public application assets below are eligible. Never
# compress or cache a response containing task, source or provider data.
@lru_cache(maxsize=24)
def static_asset(data):
    return hashlib.sha256(data).hexdigest(), gzip.compress(
        data, compresslevel=6, mtime=0
    )


class Browser(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def asset(self, path, mime):
        body = path.read_bytes()
        digest, compressed = static_asset(body)
        # Conservatively serve plain bytes for unrecognized preferences.
        encodings = self.headers.get("Accept-Encoding", "").lower().split(",")
        zipped = len(compressed) < len(body) and any(
            coding.strip() == "gzip" for coding in encodings
        )
        tag = f'"{digest}{"-gz" if zipped else ""}"'
        match = self.headers.get("If-None-Match") == tag
        return self.send(
            304 if match else 200,
            compressed if zipped else body,
            mime,
            etag=tag,
            zipped=zipped,
        )

    def send(
        self,
        code,
        body,
        mime="application/json",
        filename=None,
        *,
        etag=None,
        zipped=False,
    ):
        self.send_response(code)
        if etag:
            self.send_header("Cache-Control", "private, no-cache")
            self.send_header("ETag", etag)
            self.send_header("Vary", "Accept-Encoding")
            if zipped:
                self.send_header("Content-Encoding", "gzip")
        else:
            self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Type",
            mime if mime == "application/wasm" else mime + "; charset=utf-8",
        )
        if filename:
            self.send_header(
                "Content-Disposition", f'attachment; filename="{filename}"'
            )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            + (
                "; script-src 'self' 'wasm-unsafe-eval'"
                if mime == "text/html" and self.path.startswith("/peek/")
                else ""
            ),
        )
        # A refresh may cancel the prior poll while we prepare its response.
        with suppress(BrokenPipeError, ConnectionResetError):
            self.end_headers()
            if code != 304:
                self.wfile.write(body)

    def handle_api(self, post):
        try:
            authority = f"127.0.0.1:{self.server.server_port}"
            origin = "http://" + authority
            if (
                self.headers.get("Host") != authority
                or self.headers.get("Origin", origin) != origin
            ):
                return self.send(403, b"{}")
            path = urlsplit(self.path).path
            if post:
                size = int(self.headers.get("Content-Length", "0"))
                if (
                    (
                        path not in EDIT_ROUTES
                        and path not in MATRIX_ROUTES
                        and path
                        not in (
                            "/api/action",
                            "/api/cli",
                            "/api/history",
                            "/api/library/lesson",
                            "/api/lesson-guides",
                            "/api/library/search",
                            "/api/library/read",
                            "/api/reviews",
                            "/api/guides",
                            "/api/source/ask",
                        )
                    )
                    or self.headers.get("X-Relay") != "1"
                    or not 0
                    < size
                    <= (library.EDIT_LIMIT if path in EDIT_ROUTES else 16384)
                    or self.headers.get_content_type() != "application/json"
                ):
                    return self.send(400, b"{}")
                if path in MATRIX_ROUTES:
                    if self.headers.get_all("Origin") != [origin] or self.path != path:
                        return self.send(403, b"{}")
                    result = matrix_request(path, self.rfile.read(size))
                    return self.send(200, dump(result).encode())
                data = json.loads(self.rfile.read(size))
                if path.startswith("/api/library/") or (
                    path == "/api/cli"
                    and isinstance(data, list)
                    and data[:1] == ["library"]
                ):
                    result = library_request(path, data)
                elif path == "/api/source/ask":
                    result = ask_source(data)
                elif path == "/api/lesson-guides":
                    result = lesson_guides(data)
                elif path == "/api/guides":
                    if not isinstance(data, dict) or set(data) != {
                        "id",
                        "rev",
                        "query",
                    }:
                        raise ValueError("Choose a task and search its skills.")
                    result = find_guides(data["id"], data["rev"], data["query"])
                elif path == "/api/cli" and len(data) in (3, 4) and data[0] == "guides":
                    result = find_guides(int(data[1]), int(data[2]), *data[3:])
                elif path == "/api/reviews":
                    if set(data) != {"id", "query"}:
                        raise ValueError("Choose a task to search its project.")
                    result = find_reviews(data["id"], data["query"])
                elif (
                    path == "/api/cli" and len(data) in (2, 3) and data[0] == "reviews"
                ):
                    result = find_reviews(
                        int(data[1]), data[2] if len(data) == 3 else ""
                    )
                elif path == "/api/history":
                    with transaction() as c:
                        result = matches(c, data["id"], data["phrase"], 20)
                elif path == "/api/cli" and len(data) == 2 and data[0] == "handoff":
                    result = handoff(project=data[1])
                elif (
                    path == "/api/cli"
                    and len(data) == 2
                    and data[0] == "preview-handoff"
                ):
                    result = handoff(tid=int(data[1]))
                elif path == "/api/cli" and len(data) == 2 and data[0] == "plan":
                    if not any(r["project"] == data[1] for r in registered_projects()):
                        raise ValueError("Choose a registered code project.")
                    with transaction() as c:
                        result = project_plan.read(c, data[1])
                elif (
                    path == "/api/cli"
                    and data[0] == "milestone"
                    and len(data) in (2, 3)
                ):
                    result = milestone(
                        data[1], int(data[2]) if len(data) == 3 else None
                    )
                elif path == "/api/cli" and len(data) in (1, 2) and data[0] == "skills":
                    with transaction() as c:
                        result = learning.skills(c, data[1] if len(data) == 2 else None)
                elif path == "/api/cli" and data == ["related"]:
                    with transaction() as c:
                        result = related.read(c)
                elif path == "/api/cli" and data == ["feedback"]:
                    with transaction() as c:
                        result = guides.recent(c)
                elif path == "/api/cli" and data == ["projects"]:
                    result = registered_projects()
                elif path == "/api/cli" and data == ["scopes"]:
                    result = available_scopes()
                elif path == "/api/cli" and data[0] in (
                    "files",
                    "read",
                    "search",
                    "history",
                ):
                    output = inspect_task(data)
                    result = "".join(
                        ch for ch in output if ch.isprintable() or ch in "\n\t"
                    )
                else:
                    result = change(cli(data) if path == "/api/cli" else data)
            elif match := re.fullmatch(
                r"/api/patch/([1-9][0-9]{0,17})/([a-f0-9]{40})", path
            ):
                patch = download(int(match[1]), match[2])
                return self.send(
                    200,
                    patch.encode(),
                    "text/x-patch",
                    f"relay-{match[1]}-{match[2][:9]}.patch",
                )
            elif path == "/api/handoff":
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if set(query) != {"project"} or len(query["project"]) != 1:
                    raise ValueError("Choose a project.")
                result = handoff(project=query["project"][0])
            elif match := re.fullmatch(r"/api/handoff/([1-9][0-9]{0,17})", path):
                result = handoff(tid=int(match[1]))
            elif match := re.fullmatch(r"/api/milestone/([1-9][0-9]{0,17})", path):
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if set(query) != {"project"} or len(query["project"]) != 1:
                    raise ValueError("Choose one project.")
                result = milestone(query["project"][0], int(match[1]))
            elif (LIBRARY or LIBRARY_EDITOR) and path in (
                "/library/",
                "/library.css",
                "/library.js",
            ):
                name, mime = {
                    "/library/": ("library.html", "text/html"),
                    "/library.css": ("library.css", "text/css"),
                    "/library.js": ("library.js", "text/javascript"),
                }[path]
                return self.asset(ROOT / "web" / name, mime)
            elif path.startswith("/peek/"):
                name = path[6:] or "index.html"
                if name not in PEEK_ASSETS or not (PEEK / name).is_file():
                    return self.send(404, b"{}")
                return self.asset(PEEK / name, PEEK_ASSETS[name])
            elif path in (
                "/",
                "/app.js",
                "/providers.js",
                "/theme.js",
                "/style.css",
                "/mark.svg",
            ) or (SOURCE and path in ("/source.html", "/source.js", "/source.css")):
                name = "index.html" if path == "/" else path[1:]
                mime = {
                    "index.html": "text/html",
                    "source.html": "text/html",
                    "source.css": "text/css",
                    "source.js": "text/javascript",
                    "app.js": "text/javascript",
                    "providers.js": "text/javascript",
                    "theme.js": "text/javascript",
                    "style.css": "text/css",
                    "mark.svg": "image/svg+xml",
                }[name]
                return self.asset(ROOT / "web" / name, mime)
            else:
                query = parse_qs(urlsplit(self.path).query)
                result = read(path, int(query.get("before", [2**63 - 1])[0]))
            self.send(200, dump(result).encode())
        except PeekUnavailable:
            self.send(503, b'{"error":"Task list unavailable. Retry shortly."}')
        except (
            TypeError,
            KeyError,
            AttributeError,
            IndexError,
            OverflowError,
            ValueError,
        ) as err:
            self.send(
                409,
                dump(
                    {
                        "error": str(err)[:140]
                        if isinstance(err, ValueError)
                        else "Invalid request"
                    }
                ).encode(),
            )
        except Exception:  # noqa: BLE001 - redact host exceptions at the HTTP boundary
            self.send(500, b'{"error":"Operation unavailable. Refresh to check."}')

    def do_GET(self):
        self.handle_api(False)

    def do_POST(self):
        self.handle_api(True)


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) > 1:
        if len(sys.argv) != 4 or sys.argv[1] != "import":
            raise SystemExit("Usage: python3 host.py import PROJECT TITLE < demo.jsonl")
        init(recover=False)
        try:
            imported = import_transcript(
                sys.argv[2], sys.argv[3], sys.stdin.buffer.read(7500001)
            )
        except (ValueError, subprocess.SubprocessError) as exc:
            raise SystemExit(str(exc)) from None
        print("Ready task #" + str(imported["id"]))
        raise SystemExit()
    if os.environ.get("CREDENTIALS_DIRECTORY"):
        path = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "relay-source"
        if path.is_file():
            SOURCE = load_source(path)
    directory = os.environ.get("RELAY_PROJECTS_DIR") or os.environ.get(
        "CREDENTIALS_DIRECTORY"
    )
    if directory:
        PROJECT_BUNDLES = load_projects(Path(directory))
    library_path = os.environ.get("RELAY_LIBRARY")
    if os.environ.get("RELAY_LIBRARY_SOCKET"):
        LIBRARY_EDITOR = library.remote(os.environ["RELAY_LIBRARY_SOCKET"])
        with suppress(ValueError):
            refresh_library()
    elif library_path and Path(library_path).is_file():
        LIBRARY = library.load(Path(library_path))
    server = ThreadingHTTPServer(("127.0.0.1", 8492), Browser)
    init(seed=True)
    if matrix_projects():
        threading.Thread(target=deliver_alerts, daemon=True).start()
    related.start(transaction, engine)
    server.serve_forever()
