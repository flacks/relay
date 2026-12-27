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
