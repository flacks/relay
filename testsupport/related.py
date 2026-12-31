"""Private, optional paraphrase candidates. Only a human can join two reviews."""

import os
import subprocess
import threading

from testsupport import clients

WAKE = threading.Event()


def enabled():
    return bool(os.environ.get("RELAY_EMBED_URL"))


def scores(texts):
    return clients.request("embed", texts)


def drain(worker):
    while enabled():
        batch = worker({"op": "next"})
        if not batch["task"]:
            return
        result = {
            "op": "finish",
            "task": batch["task"],
            "pairs": [],
            "unavailable": False,
        }
        if batch["texts"]:
            try:
                values = scores(batch["texts"])
                result["pairs"] = [
                    {"older": older, "score": score, "reason": why}
                    for older, score, why in zip(
                        batch["ids"][1:], values, batch["reasons"], strict=True
                    )
                ]
            except Exception:  # noqa: BLE001 - optional inference must not interrupt acceptance
                result["unavailable"] = True
        worker(result)


def start(request):
    if enabled():

        def worker():
            while True:
                WAKE.clear()
                try:
                    drain(request)
                except (OSError, ValueError, subprocess.SubprocessError):
                    # The durable head remains pending if the reader was busy.
                    WAKE.wait(5)
                    continue
                WAKE.wait()

        threading.Thread(target=worker, daemon=True).start()
