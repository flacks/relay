"""Local project context. A task only receives the snapshot the operator saw."""

import hashlib
import json
from itertools import batched

import git_project
import project_plan
import reviews


def _fact(tid, t, kind, text, milestone="", files=()):
    return {
        "id": tid,
        "title": t["title"],
        "revision": t["sourceRev"],
        "kind": kind,
        "text": reviews._excerpt(text, 640),
        "milestone": milestone,
        "files": list(files),
    }


def _history(c, project):
    # Preserve operator decisions even when tasks have moved to Done. A fork's
    # copied activity cannot become an independent source for a checkpoint.
    rows = c.execute(
        """
        SELECT t.id,t.data,coalesce(p.title,''),r.result
        FROM tasks t LEFT JOIN task_plans p ON p.task=t.id
        LEFT JOIN git_reviews r ON r.run=(
            SELECT max(seq) FROM events WHERE task=t.id AND kind='started')
        WHERE json_extract(t.data,'$.project')=?
          AND (json_extract(t.data,'$.stage')!='Done' OR json_extract(t.data,'$.brief')!='')
        ORDER BY (SELECT max(seq) FROM events WHERE task=t.id AND kind='checkpoint') DESC,
                 t.id DESC
    """,
        (project,),
    )
    for tid, data, milestone, result in rows:
        task = json.loads(data)
        if not git_project.is_code(task):
            continue
        if task.get("brief"):
            yield _fact(tid, task, "Checkpoint", task["brief"], milestone)
        stage, title = task["stage"], task["title"]
        if stage == "Done":
            continue
        kind = "Next" if stage == "Ready" else stage
        if result and stage in ("Review", "Blocked", "Ready"):
            receipt = json.loads(result)
            if (
                receipt.get("base") == task.get("base")
                and receipt.get("commit") == task.get("commit")
                and receipt.get("passed") is False
            ):
                # Identify failed checks without retaining logs, diffs or model output.
                names = [
                    v["name"]
                    for v in receipt["tests"]
                    if not v["pass"] and not v.get("skipped")
                ]
                if names:
                    title = ", ".join(names) + " · " + title
                    kind = "Failed"
        yield {**_fact(tid, task, kind, title, milestone), "priority": task["priority"]}
    for tid, task, milestone, receipt, report in reviews.accepted_runs(c, project):
        tests = receipt["tests"]
        checks = sum(t["pass"] for t in tests)
        kind = "Accepted" if receipt["passed"] else "Findings"
        text = f"{checks}/{len(tests)} checks · {report}"
        yield _fact(
            tid, task, kind, text, milestone, [p["path"] for p in receipt["patches"]]
        )


def preview(c, engine, project, target=None):
    plan = project_plan.read(c, project)
    current = plan["current"]
    milestone = ""
    latest = current or next(iter(plan["history"]), None)
    if latest:
        status = "" if current else "Closed · "
        milestone = (
            f"{status}{latest['done']}/{latest['total']} accepted · {latest['title']}"
        )
    exclude = set()
    title, files, focus = "", [], current["title"] if current else ""
    if target:
        reviews.ready(target)
        tid = target["id"]
        exclude = {tid, *(r["id"] for r in reviews.attached(c, tid))}
        title = target["title"]
        files = list(
            json.loads(
                c.execute("SELECT files FROM tasks WHERE id=?", (tid,)).fetchone()[0]
            )
        )
        plan = project_plan.snapshot(c, tid)
        if plan:
            focus = plan["title"]
            if current and current["title"] == focus:
                milestone = ""

    # Bound the retained candidates for each section independently. Older
    # matches must survive a burst of unrelated tasks in another section.
    best = {}
    facts = (f for f in _history(c, project) if f["id"] not in exclude)
    groups = {
        "Next": "open",
        "Review": "open",
        "Working": "open",
        "Failed": "risk",
        "Blocked": "risk",
        "Accepted": "review",
        "Findings": "review",
        "Checkpoint": "decision",
    }
    for batch in batched(facts, 128):
        scores = engine(
            "reviews", title=title, files=files, milestone=focus, reviews=batch
        )
        for row, score in zip(batch, scores, strict=True):
            section = best.setdefault(groups[row["kind"]], [])
            section.append(((row.get("priority", False), score), row))
            section.sort(key=lambda pair: pair[0], reverse=True)
            del section[6:]
    by_id = {}
    for section in ("decision", "risk", "review", "open"):
        for _, row in best.get(section, []):
            fact = by_id.setdefault(row["id"], row)
            if fact is row:
                continue
            # Only one link per task. Reserve the start for a failed check:
            # a long checkpoint must never push its status past the byte limit.
            if row["kind"] in ("Failed", "Blocked", "Findings"):
                fact["kind"] = row["kind"]
                fact["text"] = (
                    f"{reviews._excerpt(row['text'], 44)} · Checkpoint · {fact['text']}"
                )
            else:
                fact["text"] = f"{fact['text']} · {row['kind']} · {row['text']}"
    built = engine("handoff", milestone=milestone, items=list(by_id.values()))
    sources = [
        {k: by_id[tid][k] for k in ("id", "title", "revision", "kind")}
        for tid in built["ids"]
    ]
    packet = {"project": project, "text": built["text"], "sources": sources}
    encoded = json.dumps([target["id"] if target else None, packet], ensure_ascii=False)
    packet["version"] = hashlib.sha256(encoded.encode()).hexdigest()
    return packet


def change(c, engine, task, data):
    reviews.ready(task)
    if (
        set(data) != {"id", "rev", "op", "version"}
        or type(data["id"]) is not int
        or type(data["rev"]) is not int
        or not isinstance(data["version"], str)
    ):
        raise ValueError("Choose a project handoff from the preview.")
    tid = task["id"]
    saved = reviews.handoff(c, tid)
    if data["op"] == "remove-handoff":
        if not saved or saved["version"] != data["version"]:
            raise ValueError("Refresh this task before removing its handoff.")
        c.execute("DELETE FROM task_handoffs WHERE task=?", (tid,))
        return
    if saved or len(reviews.attached(c, tid)) >= 2:
        raise ValueError("Remove a handoff or prior review first.")
    packet = preview(c, engine, task["project"], task)
    if not packet["text"] or packet["version"] != data["version"]:
        raise ValueError("Project handoff changed. Preview it again.")
    c.execute(
        "INSERT INTO task_handoffs VALUES(?,?)",
        (tid, json.dumps(packet, ensure_ascii=False)),
    )
