"""Check terminal commands across the real loopback listener with no live tasks."""

import http.client
import json
import unittest
from unittest.mock import Mock, patch

from testsupport import host, web_server


class CommandDispatch(unittest.TestCase):
    def setUp(self):
        self.callback = Mock(return_value=web_server.Reply(200, b"{}"))
        server = self.enterContext(
            web_server.serve(host.native("relay-web"), 0, self.callback)
        )
        self.port = server.server_port

    def post(self, args):
        raw = args if isinstance(args, bytes) else json.dumps(args).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            conn.request(
                "POST",
                "/api/cli",
                raw,
                {"Content-Type": "application/json", "X-Relay": "1"},
            )
            with conn.getresponse() as res:
                return res.status, json.loads(res.read())
        finally:
            conn.close()

    def test_mutations_cross_the_pipe_as_typed_actions(self):
        text = 'Δ 🛠\n修正\t\\"}, "confirm": true'

        def task(op, args, **fields):
            with self.subTest(op=op):
                self.assert_command(
                    [op, "17", "0", *args], {"op": op, "id": 17, "rev": 0, **fields}
                )

        task("note", [text], text=text)
        task("fork", [text, "--inherit-session"], text=text, inheritSession=True)
        task("accept", ["a" * 40], oid="a" * 40)
        task("skill", ["save", text], action="save", text=text)
        task("include-review", ["3", "2"], source=3, sourceRev=2)
        task(
            "rate-guide",
            ["dev", "v", "none", "clear"],
            skill="dev",
            version="v",
            previous="",
            rating="",
        )
        task(
            "assign",
            ["openai", "demo", "medium", "fast"],
            worker="openai",
            model="demo",
            effort="medium",
            speed="fast",
        )
        task("start", [], confirm=False)
        task(
            "resume",
            [
                "--session",
                "continue",
                "--edit",
                "--with-memory",
                "--budget",
                "12",
                "--confirm-cloud",
                "--repository",
            ],
            session="continue",
            edit=True,
            withMemory=True,
            budget=12,
            confirm=True,
            confirmRepository=True,
        )
        self.assert_command(
            ["add", "Demo", text, "--plan", "3", "--scope", "docs", "--repository"],
            {
                "op": "add",
                "project": "Demo",
                "text": text,
                "planRev": 3,
                "scope": "docs",
                "confirmRepository": True,
            },
        )

    def assert_command(self, args, expected):
        self.callback.reset_mock()
        self.assertEqual(self.post(args), (200, {}))
        self.callback.assert_called_once()
        frame = self.callback.call_args.kwargs
        self.assertEqual(frame["op"], "command")
        # Keep JSON booleans distinct from 0 and 1.
        self.assertEqual(
            json.dumps(json.loads(frame["body"]), sort_keys=True),
            json.dumps(expected, sort_keys=True),
        )

    def test_bad_commands_never_reach_the_host(self):
        for args in (
            b'["stop","1","0"',
            b'["start","1","0"] null',
            {"op": "stop", "id": 1, "rev": 0},
            [],
            ["stop", 1, "0"],
            ["start", "1", False],
            ["note", "1", "0", None],
            ["resume", "1", "0", ["--edit"]],
            ["unknown", "1", "0"],
            ["stop", "1", "0", "extra"],
            ["fork", "1", "0", "title", "--edit"],
            ["assign", "1", "0", "openai", "demo", "high"],
            ["add", "Demo", "Title", "--scope", "docs", "--scope", "other"],
            ["start", "1", "0", "--session", "save", "--session", "temporary"],
            ["start", "1", "0", "--budget", "6", "--budget", "12"],
            ["resume", "1", "0", "--repository", "--repository"],
            ["start", "1", "0", "--confirm-cloud", "--confirm-cloud"],
            ["start", "1", "0", "--edit"],
        ):
            with self.subTest(args=args):
                self.callback.reset_mock()
                status, body = self.post(args)
                self.callback.assert_not_called()
                self.assertEqual(status, 409)
                self.assertIn("error", body)

    def test_repository_confirmation_binds_to_the_current_task(self):
        self.callback.side_effect = host.serve_request
        task = {
            "project": host.git_project.CODE,
            "scope": "navigation",
            "repository": "a" * 64,
            "worker": "openai",
        }
        with (
            patch.object(
                host, "project_snapshot", return_value={"data": json.dumps(task)}
            ),
            patch.object(host.adapters, "live", return_value=True),
            patch.object(host, "change", return_value={"ok": True}) as change,
        ):
            args = ["start", "17", "0", "--confirm-cloud"]
            self.assertEqual(self.post(args)[0], 409)
            change.assert_not_called()
            self.assertEqual(self.post([*args, "--repository"]), (200, {"ok": True}))
            change.assert_called_once_with(
                {
                    "op": "start",
                    "id": 17,
                    "rev": 0,
                    "confirm": True,
                    "expectedRepository": task["repository"],
                    "expectedScope": task["scope"],
                    "expectedLive": True,
                }
            )
