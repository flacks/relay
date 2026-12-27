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
