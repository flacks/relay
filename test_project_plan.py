"""Plan changes and task snapshots use only a disposable board."""

import json
import sqlite3
import unittest
from contextlib import closing

import project_plan as plan


class ProjectPlan(unittest.TestCase):
    def setUp(self):
        c = self.c = self.enterContext(closing(sqlite3.connect(":memory:")))
        c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY,data TEXT)")
        c.execute("CREATE TABLE events(seq INTEGER PRIMARY KEY,task INTEGER,kind TEXT)")
        c.execute("CREATE TABLE git_reviews(run INTEGER PRIMARY KEY,result TEXT)")
        c.execute("BEGIN IMMEDIATE")
        plan.init(c)
        self.project = "SubQ Proxy"
        self.action = {
            "op": "plan",
            "project": self.project,
            "rev": 0,
            "brief": "Check aliases",
            "title": "Route requests",
        }

    def save(self, **fields):
        return plan.change(self.c, {**self.action, **fields})

    def close(self, rev):
        return plan.change(
            self.c, {"op": "close-milestone", "project": self.project, "rev": rev}
        )

    def task(self, project=None, **fields):
        data = {"project": project or self.project, "stage": "Ready", **fields}
        return self.c.execute(
            "INSERT INTO tasks(data) VALUES(?)", (json.dumps(data),)
        ).lastrowid

    def test_init_and_changes_share_the_callers_transaction(self):
        self.save()
        plan.init(self.c)
        self.assertEqual(plan.read(self.c, self.project)["rev"], 1)
        self.c.rollback()
        plan.init(self.c)
        self.assertEqual(
            plan.read(self.c, self.project),
            {
                "project": self.project,
                "rev": 0,
                "brief": "",
                "current": None,
                "history": [],
            },
        )

    def test_summary_counts_all_but_shows_work_first_and_recent_acceptances(self):
        c = self.c
        mid = self.save()["current"]["id"]
        self.assertEqual(plan.summary(c, self.project, mid)["tasks"], [])
        for wrong in [True, -1, 0, 2**63, 1.0, "1", mid + 1]:
            with self.assertRaises(ValueError):
                plan.summary(c, self.project, wrong)
        for project in [None, [], "Other", ""]:
            with self.assertRaises(ValueError):
                plan.summary(c, project, mid)

        def attach(stage, pinned=False):
            tid = self.task(title="Selected", stage=stage, priority=pinned)
            plan.attach(c, tid, self.project, 1)
            return tid

        pin, ready = attach("Ready", True), attach("Ready")
        active = [attach(stage) for stage in ("Working", "Blocked", "Review")]
        accepted = [attach("Done") for _ in range(15)]
        for tid in reversed(accepted):
            c.execute("INSERT INTO events(task,kind) VALUES(?,'accepted')", (tid,))
        self.task(title="Unrelated")
        self.close(1)
        self.save(rev=2)
        plan.attach(c, self.task(title="New goal"), self.project, 3)
        before = c.total_changes
        result = plan.summary(c, self.project, mid)
        self.assertEqual(c.total_changes, before)
        self.assertTrue(result["closed"])
        self.assertEqual(
            (result["total"], result["done"], result["omitted"]), (20, 15, 8)
        )
        self.assertEqual(
            result["counts"],
            {"Ready": 2, "Working": 1, "Blocked": 1, "Review": 1, "Done": 15},
        )
        ids = [task["id"] for task in result["tasks"]]
        self.assertCountEqual(ids[:3], active)
        self.assertEqual(ids[3:], [pin, ready, *accepted[:7]])

    def test_summary_counts_pauses_separately_from_blockers(self):
        mid = self.save()["current"]["id"]
        paused = self.task(stage="Blocked", paused=True, progress="Private result")
        blocked = self.task(stage="Blocked")
        for tid in (paused, blocked):
            plan.attach(self.c, tid, self.project, 1)
        summary = plan.summary(self.c, self.project, mid)
        self.assertEqual(summary["counts"], {"Paused": 1, "Blocked": 1})
        self.assertEqual(
            {row["id"]: row["stage"] for row in summary["tasks"]},
            {paused: "Paused", blocked: "Blocked"},
        )
        self.assertNotIn("Private result", str(summary))

    def test_summary_includes_only_the_current_matching_review_metadata(self):
        c = self.c
        mid = self.save()["current"]["id"]
        patch = {"path": "lib/options.blood", "diff": "private"}
        tests = [{"pass": True, "detail": "private"}, {"pass": False}]
        review = {"base": "a", "commit": "b", "patches": [patch], "tests": tests}

        def report(stage="Done", edit=True, **overrides):
            tid = self.task(
                title="Validate",
                stage=stage,
                edit=edit,
                base="a",
                commit="b" if edit else "",
                brief="private",
            )
            plan.attach(c, tid, self.project, 1)
            run = c.execute(
                "INSERT INTO events(task,kind) VALUES(?,'started')", (tid,)
            ).lastrowid
            c.execute(
                "INSERT INTO git_reviews VALUES(?,?)",
                (run, json.dumps({**review, **overrides})),
            )
            return tid

        ok = report()
        findings = report("Review", False, commit="", patches=[])
        stale = report()
        c.execute("INSERT INTO events(task,kind) VALUES(?,'started')", (stale,))
        for stage in ("Ready", "Working", "Blocked"):
            report(stage)
        report(commit="different")
        report(base="different")
        result = plan.summary(c, self.project, mid)
        self.assertNotIn("private", json.dumps(result))
        self.assertNotIn("Check aliases", json.dumps(result))
        tasks = {t["id"]: t for t in result["tasks"]}
        self.assertEqual(tasks[ok]["files"], [patch["path"]])
        self.assertEqual(tasks[findings]["files"], [])
        for tid, task in tasks.items():
            expected = (1, 2) if tid in (ok, findings) else (0, 0)
            self.assertEqual((task["passed"], task["checks"]), expected)
            if tid != ok:
                self.assertEqual(task["files"], [])

    def test_renaming_closing_and_tracking_the_original_tasks(self):
        c = self.c
        a, b = self.task(), self.task()
        first = self.save()["current"]
        self.assertEqual(
            first, {"id": first["id"], "title": "Route requests", "done": 0, "total": 0}
        )
        plan.attach(c, a, self.project, 1)
        renamed = self.save(rev=1, title="Routing", brief="Latest")
        self.assertEqual(renamed["current"], {**first, "title": "Routing", "total": 1})
        c.execute(
            "UPDATE tasks SET data=json_set(data,'$.stage','Done') WHERE id=?", (a,)
        )
        self.assertEqual(plan.read(c, self.project)["current"]["done"], 1)
        plan.attach(c, b, self.project, 2)
        closed = self.close(2)
        self.assertEqual(
            (closed["current"], closed["brief"], closed["rev"]), (None, "Latest", 3)
        )
        self.assertEqual(
            closed["history"], [{**first, "title": "Routing", "done": 1, "total": 2}]
        )
        second = self.save(rev=3)["current"]
        self.assertNotEqual(first["id"], second["id"])
        c.execute(
            "UPDATE tasks SET data=json_set(data,'$.stage','Done') WHERE id=?", (b,)
        )
        self.assertEqual(
            self.close(4)["history"], [second, {**closed["history"][0], "done": 2}]
        )
        self.assertEqual(
            plan.snapshot(c, a),
            {"rev": 1, "brief": "Check aliases", "title": "Route requests"},
        )
        self.assertEqual(
            plan.snapshot(c, b), {"rev": 2, "brief": "Latest", "title": "Routing"}
        )

    def test_brief_only_and_project_boundaries(self):
        c = self.c
        a = self.task()
        self.assertIsNone(plan.snapshot(c, a))
        self.save(title="")
        self.save(project="Other")
        plan.attach(c, a, self.project, 1)
        self.assertEqual(
            plan.snapshot(c, a), {"rev": 1, "brief": "Check aliases", "title": ""}
        )
        self.assertEqual(plan.read(c, "Other")["current"]["total"], 0)
        current = self.save(rev=1, brief="")["current"]
        self.assertEqual(current["total"], 0)
        for tid, project, rev in [
            (a, self.project, 2),
            (self.task(), "Other", 1),
            (self.task(), self.project, 1),
            (self.task(), self.project, 2.0),
            (self.task("Other"), "Other", True),
            (self.task("Other"), "Other", 0),
            (999, self.project, 2),
            (True, "Other", 1),
        ]:
            with self.assertRaises(ValueError):
                plan.attach(c, tid, project, rev)
        self.assertEqual(plan.read(c, self.project)["current"], current)
        self.close(2)
        with self.assertRaises(ValueError):
            plan.attach(c, self.task(), self.project, 3)

    def test_invalid_or_stale_edits_preserve_previous_plan(self):
        with self.assertRaises(ValueError):
            self.close(0)
        saved = self.save(title="🍎" * 40, brief="é" * 240)
        for change in [
            {"rev": 0},
            {"rev": True},
            {"rev": 1.0},
            {"rev": "1"},
            {"brief": "é" * 241},
            {"title": "🍎" * 41},
            {"title": "   "},
            {"brief": {}},
            {"title": []},
            {"title": "A\nB"},
            {"brief": "a\0b"},
            {"project": None},
            {"op": "unknown"},
            {"extra": "bad"},
        ]:
            with self.assertRaises(ValueError):
                self.save(**{"rev": 1, **change})
        with self.assertRaises(ValueError):
            self.close(0)
        self.assertEqual(plan.read(self.c, self.project), saved)
