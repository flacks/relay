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

## Saved Codex sessions

On a live OpenAI task, select **Keep a Codex session** when starting or resuming. This stores the conversation under the dedicated Codex login. Each task shows its saved turn count. **Context** previews the next Relay prompt. Codex can also use earlier inputs and responses, including code, skill excerpts and tool results no longer in that preview. Keep checkpoints for important decisions because long conversations can be compacted.

- **Continue** reuses the confirmed conversation on the same model. A new run still needs its own call budget, edit permission and file reads.
- **Fork Codex history** pins the latest confirmed turn when you create the follow-up. The child stays Ready. Its first confirmed start creates an independent Codex thread through that turn, even if the parent has advanced. A plain fork keeps the usual Relay files and activity without linking a Codex thread.
- **Detach session** runs with Relay context alone and removes the task link. It leaves the saved conversation in Codex. Detach before switching the run to another model or provider, or use a plain fork to keep the original link.
- If Stop, a restart or new guidance supersedes a reply, Relay ignores that reply. The next call branches at the last confirmed turn. With no confirmed turn, there is no history to recover.

Use a dedicated app-server login with local shell, web search and plugins disabled. Keep its state private and separate from the board. Only the board server stores the thread and turn references. The clients cannot supply an arbitrary thread ID. JSONL import remains a separate transcript-only operation.

Use the latest revision from `./relay show ID` for every command. Choose **one** of these actions at the appropriate stage.

```text
./relay start ID REV --confirm-cloud --session save
./relay resume ID REV --confirm-cloud --session continue
./relay fork ID REV TITLE --inherit-session
./relay start CHILD_ID REV --confirm-cloud --session continue
./relay start ID REV --confirm-cloud --session temporary
```

## Pick up a project

In the project plan, expand **Project handoff**. Relay assembles a short summary from the board when you open it. It shows progress for the current milestone or the most recently closed one. It brings together operator checkpoints, blocked work, failed checks, accepted outcomes and prioritized tasks. **Findings** marks an accepted report with failing checks. A review marked **Accepted** may still need integration. Follow a source link for the full history.

On a Ready task, **Context → Preview project handoff** ranks the same project’s history against the task, files and milestone. This leaves out the current task and any reviews you already included. Old revisions may describe different code. Relay reads the local board without calling a model or shared memory. Private notes, raw logs and pending reports stay out of the summary. Titles, checkpoints and accepted reports can still contain sensitive details.

Choose **Include handoff** to save the displayed text. It takes one of the two context slots shared with prior reviews, skill excerpts and project memory. A handoff uses up to 640 UTF-8 bytes. New activity cannot change the saved copy. If the preview changes before inclusion, reopen it first. To refresh a saved copy, remove it and preview again while the task is Ready. A fork starts without it. The start dialog shows the text that goes to your selected provider.

```sh
./relay handoff "Example"
./relay preview-handoff ID
./relay include-handoff ID REV VERSION
./relay show ID
./relay remove-handoff ID REV VERSION
```

Use the task’s current revision for `REV`. Use the task preview’s `version` to include it and the saved `handoff.version` to remove it. A project overview cannot be attached directly.

## Reuse an accepted review

Open a Ready task in a registered code project and select **Context → Find reviews**. Relay ranks up to eight results from the same project, including closed milestones. The default ordering uses task wording, shared paths and the attached milestone. Search by keyword, file or exact task number such as `#17`. Search runs locally and leaves no saved query.

Read the excerpt and follow **View task** to check its source. Choose **Include** to save a copy with this task. Each review uses one of two shared context slots and holds up to 640 UTF-8 bytes. An excerpt shows the original source revision, changed paths when present, check totals and part of the worker’s report. **Different revision** means you should verify that the earlier result still applies. An accepted report may describe findings that have since changed.

Only selected excerpts are added to the worker input. Check the preview before starting a cloud worker. A follow-up starts with no selected excerpts. **Remove** takes the excerpt out of future prompts. It cannot recall a previous request or erase information already quoted in a past report. These actions leave shared memory and project skills alone.

```sh
./relay reviews ID
./relay reviews ID "routing"
./relay include-review ID REV SOURCE SOURCE_REV
./relay show ID
./relay remove-review ID REV SOURCE SOURCE_REV
```

Use the Ready task’s numeric ID and latest revision for `ID` and `REV`. Each selection change advances that revision. For `SOURCE` and `SOURCE_REV`, use the numeric `id` and `rev` on the search result or the attached copy.

## Search project memory

On a Ready code task, open **Context → Search project memory**. Enter a phrase and choose **Search**. Relay sends the phrase and the configured project key to a local memory-mcp server. It never submits the task title or files for search. The server may use its own embedding service, so check that service before entering private text.

Review up to three active matches. **Include excerpt** checks the result again and saves that exact excerpt in one of the two shared context slots. You can include one memory per task, up to 420 UTF-8 bytes. The query and unselected results are discarded. A later change to the original memory leaves this copy intact. Remove it from a Ready task to search again.

Check the excerpt in the start dialog. Starting or resuming sends it to the selected worker, including a cloud provider if selected. A fork starts without the attachment. An inherited Codex session can still contain earlier prompts. Learning can preview an outgoing memory, but Relay has no live write operation.

To enable search for a registered code project, set both variables on the board host. Use the exact, case-sensitive memory project key. Unmapped projects have no search. The client accepts only HTTP on IPv4 loopback at the path below and calls only `search_memories`.

```sh
export RELAY_MEMORY_URL=http://127.0.0.1:8646/mcp
export RELAY_MEMORY_PROJECTS='{"Example":"example"}'
```

The CLI uses the same task revisions and previews. Read the new revision after including or removing an excerpt. Confirm an attached memory with `--with-memory` when starting or resuming. CLI search phrases may appear in shell history.

```sh
./relay memories ID REV "clock tests"
./relay include-memory ID REV VERSION "clock tests"
./relay show ID
./relay remove-memory ID REV VERSION
```

## Review project skills

Open **Learning** or run `./relay skills` to see proposals. A worker can suggest a rule when checks pass. A second accepted task with the same rule in the same project moves the proposal to the top. One-offs stay available. Open the source tasks to see the original wording and checks. Relay shows up to six recent examples and counts all qualifying tasks.

When a suggestion recurs, open it to see a proposed library update. Relay highlights guides used on at least two supporting tasks, excluding uses you marked **Not useful**. It ranks repeated use ahead of text matches and shows the reason beside each guide. Choose a guide to draft a change, review the diff and confirm the local commit. Neither opening a proposal nor accepting a task changes your library. If the rule or its evidence changes before you commit, reopen Learning to review it again.

Matching runs locally. It recognizes small wording changes such as a missing article in plain prose. It preserves technical strings and word order. Different phrasing can produce separate suggestions. A retry, an inherited fork history or a failed check cannot add a second vote. Older boards may lack evidence when a repeat was never recorded.

Edit a rule, save it and explicitly enable it to use it on future runs. Each project can have three active skills. Code and documentation tasks allow 360 UTF-8 bytes per rule. Longer drafts can be saved up to 1,200 bytes. Editing an enabled skill returns it to review. Changing the rule’s meaning starts a separate evidence count. Restore the original wording to see its earlier sources again. Dismiss a proposal to suppress future matches. Only the enabled text goes into worker prompts. This workflow makes no external requests or shared memory writes.

```sh
./relay skills "Example"
./relay skill ID REV save "Check narrow screens before approval."
./relay skill ID REV enable
./relay skill ID REV disable
./relay skill ID REV dismiss
```

Each change requires the skill's current numeric `id` and `rev`. Read the new revision before the next action.

## Pause and resume work

In **Start worker**, choose 6, 12 or 24 model calls. Six is the default every time. A call can request one tool, submit a patch, ask for help, pause with a short note or finish. A larger allowance can cost more. The last call is reserved for finishing or pausing. Relay leaves a valid tool request on that last call unapplied and pauses the task.

**Stop worker** pauses the run. Late replies are ignored. After a service restart, any interrupted task waits for confirmation. Check **Activity** for the last completed step. Task files, progress and evidence are saved together. After a resume, the previous progress line stays visible until the next observation. The line counts up to 24 completed tools in the current run and shows the last tool and recent edit targets. Queries and results stay in **Activity**. Your own checkpoint stays separate. Add a **Guide** to steer the next run.

Choose **Resume worker** to confirm a new allowance for the same model, task copy and edit mode. For a paused OpenAI worker, change effort or speed in that dialog or pass, for example, `--effort high --speed standard`. Omitting an option keeps the previous setting. Targeted edits need fresh reads. A resume does not replay an unfinished request or grant approval. For a different model or edit mode, choose **Return to Ready** and review the next start. A validation error or a question from the worker also requires your direction before restarting.

```sh
./relay show ID
./relay resume ID REV --budget 12
```

Add `--edit` when resuming an edit, `--confirm-cloud` for a cloud provider and `--repository` for attached read-only files. Use the latest revision. The API represents a resumable task as `stage="Blocked"` with `paused=true`.

## Review a patch

A worker can submit up to four replacements in one patch. Each must match exactly once in the original file or, for targeted edits, within the specified lines. Multiple replacements in one file can appear in any order if they do not overlap. Relay applies the whole patch or skips it, preserving earlier edits.

In **Start worker**, enable edits to unlock **Allow one repair** where available. This gives the worker one chance per run to correct missing or ambiguous text matches or address failed checks. It needs two calls left to edit and finish. Repairing a failed check after a targeted edit also needs a call to reread the changed lines. After a mismatch, the corrected patch must cover all the original files together. Invalid targets and permission errors still stop the run. Check **Activity** for the reason and **Changes** for the final diff.

### Commit an accepted patch locally

Open **Changes** on a completed edit and choose **Check integration**. Inspect the diff, branch tip, source revision, Git identity and checks. A newer tip is fine when the source is still in its history and every checked input matches. Select **Commit locally** only when you're ready for Relay to update that checkout. The commit message uses a filename or file count and a `Relay-Review` trailer with the approved ID. Task titles stay private. Keep editors and other Git clients idle during the update.

From the CLI, use the full approved commit ID. Preview returns the confirmation token. Keep it private and use it only after inspecting the preview.

```sh
./relay preview-integration ID COMMIT
./relay integrate ID COMMIT --confirm TOKEN
```

Confirmations expire after ten minutes or a host restart. Each works once. If the branch tip or identity changes, check again. The checkout must be clean, including untracked files. Resolve local work yourself. If a checked file differs, review a fresh snapshot. A follow-up requires its predecessor's changes in the checkout.

If a reply is interrupted, reopen **Changes** and check again. A completed integration shows the actual local commit ID. If the checkout is dirty, inspect the files, index and branch history before taking any other action. Relay never resets your changes. Approval and local integration are separate, and neither pushes nor deploys. See `native/README.md` for checkout configuration.

## Register a project

Build Relay as described in the README. Set `repo` to the repository root and `revision` to a reviewed full Git commit ID. Use a private directory outside the checkout for `bundles`.

### Refresh a snapshot while work continues

For a registered `files` or `ranges` project with a matching checkout helper and no separate read-only references, select the project in the sidebar. Relay checks the branch tip once and indicates if it moved. Choose **Check for updates** to compare it with the current snapshot. Review the branch, previous and proposed revisions, and changes to selected files. If only unrelated commits landed, the preview shows no file changes. Choose **Refresh snapshot** to use the displayed revision for new tasks.

You can leave your editor open. Relay reads the configured local branch directly from Git, even if you have switched to another branch. It ignores uncommitted work, including staged changes. It never fetches or pushes. If another session commits while you review or another client refreshes first, check again. Rewritten or unrelated history, missing files, symlinks and out-of-budget changes require operator review. A failed validation leaves the previous selection in place.

For the CLI, first get the full registered revision from `projects`. Keep the one-use confirmation token private.

```sh
./relay projects
./relay preview-refresh Example SOURCE
./relay refresh Example SOURCE --confirm TOKEN
```

After a lost reply or storage error, check the registered revision before retrying. A preview expires after ten minutes or a service restart. Workers already running, saved tasks and forks retain their own snapshots. To work on new code, create a new task after refreshing. **Commit locally** still requires a clean checkout and a separate confirmation.

### Rebase an existing task

After refreshing the project, open an older task and choose **Rebase task…**. The preview separates changes on the registered branch from edits that would carry forward. It reads committed files even while you have other edits staged or open.

- **Snapshot changes** shows what changed between the task’s original revision and the current project snapshot. If only unrelated files changed, the revision still advances.
- **Task edits carried forward** shows the remaining patch against the new snapshot. Relay uses a three-way merge and skips changes already present. A conflict lists the affected paths and blocks creation. Resolve those changes separately, refresh the project and preview again.
- **Fork saved Codex history** is optional and starts unchecked. When available, it pins the last confirmed turn. Codex receives the fork request only when you start the new task with that history. Earlier turns may contain private context and outdated observations.

Choose **Create Ready task** to keep the title, assignment and activity history in a linked child. Existing plans, attached context, feedback and approvals stay on the original. The new worker starts with the current files. Include prior decisions explicitly through the handoff or a saved conversation. For a carried patch, enable edits when you start the task and review the new checks before accepting it. The checkout stays untouched through rebase.

This works for refreshable selections with the same paths and scope. Stop an active worker and resolve pending scope changes first. If another client confirms, the task changes, the branch advances or ten minutes pass, preview again. Check the board for the new task if the reply was lost.

Use the task ID and revision from `board` and the full destination revision from `projects`. Keep the preview token private.

```sh
./relay preview-rebase ID REV TARGET
./relay rebase ID REV TARGET --confirm TOKEN
# To opt in, append --inherit-session to the confirmation command.
```

### Selected files

For a project without a dedicated test runner, use the `files` profile. Choose one to eight exact relative paths from the same commit. Relay accepts regular non-executable files with recognized text extensions. Paths and contents together may use up to 13,000 UTF-8 bytes. Review every file before enabling cloud inference. Filename filters cannot detect credentials embedded in ordinary source.

```sh
install -d -m 700 "$bundles"
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "Example" --profile files --file README.md --file web/Cargo.toml --dry-run
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "Example" --profile files --file README.md --file web/Cargo.toml \
  --output "$bundles/relay-project-example"
RELAY_PROJECTS_DIR="$bundles" build/relay-host "$PWD/build" 8492
```

The worker receives the selected files and task context. Relay’s Git helper checks for merge conflict markers and parses JSON and TOML files. JSON allows up to 128 levels of nesting. The TOML 1.0 parser accepts signed 64-bit integers. These are static checks only. Run the project's build and tests independently before integrating a patch. The server never loads build instructions from a bundle.

### Targeted edits in larger files

Choose `ranges` for one to eight editable files totaling up to 128 KiB, including paths. The same file filters and static checks apply. Preview the selection before installing it as above.

```sh
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "Example" --profile ranges --file src/options.ts --file README.md --dry-run
```

The worker starts with filenames and task context. Ask it to search for a symbol, read its definition and update the relevant lines together. To inspect lines 32 through 40 yourself, run `./relay read ID src/options.ts:32 40`. Both endpoints are inclusive. A long result may need another page.

Only a worker read in the current run makes a line editable. Search hits, previous runs and shortened lines do not count. Lines over 1,600 UTF-8 bytes cannot be edited. Each replacement names its first line and must match the exact text across complete lines the worker has read. A change clears read access for further edits to that file until the worker reads it again. Navigation, edits and finishing share one budget. Review the Git diff before integrating.

**Relay → Worker prompts** uses the same line rules with isolated build and provider checks. Select it with `--scope context`.

### Read beyond the edit scope

In **New task**, expand the read-only file list and check **Allow read-only repository access** if the selected provider may receive excerpts from any listed file. This starts unchecked. Review the list again at **Start worker**. Relay keeps the snapshot on the board host. The provider receives task context and requested results, including paths and line numbers. Whole-file scopes also send the editable files. Activity retains results. Follow-ups inherit the same snapshot. Start a new task to use a different revision or remove access.

**Relay** offers the rest of the curated source bundle. For another project, add exact committed paths to the `files` or `ranges` profile with `--reference`. These paths stay outside the editable checkout and static checks unless you approve their inclusion. Review their contents before registering them.

```sh
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "Example" --profile files --file README.md \
  --reference src/options.ts --reference tests/options.ts --dry-run
# After reviewing, replace --dry-run with --output as above and load the bundle.
./relay projects
./relay add "Example" "Check the documented option defaults" --repository
./relay files ID
./relay search ID default
./relay read ID src/options.ts:32
./relay show ID
./relay start ID REV --confirm-cloud --repository
```

For a local model omit `--confirm-cloud`. CLI starts are read-only. For a second page append the suggested numeric offset to `search ID TEXT` or `files ID DIR` (use `.` for the root). Reads use one-based lines. Long lines are shortened. Literal search shows text around the match.

External bundles allow up to 96 references totaling 512 KiB including paths, with 768 KiB for the encoded JSON. For the `files` profile with references, initial edit targets including paths must fit 11,000 UTF-8 bytes. Whole-file tasks with repository access keep that limit throughout the run to reserve room for results within each 20,000-byte prompt. Navigation counts toward the call limit.

For systemd, compress the reviewed source export with `gzip -n -c build/REV.json > build/REV.json.gz` before installing the credential. Relay accepts up to 4 MiB of uncompressed source. Keep the total of installed credentials within the service manager's budget.

### Review additional files

Start with a narrow target and opt in to repository access. For example, ask the worker to check a documented default against the implementation and request the file if both need edits. A worker can request one to four additional paths after reading each one in the current run. A search hit, a read in another run or opening the file yourself doesn't count.

**Scope review** pauses the task. Compare the reason, added paths, sizes and proposed checks against your goal. Choose **Approve scope** to add exactly those files to this task copy or **Decline** to retain the current selection. Both keep any edits already made and return to Ready. You can change the worker or add guidance before starting again. To permit changes, select **Allow edits** in the new start dialog. Each affected line must be read again.

Use the task revision and the `scopeRequest.version` from the same `show` result. Choose one decision.

```sh
./relay show ID
./relay approve-scope ID REV VERSION
./relay deny-scope ID REV VERSION
```

- **Relay** can combine individual files from the Markdown checker, navigation and prompt scopes, plus `source.blood`. Relay builds the release in isolation and runs the applicable checks. The worker cannot choose a command.
- **Selected files and ranges** can expand to eight files and 128 KiB including paths. The expanded task uses line reads and static checks only. The registration must still match the snapshot. Expand before inheriting a changed base from an earlier external commit.
- The approved selection follows a fork. A pending request must be resolved before forking. Neither decision changes the operator's registration, working checkout or another task.

### SubQ routing

Set `RELAY_BUILD_TOOLS` as described in the README. The dedicated `subq-routing` profile permits the worker to read and edit only `policy/routing.blood`. The build also needs `policy/package.blood`. The host builds a detached copy and checks the policy with offline examples. Test the Rust transport and live upstream separately before release.

```sh
install -d -m 700 "$bundles"
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "SubQ Proxy" --profile subq-routing --dry-run
python3 project_bundle.py --repo "$repo" --revision "$revision" \
  --project "SubQ Proxy" --profile subq-routing --output "$bundles/relay-project-subq"
RELAY_PROJECTS_DIR="$bundles" build/relay-host "$PWD/build" 8492
```

### Updating a registration

The exporter reads committed files only and refuses to overwrite an existing bundle. Review the contents before installation. The host trusts the operator to supply the correct revision. Keep credentials and private data out of the files. At startup the host loads files named `relay-project-*` from the selected directory, falling back to the systemd credentials directory. Use distinct project names.

To update a pin, stage a new export separately, replace the installed file when workers are idle and restart the host. Existing tasks keep the original source and any attached plan. A follow-up keeps its parent’s source and starts without a plan. Changing the selected paths preserves earlier reviews and disables new runs on old selections. Create a fresh task to use the new files.

## Matrix alerts

Open **Delivery** on a task to see which alerts are local previews, queued, waiting for another attempt or accepted by Matrix. A sent alert means the sender confirmed it with the homeserver. Check your device separately for decryption and push notifications.

Matrix delivery is off by default. To enable it, set `RELAY_MATRIX_SOCKET` on the board process to a private Unix stream socket served by your own paired sender. Live workers on pinned code, documentation and registered projects can request review, testing or intervention. Demo projects, simulated providers and memory requests stay local. Existing previews are never sent retroactively. A worker pause, extra file request, interruption or exhausted budget sends “Intervention required”. Choosing **Stop** is silent.

Each connection carries one newline-terminated JSON object like this one.

```json
{"ID":"relay-18","Project":"Relay","Reason":"Review requested"}
```

The sender should restrict access to the board process, validate projects and reasons, verify the room and trusted devices, and encrypt only the project and reason. Keep account credentials separate from the board. Use the ID as a stable transaction identifier across retries. Reply with `{"OK":true}` and a newline only after the server accepts the event. Unconfirmed attempts retry with increasing delays up to 15 minutes, including after a restart.

### Reviewing device changes

With a paired sender, choose **Delivery → Matrix devices** on any task. Relay checks the list while it’s open. The sender can prune devices that Matrix confirms were removed, even when it checks before an alert. Offline devices remain trusted. New devices and changed keys need approval. Check new or changed devices against your Matrix client's session list and fingerprints. Device names are labels and can be changed. A device with an existing encrypted session may still have notifications muted.

Approval replaces the sender's trusted set with the current devices you reviewed. If the list changes during review, reload it and check again. Leave changes pending if you don't recognize them. Resolve unfamiliar sessions in Matrix before confirming. The board retries waiting alerts after approval.

The socket also accepts `{"Action":"devices"}` and `{"Action":"approve","Version":"…"}`. A successful reply adds a `Review` object to the acknowledgement. It contains a `version` (64 lowercase hexadecimal characters) and a `devices` array. Each device has an `id`, display `name`, public Ed25519 `key`, `state` (approved, new, changed or removed), and `ready` and `optional` flags. Never accept a replacement room or keys from the board. Fetch fresh state, compare the reviewed version and validate the account, room and membership on the sender before updating trust.

Only grant the board to operators authorized to change the alert recipients. Keep it behind private access controls.
