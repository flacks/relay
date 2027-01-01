"""Exercise the personal history broker with a disposable stdio app-server."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BROKER = (
    Path(os.getenv("RELAY_NATIVE_DIR", ROOT / "build")).resolve() / "relay-personal"
)
PARENT, OTHER, CHILD, NEW, CUT, UNKNOWN = [
    f"00000000-0000-7000-8000-{n:012d}" for n in range(1, 7)
]
PRIVATE = "fixture-only-hidden-text"
PROMPT = "Check the change on the child only."

# Record requests before replying so even a lost fork response has a trace.
SERVER = r"""
import json
import sys
from pathlib import Path

base = Path(__file__).parent
fixture = json.loads((base / "fixture").read_text())
with (base / "trace").open("a", buffering=1) as trace:
    print(json.dumps({"method": "launch", "params": sys.argv[1:]}), file=trace)
    for line in sys.stdin:
        call = json.loads(line)
        print(json.dumps(call), file=trace)
        method = call["method"]
        if method == "initialized":
            continue
        if method == fixture.get("disconnect"):
            break
        if method == fixture.get("crash"):
            sys.exit(1)
        if method == fixture.get("stall"):
            import time
            time.sleep(30)
        if method == "thread/read":
            result = {"thread": fixture[method][call["params"]["threadId"]]}
        elif method == "thread/turns/list" and call["params"]["threadId"] == fixture["child"]:
            result = {"data": [fixture["tips"].pop(0)], "nextCursor": None}
        elif method == "model/list":
            result = fixture[method].pop(0)
        elif method == fixture.get("error"):
            print(json.dumps({"id": call["id"], "error": {"code": -1, "message": "private"}}), flush=True)
            continue
        else:
            result = fixture[method]
        reply = json.dumps({"id": call["id"], "result": result})
        if method == "turn/start":
            completed = dict(result["turn"], status="completed", items=[])
            reply += "\n" + json.dumps({
                "method": "turn/completed",
                "params": {"threadId": fixture["child"], "turn": completed},
            })
        print(reply, flush=True)
"""


def turn(key, status="completed", user="Check the café", answer="All good"):
    return {
        "id": key,
        "status": status,
        "items": [
            {
                "type": "userMessage",
                "content": [
                    {"type": "text", "text": user},
                    {"type": "localImage", "path": PRIVATE},
                    {"type": "mention", "name": PRIVATE, "path": PRIVATE},
                ],
            },
            {"type": "reasoning", "summary": [PRIVATE], "content": [PRIVATE]},
            {
                "type": "commandExecution",
                "command": PRIVATE,
                "aggregatedOutput": PRIVATE,
            },
            {"type": "agentMessage", "phase": "commentary", "text": PRIVATE},
            {"type": "agentMessage", "phase": "final_answer", "text": answer},
        ],
    }


class Personal(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.codex = self.base / "codex"
        self.codex.write_text(f"#!{sys.executable} -I\n" + SERVER)
        self.codex.chmod(0o700)
        self.cwd = self.base / "project"
        self.second = self.base / "other"
        self.cwd.mkdir()
        self.second.mkdir()
        self.parent = {
            "id": PARENT,
            "name": "Quick check",
            "preview": PRIVATE,
            "cwd": str(self.cwd),
            "path": PRIVATE,
            "updatedAt": 1700000000,
            "status": {"type": "idle"},
            "source": "cli",
            "ephemeral": False,
            "forkedFromId": None,
            "parentThreadId": None,
        }
        self.fixture = {
            "child": CHILD,
            "tips": [{"id": CUT, "status": "completed"}],
            "initialize": {"userAgent": "fixture"},
            "thread/list": {"data": [self.parent], "nextCursor": None},
            "thread/read": {PARENT: self.parent},
            "thread/turns/list": {"data": [turn(NEW), turn(CUT)], "nextCursor": None},
            "thread/fork": {"thread": dict(self.parent, id=CHILD, forkedFromId=PARENT)},
        }

    def ask(self, op, *, send=False, no_ack=False, options=False, **fields):
        (self.base / "fixture").write_text(json.dumps(self.fixture))
        trace = self.base / "trace"
        trace.write_text("")
        args = [self.codex, "Alpha", self.cwd, "Beta", self.second]
        if options:
            args = ["options", self.codex]
        process = subprocess.run(
            [BROKER, *(["send"] if send else []), *args],
            cwd=self.base,
            env={"HOME": str(self.base), "PATH": str(self.base), "LANG": "C.UTF-8"},
            input=json.dumps(dict(op=op, **fields)) + "\n",
            capture_output=True,
            text=True,
            timeout=8 if options else 25,
            check=False,
        )
        self.calls = [json.loads(line) for line in trace.read_text().splitlines()]
        allowed = {"launch", "initialize", "initialized", "thread/list", "thread/read"}
        if op in ("turns", "fork", "tip") or send:
            allowed.add("thread/turns/list")
        if op == "fork":
            allowed.add("thread/fork")
        if send:
            allowed.update(("thread/resume", "turn/start"))
            if "choice" in fields:
                allowed.add("model/list")
        if options:
            allowed = {
                "launch",
                "initialize",
                "initialized",
                "model/list",
                "account/rateLimits/read",
            }
        for call in self.calls:
            if call["method"] != "turn/start":
                self.assertNotIn(PROMPT, json.dumps(call))
        self.assertLessEqual({c["method"] for c in self.calls}, allowed)
        self.assertNotIn(PRIVATE, process.stdout + process.stderr)
        self.assertNotIn(PROMPT, process.stdout + process.stderr)
        self.assertNotIn(str(self.base), process.stdout)
        if no_ack:
            self.assertGreater(process.returncode, 0)
            self.assertEqual(process.stdout, "")
            return
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(len(process.stdout.splitlines()), 1)
        return json.loads(process.stdout)

    def sent(self, method):
        return [c.get("params", {}) for c in self.calls if c["method"] == method]

    def model_pages(self):
        def model(version, speed, hidden=False):
            return {
                "model": version,
                "displayName": PRIVATE,
                "hidden": hidden,
                "supportedReasoningEfforts": [
                    {"reasoningEffort": effort}
                    for effort in ("high", "medium", PRIVATE)
                ],
                "serviceTiers": [{"id": speed}, {"id": PRIVATE}],
            }

        self.fixture["model/list"] = [
            {
                "data": [
                    model("gpt-6.2-astra", "ultrafast"),
                    model(PRIVATE, "priority"),
                    model("gpt-6.3-astra", "ultrafast", True),
                ],
                "nextCursor": "more",
            },
            {"data": [model("gpt-6.3-astra", "priority")], "nextCursor": None},
        ]

    def test_options_returns_only_supported_modes_and_codex_weekly_window(self):
        self.model_pages()
        window = {
            "windowDurationMins": 10080,
            "usedPercent": 29,
            "resetsAt": 1800000000,
        }
        self.fixture["account/rateLimits/read"] = {
            "accountId": PRIVATE,
            "rateLimits": {"limitId": "other", "primary": dict(window, usedPercent=2)},
            "rateLimitsByLimitId": {
                "codex": {
                    "limitId": "codex",
                    "credits": {"balance": PRIVATE},
                    "primary": dict(window, windowDurationMins=300, usedPercent=1),
                    "secondary": window,
                }
            },
        }
        result = self.ask("options", options=True)
        self.assertEqual(
            result,
            {
                "models": [
                    {
                        "model": "gpt-6.3-astra",
                        "label": "GPT-6.3 Astra",
                        "efforts": ["medium", "high"],
                        "speeds": ["standard", "fast"],
                    },
                    {
                        "model": "gpt-6.2-astra",
                        "label": "GPT-6.2 Astra",
                        "efforts": ["medium", "high"],
                        "speeds": ["standard", "ultrafast"],
                    },
                ],
                "weekly": {"available": True, "remaining": 71, "resetsAt": 1800000000},
            },
        )
        query = {"limit": 100, "modelProvider": "openai"}
        self.assertEqual(self.sent("model/list"), [query, dict(query, cursor="more")])
        self.assertEqual(
            self.sent("account/rateLimits/read"), [{"excludeResetCreditDetails": True}]
        )

    def test_options_does_not_guess_a_weekly_window_or_require_quota_for_models(self):
        weekly = {"windowDurationMins": 10080, "usedPercent": 88}
        for snapshot in (
            {"limitId": "other", "primary": weekly},
            {"limitId": "codex", "secondary": {"usedPercent": 1}},
            {"limitId": "codex", "primary": dict(weekly, windowDurationMins=300)},
            {"limitId": "codex", "secondary": dict(weekly, usedPercent=101)},
            {"limitId": "codex", "primary": dict(weekly, resetsAt=1800000000000)},
            None,
        ):
            with self.subTest(snapshot=snapshot):
                self.model_pages()
                if snapshot is None:
                    self.fixture["error"] = "account/rateLimits/read"
                self.fixture["account/rateLimits/read"] = {"rateLimits": snapshot}
                result = self.ask("options", options=True)
                self.assertEqual(len(result["models"]), 2)
                self.assertEqual(
                    result["weekly"],
                    {"available": False, "remaining": 0, "resetsAt": 0},
                )

    def test_options_preserve_verified_models_when_usage_stalls_or_crashes(self):
        for fault in ("crash", "stall"):
            with self.subTest(fault=fault):
                self.model_pages()
                self.fixture[fault] = "account/rateLimits/read"
                result = self.ask("options", options=True)
                del self.fixture[fault]
                self.assertEqual(len(self.sent("account/rateLimits/read")), 1)
                self.assertEqual(len(result["models"]), 2)
                self.assertFalse(result["weekly"]["available"])

    def test_options_does_not_accept_a_partial_catalog_with_a_repeated_cursor(self):
        self.model_pages()
        self.fixture["model/list"][-1]["nextCursor"] = "more"
        self.assertIn("error", self.ask("options", options=True))
        self.assertEqual(len(self.sent("model/list")), 2)
        self.assertFalse(self.sent("account/rateLimits/read"))

    def test_options_channel_cannot_browse_history_and_accepts_no_arguments(self):
        for op, fields in [
            ("list", {}),
            ("options", {"id": CHILD}),
            ("options", {"threadId": CHILD}),
        ]:
            self.assertIn("error", self.ask(op, options=True, **fields))
            self.assertFalse(self.calls)
        self.assertIn("error", self.ask("options"))
        self.assertFalse(self.calls)

    def test_list_labels_exact_directories_and_resolves_fork_origin(self):
        child = dict(self.parent, id=CHILD, name="Child")
        peer = dict(self.parent, id=OTHER, name="Another", cwd=str(self.second))
        outside = dict(
            self.parent, id=UNKNOWN, cwd=str(self.cwd) + "-copy", name=PRIVATE
        )
        self.fixture["thread/list"]["data"].extend([child, peer, outside])
        self.fixture["thread/read"][CHILD] = dict(child, forkedFromId=PARENT)
        self.fixture["thread/read"][OTHER] = dict(peer, forkedFromId=PARENT)
        result = self.ask("list")
        self.assertCountEqual(
            result["threads"],
            [
                {
                    "id": PARENT,
                    "title": "Quick check",
                    "project": "Alpha",
                    "updated": 1700000000,
                    "parent": "",
                },
                {
                    "id": CHILD,
                    "title": "Child",
                    "project": "Alpha",
                    "updated": 1700000000,
                    "parent": PARENT,
                },
                {
                    "id": OTHER,
                    "title": "Another",
                    "project": "Beta",
                    "updated": 1700000000,
                    "parent": "",
                },
            ],
        )
        self.assertFalse(result["more"])
        (args,) = self.sent("launch")
        self.assertEqual(args[0], "app-server")
        disabled = [args[i + 1] for i, arg in enumerate(args) if arg == "--disable"]
        self.assertTrue({"shell_tool", "plugins", "hooks"}.issubset(disabled))
        (listing,) = self.sent("thread/list")
        self.assertCountEqual(listing["cwd"], [str(self.cwd), str(self.second)])
        self.assertIs(listing["archived"], False)
        self.assertIs(listing["useStateDbOnly"], True)
        reads = self.sent("thread/read")
        self.assertCountEqual([r["threadId"] for r in reads], [PARENT, CHILD, OTHER])
        self.assertTrue(all(r["includeTurns"] is False for r in reads))

    def test_turns_expose_only_message_excerpts_in_descending_order(self):
        self.fixture["thread/turns/list"]["data"] = [
            turn(NEW, "interrupted", "桜" * 700, "🌙" * 500),
            turn(CUT),
        ]
        result = self.ask("turns", id=PARENT)
        self.assertEqual(result["id"], PARENT)
        recent, older = result["turns"]
        self.assertEqual(
            older,
            {
                "id": CUT,
                "user": "Check the café",
                "assistant": "All good",
                "completed": True,
            },
        )
        self.assertEqual(recent["id"], NEW)
        self.assertIs(recent["completed"], False)
        for key, start in (("user", "桜"), ("assistant", "🌙")):
            self.assertTrue(recent[key].startswith(start))
            self.assertLessEqual(len(recent[key].encode()), 1500)
        (page,) = self.sent("thread/turns/list")
        self.assertEqual(page["threadId"], PARENT)
        self.assertEqual(page["sortDirection"], "desc")
        self.assertEqual(page["itemsView"], "summary")

    def test_unlisted_thread_cannot_be_opened_by_id(self):
        self.fixture["thread/list"]["data"] = []
        self.assertIn("error", self.ask("fork", id=PARENT, turn=CUT))
        (listing,) = self.sent("thread/list")
        self.assertEqual(listing["includedThreadIds"], [PARENT])
        self.assertFalse(self.sent("thread/read"))
        self.assertFalse(self.sent("thread/turns/list"))
        self.assertFalse(self.sent("thread/fork"))

    def test_recheck_scope_before_loading_turns_or_forking(self):
        for replacement in (
            {"id": OTHER},
            {"cwd": str(self.cwd) + "-copy"},
            {"ephemeral": True},
            {"parentThreadId": OTHER},
        ):
            self.fixture["thread/read"][PARENT] = dict(self.parent, **replacement)
            for op, extra in (("turns", {}), ("fork", {"turn": CUT})):
                with self.subTest(op=op, replacement=replacement):
                    self.assertIn("error", self.ask(op, id=PARENT, **extra))
                    self.assertFalse(self.sent("thread/turns/list"))
                    self.assertFalse(self.sent("thread/fork"))

    def test_only_completed_known_turns_can_be_forked(self):
        self.assertIn("error", self.ask("fork", id=PARENT, turn="latest"))
        self.assertFalse(self.calls)
        for key, state in (
            (UNKNOWN, "completed"),
            (CUT, "inProgress"),
            (CUT, "interrupted"),
            (CUT, "failed"),
        ):
            with self.subTest(key=key, status=state):
                self.fixture["thread/turns/list"]["data"] = [turn(CUT, state)]
                self.assertIn("error", self.ask("fork", id=PARENT, turn=key))
                self.assertFalse(self.sent("thread/fork"))
        self.parent["status"] = {"type": "active"}
        self.fixture["thread/turns/list"]["data"] = [turn(CUT)]
        self.assertIn("error", self.ask("fork", id=PARENT, turn=CUT))
        self.assertFalse(self.sent("thread/fork"))

    def test_fork_uses_the_chosen_older_turn_and_does_not_start_a_run(self):
        self.assertEqual(
            self.ask("fork", id=PARENT, turn=CUT),
            {"id": CHILD, "parent": PARENT, "cutoff": CUT},
        )
        (fork,) = self.sent("thread/fork")
        self.assertEqual(fork["threadId"], PARENT)
        self.assertEqual(fork["lastTurnId"], CUT)
        self.assertEqual(fork["cwd"], str(self.cwd))
        self.assertIs(fork["ephemeral"], False)
        self.assertIs(fork["excludeTurns"], True)
        self.assertIs(fork["useSearchMcp"], False)
        self.assertEqual(fork["sandbox"], "read-only")
        self.assertEqual(fork["approvalPolicy"], "never")
        self.assertEqual(self.sent("thread/turns/list")[-1]["threadId"], CHILD)

    def test_unconfirmed_fork_is_never_retried(self):
        self.fixture["tips"][0]["id"] = NEW
        self.assertIn("error", self.ask("fork", id=PARENT, turn=CUT))
        self.assertEqual(len(self.sent("thread/fork")), 1)
        self.fixture["tips"][0]["id"] = CUT
        for lost in (False, True):
            with self.subTest(lost=lost):
                if lost:
                    self.fixture["disconnect"] = "thread/fork"
                else:
                    self.fixture["thread/fork"]["thread"]["forkedFromId"] = OTHER
                self.assertIn("error", self.ask("fork", id=PARENT, turn=CUT))
                self.assertEqual(len(self.sent("thread/fork")), 1)

    def test_closed_or_missing_app_server_is_not_an_empty_list(self):
        self.fixture["disconnect"] = "thread/list"
        self.assertIn("error", self.ask("list"))
        self.assertEqual(len(self.sent("thread/list")), 1)
        self.codex.unlink()
        self.assertIn("error", self.ask("list"))
        self.assertFalse(self.calls)

    def child_session(self):
        thread = self.fixture["thread/fork"]["thread"]
        self.fixture["thread/list"]["data"].append(thread)
        self.fixture["thread/read"][CHILD] = thread
        self.fixture["tips"].append({"id": CUT, "status": "completed"})
        self.fixture["thread/resume"] = {
            "thread": thread.copy(),
            "model": "gpt-6.3-astra",
            "modelProvider": "openai",
            "reasoningEffort": "medium",
            "serviceTier": "default",
            "approvalPolicy": "never",
            "sandbox": {"type": "readOnly", "networkAccess": False},
        }
        self.fixture["turn/start"] = {"turn": {"id": NEW, "status": "inProgress"}}
        return {"id": CHILD, "parent": PARENT, "cutoff": CUT, "text": PROMPT}

    def test_tip_reads_only_the_current_child_metadata(self):
        self.child_session()
        self.fixture["tips"][0]["id"] = NEW
        self.assertEqual(
            self.ask("tip", id=CHILD),
            {"id": CHILD, "parent": PARENT, "cutoff": NEW},
        )
        (listing,) = self.sent("thread/list")
        self.assertEqual(listing["includedThreadIds"], [CHILD])
        self.assertEqual(
            self.sent("thread/read"), [{"threadId": CHILD, "includeTurns": False}]
        )
        self.assertEqual(
            self.sent("thread/turns/list"),
            [
                {
                    "threadId": CHILD,
                    "itemsView": "notLoaded",
                    "limit": 1,
                    "sortDirection": "desc",
                }
            ],
        )

    def test_tip_requires_a_saved_fork_and_a_completed_latest_turn(self):
        self.child_session()
        for fields in ({"id": "invalid"}, {"id": CHILD, "turn": CUT}):
            self.assertIn("error", self.ask("tip", **fields))
            self.assertFalse(self.calls)
        for key in (UNKNOWN, PARENT):
            self.assertIn("error", self.ask("tip", id=key))
            self.assertFalse(self.sent("thread/turns/list"))
        for fields in ({"status": "inProgress"}, {"error": {"message": PRIVATE}}):
            self.fixture["tips"][0] = {"id": NEW, "status": "completed"} | fields
            self.assertIn("error", self.ask("tip", id=CHILD))
            self.assertEqual(len(self.sent("thread/turns/list")), 1)

    def test_send_validates_explicit_choice_against_current_personal_models(self):
        fields = self.child_session()
        self.model_pages()
        choice = {"model": "gpt-6.2-astra", "effort": "high", "speed": "ultrafast"}
        self.fixture["thread/resume"].update(
            model=choice["model"], reasoningEffort="high", serviceTier="ultrafast"
        )
        self.ask(
            "send", send=True, no_ack=True, choice=dict(choice, speed="fast"), **fields
        )
        self.assertFalse(self.sent("thread/resume"))
        self.assertFalse(self.sent("turn/start"))
        self.assertEqual(
            self.ask("send", send=True, choice=choice, **fields),
            {"id": CHILD, "turn": NEW},
        )
        (resume,) = self.sent("thread/resume")
        self.assertEqual(resume["model"], choice["model"])
        self.assertEqual(resume["serviceTier"], "ultrafast")
        self.assertEqual(resume["config"]["model_reasoning_effort"], "high")
        self.assertEqual(resume["sandbox"], "read-only")
        self.assertEqual(resume["approvalPolicy"], "never")
        (turn,) = self.sent("turn/start")
        self.assertEqual(turn["serviceTierForTurn"], "ultrafast")
        self.assertEqual(turn["effort"], "high")

    def test_send_choice_does_not_allow_other_options_or_a_downgrade(self):
        fields = self.child_session()
        self.model_pages()
        choice = {"model": "gpt-6.3-astra", "effort": "medium", "speed": "fast"}
        self.ask(
            "send",
            send=True,
            no_ack=True,
            choice=dict(choice, sandbox="other"),
            **fields,
        )
        self.assertFalse(self.calls)
        self.ask("send", send=True, no_ack=True, choice=choice, **fields)
        (resume,) = self.sent("thread/resume")
        self.assertEqual(resume["serviceTier"], "priority")
        self.assertFalse(self.sent("turn/start"))

    def test_send_only_on_explicit_channel_after_verifying_child_and_tip_twice(self):
        fields = self.child_session()
        self.assertIn("error", self.ask("send", **fields))
        self.assertFalse(self.calls)
        reply = self.ask("send", send=True, **fields)
        self.assertEqual(reply, {"id": CHILD, "turn": NEW})
        self.assertEqual(
            [c["method"] for c in self.calls],
            [
                "launch",
                "initialize",
                "initialized",
                "thread/list",
                "thread/read",
                "thread/turns/list",
                "thread/resume",
                "thread/turns/list",
                "turn/start",
            ],
        )
        for page in self.sent("thread/turns/list"):
            self.assertEqual(page["threadId"], CHILD)
            self.assertEqual(page["itemsView"], "notLoaded")
            self.assertEqual(page["limit"], 1)
            self.assertEqual(page["sortDirection"], "desc")
        (resume,) = self.sent("thread/resume")
        self.assertEqual(resume["threadId"], CHILD)
        self.assertEqual(resume["model"], "gpt-6.3-astra")
        self.assertEqual(resume["modelProvider"], "openai")
        self.assertEqual(resume["approvalPolicy"], "never")
        self.assertEqual(resume["sandbox"], "read-only")
        self.assertIs(resume["useSearchMcp"], False)
        self.assertEqual(resume["serviceTier"], "default")
        self.assertEqual(resume["config"]["model_reasoning_effort"], "medium")
        (start,) = self.sent("turn/start")
        self.assertEqual(start["threadId"], CHILD)
        self.assertEqual(start["effort"], "medium")
        self.assertEqual(start["serviceTierForTurn"], "default")
        (item,) = start["input"]
        self.assertEqual(item["type"], "text")
        self.assertEqual(item["text"], PROMPT)

    def test_missing_start_acknowledgement_must_not_resend(self):
        fields = self.child_session()
        self.fixture["disconnect"] = "turn/start"
        self.ask("send", send=True, no_ack=True, **fields)
        self.assertEqual(len(self.sent("turn/start")), 1)

    def test_send_rejects_unrelated_child_and_stale_or_incomplete_tip(self):
        fields = self.child_session()
        for override in ({"parent": OTHER}, {"id": PARENT, "parent": OTHER}):
            with self.subTest(override=override):
                self.ask("send", send=True, no_ack=True, **(fields | override))
                self.assertFalse(self.sent("turn/start"))
                self.assertFalse(self.sent("thread/resume"))
        for index in (0, 1):
            for change in ({"id": NEW}, {"status": "inProgress"}):
                with self.subTest(check=index, change=change):
                    self.fixture["tips"] = [
                        {"id": CUT, "status": "completed"} for _ in range(2)
                    ]
                    self.fixture["tips"][index].update(change)
                    self.ask("send", send=True, no_ack=True, **fields)
                    self.assertFalse(self.sent("turn/start"))
                    self.assertEqual(len(self.sent("thread/resume")), index)

    def test_send_never_transmits_text_if_resume_disagrees(self):
        fields = self.child_session()
        reply = self.fixture["thread/resume"]
        thread = reply["thread"]
        for change in (
            {"thread": dict(thread, id=PARENT)},
            {"thread": dict(thread, forkedFromId=OTHER)},
            {"thread": dict(thread, cwd=str(self.second))},
            {"thread": dict(thread, ephemeral=True)},
            {"thread": dict(thread, status={"type": "active"})},
            {"thread": dict(thread, parentThreadId=PARENT)},
            {"thread": dict(thread, attachedToThreadId=OTHER)},
            {"thread": dict(thread, source="exec")},
            {"model": "other"},
            {"modelProvider": "other"},
            {"reasoningEffort": "low"},
            {"serviceTier": "priority"},
            {"approvalPolicy": "on-request"},
            {"sandbox": {"type": "workspaceWrite", "networkAccess": False}},
            {"sandbox": {"type": "readOnly", "networkAccess": True}},
        ):
            with self.subTest(change=change):
                self.fixture["thread/resume"] = reply | change
                self.ask("send", send=True, no_ack=True, **fields)
                self.assertFalse(self.sent("turn/start"))
                self.assertEqual(len(self.sent("thread/resume")), 1)
