# Native board and workers

## Loopback server

Run `build/relay-host "$PWD/build" 8492` from the checkout after the [release build](../README.md#run-locally). The application directory holds the CLI, native helpers and static assets. The host binds a single IPv4 loopback socket before startup recovery. Four HTTP threads each serve one connection at a time. An idle connection expires after ten seconds.

Blood checks the host, origin, allowed POST paths and body limits. Matrix
device operations require an exact origin and path. Blood selects fixed
assets and converts GET routes to operations with typed parameters. Use
positive decimal task IDs and event cursors without leading zeros.

The terminal sends a JSON array of strings to `/api/cli`. The same Blood
listener parses the command, checks its arguments and rejects repeated
options before calling the host. Browser and terminal searches share
typed calls for memories, guides and reviews. The host binds a terminal
command to the current project revision, edit scope and provider. It
checks `--repository` against the task before starting a worker. A skill
read from the terminal uses the current library revision. Edits still
require the revision the user reviewed.

A launcher commits the run and receipt before passing only task and run IDs to a queue shared by four worker threads. Failed launches are reconciled by receipt. A full queue pauses the affected task. Compilation takes a separate lock, so other workers can still request inference and accept guidance. If a thread exits unexpectedly the service manager can restart the host and recover interrupted runs.

Only fixed application assets get private caching and optional compression.
Only the board and Peek HTML pages allow WebAssembly compilation with
`'wasm-unsafe-eval'`. Scripts still load from the same origin. Keep access
restricted to the owner, including local processes. Origin checks do not
authenticate a user.

## Read-only board and Peek

`relay-peek PATH` opens an existing Relay SQLite database through Blood’s
read-only [bsqlite](https://github.com/anomalyco/blood/tree/v0.0.28/pkg/bsqlite)
API. It takes one snapshot of task IDs and metadata, closes the database and
writes the JSON for `/api/peek` to stdout. Only open tasks appear, pinned first
and then ordered by ID within each group. Each card contains its ID, priority,
title, project and stage. Task titles can contain private details.

`relay-peek PATH board` returns all tasks for `/api/board`, including
completed tasks and private metadata. It preserves unknown fields and
applies legacy defaults for model settings without modifying stored data.

The caller supplies the database path locally. Keep it out of browser input.
The reader has no commands for creating a database, running arbitrary SQL or
updating tasks. A rollback journal writer may temporarily block reads. The
reader retries a busy snapshot five times with increasing delays from 40 ms
to 640 ms (1.24 seconds total).

| Exit | Meaning |
| --- | --- |
| 0 | Complete board, possibly empty |
| 1 | Database, schema, record or I/O error |
| 2 | Expected a database path and optional board mode |
| 75 | Database still busy |

Discard stdout on any failure. Preserve the last complete board until a
subsequent request succeeds.

## Task details and actions

`relay-worker PATH detail` reads a task and its attachments, one activity
page, the worker context window, notification previews and review state
in one read transaction. Send a JSON line with `id` and optional `before`.
After closing SQLite the worker asks the host to validate the project,
resolve fixed files and supply simulated recall for demos. Project memory
comes from a frozen task attachment. Reading the task never calls MCP.
Both the preview
and the running worker use [the same context builder](worker/packet.blood).
The final `done` reply contains the view or a task error. A saved session
shows its model, mode and turn count. Only the private run exchange
carries the thread and turn identifiers needed to continue it.

Paging uses the oldest displayed event number as an exclusive cutoff.
`relay-worker PATH search` finds the 20 latest matching events across
the operator's task history. A worker on a pinned fork only sees events
from its own fork boundary onward. During a run, the selected history
stays inside the worker until it builds the model request.

`relay-worker PATH create` writes a Ready card and its first event together.
The host selects the registered sources and asks `relay-git` to check the
Git objects. On a fork the worker checks that the parent, files and any
verified receipt still match, copies the parent's activity and optionally
saves the confirmed Codex turn. Only an explicit start contacts the
provider. A new card can pin a project plan by revision. A concurrent
plan edit cancels the entire creation.
`plan` handles changes to the brief and open milestone.
`plan-view` loads registered plans together from a single read snapshot.
Milestone summaries count all attached tasks and read only the Git receipts
needed for the visible reviews.

The host calls `seed` only when `RELAY_DEMO=1` and the board is empty.
This adds Sundial, Fieldnotes and Canopy as one batch. Demo mode also
enables Cadence and, with a build manifest, Folio and Parcel.

By default the board, project picker, Learning, Peek, CLI and MCP lists
hide these six reserved names. Historical tasks from real projects remain
visible even when their registration is offline. Demo data stays in the
database. Use `relay show ID` for a saved task or restart with
`RELAY_DEMO=1` to create or fork demo cards again.

For `import`, the host sends one JSON header line followed by the original
JSONL bytes. The worker keeps visible user and assistant messages in
chunks of up to 4,000 characters. The import never starts recovery.

`relay-worker PATH action` handles notes, checkpoints, pinning, assignment,
guidance, revision requests, stopping and approval. Each action checks the revision
under the write lock and saves the resulting task, event and related
changes together. A stale request leaves the database unchanged. If the
response is lost, reopen the task before deciding whether to retry.

Approval checks the exact task and any Git receipt again under the lock.
The same transaction links learning evidence to the accepted review and
queues eligible corrections for local comparison if configured. Enabling
a suggested skill, exporting a patch and merging remain separate actions.

## Selecting task context

Blood reads each project handoff and review search from one board snapshot.
It checks the latest run, fork boundary, final report and Git receipt before
using an approval. Review search processes 128 approval events at a time
and keeps the eight best matches. A handoff keeps up to six candidates per section so a
burst of new tasks cannot crowd out decisions or failures.

The skill helper tokenizes the catalog, ranks the guides, selects an exact passage and
binds its preview to the task and library revisions. Only feedback from
approved work in the same project can break a tie. Manual search ignores it.

The worker rechecks the selected item under the write lock. All four
context types share two slots. The snapshot, task revision and activity
entry commit together. A stale preview leaves all three untouched.
No source search starts a model or writes to shared memory.

## Learning and evidence

The Blood worker builds the Learning list from accepted tasks, counting
each task once per rule even if both the reviewer and worker proposed it.
It handles rule edits, recurring guide recommendations and decisions about
similar wording. The host schedules comparisons and passes approved text
to the local embedding client. Different wordings require confirmation.

For a library commit based on a lesson, `guard-lesson` checks the rule
revision and evidence count under a SQLite write reservation. It keeps
the reservation through the reviewed Git edit and releases it when the
host replies or disconnects. The database receives no draft or diff.

## Provider selection

`relay engine providers` builds the picker, checks the selected model,
reasoning effort and speed, and chooses the transport. The host supplies
only connection availability and the account's advertised modes. It caches
these decisions separately from prompts, credentials and endpoints.
The worker still requires explicit confirmation before starting a live run.
An unavailable configured Codex login cannot silently select a simulation.

## Board storage and Matrix delivery

Only the Blood binaries open the board database. The worker owns schema
migration, reads and writes. Run `relay-worker PATH initialize`
with `{}` on stdin to create or upgrade an offline board. Setup indexes
legacy lessons in batches of 128 and links only matching review evidence.
An interrupted upgrade rolls back the schema and imported rows together.
Both the board and the offline transcript importer require the worker.
Only board startup runs recovery.

For project checks, the host sends an operation and task ID to
`relay-worker PATH snapshot`. Each read returns just the records needed by
that operation. The worker closes the read transaction before the host
inspects a checkout. Approval and fork operations pass back the original
JSON so Blood can detect a changed task or receipt byte for byte. The
read-only board list comes from the native SQLite reader.

For a live project that opts in, the task change and Matrix ticket commit
together. The host asks `relay-worker PATH outbox` for the next ticket
and releases the database before contacting the paired sender. A ticket
contains the stable event ID, project and reason. A lost acknowledgment
reuses that ID. Retry delays double from 15 seconds to a 15-minute cap.

The host serializes delivery and device approval. A successful approval
makes pending tickets due immediately. The worker checks the preview ID
and attempt number on every result so a late reply cannot reopen a
completed delivery.

## Worker transactions

The host sends private requests to `relay-worker PATH` over standard input.
Only the host can confirm a launch or recover interrupted work.

1. On Start or Resume, `relay-worker PATH launch` checks the confirmed task
   revision and the current session under the same lock. It saves the start
   event, session choice and Matrix eligibility together. A receipt links
   each task to its most recent start. The host starts a thread only after
   commit. For a lost reply, thread failure or crashed worker, `interrupt`
   checks the receipt or run before changing the task. Retrying cannot pause
   a replacement run. The host keeps a read-only file descriptor for recovery
   if a rebuild removes the worker binary during launch.
2. The host starts one `relay-worker PATH drive` process for the run. Blood
   builds prompts, decides when to continue or stop and tracks file access.
   It plans each local tool before opening the database. For read, list,
   search, recall, replace and patch it rechecks the task, run and saved Codex
   checkpoint under a write lock. One transaction saves progress, the tool
   event, its evidence, any edits and the new checkpoint. Recall reads up to
   four short excerpts within the current history boundary.
   For Git history and scope requests, Blood asks the host for a result
   outside the writer lock. It checks the run, files and checkpoint again
   before saving. A new direction discards both the result and the
   unconfirmed turn. Scope requests can only name files inspected in this run.
   On Finish, the worker saves the report, testing event and confirmed
   checkpoint together. It releases the writer lock before asking the host
   to run project checks. A repair continues with fresh read permissions.
3. Before accepting requests, `relay-worker PATH recover` pauses unfinished
   runs in one transaction. A confirmed Codex checkpoint becomes a fork
   point. A session with no confirmed turns is discarded. Alerts enter the
   outbox only if both the original and current routes allow them. Restarting
   again leaves paused tasks alone.

The worker requests context, inference and project checks over a private
pipe. Each JSON line is limited to 8,000,000 bytes. Exchanges have
an eight-second deadline except for Git preparation, which gets 30 seconds
outside the writer queue. A separate exchange admits the final transaction.
Inference and detached checks take place between exchanges. Before dispatch,
and again when Codex opens a thread, the host asks the same worker to check
the run, revision and saved checkpoint. New guidance can rebuild the prompt
without spending a call. After inference, the worker checks the task,
checkpoint and files together before releasing repository inputs for local
tools. A superseded answer consumes a call but cannot apply an edit.

Blood grants file access only after a confirmed save. An edit requires the
same ordered set of writable files and unchanged contents. Editing a file
with a line limit invalidates its read ranges. A repair after failed checks
requires fresh ranges, and stopping the run drops all grants. Only whole-file
grants can include a diff in tool evidence. The final review uses the
independently verified Git diff.

Provider calls can run in parallel. The host queues native turns
so concurrent replies do not compete for an exclusive SQLite writer lock.
The worker waits up to two seconds in backoff before giving up on a busy
database. It retries only before issuing writes.
If the process exits without confirming a commit, inspect Activity before
retrying. The host never replays that reply. The worker checks for new
guidance when verification returns.

## Project repositories and Git reviews

The host locates operator-installed bundles and cleans up staging directories.
The Blood Git helper builds a catalog of available edits and read-only
references from the installed snapshots and runner profiles. The host
caches one catalog keyed by snapshot contents and build availability.
Browser and CLI submissions must match the offered revision and scope.
Attaching references also requires the current repository version, which
covers the paths and contents in sorted order. The detail worker verifies
saved snapshots in their original order after closing the SQLite read
transaction. Only paths, byte count and version cross the detail pipe.

The Git helper chooses a verification runner from the registered profiles. For Relay changes, it derives the exact approved file list and
the suites that exercise those files. Checking related behavior grants
no extra edit permissions. The host caches only the plan metadata. The Git helper reads only the requested
blobs from an exact commit. It validates project names, permissions, byte
budgets and UTF-8 text at export and again when a bundle is loaded.
A duplicate JSON key or a malformed Unicode escape invalidates the bundle.
`relay-git` creates the local project repository or verifies the existing
main branch against the registered snapshot. History starts at the task's
commit or base and shows up to eight commits touching the allowed paths.

When a worker asks to edit a read-only file, `relay-git` checks the
proposed targets against the pinned inputs and builds the versioned
preview. The version covers the task, base, existing scope, repository,
in-progress files and exact preview. Approval repeats the Git checks
before seeding any new checkout. Only registered originals enter its
base commit. The worker reconstructs the edits and remaining references
from the saved snapshots, compares the input rows again under the write
lock, and saves the decision and activity together. Declining needs the
matching request but can proceed if the reference snapshot is gone.

The worker checks saved references before inspection, fork, launch and
tool use. Launch checks twice, including in the transaction that starts
the run. The launch preview returns no reference bodies.

For review, a private pipe carries the base commit, allowed paths,
fixed inputs and proposed file contents. The helper checks the base
tree and opens its own detached checkout. It checks Cadence durations
and selected-file projects directly. The host runs the requested Markdown
checks and build suites. Each check runs on the baseline and again
after staging the edits. An unchanged code snapshot reuses the baseline
results. An edit with no changes cannot pass.

The worker and CLI share the Blood review package. For a passing edit the
worker verifies the tree and each patch and prepares an unreferenced commit.
Under the SQLite write lock it checks the active run, revision, files and
Codex checkpoint again. It writes the decision, review, lesson evidence and
any alert before creating the per-run Git ref. A ref conflict rolls back
those writes. Git and SQLite have separate durability guarantees. A crash
after ref creation but before SQLite commits can leave a ref without a
review. A ref alone never authorizes approval or download.

Approval requires the same commit,
parent and tree. Download regenerates the diff from Git and compares the
full patch and every file with the review. These operations never advance
the project's main branch or push to a remote.

## Optional local checkouts

Keep the board isolated from working repositories. Give only the trusted host access
to one private Unix socket per checkout. Set `RELAY_INTEGRATION_SOCKETS` on
the host to a JSON object mapping registered names to absolute socket paths.
For example, `{"Example":"/run/relay-example.sock"}` enables an external project.

Run one `relay-land` process per accepted connection, with the socket on stdin and
stdout. Supply the absolute checkout path and branch as fixed arguments. For an
external project append the registered name and the complete selected file list.

```sh
relay-land /work/relay master
relay-land /work/example dev Example README.md web/Cargo.toml
```

The first form supports both documentation and code on the Relay socket. The second
supports selected files and line ranges. Use a normal Git checkout with a local
`.git` directory, a recent Git on PATH and a configured name and email.
`RELAY_GIT_CONFIG` can point at a dedicated Git config containing the default
identity. Repository overrides take precedence. Run as the checkout owner with a
private writable temporary directory, access to just that checkout and no network.
Anyone who can write to the socket can ask the helper to change the checkout.
Restrict access to the host and protect the board accordingly.

The host proves the accepted diff and reruns the scope's checks in a detached
review checkout on preview and confirmation. The helper verifies the original
inputs and the exact resulting diff against the configured branch. Preview uses
temporary Git objects and an isolated index. Confirmation creates a new commit
on the real tip, with a local receipt under `refs/relay/integrations/` keyed
by the approved commit. Branch and receipt use one ref transaction. Working
files and index are updated separately. After an interruption, inspect any
local changes before retrying. No checkout hooks, builds or pushes are requested.

### Committed snapshots

The same external checkout mapping enables **Check for updates** for selected
files and ranges without additional references. The helper resolves the
configured local branch, verifies ancestry and reads only the allowed Git
objects at the two commit IDs. It uses a separate empty index for diffs.
Neither Git status nor the working files are inputs. The host checks the
old bytes against the registered bundle and revalidates the replacement
with the installation parser. A refresh grants no additional paths.

Confirmed snapshots live in private `registration-*.json` files in the
Relay state directory. Include them with the database and review repositories
in backups. Each filename is derived from the installed bundle. Changing the
operator bundle selects a new baseline. Reinstalling an earlier baseline can
restore its last approved snapshot. The helper mapping must remain enabled.
A corrupt override disables new tasks for its project. Inspect and restore it
from backup with the service stopped.

Task creation and publication use the same project lock. The checkout stays
unlocked. The branch can always advance again after the last read. In that
case the saved revision stays at the approved commit until the next refresh.
The packaged Relay source and fixed verification profiles remain deployment
inputs.

### Task rebasing

The host compares a task’s original seed and saved files with the registered
snapshot. The checkout socket rechecks ancestry and the exact bytes at both
revisions. Temporary Git trees hold the two diffs and clean merge result.
The one-use preview is bound to the task row, receipt, activity cutoff,
saved turn fingerprint, branch and full file contents. The host repeats the
comparison before creating the child. A second preview in another window
expires when a client claims the task’s ticket.

The child starts at the new unedited seed with any carried edits in its
private files. The worker verifies the parent again inside the same SQLite
transaction that copies its activity and optional session cutoff. It records
a fork boundary and a rebase event. Prior reports remain readable but cannot
supply a new approval or fresh learning evidence.

## Isolated builds


The host checks fixed fixture contents and supplies temporary directories.
A private pipe sends `relay-runner` the selected suites and checkout path.
The runner validates the Nix tool manifest on each call.
It mounts only the target's listed inputs and compiler closure for a build.
Each program runs in a fresh namespace with its executable and libc.
Neither stage has network access. The runner captures both streams outside
the writable build directory and enforces a wall deadline for each process.

Blood runs Folio and Parcel and prepares the synthetic requests and expected
results for registered builds. One Relay build covers all selected Markdown,
navigation, source access and prompt checks. SubQ builds a separate static
library and test program. These tests run offline and require no API keys.

Failed builds skip all cases. After a timeout, the Relay checks continue in
fresh sandboxes and SubQ skips its remaining cases. The runner rejects
malformed UTF-8 and responses over 4 KiB. Only the final report returns to
the board. Registered project reports omit compiler diagnostics and raw
output so a retry cannot expose extra source files to a model.

## Build and verify

Run the [root build](../README.md) first. Use Blood 0.0.28 and its matching
source tree. Tests use disposable databases.

```sh
BLOOD_SOURCE=/path/to/blood bash native/build.sh build/relay-peek build/relay-worker build/relay-web build/relay-git build/relay-bridge
(cd native/runner && blood check && blood test && blood build --release -o ../../build/relay-runner)
python3 native/check.py build/relay-peek
python3 -m unittest test_runner test_isolated_build test_source_build test_subq_checks
python3 -m unittest test_worker_pipe test_worker_store test_relay test_sessions test_detail test_actions test_cards test_schema test_project_plan test_repository test_checkout test_git_review test_completion test_project_bundle
```

Build the Git helper with the fourth output path above so it can use
Blood’s TOML package. Both `project_bundle.py` and `source_export.py`
require it even for `--dry-run`. The helper reads history for the selected commit and the explicit file
list, even when the working tree has edits.

The build checks the Blood package and runs its projection test. The separate
fixture test checks compatibility with SQLite rollback journals and WAL, legacy
records, invalid inputs and the output field list. It never opens a real board.

Omit the second output path to build just Peek. The host resolves all helpers inside the supplied application directory.
Rebuild the helpers with each engine change. The board requires `relay-worker`
for startup recovery, task launches and tool writes. If the binary is
missing, startup stops before opening the database. The offline transcript
importer skips recovery and can still run separately.

## Codex and Matrix socket clients

Add a fifth output to the native build to include the socket bridge.
The build uses the regex package from the matching Blood source tree to
validate printable Unicode in Matrix device names.

~~~sh
bash native/build.sh build/relay-peek build/relay-worker build/relay-web build/relay-git build/relay-bridge
python3 -m unittest test_codex_rpc test_providers test_sessions
~~~

The host starts a fresh Codex bridge for each operation. Private pipes keep prompts and credentials off the command line. The channel checks frame sizes, deadlines and exit status.

For Matrix the board validates the original request, then connects directly to the paired sender over its private Unix socket. The sender can verify the board process ID with SO_PEERCRED.
The browser can request a device list or approve a specific version. The outbox can send a delivery ID, registered project and reason.
The bridge validates the single reply within 75 seconds. Only the paired
sender handles room access and encryption.

### Codex

The first frame contains only routing and session metadata. Blood
initializes the private app-server connection, checks
the account and offered model options, and opens the selected thread. It
validates the sandbox and any saved turn boundary before reporting the
thread ID. Only then can the host supply the prompt. Stopping a task during
setup closes the pipe without sending its prompt. The client accepts only
a final answer on the expected completed turn. It rejects unexpected tools,
server requests, provider reroutes and incomplete frames.

The host uses `relay-bridge` in the application directory. A configured
Codex route with an unavailable client stays unavailable. Offline simulation
does not require the client. The wire tests use disposable sockets and
scripted responses, with no sign-in or model requests.

### Native conversations

Open a session from the board queue or use **＋** beside Sessions to start one. Project and search filters apply to sessions and tasks. The board keeps updating beside the conversation. At 1150 pixels or wider, choose **Split** to keep the session in view while you inspect a task. On a phone, the back arrow returns to the board. Unsent drafts stay in the tab when you switch.

For a new session, pick a project and give the conversation a title. Creating the session stays local. **Send** starts a new Codex thread on the first message and resumes that thread on later turns. The initial personal Codex settings are GPT-6.3 Astra, Medium effort and Standard service. Open the model label to change the next turn while the current one runs. Choices depend on what this login offers. For example, Ultrafast may require switching to GPT-6.2 Astra. Relay checks the exact combination before sending. The personal weekly meter shows remaining allowance and reset time when Codex reports a weekly window. Submitted messages and relevant project context may go to OpenAI. Drafts stay in the tab.

- The conversation can edit the selected **working checkout** immediately. Other editors and terminals can also change its files. Relay allows one active native turn per configured checkout, including shared project aliases. Use separate checkouts for parallel edits.
- Scroll up to read without following new output. Choose **Earlier messages** for the previous page or return to the latest messages. Each browser wraps the conversation independently. Closing a tab or terminal leaves a submitted turn running. A stopped or interrupted turn may have already written files.
- An extra command permission shows the exact command and directory. **Allow once** applies to that request only. Decline, stop or let the request expire after ten minutes. Unsupported permission types are refused. A turn can run for up to one hour.
- This view shows submitted text, assistant responses and activity summaries. Messages are capped at 24 KiB. The original thread stays in Codex. Avoid resuming the same thread from the CLI while working in Relay. For live keystrokes, use [Shared terminal](#shared-terminal).

The board stores only the last confirmed model, effort and speed as a project preference when you create a session or send an explicit selection. This preference is shared between browsers. Existing conversations keep their own choices. Managed tasks use their own account and settings.

**YOLO** disables Codex command approvals and its inner sandbox. It applies on send and stays selected in the current tab until switched off or until you leave the conversation. A running turn retains the permissions it started with. Commands can use the network and modify any data exposed by the operating system, including login files and personal history if mounted. Use only on a trusted, isolated server. This option requires `RELAY_ALLOW_YOLO=1` on both the board and the live service. Keep it disabled for other installations. It never applies to managed workers or read-only messages to a fork.

To enable this optional feature, set `RELAY_SESSIONS_SOCKET` on the private board to an absolute path. Serve it with an accepting Unix socket and one `relay-live` process per connection. Provide the service with a persistent private working directory, umask 0077 and argument triples of project label, absolute checkout path and absolute Codex launcher path. Use the same canonical path for every alias. Keep the order of checkout groups stable across deployments while turns are running. Leave room for additional connections during a turn so clients can read progress, stop or answer a permission request. The first line of stdout acknowledges the durable submission. Keep the service alive when its client disconnects.

Keep the board private to the account that can authorize edits. The worker launcher should expose only the selected checkout and Codex profile, disable inherited configuration, and isolate the service state and board control channel from executed commands. For project tools, expose a dedicated stdio connection to `relay mcp "Example" --tasks` tied to that project. Its task updates run without a separate prompt. The board never needs to open the login directory.

**Agent activity.** Each row shows one agent. Marks run from older to newer events on the displayed page. Green marks show messages, violet marks show tools, and orange marks show your input. Select a row to filter the transcript, use the arrows to step through its events, or choose **All events**. Times beside entries are relative to the start of the parent turn. Events include submitted messages, visible assistant text, commands, file paths, searches, tool status, plan changes and compaction notices as reported by Codex. Expand a completed command to read up to 4 KiB of output. This output can contain private data. Relay stores it with the private conversation.

**Average speed.** Each agent's rate uses its own reported output tokens divided by the sum of measured turn durations, including waits for tools. Gaps between turns are excluded. The rate updates on usage reports, and a dash means no measurement is available. Event spacing shows order, not elapsed time. Earlier sessions have no retroactive measurements.

Relay begins tracking a subagent when Codex confirms its parent. It records up to 128 children per session, including descendants. The parent remains in control of the conversation. A child finishing never ends the parent turn. Messages, Stop and permission decisions always target the lead. Requests for additional access on another thread are refused. Unrelated threads and hidden reasoning are excluded. An interruption notice describes the failure category without copying private provider errors. Check the checkout and task status before continuing.

The private service directory holds up to 128 session records, their recent messages and older pages. Treat them as sensitive project data. Each send uses the displayed revision. Relay never automatically repeats a send on disconnect or daemon failure. It marks an unfinished turn interrupted if its owner has exited.

### Personal Codex handoff

Open **History & terminal**. Filter the latest 50 sessions by title or project. Select one to see short excerpts from its latest 12 turns. For terminal use, select the resume command and run it on the same host in the same user account and directory. Keep only one client writing to a thread at a time.

Choose a completed turn and review the cutoff. **Create private fork** asks Codex to save a child with the history through that turn, including earlier tool output. The parent stays intact. Both sessions point at the same checkout. Use a separate Git worktree for parallel edits.

When sending is enabled, a new fork offers one read-only question. Choose a model, effort and speed before previewing the message, or keep the default. Take as long as you need to write it. **Preview message** checks the saved tip and opens a ten-minute window to **Send to OpenAI** using your personal account. If confirmation expires, preview again. Drafts stay in this browser tab while the picker is open. Closing the picker or reloading the page discards them.

To return later, look for **First message** on the child in **History & terminal**. Relay rechecks the latest turn when you open it. After sending, choose **Refresh** to check the result. If the reply is lost, check the child in Codex before doing anything else. This flow leaves tasks, project workers and shared memory alone.

This optional integration requires a private, single-user board. Anyone with board access can read the selected projects' titles and message excerpts and create forks. Enabling the second socket also lets that person spend the Codex user's model allowance. Leave both unset on a shared board.

The release includes `relay-personal`. Run it under the account that owns the sessions, behind a Unix socket restricted to the board. Accept one connection per process with stdin and stdout on the socket. Use absolute paths and an exact list of project labels and working directories. Example service commands follow.

~~~text
relay-personal /opt/bin/codex Example /work/example
relay-personal send /opt/bin/codex Example /work/example
relay-personal options /opt/bin/codex
~~~

Set `RELAY_PERSONAL_SOCKET` to the first listener's path. This helper needs no network. Set `RELAY_PERSONAL_SEND_SOCKET` to the second path to enable the first message. Set `RELAY_PERSONAL_OPTIONS_SOCKET` to the third path to enable personal model choices and the weekly meter. The options listener accepts only a fixed account query and takes no checkout paths. Both these listeners need a provider connection. Keep all three separate from the board worker's `RELAY_CODEX_SOCKET`. Keep the original absolute `CODEX_HOME` and the indexed sessions there. Hide personal and project configuration, hooks, plugins, skills and checkouts inside each service. Mask the user's config with an empty file inside the service mount namespace. Even a fork can start configured MCP servers. Keep requests, responses and provider diagnostics out of logs.

The browser calls `POST /api/codex` on demand. The history helper checks exact directories and returns recent metadata or bounded excerpts. The board holds random, single-use confirmations in memory for ten minutes. A fork binds the source and a completed turn. A separate send binds the new child, its parent and its saved tip. The sender checks the tip around resume and checks the provider, model, effort, tier and read-only policy before submitting the message. It acknowledges the started turn and waits for completion for up to 275 seconds. A lost reply never causes an automatic resubmission.

These checks cannot lock out a second, independent Codex process. Leave the new child closed elsewhere during the handoff. The helper uses the Codex 0.179 app-server protocol. A personal fork stays in Codex's session store. Relay's SQLite database and the dedicated worker login stay independent.

The board saves only the child, parent and cutoff IDs in a pending `codex-first-*.json` file in its private state directory. Keep these files private. A restart invalidates preview tokens. Preview checks the tip without requesting messages. The board consumes the pending record under lock before contacting the sender. Even two previews or a lost acknowledgement allow at most one dispatch. A fork created outside Relay has no pending record.

### Read-only MCP tools

The `relay mcp PROJECT` command speaks MCP over standard input and output. Configure it only in a checkout allowed to share the selected project's context with the model. For example, put this in a trusted checkout's local `.codex/config.toml` and start a new Codex session there. Replace the executable path and project label with your own. Keep this file out of shared source control.

~~~toml
[mcp_servers.relay]
command = "/absolute/path/to/relay"
args = ["mcp", "Example"]
enabled_tools = ["relay_open_tasks", "relay_handoff"]
~~~

The two tools take no arguments. `relay_open_tasks` returns up to 20 open tasks with priority items first. The response includes IDs, titles, stages, priority flags and a `more` flag. `relay_handoff` returns the compact project handoff and its source references. Treat board text as project data. Calling these tools may share it with the active model.

The server reads from the existing board on loopback port 8492 and needs `curl` on its path. It starts no listener, worker or Codex session. A separate MCP process is required for each project. The project selection limits these tools only. Other commands available to the same local user retain their usual access.

### Terminal task sync

Enable this only for a trusted checkout. Set `RELAY_TERMINAL_PROJECTS` on the board host to a JSON array of allowed project labels. The existing single-project setting `RELAY_TERMINAL_PROJECT` still works when the array is absent. In the checkout config above, add `"--tasks"` after the project argument and include the following six tools in `enabled_tools`. Restart the MCP client. The original two tools remain read-only.

| Tool | When to use it |
| --- | --- |
| `relay_task` | Read the current revision, brief, latest Guide direction, progress, source revision and claim status. |
| `relay_claim` | Claim a fresh Ready card with its ID and revision. |
| `relay_checkpoint` | Post progress to Activity while retaining the claim. |
| `relay_request_help` | Explain a blocker and hand the card to a human in Blocked. |
| `relay_submit_review` | Put a report in Review for a human decision. |
| `relay_release` | Return the card to Ready without submitting a report. |

Ask the CLI to pick a task, claim it and checkpoint important decisions. Read `relay_task` before changing direction or submitting work. **Guide** changes the revision. When an update conflicts or its result is unclear, read the current card and reconcile the direction before deciding what to do. The CLI reads guidance when it calls the tool. It receives no keystrokes or automatic prompt injections from the board.

All writes use the latest card revision. Checkpoints, help requests and reports take up to 2,000 UTF-8 bytes of text. These entries stay on the board. Omit private logs and credentials. Where delivery is configured, help and review each enqueue one Matrix alert with the project and reason.

A claim belongs to one MCP process. It survives a board restart. If the process exits, use **Release claim** in the task before reclaiming it. This leaves the terminal running. After a help request or change request, return the card to Ready with a direction and claim it again. Use a fresh card for work that already has managed run history.

The CLI operates in its own checkout with its usual permissions. Compare the local commit with `sourceRev` before editing. Use separate worktrees when other sessions may be editing the same files. A card claim coordinates board workers only. A report is unverified local work. Accepting it closes the card without approving files, creating a commit, merging or deploying.

### Shared terminal

Run the separately installed `relay-share` launcher in your terminal. To continue a saved conversation, exit its existing CLI first and run `relay-share resume`.

If your launcher offers a project picker, choose which board project this Codex session should use. This choice sets the eight Relay tools for that process, with automatic task updates. It stays in effect when Codex restores a different working directory. Press Enter to use the usual checkout settings. The choice doesn't change the repository where Codex edits files.

In **History & terminal**, refresh and choose **Open shared terminal**. Close any older terminal tab first. Only one browser can use the share at a time.

- **Board** or selecting a task keeps your terminal attached. Choose **Return to terminal** to resume typing.
- **Full width** hides the task list on wider screens. Narrow screens use the entire workspace.
- **Reconnect** retries the same share. If the launcher has restarted, select the new share in **History & terminal**.
- **Disconnect** releases this browser's connection. Exit the CLI in the original terminal to stop sharing.

Both views control the same terminal and display unsent input. Coordinate typing. Anyone with access to this private view can act with the CLI user's permissions, including approving prompts. Keep secrets and unrelated projects out of the shared terminal. Relay does not capture the terminal stream in task history.

For integrators, set `RELAY_TERMINAL_MARKER` to a private launcher-owned file. While sharing, publish a fresh 32-character lowercase hexadecimal path component there. A launcher that sets a project can append a newline and its exact allowed label. Leave the last line unterminated. Remove it at shutdown. The picker reads this file on refresh and embeds `http://127.0.0.1:8493/<component>/` in a sandboxed frame only on request. The board accepts no arbitrary terminal URLs. Restrict the listener and its client-side forward to the intended OS user. Use an authenticated private tunnel on remote clients. The path alone does not authenticate a user.

## Strata, SubQ, local embeddings and memory

```sh
mkdir -p build
(cd native/http && blood check && blood test && blood build --release -o ../../build/relay-http)
python3 -m unittest test_http test_learning test_memory
```

The host passes the configured URL and one request to `relay-http` over a
pipe. Blood checks the destination, constructs the JSON and reads only the
selected chat credential. The credential must be a regular file up to 8 KiB.
For embeddings, only the accepted correction texts go to the configured
Ollama endpoint at `/api/embed`. No bearer token accompanies them.
The Blood client checks dimensions and finite values, then returns cosine
scores in thousandths. Embedding vectors stay inside the client.

Blood pipes the URL, headers and JSON into curl for
HTTPS or literal IPv4 loopback. The client ignores curl configuration files
and proxy variables, rejects redirects and accepts only successful, bounded
JSON replies. A failed live request stops there. Tests use disposable HTTP
listeners on loopback and temporary credentials.

For [project memory](../PROJECTS.md#search-project-memory), the same binary
uses a fixed search operation on loopback. Session setup, search and
cleanup run in the helper without chat credentials. It checks the response
ID, project and active status before returning bounded text. Unselected
matches are never added to the task. The worker checks the mapped project
and prepared task before search. It verifies the selected text against the
fresh results and checks the revision again when saving the excerpt. The worker reads this snapshot on every turn.

## Verify changes

For development, Python 3.12+ runs the offline snapshot tools and integration tests. Set `RELAY_TEST_WEB="$PWD/build/relay-web"` when running `bash native/release.sh` to include the test-only pipe adapter. Run `python3 -m unittest` to check the native service and compare the workers with the reference fixtures under `testsupport/`. For responsive browser tests, make Node, Playwright and Chromium available and run `python3 browser_test.py`. Set `CHROMIUM` to the browser executable if needed. The test runs a temporary loopback server with simulated providers.

Start the host with `RELAY_DEMO=1` and try **Cadence** with “Fix the 25-minute focus timer”. The host checks the original and edited JSON in a detached Git worktree. Passing edits create local review commits under `refs/relay/reviews/TASK/RUN`. New tasks start from the original fixture. A follow-up can build on the reviewed commit.

**Folio** and **Parcel** add isolated Blood builds on x86-64 NixOS. Put Blood, Bubblewrap, `prlimit` and `nix-store` on PATH. Regenerate the host-specific manifest after toolchain changes. Run the host with the same exported variable.

```sh
mkdir -p build
python3 build_tools.py > build/tools.json
export RELAY_BUILD_TOOLS="$PWD/build/tools.json"
python3 -m unittest -v
python3 browser_test.py
```

Folio checks page counts. Parcel checks shipping costs across two files. The diagram compares actual output before and after a change. Strata can optionally attempt one repair within the call limit. Compilation and execution use separate sandboxes with time and output limits. They share the host kernel. Use a dedicated service user with resource limits and only the supplied fixtures.

Relay consolidates the former code and documentation projects when the board starts. Back up the state directory before upgrading. Conflicting project plans, active milestones or duplicate lesson keys abort the transaction. Source investigations retain their read-only scope.

When native Sessions and task updates are enabled for Relay, choose **Native session** or `--scope session` to track work on the actual checkout. These cards have no managed worker files. Open Sessions and send a request to claim the card by number. A client creating a conversation may include an optional `starter` of up to 4096 UTF-8 bytes. Relay shows it as an editable draft until the first accepted send.

A source bundle enables **Relay** with the **Documentation** scope for both READMEs (use `--scope docs`). With the build manifest the same project offers three code scopes. **Markdown checker** checks links in `docs.blood`. **Task search and reading** tests `navigation.blood` and `tools.blood`. **Worker prompts** reads and edits selected lines in `context.blood` and `contracts.blood` and checks provider requests. The host builds and tests the pinned package in isolation. Enable **Allow read-only repository access** to let the worker request excerpts from the remaining source files.
