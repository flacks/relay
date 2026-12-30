"""Run the optional Chromium smoke test entirely against a throwaway HTTP server."""

import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import call, patch

import board_fixture as board
import host
import library_git
from git_project import git
from test_git_review import replay
from test_retrieval import PROJECT, action, view

os.environ["RELAY_STRATA"] = "mock"
for key in (
    "RELAY_CODEX_SOCKET",
    "RELAY_SUBQ_URL",
    "RELAY_MATRIX_SOCKET",
    "RELAY_MEMORY_URL",
    "RELAY_MEMORY_PROJECTS",
):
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
                    "text": "---\nname: notes\ndescription: Record decisions.\n---\n# Notes\n"
                    "Explain the decision.\n",
                },
            ],
        }
    )
    if os.environ.get("RELAY_TEST_SOURCE"):
        host.SOURCE = host.load_source(Path(os.environ["RELAY_TEST_SOURCE"]))
    with host.transaction(True) as c:
        t = host.task(c, 1)
        t = board.apply(c, t, "start")["task"]
        board.apply(
            c, t, "answer", text=json.dumps({"action": "finish", "summary": "Ready."})
        )
        checked = board.apply(c, t, "passed", text="Demo.")["task"]
    action(checked, "learn", text="Fit small screens.")
    host.new("Sundial", "Check clock boundary dates")
    archived = host.new("Fieldnotes", "Archived discussion")
    with host.transaction(True) as c:
        board.event(c, archived["id"], "user", "earliest decision")
        for i in range(78):
            board.event(c, archived["id"], "assistant", "Sample text " + str(i))
    correction = "Check the clock before scheduling reminders."

    def request_changes(title):
        card = host.change({"op": "add", "project": "Cadence", "text": title})
        replay(card["id"])
        return action(view(card)["task"], "revise", text=correction)

    def recheck(tid):
        # The first run's edit is still present. Recheck it in a fresh run.
        with host.transaction(True) as c:
            board.apply(c, host.task(c, tid), "start", confirm=True, edit=True)
            run = host.last_start(c, tid)
        reply = {
            "action": "finish",
            "summary": "Verified the clock.",
            "lesson": "Check the units before changing a preset.",
        }
        with patch.object(host, "completion", return_value=json.dumps(reply)):
            host.work(tid, run)

    cadence = request_changes("Fix the 25-minute focus timer")
    (excerpt,) = host.find_guides(cadence["id"], cadence["rev"], "testing/clock")
    action(
        cadence,
        "include-guide",
        skill=excerpt["id"],
        version=excerpt["version"],
        line=excerpt["line"],
    )
    recheck(cadence["id"])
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
    with host.serve(port=0) as server:
        test = ["node", host.ROOT / "browser_test.cjs", str(server.server_port)]
        subprocess.run(test, check=True, timeout=60)

        assert not host.read("/api/settings")["guideFeedback"]
        (attached,) = view(cadence)["guides"]
        assert attached["text"] == excerpt["text"] and not attached["rating"]

        # The first browser run accepted the original Cadence review.
        repeat = request_changes("Check clock units")
        recheck(repeat["id"])
        reviewed = view(repeat)["task"]
        assert all(
            s["text"] != correction for s in host.read("/api/settings")["skills"]
        )
        action(reviewed, "accept", oid=reviewed["commit"])
        lessons = host.read("/api/settings")["skills"]

        repo = Path(tmp) / "skills"
        repo.mkdir()
        git(repo, "init", "-b", "main", "--object-format=sha1")
        git(repo, "config", "user.name", "Example")
        git(repo, "config", "user.email", "test@example.test")
        for (skill, path), text in host.LIBRARY.docs.items():
            file = repo / skill / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
        guide = repo / "testing/clock/SKILL.md"
        original = guide.read_text()
        guide.write_text(original.replace("a fixed timer", "UTC"))
        git(repo, "add", ".")
        git(repo, "commit", "-m", "Initial library")
        guide.write_text(original)
        git(repo, "commit", "-am", "Fix the timer")

        def editor(action, data):
            return library_git.request(repo, action, data)

        library = host.library.Library(editor("snapshot", {}))
        with patch.multiple(
            host, LIBRARY=library, LIBRARY_EDITOR=editor, LIBRARY_REVIEWS={}
        ):
            subprocess.run([*test, library.revision], check=True, timeout=30)
        assert git(repo, "rev-parse", "HEAD~3").strip() == library.revision
        assert "Check leap years." in git(repo, "show", "HEAD~2:testing/clock/SKILL.md")
        assert not git(repo, "diff", library.revision, "HEAD~")
        assert git(repo, "diff", "--name-only", "HEAD~", "HEAD").strip() == (
            "testing/clock/SKILL.md"
        )
        assert guide.read_text().strip() == (
            original.rstrip()
            + "\n\n## Lessons from reviews\n\n- Check the units before changing a preset."
        )
        assert host.read("/api/settings")["skills"] == lessons
        assert not git(repo, "status", "--porcelain")

        # Register one throwaway snapshot for this browser run only. The
        # adapter must see exactly the search and the inclusion recheck.
        bundle = {
            "project": PROJECT,
            "profile": "files",
            "revision": "a" * 40,
            "files": {"guide.md": "Original\n"},
        }
        with (
            patch.dict(host.PROJECT_BUNDLES, {PROJECT: bundle}),
            patch.dict(
                os.environ,
                RELAY_MEMORY_URL="http://127.0.0.1:1/mcp",
                RELAY_MEMORY_PROJECTS=json.dumps({PROJECT: "demo.docs"}),
            ),
            patch.object(
                host.provider_http,
                "request",
                return_value=["Use <b>fixed clocks</b> in " + "a" * 100],
            ) as lookup,
            patch.object(host, "work") as worker,
        ):
            card = host.change(host.cli(["add", PROJECT, "Review the manual"]))
            subprocess.run([*test, "--memory", str(card["id"])], check=True, timeout=30)
            worker.assert_not_called()
            expected = call("memory", {"project": "demo.docs", "query": "timer tests"})
            assert lookup.call_args_list == [expected, expected]
            final = view(card)
            assert final["task"]["stage"] == "Ready" and "projectMemory" not in final
            assert "fixed clocks" not in final["context"]
