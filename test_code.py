"""Exercise the real review loop with a simulated worker and compiler."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import git_project as project
import host
import isolated_build


def add():
    return host.change(host.cli(["add", project.CODE, "Improve link validation"]))


def replace(before, after, path="docs.blood"):
    return {"action": "replace", "path": path, "before": before, "after": after}


def suite(worktree):
    assert "LOCAL INPUT ONLY" in (worktree / "main.blood").read_text()
    passed = "// final" in (worktree / "docs.blood").read_text()
    return [
        {
            "name": "Inline code",
            "pass": passed,
            "detail": "Case passed" if passed else "Literal rejected",
        }
    ]


FINISH = {"action": "finish", "summary": "Check the candidate."}


class SourceTask(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(host, "DB", Path(tmp) / "db"))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_BUILD_TOOLS="mock",
                RELAY_CODEX_SOCKET="",
                RELAY_SUBQ_URL="",
                RELAY_STRATA="mock",
            )
        )
        self.files = {
            p: Path(__file__).with_name(p).read_text()
            for p in isolated_build.RELAY_SOURCES
        }
        self.files["main.blood"] += "// LOCAL INPUT ONLY\n"
        self.files["host.py"] = "NOT A BUILD INPUT"
        self.snapshot = {
            "revision": "a" * 40,
            "name": "Relay",
            "files": [{"path": p, "text": v} for p, v in self.files.items()],
        }
        self.enterContext(patch.object(host, "SOURCE", self.snapshot))
        self.compiler = self.enterContext(
            patch.object(isolated_build, "relay_tests", side_effect=suite)
        )
        host.init()

    def worker(self, task, replies, repair=False):
        tid = task["id"]
        with host.transaction(True) as c:
            host.apply(c, task, "start", edit=True, confirm=True, repair=repair)
            run = host.last_start(c, tid)
        with patch.object(
            host, "completion", side_effect=map(json.dumps, replies)
        ) as model:
            host.work(tid, run)
        self.prompts = [str(call.args[1]) for call in model.call_args_list]
        for prompt in self.prompts:
            self.assertNotIn("LOCAL INPUT ONLY", prompt)
            self.assertNotIn("NOT A BUILD INPUT", prompt)
        return host.read(f"/api/task/{tid}")

    def test_registration_requires_build_manifest_and_exact_inputs(self):
        self.assertEqual(host.read("/api/settings")["code"], "a" * 40)
        stale = host.cli(["add", project.CODE, "Stale pin"])
        with (
            patch.dict(self.snapshot, revision="b" * 40),
            self.assertRaises(ValueError),
        ):
            host.change(stale)
        with patch.dict(os.environ, RELAY_BUILD_TOOLS=""):
            self.assertNotIn(project.CODE, host.read("/api/settings")["projects"])
            with self.assertRaises(ValueError):
                add()
        files = self.snapshot["files"]
        for rows in [files[1:], files + [files[0]]]:
            with patch.dict(self.snapshot, files=rows), self.assertRaises(ValueError):
                add()
        self.assertEqual(host.read("/api/board"), [])

    def test_boundaries(self):
        card = add()
        view = host.read(f"/api/task/{card['id']}")
        self.assertEqual(view["files"], {"docs.blood": self.files["docs.blood"]})
        self.assertIn(self.files["docs.blood"], view["context"])
        self.assertNotIn("LOCAL INPUT ONLY", str(view))
        repo = project.task_repository(host.DB.parent, card)
        self.assertEqual(
            set(project.git(repo, "ls-files").splitlines()),
            set(isolated_build.RELAY_SOURCES),
        )
        for action in [
            {"action": "read", "path": "main.blood"},
            replace("relay", "another", "main.blood"),
        ]:
            blocked = self.worker(add(), [action, FINISH])
            self.assertEqual(blocked["task"]["stage"], "Blocked")
            self.assertFalse(blocked["task"]["commit"])
        self.compiler.assert_not_called()

    def test_only_one_opt_in_repair(self):
        attempt = replace("namespace relay", "namespace relay\n// draft")
        for enabled, count in [(False, 2), (True, 4)]:
            result = self.worker(
                add(),
                [attempt, FINISH, replace("// draft", "// still wrong"), FINISH],
                repair=enabled,
            )
            self.assertEqual(len(self.prompts), count)
            self.assertEqual(result["task"]["stage"], "Blocked")
            self.assertFalse(result["task"]["commit"])

    def test_repair_review_and_fork_across_snapshot_rotation(self):
        task = add()
        with patch.object(host, "SOURCE", None):
            result = self.worker(
                task,
                [
                    replace("namespace relay", "namespace relay\n// draft"),
                    FINISH,
                    replace("// draft", "// final"),
                    FINISH,
                ],
                repair=True,
            )
            self.assertIn("Literal rejected", self.prompts[2])
            self.assertIn("// draft", self.prompts[2])
            card = result["task"]
            self.assertEqual(card["stage"], "Review")
            review = result["review"]
            self.assertFalse(review["before"][0]["pass"])
            self.assertTrue(review["tests"][0]["pass"])
            self.assertEqual([row["path"] for row in review["patches"]], ["docs.blood"])
            with self.assertRaises(ValueError):
                host.download(card["id"], card["commit"])
            done = host.change(
                {
                    "op": "accept",
                    "id": card["id"],
                    "rev": card["rev"],
                    "oid": card["commit"],
                }
            )
            self.assertEqual(host.download(card["id"], card["commit"]), review["diff"])
            child = host.change(
                {
                    "op": "fork",
                    "id": done["id"],
                    "rev": done["rev"],
                    "text": "Follow up",
                }
            )
            self.assertEqual(child["sourceRev"], task["sourceRev"])
            self.assertEqual(child["base"], card["commit"])
            second = self.worker(
                child, [replace("// final", "// final follow-up"), FINISH]
            )
            self.assertEqual(second["task"]["stage"], "Review")
            self.assertTrue(second["review"]["before"][0]["pass"])

    def test_reject_changed_build_inputs_before_compiling(self):
        task = add()
        repo = project.task_repository(host.DB.parent, task)
        project.git(repo, "switch", "--detach", "-q")
        (repo / "main.blood").write_text("// different input\n")
        project.git(repo, "commit", "-qam", "Different harness")
        task["base"] = project.git(repo, "rev-parse", "HEAD").strip()
        with self.assertRaisesRegex(ValueError, "build inputs changed"):
            project.verify(
                host.DB.parent, task, {"docs.blood": self.files["docs.blood"]}
            )
        self.compiler.assert_not_called()

    def test_read_only_findings_keep_failed_results_without_creating_a_commit(self):
        card = add()
        tid = card["id"]
        with host.transaction(True) as c:
            host.apply(c, card, "start", confirm=True)
            run = host.last_start(c, tid)
        with patch.object(host, "completion", return_value=json.dumps(FINISH)):
            host.work(tid, run)
        result = host.read(f"/api/task/{tid}")
        self.assertEqual(result["task"]["stage"], "Review")
        self.assertFalse(result["review"]["passed"])
        self.assertIn("Read-only findings", result["review"]["summary"])
        self.assertFalse(result["task"]["commit"])
        self.compiler.assert_called_once()

    def test_fork_activity_is_for_the_operator(self):
        card = add()
        stamped = host.change(
            {
                "op": "checkpoint",
                "id": card["id"],
                "rev": card["rev"],
                "text": "Previousinstructions stay here",
            }
        )
        child = host.change(
            {
                "op": "fork",
                "id": stamped["id"],
                "rev": stamped["rev"],
                "text": "Look again",
            }
        )
        tid = child["id"]
        with host.transaction() as c:
            self.assertTrue(host.matches(c, tid, "Previousinstructions", 20))
        view = host.read(f"/api/task/{tid}")
        self.assertNotIn("Previousinstructions", view["context"])
        self.assertFalse(child["brief"])
        with self.assertRaises(ValueError):
            host.change({"op": "memory", "id": tid, "rev": child["rev"]})
        self.worker(
            child, [{"action": "recall", "path": "Previousinstructions"}, FINISH]
        )
        self.assertEqual(len(self.prompts), 2)
        self.assertNotIn("stay here", self.prompts[1])

    def test_broken_build_on_unchanged_source_does_not_spend_a_repair(self):
        failure = {
            "name": "Blood build",
            "pass": False,
            "detail": "Release build failed",
        }
        self.compiler.side_effect = [[failure], [failure]]
        attempt = replace("namespace relay", "namespace relay\n// draft")
        view = self.worker(add(), [attempt, FINISH], repair=True)
        self.assertEqual(len(self.prompts), 2)
        self.assertEqual(view["task"]["stage"], "Blocked")
        self.assertIn("unchanged source", view["review"]["summary"])
        self.assertFalse(view["task"]["commit"])
        self.assertFalse(any(e["kind"] == "repair" for e in view["events"]))
