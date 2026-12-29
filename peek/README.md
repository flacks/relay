# Peek

Open `/peek/` to triage unfinished work. Pick a project, then select a stage.
Bars show that project’s stage totals. Select the stage again to clear it or
choose **Reset filters** to see everything. A selected project stays selected
even when its last task closes.

Select **Review** to filter the tasks. Open a task in **Activity**, then switch
to **Changes** to [review and export the edit](../README.md#run-locally).

The queue puts reviews first, then waiting, ready and working tasks. **Waiting**
groups blocked and paused tasks. Pinned tasks lead each stage.

Peek reads `GET /api/peek` on return and every 20 seconds while visible.
Offline, the last view stays in memory until you close the page. Blood owns
the filters, counts and queue order. The browser paints the chart, mirrors
controls and keeps native task links available if WebAssembly fails. Titles
remain in the browser, outside the WASM module.

## Build

Use Blood 0.0.26, LLVM’s `wasm-ld` and the matching
[Blood source](https://github.com/anomalyco/blood/tree/5e39bf1df33b6f948a10ad29dc8060682bf0233d).
From the Relay repository root, run

```sh
BLOOD_SOURCE=/path/to/blood BLOOD_WASM_LD="$(command -v wasm-ld)" bash peek/build.sh
```

The script stages the upstream `ui.web` host and adds one read-only data plane
for the ordered rows and project list. It writes to `build/peek` or the first
argument. Keep `BLOOD-LICENSE.txt` with the assets. Only Peek needs
`'wasm-unsafe-eval'` in its script policy.

## Test

With Playwright available to Node and Chromium installed, run

```sh
CHROMIUM="$(command -v chromium)" node peek/browser_test.cjs
```

The test intercepts all requests with synthetic data. Pass an asset directory
as the first argument. Set `PEEK_SHOTS` to save screenshots.
