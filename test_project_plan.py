"""Plan changes and task snapshots use only a disposable board."""

import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing, nullcontext
from pathlib import Path
from unittest.mock import patch

import host


class ProjectPlan(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "board.db"))
        host.init(recover=False)
        self.c = self.enterContext(
            closing(sqlite3.connect(host.DB, isolation_level=None))
        )
        self.c.row_factory = sqlite3.Row
        self.project = "SubQ Proxy"
        self.action = {
            "op": "plan",
            "project": self.project,
            "rev": 0,
            "brief": "Check aliases",
            "title": "Route requests",
        }

    def read(self, project=None):
        return host.worker_action(
            "plan-view",
            {"op": "plan", "project": self.project if project is None else project},
        )

    def summary(self, project, mid):
        return host.worker_action(
            "plan-view", {"op": "milestone", "project": project, "id": mid}
        )

    def snapshot(self, tid):
        return host.task_view(tid, 2**63 - 1)["plan"]

    def save(self, **fields):
        return host.invoke(
            [host.require_worker(), host.DB, "plan"], {**self.action, **fields}
        )

    def close(self, rev):
        return host.invoke(
            [host.require_worker(), host.DB, "plan"],
            {"op": "close-milestone", "project": self.project, "rev": rev},
        )

    def task(self, rev=1, project=None, title="Test task", **fields):
        request = {
            "project": project or self.project,
            "title": title,
            "worker": "strata",
            "model": "local",
            "files": "{}",
        }
        if rev is not None:
            request.update(withPlan=True, planRev=rev)
        task = host.invoke([host.require_worker(), host.DB, "create"], request)["task"]
        if fields:
            # Set up summary fixtures after the native creation and attachment.
            self.c.execute(
                "UPDATE tasks SET data=? WHERE id=?",
                (json.dumps({**task, **fields}), task["id"]),
            )
        return task["id"]

    def test_init_preserves_callers_transaction(self):
        self.c.execute("BEGIN IMMEDIATE")
        self.c.execute(
            "INSERT INTO project_plans VALUES(?,1,'Pending')", (self.project,)
        )
        # Exercise schema setup on a caller-owned transaction. The worker
        # uses its own connection, so check the pending write locally.
        with patch.object(host, "transaction", return_value=nullcontext(self.c)):
            host.init(recover=False)
        self.assertTrue(self.c.in_transaction)
        row = self.c.execute(
            "SELECT rev FROM project_plans WHERE project=?", (self.project,)
        ).fetchone()
        self.assertEqual(row["rev"], 1)
        self.c.rollback()
        host.init(recover=False)
        self.assertEqual(
            self.read(),
            {
                "project": self.project,
                "rev": 0,
                "brief": "",
                "current": None,
                "history": [],
            },
        )

    def test_batch_reads_and_current_milestone(self):
        saved = self.save()
        other = self.save(project="Other", title="One more")
        projects = [self.project, "Other", self.project]
        self.assertEqual(
            host.worker_action("plan-view", {"op": "plans", "projects": projects}),
            [saved, other, saved],
        )
        current = {"op": "milestone", "project": self.project}
        self.assertEqual(
            host.worker_action("plan-view", current),
            self.summary(self.project, saved["current"]["id"]),
        )
        self.close(1)
        with self.assertRaisesRegex(ValueError, "No current milestone"):
            host.worker_action("plan-view", current)

    def test_failed_revision_rolls_back_milestone_rename(self):
        saved = self.save()
        self.assertEqual(self.read(), saved)
        self.c.execute("""CREATE TRIGGER reject_revision BEFORE UPDATE ON project_plans
            BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(subprocess.CalledProcessError):
            self.save(rev=1, title="Renamed")
        self.assertEqual(self.read(), saved)

    def test_summary_counts_all_but_shows_work_first_and_recent_acceptances(self):
        c = self.c
        mid = self.save()["current"]["id"]
        self.assertEqual(self.summary(self.project, mid)["tasks"], [])
        for wrong in [True, -1, 0, 2**63, 1.0, "1", None, mid + 1]:
            with self.assertRaises(ValueError):
                self.summary(self.project, wrong)
        for project in [None, [], "Other", ""]:
            with self.assertRaises(ValueError):
                self.summary(project, mid)

        def attach(stage, pinned=False):
            return self.task(title="Selected", stage=stage, priority=pinned)

        pin, ready = attach("Ready", True), attach("Ready")
        active = [attach(stage) for stage in ("Working", "Blocked", "Review")]
        accepted = [attach("Done") for _ in range(15)]
        for tid in reversed(accepted):
            c.execute("INSERT INTO events(task,kind) VALUES(?,'accepted')", (tid,))
        self.task(rev=None, title="Unrelated")
        self.close(1)
        self.save(rev=2)
        self.task(rev=3, title="New goal")
        before = c.execute("PRAGMA data_version").fetchone()[0]
        result = self.summary(self.project, mid)
        self.assertEqual(c.execute("PRAGMA data_version").fetchone()[0], before)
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
        summary = self.summary(self.project, mid)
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
        result = self.summary(self.project, mid)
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
        first = self.save()["current"]
        self.assertEqual(
            first, {"id": first["id"], "title": "Route requests", "done": 0, "total": 0}
        )
        a = self.task()
        renamed = self.save(rev=1, title="Routing", brief="Latest")
        self.assertEqual(renamed["current"], {**first, "title": "Routing", "total": 1})
        c.execute(
            "UPDATE tasks SET data=json_set(data,'$.stage','Done') WHERE id=?", (a,)
        )
        self.assertEqual(self.read()["current"]["done"], 1)
        b = self.task(rev=2)
        closed = self.close(2)
        self.assertEqual(closed, self.read())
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
            self.snapshot(a),
            {"rev": 1, "brief": "Check aliases", "title": "Route requests"},
        )
        self.assertEqual(
            self.snapshot(b), {"rev": 2, "brief": "Latest", "title": "Routing"}
        )

    def test_brief_only_and_project_boundaries(self):
        c = self.c
        self.assertIsNone(self.snapshot(self.task(rev=None)))
        with self.assertRaisesRegex(ValueError, "Unknown task"):
            self.snapshot(0)
        # Non-integer or out-of-range IDs cannot form a worker detail frame.
        for invalid in (True, 2**63):
            with self.assertRaises(host.BoardUnavailable):
                self.snapshot(invalid)
        self.save(title="")
        self.save(project="Other")
        a = self.task()
        self.assertEqual(
            self.snapshot(a), {"rev": 1, "brief": "Check aliases", "title": ""}
        )
        self.assertEqual(self.read("Other")["current"]["total"], 0)
        current = self.save(rev=1, brief="")["current"]
        self.assertEqual(current["total"], 0)
        for project, rev in [
            (self.project, 1),
            (self.project, 2.0),
            ("Other", True),
            ("Other", 0),
        ]:
            with self.subTest(project=project, rev=rev), self.assertRaises(ValueError):
                self.task(rev=rev, project=project)
        self.assertEqual(self.read()["current"], current)
        self.close(2)
        with self.assertRaises(ValueError):
            self.task(rev=3)
        self.assertEqual(c.execute("SELECT count(*) FROM tasks").fetchone()[0], 2)
        self.assertEqual(c.execute("SELECT count(*) FROM events").fetchone()[0], 2)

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
            {"title": "A\u2028B"},
            {"brief": "a\0b"},
            {"project": None},
            {"op": "unknown"},
            {"extra": "bad"},
        ]:
            with self.assertRaises(ValueError):
                self.save(**{"rev": 1, **change})
        with self.assertRaises(ValueError):
            self.close(0)
        self.assertEqual(self.read(), saved)

    def test_plan_text_limits_precede_unicode_trimming(self):
        saved = self.save(brief="\x1f\nBrief\nnotes\u3000", title="\t Clock \r\n")
        self.assertEqual(saved["brief"], "Brief\nnotes")
        self.assertEqual(saved["current"]["title"], "Clock")
        with self.assertRaises(ValueError):
            self.save(rev=1, title=" " + "🍎" * 40)
        self.assertEqual(self.read(), saved)
