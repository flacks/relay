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
    guideFeedback: [
      { task: 13, id: "trial/time", rating: "helpful", line: 2, end: 4,
        accepted: true, title: "<b>feedback</b>", project: "Clock" },
    ],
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
    errors = [],
    searches = [],
    actions = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.setDefaultTimeout(4500);
  await page.context().route("**/*", (route) => {
    const req = route.request();
    const { origin, pathname } = new URL(req.url());
    if (origin === site && req.method() === "GET") {
      if (pathname === "/api/board") return route.fulfill({ json: [] });
      if (pathname === "/api/settings") return route.fulfill({ json: data });
      if (pathname === "/peek/board.wasm")
        return mode === "missing"
          ? route.abort()
          : mode === "malformed"
          ? route.fulfill({ body: "invalid module", contentType:"application/wasm" })
          : route.fulfill({
              path: path.join(peek, "board.wasm"),
              contentType: "application/wasm",
            });
      if (/^\/peek\/browser\.js$/.test(pathname))
        return route.fulfill({
          path: path.join(peek, path.basename(pathname)),
        });
      if (
        /^\/(mark\.svg|style\.css|theme\.js|app\.js)?$/.test(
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
    ) {
      const search = req.postDataJSON();
      searches.push(search);
      return route.fulfill({
        json: {
          revision: data.library.revision,
          rows: [
            { id: "testing/clock", reasons: [search.query || "project"], included: false },
            { id: "testing/watch", reasons: ["review"], included: true },
          ],
        },
      });
    }
    if (origin === site && req.method() === "POST" && pathname === "/api/action") {
      const action = req.postDataJSON();
      actions.push(action);
      if (action.op === "related") {
        data.related.pairs = [];
        return route.fulfill({ json: { id: 1 } });
      }
      if (action.action === "memory")
        return route.fulfill({ json: { saved: false, preview: "Preview only" } });
      const rule = data.skills.find((s) => s.id === action.id);
      if (rule && action.action === "save") {
        rule.rev++;
        rule.state = "Suggested";
        rule.text = action.text;
      }
      return route.fulfill({ json: {} });
    }
    errors.push(req.method() + " " + req.url());
    return route.abort();
  });

  const el = (s) => page.locator(s);
  const button = (action) => el('[data-do="' + action + '"]');
  const open = (id) => el('[data-do=skillview][data-id="' + id + '"]').click();
  const rule = el("#rule"),
    picker = el("#lesson-guides");
  await page.goto(site);
  if (mode !== "blood") {
    await el("#detail").filter({hasText:"Board unavailable"}).waitFor();
    assert.equal(await el("#list .row").count(), 0);
    await page.close();
    return;
  }
  const engine = "blood";
  const learning = el('#nav [data-id="Learning"]');
  await learning.click();
  await el("#comparison").waitFor();
  assert.equal(await learning.locator("b").innerText(), "4");
  assert.equal(await el("#list").getAttribute("data-engine"), engine);
  assert.ok(await button("suggest").isDisabled());
  assert.equal(await el("#list .recurring").count(), 3);
  await open(1);
  await el("#lesson-guides[open]").waitFor();
  const draftLink = el("#lesson-results a");
  await draftLink.waitFor();
  assert.equal(await draftLink.getAttribute("href"),
    "/library/#lesson/1/1/2/" + data.library.revision + "/testing/clock");
  assert.match(await el("#lesson-results").innerText(), /Already included/);
  assert.deepEqual(searches, [{ lesson: 1, rev: 1, accepted: 2, query: "" }]);
  const query = picker.locator("input");
  await query.fill("midnight <em>rollover</em>");
  await query.press("Enter");
  await el("#lesson-results").filter({ hasText: "<em>rollover</em>" }).waitFor();
  assert.equal(await el("#lesson-results em").count(), 0);
  assert.equal(searches.at(-1).query, "midnight <em>rollover</em>");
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

  await rule.fill("Private rule 4");
  await button("memory").click();
  await el("#memory").filter({ hasText: "Preview only" }).waitFor();
  assert.deepEqual(actions.at(-1), {
    op: "skill", action: "memory", id: 4, rev: 1, text: "Private rule 4",
  });
  await rule.fill("Review the timestamp.");
  assert.equal(await el("#memory").innerText(), "");
  await button("save").click();
  await el(".learning .meta").filter({ hasText: "Suggested · rev 2" }).waitFor();
  assert.deepEqual(actions.at(-1), {
    op: "skill", action: "save", id: 4, rev: 1, text: "Review the timestamp.",
  });
  await el("#guide-feedback summary").click();
  await el("#guide-feedback .feedback-item").waitFor();
  assert.match(await el("#guide-feedback").innerText(), /Lines 2–4/);
  assert.equal(await el("#guide-feedback b").count(), 0);
  await button("compare").click();
  await el('#comparison [value="right"]').check();
  await button("suggest").click();
  await el("#lesson-guides[open]").waitFor();
  assert.deepEqual(actions.at(-1), {
    op: "related", left: 8, right: 9, choice: "right",
  });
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
    await exercise(browser, "blood");
    for (const mode of ["missing", "malformed"])
      await exercise(browser, mode);
    console.log("Learning metadata, editor limits and module failure states passed.");
  } finally {
    await browser.close();
  }
})();
