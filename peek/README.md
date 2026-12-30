# Peek

Open `/peek/` to triage open work. Pick a project and stage. Select the stage
again to clear it or choose **Reset filters**. The project stays selected
even when its last task closes.

Select **Review** to filter the tasks. Open a task in **Activity**, then switch
to **Changes** to [review and export the edit](../README.md#run-locally).

The queue puts reviews first, then waiting, ready and working tasks. **Waiting**
groups blocked and paused tasks. Pinned tasks lead each stage.

Peek refreshes every 20 seconds while visible. Offline, the last view stays
in memory. Task links work without WebAssembly.

On the main board, Blood counts and groups tasks, pairs tools with output
and navigates test comparisons. It receives project names, stages, filter
matches, event types and check flags. Titles, search text, tool output
and sample values stay in the browser outside the module. Expand a tool
to read its output. Live updates keep your place in the timeline.

## Build

Use Blood 0.0.26, LLVM’s `wasm-ld` and the matching
[Blood source](https://github.com/anomalyco/blood/tree/5e39bf1df33b6f948a10ad29dc8060682bf0233d).
From the Relay repository root, run

```sh
BLOOD_SOURCE=/path/to/blood BLOOD_WASM_LD="$(command -v wasm-ld)" bash peek/build.sh
```

The script stages the upstream `ui.web` host and adds one read-only data plane
for the ordered rows and project list. It writes to `build/peek` or the first
argument. Keep `BLOOD-LICENSE.txt` with the assets. Only the board and Peek
allow `'wasm-unsafe-eval'`.

## Test

With Playwright available to Node and Chromium installed, run

```sh
export CHROMIUM="$(command -v chromium)"
node peek/browser_test.cjs
node web/board_test.cjs
node web/detail_test.cjs
```

Tests use synthetic data. Pass an asset directory as the first argument.
