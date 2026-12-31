"""Exercise Relay's MCP stdio server with a disposable curl stand-in."""

import json
import os
import select
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CLI = Path(os.getenv("RELAY_NATIVE_DIR", ROOT)).resolve() / "relay"
PROJECT = "Relay code"
PEEK = "http://127.0.0.1:8492/api/peek"
HANDOFF = "http://127.0.0.1:8492/api/handoff?project=Relay%20code"
TERMINAL = "http://127.0.0.1:8492/api/terminal"
ENABLED = (PROJECT, "--tasks")
TASKS = "relay_open_tasks"
SUMMARY = "relay_handoff"
HIDDEN = "fixture-private-text"

CURL = r"""
import hashlib
import json
import re
import sys
from pathlib import Path

base = Path(__file__).parent
body, status, code = json.loads((base / "board").read_text()).get(sys.argv[-1], ("", "503", 0))
record = {"args": sys.argv[1:]}
if sys.argv[-1].endswith("/api/terminal"):
    payload = json.loads(sys.stdin.buffer.read())
    owner = payload.pop("owner")
    assert re.fullmatch("[0-9a-f]{64}", owner)
    assert not any(owner in arg or payload.get("text", "fixture-private-text") in arg for arg in sys.argv)
    # Only a temporary equality marker, never the claim itself.
    record["session"] = hashlib.sha256(owner.encode()).hexdigest()
    record["payload"] = payload
    body = body.replace("$OWNER", owner)
with (base / "requests").open("a") as log:
    print(json.dumps(record), file=log)
sys.stdout.write(body + status)
sys.exit(code)
"""


STATUS = {
    "id": 9,
    "project": PROJECT,
    "title": "Review the readme",
    "rev": 1,
    "stage": "Working",
    "claimed": True,
    "mine": True,
    "brief": "Phase 1",
    "direction": "Check the example first",
    "progress": "Running checks",
    "sourceRev": "a" * 40,
}


def rpc(key, method, **params):
    return {"jsonrpc": "2.0", "id": key, "method": method, "params": params}


def call(key, name, **arguments):
    return rpc(key, "tools/call", name=name, arguments=arguments)


INIT = rpc(
    1,
    "initialize",
    protocolVersion="2025-06-18",
    capabilities={},
    clientInfo={"name": "fixture", "version": "1"},
)
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}


class MCP(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        curl = self.root / "curl"
        curl.write_text(f"#!{sys.executable} -I\n" + CURL)
        curl.chmod(0o700)
        self.board = {}

    def exchange(self, *messages, projects=(PROJECT,), split=False):
        (self.root / "board").write_text(json.dumps(self.board))
        log = self.root / "requests"
        log.write_text("")
        stream = b"".join(json.dumps(m).encode() + b"\n" for m in messages)
        with subprocess.Popen(
            [CLI, "mcp", *projects],
            cwd=self.root,
            env={"PATH": str(self.root), "HOME": str(self.root), "LANG": "C.UTF-8"},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as child:
            first = b""
            try:
                if split:
                    # End a pipe write partway through the second request.
                    cut = stream.index(b"\n") + 7
                    child.stdin.write(stream[:cut])
                    child.stdin.flush()
                    self.assertTrue(select.select([child.stdout], [], [], 5)[0])
                    first = os.read(child.stdout.fileno(), 4096)
                    self.assertIn(b"\n", first)
                    stream = stream[cut:]
                out, err = child.communicate(stream, timeout=10)
            finally:
                if child.poll() is None:
                    child.kill()
        out = first + out
        self.assertNotIn(HIDDEN.encode(), out + err)
        if projects == ENABLED:
            self.assertEqual(err, b"")
        self.urls = []
        self.posts = []
        self.sessions = []
        for line in log.read_text().splitlines():
            record = json.loads(line)
            args = record["args"]
            self.assertEqual(args[0:3], ["-q", "--noproxy", "*"])
            self.assertIn("X-Relay: 1", args)
            self.assertIn("%{response_code}", args)
            if args[-1] == TERMINAL:
                self.assertEqual(projects, ENABLED)
                self.assertIn("Origin: http://127.0.0.1:8492", args)
                self.assertIn("Content-Type: application/json", args)
                self.assertEqual(args[args.index("--data-binary") + 1], "@-")
                self.posts.append(record["payload"])
                self.sessions.append(record["session"])
            else:
                self.assertIn(args[-1], (PEEK, HANDOFF))
                self.assertFalse(
                    any(
                        a.startswith(("--data", "--request", "-X", "-d", "-F"))
                        for a in args
                    )
                )
            self.urls.append(args[-1])
        if projects not in ((PROJECT,), ENABLED):
            self.assertNotEqual(child.returncode, 0)
            self.assertEqual(out, b"")
            self.assertFalse(self.urls)
            return
        self.assertEqual(child.returncode, 0, err)
        replies = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(
            [m["id"] for m in replies], [m["id"] for m in messages if "id" in m]
        )
        self.assertTrue(all(m["jsonrpc"] == "2.0" for m in replies))
        return replies

    def test_fragmented_handshake_discovery_fallback_and_tools(self):
        discovery, hello, tools, pong = self.exchange(
            rpc("discover", "server/discover"),
            INIT,
            READY,
            rpc(2, "tools/list"),
            rpc(3, "ping"),
            split=True,
        )
        self.assertEqual(discovery["error"]["code"], -32601)
        self.assertEqual(hello["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", hello["result"]["capabilities"])
        self.assertEqual(pong["result"], {})
        catalog = tools["result"]["tools"]
        self.assertCountEqual([t["name"] for t in catalog], [TASKS, SUMMARY])
        for tool in catalog:
            schema = tool["inputSchema"]
            self.assertEqual(schema["type"], "object")
            self.assertFalse(schema.get("properties"))
            self.assertIs(schema["additionalProperties"], False)
            self.assertIs(tool["annotations"]["readOnlyHint"], True)
            self.assertIs(tool["annotations"]["destructiveHint"], False)
        self.assertFalse(self.urls)

    def test_tool_reads_require_initialization_and_a_request_id(self):
        notice = call(4, SUMMARY)
        del notice["id"]
        early, _, waiting, pong = self.exchange(
            call(0, SUMMARY), INIT, call(2, TASKS), READY, notice, rpc(3, "ping")
        )
        for reply in (early, waiting):
            self.assertEqual(reply["error"]["code"], -32002)
        self.assertEqual(pong["result"], {})
        self.assertFalse(self.urls)

    def test_required_project_and_invalid_tools_do_not_read_the_board(self):
        for args in ((), ("",), ("one", "two"), ("../project",)):
            with self.subTest(args=args):
                self.exchange(INIT, READY, call(2, TASKS), projects=args)
        _, *failures = self.exchange(
            INIT,
            READY,
            call(2, "relay_start"),
            call(3, SUMMARY, project="Other"),
            call(4, TASKS, limit=100),
            rpc(5, "tools/call", name=TASKS, arguments=[]),
        )
        for reply in failures:
            self.assertEqual(reply["error"]["code"], -32602)
        self.assertFalse(self.urls)

    def content(self, reply):
        result = reply["result"]
        self.assertIs(result["isError"], False)
        (block,) = result["content"]
        self.assertEqual(block["type"], "text")
        self.assertEqual(json.loads(block["text"]), result["structuredContent"])
        return result["structuredContent"]

    def test_exact_project_and_priority_before_limit_and_only_selected_fields(self):
        tasks = [
            {"id": i, "title": f"Review {i}", "stage": "Ready", "priority": i == 21}
            for i in range(1, 22)
        ]
        rows = [
            dict(tasks[0], id=91, project=PROJECT + " extension", title=HIDDEN),
            dict(tasks[0], id=92, project=PROJECT.lower(), title=HIDDEN),
            dict(tasks[0], id=93, project=PROJECT, stage="Done", title=HIDDEN),
            *(dict(row, project=PROJECT, notes=HIDDEN) for row in tasks),
        ]
        packet = {
            "project": PROJECT,
            "text": "Checkpoint #7 · Keep the café label.",
            "sources": [
                {"id": 7, "kind": "Checkpoint", "title": "Label", "revision": "a" * 40}
            ],
        }
        self.board[PEEK] = (json.dumps({"tasks": rows}), "200", 0)
        raw = dict(
            packet, version="b" * 64, sources=[dict(packet["sources"][0], log=HIDDEN)]
        )
        self.board[HANDOFF] = (json.dumps(raw), "200", 0)
        _, open_tasks, handoff = self.exchange(
            INIT, READY, call(2, TASKS), call("next", SUMMARY)
        )
        self.assertEqual(self.urls, [PEEK, HANDOFF])
        self.assertEqual(
            self.content(open_tasks),
            {"project": PROJECT, "tasks": [tasks[-1], *tasks[:19]], "more": True},
        )
        self.assertEqual(self.content(handoff), packet)

    def test_empty_board_and_omitted_arguments_are_valid(self):
        self.board[PEEK] = ('{"tasks":[]}', "200", 0)
        _, reply = self.exchange(INIT, READY, rpc(2, "tools/call", name=TASKS))
        self.assertEqual(self.urls, [PEEK])
        self.assertEqual(
            self.content(reply), {"project": PROJECT, "tasks": [], "more": False}
        )

    def test_wrong_handoff_and_bad_board_replies_are_private_tool_errors(self):
        mismatch = {
            "project": "Other",
            "text": HIDDEN,
            "sources": [],
            "version": "b" * 64,
        }
        for tool, url, body, status, code in (
            (SUMMARY, HANDOFF, json.dumps(mismatch), "200", 0),
            (TASKS, PEEK, HIDDEN, "200", 0),
            (TASKS, PEEK, '{"tasks":[{"id":1}]}', "200", 0),
            (TASKS, PEEK, '{"tasks":[]}', "503", 0),
            (TASKS, PEEK, '{"tasks":[]}', "200", 22),
        ):
            with self.subTest(tool=tool, body=body, status=status, code=code):
                self.board[url] = (body, status, code)
                _, reply, pong = self.exchange(
                    INIT, READY, call(2, tool), rpc(3, "ping")
                )
                self.assertEqual(self.urls, [url])
                self.assertIs(reply["result"]["isError"], True)
                self.assertNotIn("structuredContent", reply["result"])
                self.assertEqual(pong["result"], {})

    def test_task_tools_are_opt_in_and_only_read_tools_advertise_read_only(self):
        for bad in (("--tasks",), ("--tasks", PROJECT), (PROJECT, "--tasks", "owner")):
            self.exchange(INIT, READY, rpc(2, "tools/list"), projects=bad)
        _, *rejected = self.exchange(
            INIT,
            READY,
            call(2, "relay_claim", id=9, rev=0),
            call(3, "relay_task", id=9),
        )
        self.assertTrue(all(r["error"]["code"] == -32602 for r in rejected))
        self.assertFalse(self.urls)
        _, reply = self.exchange(INIT, READY, rpc(2, "tools/list"), projects=ENABLED)
        tools = {t["name"]: t for t in reply["result"]["tools"]}
        self.assertEqual(
            set(tools),
            {
                TASKS,
                SUMMARY,
                "relay_task",
                "relay_claim",
                "relay_checkpoint",
                "relay_request_help",
                "relay_submit_review",
                "relay_release",
            },
        )
        for name, tool in tools.items():
            read = name in (TASKS, SUMMARY, "relay_task")
            self.assertIs(tool["annotations"]["readOnlyHint"], read)
            self.assertIs(tool["annotations"]["idempotentHint"], read)
            if name in ("relay_request_help", "relay_submit_review"):
                self.assertIn("Matrix", tool["description"])
            schema = tool["inputSchema"]
            required = set() if name in (TASKS, SUMMARY) else {"id"}
            if not read:
                required.add("rev")
            if name in (
                "relay_checkpoint",
                "relay_request_help",
                "relay_submit_review",
            ):
                required.add("text")
            self.assertEqual(set(schema["properties"]), required)
            self.assertEqual(set(schema.get("required", [])), required)
            self.assertFalse(schema["additionalProperties"])
        self.assertFalse(self.urls)

    def test_each_call_is_one_scoped_post_with_a_private_per_process_owner(self):
        reply = dict(STATUS, owner="$OWNER", logs=HIDDEN, files=[HIDDEN])
        self.board[TERMINAL] = (json.dumps(reply), "200", 0)
        steps = [
            ("task", "status", {}),
            ("claim", "claim", {"rev": 0}),
            ("checkpoint", "checkpoint", {"rev": 1, "text": "é" * 1000}),
            ("request_help", "help", {"rev": 2, "text": "Please check the screen."}),
            (
                "submit_review",
                "review",
                {"rev": 3, "text": "Ready.\nTwo checks passed."},
            ),
            ("release", "release", {"rev": 4}),
        ]
        calls = [
            call(i, "relay_" + name, id=9, **args)
            for i, (name, _, args) in enumerate(steps, 2)
        ]
        _, *results = self.exchange(INIT, READY, *calls, projects=ENABLED, split=True)
        for message in results:
            self.assertEqual(self.content(message), STATUS)
        self.assertEqual(self.urls, [TERMINAL] * len(steps))
        self.assertEqual(
            self.posts,
            [dict(op=op, id=9, project=PROJECT, **args) for _, op, args in steps],
        )
        self.assertEqual(len(set(self.sessions)), 1)
        previous = self.sessions[0]
        self.exchange(INIT, READY, calls[0], projects=ENABLED)
        self.assertNotEqual(previous, self.sessions[0])

    def test_invalid_or_unacknowledged_task_calls_never_contact_relay(self):
        notice = call(8, "relay_claim", id=9, rev=0)
        del notice["id"]
        bad = [
            call(2, "relay_task", id=9, rev=0),
            call(3, "relay_task", id=9, project="Other"),
            call(4, "relay_claim", id=9, owner="a" * 64, rev=1),
            call(5, "relay_release", id=9, rev=2, text="extra"),
            call(6, "relay_claim", id=9),
            call(7, "relay_submit_review", id=9, rev=0),
        ]
        bad += [
            call(i, "relay_checkpoint", id=9, rev=0, text=text)
            for i, text in enumerate(("", "  ", "\0", 3, "é" * 1000 + "!"), 10)
        ]
        bad += [
            call(i, "relay_release", id=task, rev=rev)
            for i, (task, rev) in enumerate(
                ((0, 1), (-1, 0), (True, 0), (9, -1), (9, 0.5), (9, "0")), 20
            )
        ]
        _, *denied = self.exchange(INIT, READY, notice, *bad, projects=ENABLED)
        self.assertTrue(all(r["error"]["code"] == -32602 for r in denied))
        self.assertFalse(self.urls)

    def test_failed_task_updates_are_not_retried_or_disclosed(self):
        for response, status, code in (
            ({"error": HIDDEN}, "409", 0),
            (dict(STATUS, title=HIDDEN), "200", 7),
            (dict(STATUS, project="Other", title=HIDDEN), "200", 0),
            (dict(STATUS, id=10, title=HIDDEN), "200", 0),
            (dict(STATUS, direction="$OWNER"), "200", 0),
            (dict(STATUS, progress=HIDDEN), "302", 0),
            ({"title": HIDDEN}, "200", 0),
        ):
            with self.subTest(status=status, code=code):
                self.board[TERMINAL] = (json.dumps(response), status, code)
                _, failed, pong = self.exchange(
                    INIT,
                    READY,
                    call(2, "relay_claim", id=9, rev=0),
                    rpc(3, "ping"),
                    projects=ENABLED,
                )
                self.assertEqual(self.urls, [TERMINAL])
                self.assertEqual(pong["result"], {})
                self.assertTrue(failed["result"]["isError"])
                self.assertNotIn("structuredContent", failed["result"])
                if status == "409":
                    self.assertIn("relay_task", failed["result"]["content"][0]["text"])
