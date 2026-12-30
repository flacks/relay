// node web/detail_test.cjs [build/peek] with Playwright and CHROMIUM.
// The page only sees the real local assets and this synthetic task.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");

const peek = path.resolve(process.argv[2] || "build/peek");
const site = "https://detail.invalid";
const draft = "Keep track of this unsent note.";
const output = "count(21) < 2\nCheck the remainder.";
const settings = {
  peek: true,
  skills: [],
  projects: ["Folio"],
  providers: {
    models: [
      { worker: "strata", model: "fixture", label: "Fixture", live: false },
    ],
  },
};

function review() {
  const sample = (input, actual, expected = actual) => ({
    label: "Items",
    input,
    values: [{ label: "Pages", path: "pages.blood", actual, expected }],
  });
  const zero = sample("0", "0");
  const big = sample("18446744073709551615", "922337203685477581");
  const mismatch = (overrides) => ({
    ...zero,
    values: [{ ...zero.values[0], ...overrides }],
  });
  // A malformed pair is still a check but must not appear in the case picker.
  const pairs = [
    ["Empty", zero, zero],
    ["No base", undefined, zero],
    ["Other input", zero, sample("1", "1")],
    ["Missing values", { ...zero, values: undefined }, zero],
    ["Empty pair", { ...zero, values: [] }, { ...zero, values: [] }],
    ["Short row", { ...zero, values: [...zero.values, ...zero.values] }, zero],
    ["Other label", zero, mismatch({ label: "Bytes" })],
    ["Other path", zero, mismatch({ path: "other.blood" })],
    ["Partial page", sample("21", "1", "2"), sample("21", "2")],
    ["Max u64", big, big],
    ["Skipped"],
  ];
  const before = [],
    tests = [];
  for (const [name, old, next] of pairs) {
    const pass = ["Empty", "Partial page", "Max u64"].includes(name);
    before.push({
      name,
      sample: old,
      pass: pass && name !== "Partial page",
      detail: "Baseline",
    });
    tests.push({
      name,
      sample: next,
      pass,
      skipped: name === "Skipped",
      detail: "Checked",
    });
  }
  return {
    before,
    tests,
    summary: "3 of 11 checks passed.",
    passed: false,
    diff: "",
    commit: "",
  };
}

async function exercise(browser, engine, width) {
  const task = {
    id: 1,
    rev: 1,
    title: "Count pages",
    project: "Folio",
    base: "a".repeat(40),
    stage: "Working",
    worker: "strata",
    model: "fixture",
    turn: 3,
    budget: 6,
  };
  const events = [];
  function add(kind, text) {
    const seq = events.length + 1;
    events.push({ seq, task: task.id, at: 1760000000 + seq, kind, text });
  }
  add("created", "Initial request");
  add("started", "Read only");
  add("read", "pages.blood");
  add("evidence", "First page of output");
  while (events.length < 34) add("note", "Earlier note " + events.length);
  add("search", "page_count");
  add("evidence", output);
  while (events.length < 63) add("note", "Later note " + events.length);

  const page = await browser.newPage({
    serviceWorkers: "block",
    viewport: { width, height: 800 },
  });
  page.setDefaultTimeout(4500);
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  let loads = 0;
  let confirmNote;
  const noteSaved = new Promise((resolve) => {
    confirmNote = resolve;
  });
  let firstPage = true,
    resumeFirst;
  const pending = new Promise((resolve) => {
    resumeFirst = resolve;
  });
  await page.context().route("**/*", async (route) => {
    const req = route.request();
    const { origin, pathname, search } = new URL(req.url());
    if (
      origin === site &&
      pathname === "/api/action" &&
      req.method() === "POST" &&
      req.postDataJSON().text === draft
    ) {
      add("note", draft);
      task.rev++;
      await noteSaved;
      return route.fulfill({ json: {} });
    }
    if (req.method() === "GET" && origin === site) {
      if (pathname === "/api/task/1" && (!search || search === "?before=4")) {
        if (search && firstPage) {
          firstPage = false;
          await pending;
        }
        return route.fulfill({
          json: {
            task,
            events: search ? events.slice(0, 3) : events.slice(-60),
            more: !search,
            files: { "pages.blood": "// fixture\n" },
            review: task.stage === "Review" ? review() : null,
            guides: [],
            previews: [],
            context: "",
          },
        });
      }
      if (pathname === "/api/settings")
        return route.fulfill({ json: settings });
      if (pathname === "/api/board") return route.fulfill({ json: [task] });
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
        /^\/(mark\.svg|style\.css|theme\.js|app\.js|providers\.js)?$/.test(
          pathname,
        )
      )
        return route.fulfill({
          path: path.join(__dirname, pathname.slice(1) || "index.html"),
          headers: {
            "Content-Security-Policy":
              "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
          },
        });
    }
    errors.push(req.method() + " " + req.url());
    return route.abort();
  });

  const el = (selector) => page.locator("#detail " + selector);
  const button = (name) => page.getByRole("button", { name, exact: true });
  const row = (seq) => el('.event[data-event="' + seq + '"]');
  const fold = (seq) => row(seq).locator("details[data-seq]");
  const note = el("#note input");
  const assertEngine = async () =>
    assert.equal(
      await page.locator("#detail").getAttribute("data-engine"),
      engine,
    );
  const layout = async () => {
    const overflow = await page.evaluate(() =>
      [
        ...document.querySelectorAll(
          "html,body,#detail,article,.timeline,.event,.walkthrough,.case-body,.review-actions,.compare",
        ),
      ]
        .filter((n) => n.clientWidth && n.scrollWidth > n.clientWidth + 1)
        .map((n) => n.className || n.id || n.tagName),
    );
    assert.deepEqual(overflow, [], width + "px " + overflow);
  };

  await page.clock.install({ time: new Date("2026-01-01T00:00:00Z") });
  await page.clock.pauseAt(new Date("2026-01-01T00:01:00Z"));
  const request = page.waitForRequest(site + "/peek/surface.wasm");
  await page.goto(site);
  await request;
  await page
    .locator('#queue[data-engine="' + engine + '"] [data-do="open"]')
    .click();
  await page.waitForURL(site + "/#task/1/activity");
  await fold(35).waitFor();
  assert.equal(loads, 1);
  await assertEngine();
  for (const n of [35, 4]) {
    const details = fold(n);
    assert.equal(await details.getAttribute("open"), null);
    assert.ok(await details.locator("pre").isHidden());
    const summary = details.locator("summary");
    if (n === 4) await summary.press("Enter");
    else await summary.click();
    await details.locator("pre").waitFor();
  }
  assert.equal(await fold(35).locator("pre").textContent(), output);
  // Changing tabs can create a second paging control before the first
  // request returns. Complete the two requests in reverse order.
  const earlier = button("Load earlier events");
  const first = await earlier.elementHandle();
  const requestPage = page.waitForRequest(site + "/api/task/1?before=4");
  await earlier.click();
  await requestPage;
  await button("Changes").click();
  await button("Activity").click();
  await earlier.click();
  await row(1).first().waitFor();
  resumeFirst();
  await first.evaluate(
    (button) =>
      button.disabled &&
      new Promise((resolve) => {
        const observer = new MutationObserver(() => {
          if (!button.disabled) {
            observer.disconnect();
            resolve();
          }
        });
        observer.observe(button, {
          attributes: true,
          attributeFilter: ["disabled"],
        });
      }),
  );
  assert.equal(await row(1).count(), 1, "Apply the older page only once");
  assert.equal(await row(4).count(), 0);
  assert.equal(await fold(3).getAttribute("data-seq"), "4");
  assert.equal(
    await fold(3).locator("pre").innerText(),
    "First page of output",
  );
  assert.ok(await fold(3).locator("pre").isVisible());

  await note.fill(draft);
  const anchor = fold(35).locator("summary");
  await anchor.evaluate((n) => n.scrollIntoView({ block: "center" }));
  const top = (await anchor.boundingBox()).y;
  assert.ok(await el("article").evaluate((n) => n.scrollTop > 0));
  add("note", "Check compressed output.");
  add("note", "Update the comparison.");
  task.rev++;
  await page.clock.fastForward(4100);
  await row(65).waitFor();
  assert.ok(
    Math.abs((await anchor.boundingBox()).y - top) <= 3,
    "Keep the viewed output in place",
  );
  assert.equal(await note.inputValue(), draft);
  assert.ok(await fold(35).locator("pre").isVisible());
  await layout();

  add("report", "The first page is fixed.");
  add("testing", "Check sample values");
  add("findings", "A sample was missing.");
  task.rev++;
  task.stage = "Review";
  await page.clock.fastForward(4100);
  await el(".outcome")
    .filter({ hasText: "The first page is fixed." })
    .waitFor();
  await assertEngine();
  const ids = await el(".timeline .event").evaluateAll((nodes) =>
    nodes.map((n) => Number(n.dataset.event)),
  );
  assert.deepEqual(
    ids,
    events
      .map((e) => e.seq)
      .filter((n) => ![4, 36, 66, 68].includes(n))
      .reverse(),
  );
  assert.equal(await note.inputValue(), draft);
  assert.ok(await fold(35).locator("pre").isVisible());
  assert.equal(await button("Load earlier events").count(), 0);

  await button("Changes").click();
  const picker = el("#case-picker");
  await picker.waitFor();
  await assertEngine();
  assert.equal(
    await el(".review-actions [data-id=checks]").textContent(),
    "3 passed · 7 failed · 1 skipped",
  );
  assert.deepEqual(await picker.locator("option").allTextContents(), [
    "Empty",
    "Partial page",
    "Max u64",
  ]);
  const chosen = async () => picker.locator("option:checked").textContent();
  assert.equal(await chosen(), "Partial page");
  assert.deepEqual(await el(".case-body .pair b").allTextContents(), [
    "1",
    "2",
  ]);
  await button("Next case").click();
  assert.equal(await el(".sample-in b").textContent(), "18446744073709551615");
  await layout();
  await button("Next case").click();
  assert.equal(await chosen(), "Empty");
  await button("Previous case").click();
  assert.equal(await chosen(), "Max u64");
  await button("Activity").click();
  await fold(35).locator("pre").waitFor();
  await assertEngine();
  assert.ok(await fold(3).locator("pre").isVisible());
  assert.equal(await note.inputValue(), draft);
  // The poll can display an already saved note before the submission
  // returns. Clear only that draft, even after the form was replaced.
  const saving = page.waitForRequest(site + "/api/action");
  await page.evaluate(() => {
    const form = document.querySelector("#note");
    window.submission = form.onsubmit(new Event("submit"));
  });
  await saving;
  await page.clock.fastForward(4100);
  await row(69).waitFor();
  const disabled = await el("#note button").isDisabled();
  if (width === 320) await note.fill("Next draft");
  confirmNote();
  await page.evaluate(() => window.submission);
  assert.equal(await note.inputValue(), width === 320 ? "Next draft" : "");
  assert.ok(disabled);
  assert.ok(await el("#note button").isEnabled());
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM,
    args: ["--disable-background-networking", "--disable-sync"],
  });
  try {
    for (const width of [1280, 320])
      for (const engine of ["blood", "browser"])
        await exercise(browser, engine, width);
    console.log(
      "Activity, review cases and fallback agree on desktop and mobile.",
    );
  } finally {
    await browser.close();
  }
})();
