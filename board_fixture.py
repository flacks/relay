"""Stage synthetic task events inside a disposable test board transaction."""

import sqlite3
from contextlib import closing, contextmanager

import host


@contextmanager
def write():
    """Only disposable fixtures may mutate board state from Python."""
    with closing(sqlite3.connect(host.DB, timeout=8, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()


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
