// node web/board_test.cjs [build/peek] with Playwright and CHROMIUM.
// Every response comes from a fixed local asset or a disposable fixture.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");
const peek = path.resolve(process.argv[2] || "build/peek");
const site = "https://board.invalid";
const csp =
  "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; script-src 'self' 'wasm-unsafe-eval'";

function task(id, project, stage, title, paused = false) {
  return {
    id,
    project,
    stage,
    title,
    paused,
    priority: id === 1,
    rev: 1,
    worker: "strata",
    model: "fixture",
    turn: 1,
    budget: 6,
    base: "",
  };
}

async function historyRaces(p, tasks) {
  const button = (name) => p.getByRole("button", { name, exact: true });
  const gate = Promise.withResolvers();
  const notes = ["Keep this selected"];
  for (const task of tasks.filter((t) => t.id === 1 || t.id === 8)) {
    await p.route(site + "/api/task/" + task.id, async (route) => {
      if (notes.length > 1) await gate.promise;
      const events = notes.map((text, i) => ({
        task: task.id,
        seq: 100 * task.id + i,
        kind: "note",
        at: 1760000000,
        text,
      }));
      await route.fulfill({
        json: {
          task,
          events,
          more: true,
          files: {},
          previews: [],
          guides: [],
          context: "",
        },
      });
    });
  }
  const open = async (id) => {
    await p.locator('#list [data-do="open"][data-id="' + id + '"]').click();
    await p.waitForURL(site + "/#task/" + id + "/activity");
    await button("Search history").click();
  };
  const late = Promise.withResolvers();
  await p.route(site + "/api/history", async (route) => {
    const { id } = route.request().postDataJSON();
    if (id === 1) await late.promise;
    const text = id === 1 ? "Decision for Cadence" : "Decision for Parcel";
    await route.fulfill({
      json: [{ seq: 11, kind: "note", at: 1760000000, idx: 1, text }],
    });
  });

  // A response for a closed dialog cannot replace a different search.
  await open(1);
  await p.locator("#fields input").fill("decision");
  const firstAnswer = p.waitForResponse(site + "/api/history");
  const first = p.waitForRequest(site + "/api/history");
  await button("Search").click();
  assert.equal((await first).postDataJSON().id, 1);
  await button("Cancel").click();
  await p.locator('#detail [data-do="back"]').click();
  await open(8);
  late.resolve();
  await (await firstAnswer).finished();
  assert.equal(await p.locator("#hits").textContent(), "");
  await p.locator("#fields input").fill("decision");
  await button("Search").click();
  await p.locator("#hits summary").waitFor();
  assert.equal(
    await p.locator("#hits pre").textContent(),
    "Decision for Parcel",
  );
  await button("Cancel").click();

  // The selection begins after the poll has passed its initial guard.
  notes.push("Fresh update");
  const requested = p.waitForRequest(site + "/api/task/8");
  const poll = p.waitForResponse(site + "/api/task/8");
  await p.clock.fastForward(4100);
  await requested;
  await p
    .locator(".timeline .prose")
    .evaluate((n) => getSelection().selectAllChildren(n));
  gate.resolve();
  await (await poll).finished();
  assert.equal(await p.evaluate(() => getSelection().toString()), notes[0]);
  await p.evaluate(() => getSelection().removeAllRanges());
  await p.clock.fastForward(4100);
  await p.locator(".timeline").filter({ hasText: notes[1] }).waitFor();
}

async function projectRefresh(p, settings, navigate, layout) {
  const button = (name) => p.getByRole("button", { name, exact: true });
  const project = "Sample";
  const branch = "dev";
  const source = "c".repeat(40);
  const head = "d".repeat(40);
  const token = "a".repeat(64);
  const path = "docs/" + "long-name-".repeat(8) + ".md";
  const diff =
    "--- a/docs\n+++ b/docs\n@@ -1 +1 @@\n-old\n+<aside>test</aside>" +
    "x".repeat(130) +
    "\n";
  const offer = {
    project,
    revision: source,
    scopes: [{ id: "files-1", label: "Notes", files: [path] }],
  };
  settings.registered = [offer];
  settings.projects.push(project);
  const requests = [];
  const hints = [];
  const status = { op: "status", project, source };
  const delayed = Promise.withResolvers();
  const preview = { op: "preview", project, source };
  const apply = { op: "apply", project, source, token };
  const change = { status: "ready", project, branch, head, source, token };
  let response;
  await p.route(site + "/api/refresh", (route) => {
    const request = route.request().postDataJSON();
    if (request.op === "status") {
      hints.push(request);
      const deliver = () =>
        route.fulfill({
          json: { status: "changed", project, branch, head, source },
        });
      if (hints.length === 1) return delayed.promise.then(deliver);
      if (hints.length === 3) return route.abort();
      return deliver();
    }
    requests.push(request);
    if (response.status === "refreshed") offer.revision = response.head;
    return route.fulfill({
      json: response,
      status: response.error ? 409 : 200,
    });
  });
  await p.clock.fastForward(4100);
  await navigate(project);
  const check = button("Check for updates");
  assert.equal(await check.count(), 0);
  settings.refreshProjects = [project];
  await p.clock.fastForward(4100);
  const dialog = p.locator("#snapshot");
  const confirm = button("Refresh snapshot");
  const cancel = async (name) => {
    await dialog.getByRole("button", { name }).click();
    await dialog.waitFor({ state: "detached" });
  };
  await check.waitFor();
  assert.equal(await p.locator("#list .row").count(), 0);
  assert.ok((await check.textContent()).includes(source.slice(0, 9)));
  // Status is advisory. Only a deliberate sidebar visit asks Git, and a
  // late answer cannot resurrect the hint after leaving and returning.
  const hint = p.locator("#snapshot-hint");
  assert.deepEqual(hints, []);
  const firstRequest = p.waitForRequest(site + "/api/refresh");
  const firstResult = p.waitForResponse(site + "/api/refresh");
  await navigate(project);
  await firstRequest;
  assert.ok(await check.isEnabled());
  await navigate("Cadence");
  delayed.resolve();
  await (await firstResult).finished();
  assert.equal(await check.count(), 0);
  await navigate(project);
  await hint.filter({ hasText: "dev moved" }).waitFor();
  await p.clock.fastForward(12500);
  assert.deepEqual(hints, [status, status]);
  assert.deepEqual(requests, []);
  await navigate(project);
  assert.equal(await hint.textContent(), "");
  response = { status: "current", project, source, head: source, branch };
  await check.click();
  await dialog.filter({ hasText: "up to date" }).waitFor();
  assert.equal(await confirm.count(), 0);
  await cancel("Close");
  response = change;
  await check.click();
  await confirm.waitFor();
  await dialog.filter({ hasText: "selected files are unchanged" }).waitFor();
  await cancel("Cancel");
  assert.deepEqual(requests, [preview, preview]);
  for (const width of [1280, 320]) {
    await layout(width);
    response = { ...change, files: [path], diff };
    await check.click();
    await confirm.waitFor();
    await layout(width);
    const content = await dialog.textContent();
    for (const label of [
      project,
      branch,
      source.slice(0, 9),
      head.slice(0, 9),
      path,
      "Committed files only",
      "Only new tasks",
      "forks stay pinned",
      "No checkout changes or model requests",
    ])
      assert.ok(content.includes(label), label);
    assert.equal(await dialog.locator("pre").textContent(), diff);
    assert.equal(await dialog.locator("aside").count(), 0);
    assert.ok(!(await dialog.innerHTML()).includes(token));
    response =
      width === 1280
        ? { error: "Branch moved." }
        : { status: "refreshed", project, branch, source, head };
    await confirm.click();
    if (width === 1280) {
      await dialog.filter({ hasText: "Branch moved." }).waitFor();
      assert.equal(await confirm.count(), 0);
      await cancel("Close");
    }
  }
  await dialog.waitFor({ state: "detached" });
  await check.filter({ hasText: head.slice(0, 9) }).waitFor();
  assert.equal(await hint.textContent(), "");
  assert.deepEqual(hints, [status, status, status]);
  assert.deepEqual(requests, [
    preview,
    preview,
    preview,
    apply,
    preview,
    apply,
  ]);

  // A different client advances the snapshot while the title is being typed.
  // The writer must opt into the new source and press Create again.
  const sent = [];
  await p.route(site + "/api/action", (route) => {
    sent.push(route.request().postDataJSON());
    return route.fulfill({
      status: 409,
      json: { error: "Project snapshot changed." },
    });
  });
  await p.locator("#add").click();
  const draft = p.locator("#fields textarea");
  const chosen = p.locator("#project-source");
  await draft.fill("Keep my title");
  await chosen.filter({ hasText: head.slice(0, 9) }).waitFor();
  offer.revision = "f".repeat(40);
  offer.scopes[0].id = "ranges-2";
  await p.clock.fastForward(4100);
  await button("Create task").click();
  await button("Review current snapshot").waitFor();
  assert.equal(sent[0].sourceRev, head);
  assert.equal(sent[0].scope, "files-1");
  assert.equal(await draft.inputValue(), "Keep my title");
  await button("Review current snapshot").click();
  await chosen.filter({ hasText: offer.revision.slice(0, 9) }).waitFor();
  assert.equal(await draft.inputValue(), "Keep my title");
  assert.equal(sent.length, 1);
  await button("Create task").click();
  await button("Review current snapshot").waitFor();
  assert.equal(sent.length, 2);
  assert.equal(sent[1].sourceRev, offer.revision);
  assert.equal(sent[1].scope, "ranges-2");
  await button("Cancel").click();
}

async function exercise(browser, engine) {
  const tasks = [
    task(1, "Cadence", "Review", "Confirm the fix"),
    task(2, "Parcel", "Ready", "Check delivery estimates"),
    task(3, "Parcel", "Working", "Verify the mobile layout"),
    task(4, "Cadence", "Blocked", "Resume timer on wake", true),
    task(5, "Cadence", "Blocked", "Resume the interrupted countdown"),
    task(6, "Parcel", "Blocked", "Resume package tracking"),
    task(7, "Cadence", "Blocked", "Retry at midnight"),
    task(8, "Parcel", "Review", "Test checkout on narrow screens"),
    task(9, "Cadence", "Done", "Archive the old timer"),
  ];
  const settings = {
    peek: true,
    skills: [],
    projects: ["Cadence", "Parcel"],
    providers: {
      models: [
        { worker: "strata", model: "fixture", label: "Fixture", live: false },
      ],
    },
  };
  const p = await browser.newPage({
    serviceWorkers: "block",
    viewport: { width: 1280, height: 830 },
  });
  p.setDefaultTimeout(4500);
  const errors = [],
    trace = [];
  let reads = 0,
    loads = 0;
  p.on("pageerror", (error) => errors.push(error.message));
  await p.context().route("**/*", (route) => {
    const req = route.request();
    const { origin, pathname, search } = new URL(req.url());
    if (req.method() === "GET" && origin === site && !search) {
      reads++;
      if (pathname === "/api/board") return route.fulfill({ json: tasks });
      if (pathname === "/api/settings")
        return route.fulfill({ json: settings });
      const card = tasks.find((t) => pathname === "/api/task/" + t.id);
      if (card)
        return route.fulfill({
          json: {
            task: card,
            files: {},
            events: [],
            previews: [],
            context: "",
            guides: [],
          },
        });
      if (pathname === "/peek/board.wasm") {
        loads++;
        return route.fulfill({
          path: path.join(peek, "board.wasm"),
          contentType: "application/wasm",
        });
      }
      if (/^\/peek\/browser\.js$/.test(pathname))
        return route.fulfill({
          path: path.join(peek, path.basename(pathname)),
        });
      if (/^\/(theme\.js|mark\.svg|app\.js|style\.css)?$/.test(pathname))
        return route.fulfill({
          path: path.join(__dirname, pathname.slice(1) || "index.html"),
          headers: { "Content-Security-Policy": csp },
        });
    }
    errors.push(req.method() + " " + req.url());
    return route.abort();
  });

  const stage = p.locator("#stage"),
    search = p.locator("#search");
  const board = p.locator("#queue");
  async function rows(expected) {
    const ids = await p
      .locator('#list [data-do="open"]')
      .evaluateAll((buttons) => buttons.map((b) => Number(b.dataset.id)));
    assert.deepEqual(ids, expected);
    assert.equal(await board.getAttribute("data-engine"), engine);
    trace.push(await stage.locator("option").allTextContents());
  }
  async function navigate(id) {
    if (!(await p.locator("#rail").isVisible()))
      await p.getByRole("button", { name: "Open menu" }).click();
    await p.locator('#nav button[data-id="' + id + '"]').click();
    await p.locator("#detail:not([aria-busy])").waitFor({ state: "attached" });
    assert.equal(await p.locator("#queue h1").textContent(), id);
  }
  async function layout(width) {
    await p.setViewportSize({ width, height: 800 });
    const overflow = await p.evaluate(() =>
      [
        ...document.querySelectorAll(
          "html, body, #queue, #queue header, #filter, #stage, #list, #list .group, #list .row, .snapshot-button, #snapshot, #snapshot-info, #snapshot pre",
        ),
      ]
        .filter((n) => n.clientWidth && n.scrollWidth > n.clientWidth + 1)
        .map((n) => n.id || n.className || n.tagName),
    );
    assert.deepEqual(overflow, [], engine + " " + width + "px " + overflow);
  }

  // Drive the real polling callback only after exercising the local filters.
  await p.clock.install({ time: new Date("2026-01-01T00:00:00Z") });
  await p.clock.pauseAt(new Date("2026-01-01T00:01:00Z"));
  const request = p.waitForRequest(site + "/peek/board.wasm");
  await p.goto(site);
  await request;
  await p
    .locator('#queue[data-engine="' + engine + '"] #list .row')
    .first()
    .waitFor();
  assert.equal(loads, 1);
  await rows([1, 8, 3, 4, 5, 6, 7, 2]);
  assert.deepEqual(trace[0], [
    "All open · 8",
    "Review · 2",
    "Working · 1",
    "Paused · 1",
    "Blocked · 3",
    "Ready · 1",
  ]);
  const count = p.locator('[data-do="project"][data-id="Cadence"] b');
  assert.equal(await count.textContent(), "4");
  for (const width of [1280, 390, 320]) await layout(width);
  for (const [value, ids] of Object.entries({
    Review: [1, 8],
    Working: [3],
    Paused: [4],
    Blocked: [5, 6, 7],
    Ready: [2],
  })) {
    await stage.selectOption(value);
    await rows(ids);
  }
  await stage.selectOption("");
  await navigate("Cadence");
  await rows([1, 4, 5, 7]);
  await stage.selectOption("Blocked");
  const before = reads;
  await search.fill("rEsUmE");
  await rows([5]);
  assert.equal(reads, before, "Search stays local");
  tasks.push(task(10, "Cadence", "Blocked", "Resume a second countdown"));
  await p.clock.fastForward(4100);
  await p.locator('#list [data-id="10"]').waitFor();
  await rows([5, 10]);
  assert.equal(await count.textContent(), "5");
  assert.equal(
    await stage.locator("option:checked").textContent(),
    "Blocked · 2",
  );
  assert.equal(await stage.inputValue(), "Blocked");
  assert.equal(await search.inputValue(), "rEsUmE");
  await search.press("Enter");
  await p.waitForURL(site + "/#task/5/activity");
  await p.locator('#detail [data-do="back"]').click();
  await rows([5, 10]);
  await search.fill("no-such-task");
  await rows([]);
  await layout(320);
  await p.locator("#clear-filters").click();
  assert.equal(await stage.inputValue(), "");
  assert.equal(await search.inputValue(), "");
  await navigate("Completed");
  assert.ok(await stage.isHidden());
  await rows([9]);
  await navigate("Learning");
  assert.ok(await stage.isHidden());
  await navigate("Board");
  assert.ok(await stage.isVisible());
  await rows([1, 8, 3, 4, 5, 6, 7, 10, 2]);
  await historyRaces(p, tasks);

  // A rejected or interrupted request must keep the original text available.
  let attempts = 0;
  await p.route(site + "/api/action", (route) => {
    attempts++;
    if (attempts === 1)
      return route.fulfill({ status: 409, json: { error: "Scope changed" } });
    return route.abort();
  });
  await p.locator('#detail [data-do="fork"]').click();
  const draft = p.locator("#fields textarea");
  await draft.fill("Keep the draft");
  await p.locator("#submit").click();
  await p
    .locator("#dialog-error")
    .filter({ hasText: "Scope changed" })
    .waitFor();
  assert.equal(await draft.inputValue(), "Keep the draft");
  await p.locator("#submit").click();
  await p.locator("#dialog-error a").waitFor();
  assert.equal(await draft.inputValue(), "Keep the draft");
  assert.equal(attempts, 2);
  await p.locator('#form [data-do="cancel"]').click();
  await p.locator('#detail [data-do="back"]').click();
  await projectRefresh(p, settings, navigate, layout);
  assert.deepEqual(errors, []);
  await p.close();
  return trace;
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM,
    args: ["--disable-background-networking", "--disable-sync"],
  });
  try {
    await exercise(browser, "blood");
    console.log(
      "Board projection, filtering, project snapshots and refresh races passed.",
    );
  } finally {
    await browser.close();
  }
})();
