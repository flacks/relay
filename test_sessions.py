"""Exercise saved sessions through the real board and worker, with a fake Codex."""

import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import adapters
import codex_rpc
import host
from test_retrieval import action, view

FINISH = {"action": "finish", "summary": "Clock inspected."}
PAUSE = {"action": "pause", "summary": "Check labels next."}
LIVE = {"confirm": True, "expectedLive": True}


class Sessions(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(host, "DB", root / "board.db"))
        self.enterContext(patch.object(adapters, "_CACHE", {}))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_CODEX_SOCKET="",
                RELAY_STRATA="mock",
                RELAY_SUBQ_URL="",
            )
        )
        self.provider = Mock()
        self.provider.models.return_value = [
            dict(m, live=True) for m in adapters.astra()
        ]
        self.provider.complete.return_value = json.dumps(FINISH)
        self.provider.saved_turn.side_effect = self.turn
        self.connect = self.enterContext(
            patch.object(
                codex_rpc,
                "connect",
                side_effect=lambda *a, **kw: nullcontext(self.provider),
            )
        )
        os.environ["RELAY_CODEX_SOCKET"] = str(root / "codex.sock")
        self.thread = self.enterContext(patch.object(host.threading, "Thread"))
        self.inputs, self.outputs = [], []
        self.steps = []
        host.init()
        self.ready = host.change(
            {"op": "add", "project": "Sundial", "text": "Check labels"}
        )

    def turn(
        self,
        model,
        effort,
        speed,
        prompt,
        *,
        thread_id=None,
        last_turn=None,
        fork=False,
        on_open=None,
    ):
        self.inputs.append((thread_id, last_turn, fork))
        target = str(uuid4()) if fork or not thread_id else thread_id
        if on_open:
            on_open(target)
        reply = self.steps.pop(0) if self.steps else FINISH
        if callable(reply):
            reply = reply()
        boundary = (target, str(uuid4()))
        self.outputs.append(boundary)
        return json.dumps(reply), *boundary

    def launch(self, card, session=None, op="start", **options):
        if session is not None:
            options["session"] = session
        self.thread.reset_mock()
        action(card, op, **{**LIVE, **options})
        self.thread.assert_called_once()
        job = self.thread.call_args.kwargs
        job["target"](*job["args"])
        return view(card)["task"]

    def test_pause_reopen_and_resume(self):
        self.steps = [{"action": "read", "path": "theme.css"}, PAUSE]
        paused = self.launch(self.ready, "save")
        self.assertTrue(paused["paused"])
        self.assertEqual(self.inputs, [(None, None, False), (*self.outputs[0], False)])
        host.init()
        self.assertEqual(
            view(paused)["session"],
            {"model": paused["model"], "mode": "saved", "turns": 2},
        )
        done = self.launch(paused, "continue", "resume")
        self.assertEqual(done["stage"], "Review")
        self.assertEqual(self.inputs[-1], (*self.outputs[1], False))
        self.assertEqual(view(done)["session"]["turns"], 3)
        self.provider.complete.assert_not_called()
        public = json.dumps(
            [view(done), host.read("/api/board"), host.read("/api/peek")]
        )
        for thread_id, turn_id in self.outputs:
            self.assertNotIn(thread_id, public)
            self.assertNotIn(turn_id, public)

    def test_fork_cutoff_is_pinned_before_parent_advances(self):
        parent = self.launch(self.ready, "save")
        self.connect.reset_mock()
        child = action(parent, "fork", text="Try another approach", inheritSession=True)
        plain = action(parent, "fork", text="Independent review")
        self.assertEqual(child["stage"], "Ready")
        self.assertEqual(view(child)["session"]["mode"], "fork")
        self.assertIsNone(view(plain)["session"])
        self.connect.assert_not_called()
        parent = action(parent, "revise", text="Look at widths")
        parent = self.launch(parent, "continue")
        self.assertEqual(parent["stage"], "Review")
        host.init()
        child = self.launch(child, "continue")
        self.assertEqual(child["stage"], "Review")
        self.assertEqual(self.inputs[-1], (*self.outputs[0], True))
        self.assertNotEqual(self.outputs[0][0], self.outputs[-1][0])
        self.assertEqual(view(child)["session"]["mode"], "saved")
        self.assertEqual(view(child)["session"]["turns"], 2)
        self.assertEqual(view(parent)["session"]["turns"], 2)
        self.assertEqual(self.launch(plain)["stage"], "Review")
        self.provider.complete.assert_called_once()
        self.assertEqual(len(self.inputs), 3)

    def test_link_requires_current_revision_destination_and_explicit_choice(self):
        self.steps = [PAUSE]
        paused = self.launch(self.ready, "save")
        self.thread.reset_mock()
        for invalid in (
            {},
            {"session": "save"},
            {"session": "continue", "confirm": False},
            {"session": "continue", "expectedLive": False},
            {"session": "continue", "rev": self.ready["rev"]},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                action(paused, "resume", **{**LIVE, **invalid})
        self.thread.assert_not_called()
        self.assertEqual(view(paused)["task"], paused)
        self.assertEqual(self.launch(paused, "temporary", "resume")["stage"], "Review")
        self.assertIsNone(view(paused)["session"])
        self.provider.complete.assert_called_once()
        self.provider.saved_turn.assert_called_once()

    def test_no_implicit_sessions_or_cross_model_reuse(self):
        with patch.dict(os.environ, RELAY_CODEX_SOCKET=""):
            with self.assertRaises(ValueError):
                action(self.ready, "start", confirm=True, session="save")
            self.connect.assert_not_called()
        with self.assertRaises(ValueError):
            action(self.ready, "fork", text="Missing source", inheritSession=True)
        with self.assertRaises(ValueError):
            action(self.ready, "start", session="continue", **LIVE)
        self.thread.assert_not_called()
        finished = self.launch(self.ready, "save")
        ready = action(finished, "revise", text="Check contrasts")
        other = action(
            ready, "assign", **{**adapters.DEFAULT, "model": "gpt-6.2-astra"}
        )
        with self.assertRaises(ValueError):
            action(other, "start", session="continue", **LIVE)
        self.connect.reset_mock()
        local = action(other, "assign", **adapters.LOCAL)
        with self.assertRaises(ValueError):
            action(local, "start", session="save")
        self.assertEqual(
            self.launch(local, "temporary", expectedLive=False)["stage"], "Review"
        )
        self.connect.assert_not_called()
        self.assertIsNone(view(local)["session"])

    def test_stop_discards_late_reply_and_its_thread_boundary(self):
        stopped = []

        def stop():
            action(view(self.ready)["task"], "stop")
            stopped.append(view(self.ready))
            return {"action": "finish", "summary": "Late answer"}

        self.steps = [{"action": "read", "path": "theme.css"}, stop]
        paused = self.launch(self.ready, "save")
        self.assertTrue(paused["paused"])
        self.assertEqual(len(self.outputs), 2)
        self.assertEqual(view(paused), stopped[0])
        self.assertNotIn("Late answer", str(stopped))
        self.assertEqual(stopped[0]["session"]["turns"], 1)
        self.assertEqual(stopped[0]["session"]["mode"], "fork")
        self.assertEqual(self.launch(paused, "continue", "resume")["stage"], "Review")
        self.assertEqual(self.inputs[-1], (*self.outputs[0], True))

    def test_guide_while_opening_codex_rebuilds_before_sending_or_spending(self):
        sent = []

        def opening(*args, **kwargs):
            if self.provider.saved_turn.call_count == 1:
                action(
                    view(self.ready)["task"], "guide", text="Check the dial on mobile."
                )
            reply = self.turn(*args, **kwargs)
            sent.append(args[3])
            return reply

        self.provider.saved_turn.side_effect = opening
        done = self.launch(self.ready, "save")
        self.assertEqual((done["stage"], done["turn"]), ("Review", 1))
        self.assertEqual(self.provider.saved_turn.call_count, 2)
        self.assertEqual(len(sent), 1)
        self.assertIn("Check the dial on mobile.", sent[0])
        self.assertEqual(view(done)["session"]["turns"], 1)
        self.assertNotIn("Discarded the previous response", str(view(done)["events"]))

    def test_stop_during_codex_setup_keeps_prompt_on_host(self):
        def opening(*args, **kwargs):
            action(view(self.ready)["task"], "stop")
            return self.turn(*args, **kwargs)

        self.provider.saved_turn.side_effect = opening
        stopped = self.launch(self.ready, "save")
        self.assertTrue(stopped["paused"])
        self.assertIsNone(view(stopped)["session"])
        self.assertFalse(self.outputs)
        self.provider.saved_turn.assert_called_once()
        self.provider.complete.assert_not_called()

    def test_steering_excludes_a_superseded_answer_from_future_context(self):
        def redirect():
            action(view(self.ready)["task"], "guide", text="Inspect label colors.")
            return {"action": "finish", "summary": "Obsolete finding"}

        self.steps = [{"action": "read", "path": "theme.css"}, redirect]
        finished = self.launch(self.ready, "save")
        self.assertEqual(finished["stage"], "Review")
        self.assertEqual(len(self.inputs), 3)
        self.assertEqual(self.inputs[-1], (*self.outputs[0], True))
        self.assertEqual(view(finished)["session"]["turns"], 2)
        self.assertNotIn("Obsolete finding", str(view(finished)))

    def test_thread_start_failure_pauses_without_calling_codex(self):
        self.thread.return_value.start.side_effect = RuntimeError("unavailable")
        paused = action(self.ready, "start", session="save", **LIVE)
        self.assertTrue(paused["paused"])
        self.assertEqual(paused["stage"], "Blocked")
        self.assertIsNone(view(paused)["session"])
        self.provider.saved_turn.assert_not_called()
        self.thread.return_value.start.side_effect = None
        done = self.launch(paused, "save", "resume")
        self.assertEqual(done["stage"], "Review")
        self.assertEqual(len(self.inputs), 1)

    def test_failed_launcher_cannot_pause_a_replacement_run(self):
        def replace():
            self.thread.return_value.start.side_effect = None
            active = view(self.ready)["task"]
            stopped = action(active, "stop")
            action(stopped, "resume", **LIVE)
            raise OSError("previous launcher failed")

        self.thread.return_value.start.side_effect = replace
        current = action(self.ready, "start", **LIVE)
        self.assertEqual(current["stage"], "Working")
        self.assertEqual(current, view(self.ready)["task"])
        self.assertEqual(self.thread.call_count, 2)
        self.provider.complete.assert_not_called()

    def test_cli_and_failed_launch_preserve_consent(self):
        base = ["start", "1", "0", "--confirm-cloud"]
        for flags in (
            ["--session"],
            ["--session", "old"],
            ["--session", "save", "--session", "continue"],
        ):
            with self.assertRaises(ValueError):
                host.cli(base + flags)
        request = host.cli(base + ["--session", "save", "--budget", "12"])
        host.change(request)
        self.assertEqual(view(self.ready)["session"]["mode"], "starting")
        # A restart before the first reply leaves no usable native history.
        host.init()
        card = view(self.ready)
        self.assertIsNone(card["session"])
        self.assertTrue(card["task"]["paused"])
        self.provider.saved_turn.assert_not_called()
        child = host.cli(["fork", "1", "2", "Other path", "--inherit-session"])
        self.assertIs(child["inheritSession"], True)
        with self.assertRaises(ValueError):
            host.change({**child, "rev": card["task"]["rev"]})
        self.assertEqual(len(host.read("/api/board")), 1)

    def test_failed_reconnect_keeps_checkpoint_without_temporary_fallback(self):
        self.steps = [PAUSE]
        paused = self.launch(self.ready, "save")
        self.provider.saved_turn.side_effect = codex_rpc.Unavailable()
        blocked = self.launch(paused, "continue", "resume")
        self.assertEqual(blocked["stage"], "Blocked")
        info = view(blocked)["session"]
        self.assertEqual((info["mode"], info["turns"]), ("fork", 1))
        self.provider.complete.assert_not_called()

    def test_cannot_bypass_consent_with_private_references(self):
        with self.assertRaises(ValueError):
            action(
                self.ready,
                "start",
                session="continue",
                threadId=str(uuid4()),
                lastTurnId=str(uuid4()),
                **LIVE,
            )
        with self.assertRaises(ValueError):
            action(self.ready, "fork", text="Copy", inheritSession="true")
        with self.assertRaises(ValueError):
            action(self.ready, "guide", text="Alter mode", session="save")
        self.thread.assert_not_called()
        self.assertEqual(view(self.ready)["task"], self.ready)
