"""Native Codex wire fixtures served on disposable local Unix sockets."""

import json
import os
import socket
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

import adapters
import board_fixture as board
import codex_rpc
import host
from codex_rpc import Unavailable

PARENT, CHILD, CUT, OTHER, TURN = [
    f"00000000-0000-7000-8000-{n:012d}" for n in range(5)
]
MODEL = "gpt-6.3-astra"
ACCOUNT = {"account": {"type": "chatgpt"}}


def frame(message):
    return json.dumps(message, ensure_ascii=False).encode() + b"\n"


@contextmanager
def wire_client(case, sent, calls, events=(), *, timeout=3):
    """Reply only after the matching request. Raw bytes script framing errors."""
    done = threading.Event()

    def serve():
        while True:
            try:
                conn, _ = listener.accept()
                break
            except TimeoutError:
                if done.is_set():  # Invalid local arguments can prevent dialing.
                    return
        conn.settimeout(timeout + 2)
        with conn, conn.makefile("rb") as stream:
            handshake = [
                ("initialize", {"userAgent": "fixture"}),
                ("initialized", None),
            ]
            for index, (method, result) in enumerate([*handshake, *calls]):
                line = stream.readline()
                if not line:  # Rejected metadata or a cancelled binding.
                    return
                message = json.loads(line)
                if index >= 2:
                    sent.append(message)
                case.assertEqual(message["method"], method)
                if method == "initialized":
                    case.assertNotIn("id", message)
                    continue
                request_id = index or 1
                case.assertEqual(message["id"], request_id)
                if callable(result):
                    result = result()
                data = (
                    result
                    if isinstance(result, bytes)
                    else frame({"id": request_id, "result": result})
                )
                if index == len(calls) + 1:
                    data += b"".join(frame(event) for event in events)
                # Exercise line buffering for large messages and coalesced events.
                for start in range(0, len(data), 4096):
                    conn.sendall(data[start : start + 4096])
            case.assertEqual(stream.readline(), b"")

    with (
        tempfile.TemporaryDirectory() as tmp,
        socket.socket(socket.AF_UNIX) as listener,
    ):
        path = tmp + "/codex.sock"
        listener.bind(path)
        listener.listen()
        listener.settimeout(0.05)
        with ThreadPoolExecutor(1) as pool:
            server = pool.submit(serve)
            try:
                with codex_rpc.connect(path, timeout=timeout) as client:
                    yield client
            finally:
                done.set()
                server.result()


def opened(target=PARENT, parent=None, **overrides):
    return {
        "model": MODEL,
        "modelProvider": "openai",
        "reasoningEffort": "medium",
        "serviceTier": "default",
        "sandbox": {"type": "readOnly", "networkAccess": False},
        "approvalPolicy": "never",
        "thread": {"id": target, "ephemeral": False, "forkedFromId": parent},
        "instructionSources": [],
        **overrides,
    }


def page(*turns, status="completed", cursor=None):
    return {
        "data": [{"id": turn, "status": status} for turn in turns],
        "nextCursor": cursor,
    }


class Bridge(unittest.TestCase):
    def test_missing_native_client_does_not_simulate_a_live_route(self):
        for binary in (None, Path("/missing/relay-codex")):
            with (
                patch.object(codex_rpc, "BINARY", binary),
                codex_rpc.connect("/unused") as client,
            ):
                with self.assertRaises(Unavailable):
                    client.models()
                with self.assertRaises(Unavailable):
                    client.complete(MODEL, "medium", "standard", "private")


@unittest.skipUnless(codex_rpc.BINARY, "Build the native Codex client first")
class Catalog(unittest.TestCase):
    def test_fragmented_multilingual_catalog_and_cursor(self):
        row = {
            "model": MODEL,
            "description": "Δ" * 70000,
            "supportedReasoningEfforts": [{"reasoningEffort": "medium"}],
            "serviceTiers": [{"id": "priority"}],
        }
        calls = [
            ("account/read", ACCOUNT),
            ("model/list", {"data": [{**row, "hidden": True}], "nextCursor": "next"}),
            ("model/list", {"data": [row, {**row, "model": "unknown"}]}),
        ]
        sent = []
        with wire_client(self, sent, calls) as client:
            (model,) = client.models()
        self.assertEqual(model["model"], MODEL)
        self.assertEqual(model["efforts"], ["medium"])
        self.assertEqual(model["speeds"], ["standard", "fast"])
        self.assertIs(sent[0]["params"]["refreshToken"], False)
        self.assertEqual(sent[-1]["params"]["cursor"], "next")

    def test_invalid_frames_and_server_requests_fail_before_catalog(self):
        for bad in (
            frame({"id": 99, "result": ACCOUNT}),
            frame({"id": 2, "error": {"message": "private server details"}}),
            frame({"id": 2, "method": "item/tool/call", "params": {}}),
            b"not-json\n",
        ):
            sent = []
            with self.subTest(frame=bad):
                with (
                    wire_client(self, sent, [("account/read", bad)]) as client,
                    self.assertRaises(Unavailable) as exc,
                ):
                    client.models()
                self.assertNotIn("private server details", str(exc.exception))
                self.assertEqual(len(sent), 1)

    def test_silent_socket_times_out(self):
        sent = []
        with (
            wire_client(self, sent, [("account/read", b"")], timeout=1) as client,
            self.assertRaises(Unavailable),
        ):
            client.models()
        self.assertEqual(len(sent), 1)


@unittest.skipUnless(codex_rpc.BINARY, "Build the native Codex client first")
class SavedTurns(unittest.TestCase):
    def wire(self, thread, *pages, target=PARENT, extra=()):
        self.catalog = {
            "data": [
                {
                    "model": MODEL,
                    "supportedReasoningEfforts": [{"reasoningEffort": "medium"}],
                }
            ]
        }
        self.opened, self.pages = thread, pages
        self.events = [
            *extra,
            {
                "method": "item/completed",
                "params": {
                    "threadId": target,
                    "turnId": TURN,
                    "item": {"type": "agentMessage", "text": "Answer"},
                },
            },
            {
                "method": "turn/completed",
                "params": {
                    "threadId": target,
                    "turn": {"id": TURN, "status": "completed"},
                },
            },
        ]
        self.sent = []

    def send(self, **options):
        method = "thread/resume" if options.get("thread_id") else "thread/start"
        if options.get("fork"):
            method = "thread/fork"
        calls = [
            ("account/read", ACCOUNT),
            ("model/list", self.catalog),
            (method, self.opened),
            *(("thread/turns/list", page) for page in self.pages),
            ("turn/start", {"turn": {"id": TURN}}),
        ]
        with wire_client(self, self.sent, calls, self.events) as client:
            return client.saved_turn(
                MODEL, "medium", "standard", "test prompt", **options
            )

    def test_stop_at_thread_open_withholds_board_prompt(self):
        self.board_turn(cancel=True)

    def test_stop_at_temporary_open_also_withholds_board_prompt(self):
        self.board_turn(cancel=True, temporary=True)

    def test_board_accepts_only_the_bound_turn(self):
        self.board_turn(cancel=False)

    def board_turn(self, *, cancel, temporary=False):
        self.wire(opened())
        self.events[0]["params"]["item"]["text"] = json.dumps(
            {"action": "finish", "summary": "Checked the clock."}
        )

        def bind():
            if cancel:
                host.change({"op": "stop", "id": active["id"], "rev": active["rev"]})
            if temporary:
                return opened(
                    thread={"id": PARENT, "ephemeral": True}, isolatedDynamicTools=True
                )
            return self.opened

        calls = [
            ("account/read", ACCOUNT),
            ("model/list", self.catalog),
            ("thread/start", bind),
            ("turn/start", {"turn": {"id": TURN}}),
        ]
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(host, "DB", Path(temp) / "board.db"),
            wire_client(self, self.sent, calls, self.events) as client,
            patch.dict(
                os.environ, RELAY_CODEX_SOCKET=client.path, RELAY_MATRIX_SOCKET=""
            ),
            patch.object(
                adapters,
                "_CACHE",
                {
                    client.path: (
                        time.monotonic() + 60,
                        [
                            {
                                **adapters.DEFAULT,
                                "efforts": ["medium"],
                                "speeds": ["standard"],
                                "live": True,
                            }
                        ],
                    )
                },
            ),
        ):
            host.init()
            card = host.change(
                {
                    "op": "add",
                    "project": "Sundial",
                    "text": "Private clock instructions",
                }
            )
            with patch.object(host.threading, "Thread") as launch:
                active = host.change(
                    {
                        "op": "start",
                        "confirm": True,
                        "expectedLive": True,
                        "id": card["id"],
                        "rev": card["rev"],
                        "session": "temporary" if temporary else "save",
                    }
                )
            job = launch.call_args.kwargs
            job["target"](*job["args"])
            with board.read() as db:
                task = board.task(db, card["id"])
                head = board.session_head(db, card["id"])
            if cancel:
                self.assertTrue(task["paused"])
                self.assertIsNone(head)
                self.assertEqual(self.sent[-1]["method"], "thread/start")
                self.assertNotIn("Private clock instructions", str(self.sent))
            else:
                self.assertEqual(task["stage"], "Review")
                self.assertEqual(
                    (head["thread"], head["turn"], head["turns"]), (PARENT, TURN, 1)
                )
                self.assertIn(
                    "Private clock instructions",
                    self.sent[-1]["params"]["input"][0]["text"],
                )

    def test_created_thread_is_bound_before_turn(self):
        self.wire(opened())

        def bind(target):
            self.assertEqual(target, PARENT)
            self.assertEqual(self.sent[-1]["method"], "thread/start")

        self.assertEqual(self.send(on_open=bind), ("Answer", PARENT, TURN))
        params = self.sent[2]["params"]
        self.assertFalse(params["ephemeral"])
        self.assertFalse(params["allowProviderModelFallback"])
        self.assertFalse(params["useSearchMcp"])
        self.assertNotIn("isolatedDynamicTools", params)
        self.assertNotIn("dynamicTools", params)
        self.assertEqual(params["environments"], [])
        self.assertEqual(self.sent[-1]["params"]["environments"], [])
        self.assertEqual(self.sent[-1]["params"]["threadId"], PARENT)

    def test_resume_checks_latest_completed_turn(self):
        self.wire(opened(), page(CUT))
        self.assertEqual(
            self.send(thread_id=PARENT, last_turn=CUT), ("Answer", PARENT, TURN)
        )
        self.assertEqual(self.sent[2]["method"], "thread/resume")
        self.assertTrue(self.sent[2]["params"]["excludeTurns"])
        self.assertEqual(
            self.sent[3]["params"],
            {
                "threadId": PARENT,
                "sortDirection": "desc",
                "itemsView": "notLoaded",
                "limit": 1,
            },
        )

    def test_fork_targets_exact_boundary_and_only_prompts_the_child(self):
        self.wire(opened(CHILD, PARENT), page(CUT), target=CHILD)
        result = self.send(thread_id=PARENT, last_turn=CUT, fork=True)
        self.assertEqual(result, ("Answer", CHILD, TURN))
        self.assertEqual(self.sent[2]["method"], "thread/fork")
        self.assertEqual(self.sent[2]["params"]["lastTurnId"], CUT)
        self.assertEqual(self.sent[2]["params"]["threadId"], PARENT)
        self.assertEqual(self.sent[3]["params"]["threadId"], CHILD)
        self.assertEqual(self.sent[-1]["params"]["threadId"], CHILD)

    def test_reissued_fork_ids_require_matching_position(self):
        for copied in [page(OTHER), page(OTHER, TURN)]:
            self.wire(
                opened(CHILD, PARENT),
                page(OTHER),
                page(CUT, TURN),
                copied,
                target=CHILD,
            )
            if len(copied["data"]) == 1:
                self.assertEqual(
                    self.send(thread_id=PARENT, last_turn=CUT, fork=True),
                    ("Answer", CHILD, TURN),
                )
            else:
                self.withheld(thread_id=PARENT, last_turn=CUT, fork=True)

    def test_cutoff_requires_complete_metadata_across_pages(self):
        self.wire(
            opened(CHILD, PARENT),
            page(OTHER),
            page(OTHER, cursor="parent-page"),
            page(CUT),
            page(PARENT, cursor="child-page"),
            page(OTHER),
            target=CHILD,
        )
        self.assertEqual(
            self.send(thread_id=PARENT, last_turn=CUT, fork=True),
            ("Answer", CHILD, TURN),
        )
        self.assertEqual(self.sent[5]["params"]["cursor"], "parent-page")
        self.assertEqual(self.sent[7]["params"]["cursor"], "child-page")
        self.wire(
            opened(CHILD, PARENT), page(OTHER), page(CUT, status="failed"), page(OTHER)
        )
        self.withheld(thread_id=PARENT, last_turn=CUT, fork=True)

    def withheld(self, **params):
        bind = Mock()
        with self.assertRaises(Unavailable):
            self.send(on_open=bind, **params)
        bind.assert_not_called()
        self.assertNotIn("test prompt", str(self.sent))

    def test_unconfirmed_boundary_withholds_input(self):
        for recent in (
            page(),
            page(OTHER),
            page(CUT, status="inProgress"),
            page(CUT, status="failed"),
        ):
            self.wire(opened(), recent)
            self.withheld(thread_id=PARENT, last_turn=CUT)
        self.wire(opened(CHILD), page(CUT))
        self.withheld(thread_id=PARENT, last_turn=CUT)
        for target in (opened(PARENT, PARENT), opened(CHILD, OTHER)):
            self.wire(target, page(CUT))
            self.withheld(thread_id=PARENT, last_turn=CUT, fork=True)

    def test_incomplete_reference_cannot_create_thread(self):
        for params in (
            {"fork": True},
            {"fork": "false"},
            {"thread_id": PARENT},
            {"last_turn": CUT},
            {"thread_id": "invalid", "last_turn": CUT},
        ):
            self.wire(opened())
            self.withheld(**params)
            self.assertFalse(self.sent)

    def test_wrong_mode_or_unexpected_instructions(self):
        for override in (
            {"model": "other"},
            {"modelProvider": "other"},
            {"serviceTier": "priority"},
            {"reasoningEffort": "ultra"},
            {"approvalPolicy": "on-request"},
            {"instructionSources": ["unexpected"]},
            {"instructionSources": None},
            {"sandbox": {"type": "readOnly"}},
            {"thread": {"id": PARENT, "ephemeral": False, "forkedFromId": OTHER}},
            {"sandbox": {"type": "readOnly", "networkAccess": True}},
            {"thread": {"id": PARENT, "ephemeral": True}},
        ):
            self.wire(opened(**override))
            self.withheld()

    def test_cancel_during_binding_does_not_send(self):
        self.wire(opened())
        cancel = Mock(side_effect=RuntimeError)
        with self.assertRaises(RuntimeError):
            self.send(on_open=cancel)
        cancel.assert_called_once_with(PARENT)
        self.assertNotIn("test prompt", str(self.sent))
        self.assertEqual(self.sent[-1]["method"], "thread/start")

    def test_tool_disclosed_only_on_completion_rejects_the_answer(self):
        self.wire(opened())
        self.events[-1]["params"]["turn"]["items"] = [{"type": "webSearch"}]
        with self.assertRaises(Unavailable):
            self.send()

    def test_tool_or_reroute_cannot_become_an_answer(self):
        for event in ("item/started", "item/completed", "model/rerouted"):
            self.wire(
                opened(),
                extra=[
                    {
                        "method": event,
                        "params": {
                            "threadId": PARENT,
                            "turnId": TURN,
                            "item": {"type": "webSearch"},
                        },
                    }
                ],
            )
            with self.assertRaises(Unavailable):
                self.send()


if __name__ == "__main__":
    unittest.main()
