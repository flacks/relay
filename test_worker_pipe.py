"""Exercise the private worker protocol with disposable Python children."""

import sqlite3
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import worker_pipe


class Pipe(unittest.TestCase):
    def child(self, body):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = root / "fixture.py"
        script.write_text(
            "import os, sys, time\n"
            "assert sys.argv[1:] == ['drive']\n"
            "assert os.environ['LANG'] == 'C.UTF-8' and 'PATH' not in os.environ\n"
            "read = sys.stdin.buffer.readline\n" + textwrap.dedent(body)
        )
        return worker_pipe.connect(sys.executable, script)

    def test_one_process_for_partial_frames_and_final_exit(self):
        payload = {"text": "été\n🪶" * 60000}
        child = self.child(r"""
            line = read()
            assert line.startswith(r'{"text":"été\n🪶'.encode())
            assert line.endswith(b'"}\n')
            os.write(1, line[:12])
            time.sleep(.01)
            sys.stdout.buffer.write(line[12:])
            sys.stdout.buffer.flush()
            assert read() == b'{}\n'
            print('{"op":"done"}', flush=True)
            assert not read()
        """)
        with (
            child as send,
            patch.object(worker_pipe, "exchange", wraps=worker_pipe.exchange) as spy,
        ):
            self.assertEqual(send(payload), payload)
            self.assertEqual(send({}), {"op": "done"})
            self.assertEqual(spy.call_count, 2)
            proc = spy.call_args_list[0].args[0]
            self.assertIs(proc, spy.call_args.args[0])
            self.assertEqual(proc.returncode, 0)

    def test_caller_failure_allows_worker_cleanup(self):
        child = self.child("""
            read()
            print('{"op":"model"}', flush=True)
            assert not read()
            time.sleep(.03)
        """)
        with (
            patch.object(worker_pipe, "exchange", wraps=worker_pipe.exchange) as spy,
            self.assertRaisesRegex(RuntimeError, "stopped"),
            child as send,
        ):
            send({})
            raise RuntimeError("stopped")
        self.assertEqual(spy.call_args.args[0].returncode, 0)

    def test_limit_includes_newline_in_both_directions(self):
        with patch.object(worker_pipe, "LIMIT", 3):
            with self.child("assert read() == b'{}\\n'; print('{}')") as send:
                self.assertEqual(send({}), {})
            with self.child("assert not read()") as send, self.assertRaises(ValueError):
                send({"x": 0})
            with (
                self.child("read(); print('{ }')") as send,
                self.assertRaises(ValueError),
            ):
                send({})

    def test_bad_responses_are_redacted(self):
        for data in [b"private", b"private\n", b"[]\n", b"{}\n{}\n", b"\xff\n"]:
            child = self.child(f"read(); os.write(1, {data!r})")
            with self.subTest(data=data), child as send:
                with self.assertRaises(ValueError) as caught:
                    send({"text": "private"})
                self.assertNotIn("private", str(caught.exception))

    def test_early_exit_and_failed_final_exit(self):
        for code, error in [
            (3, sqlite3.IntegrityError),
            (75, sqlite3.OperationalError),
            (0, ValueError),
        ]:
            child = self.child(f"read(); sys.exit({code})")
            with self.subTest(code=code), child as send, self.assertRaises(error):
                send({})
        with (
            self.child("""read(); print('{"op":"done"}'); sys.exit(3)""") as send,
            self.assertRaises(sqlite3.IntegrityError),
        ):
            send({})

    def test_timeout_covers_blocked_write_partial_reply_and_exit(self):
        for action in [
            "",
            "read(); os.write(1, b'{')",
            """read(); print('{"op":"done"}', flush=True)""",
        ]:
            trace = patch.object(worker_pipe, "exchange", wraps=worker_pipe.exchange)
            with (
                self.subTest(action=action),
                self.child(action + "\ntime.sleep(10)") as send,
                patch.object(worker_pipe, "TIMEOUT", 0.25),
                trace as spy,
            ):
                start = time.monotonic()
                with self.assertRaises(ValueError):
                    send({"text": "x" * 2_000_000})
                self.assertLess(time.monotonic() - start, 2)
                self.assertIsNotNone(spy.call_args.args[0].returncode)


if __name__ == "__main__":
    unittest.main()
