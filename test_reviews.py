"""Accepted review projections over a local in-memory board."""

import json
import sqlite3
import unittest
from contextlib import closing

import project_plan
import reviews

PROJECT = "Relay code"
BASE = "a" * 40
PIN = "b" * 40
COMMIT = "c" * 40


class Reviews(unittest.TestCase):
    def setUp(self):
        c = self.c = self.enterContext(closing(sqlite3.connect(":memory:")))
        c.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY, data TEXT)")
        c.execute(
            "CREATE TABLE events(seq INTEGER PRIMARY KEY,task INTEGER,kind TEXT,text TEXT)"
        )
        c.execute("CREATE TABLE git_reviews(run INTEGER PRIMARY KEY,result TEXT)")
        project_plan.init(c)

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
        return self.c.execute(
            "INSERT INTO tasks(data) VALUES(?)", (json.dumps(data),)
        ).lastrowid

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
        before = self.c.total_changes
        item = reviews.accepted(self.c, PROJECT, tid)
        self.assertEqual(list(reviews.candidates(self.c, PROJECT)), [item])
        self.assertEqual(self.c.total_changes, before)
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
                reviews.accepted(self.c, PROJECT, key)
        with self.assertRaises(ValueError):
            reviews.accepted(self.c, "Other", tid)

    def test_fork_boundary_and_read_only_findings(self):
        tid = self.task(parent=12, edit=False, commit="")
        self.receipt(tid)
        self.event(tid, "report", "PRIVATE inherited")
        self.event(tid, "accepted")
        self.event(tid, "fork")
        self.assertEqual(list(reviews.candidates(self.c, PROJECT)), [])
        self.receipt(
            tid, commit="", patches=[], tests=[{"pass": False}], passed=False, diff=""
        )
        self.event(tid, "report", "Invalid flags accepted.")
        self.event(tid, "findings")
        self.event(tid, "accepted")
        item = reviews.accepted(self.c, PROJECT, tid)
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
        self.assertEqual(list(reviews.candidates(self.c, PROJECT)), [])

    def test_newest_accepted_first_and_bounded_unicode(self):
        ids = [self.task(title="長文" * 110) for _ in range(2)]
        for tid in reversed(ids):
            self.receipt(tid)
            self.event(tid, "report", "✅" * 1000)
            self.event(tid, "accepted")
        results = list(reviews.candidates(self.c, PROJECT))
        self.assertEqual([r["id"] for r in results], ids)
        self.assertLessEqual(len(results[0]["text"].encode()), 640)
        self.assertIn("✅", results[0]["text"])
        self.assertTrue(results[0]["text"].endswith("…"))
