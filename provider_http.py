"""One private pipe per live Strata, SubQ, memory or embedding request."""

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BINARY = next(
    (p for p in (ROOT / "relay-http", ROOT / "build/relay-http") if p.is_file()), None
)


def request(worker, payload):
    if not BINARY or worker not in ("strata", "subq", "embed", "memory"):
        raise ValueError("Provider client unavailable.")
    url = os.environ.get("RELAY_" + worker.upper() + "_URL")
    if not url:
        raise ValueError("Provider configuration unavailable.")
    env = {"PATH": os.environ.get("PATH", os.defpath)}
    if worker in ("strata", "subq"):
        env["CREDENTIALS_DIRECTORY"] = os.environ.get("CREDENTIALS_DIRECTORY", "")
    try:
        data = json.dumps(
            {"worker": worker, "url": url, "payload": payload},
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
        result = subprocess.run(
            [BINARY],
            input=data,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout={"embed": 15, "memory": 25}.get(worker, 155),
            check=True,
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        # Do not expose provider errors or partial replies through task events.
        raise ValueError("Provider request failed.") from None
