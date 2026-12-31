"""Exercise the host's actual callback transport with disposable child processes."""

import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parent / "native" / "host"
LIMIT = 8_000_000
DONE = b'{"op":"done"}\n'

# Compile only the channel, its ordinary JSON helpers and a small probe.
# The installed host accepts neither commands nor caller-selected deadlines.
PROBE = r"""namespace web

struct Settings { db: str, root: str, state: str }
struct Problem { message: str, status: u16 = 409 }
fn invalid(message: str) -> Problem { Problem { message: message.clone() } }
fn unavailable() -> Problem { invalid("Unavailable") }

fn exchange() needs { std.sys.Env, std.sys.Fs, std.sys.Process, std.sys.Clock } fails { Problem } {
    let args = std.os.args()
    let raw = std.sys.Fs.read_regular_bounded_nofollow(args[2],9000000) catch { _ => fail unavailable() }
    let data = raw.to_str() catch { _ => fail unavailable() }
    let request = parse(data)?
    let seconds = std.num.parse_u64(args[3]) catch { _ => fail unavailable() }
    let child = launch(args[0],["-I","-B",args[1].clone()],[],12)?
    let reply = talk_within(mut child,request,seconds) catch { e => { child.abort(); fail e } }
    if field(reply,"op") == "roundtrip" && reply == request {
        reply = talk(mut child,obj([])) catch { e => { child.abort(); fail e } }
    }
    if field(reply,"op") != "done" {
        child.abort()
        fail unavailable()
    }
    finish(move child)?
}

pub fn main() -> u8 {
    provide { std.sys.SystemEnv, std.sys.SystemFs, std.sys.SystemProcess, std.sys.Clock.Live } {
        exchange() catch { _ => return 3 }
        0
    }
}
"""


@unittest.skipUnless(
    shutil.which("blood"), "Blood compiler needed for the channel probe"
)
class NativeChannel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        for name in ("channel.blood", "json.blood"):
            shutil.copyfile(HOST / name, cls.root / name)
        (cls.root / "package.blood").write_text(
            'Package { name: "web", src: ".", entry: "web.main", ffi: Ffi {} }\n'
        )
        (cls.root / "probe.blood").write_text(PROBE)
        cls.probe = cls.root / "probe"
        subprocess.run(
            ["blood", "build", "--release", "-o", cls.probe],
            cwd=cls.root,
            check=True,
            timeout=90,
            stdout=subprocess.DEVNULL,
        )

    def child(self, body, *, payload=None, timeout=8, success=False):
        script = self.root / "child.py"
        script.write_text(
            "import os, sys, time\nread = sys.stdin.buffer.readline\n"
            + textwrap.dedent(body)
        )
        request = self.root / "payload.json"
        request.write_text(
            json.dumps(
                {} if payload is None else payload,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        start = time.monotonic()
        run = subprocess.run(
            [self.probe, sys.executable, script, request, str(timeout)],
            cwd=self.root,
            env={},
            check=False,
            timeout=timeout + 4,
            capture_output=True,
        )
        elapsed = time.monotonic() - start
        self.assertEqual(run.returncode, 0 if success else 3, run.stderr[:400])
        self.assertEqual((run.stdout, run.stderr), (b"", b""))
        return elapsed

    def test_partial_utf8_callback_and_final_exit(self):
        self.child(
            r"""
            time.sleep(.03)
            first = read()
            assert first.startswith('{"op":"roundtrip","text":"été'.encode())
            cut = first.index('é'.encode()) + 1
            os.write(1, first[:cut])
            time.sleep(.01)
            sys.stdout.buffer.write(first[cut:])
            sys.stdout.buffer.flush()
            assert read() == b'{}\n'
            print('{"op":"done"}', flush=True)
            assert not read()
        """,
            payload={"op": "roundtrip", "text": "été\n🪶" * 60000},
            success=True,
        )

    def test_limit_includes_the_terminating_linefeed(self):
        empty = b'{"op":"done","text":""}\n'
        exact = {"op": "done", "text": "a" * (LIMIT - len(empty))}
        echo = "sys.stdout.buffer.write(read())"
        self.child(echo, payload=exact, success=True)
        # A small response could succeed only if an oversized write was sent.
        self.child(
            'read(); print(\'{"op":"done"}\')',
            payload={**exact, "text": exact["text"] + "b"},
        )
        self.child(
            f"read(); sys.stdout.buffer.write({DONE[:-1]!r} + b' ' * {LIMIT - len(DONE) + 1} + b'\\n')"
        )

    def test_terminal_reply_requires_eof_and_success(self):
        for data in (
            b"private",
            b"private\n",
            b"[]\n",
            b"\xff\n",
            DONE[:-1],
            DONE + b"\n",
            DONE + DONE,
        ):
            with self.subTest(data=data):
                self.child(f"read(); os.write(1,{data!r})")
        for status in (3, 75):
            with self.subTest(status=status):
                self.child(f"read(); os.write(1,{DONE!r}); sys.exit({status})")
        self.child(f"read(); os.write(1,{DONE!r}); read(); os.write(1,b'extra')")
        self.child(f"read(); os.write(1,{DONE!r})", timeout=0)

    def test_one_budget_for_backpressure_fragments_and_exit(self):
        blocked = "time.sleep(8)"
        slow = f"read(); time.sleep(.65); os.write(1,b'{{'); time.sleep(.65); os.write(1,{DONE[1:]!r})"
        late = f"read(); os.write(1,{DONE!r}); read(); os.close(1); time.sleep(8)"
        for script in (blocked, slow, late):
            with self.subTest(script=script):
                elapsed = self.child(script, payload={"text": "a" * 300000}, timeout=1)
                self.assertGreaterEqual(elapsed, 0.9)
                self.assertLess(elapsed, 4)
