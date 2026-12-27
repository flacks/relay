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

    def task(self, project=None):
        data = {"project": project or self.project, "stage": "Ready"}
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
