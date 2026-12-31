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
TASKS = "relay_open_tasks"
SUMMARY = "relay_handoff"
HIDDEN = "fixture-private-text"

CURL = r"""
import json
import sys
from pathlib import Path

base = Path(__file__).parent
with (base / "requests").open("a") as log:
    print(json.dumps(sys.argv[1:]), file=log)
body, status, code = json.loads((base / "board").read_text())[sys.argv[-1]]
sys.stdout.write(body + status)
sys.exit(code)
"""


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
        self.urls = []
        for line in log.read_text().splitlines():
            args = json.loads(line)
            self.assertEqual(args[0:3], ["-q", "--noproxy", "*"])
            self.assertIn(args[-1], (PEEK, HANDOFF))
            self.assertIn("X-Relay: 1", args)
            self.assertIn("%{response_code}", args)
            self.assertFalse(
                any(
                    a.startswith(("--data", "--request", "-X", "-d", "-F"))
                    for a in args
                )
            )
            self.urls.append(args[-1])
        if projects != (PROJECT,):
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
