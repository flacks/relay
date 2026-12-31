"""Exercise task rebasing against private, throwaway board and checkout copies."""

import json
import sqlite3
import time
import unittest
from contextlib import closing

import test_refresh
from test_native_runs import FINISH, LIVE, Codex
from test_refresh import GUIDE, MANIFEST, NAME


class Rebase(unittest.TestCase):
    def setUp(self):
        self.lab = test_refresh.Refresh()
        self.addCleanup(self.lab.doCleanups)
        self.lab.setUp()
        self.api = self.lab.api
        self.host = self.lab.host
        self.repo = self.lab.repo
        self.original = self.api("cli", ["add", NAME, "Review the guide"])

    def advance(self, path=MANIFEST, body='[package]\nname = "after"\n'):
        (self.repo / path).write_text(body)
        target = self.lab.commit("Advance selection")
        before = self.lab.registration()["revision"]
        request = dict(self.lab.request, source=before)
        token = self.api("refresh", request)["token"]
        self.api("refresh", dict(request, op="apply", token=token))
        return target

    def view(self, task):
        return self.api(f"task/{task['id']}")

    def preview(self, task, target, expected=200):
        return self.api(
            "rebase",
            {"op": "preview", "id": task["id"], "rev": task["rev"], "target": target},
            expected,
        )

    def apply(self, preview, expected=200, **extra):
        args = {k: preview[k] for k in ("id", "rev", "target", "token")}
        args.update(extra)
        return self.api("rebase", dict(args, op="apply"), expected)

    def provider(self):
        self.host.stop()
        path = self.host.base / "codex.sock"
        self.codex = Codex(path)
        self.addCleanup(self.codex.close)
        self.host.env["RELAY_CODEX_SOCKET"] = str(path)
        self.host.start()
        self.addCleanup(self.host.stop)

    def act(self, card, op, **fields):
        return self.api("action", dict(op=op, id=card["id"], rev=card["rev"], **fields))

    def run_review(self, card, *, session="save", edit=False):
        self.act(
            card,
            "start",
            session=session,
            edit=edit,
            expectedScope=card["scope"],
            **LIVE,
        )
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            page = self.view(card)
            if page["task"]["stage"] != "Working":
                self.assertEqual(page["task"]["stage"], "Review", page["events"][-2:])
                return page
            time.sleep(0.04)
        self.fail("The simulated provider did not finish")

    def edit(self):
        self.provider()
        self.codex.steps = [
            {"action": "read", "path": GUIDE},
            {
                "action": "replace",
                "path": GUIDE,
                "before": "First guide",
                "after": "Reviewed guide",
            },
            FINISH,
        ]
        review = self.run_review(self.original, edit=True)
        task = review["task"]
        self.assertTrue(review["review"]["passed"])
        return self.act(task, "accept", oid=task["commit"])

    def test_rebase_retains_activity_and_pin_without_replacing_the_original(self):
        task = self.act(self.original, "note", text="An earlier decision")
        self.preview(task, self.lab.source, 409)
        target = self.advance()
        (self.repo / GUIDE).write_text("Private staged draft")
        self.lab.git("add", GUIDE)
        (self.repo / GUIDE).write_text("Private unsaved draft")
        index = (self.repo / ".git/index").read_bytes()
        original = self.view(task)
        before = self.api("board")
        args = [str(task["id"]), str(task["rev"]), target]
        preview = self.api("cli", ["preview-rebase", *args])
        second = self.preview(task, target)
        self.assertEqual(preview["source"], self.lab.source)
        self.assertEqual(preview["files"], [MANIFEST])
        self.assertIn("after", preview["diff"])
        self.assertFalse(preview["canInherit"])
        self.assertFalse(preview["patch"])
        self.assertNotIn("Private", json.dumps(preview))
        self.assertEqual(self.api("board"), before)
        child = self.api("cli", ["rebase", *args, "--confirm", preview["token"]])
        self.apply(preview, 409)
        self.apply(second, 409)
        self.assertEqual(len(self.api("board")), len(before) + 1)
        self.assertEqual(child["parent"], task["id"])
        self.assertEqual(child["sourceRev"], target)
        self.assertNotEqual(child["base"], task["base"])
        for field in ("worker", "model", "effort", "speed", "title", "scope"):
            self.assertEqual(child[field], task[field])
        self.assertEqual(child["stage"], "Ready")
        self.assertEqual(child["rev"], 0)
        self.assertFalse(child["commit"])
        self.assertFalse(self.view(child)["session"])
        events = self.view(child)["events"]
        self.assertIn("An earlier decision", [event["text"] for event in events])
        self.assertEqual([e["kind"] for e in events[-2:]], ["fork", "rebased"])
        self.assertIn(target, events[-1]["text"])
        self.assertEqual(self.view(task), original)
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)
        self.assertEqual((self.repo / GUIDE).read_text(), "Private unsaved draft")
        self.assertEqual(self.lab.git("rev-parse", "HEAD"), target)
        self.host.stop()
        self.host.start()
        self.assertEqual(self.view(child)["task"], child)
        self.assertIn("after", self.api("cli", ["read", str(child["id"]), MANIFEST]))
        self.assertIn("example", self.api("cli", ["read", str(task["id"]), MANIFEST]))

    def test_stale_task_tip_registration_session_or_token_cannot_create_children(self):
        card = self.original
        target = self.advance()
        count = len(self.api("board"))
        self.apply(self.preview(card, target), 409, inheritSession=True)
        token = self.preview(card, target)
        self.host.stop()
        self.host.start()
        self.apply(token, 409)
        preview = self.preview(card, target)
        card = self.act(card, "note", text="Different plan")
        self.apply(preview, 409)
        self.apply(preview, 409, rev=card["rev"])
        preview = self.preview(card, target)
        (self.repo / GUIDE).write_text("# Another change\n")
        self.lab.commit("Advance while reviewing")
        self.apply(preview, 409)
        self.preview(card, target, 409)
        new = self.advance("unrelated", "README and manifest stay selected\n")
        self.preview(card, target, 409)
        preview = self.preview(card, new)
        self.advance(GUIDE, "# Newest\n")
        self.apply(preview, 409)
        self.assertEqual(len(self.api("board")), count)

    def test_carry_an_accepted_edit_then_fork_at_the_exact_saved_turn(self):
        card = self.edit()
        target = self.advance()
        original = self.view(card)
        starts = len(self.codex.sent("turn/start"))
        preview = self.preview(card, target)
        self.assertTrue(preview["canInherit"])
        self.assertEqual(preview["patchFiles"], [GUIDE])
        self.assertIn("Reviewed guide", preview["patch"])
        self.assertNotIn("Reviewed guide", preview["diff"])
        child = self.apply(preview, inheritSession=True)
        page = self.view(child)
        self.assertFalse(page["review"])
        self.assertEqual(page["session"]["mode"], "fork")
        self.assertFalse(child["commit"])
        self.assertIn(
            "Reviewed guide", self.api("cli", ["read", str(child["id"]), GUIDE])
        )
        self.assertIn("after", self.api("cli", ["read", str(child["id"]), MANIFEST]))
        self.assertFalse(self.codex.sent("thread/fork"))
        self.assertEqual(len(self.codex.sent("turn/start")), starts)
        thread = self.codex.sent("turn/start")[-1]["threadId"]
        cutoff = self.codex.threads[thread][-1]
        self.assertNotIn(thread, json.dumps([page, preview]))
        self.assertNotIn(cutoff, json.dumps([page, preview]))
        rerun = self.run_review(child, session="continue", edit=True)
        fork = self.codex.sent("thread/fork")[-1]
        self.assertEqual((fork["threadId"], fork["lastTurnId"]), (thread, cutoff))
        self.assertTrue(rerun["review"]["passed"])
        self.assertNotEqual(rerun["task"]["commit"], card["commit"])
        self.assertEqual(self.view(card), original)
        self.assertEqual((self.repo / GUIDE).read_text(), "# First guide\n")

    def test_conflicting_patch_is_blocked_already_applied_patch_needs_no_replay(self):
        card = self.edit()
        target = self.advance(GUIDE, "# Another guide\n")
        before = self.view(card)
        count = len(self.api("board"))
        failed = self.preview(card, target, 409)
        self.assertIn(GUIDE, failed["error"])
        self.assertNotIn("token", failed)
        self.assertEqual(self.view(card), before)
        self.assertEqual(len(self.api("board")), count)
        target = self.advance(GUIDE, "# Reviewed guide\n")
        preview = self.preview(card, target)
        self.assertFalse(preview["patchFiles"])
        self.assertFalse(preview["patch"])
        fresh = self.apply(preview)
        self.assertFalse(self.view(fresh)["session"])
        self.assertFalse(fresh["commit"])

    def test_private_session_cannot_change_between_preview_and_confirmation(self):
        card = self.edit()
        target = self.advance()
        preview = self.preview(card, target)
        with closing(sqlite3.connect(self.host.db)) as db, db:
            db.execute(
                "UPDATE codex_sessions SET turn='replacement' WHERE task=?",
                (card["id"],),
            )
        self.apply(preview, 409, inheritSession=True)
        self.assertFalse(self.codex.sent("thread/fork"))

    def test_fork_based_on_a_review_keeps_the_inherited_patch(self):
        parent = self.edit()
        fork = self.act(parent, "fork", text="Recheck the edited guide")
        self.assertEqual(fork["base"], parent["commit"])
        target = self.advance()
        before = self.view(fork)
        preview = self.preview(fork, target)
        self.assertEqual(preview["patchFiles"], [GUIDE])
        self.assertIn("Reviewed guide", preview["patch"])
        child = self.apply(preview)
        self.assertEqual(child["parent"], fork["id"])
        self.assertEqual(self.view(fork), before)
        self.assertIn(
            "Reviewed guide", self.api("cli", ["read", str(child["id"]), GUIDE])
        )
        self.assertFalse(child["commit"])

    def test_unrelated_commits_and_repeated_rebases_keep_separate_history(self):
        old = self.original
        target = self.advance("unrelated", "new\n")
        preview = self.preview(old, target)
        self.assertFalse(preview["diff"])
        self.assertFalse(preview["patch"])
        first = self.apply(preview)
        self.assertEqual(first["sourceRev"], target)
        latest = self.advance()
        fresh = self.apply(self.preview(first, latest))
        self.assertEqual(fresh["sourceRev"], latest)
        self.assertEqual(fresh["parent"], first["id"])
        self.assertEqual(self.view(first)["task"], first)
        self.assertEqual(self.view(old)["task"], old)
        self.assertEqual(
            [e["kind"] for e in self.view(fresh)["events"]].count("rebased"), 2
        )

    def test_running_tasks_and_nonrefreshable_projects_are_ineligible(self):
        old = self.original
        target = self.advance()
        demo = self.api("cli", ["add", "Cadence", "Review the demo"])
        self.preview(demo, target, 409)
        self.provider()
        self.codex.release.clear()
        try:
            working = self.act(
                old, "start", session="save", expectedScope=old["scope"], **LIVE
            )
            self.assertEqual(working["stage"], "Working")
            self.preview(working, target, 409)
            self.act(working, "stop")
        finally:
            self.codex.release.set()
