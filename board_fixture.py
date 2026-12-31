"""Inspect disposable boards and stage synthetic task events for tests."""

import http.client
import json
import sqlite3
from contextlib import closing, contextmanager

from testsupport import host, web_server


def _cli_frame(args):
    """Let the real listener parse argv without executing the command."""
    frames = []

    def capture(**frame):
        frames.append(frame)
        return web_server.Reply(200, b"{}")

    with (
        web_server.serve(host.native("relay-web"), 0, capture) as server,
        closing(
            http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=4)
        ) as conn,
    ):
        conn.request(
            "POST",
            "/api/cli",
            host.dump(args).encode(),
            {"Content-Type": "application/json", "X-Relay": "1"},
        )
        with conn.getresponse() as res:
            body = res.read()
            if res.status == 409 and not frames:
                raise ValueError(json.loads(body)["error"])
            if res.status != 200 or len(frames) != 1:
                raise AssertionError("Expected a single CLI callback.")
    return frames[0]


def cli(args):
    """Prepare a change so the test can inspect it or simulate a stale preview."""
    frame = _cli_frame(args)
    if frame["op"] != "command":
        raise AssertionError("Expected a CLI mutation.")
    return host.command(json.loads(frame["body"]))


def cli_request(args):
    reply = host.serve_request(**_cli_frame(args))
    result = json.loads(reply.body)
    if reply.status != 200:
        raise ValueError(result["error"])
    return result


@contextmanager
def read():
    """Inspect a consistent snapshot without creating or changing the fixture."""
    path = host.DB.absolute().as_uri() + "?mode=ro"
    with closing(
        sqlite3.connect(path, uri=True, timeout=8, isolation_level=None)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db


@contextmanager
def write():
    """Only disposable fixtures may mutate board state from Python."""
    with closing(sqlite3.connect(host.DB, timeout=8, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()


def task(c, tid):
    row = c.execute("SELECT data FROM tasks WHERE id=?", (tid,)).fetchone()
    if not row:
        raise ValueError("Unknown task")
    return host.decode_task(row[0])


def last_start(c, tid):
    return c.execute(
        "SELECT max(seq) FROM events WHERE task=? AND kind='started'", (tid,)
    ).fetchone()[0]


def receipt(c, run):
    row = c.execute("SELECT result FROM git_reviews WHERE run=?", (run,)).fetchone()
    return json.loads(row[0]) if row else None


def session_head(c, tid):
    row = c.execute(
        "SELECT task,model,thread,turn,turns,mode FROM codex_sessions WHERE task=?",
        (tid,),
    ).fetchone()
    return dict(row) if row else None


def event(c, tid, kind, text):
    return c.execute(
        "INSERT INTO events(task,kind,text) VALUES(?,?,?)", (tid, kind, text)
    ).lastrowid


def apply(c, task, op, **options):
    """Run the task engine without launching a worker or delivering alerts."""
    decision = host.engine(op=op, task=task, rev=task["rev"], **options)
    _record(c, task, decision)
    return decision


def _abandon_turn(c, tid):
    c.execute("UPDATE codex_sessions SET mode='fork' WHERE task=? AND turns>0", (tid,))
    c.execute("DELETE FROM codex_sessions WHERE task=? AND turns=0", (tid,))


def _record(c, task, decision):
    tid, project = task["id"], task["project"]
    if decision["uncertainTurn"]:
        _abandon_turn(c, tid)
    c.execute("UPDATE tasks SET data=? WHERE id=?", (host.dump(decision["task"]), tid))
    seq = event(c, tid, decision["kind"], decision["text"])
    for extra in decision["following"]:
        event(c, tid, extra["kind"], extra["text"])

    # Recovery tests distinguish a live launch from a simulated one even
    # when the Matrix route changes before the board is reopened.
    if (
        decision["launch"]
        and project in host.matrix_projects()
        and host.adapters.live(task["worker"])
    ):
        c.execute("INSERT INTO matrix_runs VALUES(?)", (tid,))
    if decision["alert"]:
        alert = {"ID": f"relay-{seq}", "Project": project, "Reason": decision["alert"]}
        preview = c.execute(
            "INSERT INTO previews(task,channel,data) VALUES(?,'Matrix',?)",
            (tid, host.dump(alert)),
        ).lastrowid
        eligible = c.execute("DELETE FROM matrix_runs WHERE task=?", (tid,)).rowcount
        if eligible and project in host.matrix_projects():
            c.execute("INSERT INTO matrix_outbox(preview) VALUES(?)", (preview,))
