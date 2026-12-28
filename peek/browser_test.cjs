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
    tasks[5].stage = "Paused";
    await page.locator("li a").first().focus();
    tasks[0].stage = "Review";
    await refresh();
    await page.getByRole("button", { name: "Review · 3" }).waitFor();
    assert.equal(
      await page.evaluate(() => document.activeElement.hash),
      "#task/2/activity",
    );
    online = false;
    await refresh();
    await page.getByText(/Offline/).waitFor();
    assert.equal(await page.locator("li").count(), 6);
    online = true;
    wasm = false;
    await page.reload();
    await page.locator("#notice").waitFor();
    await page.locator("li").first().waitFor();
    assert.equal(await page.locator("li").count(), 6);
    assert.equal(
      await page.locator('li a[data-stage="Paused"] span').textContent(),
      "Paused",
    );
    await page.locator("li a").first().tap();
    await page.waitForURL(site + "/#task/1/activity");
    tasks = [];
    wasm = true;
    await page.goto(site + "/peek/");
    await page.getByRole("button", { name: "Review · 0" }).waitFor();
    await page.getByText("All caught up.").waitFor();
    assert.deepEqual(errors, []);
    console.log(
      "Peek desktop, touch, keys, refresh, offline, fallback and empty board passed",
    );
  } finally {
    await browser.close();
  }
})();
