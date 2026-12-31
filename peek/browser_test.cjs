// Only synthetic GETs. Abort any unexpected network request or mutation.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const path = require("node:path");
const root = path.resolve(process.argv[2] || "build/peek");
const site = "http://127.0.0.1:8492";
const csp =
  "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'";

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM,
    headless: true,
    args: ["--disable-background-networking", "--disable-sync"],
  });
  try {
    const page = await browser.newPage({
      viewport: { width: 1300, height: 820 },
      hasTouch: true,
    });
    page.setDefaultTimeout(4500);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    let tasks = [
      {
        id: 1,
        project: "Folio",
        title: "Check the line wrapping in code blocks",
        stage: "Ready",
      },
      {
        id: 2,
        project: "Relay",
        title: "Test navigation from phone to desktop",
        stage: "Review",
        priority: true,
      },
      {
        id: 3,
        project: "Cadence",
        title: "Fix the countdown at midnight",
        stage: "Blocked",
      },
      {
        id: 4,
        project: "Canopy",
        title: "Review the fallback for missing fonts",
        stage: "Review",
      },
      {
        id: 5,
        project: "Relay",
        title: "Verify the release build",
        stage: "Working",
      },
      {
        id: 6,
        project: "Relay",
        title: "Check saved progress",
        stage: "Paused",
      },
    ];
    let wasm = true,
      online = true;
    await page.route("**/*", (r) => {
      const url = new URL(r.request().url());
      assert.equal(url.origin, site);
      assert.equal(r.request().method(), "GET");
      if (url.pathname === "/api/peek")
        return online ? r.fulfill({ json: { tasks } }) : r.abort();
      if (url.pathname === "/") return r.fulfill({ body: "board" });
      if (!wasm && url.pathname === "/peek/surface.wasm")
        return r.fulfill({ body: "" });
      assert(url.pathname.startsWith("/peek/"));
      const file = path.basename(url.pathname.slice(6)) || "index.html";
      return r.fulfill({
        path: path.join(root, file),
        headers: { "Content-Security-Policy": csp },
      });
    });
    const resize = async (height, filename) => {
      await page.waitForFunction(
        (h) => document.querySelector("canvas").height === h,
        height,
      );
      assert(
        await page.evaluate(() => document.body.scrollWidth <= innerWidth),
      );
      if (process.env.PEEK_SHOTS)
        await page.screenshot({
          path: path.join(process.env.PEEK_SHOTS, filename + ".png"),
        });
    };
    const refresh = async () =>
      page.evaluate(() =>
        document.dispatchEvent(new Event("visibilitychange")),
      );
    await page.goto(site + "/peek/");
    const review = page.getByRole("button", { name: "Review · 2" });
    await review.waitFor();
    assert.equal(await page.locator("li").count(), 6);
    const project = page.getByRole("combobox", { name: "Project" });
    const reset = page.getByRole("button", { name: "Reset filters" });
    const ids = () =>
      page
        .locator("li a")
        .evaluateAll((links) => links.map((a) => Number(a.hash.split("/")[1])));
    assert.deepEqual(await ids(), [2, 4, 3, 6, 1, 5]);
    assert.deepEqual(await project.locator("option").allTextContents(), [
      "All projects · 6",
      "Cadence · 1",
      "Canopy · 1",
      "Folio · 1",
      "Relay · 3",
    ]);
    assert.ok(await reset.isDisabled());
    await resize(100, "wide");
    await page.setViewportSize({ width: 360, height: 736 });
    await resize(212, "phone");
    await review.tap();
    assert.equal(await page.locator("li").count(), 2);
    assert.equal(await review.getAttribute("aria-pressed"), "true");
    assert.equal(
      await page.locator("li a").first().getAttribute("href"),
      "/#task/2/activity",
    );
    await project.selectOption("Relay");
    assert.deepEqual(await ids(), [2]);
    assert.equal(
      await page
        .locator("button[aria-pressed=true]")
        .getAttribute("aria-label"),
      "Review · 1",
    );
    await page.getByRole("button", { name: "Waiting · 1" }).press("Space");
    assert.deepEqual(await ids(), [6]);
    await project.selectOption("Folio");
    assert.deepEqual(await ids(), []);
    await page.getByText("No tasks in this stage.").waitFor();
    await reset.press("Enter");
    assert.equal(await project.inputValue(), "");
    assert.ok(await project.evaluate((el) => el === document.activeElement));
    await review.press("Enter");
    assert.deepEqual(await ids(), [2, 4]);
    await review.press("Enter");
    assert.equal(await page.locator("li").count(), 6);
    const waiting = page.locator('button[data-stage="Waiting"]');
    assert.equal(await waiting.getAttribute("aria-label"), "Waiting · 2");
    await waiting.tap();
    assert.deepEqual(await page.locator("li span").allTextContents(), [
      "Blocked",
      "Paused",
    ]);
    assert.equal(
      await page.locator('li a[data-stage="Paused"]').getAttribute("href"),
      "/#task/6/activity",
    );
    tasks[5].stage = "Working";
    await refresh();
    await page.getByRole("button", { name: "Waiting · 1" }).waitFor();
    assert.equal(await waiting.getAttribute("aria-pressed"), "true");
    assert.deepEqual(await page.locator("li span").allTextContents(), [
      "Blocked",
    ]);
    await waiting.press("Enter");
    await project.selectOption("Folio");
    const name = "LongTitleΔ".repeat(4);
    tasks[0].project = name;
    await refresh();
    await project.getByText("Folio · 0").waitFor({ state: "attached" });
    assert.equal(await project.inputValue(), "Folio");
    assert.deepEqual(await ids(), []);
    await project.selectOption(name);
    await page.setViewportSize({ width: 320, height: 660 });
    await resize(212, "narrow");
    assert.deepEqual(await ids(), [1]);
    await page
      .locator("li strong")
      .evaluate((el) => window.getSelection().selectAllChildren(el));
    tasks[0].title = "Check revised title";
    await Promise.all([page.waitForResponse(site + "/api/peek"), refresh()]);
    assert.equal(
      await page.evaluate(() => window.getSelection().toString()),
      "Check the line wrapping in code blocks",
    );
    await page.evaluate(() => window.getSelection().removeAllRanges());
    await refresh();
    await page.getByText("Check revised title").waitFor();
    tasks[0].project = "Folio";
    await reset.tap();
    tasks[5].stage = "Paused";
    await page.locator("li a").first().focus();
    tasks[0].stage = "Review";
    await refresh();
    await page.getByRole("button", { name: "Review · 3" }).waitFor();
    assert.equal(
      await page.evaluate(() => document.activeElement.hash),
      "#task/2/activity",
    );
    assert.deepEqual(await ids(), [2, 1, 4, 3, 6, 5]);
    await project.selectOption("Relay");
    await page.getByRole("button", { name: "Waiting · 1" }).tap();
    await resize(212, "filtered");
    online = false;
    await refresh();
    await page.getByText(/Offline/).waitFor();
    assert.deepEqual(await ids(), [6]);
    assert.equal(await project.inputValue(), "Relay");
    online = true;
    wasm = false;
    await page.reload();
    await page.locator("#notice").waitFor();
    assert.ok(await project.isHidden());
    assert.ok(await reset.isHidden());
    await page.locator("li").first().waitFor();
    assert.equal(await page.locator("li").count(), 6);
    assert.equal(
      await page.locator('li a[data-stage="Paused"] span').textContent(),
      "Paused",
    );
    await page.locator("li a").first().tap();
    await page.waitForURL(site + "/#task/1/activity");
    const fallbackTasks = tasks;
    tasks = [];
    wasm = true;
    await page.goto(site + "/peek/");
    await page.getByRole("button", { name: "Review · 0" }).waitFor();
    await page.getByText("All caught up.").waitFor();
    // A missing 2D context leaves the read-only controller and links usable.
    tasks = fallbackTasks;
    await page.addInitScript(() => {
      HTMLCanvasElement.prototype.getContext = () => null;
    });
    await page.reload();
    await page.locator("#notice").waitFor();
    assert.deepEqual(await ids(), [1, 2, 3, 4, 5, 6]);
    assert.ok(await project.isHidden());
    // Without WebAssembly the static page still offers the JSON snapshot.
    await page.addInitScript(() => {
      Object.defineProperty(window, "WebAssembly", { value: undefined });
    });
    await page.reload();
    await page.locator("#unavailable").waitFor();
    assert.equal(
      await page.getByRole("link", { name: "Open the task list as JSON" }).getAttribute("href"),
      "/api/peek",
    );
    assert.equal(await page.locator("li").count(), 0);
    assert.deepEqual(errors, []);
    console.log(
      "Peek project and stage filters, priority, touch, keys, refresh, offline, fallback and empty board passed",
    );
  } finally {
    await browser.close();
  }
})();
