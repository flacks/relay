# Relay

A private, single-operator coding workspace. The board opens on work that needs review. Select a task to inspect the worker's report, independently checked changes, timeline, files, model input and delivery previews. Dark is the default. Switch themes in the sidebar on desktop or the menu on a small screen. The choice stays in that browser.

## Try the lab

The lab uses disposable task copies stored in SQLite. Cadence, Folio and Parcel each have a private test repository managed by the host. Workers only see files registered for the task. Approving a task marks it Done locally. Forking copies the current files, checkpoint, worker selection and saved events into a separate Ready task. Workers start only on request.

Build with [Blood 0.0.24](https://github.com/anomalyco/blood/releases/tag/v0.0.24), Clang, Python 3.12+, Git and curl. No npm install is needed for the board.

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

## Browse a committed Relay snapshot

The optional **Source map** opens a read-only tab. Choose **Worker run**, **Edit & review** or **Learning** and follow the steps to the original lines. The walkthroughs explain the source code using handpicked examples. Each step has a unique source anchor checked at export time. On a narrow screen use **Browse** for the file list and Git history. Press `/` to search file names and code. Select a line number for a direct link. History lists up to eight relevant commits and opens files at the pinned revision.

Review the file list in `source_export.py` before exporting a new revision. It includes 39 files covering the board, source viewer and Ask. The original `b364f1b` and viewer-only `065871f` revisions retain their 30-file and 36-file lists. The exporter reads only the listed regular Git blobs and selected history fields. Symlinks, missing files, ambiguous anchors and oversized exports stop the export. Keep the private bundle out of Git and the Nix store.

Resolve the candidate to a full commit ID once. Preview it offline with `--dry-run`. Add `--previous /private/path/to/snapshot.json` to label each path added, changed, removed or unchanged. The preview reports revision IDs, paths and totals without printing source text or writing a bundle.

```sh
revision=$(git rev-parse 'master^{commit}')
python3 source_export.py "$revision" --dry-run
```

After checking the list, export to a new file and test it locally. The exporter never overwrites an existing bundle or activates a revision.

```sh
mkdir -p build
python3 source_export.py "$revision" "build/$revision.json"
RELAY_TEST_SOURCE="$PWD/build/$revision.json" python3 browser_test.py
```

For a systemd service, pass the absolute bundle path with `LoadCredential=relay-source:/private/path/to/snapshot.json`. For a disposable local host, put a copy named `relay-source` in a private directory, then set `CREDENTIALS_DIRECTORY` to that directory when starting the host. The viewer is off when no bundle is supplied. A refresh requires a new export and service restart. Links include the revision and reject mismatches.

```sh
./relay source
./relay source files
./relay source search git_project.pin
./relay source read context.blood 44
./relay source history
```

Opening the viewer downloads the selected files into that tab. Treat anyone with access to the loopback service as a reader. Search and line selection run in the browser. The CLI uses the same bundle. Browsing leaves the task board, model context and shared memory alone.


### Ask about this code

Open **Source map → Ask**. Enter a question such as “How does Relay prevent a stopped worker from committing an edit?” You can select a line number and check **Include** to seed your search with that line. Only **Ask Strata** requests an answer. On narrow screens, return to **Ask** after following a citation. **Clear** removes the draft and answer from the panel.

Blood ranks source lines by terms in the question and uses the walkthrough anchors as hints. For the leading matches it also looks for up to two directly called functions defined in the same Blood or Python file. This text search can miss imports and indirect calls. Relay sends the question and up to eight matching excerpts to local Strata for one response. Each excerpt is at most 20 lines and 1,750 bytes. With no matches it skips inference. Without live Strata the lab shows a simulation. Requests to a different snapshot are rejected.

Select a citation to highlight the exact excerpt supplied. Relay checks that every point names a valid excerpt. The model can still misinterpret the code or miss a relevant file. Each question stands alone. Asking does not create a task or send anything to cloud models, memory or Matrix.

### Turn an answer into a review

Choose **Create task…** beneath a cited answer. Check the title, original question and cited ranges. **Cancel** keeps the draft on this page. **Create task** opens a Ready card under Relay. The server reconstructs the excerpts from its pinned revision. It never accepts source text from the browser. Repeating a request after a connection error returns the existing task.

The card keeps the question, any selected line and the cited excerpts. The earlier model answer stays out of the worker prompt. Select a citation to read the saved code with its original line numbers. **Open in source map** is available while the same revision is active. Saved excerpts remain readable after an upgrade, including in forks.

Check **Context** and choose **Start worker** when ready. These reviews run on local Strata with read-only access to the saved excerpts. They have no checkout, cloud assignment, memory lookup or edit mode. The prompt includes direction, recent notes, approved skills and the ranges that fit within 20,000 bytes. Omitted ranges are listed. The report goes to Review for your decision. No tests run on the source project.

## Review an actual Git change

Choose Cadence and create a task called “Fix the 25-minute focus timer”. Choose Start worker, allow edits, then Start. Local Strata can make the fix in the private trial. With simulated providers use the browser test to exercise the fixture. The browser’s task links restore the selected tab without starting work.

1. The host creates a disposable repository in the private state directory. Its only editable file is presets.json. Each task records its exact base. The worker operates on its isolated copy via Blood's read and replace tools.
2. After the report, Relay checks out that base in a temporary detached worktree. The trusted cadence_check.py runner tests the original and edited durations outside the database lock. It reads JSON and executes no code from the checkout.
3. A passing edit with a real diff gets a commit from the tested tree, kept under refs/relay/reviews/TASK/RUN. The disposable author is Relay Lab. No branches move. A stopped or superseded run cannot publish a candidate. A failing change stays available for correction.
4. Open Changes to compare the diff and each test result. Expand the revision line for full IDs. Accept review checks the commit, parent and tree again and only marks Done. CLI acceptance of a Git edit requires the full commit ID from `./relay show ID` after the task ID and revision. Fork or Follow up creates a Ready task based on the tested commit.

New tasks use the original broken preset. This intentionally leaves the lab repeatable. Never point the fixture at a personal repository.

## Run the isolated Blood fixtures

Folio tests a function that counts pages of 20 items. Only pages.blood is editable. The host supplies a fixed manifest, entry point, test arguments and expected values. A passing edit creates a local Git review in the same way as Cadence.

On the trial's x86-64 NixOS setup, put Blood, [Bubblewrap](https://github.com/containers/bubblewrap), prlimit and nix-store on PATH. Run the following after building Relay. Regenerate the tool manifest after toolchain changes. It contains host-specific store paths and belongs outside version control.

```sh
mkdir -p build
python3 build_tools.py > build/tools.json
export RELAY_BUILD_TOOLS="$PWD/build/tools.json"
python3 -m unittest -v
python3 browser_test.py
python3 host.py
```

Without the manifest, new boards omit Folio and Parcel. There is no execution fallback if sandbox setup fails. Use a dedicated service user with memory and task limits. The private trial has a 1 GiB service limit, 64 tasks and one build slot. Stopping a task discards the pending result. A check in progress can finish inside its time limit.

The compiler gets the registered Blood files as read-only inputs, its Nix closure, private scratch space and a temporary output directory. Each program invocation gets a new set of namespaces with the executable, its libc and a single numeric input. Neither receives the checkout, Git metadata, operator home, credential directory or host network. The compiler has a 35-second deadline. Each test has a four-second deadline and an 8 KiB output file limit. The host checks exit status and exact output independently.

In Start worker, allow edits and optionally one repair. After a failing edit, local Strata can use the test feedback to try again if at least two of the six calls remain. Only the final verified edit can produce a commit or a suggested lesson.

This is an experimental lab for small sets of registered files. The processes share the Linux kernel. Keep unrelated checkouts, arbitrary build scripts, dependency resolution and untrusted third-party projects outside this trial.

## Review changes across files

With the build manifest enabled, create a Parcel task called “Include shipping in checkout”. The policy lives in `docs/shipping.md`. Shipping costs 500 cents below 5000 cents. The checkout should include the fee once. The worker can inspect the latest eight commits on the task’s ancestry, search for a literal string and read the small `src/` directory in a single call. Only `src/shipping.blood` and `src/checkout.blood` are editable.

A patch may replace one unique match per file in up to four previously opened files. Relay validates the entire patch before updating the task copy. It builds and tests the combined result, then creates at most one local review commit. Failed tests keep the attempted copy and produce no commit.

Open **Changes** and step between **Below threshold** and **At threshold**. The diagram pairs recorded program outputs from the base and the task for each input. Select an output to open its source, or select a filename in the diff. The test harness supplies the output labels and file links. The diagram shows observed values, without inferring internal call order. It appears on new Parcel and Folio checks with comparable numeric outputs. Older reviews and build failures still show the test table and log.

**Files** searches names and lines in the task copy. Select a match to jump to that line, or open **History** to inspect commits. The same read-only operations are available from the CLI. Replace ID with a task number.

```sh
./relay files ID src
./relay read ID src/
./relay search ID shipping_cents
./relay history ID
```


## What runs

- Blood owns the CLI, transition rules, context selection and budget, request formats, tool validation, file transformations, lesson approval and transcript decoding. The CLI uses curl to talk to the local service.
- Python's standard library hosts the HTTP and SQLite adapters, worker loop, independent fixture checks, diff generation and Strata HTTPS transport. It runs the compiled Blood engine with a minimal environment. No Codex executable or Rust build is involved.
- Strata is simulated by default. The private trial sets RELAY_STRATA=live and supplies the local service credential named strata via systemd. Only that route makes real model calls. OpenAI Responses and SubQ chat are protocol fixtures with a small fixed model list. Matrix alerts and memory-mcp calls produce local previews only.
- Before a run, inspect Context and optionally include a simulated project memory match. The preview shows current state. Starting a run adds a start event and applies the selected edit mode. Tools can read registered files, recall earlier evidence or patch previously read files when edits are enabled. The host checks a completed result. The Sundial edit fixture requires a zero minimum width and the original clock color. The remaining checks cover file presence and balanced braces. No arbitrary shell commands run.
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

1. Validate the isolation and dependency requirements of each new language and test suite on a disposable repository.
2. Verify deterministic replay, recovery and attribution on that checkout with local inference.
3. Add authenticated access and provider-specific consent before changing exposure, sending context to external providers or introducing real Matrix or memory-mcp delivery.
