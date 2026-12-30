"""Local, project-scoped citations from accepted reviews."""

import json
import re

import git_project


def _excerpt(value, limit):
    text = " ".join(value.split())
    raw = text.encode()
    if len(raw) <= limit:
        return text
    return raw[: limit - 3].decode(errors="ignore") + "…"


def _citation(tid, task, milestone, review, report):
    title, pin, commit = task["title"], task["sourceRev"], task["commit"]
    files = [patch["path"] for patch in review["patches"]]
    tests = review["tests"]
    passed = sum(test["pass"] for test in tests)
    header = f"#{tid} {_excerpt(title, 112)} · source {pin[:9]}\n"
    if milestone:
        header += f"Milestone · {_excerpt(milestone, 80)}\n"
    if files:
        header += f"Changed · {_excerpt(', '.join(files), 104)}\n"
    mode = f"Patch {commit[:9]}" if commit else "Read only"
    header += f"{mode} · {passed}/{len(tests)} checks passed\nReport · "
    return {
        "id": tid,
        "rev": task["rev"],
        "title": title,
        "milestone": milestone,
        "revision": pin,
        "commit": commit,
        "files": files,
        "text": header + _excerpt(report, 640 - len(header.encode())),
    }


def accepted_runs(c, project, source_id=None):
    """Use the last report of the accepted run, after any fork or repair."""
    rows = c.execute(
        """
        WITH latest AS (
            SELECT t.id,
                   max(CASE WHEN e.kind='fork' THEN seq END) AS fork,
                   max(CASE WHEN e.kind='started' THEN seq END) AS run,
                   max(CASE WHEN e.kind='report' THEN seq END) AS report,
                   max(CASE WHEN e.kind='accepted' THEN seq END) AS accepted
            FROM tasks t JOIN events e ON e.task=t.id
            WHERE json_extract(t.data,'$.project')=?
              AND json_extract(t.data,'$.stage')='Done'
              AND (? IS NULL OR t.id=?)
              AND e.kind IN ('fork','started','report','accepted')
            GROUP BY t.id
        )
        SELECT t.id,t.data,coalesce(p.title,''),r.result,e.text
        FROM latest a JOIN tasks t ON t.id=a.id
        JOIN events e ON e.seq=a.report JOIN git_reviews r ON r.run=a.run
        LEFT JOIN task_plans p ON p.task=t.id
        WHERE a.run<a.report AND a.report<a.accepted
          AND a.run>coalesce(a.fork,0)
          AND (coalesce(json_extract(t.data,'$.parent'),0)=0 OR a.fork IS NOT NULL)
        ORDER BY a.accepted DESC
        """,
        (project, source_id, source_id),
    )
    for tid, data, milestone, result, report in rows:
        task, review = json.loads(data), json.loads(result)
        if (
            git_project.is_code(task)
            and re.fullmatch("[0-9a-f]{40}", task.get("sourceRev", ""))
            and task.get("base")
            and task["base"] == review.get("base")
            and task["commit"] == review.get("commit")
            and bool(task["commit"]) == task["edit"]
            and report.strip()
        ):
            yield tid, task, milestone, review, report


def candidates(c, project, source_id=None):
    for run in accepted_runs(c, project, source_id):
        yield _citation(*run)


def accepted(c, project, source_id):
    if type(source_id) is int and 0 < source_id < 2**63:
        item = next(candidates(c, project, source_id), None)
        if item:
            return item
    raise ValueError("Choose an accepted review from this project.")


def slots(c, tid):
    return c.execute(
        """SELECT (SELECT count(*) FROM task_references WHERE task=?1)
        + (SELECT count(*) FROM task_handoffs WHERE task=?1)
        + (SELECT count(*) FROM task_memories WHERE task=?1)
        + (SELECT count(*) FROM task_guides WHERE task=?1)""",
        (tid,),
    ).fetchone()[0]


def init(c):
    c.execute("""CREATE TABLE IF NOT EXISTS task_memories(
        task INTEGER PRIMARY KEY REFERENCES tasks(id), snapshot TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS task_guides(
        task INTEGER REFERENCES tasks(id), skill TEXT, snapshot TEXT NOT NULL,
        PRIMARY KEY(task,skill))""")
    c.execute("""CREATE TABLE IF NOT EXISTS task_handoffs(
        task INTEGER PRIMARY KEY REFERENCES tasks(id), snapshot TEXT NOT NULL)""")
    c.execute(
        """CREATE TABLE IF NOT EXISTS task_references(
            task INTEGER NOT NULL, source INTEGER NOT NULL, snapshot TEXT NOT NULL,
            PRIMARY KEY(task,source))"""
    )


def attached(c, task_id):
    return [
        json.loads(row[0])
        for row in c.execute(
            "SELECT snapshot FROM task_references WHERE task=? ORDER BY source",
            (task_id,),
        )
    ]


def handoff(c, task_id):
    row = c.execute(
        "SELECT snapshot FROM task_handoffs WHERE task=?", (task_id,)
    ).fetchone()
    return json.loads(row[0]) if row else None


def ready(task):
    if task["stage"] != "Ready" or not git_project.is_code(task):
        raise ValueError("Choose a Ready project task.")


def change(c, task, data):
    ready(task)
    if set(data) != {"op", "id", "rev", "source", "sourceRev"} or any(
        type(data[key]) is not int for key in ("id", "rev", "source", "sourceRev")
    ):
        raise ValueError("Choose a review from the list.")
    tid, source = task["id"], data["source"]
    selected = {item["id"]: item for item in attached(c, tid)}
    if data["op"] == "remove-review":
        if source not in selected or selected[source]["rev"] != data["sourceRev"]:
            raise ValueError("Refresh the attached reviews.")
        c.execute(
            "DELETE FROM task_references WHERE task=? AND source=?", (tid, source)
        )
        return
    snapshot = handoff(c, tid)
    if snapshot and (selected or any(s["id"] == source for s in snapshot["sources"])):
        raise ValueError(
            "Handoff already covers this task or both context slots are full."
        )
    if slots(c, tid) >= 2 or source in selected:
        raise ValueError("Choose up to two distinct context items.")
    citation = accepted(c, task["project"], source)
    if citation["rev"] != data["sourceRev"]:
        raise ValueError("Review changed. Search again.")
    c.execute(
        "INSERT INTO task_references(task,source,snapshot) VALUES(?,?,?)",
        (tid, source, json.dumps(citation, ensure_ascii=False)),
    )
