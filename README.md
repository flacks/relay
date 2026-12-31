# Relay

Relay is a single-user coding workspace. Guide a worker, review diffs and tests, and save lessons as project skills. The dark browser board and Blood CLI share one task history.

**Experimental.** Inference, Matrix alerts and memory-mcp default to simulations. Use disposable projects for testing.

## Run locally

Use [Blood 0.0.26](https://github.com/anomalyco/blood/tree/v0.0.26) with its source tree, Clang, Python 3.12+, Git and curl. [Blood](native/README.md) routes HTTP, assembles task views, runs workers and verifies isolated builds. Python coordinates providers and project policy.

```sh
blood check
blood test
blood build --release -o relay
export BLOOD_SOURCE=/path/to/blood
bash native/build.sh build/relay-peek build/relay-worker build/relay-web build/relay-git build/relay-bridge
for p in http runner; do
  (cd native/$p && blood build --release -o ../../build/relay-$p)
done
python3 -m unittest -v
python3 host.py
```

Open [the board](http://127.0.0.1:8492/). The service listens on loopback and has **no user authentication**. Other processes on the machine can access the board and start workers. Use a trusted single-user host and an SSH local forward on the same port for remote access. Keep one server per database. Set `STATE_DIRECTORY` to choose a private directory for SQLite and review repositories. The default is `.state` under the checkout.

1. Open a Ready task and inspect **Context**. Use **Assign** to change the model. Choosing a model leaves the worker stopped.
2. Choose **Start worker** and check the destination before confirming. Runs are read-only unless you allow edits in the task copy. A simulated run returns a fixed report.
3. Choose 6, 12 or 24 calls. Follow **Activity** and send a **Guide** to redirect the worker. **Resume worker** continues paused work after confirmation.
4. For a Git-backed edit, open **Changes** to review file diffs and checks, then choose **Accept review**. Approval marks the task Done without merging or deploying. **Follow up** creates a separate Ready task.

In the completed task’s **Changes** tab, choose **Download patch** or run `./relay patch ID COMMIT > change.patch` with the full approved commit ID. A follow-up patch is relative to its immediate base.

## CLI

In another terminal, check models and task revisions.

```sh
./relay board
./relay providers
./relay show 1
./relay add Sundial "Check clock labels on narrow screens"
./relay help
```

Replace the uppercase arguments below. Quote multi-word arguments such as titles or search text. The board rejects extra arguments and repeated flags on task commands. Writes reject stale revisions. Check the new revision after assigning. CLI starts are read-only. Use `--confirm-cloud` only after inspecting what will be sent to OpenAI or SubQ.

```text
./relay assign ID REV WORKER MODEL [EFFORT SPEED]
./relay start ID REV [--budget 6|12|24] [--confirm-cloud] [--session save|continue|temporary] [--repository]
./relay resume ID REV [--budget 6|12|24] [--confirm-cloud] [--session save|continue|temporary] [--repository] [--edit]
./relay stop ID REV
./relay accept ID REV [COMMIT]
./relay fork ID REV TITLE [--inherit-session]
```

A Git edit requires the full reviewed commit ID from `./relay show ID` for acceptance. Use `./relay files ID`, `./relay read ID PATH[:LINE]`, `./relay search ID TEXT` and `./relay history ID` to inspect a task. Append a one-based line number for a numbered excerpt.

## Model connections

New tasks default to **GPT-6.3 Astra · Medium · Standard**. Choose Fast, Max or Ultra when available. GPT-6.2 Astra has its own entry and can offer Ultrafast. Higher settings may consume more allowance. Strata and SubQ Savant 1.5 are explicit choices. Relay never switches providers on failure.

Configure the host process for each live connection. Check the destination shown before each **Ask** or **Start**. Cloud requests can include code, task history and approved project rules.

- **OpenAI** requires `relay-bridge` and a private Unix socket at `RELAY_CODEX_SOCKET`. A systemd socket with `Accept=yes` starts a fresh `codex app-server` on standard input and output per connection. Use an isolated account with its own Codex sign-in.
- **Strata** uses `RELAY_STRATA=live`, the local chat completions URL in `RELAY_STRATA_URL` and the `strata` credential.
- **SubQ** uses the proxy’s chat completions URL in `RELAY_SUBQ_URL` and the `subq` credential. The proxy forwards requests to SubQ.

Strata and SubQ require `relay-http`. Use HTTPS or `http://127.0.0.1:PORT` with the full endpoint path. Supply each bare bearer token in the named file via systemd `LoadCredential=` or a private `CREDENTIALS_DIRECTORY`. Keep credentials out of Git. OpenAI turns are temporary by default. In **Start worker**, choose **Keep a Codex session** to reuse earlier prompts, code and tool results. **Fork Codex history** pins the latest saved turn for an independent follow-up. See `PROJECTS.md` for retention and recovery. Relay handles the task tools.

## Peek and the source map

The board and [Peek](peek/README.md) share one Blood WebAssembly module. Pick a project and stage, then press **/** to search and **Enter** to open the first match. The board works without WebAssembly too.

```sh
BLOOD_WASM_LD=/path/to/wasm-ld bash peek/build.sh
```

Restart the host and open [Peek](http://127.0.0.1:8492/peek/). Only static assets use compression and cache revalidation. Private responses use `no-store`.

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

Folio checks page counts. Parcel checks shipping costs across two files. The diagram compares actual output before and after a change. Strata can optionally attempt one repair within the call limit. Compilation and execution use separate sandboxes with time and output limits. They share the host kernel. Use a dedicated service user with resource limits and only the supplied fixtures.

A source bundle enables **Relay docs** for both READMEs. With the build manifest, **Relay code** offers three scopes. **Markdown checker** checks links in `docs.blood`. **Task search and reading** tests `navigation.blood` and `tools.blood`. **Worker prompts** reads and edits selected lines in `context.blood` and `contracts.blood` and checks provider requests. The host builds and tests the pinned package in isolation. Enable **Allow read-only repository access** to let the worker request excerpts from the remaining source files.

See `PROJECTS.md` for budgets, resuming, registration and patch rules. Run `./relay projects` to list projects, scopes and revisions.

List available scopes with `./relay scopes`. For example, `./relay add "Relay code" "Review search" --scope navigation` creates a Ready task. Omitting the scope selects `markdown`.

Edits must pass all checks. Code tasks, local or cloud, allow one optional repair for a text mismatch or failed checks within the budget. Read-only tasks report existing failures.

For both projects, a fork keeps the files and Activity history. Give it fresh instructions before starting.

## Context and learning

On a Ready task, open **Context → Skill excerpts** to preview local matches and include selected lines. After a run, rate each excerpt in **Context**. Once the review is approved, those ratings help break ties in future suggestions for the same project. See `LIBRARY.md` for search, editing and CLI commands.

Blood selects at most 20,000 UTF-8 bytes for each worker prompt. Save important decisions as checkpoints. The prompt can include up to three approved project rules, recent events and selected older matches. Search **Activity** to recover details. In **Learning**, recurring suggestions from two or more accepted reviews appear first. Review their sources before enabling a rule. Editing an enabled skill returns it to review. Search memory locally. Only excerpts you include go to the worker. Matrix alerts require a separate sender. See `PROJECTS.md` for setup.

Repeat a short **Request changes** instruction on two tasks in one project and accept both after checks pass. **Learning** will suggest a rule with links to your corrections. With an editable skill library, open **Learning → Update library** on a rule backed by an accepted review. Choose an existing guide, edit the proposed bullet and review the Git diff before committing locally.

For a live summary, open **Project handoff** in a plan. Include it via **Context → Preview project handoff** on a Ready task.

On a Ready code task, **Context → Find reviews** searches accepted work in the same project. Preview and include up to two short excerpts. See `PROJECTS.md` for CLI commands.

To import a disposable Codex JSONL export of up to 7.5 MB, use the same state directory as the server.

```sh
python3 host.py import Sundial "Review the clock decision" < example.jsonl
```

The importer creates a Ready task from visible user and assistant messages. It skips tool payloads and native thread state. A fork continues independently inside Relay.

## License

[MIT](LICENSE)
