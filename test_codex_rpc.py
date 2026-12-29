"""Codex wire fixtures. No files, account or running provider required."""

import io
import json
import unittest
from unittest.mock import Mock

from codex_rpc import Client, Unavailable

PARENT, CHILD, CUT, OTHER, TURN = [
    f"00000000-0000-7000-8000-{n:012d}" for n in range(5)
]
MODEL = "gpt-6.3-astra"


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


class SavedTurns(unittest.TestCase):
    def wire(self, *replies, target=PARENT, extra=()):
        catalog = {
            "data": [
                {
                    "model": MODEL,
                    "supportedReasoningEfforts": [{"reasoningEffort": "medium"}],
                }
            ]
        }
        results = [
            {"account": {"type": "chatgpt"}},
            catalog,
            *replies,
            {"turn": {"id": TURN}},
        ]
        messages = [{"id": i + 1, "result": r} for i, r in enumerate(results)]
        messages.extend(extra)
        messages.extend(
            [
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
        )
        stream = io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in messages))
        self.sent = []
        conn = Mock()
        conn.sendall.side_effect = lambda line: self.sent.append(json.loads(line))
        self.client = Client(conn, stream, 3)

    def send(self, **options):
        return self.client.saved_turn(
            MODEL, "medium", "standard", "test prompt", **options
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
        with self.assertRaises(Unavailable):
            self.send(**params)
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
