# Project plans and pinned code

Filter the board to a registered code project and open **Project plan**. Use the brief for constraints that apply across tasks. Set one current milestone, such as “Validate routing options”. The brief allows 480 UTF-8 bytes and the title allows 160.

Choose **Include project plan** on a new task to preview and attach the saved revision. The box starts unchecked. You can inspect the exact brief and milestone in **Context** before starting a worker. If the plan changes before you create the task, refresh and review it again. Existing tasks keep their copies.

Progress counts attached tasks that reached Done. A patch awaiting review still counts toward the total. Closing a milestone moves it to history and keeps the project brief. A new milestone starts with its own count.

Expand **Summary** in the plan to see counts by status, open work and recent approvals. Select a row to inspect its task in a new tab. Each summary lists up to 12 tasks and links checks to the reviewed files. It reads local task records on demand. It makes no model calls and writes nothing to shared memory.

```sh
./relay projects
./relay plan "SubQ Proxy"
./relay milestone "SubQ Proxy"
# Append a milestone ID to inspect a specific milestone, including a closed one.
./relay milestone "SubQ Proxy" 1
# Use the revision shown by the plan command.
./relay add "SubQ Proxy" "Validate Responses flags" --plan 1
```

## Register a project

Build Relay as described in the README. Set `repo` to the repository root and `revision` to a reviewed full Git commit ID. Use a private directory outside the checkout for `bundles`.

### Selected files

For a project without a dedicated test runner, use the `files` profile. Choose one to eight exact relative paths from the same commit. Relay accepts regular non-executable files with recognized text extensions. Paths and contents together may use up to 13,000 UTF-8 bytes. Review every file before enabling cloud inference. Filename filters cannot detect credentials embedded in ordinary source.

```sh
install -d -m 700 "$bundles"
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "Example" --profile files --file README.md --file web/Cargo.toml --dry-run
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "Example" --profile files --file README.md --file web/Cargo.toml \
  --output "$bundles/relay-project-example"
RELAY_PROJECTS_DIR="$bundles" python3 host.py
```

The worker receives the selected files and task context. The host checks for merge conflict markers and parses JSON and TOML files. These are static checks only. Run the project's build and tests independently before integrating a patch. The server never loads build instructions from a bundle.

### SubQ routing

Set `RELAY_BUILD_TOOLS` as described in the README. The dedicated `subq-routing` profile permits the worker to read and edit only `policy/routing.blood`. The build also needs `policy/package.blood`. The host builds a detached copy and checks the policy with offline examples. Test the Rust transport and live upstream separately before release.

```sh
install -d -m 700 "$bundles"
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "SubQ Proxy" --profile subq-routing --dry-run
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "SubQ Proxy" --profile subq-routing --output "$bundles/relay-project-subq"
RELAY_PROJECTS_DIR="$bundles" python3 host.py
```

### Updating a registration

The exporter reads committed files only and refuses to overwrite an existing bundle. Review the contents before installation. The host trusts the operator to supply the correct revision. Keep credentials and private data out of the files. At startup the host loads files named `relay-project-*` from the selected directory, falling back to the systemd credentials directory. Use distinct project names.

To update a pin, stage a new export separately, replace the installed file when workers are idle and restart the host. Existing tasks keep the original source and any attached plan. A follow-up keeps its parent’s source and starts without a plan. Changing the selected paths preserves earlier reviews and disables new runs on old selections. Create a fresh task to use the new files.
