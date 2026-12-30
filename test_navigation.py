"""Multi-file actions and Git reviews against a disposable repository."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
import git_project
import host
import parcel

CHANGES = [
    {"path": "src/shipping.blood", "before": "> 5000", "after": ">= 5000"},
    {
        "path": "src/checkout.blood",
        "before": "    subtotal\n",
        "after": "    subtotal + shipping_cents(subtotal)\n",
    },
]


def replay(tid, edits, read="src/"):
    with host.transaction(True) as c:
        board.apply(c, host.task(c, tid), "start", confirm=True, edit=True)
        run = host.last_start(c, tid)
    steps = [
        {"action": "history"},
        {"action": "search", "query": "shipping_cents"},
        {"action": "read", "path": read},
        {"action": "patch", "edits": edits},
        {"action": "finish", "summary": "Updated the fee and checkout."},
    ]
    with patch.object(host, "completion", side_effect=map(json.dumps, steps)):
        host.work(tid, run)
    return host.read(f"/api/task/{tid}")


@unittest.skipUnless(os.environ.get("RELAY_BUILD_TOOLS"), "Sandbox manifest required")
class Navigation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        db = patch.object(host, "DB", self.root / "state.sqlite3")
        db.start()
        self.addCleanup(db.stop)
        host.init()
        self.t = host.change(
            {"op": "add", "project": "Parcel", "text": "Apply shipping correctly"}
        )
        self.repo = git_project.repository(self.root, "Parcel")
        self.tid = self.t["id"]

    def tearDown(self):
        self.assertEqual(
            git_project.git(self.repo, "rev-parse", "main").strip(), self.t["base"]
        )
        self.assertEqual(
            git_project.git(self.repo, "worktree", "list", "--porcelain").count(
                "worktree "
            ),
            1,
        )
        self.assertEqual(git_project.git(self.repo, "status", "--porcelain"), "")

    def test_cli_is_read_only(self):
        def cmd(op, *args):
            return host.inspect_task([op, str(self.tid), *args])

        self.assertIn("src/checkout.blood", cmd("files", "src"))
        self.assertNotIn("docs/", cmd("files", "src"))
        self.assertIn("docs/shipping.md (read only)", cmd("files"))
        self.assertIn("delivery policy", cmd("read", "docs/shipping.md").lower())
        self.assertIn("src/shipping.blood:4:", cmd("search", "5000"))
        self.assertIn("inclusive", cmd("history"))
        self.assertIn("src/checkout.blood", cmd("read", "src/"))
        with self.assertRaises(ValueError):
            cmd("read", "../anything")
        with self.assertRaises(ValueError):
            cmd("read", ".git/config")
        self.assertEqual(host.read("/api/board"), [self.t])
        self.assertEqual(len(host.read(f"/api/task/{self.tid}")["events"]), 1)

    def test_recover_a_stale_checkout_edit_on_the_last_available_attempt(self):
        tid = self.tid
        with host.transaction(True) as c:
            board.apply(c, host.task(c, tid), "assign", **host.adapters.LOCAL)
            board.apply(c, host.task(c, tid), "start", edit=True, repair=True)
            run = host.last_start(c, tid)

        def replies():
            yield {"action": "history"}
            yield {"action": "search", "query": "shipping_cents"}
            yield {"action": "read", "path": "src/"}
            yield {
                "action": "patch",
                "edits": [CHANGES[0], {**CHANGES[1], "before": "    amount"}],
            }
            inspections.append(host.read(f"/api/task/{tid}"))
            yield {"action": "patch", "edits": CHANGES}
            yield {"action": "finish", "summary": "Fix the fee and include it once."}

        inspections = []
        with patch.object(host, "completion", side_effect=map(json.dumps, replies())):
            host.work(tid, run)
        self.assertEqual(len(inspections), 1)
        before = inspections[0]
        self.assertEqual(before["task"]["turn"], 5)
        for path, source in parcel.SOURCES.items():
            self.assertEqual(before["files"][path], source)
        self.assertIn("src/checkout.blood", before["events"][-1]["text"])
        self.assertEqual(before["events"][-1]["kind"], "repair")
        view = host.read(f"/api/task/{tid}")
        self.assertEqual(view["task"]["stage"], "Review", view["events"][-1])
        self.assertEqual(view["task"]["turn"], 6)
        self.assertEqual(len(view["review"]["patches"]), 2)
        self.assertTrue(all(row["pass"] for row in view["review"]["tests"]))
        self.assertTrue(view["task"]["commit"])

    def test_atomic_validation(self):
        result = replay(self.tid, [CHANGES[0], {**CHANGES[1], "before": "invalid"}])
        self.assertEqual(result["task"]["stage"], "Blocked")
        for k, v in parcel.SOURCES.items():
            self.assertEqual(result["files"][k], v)
        self.assertFalse(git_project.git(self.repo, "for-each-ref", "refs/relay"))

    def test_unseen_second_file(self):
        v = replay(self.tid, CHANGES, read="src/shipping.blood")
        self.assertEqual(v["task"]["stage"], "Blocked")
        self.assertTrue(
            all(v["files"][p] == body for p, body in parcel.SOURCES.items())
        )

    def test_no_partial_commit_after_test_failure(self):
        v = replay(
            self.tid, [CHANGES[0], {**CHANGES[1], "after": "    subtotal + 1\n"}]
        )
        self.assertEqual(v["task"]["stage"], "Blocked")
        self.assertFalse(v["review"]["passed"])
        self.assertEqual(len(v["review"]["patches"]), 2)
        self.assertFalse(git_project.git(self.repo, "for-each-ref", "refs/relay"))

    def test_one_tree_two_files_and_scoped_history(self):
        sibling = host.change({"op": "add", "project": "Parcel", "text": "Other task"})
        v = replay(self.tid, CHANGES)
        t = v["task"]
        self.assertEqual(t["stage"], "Review", v["events"][-1])
        self.assertEqual(t["turn"], 5)
        before = v["review"]["before"][3]["sample"]
        after = v["review"]["tests"][3]["sample"]
        self.assertEqual(before["input"], "5000")
        self.assertEqual([x["actual"] for x in before["values"]], ["500", "5000"])
        self.assertEqual([x["actual"] for x in after["values"]], ["0", "5000"])
        self.assertEqual(v["review"]["tests"][-1]["sample"]["input"], str(2**64 - 1))
        self.assertEqual(len(v["review"]["patches"]), 2)
        self.assertEqual(sum(c["pass"] for c in v["review"]["before"]), 3)
        self.assertTrue(all(c["pass"] for c in v["review"]["tests"]))
        self.assertEqual(
            git_project.git(self.repo, "diff", t["base"], t["commit"]),
            v["review"]["diff"],
        )
        self.assertEqual(
            git_project.git(self.repo, "rev-parse", t["commit"] + "^").strip(),
            t["base"],
        )
        for name in parcel.SOURCES:
            self.assertEqual(
                git_project.git(self.repo, "show", t["commit"] + ":" + name),
                v["files"][name],
            )
        self.assertEqual(host.read(f"/api/commits/{self.tid}")[0]["oid"], t["commit"])
        self.assertEqual(len(host.read(f"/api/commits/{sibling['id']}")), 2)
        child = host.change(
            {"op": "fork", "id": self.tid, "rev": t["rev"], "text": "Verify"}
        )
        self.assertEqual(child["base"], t["commit"])
        self.assertEqual(host.read(f"/api/task/{child['id']}")["files"], v["files"])


if __name__ == "__main__":
    unittest.main()
