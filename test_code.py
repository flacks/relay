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

    def test_retry_atomic_patch_against_original_text(self):
        source = "// α one two ββ four\n"
        for row in self.snapshot["files"]:
            if row["path"] == "docs.blood":
                row["text"] = source

        def batch(last):
            # Applying in request order would introduce a second "one".
            pairs = [("four", "one"), ("two", "2"), ("α", "final"), (last, "1")]
            return {
                "action": "patch",
                "edits": [
                    {"path": "docs.blood", "before": a, "after": b} for a, b in pairs
                ],
            }

        for stale, reason in [("zero", "not found"), ("β", "ambiguous")]:
            with self.subTest(stale=stale):
                view = self.worker(add(), [batch(stale), batch("one"), FINISH], True)
                self.assertEqual(view["task"]["stage"], "Review")
                self.assertEqual(len(self.prompts), 3)
                repairs = [e["text"] for e in view["events"] if e["kind"] == "repair"]
                self.assertEqual(len(repairs), 1)
                for hint in ("docs.blood", reason, "No changes"):
                    self.assertIn(hint, repairs[0])
                    self.assertIn(hint, self.prompts[1])
                self.assertIn(source.strip(), self.prompts[1])
                self.assertEqual(view["files"], {"docs.blood": "// final 1 2 ββ one\n"})
                self.assertTrue(view["review"]["passed"])
                self.assertTrue(view["task"]["commit"])

    def test_match_retry_spends_the_only_check_repair(self):
        stale = replace("missing target", "change")
        draft = replace("namespace relay", "namespace relay\n// draft")
        for enabled, calls in [(False, 1), (True, 3)]:
            view = self.worker(add(), [stale, draft, FINISH], repair=enabled)
            self.assertEqual(len(self.prompts), calls)
            self.assertEqual(view["task"]["stage"], "Blocked")
            self.assertFalse(view["task"]["commit"])
            if enabled:
                self.assertFalse(view["review"]["passed"])

    def test_skipping_a_rejected_patch_cannot_commit_an_earlier_edit(self):
        draft = replace("namespace relay", "namespace relay\n// final")
        view = self.worker(add(), [draft, replace("missing", "change"), FINISH], True)
        self.assertIn("// final", view["files"]["docs.blood"])
        self.assertEqual(view["task"]["stage"], "Blocked")
        self.assertFalse(view["task"]["commit"])
        self.compiler.assert_not_called()

    def test_mismatch_cannot_hide_an_out_of_scope_edit(self):
        edits = [
            {"path": path, "before": "missing", "after": "new"}
            for path in ("docs.blood", "main.blood")
        ]
        view = self.worker(add(), [{"action": "patch", "edits": edits}], repair=True)
        self.assertEqual(view["task"]["stage"], "Blocked")
        self.assertEqual(len(self.prompts), 1)
        self.assertFalse(any(e["kind"] == "repair" for e in view["events"]))
        self.assertEqual(view["files"], {"docs.blood": self.files["docs.blood"]})
        self.compiler.assert_not_called()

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

    def navigation(self):
        return host.change(
            host.cli(["add", project.CODE, "Improve search", "--scope", "navigation"])
        )

    def test_scope_registration_and_disclosure(self):
        cfg = host.read("/api/settings")
        self.assertEqual(
            [s["id"] for s in cfg["scopes"]], ["markdown", "navigation", "context"]
        )
        card = self.navigation()
        self.assertEqual(card["scope"], "navigation")
        info = host.read(f"/api/task/{card['id']}")
        offered = cfg["scopes"][1].copy()
        repo = offered.pop("repository")
        self.assertIn("main.blood", repo["files"])
        self.assertFalse(set(offered["files"]).intersection(repo["files"]))
        self.assertEqual(info["scope"], offered)
        self.assertEqual(set(info["files"]), {"navigation.blood", "tools.blood"})
        self.assertIn("Task search and reading", info["scope"]["label"])
        self.assertNotIn("docs.blood", info["context"])
        self.assertLessEqual(len(info["context"].encode()), 20000)
        for body in info["files"].values():
            self.assertIn(body, info["context"])
        self.assertNotIn("LOCAL INPUT ONLY", str(info))
        action = host.cli(["start", str(card["id"]), "0", "--confirm-cloud"])
        self.assertEqual(action.pop("expectedScope"), "navigation")
        with patch.object(host.threading, "Thread") as worker:
            for stale in [action, {**action, "expectedScope": "markdown"}]:
                with self.assertRaises(ValueError):
                    host.change(stale)
            worker.assert_not_called()
            started = host.change({**action, "expectedScope": "navigation"})
            worker.assert_called_once()
            self.assertEqual(started["scope"], "navigation")

    def test_expand_only_files_with_host_checks(self):
        args = ["add", project.CODE, "Cross-check ranges", "--repository"]
        for name in ["domain.blood", "source.blood"]:
            card = host.change(host.cli(args))
            view = self.worker(
                card,
                [
                    {"action": "read", "path": name + ":1"},
                    {
                        "action": "request_scope",
                        "paths": [name],
                        "summary": "Align the range examples.",
                    },
                ],
            )
            if name == "domain.blood":
                self.assertIsNone(view["scopeRequest"])
                self.assertIn("No isolated checks", view["events"][-1]["text"])
                continue
            suspended = view["task"]
            version = view["scopeRequest"]["version"]
            self.assertIn("request_scope", self.prompts[0])
            action = {
                "op": "approve-scope",
                "id": card["id"],
                "rev": suspended["rev"],
                "version": version,
            }
            with patch.object(host, "SOURCE", None):
                ready = host.change(action)
            self.assertEqual(ready["base"], card["base"])
            self.assertEqual(
                ready["scope"], project.expansion_key(["docs.blood", name])
            )
            with self.assertRaises(ValueError):
                host.change({**host.cli(args), "scope": ready["scope"]})
            updated = host.read(f"/api/task/{card['id']}")
            self.assertEqual(set(updated["files"]), {"docs.blood", name})
            self.assertNotIn(name, updated["scope"]["repository"]["files"])
            self.assertIn("isolation", updated["context"])
            self.assertIn("Approved as additional", updated["context"])
            self.assertIsNone(updated["scopeRequest"])
        self.compiler.assert_not_called()

    def test_repository_is_a_separate_snapshot_and_survives_rotation(self):
        args = ["add", project.CODE, "Trace the checker", "--repository"]
        card = host.change(host.cli(args))
        tid = card["id"]
        with patch.object(host, "SOURCE", None):
            self.assertIn("main.blood", host.inspect_task(["files", str(tid)]))
            result = self.worker(
                card, [{"action": "read", "path": "domain.blood:4"}, FINISH]
            )
        self.assertNotIn("domain.blood:4:", self.prompts[0])
        self.assertIn("domain.blood:4:", self.prompts[1])
        self.assertNotIn("main.blood", result["files"])
        self.assertEqual(set(result["files"]), {"docs.blood"})
        with self.assertRaises(ValueError):
            host.cli(["start", str(tid), "0", "--confirm-cloud"])
        with host.transaction(True) as c:
            c.execute("UPDATE repository_snapshots SET files='{}'")
        with self.assertRaises(ValueError):
            host.inspect_task(["files", str(tid)])

    def test_invalid_scope_is_never_a_fallback_or_a_scope_change(self):
        for invalid in ["", None, ["tools.blood"], "all", "tools.blood"]:
            with self.assertRaises(ValueError):
                host.change(
                    {
                        "op": "add",
                        "project": project.CODE,
                        "sourceRev": "a" * 40,
                        "text": "Wrong scope",
                        "scope": invalid,
                    }
                )
        with self.assertRaises(ValueError):
            host.change(
                {
                    "op": "add",
                    "project": project.PROJECT,
                    "text": "Wrong project",
                    "scope": "navigation",
                }
            )
        card = add()
        for op in ["fork", "assign", "start"]:
            with self.assertRaises(ValueError):
                host.change(
                    {
                        "op": op,
                        "id": card["id"],
                        "rev": 0,
                        "scope": "navigation",
                        "text": "Switch scope",
                    }
                )
        self.assertEqual(host.read("/api/board"), [card])

    def test_old_tasks_retain_the_markdown_policy(self):
        old = add()
        del old["scope"]
        with host.transaction(True) as c:
            c.execute(
                "UPDATE tasks SET data=? WHERE id=?", (json.dumps(old), old["id"])
            )
        with patch.object(host, "SOURCE", None):
            self.assertEqual(
                host.read(f"/api/task/{old['id']}")["scope"]["id"], "markdown"
            )
            child = host.change(
                {"op": "fork", "id": old["id"], "rev": 0, "text": "Follow up"}
            )
            self.assertEqual(child["scope"], "markdown")
            self.assertEqual(
                set(host.read(f"/api/task/{child['id']}")["files"]), {"docs.blood"}
            )

    def test_scoped_patch_checks_export_and_follow_up(self):
        card = self.navigation()
        names = ["navigation.blood", "tools.blood"]

        def check_pair(wt):
            ok = all("// both changed" in (wt / name).read_text() for name in names)
            return [
                {"name": "File pair", "pass": ok, "detail": "Both changes required"}
            ]

        edits = [
            {
                "path": name,
                "before": "namespace relay",
                "after": "namespace relay\n// both changed",
            }
            for name in names
        ]
        with (
            patch.object(
                isolated_build, "navigation_tests", side_effect=check_pair
            ) as check,
            patch.object(host, "SOURCE", None),
        ):
            blocked = self.worker(
                self.navigation_from_copy(card),
                [
                    {
                        "action": "patch",
                        "edits": [edits[0], {**edits[1], "path": "docs.blood"}],
                    },
                    FINISH,
                ],
            )
            self.assertEqual(blocked["task"]["stage"], "Blocked")
            self.assertEqual(blocked["files"], {n: self.files[n] for n in names})
            check.assert_not_called()
            result = self.worker(card, [{"action": "patch", "edits": edits}, FINISH])
            self.compiler.assert_not_called()
            self.assertEqual(check.call_count, 2)
            self.assertEqual(result["task"]["stage"], "Review")
            self.assertEqual([p["path"] for p in result["review"]["patches"]], names)
            self.assertFalse(result["review"]["before"][0]["pass"])
            self.assertTrue(result["review"]["tests"][0]["pass"])
            t = result["task"]
            self.assertEqual(t["scope"], "navigation")
            info = host.read(f"/api/commits/{t['id']}")
            self.assertTrue(all(set(row["paths"]) == set(names) for row in info))
            with self.assertRaises(ValueError):
                host.download(t["id"], t["commit"])
            done = host.change(
                {"op": "accept", "id": t["id"], "rev": t["rev"], "oid": t["commit"]}
            )
            payload = host.download(done["id"], done["commit"])
            self.assertEqual(payload, result["review"]["diff"])
            self.assertEqual(payload.count("diff --git "), 2)
            child = self.navigation_from_copy(done)
            self.assertEqual(child["base"], t["commit"])
            self.assertEqual(child["scope"], "navigation")
            follow = self.worker(
                child, [replace("both changed", "both changed again", names[1]), FINISH]
            )
            self.assertEqual(follow["task"]["stage"], "Review")
            self.assertTrue(follow["review"]["before"][0]["pass"])
            self.assertEqual(
                [p["path"] for p in follow["review"]["patches"]], [names[1]]
            )

    def navigation_from_copy(self, parent):
        return host.change(
            {
                "op": "fork",
                "id": parent["id"],
                "rev": parent["rev"],
                "text": "Follow up",
            }
        )

    def test_each_scope_must_fit_the_combined_input_budget(self):
        for row in self.snapshot["files"]:
            if row["path"] in ["tools.blood", "navigation.blood"]:
                row["text"] = "🌐" * 1700
        self.assertEqual(
            [s["id"] for s in host.read("/api/settings")["scopes"]],
            ["markdown", "context"],
        )
        with self.assertRaises(ValueError):
            self.navigation()
        self.assertEqual(add()["scope"], "markdown")
