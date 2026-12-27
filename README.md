# Relay

Relay is a single-user workspace for coding tasks. Inspect a worker’s input, guide a run, review a diff alongside test results and turn a useful lesson into a project skill. The dark-first browser board and the Blood CLI share one task history.

**This is an experimental lab.** The included projects are disposable. A fresh checkout simulates inference, Matrix alerts and memory-mcp. Live model connections are optional. Keep personal repositories and sensitive transcripts out of the lab.

## Run locally

Use [Blood 0.0.24](https://github.com/anomalyco/blood), Clang, Python 3.12+, Git and curl. Blood handles the CLI, task rules, context selection and tool validation. A Python standard library host serves the board and manages SQLite, worker runs and model connections. Build the engine before running host tests. The board needs no JavaScript build step.

```sh
blood check
blood test
blood build --release -o relay
python3 -m unittest -v
python3 host.py
```

Open [the board](http://127.0.0.1:8492/). The service listens on loopback and has **no user authentication**. Other processes on the machine can access the board and start workers. Use a trusted single-user host and an SSH local forward on the same port for remote access. Keep one server per database. Set `STATE_DIRECTORY` to choose a private directory for SQLite and review repositories. The default is `.state` under the checkout.

1. Open a Ready task and inspect **Context**. Use **Assign** to change the model. Choosing a model leaves the worker stopped.
2. Choose **Start worker** and check the destination before confirming. Runs are read-only unless you allow edits in the task copy. A simulated run returns a fixed report.
3. Follow **Activity**, send a **Guide** to redirect the next step or stop the run. A run allows six model calls. Restarting the service leaves interrupted tasks Blocked.
4. For a Git-backed edit, open **Changes** to review file diffs and checks, then choose **Accept review**. Approval marks the task Done without merging or deploying. **Follow up** creates a separate Ready task.

In the completed task’s **Changes** tab, choose **Download patch** or run `./relay patch ID COMMIT > change.patch` with the full approved commit ID. A follow-up patch is relative to its immediate base.

## CLI

In a second terminal, inspect the available models and the revision printed beside each task.

```sh
./relay board
./relay providers
./relay show 1
./relay add Sundial "Check clock labels on narrow screens"
./relay help
```

Replace the uppercase arguments below. Writes reject stale revisions. Check the new revision after assigning. CLI starts are read-only. Use `--confirm-cloud` only after inspecting what will be sent to OpenAI or SubQ.

```text
./relay assign ID REV WORKER MODEL [EFFORT SPEED]
./relay start ID REV [--confirm-cloud]
./relay stop ID REV
./relay accept ID REV [COMMIT]
./relay fork ID REV TITLE
```

A Git edit requires the full reviewed commit ID from `./relay show ID` for acceptance. Use `./relay files ID`, `./relay read ID PATH[:LINE]`, `./relay search ID TEXT` and `./relay history ID` to inspect a task. Append a one-based line number for a numbered excerpt.

## Model connections

New tasks default to **GPT-6.3 Astra · Medium · Standard**. Choose Fast, Max or Ultra when available. GPT-6.2 Astra has its own entry and can offer Ultrafast. Higher settings may consume more allowance. Strata and SubQ Savant 1.5 are explicit choices. Relay never switches providers on failure.

Configure the host process for each live connection. Check the destination shown before each **Ask** or **Start**. Cloud requests can include code, task history and approved project rules.

| Worker   | Live configuration                                                                                                                                                                                                                                         |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `openai` | Set `RELAY_CODEX_SOCKET` to a private Unix stream socket. A systemd socket with `Accept=yes` starts a separate `codex app-server` process using standard input and output for each connection. Use an isolated service account with its own Codex sign-in. |
| `strata` | Set `RELAY_STRATA=live` and `RELAY_STRATA_URL` to the local service’s full chat completions URL. Supply the `strata` credential.                                                                                                                           |
| `subq`   | Set `RELAY_SUBQ_URL` to the proxy’s full chat completions URL. Supply the `subq` credential. The proxy forwards requests to SubQ.                                                                                                                          |

For Strata and SubQ, use HTTPS or `http://127.0.0.1:PORT` with the full endpoint path. Supply each bare bearer token in the named file via systemd `LoadCredential=` or a private `CREDENTIALS_DIRECTORY`. Keep credentials out of Git. The OpenAI adapter checks the signed-in account’s catalog and requests an ephemeral, read-only turn for each model call. Relay handles the task tools.

## Peek and the source map

[Peek](peek/README.md) is a read-only Blood WebAssembly dashboard. Filter by stage and open a task on the board. It refreshes every 20 seconds while visible. Build it with the matching Blood sources and WebAssembly linker.

```sh
BLOOD_SOURCE=/path/to/blood BLOOD_WASM_LD=/path/to/wasm-ld bash peek/build.sh
```

The host serves `build/peek` at [Peek](http://127.0.0.1:8492/peek/) when the assets are present.

The optional **Source map** opens a committed Relay snapshot with guided walkthroughs, code search and history. Check the file list in `source_export.py` and preview the exact commit before exporting. Use `--previous PATH` with `--dry-run` to compare an older bundle. The exporter refuses to overwrite a file. The final command uses the optional browser test dependencies below.

```sh
revision=$(git rev-parse 'HEAD^{commit}')
python3 source_export.py "$revision" --dry-run
mkdir -p build
python3 source_export.py "$revision" "build/$revision.json"
RELAY_TEST_SOURCE="$PWD/build/$revision.json" python3 browser_test.py
```

Load the bundle as the `relay-source` credential and restart the host. Anyone with board access can download it. Browse locally with `./relay source`, `./relay source files` or `./relay source search git_project.pin`.

**Ask** sends a question and up to eight matching excerpts to the selected model when live. Simulated providers show a sample answer. With no matches it skips inference. Inspect each citation before relying on an answer. **Create task** saves the question, cited ranges and original assignment as a Ready task. The answer stays in the tab. These tasks have read-only access to saved excerpts and no checkout access.

## Verify changes

For responsive browser tests, make Node, Playwright and Chromium available and run `python3 browser_test.py`. Set `CHROMIUM` to the browser executable if needed. The test runs a temporary loopback server with simulated providers.

Try **Cadence** with “Fix the 25-minute focus timer”. The host checks the original and edited JSON in a detached Git worktree. Passing edits create local review commits under `refs/relay/reviews/TASK/RUN`. New tasks start from the original fixture. A follow-up can build on the reviewed commit.

**Folio** and **Parcel** add isolated Blood builds on x86-64 NixOS. Put Blood, Bubblewrap, `prlimit` and `nix-store` on PATH. Regenerate the host-specific manifest after toolchain changes. Run the host with the same exported variable.

```sh
mkdir -p build
python3 build_tools.py > build/tools.json
export RELAY_BUILD_TOOLS="$PWD/build/tools.json"
python3 -m unittest -v
python3 browser_test.py
```

Folio checks page counts. Parcel checks shipping costs across two files. The diagram compares actual output before and after a change. Strata can optionally attempt one repair within the six-call limit. Compilation and execution use separate sandboxes with time and output limits. They share the host kernel. Use a dedicated service user with resource limits and only the supplied fixtures.

A source bundle enables **Relay docs** for the two README files. With the build manifest, **Relay code** lets you choose an edit scope before starting. **Markdown checker** opens `docs.blood` and checks link handling. **Task search and reading** opens `navigation.blood` and `tools.blood` and checks search results and file reads. Only those files and task context go to the worker. The host compiles the pinned package and tests it in isolation.

See `PROJECTS.md` to register external code and attach a project brief and milestone to selected tasks. Run `./relay projects` to list registered projects, scopes and revisions.

List available scopes with `./relay scopes`. For example, `./relay add "Relay code" "Review search" --scope navigation` creates a Ready task. Omitting the scope selects `markdown`.

A read-only task reports existing failures. Edits must pass every check. You can allow one correction within the same six calls, including for cloud workers.

For both projects, a fork keeps the files and Activity history. Give it fresh instructions before starting.

## Context and learning

See `LIBRARY.md` for the private skill browser.

Blood selects at most 20,000 UTF-8 bytes for each worker prompt. Save important decisions as checkpoints. The prompt can include up to three approved project rules, recent events and selected older matches. Search **Activity** to recover details. In **Learning**, recurring suggestions from two or more accepted reviews appear first. Review their sources before enabling a rule. Editing an enabled skill returns it to review. Shared memory and Matrix delivery remain local previews.

For a live summary, open **Project handoff** in a plan. Include it via **Context → Preview project handoff** on a Ready task.

On a Ready code task, **Context → Find reviews** searches accepted work in the same project. Preview and include up to two short excerpts. See `PROJECTS.md` for CLI commands.

To import a disposable Codex JSONL export of up to 7.5 MB, use the same state directory as the server.

```sh
python3 host.py import Sundial "Review the clock decision" < example.jsonl
```

The importer creates a Ready task from visible user and assistant messages. It skips tool payloads and native thread state. A fork continues independently inside Relay.

## License

[MIT](LICENSE)
