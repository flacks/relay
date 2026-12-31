"""Accepted review projections over a disposable on-disk board."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from testsupport import host

PROJECT = "Relay code"
BASE = "a" * 40
PIN = "b" * 40
COMMIT = "c" * 40


class Reviews(unittest.TestCase):
    def setUp(self):
        path = (
            Path(self.enterContext(tempfile.TemporaryDirectory())) / "reviews.sqlite3"
        )
        self.enterContext(patch.object(host, "DB", path))
        host.init(recover=False)
        self.c = self.enterContext(closing(sqlite3.connect(path, isolation_level=None)))
        self.target = self.task(stage="Ready", title="Check the project")
        self.other = self.task(stage="Ready", project="Other", scope="files-docs")

    def results(self):
        return host.find_reviews(self.target)

    def include(self, target, source):
        return host.change(
            {
                "id": target,
                "rev": 8,
                "op": "include-review",
                "source": source,
                "sourceRev": 8,
            }
        )

    def task(self, **kwargs):
        data = {
            "title": "Read a line",
            "project": PROJECT,
            "stage": "Done",
            "base": BASE,
            "sourceRev": PIN,
            "commit": COMMIT,
            "edit": True,
            "scope": "navigation",
            "rev": 8,
            "brief": "PRIVATE CHECKPOINT",
            **kwargs,
        }
        tid = self.c.execute("INSERT INTO tasks(files) VALUES('{}')").lastrowid
        self.c.execute(
            "UPDATE tasks SET data=? WHERE id=?", (json.dumps(dict(data, id=tid)), tid)
        )
        return tid

    def event(self, tid, kind, text="PRIVATE"):
        return self.c.execute(
            "INSERT INTO events(task,kind,text) VALUES(?,?,?)", (tid, kind, text)
        ).lastrowid

    def receipt(self, tid, **fields):
        run = self.event(tid, "started")
        data = {
            "base": BASE,
            "commit": COMMIT,
            "diff": "PRIVATE PATCH",
            "patches": [{"path": "tools.blood", "diff": "PRIVATE"}],
            "tests": [{"pass": True, "detail": "PRIVATE OUTPUT"}],
            "passed": True,
            **fields,
        }
        self.c.execute("INSERT INTO git_reviews VALUES(?,?)", (run, json.dumps(data)))

    def test_only_the_accepted_report_and_its_receipt(self):
        tid = self.task()
        self.c.execute(
            "INSERT INTO task_plans VALUES(?,NULL,1,'PRIVATE','Preserve compatibility')",
            (tid,),
        )
        self.receipt(tid)
        self.event(tid, "report", "PRIVATE stale")
        self.receipt(tid)
        self.event(tid, "report", "PRIVATE failed attempt")
        self.event(tid, "repair")
        self.event(tid, "evidence")
        self.event(tid, "report", "Blank lines count.")
        self.event(tid, "checks")
        self.event(tid, "suggestion")
        self.event(tid, "accepted")
        self.event(tid, "note")
        before = self.c.execute("PRAGMA data_version").fetchone()
        (item,) = self.results()
        self.assertEqual(self.c.execute("PRAGMA data_version").fetchone(), before)
        self.assertEqual(
            item,
            {
                "id": tid,
                "title": "Read a line",
                "revision": PIN,
                "rev": 8,
                "milestone": "Preserve compatibility",
                "commit": COMMIT,
                "files": ["tools.blood"],
                "text": f"#{tid} Read a line · source {PIN[:9]}\nMilestone · Preserve compatibility\n"
                f"Changed · tools.blood\nPatch {COMMIT[:9]} · 1/1 checks passed\nReport · Blank lines count.",
            },
        )
        for key in (0, -1, True, 1.0, "1", None, 2**63):
            with self.assertRaises(ValueError):
                self.include(self.target, key)
        with self.assertRaises(ValueError):
            self.include(self.other, tid)
        self.include(self.target, tid)
        saved = self.c.execute(
            "SELECT snapshot FROM task_references WHERE task=?", (self.target,)
        ).fetchone()[0]
        self.assertEqual(json.loads(saved), item)

    def test_fork_boundary_and_read_only_findings(self):
        tid = self.task(parent=12, edit=False, commit="")
        self.receipt(tid)
        self.event(tid, "report", "PRIVATE inherited")
        self.event(tid, "accepted")
        self.event(tid, "fork")
        self.assertEqual(self.results(), [])
        self.receipt(
            tid, commit="", patches=[], tests=[{"pass": False}], passed=False, diff=""
        )
        self.event(tid, "report", "Invalid flags accepted.")
        self.event(tid, "findings")
        self.event(tid, "accepted")
        (item,) = self.results()
        self.include(self.target, tid)
        self.assertIn("0/1 checks passed", item["text"])
        self.assertIn("Invalid flags accepted.", item["text"])
        self.assertNotIn("PRIVATE", str(item))
        self.assertEqual(item["files"], [])

    def test_reject_unrelated_missing_and_stale_receipts_or_reports(self):
        for task, receipt in [
            ({"project": "Other"}, {}),
            ({"stage": "Review"}, {}),
            ({"sourceRev": ""}, {}),
            ({"project": "Demo", "scope": ""}, {}),
            ({"parent": 4}, {}),
            ({}, {"base": "d" * 40}),
            ({}, {"commit": "e" * 40}),
        ]:
            tid = self.task(**task)
            self.receipt(tid, **receipt)
            self.event(tid, "report")
            self.event(tid, "accepted")
        for kinds in (
            ("started", "report", "accepted"),
            ("receipt", "accepted"),
            ("receipt", "report"),
            ("receipt", "report", "receipt", "accepted"),
            ("receipt", "accepted", "report"),
            ("receipt", "report", "accepted", "started"),
        ):
            tid = self.task()
            for kind in kinds:
                if kind == "receipt":
                    self.receipt(tid)
                else:
                    self.event(tid, kind)
        self.assertEqual(self.results(), [])

    def test_newest_accepted_first_and_bounded_unicode(self):
        ids = [self.task(title="長文" * 110) for _ in range(2)]
        for tid in reversed(ids):
            self.receipt(tid)
            self.event(tid, "report", "✅" * 1000)
            self.event(tid, "accepted")
        results = self.results()
        self.assertEqual([r["id"] for r in results], ids)
        self.assertLessEqual(len(results[0]["text"].encode()), 640)
        self.assertIn("✅", results[0]["text"])
        self.assertTrue(results[0]["text"].endswith("…"))
