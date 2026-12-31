"""Exercise actual local Git and the native Relay engine, with scripted replies."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import git_project as project
from testsupport import host


def replay(tid, seconds=1500):
    steps = [
        {"action": "read", "path": project.FILE},
        {
            "action": "replace",
            "path": project.FILE,
            "before": ": 25,",
            "after": f": {seconds},",
        },
        {
            "action": "finish",
            "summary": "Updated the focus duration.",
            "lesson": "Check the units before changing a preset.",
        },
    ]
    with board.write() as c:
        board.apply(c, board.task(c, tid), "start", confirm=True, edit=True)
        run = board.last_start(c, tid)
    with patch.object(host, "completion", side_effect=map(json.dumps, steps)):
        host.work(tid, run)
    return run


class GitReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch.object(host, "DB", Path(tmp.name) / "demo.sqlite3")
        p.start()
        self.addCleanup(p.stop)
        host.init()
        t = host.change(
            {
                "op": "add",
                "project": project.PROJECT,
                "text": "Fix the 25-minute focus timer",
            }
        )
        self.tid = t["id"]
        self.base = t["base"]
        self.repo = project.repository(host.DB.parent)

    def git(self, *args):
        return project.git(self.repo, *args).strip()

    def view(self):
        return host.read(f"/api/task/{self.tid}")

    def act(self, op, **args):
        t = self.view()["task"]
        return host.change({"op": op, "id": t["id"], "rev": t["rev"], **args})

    def tearDown(self):
        self.assertEqual(self.git("rev-parse", "main"), self.base)
        self.assertEqual(
            self.git("worktree", "list", "--porcelain").count("worktree "), 1
        )
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.git("remote"), "")

    def test_real_review_fork_and_accept(self):
        run = replay(self.tid)
        v = self.view()
        self.assertEqual(v["task"]["stage"], "Review", v["events"][-1])
        commit = v["task"]["commit"]
        result = v["review"]
        self.assertEqual(
            self.git("rev-parse", project.review_ref(self.tid, run)), commit
        )
        self.assertEqual(self.git("rev-parse", commit + "^"), self.base)
        self.assertEqual(self.git("rev-parse", commit + "^{tree}"), result["tree"])
        self.assertEqual(self.git("diff", self.base, commit), result["diff"].strip())
        self.assertEqual(sum(s["pass"] for s in result["before"]), 2)
        self.assertTrue(all(s["pass"] for s in result["tests"]))
        host.init()
        self.assertEqual(self.view()["review"], result)
        for oid in ("", self.base):
            with self.assertRaises(ValueError):
                self.act("accept", oid=oid)
        self.assertEqual(self.act("accept", oid=commit)["stage"], "Done")
        child = self.act("fork", text="Check the fix")
        self.assertEqual(child["base"], commit)
        self.assertEqual(child["stage"], "Ready")
        fork = host.read(f"/api/task/{child['id']}")
        self.assertEqual(fork["files"], v["files"])
        self.assertIsNone(fork["review"])

    def test_failure_is_retained_and_can_be_revised(self):
        run = replay(self.tid, 150)
        v = self.view()
        self.assertEqual(v["task"]["stage"], "Blocked")
        self.assertFalse(v["review"]["passed"])
        self.assertIn("150 s", v["review"]["tests"][0]["detail"])
        self.assertFalse(self.git("for-each-ref", "refs/relay"))
        self.assertEqual(host.read("/api/settings")["skills"], [])
        self.act("revise", text="Try 1500 seconds instead")
        with board.write() as c:
            board.apply(c, board.task(c, self.tid), "start", confirm=True, edit=True)
            retry = board.last_start(c, self.tid)
        replies = [
            {"action": "read", "path": project.FILE},
            {
                "action": "replace",
                "path": project.FILE,
                "before": "150,",
                "after": "1500,",
            },
            {"action": "finish", "summary": "Corrected the duration."},
        ]
        with patch.object(host, "completion", side_effect=map(json.dumps, replies)):
            host.work(self.tid, retry)
        self.assertEqual(self.view()["task"]["stage"], "Review")
        with board.read() as c:
            self.assertEqual(board.receipt(c, run), v["review"])

    def test_stop_during_checks_cannot_publish(self):
        verify = project.verify

        def stop(*args):
            result = verify(*args)
            self.act("stop")
            return result

        with patch.object(project, "verify", side_effect=stop):
            replay(self.tid)
        self.assertFalse(self.git("for-each-ref", "refs/relay"))
        self.assertEqual(self.view()["task"]["stage"], "Blocked")
        self.assertIsNone(self.view()["review"])

    def test_commit_must_still_match_receipt(self):
        run = replay(self.tid)
        oid = self.view()["task"]["commit"]
        self.git("update-ref", project.review_ref(self.tid, run), self.base, oid)
        with self.assertRaises(ValueError):
            self.act("accept", oid=oid)
        with self.assertRaises(ValueError):
            self.act("fork", text="follow-up")
        self.assertEqual(self.view()["task"]["stage"], "Review")

    def test_bad_json_and_duplicate_values_fail(self):
        for text in (
            "not JSON",
            "[]",
            project.INITIAL.replace("25,", '1500, "focus_seconds":1500,'),
        ):
            result = project.verify(
                host.DB.parent, self.view()["task"], {project.FILE: text}
            )
            self.assertFalse(result["passed"])
