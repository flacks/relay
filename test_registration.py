"""Operator registration through the worker, review, and pinned follow-up."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import git_project
import host
import subq_checks

NAME = "Demo Gateway"
KEY = "subq-routing"
PATH = "policy/routing.blood"
FIXED = "policy/package.blood"
PIN = "a" * 40


def fixture(project=NAME, revision=PIN):
    return {
        "project": project,
        "revision": revision,
        "profile": KEY,
        "files": {PATH: "namespace policy\n// original\n", FIXED: "LOCAL BUILD ONLY\n"},
    }


def inspect(card):
    return host.read(f"/api/task/{card['id']}")


class Registration(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.dir = folder / "projects"
        self.dir.mkdir()
        (self.dir / "relay-project-test").write_text(json.dumps(fixture()))
        (self.dir / "unrelated").write_text("not a bundle")
        self.enterContext(patch.object(host, "DB", folder / "db"))
        self.enterContext(patch.object(host, "SOURCE", None))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_BUILD_TOOLS="mock",
                RELAY_CODEX_SOCKET="",
                RELAY_SUBQ_URL="",
                RELAY_STRATA="mock",
            )
        )
        self.enterContext(
            patch.object(host, "PROJECT_BUNDLES", host.load_projects(self.dir))
        )
        host.init()
        self.action = host.cli(["add", NAME, "Review flags"])
        self.plan = {
            "op": "plan",
            "project": NAME,
            "title": "First milestone",
            "brief": "Keep red apples.",
            "rev": 0,
        }

    def test_catalog_and_fixed_scope(self):
        settings = host.read("/api/settings")
        self.assertIn(NAME, settings["projects"])
        self.assertIsNone(settings["source"])
        self.assertNotIn("LOCAL BUILD ONLY", str(settings))
        self.assertNotIn("// original", str(settings))
        self.assertEqual(settings["registered"][0]["revision"], PIN)
        self.assertEqual(self.action["scope"], KEY)
        self.assertEqual(self.action["sourceRev"], PIN)
        with self.assertRaises(ValueError):
            host.read("/api/source")
        for changed in [
            {"scope": "navigation"},
            {"sourceRev": "f" * 40},
            {"scope": ""},
            {"project": "Relay code"},
        ]:
            with self.assertRaises(ValueError):
                host.change({**self.action, **changed})
        card = host.change(self.action)
        view = inspect(card)
        self.assertEqual(view["scope"]["id"], KEY)
        self.assertEqual(view["files"], {PATH: fixture()["files"][PATH]})
        self.assertIn(fixture()["files"][PATH], view["context"])
        self.assertNotIn("LOCAL BUILD ONLY", str(view))
        self.assertFalse(
            git_project.git(git_project.task_repository(host.DB.parent, card), "remote")
        )
        for key in [None, "markdown"]:
            with self.assertRaises(ValueError):
                host.change(
                    {"op": "start", "id": card["id"], "rev": 0, "expectedScope": key}
                )
        with patch.object(host, "PROJECT_BUNDLES", {}):
            with self.assertRaises(ValueError):
                host.change(
                    host.cli(["start", str(card["id"]), "0", "--confirm-cloud"])
                )
            self.assertEqual(inspect(card)["scope"], view["scope"])

    def test_explicit_registration_and_distinct_names(self):
        extra = self.dir / "relay-project-second"
        for invalid in [
            NAME.lower(),
            "Relay",
            "RELAY DOCS",
            "Sundial",
            "Folio",
            "Parcel",
        ]:
            extra.write_text(json.dumps(fixture(invalid)))
            with self.assertRaises(ValueError):
                host.load_projects(self.dir)
        extra.write_text(json.dumps(fixture("Other Gateway")))
        with patch.object(host, "PROJECT_BUNDLES", host.load_projects(self.dir)):
            left = host.change(self.action)
            right = host.change({**self.action, "project": "Other Gateway"})
            self.assertNotEqual(
                git_project.task_repository(host.DB.parent, left),
                git_project.task_repository(host.DB.parent, right),
            )
        with patch.dict(os.environ, RELAY_BUILD_TOOLS=""):
            self.assertNotIn(NAME, host.read("/api/settings")["projects"])
            with self.assertRaises(ValueError):
                host.change(self.action)

    def test_plan_opt_in_snapshots_and_stale_rejection(self):
        plan = host.change(self.plan)
        first = host.change(self.action)
        stale = host.cli(["add", NAME, "Stale", "--plan", str(plan["rev"])])
        linked = host.change(stale)
        host.change({**self.plan, "brief": "Keep blue berries.", "rev": plan["rev"]})
        with self.assertRaises(ValueError):
            host.change(stale)
        with self.assertRaises(ValueError):
            host.change({**self.action, "planRev": True})
        with self.assertRaises(ValueError):
            host.change({**self.plan, "project": "Sundial"})
        self.assertEqual(len(host.read("/api/board")), 2)
        self.assertIsNone(inspect(first)["plan"])
        self.assertNotIn("apples", inspect(first)["context"])
        self.assertIn("First milestone", inspect(linked)["context"])
        self.assertIn("Keep red apples.", inspect(linked)["context"])
        self.assertNotIn("berries", inspect(linked)["context"])
        self.assertEqual(inspect(linked)["plan"]["rev"], 1)
        self.assertEqual(host.read("/api/settings")["plans"][0]["current"]["total"], 1)
        child = host.change(
            {"op": "fork", "id": linked["id"], "rev": 0, "text": "A new direction"}
        )
        self.assertIsNone(inspect(child)["plan"])
        self.assertNotIn("apples", inspect(child)["context"])

    def test_review_after_pin_change_and_milestone_progress(self):
        host.change(self.plan)
        card = host.change({**self.action, "planRev": 1})
        tid = card["id"]
        replies = [
            {
                "action": "replace",
                "path": PATH,
                "before": "original",
                "after": "updated",
            },
            {"action": "finish", "summary": "Ready for review"},
        ]

        def suite(wt):
            self.assertEqual((wt / FIXED).read_text(), "LOCAL BUILD ONLY\n")
            return [
                {
                    "name": "Flags",
                    "pass": "updated" in (wt / PATH).read_text(),
                    "detail": "Fixture",
                }
            ]

        rotated = fixture(revision="b" * 40)
        rotated["files"][PATH] += "// LATER PIN\n"
        with patch.object(host, "PROJECT_BUNDLES", {NAME: rotated}):
            with patch.object(host.threading, "Thread"):
                host.change(
                    {
                        **host.cli(["start", str(tid), "0", "--confirm-cloud"]),
                        "edit": True,
                        "repair": True,
                    }
                )
            with host.transaction() as c:
                run = host.last_start(c, tid)
            with (
                patch.object(
                    host, "completion", side_effect=map(json.dumps, replies)
                ) as model,
                patch.object(subq_checks, "tests", side_effect=suite),
            ):
                host.work(tid, run)
            self.assertIn("Keep red apples.", str(model.call_args_list))
            self.assertNotIn("LOCAL BUILD ONLY", str(model.call_args_list))
            self.assertNotIn("LATER PIN", str(model.call_args_list))
            result = inspect(card)
            t = result["task"]
            self.assertEqual(t["stage"], "Review")
            self.assertEqual(
                host.read("/api/settings")["plans"][0]["current"]["done"], 0
            )
            with self.assertRaises(ValueError):
                host.download(tid, t["commit"])
            done = host.change(
                {"op": "accept", "id": tid, "rev": t["rev"], "oid": t["commit"]}
            )
            self.assertEqual(
                host.download(tid, done["commit"]), result["review"]["diff"]
            )
            self.assertEqual(
                host.read("/api/settings")["plans"][0]["current"]["done"], 1
            )
            child = host.change(
                {"op": "fork", "id": tid, "rev": done["rev"], "text": "Next"}
            )
            self.assertEqual(child["base"], t["commit"])
            self.assertEqual(child["sourceRev"], PIN)
            self.assertIn("updated", inspect(child)["files"][PATH])
            self.assertNotIn("apples", inspect(child)["context"])
            self.assertEqual(child["scope"], KEY)


class SelectedFiles(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "state.db"))
        self.enterContext(patch.object(host, "SOURCE", None))
        self.enterContext(
            patch.dict(os.environ, RELAY_BUILD_TOOLS="", RELAY_CODEX_SOCKET="")
        )
        self.project = "Sample"
        self.files = {
            "docs/guide.md": "Section\n=======\n",
            "web/ui.json": '{"x":1}\n',
            "web/Cargo.toml": "x=1\n",
        }
        self.bundle = {
            "project": self.project,
            "profile": "files",
            "revision": PIN,
            "files": self.files,
        }
        (root / "relay-project-sample").write_text(json.dumps(self.bundle))
        self.enterContext(
            patch.object(host, "PROJECT_BUNDLES", host.load_projects(root))
        )
        host.init()
        self.add = host.cli(["add", self.project, "Review selected files"])
        self.key = self.add["scope"]

    def execute(self, t, edits=()):
        tid = t["id"]
        with patch.object(host.threading, "Thread"):
            host.change(
                {
                    **host.cli(["start", str(tid), str(t["rev"]), "--confirm-cloud"]),
                    "edit": bool(edits),
                }
            )
        with host.transaction() as c:
            run = host.last_start(c, tid)
        replies = ([{"action": "patch", "edits": edits}] if edits else []) + [
            {"action": "finish", "summary": "Fixture report"}
        ]
        with patch.object(host, "completion", side_effect=map(json.dumps, replies)):
            host.work(tid, run)
        return inspect(t)

    def repository(self):
        host.PROJECT_BUNDLES[self.project]["references"] = {
            "src/grid.ts": "unrequested prefix\n"
            + "/* 桜 */\n" * 1500
            + "function gridSize() {\n  return 24\n}\n",
            "src/unused.ts": "unrequested sibling\n",
        }
        cfg = host.read("/api/settings")
        self.assertNotIn("gridSize", str(cfg))
        return cfg["registered"][0]["scopes"][0]["repository"]

    def test_repository_requires_explicit_stable_consent(self):
        meta = self.repository()
        add = {**self.add, "repository": meta["version"]}
        plain = host.change(self.add)
        with self.assertRaises(ValueError):
            host.inspect_task(["read", str(plain["id"]), "src/grid.ts"])
        card = host.change(add)
        tid = str(card["id"])
        self.assertEqual(inspect(card)["scope"]["repository"], meta)
        self.assertNotIn("gridSize", str(inspect(card)))
        start = host.cli(["start", tid, "0", "--confirm-cloud", "--repository"])
        self.assertEqual(start.pop("expectedRepository"), meta["version"])
        with patch.object(host.threading, "Thread") as thread:
            for fields in [{}, {"expectedRepository": "stale"}]:
                with self.assertRaises(ValueError):
                    host.change({**start, **fields})
            thread.assert_not_called()
        host.PROJECT_BUNDLES[self.project]["references"]["src/grid.ts"] = "rotated"
        with self.assertRaises(ValueError):
            host.change(add)
        child = host.change({"op": "fork", "id": card["id"], "rev": 0, "text": "Next"})
        self.assertEqual(inspect(child)["scope"]["repository"], meta)
        cid = str(child["id"])
        self.assertIn("src/grid.ts", host.inspect_task(["files", cid]))
        self.assertIn(
            "src/grid.ts:1502", host.inspect_task(["search", cid, "gridSize"])
        )
        self.assertIn("return 24", host.inspect_task(["read", cid, "src/grid.ts:1503"]))

    def test_worker_reads_only_requested_excerpts_and_cannot_patch_them(self):
        self.repository()
        for forbidden in [False, True]:
            card = host.change(
                host.cli(["add", self.project, "Update", "--repository"])
            )
            tid = card["id"]
            start = host.cli(
                ["start", str(tid), "0", "--confirm-cloud", "--repository"]
            )
            with patch.object(host.threading, "Thread"):
                host.change({**start, "edit": True})
            with host.transaction() as c:
                run = host.last_start(c, tid)
            edits = [{"path": "web/ui.json", "before": "1", "after": "24"}]
            if forbidden:
                edits.append({"path": "src/grid.ts", "before": "24", "after": "32"})
            replies = [
                {"action": "list", "path": "src/"},
                {"action": "search", "query": "gridSize"},
                {"action": "read", "path": "src/grid.ts:1503"},
                {"action": "patch", "edits": edits},
                {"action": "finish", "summary": "Checked the grid size."},
            ]
            with patch.object(
                host, "completion", side_effect=map(json.dumps, replies)
            ) as model:
                host.work(tid, run)
            prompts = [call.args[1]["input"] for call in model.call_args_list]
            for prompt in prompts:
                self.assertLessEqual(len(prompt.encode()), 20_000)
                self.assertNotIn("unrequested", prompt)
            self.assertNotIn("gridSize", prompts[0])
            self.assertIn("src/grid.ts", prompts[1])
            self.assertIn("src/grid.ts:1502", prompts[2])
            self.assertIn("return 24", prompts[3])
            result = inspect(card)
            if forbidden:
                self.assertEqual(result["task"]["stage"], "Blocked")
                self.assertEqual(result["files"], self.files)
                self.assertFalse(result["task"]["commit"])
            else:
                self.assertEqual(result["task"]["stage"], "Review")
                self.assertEqual(result["files"]["web/ui.json"], '{"x":24}\n')
                self.assertNotIn("src/grid.ts", result["review"]["diff"])

    def test_static_review_edit_and_follow_up(self):
        config = host.read("/api/settings")
        self.assertEqual(
            [item["project"] for item in config["registered"]], [self.project]
        )
        scope = config["registered"][0]["scopes"][0]
        self.assertRegex(scope["id"], "^files-[0-9a-f]{16}$")
        self.assertEqual(scope["id"], self.key)
        self.assertEqual(list(scope["files"]), sorted(self.files))
        self.assertNotIn("Section", str(config))
        host.change(
            {
                "op": "plan",
                "rev": 0,
                "project": self.project,
                "title": "Test",
                "brief": "Inspect both data files.",
            }
        )
        card = host.change({**self.add, "planRev": 1})
        view = inspect(card)
        self.assertEqual(view["files"], self.files)
        self.assertIn("no build or code execution", view["context"])
        self.assertEqual(view["scope"], scope)
        self.assertIn(
            "docs/guide.md", host.read(f"/api/commits/{card['id']}")[0]["paths"]
        )
        view = self.execute(
            card,
            [
                {"path": "web/ui.json", "before": "1", "after": "2"},
                {
                    "path": "docs/guide.md",
                    "before": "Section",
                    "after": "Updated section",
                },
            ],
        )
        t = view["task"]
        self.assertEqual(t["stage"], "Review")
        self.assertTrue(view["review"]["passed"])
        self.assertIn("no build", view["review"]["summary"])
        self.assertEqual(host.milestone(self.project)["tasks"][0]["passed"], 3)
        done = host.change(
            {"op": "accept", "id": t["id"], "rev": t["rev"], "oid": t["commit"]}
        )
        self.assertEqual(host.download(t["id"], t["commit"]), view["review"]["diff"])
        summary = host.milestone(self.project)
        self.assertEqual(summary["done"], 1)
        self.assertEqual(summary["tasks"][0]["files"], ["docs/guide.md", "web/ui.json"])
        child = host.change(
            {"op": "fork", "id": done["id"], "rev": done["rev"], "text": "Recheck"}
        )
        self.assertEqual(child["base"], t["commit"])
        follow = self.execute(child)
        self.assertEqual(follow["task"]["stage"], "Review")
        self.assertEqual(follow["files"]["web/ui.json"], '{"x":2}\n')
        self.assertNotIn("Inspect both data files.", follow["context"])
        self.assertEqual(summary, host.milestone(self.project, summary["id"]))

    def test_changing_selected_paths_at_same_pin_keeps_history_but_requires_new_consent(
        self,
    ):
        old = host.change(self.add)
        replacement = {"docs/new.md": "Replacement\n"}
        host.PROJECT_BUNDLES[self.project]["files"] = replacement
        with self.assertRaises(ValueError):
            host.change(self.add)
        with self.assertRaises(ValueError):
            host.change(host.cli(["start", str(old["id"]), "0", "--confirm-cloud"]))
        self.assertEqual(inspect(old)["files"], self.files)
        self.assertNotIn("Replacement", inspect(old)["context"])
        new = host.change(host.cli(["add", self.project, "Fresh"]))
        self.assertNotEqual(new["scope"], self.key)
        self.assertEqual(inspect(new)["files"], replacement)
        self.assertEqual(inspect(old)["scope"]["files"], tuple(sorted(self.files)))
        with self.assertRaises(ValueError):
            git_project.verify(host.DB.parent, new, self.files)
        with self.assertRaises(ValueError):
            host.change(
                {
                    **host.cli(["start", str(new["id"]), "0", "--confirm-cloud"]),
                    "expectedScope": self.key,
                }
            )

    def test_static_findings_and_invalid_edit(self):
        self.files.update(
            {
                "web/ui.json": "NaN\n",
                "web/Cargo.toml": "[bad\n",
                "docs/guide.md": "<<<<<<< incoming\n",
            }
        )
        host.PROJECT_BUNDLES[self.project]["files"] = self.files
        result = self.execute(host.change(self.add))
        self.assertEqual(result["task"]["stage"], "Review")
        self.assertFalse(any(t["pass"] for t in result["review"]["tests"]))
        self.assertFalse(result["review"]["commit"])
        edit = self.execute(
            host.change(self.add),
            [{"path": "web/ui.json", "before": "NaN", "after": "{"}],
        )
        self.assertEqual(edit["task"]["stage"], "Blocked")
        self.assertFalse(edit["task"]["commit"])

    def test_static_profile_byte_limit_includes_paths(self):
        limit = 13_000 - sum(map(len, self.files))
        files = dict.fromkeys(self.files, "")
        files["docs/guide.md"] = "x" * limit
        self.assertTrue(host.valid_edit(self.project, files, self.key))
        files["docs/guide.md"] += "x"
        self.assertFalse(host.valid_edit(self.project, files, self.key))
