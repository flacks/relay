"""Run the optional Chromium smoke test entirely against a throwaway HTTP server."""

import json
import os
import subprocess
import tempfile
import threading
from pathlib import Path

import host
from test_git_review import replay

os.environ["RELAY_STRATA"] = "mock"
for key in ("RELAY_CODEX_SOCKET", "RELAY_SUBQ_URL"):
    os.environ.pop(key, None)
with tempfile.TemporaryDirectory() as tmp:
    host.DB = Path(tmp) / "state.sqlite3"
    host.init(seed=True)
    host.LIBRARY = host.library.Library(
        {
            "revision": "a" * 40,
            "files": [
                {
                    "path": "testing/clock/SKILL.md",
                    "text": "---\nname: clock\ndescription: Test boundary dates.\n---\n"
                    "# Clock\n\nUse a fixed timer. See [Rollover guide](references/rollover.md).\n",
                },
                {
                    "path": "testing/clock/references/rollover.md",
                    "text": '# Rollover guide\n\nKeep <em id="example">leapday</em> literal.\n'
                    + "x" * 168
                    + "\n",
                },
                {
                    "path": "writing/notes/SKILL.md",
                    "text": "---\nname: notes\ndescription: Record decisions.\n---\n# Notes\n",
                },
            ],
        }
    )
    if os.environ.get("RELAY_TEST_SOURCE"):
        host.SOURCE = host.load_source(Path(os.environ["RELAY_TEST_SOURCE"]))
    with host.transaction(True) as c:
        t = host.task(c, 1)
        t = host.apply(c, t, "start")["task"]
        host.apply(
            c, t, "answer", text=json.dumps({"action": "finish", "summary": "Ready."})
        )
        host.apply(c, t, "passed", text="Demo.")
        host.suggest(c, t, "Fit small screens.")
        archived = host.new(c, "Fieldnotes", "Archived discussion")
        host.event(c, archived["id"], "user", "earliest decision")
        for i in range(78):
            host.event(c, archived["id"], "assistant", "Sample text " + str(i))
    cadence = host.change(
        {"op": "add", "project": "Cadence", "text": "Fix the 25-minute focus timer"}
    )
    replay(cadence["id"])
    if os.environ.get("RELAY_BUILD_TOOLS"):
        import test_navigation
        from test_isolated_build import exercise

        parcel = host.change(
            {"op": "add", "project": "Parcel", "text": "Include shipping in checkout"}
        )
        test_navigation.replay(parcel["id"], test_navigation.CHANGES)

        for title, fix in (
            (
                "Count partial pages",
                "if items == 0 { return 0 }\n    1 + (items - 1) / 20",
            ),
            ("Compilation failure", "syntax error"),
        ):
            folio = host.change({"op": "add", "project": "Folio", "text": title})
            exercise(folio["id"], fix)
    server = host.ThreadingHTTPServer(("127.0.0.1", 0), host.Browser)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        subprocess.run(
            ["node", host.ROOT / "browser_test.cjs", str(server.server_port)],
            check=True,
            timeout=60,
        )
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
