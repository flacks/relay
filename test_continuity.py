"""Project handoffs on disposable checkouts with the real worker serializer."""

import unittest

import board_fixture as board
import host
import test_retrieval as fixtures
from test_retrieval import PROJECT, action, link, view


def preview(task):
    return host.handoff(tid=task["id"])


def sources(packet):
    return {row["id"]: row["kind"] for row in packet["sources"]}


class Continuity(unittest.TestCase):
    new = fixtures.Retrieval.new
    finish = fixtures.Retrieval.finish
    accept = fixtures.Retrieval.accept

    def setUp(self):
        fixtures.Retrieval.setUp(self)
        self.addCleanup(host.completion.assert_not_called)
        self.addCleanup(host.memory_search.assert_not_called)

    def test_project_summary_is_local_scoped_and_bounded(self):
        host.change(
            {
                "op": "plan",
                "project": PROJECT,
                "rev": 0,
                "title": "Final checks",
                "brief": "PRIVATE BRIEF",
            }
        )
        decision = action(self.new("Decision"), "checkpoint", text="OBSOLETE")
        decision = action(decision, "checkpoint", text="Preserve timezone offsets.")
        decision = action(decision, "note", text="PRIVATE NOTE")
        action(decision, "guide", text="PRIVATE DIRECTION")
        accepted = self.accept(self.new("Check dates"), "Keep UTC. " + "🌙" * 900)
        self.finish(self.new("Check formatting"), "UNACCEPTED")
        self.accept(self.new("Different board", "Other"), "UNRELATED")
        target = self.new("Current target")
        before = view(target)
        self.assertIsNone(before["handoff"])
        project = host.handoff(project=PROJECT)
        self.assertIn("Final checks", project["text"])
        packet = preview(target)
        for item in (project, packet):
            self.assertEqual(item["project"], PROJECT)
            self.assertLessEqual(len(item["text"].encode()), 640)
            self.assertRegex(item["version"], r"^[0-9a-f]{64}$")
            self.assertEqual(sources(item)[decision["id"]], "Checkpoint")
            self.assertEqual(sources(item)[accepted["id"]], "Accepted")
            self.assertIn("Preserve timezone offsets", item["text"])
            self.assertIn("Keep UTC", item["text"])
            for secret in (
                "OBSOLETE",
                "PRIVATE",
                "UNACCEPTED",
                "UNRELATED",
                "Different board",
            ):
                self.assertNotIn(secret, str(item))
        self.assertNotIn(target["id"], sources(packet))
        self.assertNotIn("Keep UTC", before["context"])
        self.assertEqual(view(target), before)

    def test_snapshot_uses_exact_preview_through_restart_and_worker_call(self):
        source = action(self.new("History"), "checkpoint", text="First decision")
        target = self.new("Inspect the implementation")
        stale = preview(target)
        source = action(source, "checkpoint", text="Second decision")
        with self.assertRaises(ValueError):
            action(target, "include-handoff", version=stale["version"])
        fresh = preview(target)
        version = fresh["version"]
        with self.assertRaises(ValueError):
            action(target, "include-handoff", version=version, text="Substitute")
        command = ["include-handoff", str(target["id"]), str(target["rev"]), version]
        attached = host.change(host.cli(command))
        with self.assertRaises(ValueError):
            action(attached, "include-handoff", version=version)
        action(source, "checkpoint", text="Third decision")
        host.init()
        snapshot = view(attached)
        self.assertEqual(snapshot["handoff"], fresh)
        self.assertEqual(snapshot["context"].count(fresh["text"]), 1)
        self.assertFalse(snapshot["previews"])
        fork = action(attached, "fork", text="Independent task")
        self.assertIsNone(view(fork)["handoff"])
        self.assertNotIn("Second decision", view(fork)["context"])
        closed, prompt = self.finish(attached, "Inspected.")
        self.assertEqual(prompt.count(fresh["text"]), 1)
        self.assertNotIn("Third decision", prompt)
        with self.assertRaises(ValueError):
            action(closed, "remove-handoff", version=version)
        with self.assertRaises(ValueError):
            preview(closed)
        revised = action(closed, "revise", text="Recheck.")
        with self.assertRaises(ValueError):
            action(revised, "remove-handoff", version=stale["version"])
        removed = action(revised, "remove-handoff", version=version)
        self.assertIsNone(view(removed)["handoff"])
        rechecked, prompt = self.finish(removed, "Rechecked.")
        self.assertNotIn("Second decision", prompt)
        with self.assertRaises(ValueError):
            action(rechecked, "include-handoff", version=version)

    def test_handoff_and_reviews_share_two_slots_without_duplicate_sources(self):
        original = self.accept(self.new("Prior review"), "Previous result")
        target = self.new()
        packet = preview(target)
        included = action(target, "include-handoff", version=packet["version"])
        with self.assertRaises(ValueError):
            link(included, original)
        second = self.accept(self.new("Second review"), "Independent result")
        third = self.accept(self.new("Third review"), "Third result")
        combined = link(included, second)
        with self.assertRaises(ValueError):
            link(combined, third)
        new = link(self.new("Different task"), original)
        packet = preview(new)
        self.assertNotIn(original["id"], sources(packet))
        self.assertNotIn("Previous result", packet["text"])
        final = action(new, "include-handoff", version=packet["version"])
        self.assertEqual(view(final)["context"].count("Previous result"), 1)
        both = link(link(self.new("Two references"), original), second)
        with self.assertRaises(ValueError):
            action(both, "include-handoff", version=preview(both)["version"])

    def test_pauses_are_open_work_and_keep_worker_output_private(self):
        blocked = self.new("Missing dependency")
        paused = action(self.new("Check layout"), "checkpoint", text="Keep margins")
        with host.transaction(True) as c:
            for card, op in [(blocked, "failed"), (paused, "stop")]:
                run = board.apply(c, card, "start", confirm=True)["task"]
                read = {"kind": "read", "text": "PRIVATE FILE"}
                board.event(c, card["id"], **read)
                saved = board.apply(
                    c, run, "observed", text="PRIVATE OUTPUT", events=[read]
                )["task"]
                board.apply(c, saved, op, text="PRIVATE REASON")
        packet = host.handoff(project=PROJECT)
        self.assertEqual(
            [row["kind"] for row in packet["sources"]], ["Blocked", "Paused"]
        )
        self.assertIn("Keep margins", packet["text"])
        self.assertNotIn("PRIVATE", str(packet))

    def test_priority_and_failed_checks_are_distinct_from_approval(self):
        first = action(self.new("Pinned work"), "priority")
        for i in range(6):
            self.new(f"Other work {i}")
        host.PROJECT_BUNDLES[PROJECT].update(revision="b" * 40, files={"bad.json": "{"})
        failed = self.accept(self.new("Invalid syntax"), "Check invalid JSON.")
        self.assertFalse(view(failed)["review"]["passed"])
        rows = sources(host.handoff(project=PROJECT))
        self.assertEqual(rows[failed["id"]], "Findings")
        self.assertIn(first["id"], rows)
        self.assertEqual(next(i for i in rows if rows[i] == "Next"), first["id"])

    def test_closed_milestone_and_decision_with_accepted_outcome(self):
        plan = host.change(
            {
                "op": "plan",
                "project": PROJECT,
                "rev": 0,
                "title": "First release",
                "brief": "",
            }
        )
        choice = action(
            self.new("Check clocks", planRev=plan["rev"]),
            "checkpoint",
            text="Choose a fixed timer.",
        )
        done = self.accept(choice, "Rollover verified.")
        host.change({"op": "close-milestone", "project": PROJECT, "rev": plan["rev"]})
        summary = host.handoff(project=PROJECT)
        self.assertIn("Closed · 1/1 accepted · First release", summary["text"])
        self.assertIn("Choose a fixed timer.", summary["text"])
        self.assertIn("Rollover verified.", summary["text"])
        self.assertEqual([s["id"] for s in summary["sources"]], [done["id"]])

    def test_unresolved_failures_without_raw_output_and_stale_receipts(self):
        host.PROJECT_BUNDLES[PROJECT].update(files={"bad.json": "{"})
        pending, _ = self.finish(self.new("Check formatting"), "PENDING REPORT")
        packet = host.handoff(project=PROJECT)
        self.assertEqual(sources(packet)[pending["id"]], "Failed")
        self.assertNotIn("PENDING REPORT", str(packet))
        with host.transaction(True) as c:
            c.execute("UPDATE git_reviews SET result=json_set(result,'$.base','stale')")
        self.assertEqual(
            sources(host.handoff(project=PROJECT))[pending["id"]], "Review"
        )

    def test_long_checkpoint_cannot_hide_failed_checks(self):
        host.PROJECT_BUNDLES[PROJECT].update(files={"bad.json": "{"})
        card = action(
            self.new("Check the data"),
            "checkpoint",
            text="Keep this decision. " + "🧭" * 620,
        )
        pending, _ = self.finish(card, "Unaccepted report")
        failed = host.handoff(project=PROJECT)
        self.assertEqual(sources(failed)[pending["id"]], "Failed")
        self.assertIn("Keep this decision.", failed["text"])
        self.assertNotIn("Unaccepted report", failed["text"])
        action(pending, "accept")
        accepted = host.handoff(project=PROJECT)
        self.assertEqual(sources(accepted)[pending["id"]], "Findings")
        self.assertIn("0/1 checks", accepted["text"])
        self.assertIn("Keep this decision.", accepted["text"])
        self.assertNotEqual(accepted["version"], failed["version"])

    def test_project_leads_with_completed_work_and_current_state(self):
        original = action(
            self.new("Prior decision"), "checkpoint", text="Old instruction. " * 90
        )
        done = self.accept(original, "Validated the timezone parser. " + "🌙" * 900)
        active = action(self.new("Follow up"), "checkpoint", text="Test offsets. " * 80)
        summary = host.handoff(project=PROJECT)
        self.assertEqual(sources(summary)[done["id"]], "Accepted")
        self.assertIn("1/1 checks · Validated the timezone parser.", summary["text"])
        self.assertIn("Next · Test offsets.", summary["text"])
        self.assertLessEqual(len(summary["text"].encode()), 640)
        target = preview(active)
        self.assertIn("Validated the timezone parser.", target["text"])
        self.assertNotIn("Test offsets.", target["text"])
