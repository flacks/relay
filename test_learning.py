"""Learning through real disposable reviews with no live provider or memory access."""

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
import host
import provider_http
from test_http import http_server
from test_retrieval import PROJECT, action, view

RULE = "Use a fixed clock."
VARIANT = "use  a fixed clock"
OTHER = "Check time zones."
CORRECTION = "Check the clock before scheduling reminders."
LEFT = "Run all tests before releasing."
RIGHT = "Execute the full test suite prior to release."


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
                RELAY_EMBED_URL="",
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
        mock = self.enterContext(
            patch.object(host, "memory_search", side_effect=AssertionError)
        )
        self.addCleanup(mock.assert_not_called)
        host.init()

    def new(self, title, project=PROJECT, **kw):
        return host.change({**host.cli(["add", project, title]), **kw})

    def start(self, card):
        with patch.object(host.threading, "Thread"):
            return host.change(
                host.cli(
                    ["start", str(card["id"]), str(card["rev"]), "--confirm-cloud"]
                )
            )

    def finish(self, card, rule=RULE):
        tid = self.start(card)["id"]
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

    def corrected(self, card, text=CORRECTION, worker=""):
        ready = action(self.finish(card, ""), "revise", text=text)
        return self.finish(ready, worker)

    def enable_matching(self):
        batches = []

        def compare(texts):
            batches.append(list(texts))
            return [1000] * (len(texts) - 1)

        self.enterContext(patch.object(host.related, "scores", compare))
        self.enterContext(
            patch.dict(os.environ, RELAY_EMBED_URL="http://127.0.0.1:11434/api/embed")
        )
        return batches

    def related(self):
        host.related.drain(host.related_job)
        return host.read("/api/settings")["related"]["pairs"]

    def pair(self):
        sent = self.enable_matching()
        a = action(self.corrected(self.new("First"), LEFT), "accept")
        b = action(self.corrected(self.new("Second"), RIGHT), "accept")
        self.assertEqual(sent, [])
        (pair,) = self.related()
        self.assertEqual({text for batch in sent for text in batch}, {LEFT, RIGHT})
        self.assertEqual(pair["project"], PROJECT)
        self.assertGreaterEqual(pair["score"], pair["threshold"])
        self.assertTrue(pair["reason"])
        for side, task, text in (("left", a, LEFT), ("right", b, RIGHT)):
            row = pair[side]
            self.assertEqual(row["title"], task["title"])
            self.assertEqual((row["task"], row["text"]), (task["id"], text))
        self.assertEqual(skills(), [])
        return {"op": "related", "left": a["id"], "right": b["id"]}

    def test_related_only_uses_new_accepted_corrections_in_the_same_project(self):
        action(self.corrected(self.new("Historical"), LEFT), "accept")
        self.assertEqual(host.read("/api/settings")["related"]["state"], "disabled")
        sent = self.enable_matching()
        action(self.corrected(self.new("First"), RIGHT), "accept")
        self.corrected(self.new("Pending"), LEFT)
        self.assertEqual(self.related(), [])
        self.assertTrue(all(text == RIGHT for batch in sent for text in batch))
        action(self.corrected(self.new("Elsewhere", "Other"), LEFT), "accept")
        self.assertEqual(self.related(), [])
        self.assertTrue(all(len(set(batch)) <= 1 for batch in sent))

    def test_opposite_directions_stay_apart_even_with_identical_vectors(self):
        self.enable_matching()
        for text in (LEFT, "Run all tests after releasing."):
            action(self.corrected(self.new("Release"), text), "accept")
        self.assertEqual(self.related(), [])
        self.assertEqual(skills(), [])

    def test_related_choice_preserves_sources_and_dismissal(self):
        request = dict(self.pair(), choice="right")
        result = host.change(request)
        (s,) = skills()
        self.assertEqual(
            (s["id"], s["state"], s["text"]), (result["id"], "Suggested", RIGHT)
        )
        self.assertEqual((s["accepted"], s["corrections"]), (2, 2))
        self.assertEqual(
            [
                (e["rule"], bool(e.get("paraphrase")))
                for e in s["evidence"]
                if e["correction"]
            ],
            [(RIGHT, False), (LEFT, True)],
        )
        with self.assertRaises(ValueError):
            host.change(request)
        action(s, "skill", action="dismiss")
        host.init()
        for text in (LEFT, RIGHT):
            action(self.corrected(self.new("Repeat"), text), "accept")
        self.assertEqual(self.related(), [])
        self.assertEqual(skills(), [])

    def test_keep_separate_persists_without_blocking_exact_repeats(self):
        request = dict(self.pair(), choice="separate")
        self.assertEqual(host.change(request)["id"], 0)
        host.init()
        self.assertEqual(self.related(), [])
        self.assertEqual(skills(), [])
        action(self.corrected(self.new("Repeated"), LEFT), "accept")
        (s,) = skills()
        self.assertEqual((s["text"], s["accepted"]), (LEFT, 2))

    def test_exact_repeat_supersedes_unconfirmed_pair(self):
        request = dict(self.pair(), choice="left")
        action(self.corrected(self.new("Repeated"), RIGHT), "accept")
        with self.assertRaises(ValueError):
            host.change(request)
        self.assertEqual(self.related(), [])
        self.assertEqual([s["text"] for s in skills()], [RIGHT])

    def test_model_failure_and_recovery_leave_approval_usable(self):
        self.enable_matching()
        action(self.corrected(self.new("First"), LEFT), "accept")
        second = action(self.corrected(self.new("Second"), RIGHT), "accept")
        with patch.object(
            host.related, "scores", side_effect=TimeoutError("Private error")
        ):
            self.assertEqual(self.related(), [])
        self.assertEqual(
            host.read("/api/settings")["related"], {"state": "unavailable", "pairs": []}
        )
        self.assertEqual(view(second)["task"]["stage"], "Done")
        action(self.corrected(self.new("Repeat"), LEFT), "accept")
        self.assertEqual(skills()[0]["accepted"], 2)

    def test_threshold_and_bad_vectors(self):
        for vectors in (
            [],
            [[1, 0]],
            [[1, 0], [0, 0]],
            [[1, 0], [1, 0, 1]],
            [[1, 0], [1, float("nan")]],
        ):
            with (
                http_server({"model": "nomic-embed-text", "embeddings": vectors}) as (
                    url,
                    _,
                ),
                patch.dict(os.environ, RELAY_EMBED_URL=url + "/api/embed"),
                self.assertRaises(ValueError),
            ):
                host.related.scores([LEFT, RIGHT])
        for value, expected in ((0.8499, False), (0.8501, True)):
            vectors = [[1, 0], [value, (1 - value**2) ** 0.5]]
            with (
                http_server({"model": "nomic-embed-text", "embeddings": vectors}) as (
                    url,
                    _,
                ),
                patch.dict(os.environ, RELAY_EMBED_URL=url + "/api/embed"),
            ):
                self.assertEqual(host.related.scores([RIGHT, LEFT])[0] >= 850, expected)

    def test_later_exact_alternate_is_bound_to_confirmed_wording(self):
        request = self.pair()
        reply = host.change(
            host.cli(["related", str(request["left"]), str(request["right"]), "left"])
        )
        action(self.corrected(self.new("Again"), RIGHT), "accept")
        (s,) = skills()
        self.assertEqual((reply["id"], s["text"], s["accepted"]), (s["id"], LEFT, 3))
        self.assertTrue(s["evidence"][0]["paraphrase"])
        self.assertNotIn(RIGHT, view(self.new("Next"))["context"])
        self.assertEqual(self.related(), [])

    @unittest.skipUnless(provider_http.BINARY, "Build the native HTTP client first")
    def test_private_endpoint_gets_correction_text_only(self):
        reply = {"model": "nomic-embed-text:latest", "embeddings": [[0, 1], [1, 0]]}
        with http_server(reply) as (url, calls):
            os.environ["RELAY_EMBED_URL"] = url + "/api/embed"
            self.assertEqual(host.related.scores([LEFT, RIGHT]), [0])
            os.environ["RELAY_EMBED_URL"] = "http://example.test/api/embed"
            with self.assertRaises(ValueError):
                host.related.scores([LEFT, RIGHT])
        (call,) = calls
        path, headers, data = call
        self.assertEqual(path, "/api/embed")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(
            json.loads(data),
            {
                "input": ["clustering: " + t for t in (LEFT, RIGHT)],
                "model": "nomic-embed-text",
                "truncate": False,
                "keep_alive": "1m",
            },
        )

    def test_only_repeated_accepted_corrections_in_one_project_are_proposed(self):
        first = action(self.corrected(self.new("Early")), "accept")
        action(self.corrected(self.new("Separate", "Other")), "accept")
        host.init()
        variant = "check  clock before scheduling reminders"
        second = self.corrected(self.new("Late"), variant, worker=RULE)
        self.assertEqual([s["text"] for s in skills()], [RULE])
        action(second, "accept")
        correction, worker = skills()
        self.assertEqual(correction["project"], PROJECT)
        self.assertEqual(correction["state"], "Suggested")
        self.assertTrue(correction["recurring"])
        self.assertEqual(correction["accepted"], 2)
        self.assertEqual(correction["corrections"], 2)
        self.assertEqual(
            [(e["task"], e["rule"]) for e in correction["evidence"] if e["correction"]],
            [(second["id"], variant), (first["id"], CORRECTION)],
        )
        self.assertEqual(worker["text"], RULE)
        self.assertEqual(worker["accepted"], 1)
        self.assertEqual(worker["evidence"][0]["task"], second["id"])
        self.assertNotIn(correction["text"], view(self.new("Next"))["context"])
        action(correction, "skill", action="dismiss")
        action(self.corrected(self.new("Later")), "accept")
        self.assertEqual([s["text"] for s in skills()], [RULE])

    def test_same_rule_from_worker_and_reviewer_counts_once_per_task(self):
        for title in ("First", "Second"):
            action(self.corrected(self.new(title), worker=CORRECTION), "accept")
        (proposal,) = skills()
        self.assertEqual(proposal["accepted"], 2)
        self.assertEqual(proposal["corrections"], 2)
        self.assertEqual(len(proposal["evidence"]), 2)
        self.assertTrue(all(e["correction"] for e in proposal["evidence"]))
        ref = {"lesson": proposal["id"], "rev": proposal["rev"], "accepted": 2}
        action(self.corrected(self.new("Third")), "accept")
        with self.assertRaises(ValueError):
            host.verified_lesson(ref)

    def test_recent_worker_repeats_keep_the_original_corrections_visible(self):
        for title in ("First", "Second"):
            action(self.corrected(self.new(title)), "accept")
        for i in range(6):
            action(self.finish(self.new(f"Worker {i}"), CORRECTION), "accept")
        (lesson,) = skills()
        self.assertEqual(lesson["accepted"], 8)
        self.assertEqual(lesson["corrections"], 2)
        self.assertEqual(len(lesson["evidence"]), 6)
        self.assertEqual(
            [e["title"] for e in lesson["evidence"] if e.get("correction")],
            ["Second", "First"],
        )

    def test_corrections_exclude_inherited_superseded_and_unverified_directions(self):
        first = action(self.corrected(self.new("First")), "accept")
        child = action(first, "fork", text="Inherited")
        action(self.finish(child, ""), "accept")
        for op in ("note", "guide"):
            card = action(self.new(op), op, text=CORRECTION)
            action(self.finish(card, ""), "accept")
        replaced = self.corrected(self.new("Superseded"))
        ready = action(replaced, "revise", text="Keep dates in local time.")
        action(self.finish(ready, ""), "accept")
        original = self.finish(self.new("New direction"), "")
        ready = action(original, "revise", text=CORRECTION)
        redirected = action(ready, "guide", text="Use local dates instead.")
        action(self.finish(redirected, ""), "accept")
        running = self.start(self.new("Interrupted"))
        retry = action(action(running, "stop"), "revise", text=CORRECTION)
        action(self.finish(retry, ""), "accept")
        host.PROJECT_BUNDLES[PROJECT].update(revision="b" * 40, files={"bad.json": "{"})
        failed = self.corrected(self.new("Invalid syntax"))
        self.assertFalse(view(failed)["review"]["passed"])
        action(failed, "accept")
        self.assertEqual(skills(), [])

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
        with board.write() as c:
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
        self.assertEqual(host.cli_request(["skills", "Other"]), [])
        once, child, old = host.cli_request(["skills", PROJECT])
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

    def test_successes_suggest_the_repeated_guide_unless_it_was_unhelpful(self):
        ref, _ = self.library_fixture()
        for title in ("Morning", "Weekend"):
            card = self.new(title)
            (row,) = host.find_guides(card["id"], card["rev"], "testing/other")
            card = action(
                card,
                "include-guide",
                skill=row["id"],
                version=row["version"],
                line=row["line"],
            )
            done = action(self.finish(card, "Keep spacing consistent."), "accept")
        request = {**ref, "accepted": 2, "query": ""}
        (found,) = host.lesson_guides(request)["rows"]
        self.assertEqual(found["id"], "testing/other")
        self.assertIn("Used on 2 accepted tasks", found["reasons"])
        action(
            done,
            "rate-guide",
            skill=row["id"],
            version=row["version"],
            previous="",
            rating="not-useful",
        )
        self.assertEqual(host.lesson_guides(request)["rows"], [])

    def test_skill_commit_reserves_evidence_until_disconnect(self):
        ref, _ = self.library_fixture()
        action(self.finish(self.new("First")), "accept")
        with host.worker_pipe.channel(
            [host.require_worker(), host.DB, "guard-lesson"], {"LANG": "C.UTF-8"}
        ) as send:
            self.assertEqual(send(host.lesson_reference(ref)), {"op": "verified"})
            with (
                closing(sqlite3.connect(host.DB, timeout=0)) as other,
                self.assertRaisesRegex(sqlite3.OperationalError, "busy|locked"),
            ):
                other.execute("BEGIN IMMEDIATE")
        with board.write():
            pass

    def test_repeated_attachment_is_an_explained_target_even_without_word_overlap(self):
        ref, target = self.library_fixture()
        for title in ("Morning", "Weekend"):
            card = self.new(title)
            (row,) = host.find_guides(card["id"], card["rev"], "testing/other")
            card = action(
                card,
                "include-guide",
                skill=row["id"],
                version=row["version"],
                line=row["line"],
            )
            action(
                self.corrected(card, "Always confirm the timezone before publishing."),
                "accept",
            )
        ref["accepted"] = 2
        (found,) = host.lesson_guides({**ref, "query": ""})["rows"]
        self.assertEqual(found["id"], "testing/other")
        self.assertIn("Used on 2 corrected tasks", found["reasons"])
        (manual,) = host.lesson_guides({**ref, "query": "testing/clock"})["rows"]
        self.assertEqual(manual["id"], target["id"])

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
