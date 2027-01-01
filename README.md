# Relay

Relay is a single-user coding workspace. Guide a worker, review diffs and tests, and save lessons as project skills. The dark browser board and Blood CLI share one task history.

**Experimental.** Inference, Matrix alerts and memory-mcp default to simulations. Use disposable projects for testing.

## Run locally

Build with [Blood 0.0.28](https://github.com/anomalyco/blood/tree/v0.0.28), its matching source tree, Clang and LLVM’s `wasm-ld`. The [native host](native/README.md) uses Git and curl. The browser runs Blood compiled to WebAssembly. A small JavaScript bridge connects the modules to browser events, storage and network APIs.

```sh
export BLOOD_SOURCE=/path/to/blood
export BLOOD_WASM_LD="$(command -v wasm-ld)"
bash native/release.sh
export STATE_DIRECTORY="$PWD/.state"
build/relay-host "$PWD/build" 8492
```

Open [the board](http://127.0.0.1:8492/). It binds to loopback with **no user authentication**. Local processes can start workers. Use a trusted single-user host and an SSH local forward on the same port. Run one server per database. Stop it before upgrading and reuse `STATE_DIRECTORY` for SQLite and review repositories.

Register a project using `PROJECTS.md`. For examples, run `RELAY_DEMO=1 build/relay-host "$PWD/build" 8492`. This seeds three tasks on an empty board. Restart without that flag to hide demos and retain their history.

1. Open a Ready task and inspect **Context**. Use **Assign** to change the model. Choosing a model leaves the worker stopped.
2. Choose **Start worker** and check the destination before confirming. Runs are read-only unless you allow edits in the task copy. A simulated run returns a fixed report.
3. Choose 6, 12 or 24 calls. Follow **Activity** and send a **Guide** to redirect the worker. **Resume worker** continues paused work after confirmation.
4. For a Git-backed edit, open **Changes** to review file diffs and checks, then choose **Accept review**. Approval marks the task Done without merging or deploying. **Follow up** creates a separate Ready task.

**Changes → Download patch** exports the approved commit. For a follow-up, the patch starts at its immediate base. With a local checkout, **Check integration** shows the branch, author, files and checks. **Commit locally** checks again before creating one commit. Push and deployment stay manual.

After a branch advances, use **Check for updates → Refresh snapshot** for new tasks. Existing tasks retain their files. **Rebase task…** previews changes and carries clean edits into a linked Ready task. See `PROJECTS.md` for conflicts and CLI commands.

Open a [**session**](native/README.md#native-conversations) from the board to work with personal Codex in a registered checkout. On wide screens, choose **Split** to watch the task and the conversation together. Select an agent to inspect its events and output rate. Open the model label to check weekly usage or set the next turn. Each project remembers its last choice. Approvals start enabled.

[**History & terminal**](native/README.md#personal-codex-handoff) offers saved threads, resume commands, private forks and optional [live sharing](native/README.md#shared-terminal). Forks share the checkout. Confirm separately before sending a follow-up.

Run `relay mcp "Example"` from a [project-scoped client](native/README.md#read-only-mcp-tools) for tasks and handoffs. With [task sync](native/README.md#terminal-task-sync) enabled, claim work, post progress, ask for help and submit a report.

## CLI

In another terminal, check models and task revisions. The Sundial example uses demo mode.

```sh
./relay board
./relay providers
./relay show 1
./relay add Sundial "Check clock labels on narrow screens"
./relay help
```

Replace uppercase arguments and quote multi-word titles. Refresh the revision after each change. CLI starts are read-only. Review the data sent to OpenAI or SubQ before using `--confirm-cloud`.

```text
./relay add PROJECT TITLE [--assign WORKER MODEL [--effort MODE] [--speed TIER]] [--scope NAME] [--plan REV] [--repository]
./relay assign ID REV WORKER MODEL [EFFORT SPEED]
./relay start ID REV [--budget 6|12|24] [--confirm-cloud] [--session save|continue|temporary] [--repository]
./relay resume ID REV [--budget 6|12|24] [--confirm-cloud] [--session save|continue|temporary] [--repository] [--edit] [--effort MODE] [--speed MODE]
./relay stop ID REV
./relay accept ID REV [COMMIT]
./relay fork ID REV TITLE [--inherit-session]
```

Use `./relay show ID` for the full commit ID required to accept edits. Inspect work with `files ID`, `read ID PATH[:LINE]`, `search ID TEXT` and `history ID`.

## Model connections

New tasks default to **GPT-6.3 Astra · Medium · Standard**. Choose Fast, Max or Ultra when available. GPT-6.2 Astra has its own entry and can offer Ultrafast. Higher settings may consume more allowance. Strata and SubQ Savant 1.5 are explicit choices. Relay never switches providers on failure.

Choose **Model** at creation or **Assign** while Ready. Paused OpenAI workers can change effort and speed on resume.

Check the destination before **Ask** or **Start**. Cloud requests can include code, history and project rules.

- **OpenAI** requires `relay-bridge` and a private Unix socket at `RELAY_CODEX_SOCKET`. A systemd socket with `Accept=yes` starts a fresh `codex app-server` on standard input and output per connection. Use an isolated account with its own Codex sign-in.
- **Strata** uses `RELAY_STRATA=live`, the local chat completions URL in `RELAY_STRATA_URL` and the `strata` credential.
- **SubQ** uses the proxy’s chat completions URL in `RELAY_SUBQ_URL` and the `subq` credential. The proxy forwards requests to SubQ.

Strata and SubQ require `relay-http`. Use HTTPS or `http://127.0.0.1:PORT` with the full endpoint path. Supply each bare bearer token in the named file via systemd `LoadCredential=` or a private `CREDENTIALS_DIRECTORY`. Keep credentials out of Git. OpenAI turns are temporary by default. In **Start worker**, choose **Keep a Codex session** to reuse earlier prompts, code and tool results. **Fork Codex history** pins the latest saved turn for an independent follow-up. See `PROJECTS.md` for retention and recovery. Relay handles the task tools.

## Peek and the source map

The board and [Peek](peek/README.md) share Blood code for grouping tasks. Pick a project and stage, then press **/** to search and **Enter** to open the first match. The [Peek view](http://127.0.0.1:8492/peek/) is read-only. Only static assets use compression and cache revalidation. Private responses use `no-store`.

The optional **Source map** opens a committed Relay snapshot with guided walkthroughs, code search and history. Check the file list in `source_export.py` and preview the exact commit before exporting. Use `--previous PATH` with `--dry-run` to compare an older bundle. The exporter refuses to overwrite a file. The final command uses the optional browser test dependencies below.

```sh
revision=$(git rev-parse 'HEAD^{commit}')
python3 source_export.py "$revision" --dry-run
mkdir -p build
python3 source_export.py "$revision" "build/$revision.json"
RELAY_TEST_SOURCE="$PWD/build/$revision.json" python3 browser_test.py
```

Load the JSON or a gzip copy as the `relay-source` credential and restart the host. Anyone with board access can download it. Browse locally with `./relay source`, `./relay source files` or `./relay source search git_project.pin`.

**Ask** sends a question and up to eight matching excerpts to the selected model when live. Simulated providers show a sample answer. With no matches it skips inference. Inspect each citation before relying on an answer. **Create task** saves the question, cited ranges and original assignment as a Ready task. The answer stays in the tab. These tasks have read-only access to saved excerpts and no checkout access.

## Verify changes

In demo mode, use Cadence for an isolated Git edit or Folio and Parcel to test sandboxed Blood builds. A source snapshot enables **Relay** with a Documentation scope and, with a build manifest, code scopes. Read [the verification guide](native/README.md#verify-changes) for fixtures, isolated builds, browser tests and Python development tools. Installed builds run without Python.

See `PROJECTS.md` for budgets, resuming, registration and patch rules. Run `./relay projects` to list projects, scopes and revisions.

Use `./relay scopes` or create a task with `./relay add Relay "Review search" --scope navigation`. The default scope is `markdown`.

Edits must pass all checks. Code tasks, local or cloud, allow one optional repair for a text mismatch or failed checks within the budget. Read-only tasks report existing failures.

A fork keeps files and activity. Give it new instructions before starting.

## Context and learning

On a Ready task, open **Context → Skill excerpts** to preview local matches and include selected lines. After a run, rate each excerpt in **Context**. Once the review is approved, those ratings help break ties in future suggestions for the same project. See `LIBRARY.md` for search, editing and CLI commands.

Blood selects at most 20,000 UTF-8 bytes for each worker prompt. Save important decisions as checkpoints. The prompt can include up to three approved project rules, recent events and selected older matches. Search **Activity** to recover details. In **Learning**, recurring suggestions from two or more accepted reviews appear first. Review their sources before enabling a rule. Editing an enabled skill returns it to review. Search memory locally. Only excerpts you include go to the worker. Matrix alerts require a separate sender. See `PROJECTS.md` for setup.

Repeat a short **Request changes** instruction on two tasks in one project and accept both after checks pass. **Learning** will suggest a rule with links to your corrections. With an editable skill library, open **Learning → Update library** on a rule backed by an accepted review. Choose an existing guide, edit the proposed bullet and review the Git diff before committing locally.

For a live summary, open **Project handoff** in a plan. Include it via **Context → Preview project handoff** on a Ready task.

On a Ready code task, **Context → Find reviews** searches accepted work in the same project. Preview and include up to two short excerpts. See `PROJECTS.md` for CLI commands.

To import a disposable Codex JSONL export of up to 7.5 MB, use the same state directory as the server.

```sh
RELAY_DEMO=1 build/relay-host "$PWD/build" import Sundial "Review the clock decision" < example.jsonl
```

The importer creates a Ready task from visible user and assistant messages. It skips tool payloads and native thread state. A fork continues independently inside Relay.

## License

[MIT](LICENSE)
