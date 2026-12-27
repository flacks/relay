"""Project milestones and the instructions attached to each task at creation."""


def init(c):
    c.execute("""CREATE TABLE IF NOT EXISTS project_plans(
        project TEXT PRIMARY KEY, rev INTEGER NOT NULL, brief TEXT NOT NULL)""")
    c.execute("""CREATE TABLE IF NOT EXISTS milestones(
        id INTEGER PRIMARY KEY, project TEXT NOT NULL, title TEXT NOT NULL,
        closed INTEGER NOT NULL DEFAULT 0)""")
    c.execute("""CREATE UNIQUE INDEX IF NOT EXISTS current_milestone
        ON milestones(project) WHERE closed=0""")
    c.execute("""CREATE TABLE IF NOT EXISTS task_plans(
        task INTEGER PRIMARY KEY REFERENCES tasks(id), milestone INTEGER REFERENCES milestones(id),
        rev INTEGER NOT NULL, brief TEXT NOT NULL, title TEXT NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS milestone_tasks ON task_plans(milestone)")


def read(c, project):
    if not isinstance(project, str) or not project.strip():
        raise ValueError("Choose a project.")
    row = c.execute(
        "SELECT rev,brief FROM project_plans WHERE project=?", (project,)
    ).fetchone()
    result = {
        "project": project,
        "rev": row["rev"] if row else 0,
        "brief": row["brief"] if row else "",
        "current": None,
        "history": [],
    }
    rows = c.execute(
        """
        SELECT m.id,m.title,m.closed,count(t.id) AS total,
               count(CASE WHEN json_extract(t.data,'$.stage')='Done' THEN 1 END) AS done
        FROM milestones m LEFT JOIN task_plans a ON a.milestone=m.id
        LEFT JOIN tasks t ON t.id=a.task
        WHERE m.project=? GROUP BY m.id ORDER BY m.id DESC
    """,
        (project,),
    )
    for row in rows:
        item = dict(row)
        if item.pop("closed"):
            result["history"].append(item)
        else:
            result["current"] = item
    return result


def _checked(c, project, rev):
    plan = read(c, project)
    if type(rev) is not int or rev != plan["rev"]:
        raise ValueError("Project plan changed. Refresh and retry.")
    return plan


def _text(value, limit):
    if not isinstance(value, str) or "\0" in value or len(value.encode()) > limit:
        raise ValueError(f"Expected text of at most {limit} UTF-8 bytes.")
    return value.strip()


def change(c, data):
    if not isinstance(data, dict) or "op" not in data:
        raise ValueError("Invalid plan.")
    plan = _checked(c, data.get("project"), data.get("rev"))
    project, current = plan["project"], plan["current"]
    keys = {"op", "project", "rev"}
    if data.get("op") == "close-milestone" and set(data) == keys:
        if not current:
            raise ValueError("No open milestone.")
        c.execute("UPDATE milestones SET closed=1 WHERE id=?", (current["id"],))
        brief = plan["brief"]
    elif data.get("op") == "plan" and set(data) == keys | {"brief", "title"}:
        title = _text(data["title"], 160)
        brief = _text(data["brief"], 480)
        if len(title.splitlines()) > 1:
            raise ValueError("Keep the milestone on one line.")
        if current and not title:
            raise ValueError("Close the open milestone before clearing its title.")
        if title:
            c.execute(
                """INSERT INTO milestones(project,title) VALUES(?,?)
                ON CONFLICT(project) WHERE closed=0 DO UPDATE SET title=excluded.title""",
                (project, title),
            )
    else:
        raise ValueError("Invalid plan action.")
    c.execute(
        """INSERT INTO project_plans(project,rev,brief) VALUES(?,?,?)
        ON CONFLICT(project) DO UPDATE SET rev=excluded.rev, brief=excluded.brief""",
        (project, plan["rev"] + 1, brief),
    )
    return read(c, project)


def _task_id(tid):
    if type(tid) is not int or not 0 < tid < 2**63:
        raise ValueError("Invalid task ID.")


def attach(c, tid, project, rev):
    _task_id(tid)
    plan = _checked(c, project, rev)
    milestone = plan["current"] or {}
    if not milestone and not plan["brief"]:
        raise ValueError("No plan to attach.")
    saved = c.execute(
        """
        INSERT INTO task_plans(task,milestone,rev,brief,title)
        SELECT id,?,?,?,? FROM tasks WHERE id=? AND json_extract(data,'$.project')=?
        ON CONFLICT(task) DO NOTHING
    """,
        (
            milestone.get("id"),
            rev,
            plan["brief"],
            milestone.get("title", ""),
            tid,
            project,
        ),
    )
    if not saved.rowcount:
        raise ValueError("Choose an unattached task from this project.")


def snapshot(c, tid):
    _task_id(tid)
    row = c.execute(
        "SELECT rev,brief,title FROM task_plans WHERE task=?", (tid,)
    ).fetchone()
    return dict(row) if row else None
