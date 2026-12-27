"""Project-local skill proposals. Only accepted, checked runs supply evidence."""

import hashlib
import json
from itertools import batched

import git_project


def init(c, engine):
    # Track only review decisions observed here. Old guide events also include
    # ordinary steering, retries and copied activity, so never import them.
    c.execute("""CREATE TABLE IF NOT EXISTS review_corrections(
        task INTEGER PRIMARY KEY REFERENCES tasks(id), guide INTEGER NOT NULL REFERENCES events(seq),
        project TEXT NOT NULL, fingerprint BLOB, accepted INTEGER REFERENCES events(seq),
        rule INTEGER REFERENCES lesson_keys(id), checks INTEGER, passed INTEGER)""")
    c.execute("""CREATE INDEX IF NOT EXISTS matching_corrections
        ON review_corrections(project,fingerprint)""")
    c.execute("""CREATE INDEX IF NOT EXISTS corrections_by_rule
        ON review_corrections(rule,accepted DESC)""")
    # A reviewer and a worker can propose the same rule on the same task.
    # Show the operator's wording in that case and count the task only once.
    c.execute("""CREATE VIEW IF NOT EXISTS lesson_evidence AS
        SELECT task,rule,guide suggestion,checks,passed,accepted,1 correction
        FROM review_corrections WHERE rule IS NOT NULL
        UNION ALL
        SELECT task,rule,suggestion,checks,passed,accepted,0 FROM lesson_sources s
        WHERE accepted IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM review_corrections r WHERE r.task=s.task AND r.rule=s.rule)""")
    # This transaction also creates the tables. An interrupted upgrade retries
    # the import without modifying any existing lessons, tasks or events.
    if c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lesson_keys'"
    ).fetchone():
        return
    c.execute("""CREATE TABLE lesson_keys(
        id INTEGER PRIMARY KEY, project TEXT, key TEXT, lesson INTEGER REFERENCES lessons(id),
        current INTEGER DEFAULT 1, UNIQUE(project,key))""")
    c.execute("CREATE UNIQUE INDEX current_rule ON lesson_keys(lesson) WHERE current=1")
    c.execute("""CREATE TABLE lesson_sources(
        task INTEGER PRIMARY KEY REFERENCES tasks(id), run INTEGER REFERENCES git_reviews(run),
        rule INTEGER REFERENCES lesson_keys(id), suggestion INTEGER REFERENCES events(seq),
        checks INTEGER, passed INTEGER, accepted INTEGER REFERENCES events(seq))""")
    c.execute("CREATE INDEX evidence_by_rule ON lesson_sources(rule,accepted DESC)")
    rows = c.execute("SELECT id,project,text FROM lessons ORDER BY id")
    for batch in batched(rows, 128):
        keys = engine("rules", rules=[r["text"] for r in batch])
        c.executemany(
            "INSERT OR IGNORE INTO lesson_keys(project,key,lesson) VALUES(?,?,?)",
            [(r["project"], key, r["id"]) for r, key in zip(batch, keys, strict=True)],
        )
    # Old workers recorded a new suggestion immediately after checks in the
    # same transaction. Don't infer missing duplicates or use inherited events.
    c.execute("""
        WITH latest AS (
            SELECT task, max(CASE WHEN kind='started' THEN seq END) run,
                   max(CASE WHEN kind='fork' THEN seq END) fork,
                   max(CASE WHEN kind='accepted' THEN seq END) accepted
            FROM events WHERE kind IN ('started','fork','accepted') GROUP BY task
        )
        INSERT OR IGNORE INTO lesson_sources
        SELECT t.id,a.run,k.id,s.seq,json_array_length(r.result,'$.tests'),
               (SELECT count(*) FROM json_each(r.result,'$.tests') WHERE json_extract(value,'$.pass')),
               CASE WHEN a.accepted>s.seq THEN a.accepted END
        FROM latest a JOIN tasks t ON t.id=a.task JOIN git_reviews r ON r.run=a.run
        JOIN events h ON h.task=t.id AND h.kind='checks' AND h.seq>a.run
        JOIN events s ON s.seq=h.seq+1 AND s.task=t.id AND s.kind='suggestion' AND s.at=h.at
        JOIN lessons l ON l.task=t.id AND l.text=s.text AND l.project=json_extract(t.data,'$.project')
        JOIN lesson_keys k ON k.lesson=l.id
        WHERE a.run>coalesce(a.fork,0)
          AND (coalesce(json_extract(t.data,'$.parent'),0)=0 OR a.fork IS NOT NULL)
          AND json_extract(r.result,'$.passed')=1
          AND json_extract(r.result,'$.base')=json_extract(t.data,'$.base')
          AND json_extract(r.result,'$.commit')=json_extract(t.data,'$.commit')
          AND ((json_extract(t.data,'$.stage')='Done' AND a.accepted>s.seq)
               OR (json_extract(t.data,'$.stage')='Review' AND coalesce(a.accepted,0)<a.run))
    """)


def suggestion(c, tid, project, text, key, reuse):
    found = c.execute(
        """SELECT k.id,k.current,l.state FROM lesson_keys k JOIN lessons l ON l.id=k.lesson
                         WHERE k.project=? AND k.key=?""",
        (project, key),
    ).fetchone()
    if found:
        if not reuse or not found["current"] or found["state"] != "Suggested":
            return
        rule = found["id"]
    else:
        lesson = c.execute(
            "INSERT INTO lessons(task,project,state,text) VALUES(?,?,'Suggested',?)",
            (tid, project, text),
        ).lastrowid
        rule = c.execute(
            "INSERT INTO lesson_keys(project,key,lesson) VALUES(?,?,?)",
            (project, key, lesson),
        ).lastrowid
    return rule


def direction(c, task, decision, seq):
    tid = task["id"]
    # A newer direction replaces the previous one, even if it is ineligible.
    c.execute(
        "DELETE FROM review_corrections WHERE task=? AND accepted IS NULL", (tid,)
    )
    if decision["correction"]:
        c.execute(
            "INSERT INTO review_corrections(task,guide,project) VALUES(?,?,?)",
            (tid, seq, task["project"]),
        )


def accept(c, engine, task, run, seq, compare=False):
    tid, project = task["id"], task["project"]
    c.execute(
        "UPDATE lesson_sources SET accepted=? WHERE task=? AND run=?",
        (seq, tid, run),
    )
    pending = c.execute(
        """SELECT e.text, r.guide, g.result FROM review_corrections r
           JOIN events e ON e.seq=r.guide JOIN git_reviews g ON g.run=?
           WHERE r.task=? AND r.accepted IS NULL""",
        (run, tid),
    ).fetchone()
    if not pending:
        return
    report = json.loads(pending["result"])
    if (
        pending["guide"] >= run
        or not report["passed"]
        or report["base"] != task["base"]
        or report["commit"] != task["commit"]
    ):
        c.execute("DELETE FROM review_corrections WHERE task=?", (tid,))
        return
    text = pending["text"]
    (key,) = engine("rules", rules=[text])
    # Until the second independent acceptance store only a grouping key and
    # event references. Nothing is added to skills, activity or worker input.
    fingerprint = hashlib.sha256(key.encode()).digest()
    tests = report["tests"]
    c.execute(
        """UPDATE review_corrections SET fingerprint=?,accepted=?,checks=?,passed=?
           WHERE task=?""",
        (fingerprint, seq, len(tests), sum(t["pass"] for t in tests), tid),
    )
    if not c.execute(
        """SELECT 1 FROM review_corrections WHERE project=? AND fingerprint=?
           AND task!=? LIMIT 1""",
        (project, fingerprint, tid),
    ).fetchone():
        if compare and key.startswith("prose:"):
            c.execute("INSERT INTO related_queue(task) VALUES(?)", (tid,))
        return
    # A confirmed alternate remains evidence for the chosen proposal, even
    # when it recurs verbatim. Never revive an edited or dismissed rule.
    existing = c.execute(
        """SELECT r.rule FROM review_corrections r
        JOIN lesson_keys k ON k.id=r.rule JOIN lessons l ON l.id=k.lesson
        WHERE r.project=? AND r.fingerprint=? AND k.current=1
        AND l.state='Suggested' LIMIT 1""",
        (project, fingerprint),
    ).fetchone()
    rule = (
        existing[0] if existing else suggestion(c, tid, project, text, key, reuse=True)
    )
    if rule:
        c.execute(
            """UPDATE review_corrections SET rule=? WHERE project=?
               AND fingerprint=? AND rule IS NULL""",
            (rule, project, fingerprint),
        )


def propose(c, engine, event, task, text, run=None, tests=()):
    if not text.strip():
        return
    project, tid = task["project"], task["id"]
    (key,) = engine("rules", rules=[text])
    rule = suggestion(c, tid, project, text, key, reuse=run is not None)
    if rule is None:
        return
    seq = event(c, tid, "suggestion", text)
    if run is not None:
        c.execute(
            """INSERT OR REPLACE INTO lesson_sources
                     VALUES(?,?,?,?,?,?,NULL)""",
            (tid, run, rule, seq, len(tests), sum(check["pass"] for check in tests)),
        )


def limit(origin):
    return 360 if origin and git_project.is_pinned(json.loads(origin)) else 1200


def check_change(c, engine, row, action, text):
    if action == "enable":
        cap = limit(
            c.execute("SELECT data FROM tasks WHERE id=?", (row["task"],)).fetchone()[0]
        )
        if len(text.encode()) > cap:
            raise ValueError(f"Shorten this skill to {cap} bytes before enabling it.")
        count = c.execute(
            "SELECT count(*) FROM lessons WHERE project=? AND state='Enabled' AND id!=?",
            (row["project"], row["id"]),
        ).fetchone()[0]
        if count >= 3:
            raise ValueError("Disable a project skill before enabling another.")
    if action == "save":
        (key,) = engine("rules", rules=[text])
        # Keep the original key too, so editing or dismissing a proposal
        # cannot cause the same worker suggestion to reappear.
        owner = c.execute(
            "SELECT lesson FROM lesson_keys WHERE project=? AND key=?",
            (row["project"], key),
        ).fetchone()
        if owner and owner[0] != row["id"]:
            raise ValueError("Another project skill already uses this rule.")
        # Evidence belongs to a wording, not to an editable skill ID. Restoring
        # the original wording also restores the reviews that supported it.
        c.execute(
            "UPDATE lesson_keys SET current=0 WHERE lesson=? AND current=1",
            (row["id"],),
        )
        c.execute(
            """INSERT INTO lesson_keys(project,key,lesson) VALUES(?,?,?)
               ON CONFLICT(project,key) DO UPDATE SET current=1""",
            (row["project"], key, row["id"]),
        )


def skills(c, project=None, *, lesson=None):
    rows = c.execute(
        """SELECT l.*, k.id active_rule,k.key active_key,t.data origin,
        coalesce(totals.n,0) accepted, coalesce(totals.corrections,0) corrections
        FROM lessons l LEFT JOIN lesson_keys k ON k.lesson=l.id AND k.current=1
        LEFT JOIN (SELECT rule,count(*) n,sum(correction) corrections
                   FROM lesson_evidence GROUP BY rule) totals ON totals.rule=k.id
        LEFT JOIN tasks t ON t.id=l.task
        WHERE l.state!='Dismissed' AND (? IS NULL OR l.project=?) AND (? IS NULL OR l.id=?)
        ORDER BY (l.state='Suggested' AND coalesce(totals.corrections,0)>=2) DESC,
                 (l.state='Suggested' AND coalesce(totals.n,0)>=2) DESC, (l.state='Suggested') DESC, l.id DESC""",
        (project, project, lesson, lesson),
    )
    result = []
    for row in rows:
        skill = dict(row)
        origin = skill.pop("origin")
        key = skill.pop("active_key")
        sources = c.execute(
            """
            SELECT s.task, json_extract(t.data,'$.title') title, e.text rule,
                   json_extract(t.data,'$.sourceRev') revision,
                   coalesce(p.title,'') milestone, s.checks, s.passed, s.correction, r.fingerprint
            FROM lesson_evidence s JOIN events e ON e.seq=s.suggestion
            JOIN tasks t ON t.id=s.task LEFT JOIN task_plans p ON p.task=s.task
            LEFT JOIN review_corrections r ON s.correction AND r.task=s.task
            WHERE s.rule=? ORDER BY s.correction DESC, s.accepted DESC LIMIT 6
        """,
            (skill.pop("active_rule"),),
        )
        evidence = []
        for source in sources:
            item = dict(source)
            fingerprint = item.pop("fingerprint")
            if item.pop("correction"):
                item["correction"] = True
                if fingerprint != hashlib.sha256(key.encode()).digest():
                    item["paraphrase"] = True
            evidence.append(item)
        result.append(
            {
                **skill,
                "recurring": row["accepted"] >= 2,
                "limit": limit(origin),
                "evidence": evidence,
            }
        )
    return result


def repeated_guides(c, lesson):
    """A deliberate attachment on two corrected tasks can explain a target."""
    return dict(
        c.execute(
            """
        SELECT g.skill,count(*) n FROM lesson_keys k
        JOIN review_corrections r ON r.rule=k.id
        JOIN task_guides g ON g.task=r.task
        WHERE k.lesson=? AND k.current=1
        GROUP BY g.skill HAVING count(*)>=2 ORDER BY n DESC,g.skill
    """,
            (lesson,),
        )
    )


def verified(c, ref):
    # Accepting another review can change the evidence without bumping the
    # lesson revision. Bind both values to each step of a library edit.
    if (
        not isinstance(ref, dict)
        or set(ref) != {"lesson", "rev", "accepted"}
        or any(type(n) is not int or not 0 <= n < 2**63 for n in ref.values())
        or not ref["accepted"]
    ):
        raise ValueError("Choose a lesson backed by an accepted review.")
    rows = skills(c, lesson=ref["lesson"])
    if (
        not rows
        or rows[0]["rev"] != ref["rev"]
        or rows[0]["accepted"] != ref["accepted"]
    ):
        raise ValueError("The rule or its evidence changed. Reopen Learning.")
    return rows[0]
