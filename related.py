"""Private, optional paraphrase candidates. Only a human can join two reviews."""

import os
import subprocess
import threading

import provider_http

WAKE = threading.Event()


def enabled():
    return bool(os.environ.get("RELAY_EMBED_URL"))


def init(c):
    # No backfill. The queue is also the record of which acceptances opted in.
    c.execute("""CREATE TABLE IF NOT EXISTS related_queue(
        task INTEGER PRIMARY KEY REFERENCES review_corrections(task),
        state TEXT NOT NULL DEFAULT 'checking')""")
    c.execute("""CREATE TABLE IF NOT EXISTS related_pairs(
        older INTEGER REFERENCES related_queue(task), newer INTEGER REFERENCES related_queue(task),
        score INTEGER NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(older,newer))""")


def scores(texts):
    return provider_http.request("embed", texts)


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
