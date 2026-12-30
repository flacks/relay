// node web/learning_test.cjs [build/peek]. All responses use synthetic data.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");
const peek = path.resolve(process.argv[2] || "build/peek");
const site = "https://learning.invalid";

function settings() {
  const lesson = (id, project, state = "Suggested", accepted = 0) => ({
    id,
    state,
    project,
    accepted,
    recurring: accepted > 1,
    limit: 360,
    task: id,
    rev: 1,
    text: "Private rule " + id,
    evidence: Array.from({ length: accepted }, (_, i) => ({
      task: 10 + i,
      title: "Private title",
      rule: "Private evidence",
    })),
  });
  const left = { task: 8, text: "Private wording", title: "Private title" };
  return {
    peek: true,
    projects: [],
    skills: [
      { ...lesson(1, "Clock", "Suggested", 2), corrections: 2 },
      lesson(2, "Cards"),
      lesson(3, "Clock", "Disabled", 2),
      lesson(7, "Clock", "Suggested", 2),
      ...[4, 5, 6].map((id) => lesson(id, "Cards", "Enabled")),
    ],
    library: { editable: true, revision: "f".repeat(40), count: 1 },
    related: {
      pairs: [
        {
          project: "Clock",
          left,
          right: { ...left, task: 9 },
          score: 900,
          threshold: 800,
          reason: "Private reason",
        },
      ],
    },
  };
}

async function exercise(browser, mode) {
  const page = await browser.newPage({
    serviceWorkers: "block",
    viewport: { width: 1200, height: 810 },
  });
  const data = settings(),
    errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.setDefaultTimeout(4500);
  await page.context().route("**/*", (route) => {
    const req = route.request();
    const { origin, pathname } = new URL(req.url());
    if (origin === site && req.method() === "GET") {
      if (pathname === "/api/board") return route.fulfill({ json: [] });
      if (pathname === "/api/settings") return route.fulfill({ json: data });
      if (pathname === "/peek/surface.wasm")
        return mode === "missing"
          ? route.abort()
          : route.fulfill({
              path: path.join(peek, "surface.wasm"),
              contentType: "application/wasm",
            });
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
        });
    }
    if (
      origin === site &&
      req.method() === "POST" &&
      pathname === "/api/lesson-guides"
    )
      return route.fulfill({
        json: { revision: data.library.revision, rows: [] },
      });
    errors.push(req.method() + " " + req.url());
    return route.abort();
  });

  const el = (s) => page.locator(s);
  const button = (action) => el('[data-do="' + action + '"]');
  const open = (id) => el('[data-do=skillview][data-id="' + id + '"]').click();
  const rule = el("#rule"),
    picker = el("#lesson-guides");
  const engine = mode === "blood" ? "blood" : "browser";
  await page.goto(site);
  await el(
    '#queue[data-engine="' + (mode === "missing" ? "browser" : "blood") + '"]',
  ).waitFor();
  if (mode !== "missing")
    await page.evaluate((malformed) => {
      // Exercise the actual module. Inject invalid replies only on learning edits.
      const real = surface;
      let op;
      window.requests = [];
      surface = {
        edit(...args) {
          const input = JSON.parse(args.at(-1));
          op = input.op;
          if (op === "learning" || op === "rule") requests.push(input);
          return real.edit(...args);
        },
        projection() {
          const bytes = real.projection();
          if (!malformed || !["learning", "rule"].includes(op)) return bytes;
          const view = JSON.parse(new TextDecoder().decode(bytes));
          if (op === "learning") view.rows.push(null);
          else view.enable = "yes";
          return new TextEncoder().encode(JSON.stringify(view));
        },
        close: () => real.close(),
      };
    }, mode === "malformed");

  const learning = el('#nav [data-id="Learning"]');
  await learning.click();
  await el("#comparison").waitFor();
  assert.equal(await learning.locator("b").innerText(), "4");
  assert.equal(await el("#list").getAttribute("data-engine"), engine);
  assert.ok(await button("suggest").isDisabled());
  assert.equal(await el("#list .recurring").count(), 3);
  await open(1);
  await el("#lesson-guides[open]").waitFor();
  assert.match(await el(".learning .meta").innerText(), /0\/3 active/);
  assert.ok(await button("enable").isEnabled());
  const trace = [];
  for (const value of [
    "  ",
    "é".repeat(180),
    "é".repeat(181),
    "é".repeat(601),
    "Private draft",
  ]) {
    await rule.fill(value);
    assert.ok(await picker.isHidden());
    assert.ok(await button("enable").isDisabled());
    assert.equal(await el("#detail").getAttribute("data-engine"), engine);
    trace.push([
      await el("#rule-size").innerText(),
      await el("#rule-hint").innerText(),
      await button("save").isEnabled(),
    ]);
  }
  assert.deepEqual(
    trace.map((r) => r[2]),
    [false, true, true, false, true],
  );
  await button("compare").click();
  assert.equal(await rule.inputValue(), "Private draft");
  await open(1);
  await el("#detail:not([aria-busy])").waitFor();
  assert.equal(await rule.inputValue(), "Private draft");
  await rule.fill(data.skills[0].text);
  await picker.waitFor();
  await open(2);
  await el("#rule-hint").filter({ hasText: "Disable a skill" }).waitFor();
  assert.equal(await picker.count(), 0);
  assert.ok(await button("enable").isDisabled());
  await open(3);
  await picker.waitFor();
  assert.equal(await picker.getAttribute("open"), null);
  await open(7);
  await el("#lesson-guides[open]").waitFor();
  assert.match(
    await picker.locator(".review-quote").innerText(),
    /Private rule 7/,
  );
  await open(4);
  await button("memory").waitFor();
  await rule.fill("Private edit");
  assert.ok(await button("memory").isDisabled());
  assert.ok(await button("disable").isDisabled());
  if (mode !== "missing") {
    const inputs = await page.evaluate(() => requests);
    assert.ok(inputs.some((x) => x.op === "learning"));
    assert.ok(inputs.some((x) => x.op === "rule" && x.bytes === 362));
    assert.doesNotMatch(JSON.stringify(inputs), /Private|Clock|Cards/);
  }
  assert.deepEqual(errors, []);
  await page.close();
  return trace;
}

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM,
    args: ["--disable-background-networking", "--disable-sync"],
  });
  try {
    const actual = await exercise(browser, "blood");
    for (const mode of ["missing", "malformed"])
      assert.deepEqual(await exercise(browser, mode), actual);
    console.log("Learning metadata, editor limits and fallback agree.");
  } finally {
    await browser.close();
  }
})();
