"""Private host bridge. The Blood client owns the Codex connection and protocol."""

import json
import select
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BINARY = next(
    (p for p in (ROOT / "relay-codex", ROOT / "build/relay-codex") if p.is_file()), None
)

# The offline picker works without the native provider or a sign-in.
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra")
ASTRA = {"gpt-6.3-astra": "GPT-6.3 Astra", "gpt-6.2-astra": "GPT-6.2 Astra"}


class Unavailable(ValueError):
    def __init__(self):
        super().__init__(
            "Codex did not confirm this model and mode. Check the login and refresh."
        )


@contextmanager
def connect(path, timeout=180):
    yield Client(str(path), timeout)


class Client:
    def __init__(self, path, timeout):
        self.path, self.timeout = path, timeout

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
        if not isinstance(fork, bool) or any(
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
        if not BINARY:
            raise Unavailable()
        header = (
            json.dumps(
                dict(
                    params,
                    path=self.path,
                    mode=mode,
                    timeoutMs=int(self.timeout * 1000),
                )
            ).encode()
            + b"\n"
        )
        if len(header) > 4096:
            raise Unavailable()
        deadline = time.monotonic() + self.timeout
        try:
            proc = subprocess.Popen(
                [BINARY],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={"LANG": "C.UTF-8"},
            )
        except OSError:
            raise Unavailable() from None
        with proc:
            try:
                target = None
                payload = header
                if mode != "models":
                    # The child cannot send the task until the host confirms
                    # the thread and releases the prompt over this same pipe.
                    proc.stdin.write(header)
                    proc.stdin.flush()
                    ready = select.poll()
                    ready.register(proc.stdout, select.POLLIN)
                    if not ready.poll(
                        max(0, int((deadline - time.monotonic()) * 1000))
                    ):
                        raise Unavailable()
                    line = proc.stdout.readline(256)
                    if not line.endswith(b"\n"):
                        raise Unavailable()
                    target = json.loads(line)
                    if not isinstance(target, str) or not target:
                        raise Unavailable()
                    if on_open is not None:
                        on_open(target)
                    payload = prompt.encode()
                    if not 0 < len(payload) <= 1048576:
                        raise Unavailable()
                left = deadline - time.monotonic()
                if left <= 0:
                    raise Unavailable()
                out, _ = proc.communicate(payload, timeout=left)
                if proc.returncode:
                    raise Unavailable()
                result = json.loads(out)
                if target is not None and result["thread"] != target:
                    raise Unavailable()
                return result
            except (
                OSError,
                subprocess.SubprocessError,
                json.JSONDecodeError,
                UnicodeError,
            ):
                raise Unavailable() from None
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
