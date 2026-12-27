"""Model transport tests with scripted app-server messages and disposable state."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import adapters
import codex_rpc
import host


class Providers(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(host, "DB", Path(tmp) / "demo.db"))
        self.enterContext(
            patch.dict(
                os.environ,
                RELAY_CODEX_SOCKET="",
                RELAY_STRATA="mock",
                RELAY_SUBQ_URL="",
            )
        )
        host.init()
        self.ready = host.change(
            {"op": "add", "project": "Sundial", "text": "Test mode selection."}
        )

    def test_default_and_cli(self):
        for key, value in adapters.DEFAULT.items():
            self.assertEqual(self.ready[key], value)
        with self.assertRaises(ValueError):
            host.change(host.cli(["start", "1", "0"]))
        args = ["assign", "1", "0", "openai", "gpt-6.2-astra", "max", "ultrafast"]
        t = host.change(host.cli(args))
        self.assertEqual(t["stage"], "Ready")
        fork = host.change({"op": "fork", "id": 1, "rev": 1, "text": "Keep the mode"})
        for card in (t, fork):
            request = host.engine(op="request", task=card)
            self.assertEqual(
                [request[k] for k in ("model", "effort", "speed")], args[4:]
            )
        with patch.object(host.threading, "Thread") as thread:
            host.change(host.cli(["start", "1", "1", "--confirm-cloud"]))
            thread.assert_called_once()

    def test_legacy_and_peek(self):
        record = {k: v for k, v in self.ready.items() if k not in ("effort", "speed")}
        with host.transaction(True) as c:
            c.execute("UPDATE tasks SET data=? WHERE id=1", (json.dumps(record),))
        self.assertEqual(host.read("/api/board")[0]["effort"], "medium")
        self.assertEqual(
            host.change(host.cli(["note", "1", "0", "Private"]))["effort"], "medium"
        )
        row = host.read("/api/peek")["tasks"][0]
        self.assertEqual(set(row), {"id", "title", "project", "priority", "stage"})

    def test_unsupported_routes(self):
        for invalid in [
            {**adapters.DEFAULT, "speed": "ultrafast"},
            {**adapters.DEFAULT, "effort": "unlisted"},
            {**adapters.LOCAL, "speed": "fast"},
            {"worker": "subq", "model": "old-version"},
        ]:
            with self.assertRaises(ValueError):
                host.change({"op": "assign", "id": 1, "rev": 0, **invalid})
        with patch.dict(os.environ, RELAY_CODEX_SOCKET="/missing/test/socket"):
            models = adapters.catalog()["models"]
            self.assertFalse(any(m["worker"] == "openai" for m in models))
            with self.assertRaises(ValueError):
                host.change(
                    {
                        "op": "start",
                        "id": 1,
                        "rev": 0,
                        "confirm": True,
                        "expectedLive": True,
                    }
                )
        self.assertEqual(host.read("/api/board")[0]["stage"], "Ready")

    def test_stale_tab(self):
        host.change(
            {
                "op": "assign",
                "id": 1,
                "rev": 0,
                "worker": "subq",
                "model": "subq-savant-1.5",
            }
        )
        with (
            patch.dict(os.environ, RELAY_SUBQ_URL="https://example.invalid/"),
            patch.object(host, "completion") as send,
        ):
            for params in [{}, {"expectedLive": False}, {"expectedLive": 1}]:
                with self.assertRaisesRegex(ValueError, "destination"):
                    host.change(
                        {"op": "start", "id": 1, "rev": 1, "confirm": True, **params}
                    )
            send.assert_not_called()


class Protocol(unittest.TestCase):
    def client(self, mode="priority"):
        self.conn = Mock()
        messages = [
            {"id": 1, "result": {"account": {"type": "chatgpt"}}},
            {
                "id": 2,
                "result": {
                    "data": [
                        {
                            "model": "gpt-6.3-astra",
                            "supportedReasoningEfforts": [{"reasoningEffort": "ultra"}],
                            "serviceTiers": [{"id": "priority"}],
                        }
                    ]
                },
            },
            {
                "id": 3,
                "result": {
                    "thread": {"id": "t", "ephemeral": True},
                    "model": "gpt-6.3-astra",
                    "modelProvider": "openai",
                    "approvalPolicy": "never",
                    "sandbox": {"type": "readOnly"},
                    "isolatedDynamicTools": True,
                    "reasoningEffort": "ultra",
                    "serviceTier": mode,
                },
            },
            {"id": 4, "result": {"turn": {"id": "r"}}},
            {
                "method": "item/completed",
                "params": {
                    "threadId": "t",
                    "turnId": "r",
                    "item": {
                        "type": "agentMessage",
                        "phase": "commentary",
                        "text": "Progress",
                    },
                },
            },
            {
                "method": "item/completed",
                "params": {
                    "threadId": "t",
                    "turnId": "r",
                    "item": {
                        "type": "agentMessage",
                        "phase": "final_answer",
                        "text": "Final",
                    },
                },
            },
            {
                "method": "turn/completed",
                "params": {"threadId": "t", "turn": {"id": "r", "status": "completed"}},
            },
        ]
        stream = io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in messages))
        return codex_rpc.Client(self.conn, stream, 3)

    def test_transport(self):
        text = self.client().complete("gpt-6.3-astra", "ultra", "fast", "test input")
        self.assertEqual(text, "Final")
        calls = [
            json.loads(call.args[0])["params"]
            for call in self.conn.sendall.call_args_list
        ]
        self.assertTrue(calls[2]["ephemeral"])
        self.assertFalse(calls[2]["allowProviderModelFallback"])
        self.assertEqual(calls[3]["serviceTierForTurn"], "priority")
        self.assertEqual(calls[3]["effort"], "ultra")

    def test_unconfirmed_mode_withholds_prompt(self):
        for mode, speed in [("default", "fast"), ("priority", "ultrafast")]:
            with self.assertRaises(codex_rpc.Unavailable):
                self.client(mode).complete(
                    "gpt-6.3-astra", "ultra", speed, "private content"
                )
            self.assertNotIn("private content", str(self.conn.sendall.call_args_list))
