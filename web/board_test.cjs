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
      if (pathname === "/peek/surface.wasm") {
        loads++;
        if (engine === "browser") return route.abort();
        return route.fulfill({
          path: path.join(peek, "surface.wasm"),
          contentType: "application/wasm",
        });
      }
      if (/^\/peek\/(abi|trap|render|window)\.js$/.test(pathname))
        return route.fulfill({
          path: path.join(peek, path.basename(pathname)),
        });
      if (
        /^\/(theme\.js|mark\.svg|app\.js|providers\.js|style\.css)?$/.test(
          pathname,
        )
      )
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
          "html, body, #queue, #queue header, #filter, #stage, #list, #list .group, #list .row",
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
  const request = p.waitForRequest(site + "/peek/surface.wasm");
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
    const blood = await exercise(browser, "blood");
    assert.deepEqual(await exercise(browser, "browser"), blood);
    console.log("Board projection, refresh and fallback agree.");
  } finally {
    await browser.close();
  }
})();
