# Project plans and pinned code

Filter the board to a registered code project and open **Project plan**. Use the brief for constraints that apply across tasks. Set one current milestone, such as “Validate routing options”. The brief allows 480 UTF-8 bytes and the title allows 160.

Choose **Include project plan** on a new task to preview and attach the saved revision. The box starts unchecked. You can inspect the exact brief and milestone in **Context** before starting a worker. If the plan changes before you create the task, refresh and review it again. Existing tasks keep their copies.

Progress counts attached tasks that reached Done. A patch awaiting review still counts toward the total. Closing a milestone moves it to history and keeps the project brief. A new milestone starts with its own count.

```sh
./relay projects
./relay plan "SubQ Proxy"
# Use the revision shown by the plan command.
./relay add "SubQ Proxy" "Validate Responses flags" --plan 1
```

## Register a project

The operator installs a bundle from a trusted commit. The first external profile, `subq-routing`, permits the worker to read and edit only `policy/routing.blood`. The build also needs `policy/package.blood`. The host builds a detached copy and checks the policy with offline examples. These checks cover routing decisions. Test the Rust transport and live upstream separately before release.

Follow the README to build Relay and set `RELAY_BUILD_TOOLS`. Set `repo` to the repository root and `revision` to a reviewed full Git commit ID. Use a private directory outside the checkout for `bundles`.

```sh
install -d -m 700 "$bundles"
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "SubQ Proxy" --profile subq-routing --dry-run
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "SubQ Proxy" --profile subq-routing --output "$bundles/relay-project-subq"
RELAY_PROJECTS_DIR="$bundles" python3 host.py
```

The exporter reads committed files only and refuses to overwrite an existing bundle. Review the contents before installation. The host trusts the operator to supply the correct revision. Keep credentials and private data out of the files. At startup the host loads files named `relay-project-*` from the selected directory, falling back to the systemd credentials directory. Use distinct project names.

To update a pin, stage a new export separately, replace the installed file when workers are idle and restart the host. Existing tasks keep the original source and any attached plan. A follow-up keeps its parent’s source and starts without a plan.
