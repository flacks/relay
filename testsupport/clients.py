"""Private request channels to the Blood provider clients."""

import os
import socket
import time
from pathlib import Path

from testsupport import worker_pipe

ROOT = Path(__file__).resolve().parents[1]


def native(name):
    return next((p for p in (ROOT / name, ROOT / "build" / name) if p.is_file()), None)


BRIDGE = native("relay-bridge")
HTTP = native("relay-http")


def _result(reply):
    if reply.get("op") != "done" or "result" not in reply:
        raise ValueError("Incomplete provider response.")
    return reply["result"]


def _call(command, data, env, seconds):
    try:
        if command[0]:
            with worker_pipe.channel(command, env, timeout=seconds) as send:
                return _result(send(data))
    except (OSError, ValueError, TypeError, worker_pipe.Failure):
        pass
    raise ValueError("Provider request failed.")


def request(worker, payload):
    if worker not in ("strata", "subq", "embed", "memory"):
        raise ValueError("Provider client unavailable.")
    url = os.environ.get("RELAY_" + worker.upper() + "_URL")
    if not url:
        raise ValueError("Provider configuration unavailable.")
    env = {"PATH": os.environ.get("PATH", os.defpath)}
    if worker in ("strata", "subq"):
        env["CREDENTIALS_DIRECTORY"] = os.environ.get("CREDENTIALS_DIRECTORY", "")
    return _call(
        [HTTP],
        {"worker": worker, "url": url, "payload": payload},
        env,
        {"embed": 15, "memory": 25}.get(worker, 155),
    )


def matrix(path, action, body):
    if not BRIDGE:
        raise ValueError("Matrix client unavailable.")
    # The paired sender checks the board PID. Inherit only this new,
    # unconnected socket and let Blood validate the request before dialing.
    end = time.monotonic() + 75
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            fd = sock.fileno()
            with worker_pipe.channel(
                [BRIDGE, "matrix", str(fd)], {"LANG": "C.UTF-8"}, pass_fds=(fd,)
            ) as send:
                if send({"action": action, "body": body}) != {"op": "connect"}:
                    raise ValueError()
                sock.settimeout(end - time.monotonic())
                sock.connect(str(path))
                sock.setblocking(False)
                sock.close()
                return _result(
                    send({"connected": True}, timeout=end - time.monotonic())
                )
    except (OSError, ValueError, TypeError, worker_pipe.Failure):
        raise ValueError("Matrix request failed.") from None


class Unavailable(ValueError):
    def __init__(self):
        super().__init__(
            "Codex did not confirm this model and mode. Check the login and refresh."
        )


class Codex:
    def __init__(self, path, timeout=180):
        self.path, self.timeout = str(path), timeout

    def models(self):
        return self._run("models")

    def complete(self, model, effort, speed, prompt, *, on_open=None):
        return self._run(
            "temporary", prompt, on_open, model=model, effort=effort, speed=speed
        )["text"]

    def saved_turn(
        self,
        model,
        effort,
        speed,
        prompt,
        *,
        thread_id=None,
        last_turn=None,
        fork=False,
        on_open=None,
    ):
        if any(
            v is not None and (not isinstance(v, str) or not v)
            for v in (thread_id, last_turn)
        ):
            raise Unavailable()
        result = self._run(
            "saved",
            prompt,
            on_open,
            model=model,
            effort=effort,
            speed=speed,
            threadId=thread_id or "",
            lastTurn=last_turn or "",
            fork=fork,
        )
        return result["text"], result["thread"], result["turn"]

    def _run(self, mode, prompt=None, on_open=None, **params):
        if not BRIDGE:
            raise Unavailable()
        end = time.monotonic() + self.timeout
        params.update(path=self.path, mode=mode, timeoutMs=int(self.timeout * 1000))
        try:
            with worker_pipe.channel([BRIDGE, "codex"], {"LANG": "C.UTF-8"}) as send:
                reply = send(params, timeout=end - time.monotonic())
                if mode == "models":
                    return _result(reply)
                target = reply.get("thread")
                if (
                    reply.get("op") != "opened"
                    or not isinstance(target, str)
                    or not target
                ):
                    raise Unavailable()
                # Cancellation or new guidance here closes the pipe before
                # any prompt bytes can reach the client.
                if on_open is not None:
                    on_open(target)
                result = _result(send({"text": prompt}, timeout=end - time.monotonic()))
                if result["thread"] != target:
                    raise Unavailable()
                return result
        except (OSError, ValueError, TypeError, KeyError, worker_pipe.Failure):
            raise Unavailable() from None
