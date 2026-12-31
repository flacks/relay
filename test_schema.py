"""Upgrade disposable SQLite boards without starting workers or seeding demos."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture
from testsupport import host


class BoardSchema(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(host, "DB", Path(folder) / "board.sqlite"))

    def initialize(self):
        return host.invoke([host.require_worker(), host.DB, "initialize"], {})

    def test_interrupted_upgrade_retries_across_pages_without_rekeying(self):
        with board_fixture.write() as db:
            db.execute("""CREATE TABLE lessons(id INTEGER PRIMARY KEY, task INTEGER,
                project TEXT, state TEXT, text TEXT, rev INTEGER DEFAULT 0)""")
            db.executemany(
                "INSERT INTO lessons VALUES(?,1,'A','Suggested',?,0)",
                [(i, f"Check case {i}") for i in range(1, 129)],
            )
            db.execute("""INSERT INTO lessons VALUES
                (129,1,'A','Dismissed','Use a fixed clock.',4),
                (130,1,'A','Suggested','Use fixed clock',0),
                (131,1,'B','Enabled',NULL,2)""")
        # A malformed legacy row after an entire page must not leave behind
        # the schema marker that suppresses the next import.
        with self.assertRaises(subprocess.CalledProcessError):
            self.initialize()
        with board_fixture.write() as db:
            self.assertEqual(
                [r[0] for r in db.execute("SELECT name FROM sqlite_master")],
                ["lessons"],
            )
            db.execute("UPDATE lessons SET text='Use fixed clock' WHERE id=131")
        self.assertEqual(self.initialize(), {"empty": True})
        with board_fixture.write() as db:
            self.assertEqual(
                db.execute("SELECT count(*) FROM lesson_keys").fetchone()[0], 130
            )
            keys = db.execute("""SELECT lesson FROM lesson_keys
                WHERE key='prose:use fixed clock' ORDER BY lesson""")
            self.assertEqual([r[0] for r in keys], [129, 131])
            db.execute("UPDATE lesson_keys SET current=0 WHERE lesson=129")
            db.execute("INSERT INTO lessons(project,text) VALUES('A','No reimport')")
        self.assertEqual(self.initialize(), {"empty": True})
        with board_fixture.read() as db:
            counts = db.execute("SELECT count(*),sum(current) FROM lesson_keys")
            self.assertEqual(tuple(counts.fetchone()), (130, 129))
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_import_requires_original_adjacent_checks_and_matching_receipt(self):
        self.initialize()
        with board_fixture.write() as db:
            db.execute("DROP TABLE lesson_sources")
            db.execute("DROP TABLE lesson_keys")
            for tid in range(1, 6):
                job = {
                    "project": "A",
                    "stage": "Done",
                    "base": "base",
                    "commit": "",
                    "parent": 12 if tid == 2 else 0,
                }
                text = f"Rule {tid}"
                db.execute("INSERT INTO tasks VALUES(?,?,'{}')", (tid, json.dumps(job)))
                db.execute(
                    "INSERT INTO lessons(task,project,text) VALUES(?,'A',?)",
                    (tid, text),
                )
                run = board_fixture.event(db, tid, "started", "")
                receipt = {
                    "passed": True,
                    "base": "stale" if tid == 3 else "base",
                    "commit": "",
                    "tests": [{"pass": True}, {"pass": True}],
                }
                db.execute(
                    "INSERT INTO git_reviews VALUES(?,?)", (run, json.dumps(receipt))
                )
                board_fixture.event(db, tid, "checks", "")
                if tid == 4:
                    board_fixture.event(db, tid, "note", "Manual addition")
                board_fixture.event(db, tid, "suggestion", text)
                board_fixture.event(db, tid, "accepted", "")
            db.execute("UPDATE events SET at=1")
            db.execute("UPDATE events SET at=2 WHERE task=5 AND kind='suggestion'")
        self.assertEqual(self.initialize(), {"empty": False})
        self.assertEqual(self.initialize(), {"empty": False})
        with board_fixture.read() as db:
            rows = db.execute("SELECT task,checks,passed,accepted FROM lesson_evidence")
            self.assertEqual([tuple(r) for r in rows], [(1, 2, 2, 4)])
            self.assertEqual(
                db.execute("SELECT count(*) FROM related_queue").fetchone()[0], 0
            )
