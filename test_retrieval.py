"""A disposable board and the actual Blood request serializer. No live adapters."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import board_fixture as board
from testsupport import host

PROJECT = "Workshop"


def action(card, op, **kw):
    return host.change({"id": card["id"], "rev": card["rev"], "op": op, **kw})


def view(card):
    return host.read(f"/api/task/{card['id']}")


def link(card, candidate, verb="include-review"):
    return host.change(
        board.cli(
            [
                verb,
                str(card["id"]),
                str(card["rev"]),
                str(candidate["id"]),
                str(candidate["rev"]),
            ]
        )
    )


class Retrieval(unittest.TestCase):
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
        self.enterContext(
            patch.object(
                host,
                "PROJECT_BUNDLES",
                {
                    name: {
                        "project": name,
                        "profile": "files",
                        "revision": "a" * 40,
                        "files": {"guide.md": "Original\n"},
                    }
                    for name in (PROJECT, "Other")
                },
            )
        )
        self.enterContext(
            patch.object(host, "memory_search", side_effect=AssertionError)
        )
        self.enterContext(patch.object(host, "completion", side_effect=AssertionError))
        host.init()

    def new(self, title="Check the manual", project=PROJECT, **kw):
        return host.change({**board.cli(["add", project, title]), **kw})

    def finish(self, card, report):
        with patch.object(host.threading, "Thread"):
            started = host.change(
                board.cli(
                    ["start", str(card["id"]), str(card["rev"]), "--confirm-cloud"]
                )
            )
        with board.read() as c:
            run = board.last_start(c, started["id"])
        with patch.object(
            host,
            "completion",
            return_value=json.dumps({"action": "finish", "summary": report}),
        ) as model:
            host.work(card["id"], run)
        result = view(card)["task"]
        self.assertEqual(result["stage"], "Review")
        self.assertTrue(
            any(
                e["kind"] == "testing" and "static file checks" in e["text"]
                for e in view(card)["events"]
            )
        )
        return result, model.call_args.args[1]["input"]

    def accept(self, card, report):
        result, _ = self.finish(card, report)
        return action(result, "accept")

    def test_accepted_history_is_local_selective_and_stable(self):
        plan = host.change(
            {
                "op": "plan",
                "project": PROJECT,
                "rev": 0,
                "brief": "SOURCE BRIEF",
                "title": "First release",
            }
        )
        original = self.new("Document rollover", planRev=plan["rev"])
        original = action(original, "checkpoint", text="PRIVATE CHECKPOINT")
        done = self.accept(original, "Use a fixed clock for rollover.")
        host.change({"op": "close-milestone", "project": PROJECT, "rev": plan["rev"]})
        self.accept(self.new("Unrelated"), "Different work.")
        self.accept(self.new("Rollover", "Other"), "CROSS PROJECT")
        self.finish(self.new("More rollover"), "UNACCEPTED")
        host.PROJECT_BUNDLES[PROJECT]["revision"] = "b" * 40
        target = self.new("Test rollover")
        before = view(target)
        self.assertEqual(before["references"], [])
        self.assertNotIn("fixed clock", before["context"])
        choices = host.find_reviews(target["id"])
        self.assertEqual(len(choices), 2)
        hit = choices[0]
        self.assertEqual(hit["id"], done["id"])
        self.assertEqual(hit["milestone"], "First release")
        self.assertNotEqual(hit["revision"], target["sourceRev"])
        for word in ("release", "fixed clock", f"#{done['id']}"):
            self.assertEqual(host.find_reviews(target["id"], word), [hit])
        self.assertEqual(host.find_reviews(target["id"], "nonexistent"), [])
        self.assertEqual(view(target), before)
        attached = link(target, hit)
        self.assertEqual(view(attached)["references"], [hit])
        self.assertEqual(view(attached)["context"].count(hit["text"]), 1)
        self.assertFalse(view(attached)["previews"])
        with self.assertRaises(ValueError):
            link(target, hit)
        fork = action(attached, "fork", text="Fresh copy")
        self.assertEqual(view(fork)["references"], [])
        self.assertNotIn("fixed clock", view(fork)["context"])
        done = action(done, "note", text="LATER NOTE")
        host.init()
        self.assertEqual(view(attached)["references"], [hit])
        closed, prompt = self.finish(attached, "Investigated.")
        self.assertEqual(prompt.count(hit["text"]), 1)
        for hidden in (
            "LATER NOTE",
            "SOURCE BRIEF",
            "PRIVATE CHECKPOINT",
            "CROSS PROJECT",
            "UNACCEPTED",
            "Different work.",
        ):
            self.assertNotIn(hidden, prompt)
        with self.assertRaises(ValueError):
            link(closed, hit, "remove-review")
        revised = action(closed, "revise", text="Check again.")
        removed = link(revised, hit, "remove-review")
        self.assertEqual(view(removed)["references"], [])
        _, prompt = self.finish(removed, "Rechecked.")
        self.assertNotIn("fixed clock", prompt)
        self.assertNotIn("Included review", prompt)

    def test_selection_limits_and_stale_results(self):
        sources = [self.accept(self.new(f"Case {i}"), f"Result {i}") for i in range(3)]
        other = self.accept(self.new("Other", "Other"), "Private")
        target = self.new()
        for source in [other, target, {**sources[0], "rev": 999}]:
            with self.assertRaises(ValueError):
                link(target, source)
        with self.assertRaises(ValueError):
            action(
                target,
                "include-review",
                source=sources[0]["id"],
                sourceRev=sources[0]["rev"],
                text="unsaved override",
            )
        target = link(target, sources[0])
        with self.assertRaises(ValueError):
            link(target, sources[0])
        target = link(target, sources[1])
        with self.assertRaises(ValueError):
            link(target, sources[2])
        self.assertEqual(len(view(target)["references"]), 2)
        for query in [None, 42, "x" * 121]:
            with self.assertRaises(ValueError):
                host.find_reviews(target["id"], query)

    def test_bounded_search_across_batches(self):
        target = self.new()

        source = self.accept(self.new("Rollover"), "Older result")
        with board.write() as db:
            row = db.execute(
                "SELECT result FROM git_reviews WHERE run=?",
                (board.last_start(db, source["id"]),),
            ).fetchone()
            for tid in range(237, 501):
                copy = dict(source, id=tid, title="General")
                db.execute(
                    "INSERT INTO tasks(id,data,files) VALUES(?,?,'{}')",
                    (tid, json.dumps(copy)),
                )
                run = board.event(db, tid, "started", "")
                db.execute("INSERT INTO git_reviews VALUES(?,?)", (run, row[0]))
                board.event(db, tid, "report", "Older result")
                board.event(db, tid, "accepted", "")
            # Force a whole page of ineligible copied acceptances between
            # the newest result and the remaining 264 reviews.
            for _ in range(257):
                board.event(db, 500, "accepted", "")
        self.assertEqual(
            [r["id"] for r in host.find_reviews(target["id"])],
            list(range(500, 492, -1)),
        )
        self.assertEqual(
            [r["id"] for r in host.find_reviews(target["id"], "rollover")],
            [source["id"]],
        )
