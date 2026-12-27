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
