"""Offline export of explicitly selected Relay sources. Never run by the server."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

from project_bundle import request

# Review this inventory before exporting another commit. No globs or filesystem walks.
LIMIT = 4 * 1024 * 1024
BASE_FILES = [
    "AGENTS.md",
    "README.md",
    "archive.blood",
    "browser_test.cjs",
    "browser_test.py",
    "build_tools.py",
    "context.blood",
    "test_continuity.py",
    "contracts.blood",
    "domain.blood",
    "docs.blood",
    "test_code.py",
    "test_source_build.py",
    "test_docs.py",
    "engine.blood",
    "guides.blood",
    "test_guides.py",
    "test_memory.py",
    "main.blood",
    "navigation.blood",
    "package.blood",
    "project_bundle.py",
    "board_fixture.py",
    "test_schema.py",
    "library.blood",
    "test_rebase.py",
    "test_personal.py",
    "test_mcp.py",
    "test_refresh.py",
    "test_integration.py",
    "test_rebase_git.py",
    "test_land.py",
    "test_library_git.py",
    "test_library.py",
    "web/library.css",
    "web/library.html",
    "web/library.js",
    "LIBRARY.md",
    "test_learning.py",
    "test_reviews.py",
    "test_retrieval.py",
    "test_project_bundle.py",
    "test_project_plan.py",
    "test_subq_checks.py",
    "test_registration.py",
    "PROJECTS.md",
    "test_git_review.py",
    "test_isolated_build.py",
    "test_navigation.py",
    "test_relay.py",
    "tests.blood",
    "tools.blood",
    "web/app.js",
    "web/board_test.cjs",
    "web/learning_test.cjs",
    "peek/learning.blood",
    "web/detail_test.cjs",
    "web/index.html",
    "web/mark.svg",
    "web/style.css",
    "web/theme.js",
]

VIEWER_FILES = [
    "source.blood",
    "source_export.py",
    "test_source.py",
    "web/source.css",
    "web/source.html",
    "web/source.js",
]
ASK_FILES = ["investigation.blood", "test_ask.py"]
PROVIDER_FILES = [
    "LICENSE",
    "native/bridge/catalog.blood",
    "native/personal/package.blood",
    "native/personal/main.blood",
    "native/personal/transport.blood",
    "native/personal/history.blood",
    "native/personal/send.blood",
    "native/live/package.blood",
    "native/live/main.blood",
    "native/live/model.blood",
    "native/live/engine.blood",
    "native/live/agents.blood",
    "native/live/storage.blood",
    "native/live/transport.blood",
    "test_live.py",
    "native/bridge/main.blood",
    "native/bridge/package.blood",
    "native/bridge/rpc.blood",
    "native/bridge/sessions.blood",
    "native/bridge/transport.blood",
    "test_codex_rpc.py",
    "native/bridge/matrix.blood",
    "native/http/main.blood",
    "native/http/package.blood",
    "native/land/build.sh",
    "native/land/git.blood",
    "native/land/integrate.blood",
    "native/land/main.blood",
    "native/land/snapshot.blood",
    "native/land/package.blood",
    "native/git/package.blood",
    "native/git/main.blood",
    "native/git/checks.blood",
    "native/git/export.blood",
    "native/git/registration.blood",
    "native/git/catalog.blood",
    "native/git/repository.blood",
    "test_catalog.py",
    "native/git/seed.blood",
    "native/git/history.blood",
    "native/git/rebase.blood",
    "native/git/scope.blood",
    "native/git/checkout.blood",
    "native/git/objects.blood",
    "native/git/process.blood",
    "native/git/cli/main.blood",
    "native/git/cli/package.blood",
    "test_checkout.py",
    "test_repository.py",
    "native/http/transport.blood",
    "native/http/memory.blood",
    "test_http.py",
    "test_sessions.py",
    "test_providers.py",
]
NATIVE_FILES = [
    "native/runner/build.blood",
    "native/runner/context.blood",
    "native/runner/fixtures.blood",
    "native/runner/isolation.blood",
    "native/runner/main.blood",
    "native/runner/navigation.blood",
    "native/runner/policy.blood",
    "native/runner/package.blood",
    "native/runner/process.blood",
    "native/runner/verify.blood",
    "test_runner.py",
    "native/README.md",
    "native/build.sh",
    "native/check.py",
    "native/main.blood",
    "native/board.blood",
    "native/web/package.blood",
    "native/web/commands.blood",
    "native/web/actions.blood",
    "test_commands.py",
    "native/web/main.blood",
    "native/web/routes.blood",
    "native/web/requests.blood",
    "native/web/reply.blood",
    "test_web_server.py",
    "native/package.blood",
    "native/worker/main.blood",
    "native/worker/snapshot.blood",
    "native/worker/drive.blood",
    "native/worker/completion.blood",
    "native/worker/demo.blood",
    "native/worker/suggestion.blood",
    "test_completion.py",
    "native/worker/grants.blood",
    "test_worker_pipe.py",
    "native/worker/package.blood",
    "native/worker/recovery.blood",
    "native/worker/schema.blood",
    "native/worker/outbox.blood",
    "native/worker/launch.blood",
    "native/worker/storage.blood",
    "test_worker_store.py",
    "native/worker/actions.blood",
    "native/worker/terminal.blood",
    "native/worker/activity.blood",
    "native/worker/approval.blood",
    "native/worker/cards.blood",
    "native/worker/plan.blood",
    "native/worker/milestones.blood",
    "native/worker/settlement.blood",
    "native/worker/detail.blood",
    "native/worker/packet.blood",
    "native/worker/citations.blood",
    "native/worker/continuity.blood",
    "native/worker/references.blood",
    "native/worker/passages.blood",
    "native/worker/learning.blood",
    "native/worker/lesson.blood",
    "native/worker/memory.blood",
    "native/worker/related.blood",
    "native/worker/history.blood",
    "native/worker/scope.blood",
    "test_actions.py",
    "test_cards.py",
    "test_detail.py",
    "peek/README.md",
    "peek/browser_test.cjs",
    "peek/build.sh",
    "peek/index.html",
    "peek/package.blood",
    "peek/peek.css",
    "peek/peek.js",
    "peek/view.blood",
    "peek/board.blood",
    "peek/detail.blood",
]
APPLICATION_FILES = [
    "browser/board/context.blood",
    "browser/board/codex.blood",
    "browser/board/delivery.blood",
    "browser/board/detail.blood",
    "browser/board/dialog.blood",
    "browser/board/events.blood",
    "browser/board/integration.blood",
    "browser/board/learning.blood",
    "browser/board/model.blood",
    "browser/board/plan.blood",
    "browser/board/review.blood",
    "browser/board/rebase.blood",
    "browser/board/snapshot.blood",
    "browser/board/sessions.blood",
    "browser/board/activity.blood",
    "browser/board/terminal.blood",
    "browser/board/view.blood",
    "browser/browser.js",
    "browser/build.sh",
    "browser/library/editor.blood",
    "browser/library/render.blood",
    "browser/library/view.blood",
    "browser/package.blood",
    "browser/page.blood",
    "browser/peek/peek.blood",
    "browser/providers.blood",
    "browser/source/ask.blood",
    "browser/source/render.blood",
    "browser/source/view.blood",
    "native/bridge/cli.blood",
    "native/host/assets.blood",
    "native/host/background.blood",
    "native/host/board.blood",
    "native/host/build.sh",
    "native/host/channel.blood",
    "native/host/codex.blood",
    "native/host/dispatch.blood",
    "native/host/git.blood",
    "native/host/integration.blood",
    "native/host/json.blood",
    "native/host/library.blood",
    "native/host/main.blood",
    "native/host/mutations.blood",
    "native/host/package.blood",
    "native/host/project.blood",
    "native/host/providers.blood",
    "native/host/rebase.blood",
    "native/host/refresh.blood",
    "native/host/registry.blood",
    "native/host/runs.blood",
    "native/host/source.blood",
    "native/host/terminal.blood",
    "native/release.sh",
    "native/skills/build.sh",
    "native/skills/catalog.blood",
    "native/skills/checkout.blood",
    "native/skills/edit.blood",
    "native/skills/folding.blood",
    "native/skills/main.blood",
    "native/skills/matching.blood",
    "native/skills/package.blood",
    "native/skills/search.blood",
    "native/verify/build.sh",
    "native/verify/checks.blood",
    "native/verify/main.blood",
    "native/verify/manifest.blood",
    "native/verify/package.blood",
    "native/verify/plan.blood",
    "native/verify/process.blood",
    "test_native_channel.py",
    "test_native_host.py",
    "test_native_runs.py",
    "test_native_skills.py",
    "test_native_verify.py",
]
FILES = sorted(
    BASE_FILES
    + VIEWER_FILES
    + ASK_FILES
    + PROVIDER_FILES
    + NATIVE_FILES
    + APPLICATION_FILES
)


# Curated paths through the code, checked against the selected commit during export.
# Retired files can appear in previous snapshots only.
PREVIOUS_FILES = [
    *FILES,
    "adapters.py",
    "clients.py",
    "git_project.py",
    "guides.py",
    "host.py",
    "isolated_build.py",
    "library.py",
    "library_export.py",
    "library_git.py",
    "parcel.py",
    "related.py",
    "source_ask.py",
    "web/providers.js",
    "web_server.py",
    "worker_pipe.py",
    "codex_rpc.py",
    "provider_http.py",
    "native/codex/catalog.blood",
    "native/codex/main.blood",
    "native/codex/package.blood",
    "native/codex/rpc.blood",
    "native/codex/sessions.blood",
    "native/codex/transport.blood",
    "cadence_check.py",
    "subq_checks.py",
    "reviews.py",
    "continuity.py",
    "project_plan.py",
    "learning.py",
]

ROUTES = {
    "Worker run": [
        (
            "Start",
            "engine.blood",
            'if (op == "start" && job.stage',
            "Starting or resuming a task records edit permission and the confirmed call budget for this run.",
        ),
        (
            "Dispatch",
            "native/host/runs.blood",
            "if !Dispatch.enqueue(",
            "The host commits the start event before launching the worker. Its event number identifies this run.",
        ),
        (
            "Worker loop",
            "native/worker/drive.blood",
            "fn drive(path:",
            "One process builds prompts and checks the task, revision and call count throughout this run.",
        ),
        (
            "Context",
            "context.blood",
            'let tail = "Latest events',
            "Recent events take priority over older matches in the 20,000-byte prompt.",
        ),
        (
            "Model",
            "native/host/runs.blood",
            "fn turn(",
            "Relay sends the request to the selected provider only. Unconfigured connections simulate a reply.",
        ),
        (
            "Strata or SubQ",
            "native/http/main.blood",
            "fn complete(job:",
            "For these two routes, Blood checks the model before reading its credential and sending the prompt.",
        ),
        (
            "Response",
            "engine.blood",
            "fn answer(job:",
            "Blood interprets the reply as a tool request, a report or a request for help.",
        ),
    ],
    "Edit & review": [
        (
            "Patch",
            "navigation.blood",
            "fn patch(job:",
            "Each replacement must match an opened, writable file. A bad match rejects the whole patch.",
        ),
        (
            "Read access",
            "native/worker/grants.blood",
            "fn remember(",
            "The worker remembers confirmed reads for this run and clears stale line ranges after an edit.",
        ),
        (
            "Task copy",
            "native/worker/storage.blood",
            "fn save_observation(",
            "Blood commits all replacements, activity and the session checkpoint together.",
        ),
        (
            "Verify",
            "native/git/checkout.blood",
            "fn check_base(",
            "Check file modes and fixed build inputs before opening the detached checkout.",
        ),
        (
            "Compare",
            "native/git/checkout.blood",
            "fn evaluate(",
            "Stage the proposed files, collect the diff and compare test results with the baseline.",
        ),
        (
            "Guard",
            "native/worker/completion.blood",
            "fn finish_review(",
            "After testing, the worker rechecks the run, revision, files and session under a write lock.",
        ),
        (
            "Commit",
            "native/git/objects.blood",
            "fn publish_review(",
            "The worker creates a new Git ref for a passing edit after writing the review. A conflict cancels the transaction.",
        ),
        (
            "Approve",
            "native/git/objects.blood",
            "fn matches_review(",
            "Approval checks the commit, parent and tree. The main branch stays put.",
        ),
        (
            "Export",
            "native/git/objects.blood",
            "fn checked_diff(",
            "Each file and the complete download must match the reviewed patch.",
        ),
        (
            "Request access",
            "native/git/scope.blood",
            "fn expand_scope(",
            "The Git helper checks which read-only files can become edit targets on this task.",
        ),
        (
            "Decide access",
            "native/worker/scope.blood",
            "fn decide_scope(",
            "The worker checks the pending request and saves your decision and its activity event together.",
        ),
        (
            "File checks",
            "native/git/checks.blood",
            "fn project_checks(",
            "The helper reads the approved files in the detached checkout and reports syntax errors or merge conflicts.",
        ),
        (
            "Isolation",
            "native/runner/isolation.blood",
            "fn sandbox(",
            "The compiler gets its toolchain. Test programs get only the runtime libraries.",
        ),
        (
            "Compile",
            "native/runner/build.blood",
            "fn compile_target(",
            "The runner mounts the registered inputs and builds into a fresh output directory.",
        ),
        (
            "Run case",
            "native/runner/build.blood",
            "fn run_case(",
            "A fresh sandbox runs the compiled program with a single test input.",
        ),
        (
            "Limits",
            "native/runner/process.blood",
            "fn invoke(",
            "The runner enforces the deadline and checks output before the host sees a reply.",
        ),
        (
            "Verify suites",
            "native/runner/verify.blood",
            "fn verify(",
            "The runner builds once, runs each selected check in isolation and returns the report.",
        ),
        (
            "Prompt privacy",
            "native/runner/context.blood",
            "fn valid_context(",
            "The runner checks both prompt formats for required evidence and unrequested text.",
        ),
        (
            "Read permissions",
            "native/runner/navigation.blood",
            "fn valid_navigation(",
            "Synthetic reads check line ranges and prevent edit access to reference text.",
        ),
        (
            "Routing",
            "native/runner/policy.blood",
            "fn valid_policy(",
            "Offline SubQ tests check request fields, rejected options and the model catalog.",
        ),
        (
            "Record report",
            "native/worker/completion.blood",
            "fn save_report(",
            "Save the report and confirmed session together, then release the database before running Git checks.",
        ),
        (
            "Retry",
            "engine.blood",
            "fn retry_once(",
            "A failed check can use one repair attempt when the task permits it and the worker has calls left.",
        ),
    ],
    "Learning": [
        (
            "Evidence",
            "native/worker/completion.blood",
            "propose_lesson(mut db,job,lesson,run",
            "A passing Git review can supply a lesson. Failed checks skip this step.",
        ),
        (
            "Suggest",
            "native/worker/suggestion.blood",
            "fn propose_lesson(",
            "Matching proposals share a project skill. Only accepted runs count as evidence.",
        ),
        (
            "Match",
            "native/worker/related.blood",
            "fn related_next(",
            "Compare eligible corrections locally. Only a reviewer can join different wordings.",
        ),
        (
            "Rank",
            "native/worker/learning.blood",
            "fn project_skills(",
            "Count distinct accepted tasks and surface repeated suggestions first.",
        ),
        (
            "Review",
            "contracts.blood",
            "fn lesson(input:",
            "You decide which lessons to enable. Editing an enabled lesson returns it to review.",
        ),
        (
            "Save rule",
            "native/worker/lesson.blood",
            "fn lesson_action(",
            "Check the current revision and active skill limit before saving a rule.",
        ),
        (
            "Verify",
            "native/worker/learning.blood",
            "fn guard_lesson(",
            "Hold the approved evidence steady while saving a reviewed library edit.",
        ),
        (
            "Select",
            "native/worker/history.blood",
            "SELECT text FROM lessons",
            "The next run selects up to three enabled skills from its own project.",
        ),
        (
            "Prompt",
            "context.blood",
            "Approved project skill:",
            "The context builder bounds each selected skill before adding it to the prompt.",
        ),
        (
            "Learning list",
            "peek/learning.blood",
            "fn learning_projection(",
            "Group pending suggestions and choose the first comparison or skill using metadata only.",
        ),
        (
            "Rule editor",
            "peek/learning.blood",
            "fn rule_projection(",
            "Check the byte limit and active rule count before enabling actions.",
        ),
    ],
    "Codex session": [
        (
            "Catalog",
            "native/bridge/catalog.blood",
            "fn catalog(",
            "Relay checks the signed-in account and the model options available on this connection.",
        ),
        (
            "Thread",
            "native/bridge/sessions.blood",
            "fn confirm_open(",
            "The client checks the requested model, speed, effort and read-only sandbox before releasing any prompt.",
        ),
        (
            "Fork",
            "native/bridge/sessions.blood",
            "fn position(",
            "When a fork has new turn IDs, Relay compares the child length with the saved cutoff in the original thread.",
        ),
        (
            "Stop",
            "native/host/runs.blood",
            "fn changed(",
            "A stopped or replaced worker cannot release the task prompt after the thread opens.",
        ),
        (
            "Answer",
            "native/bridge/main.blood",
            "fn answer(",
            "Only the matching completed turn can supply a final answer to the task.",
        ),
    ],
    "Board request": [
        (
            "Listen",
            "native/host/main.blood",
            "let listener = std.sys.Net.listen(",
            "The host shares a single loopback socket across four HTTP threads.",
        ),
        (
            "Validate",
            "native/web/requests.blood",
            "fn dispatch(",
            "Blood checks the origin and request limits, then routes browser and terminal searches to the same operations.",
        ),
        (
            "Route",
            "native/web/routes.blood",
            "fn get_call(",
            "Match a fixed asset or board operation. Decode task IDs, history cursors and project names here.",
        ),
        (
            "Read",
            "native/board.blood",
            "fn full_board(",
            "The board reader groups tasks by priority and keeps their original IDs.",
        ),
        (
            "Respond",
            "native/web/reply.blood",
            "fn protect(",
            "Application assets can be revalidated. Private data stays out of the browser cache.",
        ),
        (
            "Filter tasks",
            "browser/board/view.blood",
            "fn board_view(",
            "Match your search in the browser. The board projection groups the matching tasks by stage.",
        ),
        (
            "Group rows",
            "peek/board.blood",
            "fn board_projection(",
            "Count matching tasks by stage and return visible rows in priority order within each group.",
        ),
    ],
    "Task activity": [
        (
            "Create",
            "native/worker/cards.blood",
            "fn insert_card(",
            "A new card, its first event and any selected plan are saved in one transaction.",
        ),
        (
            "Fork",
            "native/worker/cards.blood",
            "fn fork_history(",
            "A fork copies activity and can save a confirmed Codex turn for a later start.",
        ),
        (
            "Snapshot",
            "native/worker/detail.blood",
            "fn read_snapshot(",
            "A single read transaction captures task files, activity and session state at the same revision.",
        ),
        (
            "Page",
            "native/worker/activity.blood",
            "fn activity_page(",
            "Each page shows 60 events. One extra row tells the board whether older activity exists.",
        ),
        (
            "Context",
            "native/worker/history.blood",
            "fn task_history(",
            "The preview and the worker select the same context independently of the page you are reading.",
        ),
        (
            "Prior reviews",
            "native/worker/citations.blood",
            "fn accepted_run(",
            "Find the accepted report after the last fork or retry and verify its Git receipt.",
        ),
        (
            "Project handoff",
            "native/worker/continuity.blood",
            "fn handoff_preview(",
            "Combine decisions, risks, accepted work and open tasks. Skip reviews already attached.",
        ),
        (
            "Skill match",
            "guides.blood",
            "fn guide_select(",
            "Rank eligible passages. Feedback from approved tasks can break a tie in this project.",
        ),
        (
            "Check passage",
            "native/worker/passages.blood",
            "fn passage_snapshot(",
            "Read the current guide at the selected lines and compare it with the preview.",
        ),
        (
            "Save selection",
            "native/worker/references.blood",
            "fn commit_reference(",
            "Record the exact selection, activity and new task revision in one transaction.",
        ),
        (
            "Memory search",
            "native/http/memory.blood",
            "fn memory_search(",
            "Search only on request. Limit active matches to the mapped project and discard private metadata.",
        ),
        (
            "Save excerpt",
            "native/worker/memory.blood",
            "fn memory_action(",
            "Check the selected text again before saving a copy with this task.",
        ),
        (
            "Assemble",
            "native/worker/packet.blood",
            "fn task_packet(",
            "Combine the task snapshot with the chosen excerpts, project plan and optional memory.",
        ),
        (
            "Present",
            "native/worker/detail.blood",
            "fn present(",
            "Show the worker context and activity page. Private session identifiers stay in the worker exchange.",
        ),
        (
            "Update",
            "native/worker/actions.blood",
            "fn board_action(",
            "An action checks the stored revision before saving the task and its event together.",
        ),
        (
            "Approve",
            "native/worker/approval.blood",
            "fn accept_lessons(",
            "An accepted review supplies evidence for suggestions. You decide which skills to enable.",
        ),
        (
            "Project snapshot",
            "native/git/seed.blood",
            "fn seed(",
            "The Git helper creates a local repository or checks that its main branch matches the registered files.",
        ),
        (
            "File history",
            "native/git/history.blood",
            "fn history(",
            "Starting at the task’s commit or base, Relay shows up to eight commits that touched the allowed paths.",
        ),
        (
            "Extract files",
            "native/git/export.blood",
            "fn project_export(",
            "Read only the requested regular files from the exact Git commit, even if the working copy has changed.",
        ),
        (
            "Registration",
            "native/git/registration.blood",
            "fn validate_bundle(",
            "Before a project appears on the board, check its identity, editable files, references and byte limits.",
        ),
        (
            "Timeline",
            "peek/detail.blood",
            "fn activity_projection(",
            "Pair tools with output and separate the current worker report from previous attempts.",
        ),
        (
            "Checks",
            "peek/detail.blood",
            "fn review_projection(",
            "Count fixed tests and jump to the first changed example in the local review panel.",
        ),
        (
            "Live updates",
            "browser/board/model.blood",
            "fn retain_history(",
            "Keep earlier events in view when the latest page overlaps the loaded history.",
        ),
    ],
    "Matrix alerts": [
        (
            "Storage",
            "native/worker/schema.blood",
            "CREATE TABLE IF NOT EXISTS matrix_outbox(",
            "Each pending alert points to a saved preview. The queue keeps its attempt count and next delivery time across restarts.",
        ),
        (
            "Eligibility",
            "native/worker/launch.blood",
            "fn start_run(",
            "At launch, record whether this live project can send alerts. Simulated runs stay local even if settings change later.",
        ),
        (
            "Queue",
            "native/worker/recovery.blood",
            "fn save_alert(",
            "Save the project, reason and a stable delivery ID with the task update. Recheck eligibility before adding a ticket.",
        ),
        (
            "Next alert",
            "native/worker/outbox.blood",
            "fn next_delivery(",
            "Find the first pending ticket. Release the database before waiting or contacting the sender.",
        ),
        (
            "Send",
            "native/bridge/matrix.blood",
            "fn matrix_request(",
            "Check the three allowed fields and ask the paired sender to deliver the encrypted notification.",
        ),
        (
            "Retry",
            "native/worker/outbox.blood",
            "fn record_delivery(",
            "A confirmed send clears the due time. Otherwise retry with the same ID after 15 seconds, doubling up to 15 minutes.",
        ),
        (
            "Device approval",
            "native/host/background.blood",
            "fn matrix(",
            "After you approve a device change, wake the sender and retry pending tickets. Completed deliveries stay closed.",
        ),
    ],
}


def anchor(text, snippet, location="walkthrough"):
    hits = [i for i, line in enumerate(text.splitlines(), 1) if snippet in line]
    if len(hits) != 1:
        raise ValueError("Missing or ambiguous source anchor in " + location)
    return hits[0]


def extract(repo, revision, paths):
    rows = request(
        "extract",
        {"revision": revision, "files": paths, "references": [], "limit": LIMIT},
        repo,
    )["files"]
    return {
        "name": "Relay",
        "revision": revision,
        "files": [{"path": name, "text": text} for name, text in rows.items()],
        "history": request(
            "history", {"tip": revision, "paths": paths, "selection": ""}, repo
        )["history"],
    }


def export(repo, revision):
    data = extract(repo, revision, FILES)
    files = {f["path"]: f["text"] for f in data["files"]}
    data["routes"] = [
        {
            "name": name,
            "steps": [
                {
                    "name": label,
                    "path": path,
                    "line": anchor(files[path], needle, f"{path} ({name}, {label})"),
                    "note": note,
                }
                for label, path, needle, note in steps
            ],
        }
        for name, steps in ROUTES.items()
    ]
    return data


def preview(data, previous=None):
    """Only report source paths from the reviewed inventory, never source text."""
    new = {f["path"]: f["text"] for f in data["files"]}
    if previous is None:
        return "\n".join(sorted(new))
    if (
        not isinstance(previous, dict)
        or previous.get("name") != "Relay"
        or not isinstance(previous.get("revision"), str)
        or not re.fullmatch("[0-9a-f]{40}", previous["revision"])
        or not isinstance(previous.get("files"), list)
        or not previous["files"]
    ):
        raise ValueError("Invalid previous Relay bundle.")
    old = {}
    for row in previous["files"]:
        if (
            not isinstance(row, dict)
            or row.get("path") not in PREVIOUS_FILES
            or row["path"] in old
            or not isinstance(row.get("text"), str)
        ):
            raise ValueError("Invalid previous file inventory.")
        old[row["path"]] = row["text"]
    result = ["Previous " + previous["revision"], "Candidate " + data["revision"]]
    for name in sorted(old.keys() | new.keys()):
        if name not in old:
            status = "added"
        elif name not in new:
            status = "removed"
        elif old[name] != new[name]:
            status = "changed"
        else:
            status = "unchanged"
        result.append(status + " " + name)
    return "\n".join(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", metavar="FULL_COMMIT")
    parser.add_argument("output", nargs="?", type=Path, metavar="NEW_BUNDLE")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate the snapshot and list paths without writing a bundle.",
    )
    parser.add_argument(
        "--previous",
        type=Path,
        help="Compare file contents privately and report path status during a dry run.",
    )
    args = parser.parse_args()
    if args.dry_run == bool(args.output):
        parser.error("Choose a new bundle path or --dry-run.")
    if args.previous and not args.dry_run:
        parser.error("--previous requires --dry-run.")
    data = export(Path(__file__).resolve().parent, args.revision)
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    if len(blob) > LIMIT:
        raise ValueError("Snapshot exceeds the lab size limit.")
    if args.dry_run:
        previous = None
        if args.previous:
            with args.previous.open("rb") as src:
                raw = src.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise ValueError("Previous snapshot exceeds the lab size limit.")
            previous = json.loads(raw)
            if previous is None:
                raise ValueError("Invalid previous Relay bundle.")
        print(preview(data, previous))
    else:
        with args.output.open("xb") as dest:
            os.fchmod(dest.fileno(), 0o600)
            dest.write(blob)
    print(data["revision"], len(data["files"]), "files,", len(blob), "bytes")


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc)) from None
