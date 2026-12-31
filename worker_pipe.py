"""Private synchronous JSON-lines channels to Relay’s Blood processes."""

import json
import os
import select
import subprocess
import time
from contextlib import contextmanager, suppress

LIMIT = 8_000_000
TIMEOUT = 8


class Failure(RuntimeError):
    """A worker exited with a known storage error."""


class Busy(Failure):
    """The board was busy."""


class Rejected(Failure):
    """The worker rejected the transaction."""


def _ready(pipe, event, deadline):
    poll = select.poll()
    poll.register(pipe, event)
    left = deadline - time.monotonic()
    if left <= 0 or not poll.poll(left * 1000):
        raise TimeoutError


def _reply(proc, payload, deadline):
    if not isinstance(payload, dict):
        raise TypeError
    text = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    pending = memoryview((text + "\n").encode())
    if len(pending) > LIMIT:
        raise ValueError
    while pending:
        _ready(proc.stdin, select.POLLOUT, deadline)
        count = proc.stdin.write(pending)
        if count:
            pending = pending[count:]

    data = bytearray()
    while len(data) < LIMIT:
        _ready(proc.stdout, select.POLLIN, deadline)
        chunk = proc.stdout.read(min(65536, LIMIT - len(data)))
        if chunk is None:  # Nonblocking pipe temporarily empty.
            continue
        if not chunk:
            break
        data.extend(chunk)
        end = chunk.find(b"\n")
        if end >= 0:
            if end != len(chunk) - 1:
                break
            reply = json.loads(data.decode())
            if isinstance(reply, dict) and time.monotonic() <= deadline:
                return reply
            break
    raise ValueError


def _finish(proc, deadline):
    # EOF lets the worker finish an outstanding transaction before exiting.
    proc.stdin.close()
    try:
        code = proc.wait(timeout=max(0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise ValueError("Worker timed out.") from None
    if code == 75:
        raise Busy("Worker database busy.") from None
    if code == 3:
        raise Rejected("Worker transaction rejected.") from None
    if code:
        raise ValueError("Worker stopped.") from None


def exchange(proc, payload, timeout=None):
    # A zero remaining provider budget must expire before the next write.
    deadline = time.monotonic() + (TIMEOUT if timeout is None else timeout)
    try:
        reply = _reply(proc, payload, deadline)
    except (OSError, ValueError, TypeError, RecursionError):
        # The write may already have committed. Retire this pipe, never replay.
        proc.stdout.close()
        _finish(proc, deadline)
        raise ValueError("Invalid worker exchange.") from None
    if reply.get("op") == "done":
        _finish(proc, deadline)
        if proc.stdout.read(1):
            raise ValueError("Unexpected worker output.")
    return reply


def connect(worker, database, git_env=None):
    # Only the run driver needs Git. Callers supply the same restricted
    # environment as the detached checkout helper, never the parent environ.
    return channel([worker, database, "drive"], git_env or {"LANG": "C.UTF-8"})


@contextmanager
def channel(command, env, *, timeout=None, unavailable=ValueError, pass_fds=()):
    try:
        proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            pass_fds=pass_fds,
            bufsize=0,
        )
    except OSError:
        raise unavailable("Worker unavailable.") from None
    with proc:
        try:
            os.set_blocking(proc.stdin.fileno(), False)
            os.set_blocking(proc.stdout.fileno(), False)

            def send(payload, *, timeout=timeout):
                if timeout is None:
                    return exchange(proc, payload)
                return exchange(proc, payload, timeout)

            yield send
        finally:
            # A stopped run or failed model call can end between exchanges.
            if proc.poll() is None:
                with suppress(ValueError, Failure):
                    _finish(
                        proc,
                        time.monotonic() + (TIMEOUT if timeout is None else timeout),
                    )
