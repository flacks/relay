"""Loopback checks with disposable callbacks and no project or provider access."""

import http.client
import json
import socket
import subprocess
import unittest
from unittest.mock import Mock

import host
import library
import web_server


class BoardServer(unittest.TestCase):
    def setUp(self):
        self.callback = Mock(return_value=web_server.Reply(200, b"{}"))
        self.binary = host.native("relay-web")
        self.assertIsNotNone(self.binary)
        self.server = self.enterContext(web_server.serve(self.binary, 0, self.callback))
        self.port = self.server.server_port

    def post(self, path, data, *origins):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        try:
            conn.putrequest("POST", path)
            conn.putheader("Content-Type", "application/json; charset=UTF-8")
            conn.putheader("X-Relay", "1")
            for origin in origins:
                conn.putheader("Origin", origin)
            conn.putheader("Content-Length", str(len(data)))
            conn.endheaders(data)
            res = conn.getresponse()
            return res.status, res.read()
        finally:
            conn.close()

    def test_matrix_requires_one_origin_and_an_exact_route(self):
        origin = f"http://127.0.0.1:{self.port}"
        for path in host.MATRIX_ROUTES:
            for origins in ((), (origin, origin), (origin, "null")):
                self.assertEqual(self.post(path, b"{}", *origins)[0], 403)
            self.assertEqual(self.post(path + "?a", b"{}", origin)[0], 403)
            self.callback.assert_not_called()
            self.assertEqual(self.post(path, b"{}", origin)[0], 200)
            self.callback.assert_called_once()
            self.callback.reset_mock()

    def test_fragmented_edit_and_binary_response(self):
        raw = json.dumps({"text": "日本語\n" * 10000}, ensure_ascii=False).encode()
        data = raw.ljust(library.EDIT_LIMIT)
        for path in ("/api/action", "/api/library/read", "/api/unknown"):
            self.assertEqual(self.post(path, raw)[0], 400)
        self.callback.assert_not_called()
        binary = bytes(range(256)) * 4097
        self.callback.return_value = web_server.Reply(200, binary, "application/wasm")
        for path in host.EDIT_ROUTES:
            self.assertEqual(self.post(path, data), (200, binary))
            self.callback.assert_called_once_with(
                post=True, target=path, body=data.decode(), gzip=False
            )
            self.callback.reset_mock()

    def test_callback_exception_is_redacted_and_never_retried(self):
        self.callback.side_effect = RuntimeError("private detail")
        status, body = self.post("/api/action", b"{}")
        self.assertEqual(status, 500)
        self.assertNotIn(b"private", body)
        self.callback.assert_called_once()

    def test_only_successful_board_and_peek_assets_get_wasm(self):
        default = (
            "default-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        wasm = default + "; script-src 'self' 'wasm-unsafe-eval'"
        tag = '"board"'
        for path, status, etag, expected in (
            ("/", 200, tag, wasm),
            ("/peek/?project=demo", 200, tag, wasm),
            ("/peek/other.html", 200, tag, default),
            ("/?project=demo", 200, "", default),
            ("/peek/", 404, tag, default),
            ("/", 500, tag, default),
        ):
            with self.subTest(path=path, status=status, etag=etag):
                self.callback.return_value = web_server.Reply(
                    status, b"<html></html>", "text/html", etag=etag
                )
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
                try:
                    conn.request("GET", path, headers={"If-None-Match": tag})
                    with conn.getresponse() as response:
                        code = 304 if status == 200 and etag else status
                        self.assertEqual(response.status, code)
                        self.assertEqual(
                            response.headers["Content-Security-Policy"], expected
                        )
                finally:
                    conn.close()

    def test_child_exits_when_callback_pipe_closes(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            fd = listener.fileno()
            with subprocess.Popen(
                [self.binary, str(fd), str(listener.getsockname()[1])],
                pass_fds=(fd,),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                env={"LANG": "C.UTF-8"},
            ) as child:
                try:
                    output, _ = child.communicate(timeout=4)
                    self.assertEqual(output, b"ready\n")
                    self.assertEqual(child.returncode, 0)
                finally:
                    if child.poll() is None:
                        child.kill()

    def test_child_exit_stops_supervisor(self):
        self.server.children[0].terminate()
        self.assertTrue(self.server.stopped.wait(4))
        with self.assertRaises(RuntimeError):
            self.server.wait()
