# Relay

A private, single-operator coding workspace. The board opens on work that needs review. Select a task to inspect the worker's report, independently checked changes, timeline, files, model input and delivery previews. Dark is the default. Switch themes in the sidebar on desktop or the menu on a small screen. The choice stays in that browser.

## Try the lab

The lab uses disposable file snapshots stored in SQLite. It has no access to a real Git checkout through its tools. Approving a task marks it Done locally. Forking copies the current files, checkpoint, worker selection and saved events into a separate Ready task. Workers start only on request.

Build with [Blood 0.0.24](https://github.com/anomalyco/blood/releases/tag/v0.0.24), Clang, Python 3.12+ and curl. No npm install is needed for the board.

```sh
blood check
blood test
blood build --release -o relay
python3 -m unittest -v
python3 host.py
```

Open [the local board](http://127.0.0.1:8492/). Use an SSH local forward on the same loopback port for remote access. Keep it on trusted single-user machines. The HTTP service has no user authentication and other local processes can use it. A host and origin check plus a custom request header guard browser mutations. The board serves its own assets. Set STATE_DIRECTORY to choose a private data directory. It defaults to .state under the checkout. Keep one host process per database.

```sh
./relay board
./relay show 1
./relay add Sundial "Check clock labels on narrow screens"
./relay help
```

Writes use the task ID and revision displayed by the CLI. A mismatched revision is rejected. The CLI starts read-only local reviews. Use the board to confirm a model change or enable editing. Browser drafts are local to the open page. Save important direction as a note or checkpoint.

To run the optional responsive browser test, make Node, Playwright and Chromium available and run `python3 browser_test.py`. Set CHROMIUM to the installed browser path if needed. It starts a separate loopback server with a temporary database and simulated providers.

## What runs

- Blood owns the CLI, transition rules, context selection and budget, request formats, tool validation, file transformations, lesson approval and transcript decoding. The CLI uses curl to talk to the local service.
- Python's standard library hosts the HTTP and SQLite adapters, worker loop, independent fixture checks, diff generation and Strata HTTPS transport. It runs the compiled Blood engine with a minimal environment. No Codex executable or Rust build is involved.
- Strata is simulated by default. The private trial sets RELAY_STRATA=live and supplies the local service credential named strata via systemd. Only that route makes real model calls. OpenAI Responses and SubQ chat are protocol fixtures with a small fixed model list. Matrix alerts and memory-mcp calls produce local previews only.
- Before a run, inspect Context and optionally include a simulated project memory match. The preview shows current state. Starting a run adds a start event and applies the selected edit mode. Tools can read registered files, recall earlier evidence or replace one unique match in a previously read file when edits are enabled. The host checks a completed result. The Sundial edit fixture requires a zero minimum width and the original clock color. The remaining checks cover file presence and balanced braces. No arbitrary shell commands run.
- Each run has six model calls. Send a Guide during a run to supersede a pending response. Stopping discards late replies. On a host restart, interrupted tasks become Blocked for manual review. A check failure keeps the attempted snapshot for inspection.

## Long tasks and learning

Activity retains ordered events in the task database. Longer timelines support phrase search and pages of 60 events. Open a tool row to see its output. The worker gets at most 20,000 UTF-8 bytes of context per call, including the checkpoint, up to three enabled project rules, optional project memory, earlier direction, recent events and selected older matches. Context selection uses literal terms and clipped excerpts. Search and recall help recover earlier evidence. They cannot guarantee that every relevant detail will survive selection.

Learning keeps suggestions attached to their source task. Enable, edit, disable or dismiss them there. Editing an enabled rule returns it to review. Skill suggestions stay out of future model context until approved. The shared memory preview is a separate explicit step. The trial never writes shared memories.

For a disposable Codex JSONL export, run this on the host with the intended STATE_DIRECTORY.

```sh
python3 host.py import Sundial "Review the clock decision" < example.jsonl
```

This creates a Ready task from visible user and assistant text. The importer reads at most 7.5 MB, prefers response_item messages, falls back to event_msg for older exports and skips unsupported rows. It does not scan home directories. Text can still contain private data. The lab excludes tool payloads, system roles and native session state. A fork is an independent Relay task. Continuing a full native Codex thread would require a separate compatibility adapter.

## Before real projects

1. Add a disposable Git checkout with a trusted test command, reviewable base revision and no automatic integration.
2. Verify deterministic replay, recovery and attribution on that checkout with local inference.
3. Add authenticated access and provider-specific consent before changing exposure, sending context to external providers or introducing real Matrix or memory-mcp delivery.
