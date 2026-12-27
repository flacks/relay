# Private skill library

The library reads a snapshot of reusable skills from Git. Open **Skill library** on the board to browse by category. Press `/` to search across categories. Choose a result to jump to the matching line or use **References** to switch documents. **Metadata** expands the original guide header.

The catalog includes each skill’s description and its reference paths. The reader loads a document only when you open it. Raw HTML, external links and fenced commands are inert. Searches use the local snapshot, return one hit per file and show up to 40 matches. A skill name or an exact reference filename gets priority. A search for several terms can match words in a path and on the same line of text.

```sh
relay library
relay library search "clock"
relay library read testing/clock
relay library read testing/clock references/rollover.md
```

Commands use the currently loaded snapshot. The browser checks the revision on every search and read. Reload after the server changes revisions.

**Learning** manages small, approved rules scoped to individual projects. The library is independent. A library search, document or description is never automatically included in a task, a worker request or shared memory. Anyone with access to this board can read the entire installed snapshot. Only enable it on a private single-operator service.

## Use a skill on one task

Open **Context → Skill excerpts** on a Ready task. Matching runs locally and leaves the task unchanged. Relay compares the title, project, file names, checkpoint and milestone against skill names and descriptions. It shows up to three matches with the words that led to each. Complete names take priority, followed by distinctive name terms and combinations of related terms. A partial name in a checkpoint or milestone needs another matching term. Generic wording alone can leave the list empty.

Choose **Find skill** to search for a name or topic. Combine them to narrow the passage. For example, try `clock rollover`. The picker searches guides only. It skips YAML headers, fenced blocks, headings and lines too long for an excerpt. It can match a heading and show the paragraph underneath. Follow the line link to check the source at the displayed Git revision.

1. Expand a suggestion and read the exact passage. Check for private details, especially when using a cloud model.
2. Choose **Include excerpt** to save those lines on this task. Each skill can supply one passage of up to 560 UTF-8 bytes. Guides, handoffs and prior reviews share two slots. Enabled project rules are separate.
3. Check **Next model input** or open **Start worker** to review the selection again. Starting sends the selected text to the chosen provider as advisory guidance. No linked references or matching metadata are added.
4. Choose **Remove excerpt** while the task is Ready to stop including it. The saved snapshot persists through edits to the library and retries of this task. A fork starts without attachments. Reports and activity can still quote earlier work.

The CLI returns the same previews as JSON. Use the task’s current revision and the preview’s `id`, `line` and `version`. For removal use the saved entry in `relay show ID`.

```sh
relay guides ID REV
relay guides ID REV "clock rollover"
relay include-guide ID REV SKILL LINE VERSION
relay show ID
relay remove-guide ID REV SKILL LINE VERSION
```

## Publish a snapshot to your own board

Keep the skills repository outside the Relay checkout. Commit and review changes there. The exporter reads only regular, non-executable `CATEGORY/NAME/SKILL.md` files and `CATEGORY/NAME/references/**/*.md` from one full commit ID, including direct children of `references/`. Directory names use ASCII letters, numbers, dots, underscores and hyphens and start with a letter or number. Scripts, templates, working changes and Git history stay out of the export. A Markdown file may still contain private information. Check the commit before sharing it with the board.

Run the following commands from the Relay checkout, setting `repo` to your library checkout.

```sh
rev=$(git -C "$repo" rev-parse HEAD)
python3 library_export.py --repo "$repo" --revision "$rev" --dry-run
# Use a new file in a private directory outside both checkouts.
python3 library_export.py --repo "$repo" --revision "$rev" --output "$snapshot"
```

The export is capped at 4,096 files, 256 KiB per document and 16 MiB total. Keep it outside build inputs, caches and version control. Set `RELAY_LIBRARY` to the read-only file path available to the board process. Restart the idle board to load the snapshot. A service with home directory isolation can bind just the file from a private directory into its mount namespace. No Git login or write access to your checkout is required. Remove the setting and restart to turn the library off.

## Rate guidance after a run

On a task in Review or Done, open **Context** and mark an included excerpt **Helpful** or **Not useful**. Select the same choice again to clear it. Approval alone never counts as a vote. A pending rating takes effect when you accept the review. Requesting changes clears that run’s ratings. Forks start without excerpts or ratings.

Open **Learning → Skill feedback** for the 20 most recently rated excerpts. Follow a task link to inspect the saved passage or revise your choice. The list shows pending and accepted ratings. The same controls remain on older tasks.

Automatic suggestions use the balance of accepted votes within this project. A helpful majority wins a tie between equally relevant matches. A negative majority moves that passage down. Feedback cannot create a match or override a stronger one. **Find skill** keeps its original search order. Only identical text from the same skill carries feedback forward when a library update moves lines. Each bullet under **Lessons from reviews** is a separate passage.

Ratings stay on the board. They never edit a guide, attach an excerpt, alter the worker prompt or write to shared memory.

```sh
relay feedback
relay show ID
relay rate-guide ID REV SKILL VERSION none helpful
relay rate-guide ID REV SKILL VERSION helpful not-useful
relay rate-guide ID REV SKILL VERSION not-useful clear
```

Use the task revision and the included excerpt’s ID, version and current rating from `relay show`. Use `none` for a first rating. Relay checks the previous choice so a stale tab cannot overwrite a different choice.

## Learn from repeated corrections

Use **Request changes** on a project review and give a short instruction such as “Check the clock before scheduling reminders.” Run the revised task and review it. When two different tasks in the same project pass their checks and you accept both, a matching instruction appears first in **Learning** as a **Repeated correction**. A worker repeating your instruction on the same task contributes no extra vote.

Relay starts tracking new requests after the upgrade. Use a single line of at least four words and at most 360 UTF-8 bytes. Avoid questions and private details. Minor differences in plain wording such as an extra “the” can match. Commands, paths and code need identical wording. A new direction replaces the old one. Notes, inherited activity, blocked retries, failed checks and tasks without a Git review are excluded.

Open the suggestion to see the original corrections, check results and a proposed bullet. The six evidence slots show your latest corrections first, followed by worker suggestions. Relay looks for matching skills locally. It also considers guides you attached to at least two of the corrected tasks. **Find skill** searches the library independently. Dismiss a suggestion to keep it from recurring. Enabling a project rule and editing a shared guide are separate decisions. No correction is sent to shared memory.

## Compare different wordings

**Learning → Related corrections** lets you compare two approved instructions side by side. For example, “Freeze time in timer tests.” and “Use a fixed clock for timer tests.” can describe the same fix. Open either task to check the intent. Choose one wording and **Suggest rule**, or choose **Keep separate**. Both sources remain visible after confirmation. Enabling the rule or changing a shared skill still requires a separate decision.

This optional feature is off by default. Set `RELAY_EMBED_URL` on the host to your private Ollama endpoint, for example `http://127.0.0.1:11434/api/embed`, with `nomic-embed-text` already installed. Use HTTPS beyond loopback. Only configure a server you control. Requests bypass environment proxies and refuse redirects.

After approval, Relay compares each eligible new direction with up to 16 recent unmatched corrections in that project. It starts with approvals made while the feature is enabled. Blood requires compatible actions and a shared topic, checks timing and scope words, and skips technical literals and common negations. These English rules favor precision and will miss some paraphrases.

Only surviving correction texts with a fixed clustering prefix go to Ollama. Task titles, files, reports and skills stay out of the request. Relay discards the vectors and shows up to ten pairs with cosine similarity of at least 0.850. Similarity measures closeness of the wording. It cannot prove agreement. The board keeps approval independent of model availability and never switches to a cloud model for comparisons.

Use `relay related` to list candidates. For a pair with task IDs 3 and 5, `relay related 3 5 right` keeps the second wording. Substitute `left` for the first or `separate` to dismiss the pair.

## Turn a project rule into a library edit

Open **Learning** and select a rule. Recurring suggestions come first. Each needs at least two distinct accepted reviews in that project. You can also open a one-off rule with one accepted review. Check the evidence before applying the rule more widely. A pending review, a dismissed rule or a rewrite without supporting reviews cannot start this flow.

1. Expand **Update library**. Relay uses the rule, project, recent approved task titles and milestones to suggest destinations locally. Use **Find skill** to choose a different guide. **Already included** means a matching line of guidance is present.
2. Select **Draft edit**. A new tab highlights one proposed bullet under **Lessons from reviews** in the chosen `SKILL.md`. Only the rule is copied. Line breaks become spaces. Remove any private details and adjust project-specific wording in the draft.
3. Choose **Review diff**. Confirm the file and the full diff before **Commit to main**. If the guide revision, rule or number of approvals changes, copy any edits and reopen the proposal from Learning.

The editor keeps drafts in the current tab. Closing a draft leaves the library alone. A commit changes the shared local skill for agents that read it. The project rule stays as it was. No rule is enabled, pushed or copied to shared memory by this action.

## Review edits on a local branch

Editing is optional. It requires a dedicated, trusted skills repository with a clean checkout of `main`. Keep the board private to one operator. Anyone who can use the board can edit these files and change instructions that other agents may follow.

1. Open a guide or reference and choose **Edit**. Keep the guide’s YAML header intact. Drafts live in the browser window until you close it.
2. Choose **Review diff** to compare the draft with the committed file. Check the path and the entire change. **Back to edit** keeps your draft.
3. **Commit to main** makes one local commit with the configured Git identity. The library refreshes immediately. Relay never pushes this commit. If a review becomes stale, copy your draft before reloading.
4. **History** lists up to 20 recent versions on the first-parent history of the file. Choose **Load draft** to restore earlier text with the current metadata. Review and commit to record the restore as a new change. You can also list versions with `relay library history testing/clock [PATH]`.

Reload the library to pick up commits made outside Relay. Uncommitted changes stay out of the catalog and block commits. If a Git update is interrupted, inspect `git status`, `git diff --cached` and the latest commit before retrying. Relay leaves recovery to the owner.

### Service setup

Use an accepting Unix socket restricted to the board service. For every connection, start `python3 -E -s -B library_git.py /path/to/skills` as the owner with the socket on standard input and output. Give that helper access only to the checkout, temporary space and Git. Disable networking. Set a name and email in the repository’s local configuration or point the helper’s `RELAY_GIT_CONFIG` at an identity-only Git config. Use a recent Git with transactional `update-ref --stdin` and a SHA-1 checkout. Use regular Markdown files without checkout filters.

Set `RELAY_LIBRARY_SOCKET` on the board and restart it. This takes precedence over the read-only snapshot. The board needs no direct access to the checkout. To return to read-only mode, remove the socket setting and install a fresh snapshot as described above.
