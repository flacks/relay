"""Learning through real disposable reviews with no live provider or memory access."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import host
from test_retrieval import PROJECT, action, view

RULE = "Use a fixed clock."
VARIANT = "use  a fixed clock"
OTHER = "Check time zones."


def skills():
    return host.read("/api/settings")["skills"]


class Learning(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "board.db"))
        self.enterContext(patch.object(host, "SOURCE", None))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_CODEX_SOCKET="",
                RELAY_SUBQ_URL="",
                RELAY_STRATA="mock",
            )
        )
        projects = {
            name: {
                "project": name,
                "profile": "files",
                "revision": "a" * 40,
                "files": {"guide.md": "Original\n"},
            }
            for name in (PROJECT, "Other")
        }
        self.enterContext(patch.object(host, "PROJECT_BUNDLES", projects))
        for adapter in ("memory_preview", "memory_search"):
            mock = self.enterContext(
                patch.object(host, adapter, side_effect=AssertionError)
            )
            self.addCleanup(mock.assert_not_called)
        host.init()

    def new(self, title, project=PROJECT, **kw):
        return host.change({**host.cli(["add", project, title]), **kw})

    def finish(self, card, rule=RULE):
        tid = card["id"]
        with patch.object(host.threading, "Thread"):
            host.change(
                host.cli(["start", str(tid), str(card["rev"]), "--confirm-cloud"])
            )
        with host.transaction() as c:
            run = host.last_start(c, tid)
        reply = {"action": "finish", "summary": "Private report", "lesson": rule}
        with patch.object(host, "completion", return_value=json.dumps(reply)):
            host.work(tid, run)
        result = view(card)["task"]
        self.assertEqual(result["stage"], "Review")
        return result

    def test_recurrence_uses_distinct_accepted_reviews_and_project(self):
        plan = host.change(
            {
                "op": "plan",
                "project": PROJECT,
                "rev": 0,
                "title": "Launch",
                "brief": "Private brief",
            }
        )
        first = self.finish(self.new("Midnight", planRev=plan["rev"]))
        (pending,) = skills()
        self.assertEqual(pending["state"], "Suggested")
        self.assertEqual(pending["accepted"], 0)
        self.assertEqual(pending["evidence"], [])
        action(first, "accept")
        second = self.finish(self.new("Morning"), VARIANT)
        (once,) = skills()
        self.assertEqual(once["accepted"], 1)
        self.assertFalse(once["recurring"])
        proposal = next(e for e in view(second)["events"] if e["kind"] == "suggestion")
        self.assertEqual(proposal["skill"], once["id"])
        action(second, "accept")
        action(self.finish(self.new("Unrelated"), OTHER), "accept")
        action(self.finish(self.new("Similar", "Other")), "accept")
        host.init()
        repeated, *singles = skills()
        self.assertEqual(repeated["id"], pending["id"])
        self.assertEqual(repeated["state"], "Suggested")
        self.assertEqual(repeated["accepted"], 2)
        self.assertTrue(repeated["recurring"])
        self.assertCountEqual([s["project"] for s in singles], [PROJECT, "Other"])
        self.assertTrue(all(s["accepted"] == 1 and not s["recurring"] for s in singles))
        self.assertEqual(
            repeated["evidence"],
            [
                {
                    "task": t["id"],
                    "title": t["title"],
                    "rule": rule,
                    "revision": t["sourceRev"],
                    "milestone": milestone,
                    "checks": 1,
                    "passed": 1,
                }
                for t, rule, milestone in [
                    (second, VARIANT, ""),
                    (first, RULE, "Launch"),
                ]
            ],
        )
        self.assertNotIn(RULE, view(self.new("Fresh"))["context"])
        self.assertNotIn("Private", str(skills()))

    def test_revised_forked_and_failed_runs_do_not_add_evidence(self):
        parent = action(self.finish(self.new("Original")), "accept")
        inherited = action(parent, "fork", text="Review without a new lesson")
        action(self.finish(inherited, ""), "accept")
        child = action(parent, "fork", text="Inspect another case")
        revised = action(self.finish(child), "revise", text="Different direction")
        action(self.finish(revised, OTHER), "accept")
        host.PROJECT_BUNDLES[PROJECT].update(revision="b" * 40, files={"bad.json": "{"})
        failed = self.finish(self.new("Invalid syntax"))
        self.assertFalse(view(failed)["review"]["passed"])
        action(failed, "accept")
        sources = {s["text"]: [e["task"] for e in s["evidence"]] for s in skills()}
        self.assertEqual(sources, {RULE: [parent["id"]], OTHER: [child["id"]]})

    def test_explicit_activation_edit_and_persistent_dismissal(self):
        action(self.finish(self.new("Original")), "accept")
        (suggested,) = skills()
        action(suggested, "skill", action="enable")
        with self.assertRaises(ValueError):
            action(suggested, "skill", action="dismiss")
        target = self.new("Inspect")
        self.assertIn(RULE, view(target)["context"])
        self.assertNotIn(RULE, view(self.new("Separate", "Other"))["context"])
        (enabled,) = skills()
        action(enabled, "skill", action="save", text=OTHER)
        (edited,) = skills()
        self.assertEqual(edited["state"], "Suggested")
        self.assertNotIn(OTHER, view(target)["context"])
        action(edited, "skill", action="dismiss")
        host.init()
        action(self.finish(target, OTHER), "accept")
        host.init()
        self.assertEqual(skills(), [])

    def test_recent_evidence_has_an_independent_total(self):
        cards = [self.new(f"Run {i}") for i in range(7)]
        for card in reversed(cards):
            action(self.finish(card), "accept")
        (skill,) = skills()
        self.assertEqual(skill["accepted"], 7)
        self.assertEqual(
            [e["task"] for e in skill["evidence"]], [t["id"] for t in cards[:6]]
        )

    def test_enabled_count_and_utf8_budget_are_per_project(self):
        target = self.new("Workshop rules")
        separate = self.new("Other rules", "Other")

        def enable(card, text):
            action(card, "learn", text=text)
            suggestion = next(
                s
                for s in skills()
                if s["project"] == card["project"] and s["text"] == text
            )
            action(suggestion, "skill", action="enable")

        with self.assertRaises(ValueError):
            enable(target, "é" * 181)
        for rule in (RULE, OTHER, "é" * 180):
            enable(target, rule)
        self.assertIn("é" * 180, view(target)["context"])
        with self.assertRaises(ValueError):
            enable(target, "Use UTC.")
        enable(separate, "Use UTC.")
        self.assertIn("Use UTC.", view(separate)["context"])

    def test_upgrade_and_cli_preserve_existing_state(self):
        verified = action(self.finish(self.new("Previous release")), "accept")
        pending = self.finish(
            action(verified, "fork", text="Pending review"), "Preserve local dates."
        )
        manual = self.new("Another task")
        action(manual, "learn", text=OTHER)
        with host.transaction(True) as c:
            # Simulate the pre-index board. A manual rule has no review evidence.
            c.execute("DROP TABLE lesson_sources")
            c.execute("DROP TABLE lesson_keys")
            c.execute("UPDATE events SET at=1")
            before = list(c.execute("SELECT * FROM lessons ORDER BY id"))
        host.init()
        host.init()
        with host.transaction() as c:
            self.assertEqual(
                before, list(c.execute("SELECT * FROM lessons ORDER BY id"))
            )
            self.assertEqual(host.learning.skills(c, "Other"), [])
            once, child, old = host.learning.skills(c, PROJECT)
        self.assertEqual(once["accepted"], 0)
        self.assertEqual(old["evidence"][0]["task"], verified["id"])
        self.assertEqual(child["accepted"], 0)
        action(pending, "accept")
        self.assertEqual(
            next(s for s in skills() if s["id"] == child["id"])["accepted"], 1
        )
        action(self.finish(self.new("New release"), VARIANT), "accept")
        repeated = skills()[0]
        self.assertTrue(repeated["recurring"])
        self.assertEqual(repeated["id"], old["id"])
        args = ["skill", str(old["id"]), str(repeated["rev"])]
        with self.assertRaises(ValueError):
            host.cli([*args, "save"])
        saved = host.change(host.cli([*args, "save", "Check the clock."]))
        with self.assertRaises(ValueError):
            host.change(host.cli([*args, "enable"]))
        args[2] = str(saved["rev"])
        self.assertEqual(host.change(host.cli([*args, "enable"]))["state"], "Enabled")

    def test_edits_cannot_reuse_support_for_a_different_rule(self):
        for title in ["Night", "Day"]:
            action(self.finish(self.new(title)), "accept")
        (skill,) = skills()
        self.assertTrue(skill["recurring"])
        action(skill, "skill", action="save", text="Never use a fixed clock.")
        action(self.finish(self.new("Same as before")), "accept")
        (edited,) = skills()
        self.assertEqual(edited["accepted"], 0)
        self.assertEqual(edited["evidence"], [])
        action(edited, "skill", action="save", text=VARIANT)
        self.assertEqual(skills()[0]["accepted"], 2)

    def library_fixture(self):
        library = host.library.Library(
            {
                "revision": "a" * 40,
                "files": [
                    {"path": "testing/clock/SKILL.md", "text": "# Clock\n"},
                    {
                        "path": "testing/other/SKILL.md",
                        "text": "# Calendar\n- use fixed clock!\n",
                    },
                ],
            }
        )

        def editor(action, data):
            if action == "head":
                return {"revision": library.revision}
            if action == "preview":
                self.assertNotIn("lesson", data)
                return {"token": "reviewed"}
            raise AssertionError(action)

        self.enterContext(
            patch.multiple(
                host, LIBRARY=library, LIBRARY_EDITOR=editor, LIBRARY_REVIEWS={}
            )
        )
        return {"lesson": 1, "rev": 0, "accepted": 1}, {
            "revision": library.revision,
            "id": "testing/clock",
        }

    def test_only_approved_reviews_can_supply_a_library_draft(self):
        ref, target = self.library_fixture()
        review = self.finish(self.new("Private review title"))

        def draft(**overrides):
            return host.library_request(
                "/api/library/lesson", {**target, **ref, **overrides}
            )

        with self.assertRaises(ValueError):
            draft()
        action(review, "accept")
        before = skills()
        found = host.lesson_guides({**ref, "query": ""})
        self.assertEqual([row["id"] for row in found["rows"]], ["testing/clock"])
        self.assertTrue(found["rows"][0]["reasons"])
        self.assertEqual(found["revision"], target["revision"])
        proposal = draft()
        self.assertEqual(
            proposal["text"],
            "# Clock\n\n## Lessons from reviews\n\n- Use a fixed clock.\n",
        )
        self.assertEqual(proposal["line"], 5)
        self.assertNotIn("Private", str(proposal))
        self.assertEqual(before, skills())
        for changes in (
            {"lesson": True},
            {"accepted": False},
            {"accepted": 0},
            {"rev": 1},
            {"revision": "b" * 40},
            {"text": "Other"},
            {"id": "testing/other"},
        ):
            with self.assertRaises(ValueError):
                draft(**changes)
        found = host.lesson_guides({**ref, "query": "testing/other"})
        self.assertTrue(found["rows"][0]["included"])
        with patch.object(host, "LIBRARY_EDITOR", None), self.assertRaises(ValueError):
            draft()
        action(before[0], "skill", action="save", text=OTHER)
        with self.assertRaises(ValueError):
            draft(rev=1)
        with self.assertRaises(ValueError):
            host.lesson_guides({**ref, "query": ""})

    def test_reviewed_library_edit_is_bound_to_current_evidence(self):
        ref, target = self.library_fixture()
        action(self.finish(self.new("First")), "accept")
        data = {**target, "lesson": ref, "path": "SKILL.md", "text": "Edited by hand."}

        def preview(**overrides):
            return host.library_request("/api/library/preview", {**data, **overrides})[
                "token"
            ]

        with self.assertRaises(ValueError):
            preview(path="references/clock.md")
        token = preview()
        with self.assertRaises(ValueError):
            host.library_request(
                "/api/library/commit",
                {**target, "text": data["text"], "path": "SKILL.md", "token": token},
            )
        token = preview()
        action(self.finish(self.new("Second"), VARIANT), "accept")
        with self.assertRaises(ValueError):
            host.library_request("/api/library/commit", {**data, "token": token})
        with self.assertRaises(ValueError):
            preview()
        latest = {**ref, "accepted": 2}
        self.assertTrue(preview(lesson=latest))
        action(skills()[0], "skill", action="dismiss")
        with self.assertRaises(ValueError):
            preview(lesson={**latest, "rev": 1})
