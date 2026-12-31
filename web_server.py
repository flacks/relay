"""Supervise the native board listeners and their private callback pipes."""

import json
import socket
import subprocess
import threading
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Thread

WORKERS = 4
# Allow for JSON escaping of the largest library edit.
FRAME_LIMIT = 4 * 1024 * 1024
FIELDS = {
    "op": str,
    "path": str,
    "body": str,
    "gzip": bool,
    "mime": str,
    "task_id": int,
    "rev": int,
    "before": int,
    "project": str,
    "oid": str,
}


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    body: bytes
    mime: str = "application/json"
    filename: str = ""
    etag: str = ""
    zipped: bool = False


def _encode(reply):
    if (
        not isinstance(reply, Reply)
        or not isinstance(reply.body, bytes)
        or len(reply.body) > 64 * 1024 * 1024
        or type(reply.status) is not int
        or type(reply.zipped) is not bool
        or not all(isinstance(s, str) for s in (reply.mime, reply.filename, reply.etag))
    ):
        raise ValueError
    header = json.dumps(
        {
            "status": reply.status,
            "length": len(reply.body),
            "mime": reply.mime,
            "filename": reply.filename,
            "etag": reply.etag,
            "zipped": reply.zipped,
        },
        separators=(",", ":"),
    ).encode()
    if len(header) > 4096:
        raise ValueError
    return f"{len(header):08d}".encode() + header, reply.body


def _dispatch(pipe, callback, line):
    frame = json.loads(line.decode())
    if (
        not isinstance(frame, dict)
        or frame.keys() != FIELDS.keys()
        or any(type(frame[k]) is not kind for k, kind in FIELDS.items())
    ):
        raise ValueError
    try:
        header, body = _encode(callback(**frame))
    except Exception:  # noqa: BLE001 - A callback may have committed. Never retry or expose its error.
        header, body = _encode(Reply(500, b'{"error":"Operation unavailable."}'))
    pipe.write(header)
    pipe.write(body)
    pipe.flush()


class _Server:
    def __init__(self, port):
        self.server_port = port
        self.children = []
        self.threads = []
        self.ready = threading.Barrier(WORKERS + 1, timeout=5)
        self.stopped = threading.Event()

    def _run(self, child, callback):
        try:
            with child.stdin, child.stdout:
                if child.stdout.readline(7) != b"ready\n":
                    return
                self.ready.wait()
                while not self.stopped.is_set():
                    line = child.stdout.readline(FRAME_LIMIT)
                    if not line.endswith(b"\n") or self.stopped.is_set():
                        return
                    _dispatch(child.stdin, callback, line)
        except (OSError, ValueError, RecursionError, threading.BrokenBarrierError):
            return
        finally:
            self.stopped.set()
            self.ready.abort()

    def start(self, binary, fd, callback):
        for _ in range(WORKERS):
            child = subprocess.Popen(
                [binary, str(fd), str(self.server_port)],
                pass_fds=(fd,),
                env={"LANG": "C.UTF-8"},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            self.children.append(child)
            thread = Thread(target=self._run, args=(child, callback), daemon=True)
            try:
                thread.start()
            except RuntimeError:
                child.stdin.close()
                child.stdout.close()
                raise
            self.threads.append(thread)
        self.ready.wait()

    def wait(self):
        # A child can exit while its pipe thread is inside a long callback.
        while not self.stopped.wait(0.25):
            if any(child.poll() is not None for child in self.children):
                break
        raise RuntimeError("Board listener stopped.")

    def close(self):
        self.stopped.set()
        self.ready.abort()
        for child in self.children:
            child.terminate()
        deadline = time.monotonic() + 1
        for child in self.children:
            try:
                child.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                child.kill()
        deadline = time.monotonic() + 1
        for child in self.children:
            with suppress(subprocess.TimeoutExpired):
                child.wait(timeout=max(0, deadline - time.monotonic()))
        for thread in self.threads:
            thread.join(timeout=max(0, deadline - time.monotonic()))


@contextmanager
def serve(binary: Path, port: int, callback):
    if binary is None:
        raise RuntimeError("Build relay-web before running the board.")
    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.setblocking(False)
        listener.bind(("127.0.0.1", port))
        listener.listen()
        server = _Server(listener.getsockname()[1])
        try:
            try:
                server.start(binary, listener.fileno(), callback)
            except (OSError, ValueError, threading.BrokenBarrierError):
                raise RuntimeError("Board listener unavailable.") from None
            yield server
        finally:
            server.close()
