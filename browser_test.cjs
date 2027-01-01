const { chromium } = require("playwright");
const assert = require("node:assert/strict");
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROMIUM,
    headless: true,
    args: ["--disable-background-networking", "--disable-sync"],
  });
  const p = await browser.newPage({ viewport: { width: 1330, height: 920 } });
  p.setDefaultTimeout(3800);
  const errors = [];
  p.on("pageerror", (e) => errors.push(e.message));
  p.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  const button = (name) => p.getByRole("button", { name, exact: true });
  try {
    await p.goto("http://127.0.0.1:" + process.argv[2]);
    await button("Light mode").waitFor();
    const viewport = async (width, height = 844, page = p) => {
      await page.setViewportSize({ width, height });
      const over = await page.evaluate(() =>
        Array.from(
          document.querySelectorAll(
            "body,header,main,.library #catalog,.library #results,.library #tools,.library #page,.library #content,.library #references,.library #editor,#list,.intro,.bar,.buttons,article,footer,.tabs,.outcome,.proposed,.patch,.review-index,.review-actions,.compare,.test-log,.revisions,.code-scope,.scope-info,.scope-files,.plan-button,.plan-field,.plan-snapshot,.handoff,.handoff-sources,.milestone,.review-card,.review-tools,.review-quote,#review-picker,#guide-picker,#guide-results,#guide-feedback,.feedback-item,details.guide,.milestone a,.past-plans,.file-bar,#file-rows,.git-list,.code-view,.walkthrough,.workspace,#source,#viewer,#stops,.stop,#guides,#library,#items,.caption,#task-dialog,#task-form,#task-refs,.investigation,.provider-picker,.provider-route,#fields,#question-form,#inquiry",
          ),
        )
          .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
          .map((el) => el.tagName + el.className),
      );
      assert.deepEqual(over, [], String(width) + "px " + over.join(","));
    };
    if (process.argv[3] === "--memory") {
      const id = Number(process.argv[4]);
      const queries = [],
        changes = [];
      p.on("request", (req) => {
        const path = new URL(req.url()).pathname;
        if (path === "/api/memories") queries.push(req.postDataJSON());
        if (path === "/api/action") changes.push(req.postDataJSON().op);
      });
      await viewport(320);
      await p.locator(`#list [data-do="open"][data-id="${id}"]`).click();
      await button("Context").click();
      const picker = p.locator("#memory-picker");
      const context = p.locator("article > pre");
      await picker.locator("summary").click();
      await picker.locator("input").fill("timer tests");
      assert.deepEqual(queries, []);
      await picker.locator("button").click();
      const hit = picker.locator(".review-quote");
      await hit.waitFor();
      const excerpt = await hit.innerText();
      assert.match(excerpt, /<b>fixed clocks<\/b>/);
      assert.doesNotMatch(await context.innerText(), /fixed clocks/);
      await viewport(320);
      await picker.locator('[data-do="include-memory"]').click();
      const remove = p.locator('[data-do="remove-memory"]');
      await remove.waitFor();
      assert.ok((await context.innerText()).includes(excerpt));
      assert.equal(await picker.count(), 0);
      await button("Start worker").click();
      const sending = p.locator("#fields .task-guides");
      assert.match(await sending.innerText(), /Sending with this run/);
      assert.equal(await sending.locator(".review-quote").innerText(), excerpt);
      await viewport(320);
      await button("Cancel").click();
      await remove.click();
      await picker.waitFor();
      assert.doesNotMatch(await context.innerText(), /fixed clocks/);
      assert.deepEqual(queries, [{ id, rev: 0, query: "timer tests" }]);
      assert.deepEqual(changes, ["include-memory", "remove-memory"]);
      assert.deepEqual(errors, []);
      console.log("Project memory search, disclosure and removal passed");
      return;
    }
    const catalog = await p.evaluate(async () =>
      (await fetch("/api/providers")).json(),
    );
    const primary = "openai|gpt-6.3-astra";
    const local =
      "strata|" + catalog.models.find((m) => m.worker === "strata").model;
    const model = p.locator(".provider-picker [name=model]");
    const effort = p.locator(".provider-picker [name=effort]");
    const speed = p.locator(".provider-picker [name=speed]");
    const budget = p.getByRole("combobox", { name: "Model call limit" });
    const checkRepairConsent = async () => {
      const repair = p.getByRole("checkbox", {
        name: "Allow one repair for a text mismatch or failed checks",
        exact: true,
      });
      assert.equal(await budget.inputValue(), "6");
      assert.deepEqual(await budget.locator("option").allTextContents(), [
        "6 calls",
        "12 calls",
        "24 calls",
      ]);
      const edit = p.locator('#fields input[name="edit"]');
      assert.ok(await repair.isDisabled());
      await edit.check();
      assert.ok(!(await repair.isChecked()));
      await repair.check();
      await edit.uncheck();
      assert.ok(await repair.isDisabled());
      assert.ok(!(await repair.isChecked()));
    };
    const route = p.locator(".provider-route");
    const usage = p.locator(".provider-usage");
    assert.deepEqual(catalog.default, {
      worker: "openai",
      model: "gpt-6.3-astra",
      effort: "medium",
      speed: "standard",
    });
    assert.ok(
      catalog.models.every((m) => !m.live),
      "Browser tests use simulated providers only",
    );
    // A library read must be deliberate, including access to a reference.
    const libraryCalls = [];
    p.on("request", (request) => {
      if (request.url().includes("/api/library"))
        libraryCalls.push([request.method(), request.url()]);
    });
    await p.locator('#nav a[href="/library/"]').click();
    const clock = p.locator(
      '#results button[data-id="testing/clock"][data-path="SKILL.md"]',
    );
    const content = p.locator("#content");
    const refPath = '[data-path="references/rollover.md"]';
    const useTimer = content.filter({ hasText: "Use a fixed timer." });
    await clock.waitFor();
    assert.equal(new URL(p.url()).pathname, "/library/");
    const revision = p.locator("#revision");
    const base = process.argv[3];
    assert.equal(await revision.getAttribute("title"), base || "a".repeat(40));
    assert.equal(await p.locator("#results button[data-id]").count(), 2);
    await p.locator("#category").selectOption("testing");
    assert.equal(await p.locator("#results button[data-id]").count(), 1);
    assert.ok(!libraryCalls.some(([, url]) => url.includes("/read")));
    await clock.click();
    await useTimer.waitFor();
    const edit = p.locator("#edit");
    if (base) {
      await viewport(320);
      await edit.click();
      const draft = p.locator("#draft");
      const before = await draft.inputValue();
      // A normal guide can exceed the board's small task request limit.
      const after =
        before +
        "\nCheck leap years.\n" +
        "Review date boundaries.\n".repeat(750);
      await draft.fill(before.replace("name: clock", "name: other"));
      assert.ok(await p.locator("#preview").isDisabled());
      await draft.fill(before + "Draft");
      await draft.press("Escape");
      await p.locator("#discard").click();
      await edit.click();
      assert.equal(await draft.inputValue(), before);
      await draft.fill(after);
      await p.locator("#cancel-edit").click();
      await p.locator("#stay").click();
      assert.equal(await draft.inputValue(), after);
      await p.locator("#preview").click();
      const diff = p.locator("#diff");
      await diff.filter({ hasText: "+Check leap years." }).waitFor();
      await viewport(320);
      await p.locator("#revise").click();
      assert.equal(await draft.inputValue(), after);
      await p.locator("#preview").click();
      const commit = p.locator("#commit");
      await commit.click();
      await content.filter({ hasText: "Check leap years." }).waitFor();
      const edited = await revision.getAttribute("title");
      assert.notEqual(edited, base);
      await viewport(1280);
      await p.locator("#history").click();
      await p.locator(`#versions button[data-commit="${base}"]`).click();
      await draft.waitFor();
      assert.equal(await draft.inputValue(), before);
      await p.locator("#preview").click();
      await diff.filter({ hasText: "-Check leap years." }).waitFor();
      assert.equal(await revision.getAttribute("title"), edited);
      await commit.click();
      await p.locator("#editor").waitFor({ state: "hidden" });
      await useTimer.waitFor();
      assert.doesNotMatch(await content.textContent(), /Check leap years/);
      assert.notEqual(await revision.getAttribute("title"), edited);
      console.log("Skill draft guard, diff, local commit and restore passed");

      const restored = await revision.getAttribute("title");
      await p.locator('a[href="/"]').click();
      await p.locator('[data-do="view"][data-id="Learning"]').click();
      const lessons = p.locator('[data-do="skillview"]');
      const lesson = lessons.filter({
        hasText: "Check the units before changing a preset.",
      });
      assert.match(await lesson.innerText(), /Recurring · 2 accepted reviews/);
      await lesson.click();
      await p
        .getByRole("heading", { name: "Project skill", exact: true })
        .waitFor();
      const picker = p.locator("#lesson-guides");
      const rule = p.locator("#rule");
      const saved = await rule.inputValue();
      await rule.fill("Unsaved draft");
      assert.ok(!(await picker.isVisible()));
      await rule.fill(saved);
      await p.locator("#lesson-guides[open]").waitFor();
      assert.match(
        await picker.locator(".review-quote").innerText(),
        /Check the units/,
      );
      const search = picker.locator("input");
      await search.fill("testing/clock");
      await search.press("Enter");
      const link = picker.getByRole("link", { name: "Draft edit" });
      const href = await link.getAttribute("href");
      assert.match(
        href,
        /^\/library\/#lesson\/\d+\/\d+\/2\/[a-f0-9]{40}\/testing\/clock$/,
      );
      assert.ok(href.includes(restored));
      await viewport(320);
      const [tab] = await Promise.all([p.waitForEvent("popup"), link.click()]);
      tab.setDefaultTimeout(3800);
      tab.on("pageerror", (e) => errors.push(e.message));
      await tab.locator("#draft").waitFor();
      assert.match(
        await tab.locator("#edit-hint").innerText(),
        /Cadence · 2 approved reviews/,
      );
      assert.ok(
        (await tab.locator("#draft").inputValue()).includes("- " + saved),
      );
      await viewport(320, 844, tab);
      await tab.locator("#preview").click();
      await tab
        .locator("#diff")
        .filter({ hasText: "+- " + saved })
        .waitFor();
      assert.equal(
        await tab.locator("#revision").getAttribute("title"),
        restored,
      );
      await viewport(390, 844, tab);
      await tab.locator("#commit").click();
      await tab.locator("#reader-error.saved").waitFor();
      await tab.close();
      await search.press("Enter");
      await picker.getByText("Already included").waitFor();
      assert.equal(await link.count(), 0);
      console.log(
        "Recurring lesson, draft handoff, reviewed commit and duplicate check passed",
      );

      // Both tasks received the same reviewer direction and a different worker rule.
      await button("Back").click();
      const correction = "Check the clock before scheduling reminders.";
      const proposal = lessons.filter({ hasText: correction });
      assert.match(await proposal.innerText(), /Repeated correction/);
      await proposal.click();
      await p
        .locator(".learning h2")
        .filter({ hasText: "Repeated correction" })
        .waitFor();
      const sources = p
        .locator(".learning .review-card")
        .filter({ hasText: "Your correction" });
      assert.deepEqual(
        await sources.locator(".review-quote").allTextContents(),
        [correction, correction],
      );
      assert.match(await sources.first().innerText(), /Check clock units/);
      assert.match(
        await sources.last().innerText(),
        /Fix the 25-minute focus timer/,
      );
      // The suggested skill must appear without expanding the picker or searching.
      await link.waitFor();
      assert.match(
        await link.getAttribute("href"),
        /\/2\/[a-f0-9]{40}\/testing\/clock$/,
      );
      await picker
        .locator(".review-quote")
        .filter({ hasText: "- " + correction })
        .waitFor();
      for (const w of [1280, 390, 320]) await viewport(w);
      const [preview] = await Promise.all([
        p.waitForEvent("popup"),
        link.click(),
      ]);
      preview.setDefaultTimeout(3800);
      preview.on("pageerror", (e) => errors.push(e.message));
      await preview.locator("#draft").waitFor();
      assert.deepEqual(
        (await preview.locator("#draft").inputValue())
          .split("\n")
          .filter((line) => line.startsWith("- ")),
        ["- " + correction, "- " + saved],
      );
      await preview.locator("#preview").click();
      await preview
        .locator("#diff")
        .filter({ hasText: "+- " + correction })
        .waitFor();
      await preview.close();
      console.log(
        "Repeated reviewer correction, automatic match and uncommitted draft passed",
      );
      return;
    }
    assert.ok(!(await edit.isVisible()));
    assert.ok(!(await p.locator("#history").isVisible()));
    assert.equal(
      await content.locator("button" + refPath).innerText(),
      "Rollover guide",
    );
    const guide = p.locator("#references " + refPath);
    if (!(await guide.isVisible()))
      await p.locator("#references summary").click();
    await guide.click();
    await content.filter({ hasText: "leapday" }).waitFor();
    assert.ok(
      (await content.textContent()).includes('<em id="example">leapday</em>'),
    );
    assert.equal(await p.locator("#example").count(), 0);
    for (const width of [1280, 790, 390, 320]) await viewport(width);
    await p.locator('#reader [data-path="SKILL.md"]').click();
    await useTimer.waitFor();
    await p.locator("#back").click();
    await clock.waitFor();
    await p.locator("#category").selectOption("writing");
    const librarySearch = p.locator("#search");
    await librarySearch.fill("leapday");
    await librarySearch.press("Enter");
    const hit = p.locator("#results button" + refPath);
    await hit.waitFor();
    assert.equal(await p.locator("#example").count(), 0);
    await viewport(390);
    await hit.click();
    await content
      .locator('.match[data-line="3"]')
      .filter({ hasText: "leapday" })
      .waitFor();
    assert.ok(!p.url().includes("leapday"));
    assert.ok(
      libraryCalls.some(([m, url]) => m === "POST" && url.endsWith("/search")),
    );
    assert.ok(libraryCalls.every(([, url]) => !url.includes("leapday")));
    await p.locator("#back").click();
    await hit.waitFor();
    await librarySearch.fill("");
    await p.locator('#results button[data-id="writing/notes"]').waitFor();
    assert.equal(await clock.count(), 0);
    await viewport(1330);
    await p.locator('a[href="/"]').click();
    await button("Light mode").waitFor();
    console.log(
      "Skill library browsing, private search, reference jumps and mobile navigation passed",
    );

    await p.locator(".row").first().click();
    for (const w of [
      320, 360, 390, 500, 768, 790, 791, 850, 1024, 1041, 1280, 1650,
    ])
      await viewport(w);
    await viewport(390);
    await button("Back").click();
    {
      const title = { hasText: "Check clock boundary dates" };
      await p.locator(".row").filter(title).click();
      await p.locator(".intro h2").filter(title).waitFor();
      const matches = p.waitForResponse((r) => r.url().endsWith("/api/guides"));
      await button("Context").click();
      const [hit] = await (await matches).json();
      assert.equal(hit.id, "testing/clock");
      assert.match(hit.text, /Use a fixed timer\./);
      const reveal = async (row) => {
        const summary = row.locator("summary");
        await summary.waitFor();
        const text = row.locator(".review-quote");
        if (!(await text.isVisible())) await summary.click();
        assert.equal(await text.textContent(), hit.text);
        await viewport(320);
      };
      const first = p.locator("#guide-results details.guide").first();
      await reveal(first);
      assert.ok((await first.innerText()).includes(hit.reasons[0]));
      const source = await first.locator("a").getAttribute("href");
      const reader = await browser.newPage({
        viewport: { width: 320, height: 820 },
      });
      try {
        await reader.goto(new URL(source, p.url()).href);
        const range = reader.locator("#content .match");
        await range.first().waitFor({ timeout: 3800 });
        assert.equal(await range.count(), hit.end - hit.line + 1);
        assert.ok(
          (await range.allTextContents())
            .join("\n")
            .includes("Use a fixed timer."),
        );
        await reader.goto(
          new URL(source.replace(hit.revision, "0".repeat(40)), p.url()).href,
        );
        await reader.reload();
        await reader
          .locator("#status")
          .filter({ hasText: "Library changed" })
          .waitFor({ timeout: 3800 });
        assert.equal(await reader.locator("#content .match").count(), 0);
      } finally {
        await reader.close();
      }
      const prompt = p.locator("article > pre");
      assert.doesNotMatch(await prompt.textContent(), /Use a fixed timer/);
      await first.locator("[data-do=include-guide]").click();
      const saved = p.locator("article details.guide.saved");
      await reveal(saved);
      assert.ok((await prompt.textContent()).includes(hit.text));
      await button("Start worker").click();
      const sending = p.locator("#fields details.guide.saved");
      await reveal(sending);
      assert.equal(await sending.locator("button").count(), 0);
      await button("Cancel").click();
      await saved.locator("[data-do=remove-guide]").click();
      await saved.waitFor({ state: "detached" });
      assert.doesNotMatch(await prompt.textContent(), /Use a fixed timer/);
      assert.ok(await button("Start worker").isVisible());
      const query = p.locator('#guide-picker input[type="search"]');
      await query.fill("writing/notes");
      await query.press("Enter");
      await first
        .filter({ hasText: "writing/notes" })
        .locator("summary")
        .click();
      assert.match(await first.innerText(), /Explain the decision/);
      assert.doesNotMatch(await prompt.textContent(), /Explain the decision/);
      await button("Back").click();
      await viewport(390);
      console.log(
        "Local skill match, opt-in, exact start disclosure, removal and search passed",
      );
    }

    await p
      .locator(".row")
      .filter({ hasText: "Fix the 25-minute focus timer" })
      .click();
    const excerpt = 'details.guide.saved[data-skill="testing/clock"]';
    const rating = (page, value, selected) =>
      page.locator(
        `${excerpt} [data-rating="${value}"][aria-pressed="${selected}"]`,
      );
    await button("Rate skill excerpts").click();
    await viewport(320);
    const promptBeforeRating = await p.locator("article > pre").textContent();
    await rating(p, "helpful", false).click();
    await rating(p, "helpful", true).waitFor();
    await p.reload();
    await rating(p, "helpful", true).waitFor();
    assert.equal(
      await p.locator("article > pre").textContent(),
      promptBeforeRating,
    );
    const [pending] = await p.evaluate(
      async () => (await (await fetch("/api/settings")).json()).guideFeedback,
    );
    assert.equal(pending.accepted, false);
    assert.equal(pending.rating, "helpful");
    await button("Activity").click();
    await button("View changes →").click();
    await p.locator(".patch").waitFor();
    assert.match(p.url(), /#task\/\d+\/changes$/);
    await p.reload();
    await p.locator(".patch").waitFor();
    assert.match(await p.locator(".patch .ins").innerText(), /1500/);
    const download = p.getByRole("link", { name: "Download patch" });
    const checks = p.locator(".review-actions button");
    assert.equal(await download.count(), 0);
    assert.equal(await checks.innerText(), "3 passed");
    assert.equal(await p.locator(".review-index").count(), 0);
    assert.equal(await p.locator(".compare .removed").count(), 1);
    for (const w of [320, 390, 768, 820, 1100, 1380]) await viewport(w);
    await p.locator(".test-log summary").click();
    assert.match(
      await p.locator(".test-log pre").innerText(),
      /Expected 1500 s, got 25 s/,
    );
    await p.locator(".revisions summary").click();
    const reviewed = await p.locator(".revisions code").last().innerText();
    const fullID = (await p.locator(".revisions pre").innerText())
      .trim()
      .slice(-40);
    const reviewId = new URL(p.url()).hash.split("/")[1];
    await button("Request changes").click();
    assert.match(await p.locator("#fields").innerText(), /Learning/);
    await button("Cancel").click();
    await button("Accept review").click();
    assert.ok((await p.locator("#fields").innerText()).includes(reviewed));
    await button("Mark done").click();
    await button("Changes").click();
    assert.equal(
      await download.getAttribute("href"),
      "/api/patch/" + reviewId + "/" + fullID,
    );
    const [patch] = await Promise.all([
      p.waitForEvent("download"),
      download.click(),
    ]);
    assert.equal(
      patch.suggestedFilename(),
      `relay-${reviewId}-${reviewed}.patch`,
    );
    assert.equal(await patch.failure(), null);
    await viewport(320);
    await viewport(1280);
    await button("Follow up").click();
    assert.ok((await p.locator("#fields").innerText()).includes(reviewed));
    await button("Cancel").click();
    await p.locator('[data-do="view"][data-id="Learning"]').click();
    const feedback = p.locator("#guide-feedback .feedback-item");
    await p.locator("#guide-feedback summary").click();
    await feedback.filter({ hasText: "Accepted" }).waitFor();
    assert.match(await feedback.innerText(), /Helpful/);
    await viewport(320);
    assert.equal(
      await feedback.getAttribute("href"),
      `#task/${reviewId}/context`,
    );
    const [rated] = await Promise.all([
      p.waitForEvent("popup"),
      feedback.click(),
    ]);
    rated.setDefaultTimeout(3800);
    rated.on("pageerror", (e) => errors.push(e.message));
    try {
      await rating(rated, "helpful", true).waitFor();
      await viewport(320, 844, rated);
      await rating(rated, "not-useful", false).click();
      await rating(rated, "not-useful", true).waitFor();
      assert.ok(await rating(rated, "helpful", false).isVisible());
      await rating(rated, "not-useful", true).click();
      await rating(rated, "not-useful", false).waitFor();
      await rated.reload();
      await rating(rated, "not-useful", false).waitFor();
      assert.ok(await rating(rated, "helpful", false).isVisible());
    } finally {
      await rated.close();
    }
    console.log("Pending, accepted and cleared excerpt feedback passed");
    await viewport(1280);
    await p.locator('[data-do="view"][data-id="Board"]').click();
    await p.locator(".row").filter({ hasText: "Fix clock overflow" }).click();
    await viewport(390);
    await button("Review →").click();
    await p.locator("#rule").waitFor();
    assert.equal(await p.locator(".skill-hint").count(), 1);
    assert.ok(await button("Save edit").isDisabled());
    await button("Enable skill").click();
    await button("Preview memory-mcp").click();
    await p.locator("#memory").filter({ hasText: "store_memory" }).waitFor();
    await p
      .locator("#rule")
      .fill("Match the viewport width to an available parent.");
    assert.ok(await button("Preview memory-mcp").isDisabled());
    assert.ok(await button("Disable").isDisabled());
    await button("Save edit").click();
    await button("Enable skill").waitFor();
    assert.ok(await button("Enable skill").isEnabled());
    await p.getByRole("button", { name: /Open source/ }).click();
    await button("Accept review").click();
    await button("Mark done").click();
    await button("Follow up").click();
    await p.locator("#fields textarea").fill("Investigate narrow clock");
    await button("Create fork").click();
    await button("Context").click();
    await button("Include matches").click();
    await button("Exclude").waitFor();
    assert.match(
      await p.locator("article > pre").innerText(),
      /Selected memory/,
    );
    await button("Assign").click();
    for (const m of catalog.models) {
      await model.selectOption(m.worker + "|" + m.model);
      assert.deepEqual(
        await effort
          .locator("option")
          .evaluateAll((options) => options.map((o) => o.value)),
        m.efforts,
      );
      assert.deepEqual(
        await speed
          .locator("option")
          .evaluateAll((options) => options.map((o) => o.value)),
        m.speeds,
      );
      assert.equal(await speed.isVisible(), m.speeds.length > 1);
      assert.equal(await effort.isVisible(), m.efforts.length > 1);
      if (m.speeds.includes("ultrafast")) {
        await speed.selectOption("ultrafast");
        assert.ok(await usage.isVisible());
      }
      await viewport(320);
    }
    await model.selectOption(local);
    await model.selectOption(primary);
    assert.equal(await effort.inputValue(), "medium");
    assert.equal(await speed.inputValue(), "standard");
    assert.equal(await usage.count(), 0);
    await effort.selectOption("high");
    await speed.selectOption("fast");
    assert.ok(await usage.isVisible());
    assert.match(await route.innerText(), /OpenAI · Simulation/);
    await viewport(390);
    await p.locator("#submit").click();
    await p.locator(".facts").filter({ hasText: "High · Fast" }).waitFor();
    await button("Start worker").click();
    assert.match(await route.innerText(), /No external call/);
    assert.ok(await usage.isVisible());
    assert.equal(await p.locator('[name="session"]').count(), 0);
    const startRequest = p.waitForRequest("**/api/action");
    await button("Start").click();
    const clockStart = (await startRequest).postDataJSON();
    assert.equal(clockStart.budget, 6);
    assert.equal(clockStart.expectedLive, false);
    assert.equal(clockStart.session, undefined);
    assert.equal(clockStart.expectedScope, undefined);
    // Freeze the exact review and its Matrix preview together. A Promise
    // itself is truthy in waitForFunction, even while the task is working.
    {
      const card = await p.evaluate(async (id) => {
        const signal = AbortSignal.timeout(15000);
        for (;;) {
          const response = await fetch("/api/task/" + id, { signal });
          if (!response.ok) throw Error("Task fetch failed " + response.status);
          const data = await response.json();
          if (data.task.stage === "Blocked") throw Error("Clock run blocked");
          if (
            data.task.stage === "Review" &&
            data.previews.some((row) => row.channel === "Matrix")
          )
            return data;
          await new Promise((resolve) => setTimeout(resolve, 150));
        }
      }, clockStart.id);
      const settings = await p.evaluate(async () =>
        (await fetch("/api/settings")).json(),
      );
      // Simulate a live assignment in this tab only. Intercept all actions.
      const taskUrl = "**/api/task/" + card.task.id;
      const showCard = (call) => call.fulfill({ json: card });
      const showSettings = (call) => call.fulfill({ json: settings });
      const stub = (call) => call.fulfill({ json: card.task });
      // Context auto-searches for guides on Ready tasks. The real fixture
      // is already in Review, so keep that request on the simulated card.
      const noGuides = (call) => call.fulfill({ json: [] });
      await p.route("**/api/guides", noGuides);
      await p.route("**/api/action", stub);
      await p.route(taskUrl, showCard);
      await p.route("**/api/settings", showSettings);
      const send = async (verb) => {
        const request = p.waitForRequest("**/api/action");
        await button(verb).click();
        await p.locator("#dialog").waitFor({ state: "hidden" });
        return (await request).postDataJSON();
      };
      const chosen = settings.providers.models.find(
        (row) => row.model === card.task.model && row.worker === "openai",
      );
      await p.clock.install();
      await p.reload();
      await button("Delivery").click();
      const panel = p.locator("article");
      assert.match(
        await panel.innerText(),
        /New alerts for this assignment stay on the board/,
      );
      assert.match(await panel.innerText(), /Preview only/);
      // Exercise delivery refresh without changing the task or contacting a sender.
      assert.equal(await button("Matrix devices").count(), 0);
      const requests = [];
      const devices = ["approved", "changed", "new", "removed"].map(
        (state, i) => ({
          state,
          id: "device-" + i + "A".repeat(60),
          name: i === 2 ? "<em>Tablet</em>" : "Desktop " + i,
          key: String(i).repeat(43),
          optional: i === 0,
          ready: false,
        }),
      );
      const matrix = async (call) => {
        const req = call.request();
        const approve = req.url().endsWith("/approve");
        requests.push([approve, req.postDataJSON()]);
        if (approve && requests.length === 2)
          return call.fulfill({ status: 409, json: { error: "Stale review" } });
        const version = (requests.length === 1 ? "a" : "b").repeat(64);
        return call.fulfill({
          json: {
            version,
            devices:
              requests.length >= 4
                ? devices.slice(0, 3).map((d, i) => ({
                    ...d,
                    state:
                      requests.length === 5 && i === 1 ? "removed" : "approved",
                  }))
                : devices,
          },
        });
      };
      await p.route("**/api/matrix/*", matrix);
      chosen.live = true;
      settings.matrixProjects = [card.task.project];
      const alert = card.previews.find((row) => row.channel === "Matrix");
      alert.delivery = "retrying";
      await p.clock.fastForward(4100);
      await panel.filter({ hasText: "Retry pending" }).waitFor();
      assert.match(await panel.innerText(), /Retry pending/);
      assert.match(await panel.innerText(), /Only the project and reason/);
      alert.delivery = "sent";
      await p.clock.fastForward(4100);
      await panel.filter({ hasText: "Sent to Matrix" }).waitFor();
      assert.match(await panel.innerText(), /Sent to Matrix/);
      assert.doesNotMatch(await panel.innerText(), /Retry pending/);
      assert.deepEqual(requests, []);
      // Advance just the device poll on demand, leaving the board timer intact.
      await p.evaluate(() => {
        const start = window.setInterval;
        window.setInterval = (fn, ms) => {
          if (ms === 30000) window.pollDevices = fn;
          return start(fn, ms);
        };
        window.restoreIntervals = () => {
          window.setInterval = start;
        };
      });
      await button("Matrix devices").click();
      const review = p.locator("#matrix-devices");
      const check = review.getByRole("checkbox");
      const approve = button("Approve changes");
      await check.waitFor();
      const original = await p.evaluate(() => ({
        width: innerWidth,
        height: innerHeight,
      }));
      await viewport(320, 580);
      assert.equal(
        await review.evaluate((d) => d.scrollWidth > d.clientWidth),
        false,
      );
      assert.equal(await review.locator("em").count(), 0);
      assert.match(await review.innerText(), /<em>Tablet<\/em>/);
      assert.match(await review.innerText(), /Optional/);
      assert.match(await review.innerText(), /Key changed/);
      assert.match(await review.innerText(), /Removed/);
      assert.ok((await review.innerText()).includes(devices[1].key));
      assert.ok(await approve.isDisabled());
      await check.check();
      await p.evaluate(() => window.pollDevices());
      assert.deepEqual(requests, [[false, {}]]);
      const before = errors.length;
      await approve.click();
      await button("Review again").waitFor();
      if (errors.length > before) assert.match(errors.pop(), /409/);
      assert.equal(await approve.count(), 0);
      await button("Review again").click();
      await check.waitFor();
      assert.equal(await check.isChecked(), false);
      await check.check();
      await approve.click();
      await button("Refresh devices").waitFor();
      assert.equal(await check.count(), 0);
      await p.evaluate(() => window.pollDevices());
      await review.getByText("Removed", { exact: true }).waitFor();
      assert.equal(await check.count(), 0);
      assert.match(await review.innerText(), /removed automatically/);
      await p.keyboard.press("Escape");
      await review.waitFor({ state: "detached" });
      await p.evaluate(() => {
        window.pollDevices();
        window.restoreIntervals();
        delete window.pollDevices;
        delete window.restoreIntervals;
      });
      assert.deepEqual(requests, [
        [false, {}],
        [true, { version: "a".repeat(64) }],
        [false, {}],
        [true, { version: "b".repeat(64) }],
        [false, {}],
      ]);
      await p.setViewportSize(original);
      await p.unroute("**/api/matrix/*", matrix);
      console.log(
        "Matrix device review, stale confirmation and narrow layout passed",
      );
      await button("Activity").click();
      card.task.stage = "Ready";
      await p.reload();
      await button("Start worker").click();
      const keep = p.getByRole("checkbox", { name: "Keep a Codex session" });
      assert.ok(!(await keep.isChecked()));
      assert.equal((await send("Start")).session, undefined);
      await button("Start worker").click();
      await keep.check();
      const saved = await send("Start");
      assert.equal(saved.session, "save");
      assert.equal(saved.expectedLive, true);

      card.session = { mode: "saved", turns: 3, model: chosen.model };
      await p.reload();
      await button("Context").click();
      assert.match(
        await p.locator("article").innerText(),
        /outside this preview/,
      );
      assert.match(await p.locator(".facts").innerText(), /3 turns saved/);
      await button("Fork").click();
      const inherit = p.getByRole("checkbox", { name: /Fork Codex history/ });
      assert.ok(!(await inherit.isChecked()));
      await inherit.check();
      await p.locator("#fields textarea").fill("Use the pinned history");
      const fork = await send("Create fork");
      assert.equal(fork.inheritSession, true);
      assert.equal(fork.session, undefined);
      assert.equal(fork.confirm, false);

      Object.assign(card.task, { stage: "Blocked", paused: true, edit: false });
      await p.reload();
      await button("Resume worker").click();
      const session = p.locator('#fields select[name="session"]');
      assert.equal(await session.inputValue(), "continue");
      assert.match(
        await p.locator("#session-hint").innerText(),
        /OpenAI.*tool output/,
      );
      assert.equal((await send("Resume")).session, "continue");
      card.session.mode = "fork";
      await p.reload();
      await button("Resume worker").click();
      assert.match(await session.locator("option:checked").innerText(), /Fork/);
      await viewport(320);
      await session.selectOption("temporary");
      assert.equal((await send("Resume")).session, "temporary");

      chosen.live = false;
      await p.reload();
      await button("Resume worker").click();
      assert.equal(await session.count(), 0);
      const detach = p.getByRole("checkbox", {
        name: "Detach the Codex session",
      });
      assert.ok(
        await detach.evaluate((el) => el.required && !el.validity.valid),
      );
      await detach.check();
      assert.equal((await send("Resume")).session, "temporary");
      await p.unroute("**/api/settings", showSettings);
      await p.unroute(taskUrl, showCard);
      await p.unroute("**/api/action", stub);
      await p.unroute("**/api/guides", noGuides);
      await viewport(390);
      console.log("Codex save, continuation, fork consent and detach passed");
    }
    await p.reload();
    await p
      .locator(".intro h2")
      .filter({ hasText: "Investigate narrow clock" })
      .waitFor();
    await p
      .locator(".outcome")
      .filter({ hasText: "Simulated response" })
      .waitFor();
    await button("Back").click();
    const archiveRow = p
      .locator(".row")
      .filter({ hasText: "Archived discussion" });
    const archiveId = Number(await archiveRow.getAttribute("data-id"));
    const request = "**/api/task/" + archiveId;
    const gate = Promise.withResolvers();
    await p.route(
      request,
      async (route) => {
        await gate.promise;
        await route.continue();
      },
      { times: 1 },
    );
    const loading = p.waitForRequest(request);
    await archiveRow.click();
    await loading;
    try {
      assert.equal(await p.locator("#detail").isVisible(), false);
      assert.equal(
        await p.locator("#detail").getAttribute("aria-busy"),
        "true",
      );
      assert.equal(
        await p.locator("#detail").evaluate((panel) => panel.inert),
        true,
      );
    } finally {
      gate.resolve();
    }
    await button("Search history").click();
    await p.locator("#fields input").fill("DECISION");
    const searching = p.waitForRequest("**/api/history");
    await button("Search").click();
    assert.equal((await searching).postDataJSON().id, archiveId);
    await p.locator("#hits mark").waitFor();
    assert.equal(await p.locator("#hits mark").innerText(), "decision");
    await button("Cancel").click();
    await button("Load earlier events").click();
    await p
      .locator("article")
      .filter({ hasText: "earliest decision" })
      .waitFor();
    await button("Back").click();
    await button("Open menu").click();
    await button("Light mode").click();
    await p.reload();
    await button("Open menu").click();
    await button("Dark mode").waitFor();
    if (process.env.RELAY_BUILD_TOOLS) {
      await button("Dark mode").click();
      await p.locator('nav [data-id="Folio"]').click();
      await p
        .locator(".row")
        .filter({ hasText: "Count partial pages" })
        .click();
      await button("View changes →").click();
      assert.match(await p.locator(".patch .path").innerText(), /pages\.blood/);
      assert.equal(await p.locator(".compare .removed").count(), 3);
      await p.locator(".test-log summary").click();
      await p
        .locator(".test-log pre")
        .filter({ hasText: "Release build succeeded" })
        .waitFor();
      for (const width of [320, 390, 790, 920, 1420]) await viewport(width);
      await p
        .locator(".row")
        .filter({ hasText: "Compilation failure" })
        .click();
      await button("View changes →").click();
      await p.locator(".skipped").first().waitFor();
      assert.equal(await p.locator(".skipped").count(), 5);
      assert.equal(await button("Accept review").count(), 0);
      assert.equal(await download.count(), 0);
      assert.match(await checks.innerText(), /1 failed.*5 skipped/);
      assert.match(
        await p.locator(".failed-checks").innerText(),
        /Blood build/,
      );
      await checks.press("Enter");
      assert.ok(await p.locator(".compare:focus").count());
      await viewport(320);
      await viewport(1420);
      await button("Return to Ready").click();
      await p.locator("#fields textarea").fill("Test repair controls");
      await p.locator("#submit").click();
      await button("Assign").click();
      await model.selectOption(local);
      await p.locator("#submit").click();
      await p.locator(".facts").filter({ hasText: "Strata" }).waitFor();
      await button("Start worker").click();
      await checkRepairConsent();
      await button("Cancel").click();
      console.log(
        "Folio release, full-range test, skipped case and failure views passed",
      );

      await p.locator('[data-do="view"][data-id="Board"]').click();
      await p
        .locator(".row")
        .filter({ hasText: "Include shipping in checkout" })
        .click();
      await button("Changes").click();
      assert.equal(await p.locator(".patch").count(), 2);
      const jumps = p.locator(".review-index button");
      assert.equal(await jumps.count(), 2);
      await viewport(320);
      for (let i = 1; i >= 0; i--) {
        const jump = jumps.nth(i);
        const path = await p.locator(".path-link").nth(i).innerText();
        assert.ok((await jump.innerText()).includes(path));
        assert.equal(await jump.locator(".added").innerText(), "+1");
        assert.equal(await jump.locator(".removed").innerText(), "−1");
        await jump.press("Enter");
        assert.equal(
          await p.locator(".patch:focus .path-link").innerText(),
          path,
        );
        assert.match(p.url(), /#task\/\d+\/changes$/);
      }
      const pick = p.locator("#case-picker");
      await pick.selectOption({ label: "Below threshold" });
      const values = () => p.locator(".pair b").allTextContents();
      assert.deepEqual(await values(), ["500", "500", "4999", "5499"]);
      await button("Next case").click();
      assert.deepEqual(await values(), ["500", "0", "5000", "5000"]);
      await button("Previous case").click();
      assert.deepEqual(await values(), ["500", "500", "4999", "5499"]);
      await pick.selectOption({ label: "Max u64" });
      assert.equal(
        await p.locator(".sample-in b").innerText(),
        "18446744073709551615",
      );
      for (const w of [320, 390, 790, 820, 1040, 1280]) await viewport(w);
      await p.locator(".sample-out button").first().click();
      assert.match(
        await p.locator(".code-view").innerText(),
        /fn shipping_cents/,
      );
      await button("Changes").click();
      assert.equal(
        await p.locator(".sample-in b").innerText(),
        "18446744073709551615",
      );
      await p.locator(".path-link").first().click();
      assert.match(await p.locator(".code-view").innerText(), /shipping_cents/);
      const tree = p.locator('[data-do="tree"]');
      await tree.click();
      const folder = p.locator(".folder").filter({ hasText: "src/" });
      await folder.click();
      assert.equal(await p.locator(".entry").count(), 3);
      await folder.click();
      assert.equal(await p.locator(".entry").count(), 5);
      await p.locator("#code-search").fill("shipping_cents");
      for (const w of [320, 390, 790, 820, 1040, 1280]) await viewport(w);
      await p.locator(".hit").first().click();
      assert.match(
        await p.locator(".focus-line").innerText(),
        /shipping_cents/,
      );
      await viewport(320);
      await tree.click();
      assert.equal(
        await p.locator("#code-search").inputValue(),
        "shipping_cents",
      );
      await button("History").click();
      await p.locator(".git-list details").first().waitFor();
      assert.equal(await p.locator(".git-list details").count(), 3);
      assert.match(await p.locator(".git-list").innerText(), /inclusive/);
      await p.locator(".git-list summary").first().click();
      for (const w of [320, 390, 820, 1280]) await viewport(w);
      console.log(
        "Two-file review, directory, source lines, search and history passed",
      );
    }

    const sourceLink = p.locator('nav a[href="/source.html"]');
    if (process.env.RELAY_TEST_SOURCE) {
      await viewport(1330);
      assert.equal(await sourceLink.getAttribute("href"), "/source.html");
      const before = await p.evaluate(
        async () => await (await fetch("/api/board")).json(),
      );
      const snap = await p.evaluate(
        async () => await (await fetch("/api/source")).json(),
      );
      const seen = [];
      p.on("request", (r) => seen.push([r.method(), r.url()]));
      await p.goto(new URL("/source.html", p.url()).href);
      const target = p.locator("#source .target");
      await target.waitFor();
      assert.equal(
        await p.locator("#revision").getAttribute("title"),
        snap.revision,
      );
      for (const [index, route] of snap.routes.entries()) {
        await p.locator(".route").nth(index).click();
        for (const [i, s] of route.steps.entries()) {
          if (i) await button("Next step").click();
          await p.locator("#which").filter({ hasText: s.name }).waitFor();
          assert.equal(await p.locator("#path").textContent(), s.path);
          assert.equal(await target.getAttribute("data-line"), String(s.line));
          const text = snap.files.find((f) => f.path === s.path).text;
          assert.equal(
            await p.locator("#source").textContent(),
            text.replace(/\n$/, ""),
          );
          assert.equal(
            await target.textContent(),
            text.split("\n")[s.line - 1],
          );
        }
        // Check every guide at the narrowest width with the browser pane open.
        await viewport(876);
        assert.equal(
          await p.locator(".stop[aria-current] b").textContent(),
          String(route.steps.length).padStart(2, "0"),
        );
        const previous = route.steps.at(-2);
        if (previous) {
          await button("Previous step").click();
          await p
            .locator("#which")
            .filter({ hasText: previous.name })
            .waitFor();
          assert.equal(await p.locator("#path").textContent(), previous.path);
          assert.equal(
            await target.getAttribute("data-line"),
            String(previous.line),
          );
        }
      }
      for (const w of [320, 390, 510, 620, 800, 876, 920, 1220, 1560, 390]) {
        await viewport(w);
        await p.waitForFunction(() => {
          const rect = document
              .querySelector("#source .target")
              .getBoundingClientRect(),
            code = document.querySelector("#source").getBoundingClientRect();
          return rect.top >= code.top && rect.top < code.bottom;
        });
      }
      await button("Browse").click();
      // This test is in the searchable snapshot too. Target the worker call.
      const publish = ["review", "publish_review"].join(".");
      await p.locator("#query").fill(publish);
      await p.locator(".result").filter({ hasText: "checked.repo" }).click();
      await p.locator("#source .target mark").waitFor();
      assert.equal(
        await p.locator("#source .target mark").textContent(),
        publish,
      );
      assert.equal(seen.filter(([, u]) => u.endsWith("/api/source")).length, 1);
      assert.ok(
        seen.every(
          ([method, url]) =>
            method === "GET" &&
            !url.includes(publish) &&
            new URL(url).origin === new URL(p.url()).origin,
        ),
      );
      const nextLine = Number(await target.getAttribute("data-line")) + 1;
      await p.locator("#source .gutter[data-line='" + nextLine + "']").click();
      await p
        .locator("#source .target[data-line='" + nextLine + "']")
        .waitFor();
      await p.goBack();
      await p.locator("#source .target mark").waitFor();
      const saved = p.url();
      await p.reload();
      await target.waitFor();
      assert.equal(
        await p.locator("#path").textContent(),
        "native/worker/completion.blood",
      );
      assert.ok((await target.textContent()).includes(publish));
      await button("Browse").click();
      await button("History").click();
      await p.locator("#items summary").first().click();
      await p.locator("#items details[open] .filelink").first().click();
      await p.locator("#source .target").waitFor();
      await p.goto(saved.replace(snap.revision, "0".repeat(40)));
      await p.locator("#notice").waitFor();
      assert.equal(await p.locator("#source").textContent(), "");
      await p.locator(".route").first().click();
      await target.waitFor();
      await p.locator("#ask-mobile").click();
      await viewport(320, 620);
      const question =
        "How does Relay prevent a stopped worker from committing an edit?";
      await p.locator("#question").fill(question);
      const post = p.waitForResponse((res) =>
        res.url().endsWith("/api/source/ask"),
      );
      await button("Ask OpenAI").waitFor();
      assert.equal(await model.inputValue(), primary);
      assert.equal(await effort.inputValue(), "medium");
      assert.equal(await speed.inputValue(), "standard");
      assert.match(await route.innerText(), /OpenAI · Simulation/);
      await button("Ask OpenAI").click();
      const response = await post;
      assert.deepEqual(response.request().postDataJSON(), {
        revision: snap.revision,
        question,
        ...catalog.default,
        expectedLive: false,
      });
      const result = await response.json();
      assert.equal(result.simulated, true);
      assert.equal(result.revision, snap.revision);
      const checked = result.sources.some((ref) => {
        const source = snap.files
          .find((f) => f.path === ref.path)
          .text.split("\n")
          .slice(ref.first - 1, ref.last)
          .join("\n");
        return (
          source.includes("begin_write(path,job.id)") &&
          source.includes("active_task(mut db,id,run)") &&
          source.includes("current.rev != job.rev")
        );
      });
      assert.ok(
        checked,
        "Retrieved the run and revision checks under the write lock",
      );
      const firstPoint = p.locator("#ask-result section p").first();
      await firstPoint.waitFor();
      assert.ok(
        await firstPoint.evaluate(
          (el) => el.getBoundingClientRect().top < innerHeight,
        ),
      );
      await viewport(390);
      const cite = p.locator(".citation").first();
      const ref = result.sources[result.points[0].refs[0] - 1];
      await cite.click();
      await p.locator("#source .cited").first().waitFor();
      assert.equal(await target.getAttribute("data-line"), String(ref.first));
      assert.equal(
        await p.locator("#source .cited").count(),
        ref.last - ref.first,
      );
      assert.equal(await p.locator("#path").textContent(), ref.path);
      await viewport(320);
      await button("Ask").first().click();
      await p.locator("#focus-line").check();
      await p.locator("#question").fill("Explain this line");
      const focusPost = p.waitForResponse((res) =>
        res.url().endsWith("/api/source/ask"),
      );
      await model.selectOption(local);
      assert.ok(await effort.isHidden());
      assert.ok(await speed.isHidden());
      await button("Ask Strata").click();
      const focused = await (await focusPost).json();
      assert.equal(focused.sources[0].line, ref.first);
      assert.equal(focused.sources[0].path, ref.path);
      await viewport(880);
      await viewport(1360);
      await button("Clear").click();
      assert.equal(await model.inputValue(), local);
      assert.equal(await p.locator(".citation").count(), 0);
      assert.equal(await p.locator("#question").inputValue(), "");
      // This test is itself searchable in a current Relay snapshot.
      await p.locator("#question").fill("explain z" + Date.now().toString(36));
      await button("Ask Strata").click();
      await p
        .locator("#ask-status")
        .filter({ hasText: "No matching code" })
        .waitFor();
      const create = button("Create task…");
      assert.equal(await create.count(), 0);
      await p.reload();
      await target.waitFor();
      assert.equal(await p.locator("#question").inputValue(), "");
      assert.equal(seen.filter(([method]) => method === "POST").length, 3);
      console.log(
        "Question, source range, focused lookup, clear and no-match behavior passed",
      );
      assert.deepEqual(
        await p.evaluate(async () => await (await fetch("/api/board")).json()),
        before,
      );
      console.log(
        "Private snapshot, all map anchors, local search, narrow screens, source fidelity and stale links passed",
      );

      await p.locator("#ask-tab").click();
      await p.locator("#question").fill(question);
      await speed.selectOption("fast");
      await button("Ask OpenAI").click();
      await create.waitFor();
      await model.selectOption(local);
      await p.locator("#question").fill("Unsent draft");
      await create.click();
      await viewport(320);
      assert.ok(await p.locator("#task-create").isVisible());
      await button("Cancel").click();
      assert.equal(await p.locator("#question").inputValue(), "Unsent draft");
      await viewport(320);
      await p.locator("#ask-mobile").click();
      await create.click();
      await viewport(320);
      assert.equal(await p.locator("#task-question").textContent(), question);
      assert.match(
        await p.locator("#task-provider").textContent(),
        /Medium · Fast/,
      );
      assert.ok((await p.locator("#task-refs").innerText()).includes(ref.path));
      const title = "Verify the stopped worker guard";
      await p.locator("#task-title").fill(title);
      assert.equal(seen.filter(([method]) => method === "POST").length, 4);
      assert.deepEqual(
        await p.evaluate(async () => await (await fetch("/api/board")).json()),
        before,
      );
      const taskRequest = p.waitForRequest("**/api/action");
      await button("Create task").click();
      assert.equal(
        (await taskRequest).postDataJSON().query.expectedLive,
        false,
      );
      const evidence = p.locator(".investigation");
      await evidence.filter({ hasText: question }).waitFor();
      const board = await p.evaluate(
        async () => await (await fetch("/api/board")).json(),
      );
      assert.equal(board.length, before.length + 1);
      const task = board.find((t) => t.title === title);
      assert.equal(task.project, "Relay");
      assert.equal(task.stage, "Ready");
      assert.equal(task.worker, "openai");
      assert.equal(task.model, "gpt-6.3-astra");
      assert.equal(task.effort, "medium");
      assert.equal(task.speed, "fast");
      assert.equal(task.edit, false);
      assert.equal(new URL(p.url()).hash, "#task/" + task.id + "/activity");
      assert.equal(seen.filter(([method]) => method === "POST").length, 5);
      await button("Assign").click();
      assert.equal(await speed.inputValue(), "fast");
      await model.selectOption(local);
      await p.locator("#submit").click();
      await p.locator(".facts").filter({ hasText: "Strata" }).waitFor();
      await button("Start worker").click();
      assert.match(await route.innerText(), /Strata · Simulation/);
      assert.equal(await p.locator('#fields input[name="edit"]').count(), 0);
      await button("Cancel").click();
      for (const width of [320, 390, 1280]) await viewport(width);
      await evidence.locator(".citation").filter({ hasText: ref.path }).click();
      await p.locator(".file-bar").filter({ hasText: "Read only" }).waitFor();
      const lines = snap.files
        .find((f) => f.path === ref.path)
        .text.split("\n");
      const excerpt = lines.slice(ref.first - 1, ref.last).join("\n");
      const rendered = await p.locator(".code-view").textContent();
      // Empty code rows use a space to keep their line height.
      assert.ok(rendered.replace(/^ +$/gm, "").includes(excerpt));
      console.log(
        "Cancel, original question, pinned excerpt and manual worker start controls passed",
      );
      await p.locator("#add").click();
      const project = p.locator('#fields [name="project"]');
      const settings = await p.evaluate(async () =>
        (await fetch("/api/settings")).json(),
      );
      const relay = settings.registered.find((s) => s.project === "Relay");
      assert.deepEqual(
        settings.projects.filter((name) => /^Relay( |$)/.test(name)),
        ["Relay"],
      );
      const picker = p.locator('#fields [name="scope"]');
      const note = p.locator("#project-source");
      const docs = relay.scopes.find((s) => s.id === "docs");
      assert.deepEqual(docs.files, ["README.md", "peek/README.md"]);
      const chooseDocs = async () => {
        await project.selectOption("Relay");
        if (relay.scopes.length > 1) await picker.selectOption(docs.id);
        else assert.equal(await picker.count(), 0);
        assert.match(await note.innerText(), /peek\/README\.md/);
        assert.equal(await note.locator('[name="repository"]').count(), 0);
      };
      await chooseDocs();
      assert.ok((await note.innerText()).includes(snap.revision.slice(0, 9)));
      await project.selectOption("Cadence");
      assert.ok(await note.isHidden());
      await chooseDocs();
      const newMode = p.locator("#new-assignment summary");
      await newMode.click();
      await model.selectOption(primary);
      await effort.selectOption("ultra");
      await speed.selectOption("fast");
      assert.match(await newMode.innerText(), /Ultra · Fast/);
      await viewport(320);
      await newMode.click();
      await p.locator("#fields textarea").fill("Clarify links in both guides");
      const add = p.waitForRequest("**/api/action");
      await button("Create task").click();
      const docsRequest = (await add).postDataJSON();
      assert.equal(docsRequest.sourceRev, snap.revision);
      assert.equal(docsRequest.project, "Relay");
      assert.equal(docsRequest.scope, docs.id);
      assert.equal(docsRequest.effort, "ultra");
      assert.equal(docsRequest.speed, "fast");
      assert.equal(docsRequest.model, "gpt-6.3-astra");
      assert.equal(docsRequest.repository, undefined);
      await button("Start worker").click();
      const wording = await p.locator("#fields").innerText();
      assert.ok(wording.includes(snap.revision.slice(0, 9)));
      assert.match(wording, /Markdown/);
      assert.doesNotMatch(wording, /timer presets/);
      await viewport(320);
      await button("Cancel").click();
      await button("Changes").click();
      await p.locator(".revisions summary").click();
      assert.ok(
        (await p.locator(".revisions pre").innerText()).includes(snap.revision),
      );
      assert.equal(await download.count(), 0);
      await viewport(320);
      console.log("Docs pin, Markdown checks and source revision passed");
      if (relay.scopes.length > 1) {
        const { revision: code, scopes } = relay;
        const markdown = scopes.find((scope) => scope.id === "markdown");
        const navigation = scopes.find((scope) => scope.id === "navigation");
        const context = scopes.find((scope) => scope.id === "context");
        assert.deepEqual(context.files, ["context.blood", "contracts.blood"]);
        assert.deepEqual(markdown.files, ["docs.blood"]);
        assert.deepEqual(navigation.files, ["navigation.blood", "tools.blood"]);
        const verifyScope = async (root, scope, revision = code) => {
          const text = await root.innerText();
          assert.ok(text.includes(revision.slice(0, 9)));
          assert.ok(text.includes(scope.checks));
          const files = root.locator(".scope-files code");
          assert.equal(await files.count(), scope.files.length);
          for (const [i, path] of scope.files.entries())
            assert.equal(await files.nth(i).innerText(), path);
          const targeted =
            scope.id === "context" || /^(expanded|ranges)-/.test(scope.id);
          if (targeted) {
            assert.match(text, /128 KiB/);
            assert.match(text, /20,000 bytes/);
            assert.match(
              text,
              /file paths, requested excerpts and tool results/,
            );
            assert.match(
              text,
              /exact text on lines it read in full during this run/,
            );
            assert.doesNotMatch(text, /11,000|receives the editable files/);
          }
          if (scope.repository) {
            assert.doesNotMatch(text, /Other project files stay local/);
            if (targeted || /^(files-|markdown$|navigation$)/.test(scope.id))
              assert.match(text, /requires separate approval/);
            assert.match(
              text,
              /requested excerpts go to the selected provider/,
            );
            if (!targeted) assert.match(text, /11,000 UTF-8 bytes/);
            assert.deepEqual(
              await root.locator(".repository-access code").allTextContents(),
              scope.repository.files,
            );
          } else {
            if (!targeted)
              assert.match(
                text,
                /only (this file|these files) and task context/,
              );
            assert.match(text, /Other project files stay local/);
          }
          if (/^(files|ranges)-/.test(scope.id)) {
            assert.match(text, /skips builds and test runs/);
            assert.doesNotMatch(text, /build and checks in isolation/);
          } else assert.match(text, /build and checks in isolation/);
          assert.doesNotMatch(text, /README\.md|timer presets/);
        };
        // Only a task that explicitly opts in receives a saved plan.
        const plan = p.locator(".plan-button");
        const brief = p.locator('#fields [name="brief"]');
        const title = p.locator('#fields [name="title"]');
        const include = p.locator('#fields [name="plan"]');
        const description = "Review aliases.\nKeep <local> history.";
        const milestone = "Route requests";
        const filtered = p.locator('#nav [data-id="Relay"]');
        const closed = () => p.locator("#dialog").waitFor({ state: "hidden" });
        assert.equal(await plan.count(), 0);
        await viewport(1280);
        assert.equal(await filtered.count(), 1);
        await filtered.click();
        await plan.click();
        await brief.fill("é".repeat(241));
        assert.ok(await button("Save plan").isDisabled());
        await brief.fill(description);
        await title.fill("🍎".repeat(41));
        assert.ok(await button("Save plan").isDisabled());
        await title.fill(milestone);
        await viewport(320);
        await button("Save plan").click();
        await closed();
        assert.match(await plan.innerText(), /0\/0 accepted/);
        const summary = p.locator(".milestone > summary");
        const taskLink = p.locator(".milestone a");
        await plan.click();
        await summary.click();
        await p.getByText("No tasks attached.", { exact: true }).waitFor();
        await button("Cancel").click();
        await p.locator("#add").click();
        assert.ok(!(await include.isChecked()));
        await p.locator("#fields .plan-snapshot summary").click();
        const snapshot = p.locator(".plan-snapshot .plan-text");
        assert.equal(await snapshot.first().textContent(), description);
        assert.equal(await snapshot.last().textContent(), milestone);
        await include.check();
        await viewport(320);
        await p.locator("#fields textarea").fill("Review the saved brief");
        const planned = p.waitForRequest("**/api/action");
        await button("Create task").click();
        const planRequest = (await planned).postDataJSON();
        assert.equal(planRequest.planRev, 1);
        assert.equal(planRequest.repository, undefined);
        await button("Start worker").click();
        assert.equal(await p.locator("#fields .repository-access").count(), 0);
        await button("Cancel").click();
        await button("Context").click();
        await p.locator("article .plan-snapshot summary").click();
        assert.equal(await snapshot.first().textContent(), description);
        assert.equal(await snapshot.last().textContent(), milestone);
        const plannedID = new URL(p.url()).hash.split("/")[1];
        await viewport(1280);
        await filtered.click();
        await plan.click();
        assert.match(
          await p.locator("#fields").innerText(),
          /0\/1 review accepted/,
        );
        await brief.fill("An unsaved edit");
        assert.ok(await p.locator("#close-milestone").isDisabled());
        await summary.click();
        assert.match(await taskLink.innerText(), /Review the saved brief/);
        assert.equal(
          await taskLink.getAttribute("href"),
          `#task/${plannedID}/activity`,
        );
        assert.equal(await taskLink.getAttribute("target"), "_blank");
        assert.match(await p.locator(".milestone").innerText(), /1 ready/);
        await viewport(320);
        await summary.click();
        const handoff = {
          project: "Relay",
          text:
            "Accepted #21 · Preserve <markup> and spacing.\nBlocked #30 · " +
            "界".repeat(80),
          version: "a".repeat(64),
          sources: [
            {
              id: 21,
              title: "Check <b>navigation</b>",
              revision: "b".repeat(40),
              kind: "Accepted",
            },
            {
              id: 30,
              title: "Check " + "x".repeat(110),
              revision: code,
              kind: "Blocked",
            },
          ],
        };
        const live = p.locator("#fields .handoff");
        await p.route("**/api/handoff?project=Relay", (call) =>
          call.fulfill({ json: handoff }),
        );
        await live.locator("summary").first().click();
        assert.equal(
          await live.locator(".review-quote").textContent(),
          handoff.text,
        );
        assert.equal(await live.locator("button").count(), 0);
        await viewport(320);
        assert.equal(await brief.inputValue(), "An unsaved edit");
        await brief.fill(description);
        await button("Close milestone…").click();
        await viewport(320);
        await button("Confirm close").click();
        await closed();
        await plan.click();
        assert.equal(await brief.inputValue(), description);
        assert.equal(await title.inputValue(), "");
        assert.equal(await p.locator(".past-plans[open]").count(), 0);
        await p.locator(".past-plans > summary").click();
        await summary.click();
        assert.match(await taskLink.innerText(), /Review the saved brief/);
        assert.ok(
          (await p.locator(".past-plans").innerText()).includes(milestone),
        );
        await viewport(320);
        await button("Cancel").click();
        console.log(
          "Project plan byte limits, exact opt-in, progress and milestone history passed",
        );

        await p.locator("#add").click();
        await project.selectOption("Relay");
        assert.ok(!(await include.isChecked()));
        assert.equal(await picker.inputValue(), markdown.id);
        await verifyScope(note, markdown);
        const access = p.getByRole("checkbox", {
          name: "Allow read-only repository access",
        });
        assert.ok(!(await access.isChecked()));
        await access.check();
        await picker.selectOption(context.id);
        assert.ok(!(await access.isChecked()));
        await verifyScope(note, context);
        await viewport(320);
        await p.locator("#fields textarea").fill("Review prompt limits");
        const rangeAdd = p.waitForRequest("**/api/action");
        await button("Create task").click();
        const payload = (await rangeAdd).postDataJSON();
        assert.equal(payload.scope, context.id);
        assert.equal(payload.repository, undefined);
        await button("Start worker").click();
        await verifyScope(p.locator("#fields"), {
          ...context,
          repository: undefined,
        });
        await checkRepairConsent();
        for (const width of [320, 390, 1280]) await viewport(width);
        await button("Cancel").click();
        await button("Context").click();
        const preview = await p.locator("article > pre").textContent();
        assert.ok(Buffer.byteLength(preview) <= 20000);
        for (const path of context.files) {
          assert.ok(preview.includes(path));
          assert.ok(
            !preview.includes(snap.files.find((f) => f.path === path).text),
          );
        }
        await p.locator("#add").click();
        await project.selectOption("Relay");
        await access.check();
        await picker.selectOption(navigation.id);
        assert.ok(!(await access.isChecked()));
        await access.check();
        await picker.selectOption(docs.id);
        assert.equal(await access.count(), 0);
        await picker.selectOption(markdown.id);
        assert.ok(!(await access.isChecked()));
        await picker.selectOption(navigation.id);
        await verifyScope(note, navigation);
        await note.locator(".repository-access summary").click();
        await viewport(320);
        await access.check();
        await p
          .locator("#fields textarea")
          .fill("Check reading task search results");
        const pending = p.waitForRequest("**/api/action");
        await button("Create task").click();
        const request = (await pending).postDataJSON();
        assert.equal(request.sourceRev, code);
        assert.equal(request.scope, navigation.id);
        assert.equal(request.expectedScope, undefined);
        assert.equal(request.planRev, undefined);
        assert.equal(request.repository, navigation.repository.version);
        await button("Fork").click();
        assert.match(
          await p.locator("#fields").innerText(),
          /Forks keep this access/,
        );
        await button("Cancel").click();
        await button("Start worker").click();
        await verifyScope(p.locator("#fields"), navigation);
        assert.equal(await access.count(), 0);
        assert.ok(
          (await p.locator("#fields").innerText()).includes(navigation.label),
        );
        assert.equal(await picker.count(), 0);
        assert.match(await route.innerText(), /OpenAI · Simulation/);
        await checkRepairConsent();
        await viewport(320);
        await button("Cancel").click();
        for (const tab of ["Changes", "Files"]) {
          await button(tab).click();
          const summary = p.locator(".code-scope > summary");
          assert.ok((await summary.innerText()).includes(navigation.label));
          await summary.click();
          await verifyScope(p.locator("article"), navigation);
          for (const width of [320, 390, 1280]) await viewport(width);
        }
        const files = p.locator("#file-rows .entry");
        assert.equal(await files.count(), navigation.files.length);
        for (const [i, path] of navigation.files.entries())
          assert.equal(await files.nth(i).textContent(), path);
        // Capture start consent without launching a second isolated build.
        await button("Start worker").click();
        const id = Number(new URL(p.url()).hash.split("/")[1]);
        await p.route(
          "**/api/action",
          (call) => call.fulfill({ json: { id, stage: "Ready" } }),
          { times: 1 },
        );
        const starting = p.waitForRequest("**/api/action");
        await budget.selectOption("12");
        await button("Start").click();
        const start = (await starting).postDataJSON();
        assert.equal(start.op, "start");
        assert.equal(start.budget, 12);
        assert.equal(start.id, id);
        assert.equal(start.scope, undefined);
        assert.equal(start.expectedScope, navigation.id);
        assert.equal(start.expectedRepository, navigation.repository.version);
        assert.equal(start.repository, undefined);
        assert.equal(start.expectedLive, false);
        await p.locator("#dialog").waitFor({ state: "hidden" });
        console.log(
          "Code pin, isolated checks, scope confirmation and repair consent passed",
        );

        // Add a separate single-scope project in this browser only.
        const scope = {
          id: "fixture-routing",
          label: "Request routing",
          files: ["policy/routing.blood"],
          checks: "Blood build and offline routing checks",
        };
        const external = {
          project: "Proxy fixture",
          revision: "a".repeat(40),
          scopes: [scope],
        };
        settings.projects.push(external.project);
        settings.registered.push(external);
        await p.route("**/api/settings", (call) =>
          call.fulfill({ json: settings }),
        );
        await p.reload();
        await button("Start worker").waitFor();
        await p.locator("#add").click();
        await project.selectOption("Relay");
        await picker.selectOption(navigation.id);
        await project.selectOption(external.project);
        assert.equal(await picker.count(), 0);
        assert.ok((await note.innerText()).includes(scope.label));
        await verifyScope(note, scope, external.revision);
        await viewport(320);
        await p.locator("#fields textarea").fill("Review request routing");
        const saved = await p.evaluate(
          async (id) => (await fetch("/api/task/" + id)).json(),
          id,
        );
        saved.scope = scope;
        Object.assign(saved.task, {
          project: external.project,
          scope: scope.id,
          sourceRev: external.revision,
        });
        saved.files = { [scope.files[0]]: "namespace fixture" };
        await p.route("**/api/task/" + id, (call) =>
          call.fulfill({ json: saved }),
        );
        await p.route("**/api/action", (call) =>
          call.fulfill({ json: { id, stage: "Ready" } }),
        );
        const creating = p.waitForRequest("**/api/action");
        await button("Create task").click();
        const added = (await creating).postDataJSON();
        assert.equal(added.project, external.project);
        assert.equal(added.scope, scope.id);
        assert.equal(added.sourceRev, external.revision);
        await button("Start worker").click();
        await verifyScope(p.locator("#fields"), scope, external.revision);
        await checkRepairConsent();
        await viewport(320);
        const run = p.waitForRequest("**/api/action");
        await button("Start").click();
        assert.equal((await run).postDataJSON().expectedScope, scope.id);
        await p.locator("#dialog").waitFor({ state: "hidden" });
        // A saved task still discloses its original scope after deregistration.
        settings.registered.pop();
        settings.projects.pop();
        await p.reload();
        await button("Changes").click();
        await p.locator(".code-scope summary").click();
        await verifyScope(p.locator("article"), scope, external.revision);
        console.log(
          "Single-scope project, independent revision and retained scope passed",
        );
        // Generic profiles never claim a build or test run.
        Object.assign(scope, {
          id: "files-0123456789abcdef",
          label: "Selected files",
          files: ["docs/" + "a".repeat(110) + ".md", "config.toml"],
          checks: "Text checks and JSON/TOML syntax only",
        });
        saved.task.scope = scope.id;
        saved.files = {
          [scope.files[0]]: "# Title",
          "config.toml": "test = true",
        };
        settings.projects.push(external.project);
        settings.registered.push(external);
        await viewport(1280);
        await p.reload();
        await button("Start worker").waitFor();
        await p.locator("#add").click();
        await project.selectOption(external.project);
        await verifyScope(note, scope, external.revision);
        await viewport(320);
        await button("Cancel").click();
        for (const action of ["Assign", "Start worker"]) {
          await button(action).click();
          await verifyScope(p.locator("#fields"), scope, external.revision);
          await viewport(320);
          await button("Cancel").click();
        }
        await button("Changes").click();
        await p.locator(".code-scope summary").click();
        await verifyScope(p.locator("article"), scope, external.revision);
        assert.match(
          await p.locator("article").innerText(),
          /Static checks only/,
        );
        await viewport(320);
        scope.id = "ranges-0123456789abcdef";
        saved.task.scope = scope.id;
        await p.reload();
        await button("Changes").click();
        await p.locator(".code-scope summary").click();
        await verifyScope(p.locator("article"), scope, external.revision);
        assert.match(
          await p.locator("article").innerText(),
          /Static checks only/,
        );
        await viewport(320);
        console.log("Static checks and targeted edit disclosures passed");

        // Exercise a run with a scoped copy, including a reload during the pause.
        const ready = saved.task;
        saved.task = {
          ...ready,
          stage: "Working",
          edit: true,
          turn: 9,
          budget: 12,
        };
        const boardView = (call) => call.fulfill({ json: [saved.task] });
        await p.route("**/api/board", boardView);
        await p.reload();
        await button("Activity").click();
        const counter = p.locator("footer .calls");
        assert.ok(await counter.isVisible());
        assert.equal(await counter.innerText(), "Call 9 / 12");
        await button("Stop worker").click();
        assert.match(
          await p.locator("#fields").innerText(),
          /ignores any outstanding response/,
        );
        await button("Cancel").click();
        const progress = "Updated <b>limits</b> in " + scope.files[0];
        Object.assign(saved.task, { stage: "Blocked", paused: true, progress });
        scope.repository = {
          version: "b".repeat(64),
          files: ["support.ts"],
          bytes: 200,
        };
        await p.reload();
        await button("Resume worker").waitFor();
        assert.equal(await p.locator(".tag").innerText(), "Paused");
        assert.equal(await p.locator("#note select").inputValue(), "guide");
        assert.equal(
          await p.locator("article .saved-progress .prose").textContent(),
          progress,
        );
        assert.equal(await p.locator("article .saved-progress b").count(), 0);
        assert.ok(await button("Return to Ready").isVisible());
        await viewport(1280);
        assert.match(
          await p.locator("#list .worker").innerText(),
          /Call 9 \/ 12/,
        );
        await viewport(320, 700);
        await button("Resume worker").click();
        assert.match(await route.innerText(), /OpenAI · Simulation/);
        assert.equal(
          await p.locator("#dialog").evaluate((el) => el.scrollTop),
          0,
        );
        await verifyScope(p.locator("#fields"), scope, external.revision);
        assert.match(
          await p.locator("#fields").innerText(),
          /must reread the lines/,
        );
        const consent = p.locator('#fields input[name="edit"]');
        const repair = p.locator('#fields input[name="repair"]');
        assert.equal(await budget.inputValue(), "6");
        assert.ok(
          await consent.evaluate(
            (el) => el.required && !el.checked && !el.validity.valid,
          ),
        );
        assert.ok(await repair.isDisabled());
        for (const width of [1280, 390, 320]) await viewport(width);
        await consent.check();
        await repair.check();
        await budget.selectOption("24");
        const resuming = p.waitForRequest("**/api/action");
        await button("Resume").click();
        const resumed = (await resuming).postDataJSON();
        assert.equal(resumed.op, "resume");
        assert.equal(resumed.id, id);
        assert.equal(resumed.rev, ready.rev);
        assert.equal(resumed.budget, 24);
        assert.equal(resumed.expectedScope, scope.id);
        assert.equal(resumed.expectedRepository, scope.repository.version);
        assert.equal(resumed.expectedLive, false);
        assert.ok(resumed.confirm && resumed.edit && resumed.repair);
        await p.locator("#dialog").waitFor({ state: "hidden" });
        saved.task.edit = false;
        await p.reload();
        await button("Resume worker").click();
        assert.equal(await budget.inputValue(), "6");
        assert.equal(await consent.count(), 0);
        assert.equal(await repair.count(), 0);
        await button("Cancel").click();
        saved.task.paused = false;
        await p.reload();
        await button("Return to Ready").waitFor();
        assert.equal(await button("Resume worker").count(), 0);
        // Decisions identify the exact request. Only the server sets the new files.
        const decisions = [];
        const resolveScope = (call) => {
          const payload = call.request().postDataJSON();
          decisions.push(payload);
          if (payload.op === "approve-scope")
            saved.scope = saved.scopeRequest.scope;
          saved.task = {
            ...ready,
            rev: saved.task.rev + 1,
            scope: saved.scope.id,
          };
          delete saved.scopeRequest;
          return call.fulfill({ json: saved.task });
        };
        await p.route("**/api/action", resolveScope);
        const card = p.locator(".scope-review");
        const reason = "Update <em>both</em> references & keep the test.";
        const approveScope = button("Approve scope");
        const staticScope = {
          ...scope,
          id: "ranges-123456789abcdef0",
          files: [...scope.files, "support.ts"],
          repository: undefined,
        };
        const expanded = {
          id: "expanded-011100",
          label: "Approved changes",
          files: [...navigation.files, "source.blood"],
          checks: "Build and run navigation checks",
        };
        for (const [next, op] of [
          [staticScope, "deny-scope"],
          [expanded, "approve-scope"],
        ]) {
          const approve = op === "approve-scope";
          const version = (approve ? "f" : "a").repeat(64);
          if (approve) saved.scope = navigation;
          const rev = saved.task.rev + 1;
          Object.assign(saved.task, {
            stage: "Blocked",
            paused: true,
            scope: saved.scope.id,
            pendingScope: version,
            rev,
          });
          saved.scopeRequest = {
            reason,
            version,
            paths: [{ path: next.files.at(-1), bytes: 200 }],
            scope: next,
            totalBytes: 1000,
          };
          if (!approve) {
            saved.scopeRequest.version = "e".repeat(64);
            await p.reload();
            await p.getByText(/Scope request unavailable/).waitFor();
            assert.equal(await approveScope.count(), 0);
            saved.scopeRequest.version = version;
          }
          await p.reload();
          await approveScope.waitFor();
          assert.equal(await card.locator(".prose").textContent(), reason);
          assert.equal(await card.locator("em").count(), 0);
          assert.equal(
            await card.locator(".scope-targets code").textContent(),
            next.files.at(-1),
          );
          assert.deepEqual(
            await card.locator(".scope-files code").allTextContents(),
            saved.scope.files,
          );
          const summary = await card.innerText();
          assert.ok(summary.includes(next.checks));
          assert.match(summary, /Start the worker separately/);
          assert.equal(summary.includes("No build or test run"), !approve);
          for (const label of [
            "Resume worker",
            "Return to Ready",
            "Fork",
            "Start worker",
          ])
            assert.equal(await button(label).count(), 0);
          for (const width of [1280, 390, 320]) await viewport(width);
          await button("Files").click();
          await button("Review scope").click();
          await (approve ? approveScope : button("Decline")).click();
          await button("Start worker").waitFor();
          assert.deepEqual(decisions.at(-1), { op, id, rev, version });
          await button("Start worker").click();
          await verifyScope(
            p.locator("#fields"),
            approve ? expanded : scope,
            external.revision,
          );
          assert.ok(!(await consent.isChecked()));
          await button("Cancel").click();
        }
        assert.equal(decisions.length, 2);
        saved.scope = scope;
        await p.unroute("**/api/action", resolveScope);
        console.log(
          "Versioned scope decisions, held starts and isolated build disclosures passed",
        );
        await p.unroute("**/api/board", boardView);
        saved.task = ready;
        delete scope.repository;
        console.log(
          "Live call counts, paused progress and fresh resume confirmations passed",
        );
        // Exercise selective retrieval offline without sending a real report.
        const rows = [21, 22].map((key, i) => ({
          id: key,
          rev: key + 2,
          revision: i ? external.revision : "b".repeat(40),
          text: `#${key} Keep <markup> literal\nReport · ${"界".repeat(120)}`,
        }));
        saved.references = [];
        // This synthetic project uses a separate revision from its original task.
        await p.route("**/api/guides", (call) => call.fulfill({ json: [] }));
        const searches = [],
          actions = [];
        await p.route("**/api/reviews", (call) => {
          const query = call.request().postDataJSON();
          searches.push(query);
          return call.fulfill({ json: query.query ? [] : rows });
        });
        await p.route("**/api/action", (call) => {
          const action = call.request().postDataJSON();
          actions.push(action);
          saved.references =
            action.op === "include-review"
              ? [...saved.references, rows.find((r) => r.id === action.source)]
              : saved.references.filter((r) => r.id !== action.source);
          saved.task.rev++;
          saved.context = saved.references.map((r) => r.text).join("\n");
          return call.fulfill({ json: saved.task });
        });
        await p.reload();
        await button("Context").click();
        await button("Find reviews").waitFor();
        assert.deepEqual(searches, []);
        await button("Find reviews").click();
        const quote = p.locator("article .review-card .review-quote");
        assert.equal(await quote.first().textContent(), rows[0].text);
        assert.deepEqual(searches, [{ id, query: "" }]);
        assert.equal(
          await p.locator(".review-card a").first().getAttribute("href"),
          "#task/21/activity",
        );
        assert.match(
          await p.locator(".review-card").first().innerText(),
          /Different revision/,
        );
        await viewport(320);
        const search = p.locator("#review-picker input");
        await search.fill("sample search");
        await search.press("Enter");
        await p.getByText("No matching reviews.").waitFor();
        assert.deepEqual(searches.at(-1), { id, query: "sample search" });
        assert.deepEqual(actions, []);
        await search.fill("");
        await button("Search").click();
        const before = saved.task.rev;
        await button("Include").first().click();
        await button("Remove").waitFor();
        assert.deepEqual(actions[0], {
          op: "include-review",
          id,
          rev: before,
          source: 21,
          sourceRev: 23,
        });
        assert.equal(
          await p.locator("article > pre").textContent(),
          rows[0].text,
        );
        await button("Find reviews").click();
        await button("Include").click();
        await p.getByText("Prior reviews · 2/2").waitFor();
        assert.equal(await p.locator("#guide-picker").count(), 0);
        assert.equal(await button("Find reviews").count(), 0);
        await button("Start worker").click();
        const disclosure = p.locator("#fields .review-preview");
        assert.match(
          await disclosure.locator("summary").innerText(),
          /2 prior review excerpts.*Different revision/,
        );
        await disclosure.locator("summary").click();
        assert.equal(
          await disclosure.locator(".review-quote").first().textContent(),
          rows[0].text,
        );
        assert.equal(await disclosure.locator("button").count(), 0);
        await viewport(320);
        await button("Cancel").click();
        await button("Remove").first().click();
        await button("Find reviews").waitFor();
        assert.equal(await quote.textContent(), rows[1].text);
        assert.equal(actions.at(-1).op, "remove-review");
        assert.equal(actions.at(-1).source, 21);
        // One local handoff and one review share the two context slots.
        const packet = { ...handoff, project: external.project };
        const handoffs = [];
        await p.route("**/api/handoff/" + id, (call) => {
          handoffs.push(call.request().method());
          return call.fulfill({ json: packet });
        });
        await p.route("**/api/action", (call) => {
          const data = call.request().postDataJSON();
          actions.push(data);
          saved.handoff = data.op === "include-handoff" ? packet : null;
          saved.task.rev++;
          return call.fulfill({ json: saved.task });
        });
        const panel = p.locator("article .handoff");
        const open = panel.locator("summary").first();
        assert.deepEqual(handoffs, []);
        const actionCount = actions.length;
        await open.click();
        assert.equal(
          await panel.locator(".review-quote").textContent(),
          packet.text,
        );
        assert.deepEqual(handoffs, ["GET"]);
        assert.equal(actions.length, actionCount);
        const link = panel.locator("a").first();
        assert.equal(await link.getAttribute("href"), "#task/21/activity");
        assert.equal(await link.getAttribute("target"), "_blank");
        assert.equal(await panel.locator("b,markup").count(), 0);
        await viewport(320);
        const rev = saved.task.rev;
        await button("Include handoff").click();
        await button("Remove handoff").waitFor();
        assert.equal(await p.locator("#guide-picker").count(), 0);
        assert.deepEqual(actions.at(-1), {
          op: "include-handoff",
          id,
          rev,
          version: packet.version,
        });
        assert.equal(await button("Find reviews").count(), 0);
        assert.equal(
          await panel.locator(".review-quote").textContent(),
          packet.text,
        );
        await button("Start worker").click();
        const shared = p.locator("#fields .handoff");
        assert.match(
          await shared.locator("summary").first().innerText(),
          /Sending.*Different revision/,
        );
        await shared.locator("summary").first().click();
        assert.equal(
          await shared.locator(".review-quote").textContent(),
          packet.text,
        );
        assert.equal(await shared.locator("button").count(), 0);
        for (const w of [320, 390, 791, 1280]) await viewport(w);
        await button("Cancel").click();
        await button("Remove handoff").click();
        await button("Find reviews").waitFor();
        await p.locator("#guide-picker").waitFor();
        assert.deepEqual(actions.at(-1), {
          op: "remove-handoff",
          id,
          rev: rev + 1,
          version: packet.version,
        });
        assert.equal(await panel.locator(".review-quote").count(), 0);
        assert.deepEqual(handoffs, ["GET"]);
        saved.task.stage = "Review";
        await p.reload();
        await quote.waitFor();
        assert.equal(await button("Find reviews").count(), 0);
        assert.equal(await button("Remove").count(), 0);
        console.log(
          "Prior reviews, exact excerpts, two-item limit and start disclosure passed",
        );
      }
    } else assert.equal(await sourceLink.count(), 0);

    // Accepted suggestions stay private until the user enables the saved text.
    const learning = await p.evaluate(async () =>
      (await fetch("/api/settings")).json(),
    );
    const sample = {
      project: "Clock",
      task: 1,
      id: 100,
      state: "Suggested",
      rev: 1,
      text: "Always use a fixed clock.",
      recurring: true,
      accepted: 7,
      limit: 360,
      evidence: Array.from({ length: 6 }, (_, i) => ({
        task: 6 - i,
        title: "Check <b>time</b> " + "x".repeat(90),
        rule: "Keep  exact\n<em>spacing</em> & `ticks` " + i,
        revision: "abcdefabc" + "0".repeat(31),
        checks: 3,
        passed: 2,
        milestone: "Ship <i>clock</i>",
      })),
    };
    const once = {
      ...sample,
      id: 101,
      accepted: 1,
      recurring: false,
      evidence: sample.evidence.slice(0, 1),
      text: "é".repeat(181),
    };
    const full = {
      ...once,
      project: "Calendar",
      id: 102,
      text: "Check daylight saving.",
    };
    learning.skills = [
      sample,
      once,
      full,
      ...[103, 104, 105].map((id) => ({
        ...full,
        id,
        state: "Enabled",
        text: "Rule " + id,
      })),
    ];
    await p.route("**/api/settings", (call) =>
      call.fulfill({ json: learning }),
    );
    await viewport(1280);
    await p.reload();
    await p.locator('[data-do="view"][data-id="Learning"]').click();
    const suggestions = p.locator('[data-do="skillview"]');
    await suggestions.first().click();
    assert.match(
      await suggestions.first().innerText(),
      /Recurring · 7 accepted reviews/,
    );
    const evidence = p.locator(".learning .review-card");
    assert.equal(await evidence.count(), 6);
    assert.match(
      await p.locator(".learning h3").first().innerText(),
      /latest 6/i,
    );
    const first = evidence.first();
    assert.equal(
      await first.locator(".review-quote").textContent(),
      sample.evidence[0].rule,
    );
    assert.equal(
      await first.locator("a").getAttribute("href"),
      "#task/6/activity",
    );
    assert.equal(await first.locator("a").getAttribute("target"), "_blank");
    assert.equal(await first.locator("code").textContent(), "abcdefabc");
    assert.match(
      await first.innerText(),
      /2\/3 checks passed · Ship <i>clock<\/i>/,
    );
    assert.equal(await evidence.locator("b,em,i").count(), 0);
    for (const w of [1024, 791, 390, 320]) await viewport(w);
    const rule = p.locator("#rule");
    await rule.fill("é".repeat(180));
    assert.equal(await p.locator("#rule-size").innerText(), "360/360 bytes");
    assert.ok(await button("Enable skill").isDisabled());
    assert.ok(await button("Dismiss").isDisabled());
    assert.ok(await button("Save edit").isEnabled());
    assert.match(await p.locator("#rule-hint").innerText(), /Save edit first/);
    await rule.fill("é".repeat(601));
    assert.ok(await button("Save edit").isDisabled());
    await rule.fill(sample.text);
    assert.ok(await button("Enable skill").isEnabled());
    await button("Back").click();
    await viewport(320);
    await suggestions.nth(1).click();
    await p.getByText("1 accepted review", { exact: true }).waitFor();
    assert.equal(await evidence.count(), 0);
    assert.ok(await button("Open source task #6").isVisible());
    assert.ok(await button("Enable skill").isDisabled());
    assert.match(await p.locator("#rule-hint").innerText(), /Shorten and save/);
    await rule.fill("é".repeat(182));
    assert.ok(await button("Save edit").isEnabled());
    await button("Back").click();
    await suggestions.nth(2).click();
    await p.getByText("Disable a skill in this project first.").waitFor();
    assert.ok(await button("Enable skill").isDisabled());
    await viewport(320);
    console.log(
      "Recurring review evidence, rule edits and project limits passed",
    );

    // Similarity only puts a pair up for review. Choosing wording is still local.
    const left = {
      task: 21,
      title: "Midnight <b>run</b>",
      text: "Freeze time in timer tests.",
    };
    const right = {
      task: 24,
      title: "Timeout",
      text: "Use a fixed clock for timer tests.",
    };
    const pair = {
      project: "Clock",
      left,
      right,
      score: 921,
      threshold: 830,
      reason: "Shared timer terms",
    };
    const pairs = [
      pair,
      {
        ...pair,
        left: {
          task: 25,
          title: "Calendar",
          text: "Check all calendar dates before saving.",
        },
        right: {
          task: 26,
          title: "Save",
          text: "Validate the dates before saving.",
        },
      },
    ];
    const decisions = [];
    learning.related = { state: "ready", pairs };
    await p.route("**/api/action", (call) => {
      const data = call.request().postDataJSON();
      decisions.push(data);
      pairs.shift();
      if (data.choice === "separate") return call.fulfill({ json: { id: 0 } });
      learning.skills.push({
        ...sample,
        id: 112,
        task: right.task,
        text: right.text,
        corrections: 2,
        accepted: 2,
        evidence: [left, right].map((x) => ({
          ...x,
          rule: x.text,
          correction: true,
          paraphrase: x === left,
        })),
      });
      return call.fulfill({ json: { id: 112 } });
    });
    await viewport(1280);
    await p.locator('[data-do="view"][data-id="Learning"]').click();
    const compare = p.locator('[data-do="compare"]').first();
    await compare.click();
    const proposal = button("Suggest rule");
    await proposal.waitFor();
    const panel = p.locator("#comparison");
    assert.deepEqual(await panel.locator(".review-quote").allTextContents(), [
      left.text,
      right.text,
    ]);
    const explanation = await panel.innerText();
    assert.ok(explanation.includes(pair.reason));
    assert.match(explanation, /0\.921.*0\.830/);
    assert.equal(await panel.locator("a b").count(), 0);
    assert.equal(
      await panel.locator("a").last().getAttribute("href"),
      "#task/24/activity",
    );
    assert.equal(await panel.locator("input:checked").count(), 0);
    assert.ok(await proposal.isDisabled());
    for (const width of [1280, 320]) await viewport(width);
    await panel.locator('input[name="wording"][value="right"]').check();
    assert.ok(await proposal.isEnabled());
    assert.deepEqual(decisions, []);
    await proposal.click();
    await evidence.filter({ hasText: "Confirmed paraphrase" }).waitFor();
    assert.equal(await rule.inputValue(), right.text);
    const confirm = { op: "related", left: 21, right: 24, choice: "right" };
    assert.deepEqual(decisions, [confirm]);
    await button("Back").click();
    await compare.click();
    await button("Keep separate").click();
    await compare.waitFor({ state: "detached" });
    assert.deepEqual(decisions, [
      confirm,
      { op: "related", left: 25, right: 26, choice: "separate" },
    ]);
    console.log(
      "Related corrections, manual wording and separate decisions passed",
    );
    await checkSessions(p);

    console.log(
      "Desktop, mobile, Git diff, bookmark, review, fork, skill, memory, cloud fixture, approval, search and paging passed",
    );
  } finally {
    await browser.close();
    console.log(errors);
    assert.deepEqual(errors, []);
  }
})().catch((e) => {
  console.error(e.message);
  process.exit(1);
});

// A disposable transport exercises the real Wasm page without a Codex login.
async function checkSessions(p) {
  const project = "Demo",
    id = "1".repeat(32),
    other = "2".repeat(32);
  const standard = {
    model: "gpt-6.3-astra",
    effort: "medium",
    speed: "standard",
  };
  const fast = { ...standard, effort: "high", speed: "fast" };
  const ultra = { model: "gpt-6.2-astra", effort: "max", speed: "ultrafast" };
  const models = [standard.model, ultra.model].map((model, i) => ({
    worker: "openai",
    model,
    label: i ? "GPT-6.2 Astra" : "GPT-6.3 Astra",
    live: true,
    efforts: ["medium", "high", "max"],
    speeds: i ? ["standard", "fast", "ultrafast"] : ["standard", "fast"],
  }));
  let offers = {
    allowYolo: true,
    models,
    weekly: { available: true, remaining: 72, resetsAt: 1800000000 },
    defaults: [{ project: "Other", choice: ultra }],
  };
  let offline = false,
    refreshes = 0;
  const current = {
    id,
    project,
    title: "Refine the list",
    choice: standard,
    rev: 1,
    status: "idle",
  };
  const handoff = {
    ...current,
    id: "3".repeat(32),
    title: "Continue the project",
  };
  const sessions = [
    handoff,
    current,
    {
      id: other,
      project,
      title: "Check links",
      choice: ultra,
      rev: 12,
      status: "approval",
    },
  ];
  const long = "x".repeat(220),
    changes = [];
  const items = Array.from({ length: 30 }, (_, i) => ({
    id: i + 2,
    kind: i % 2 ? "assistant" : "user",
    text: "Step " + i + " · " + long,
  }));
  items.splice(
    26,
    4,
    {
      id: 28,
      kind: "user",
      text: "Keep the filter visible when the list gets long.",
    },
    {
      id: 29,
      kind: "assistant",
      text: "I’ll check how the panel handles keyboard focus and a narrow screen.",
    },
    { id: 30, kind: "tool", text: "Completed · npm test -- list" },
    {
      id: 31,
      kind: "assistant",
      text: "The results now scroll independently. All ten list tests passed, including keyboard navigation at 320px.",
    },
  );
  const task = { id: 97, project, title: "Fix the navigation", stage: "Ready" };
  const agents = [];
  await p.route("**/api/settings", (call) =>
    call.fulfill({
      json: { sessions: true, codex: true, projects: [project] },
    }),
  );
  await p.route("**/api/board", (call) => call.fulfill({ json: [task] }));
  await p.route("**/api/task/97", (call) => call.fulfill({ json: { task } }));
  await p.route("**/api/sessions", (call) => {
    const req = call.request().postDataJSON(),
      session = sessions.find((row) => row.id === req.id);
    if (req.op === "options") {
      refreshes++;
      return offline
        ? call.fulfill({ json: { error: "Not available" } })
        : call.fulfill({ json: offers });
    }
    if (req.op === "list")
      return call.fulfill({
        json: { projects: [project, "Other"], sessions },
      });
    if (req.op === "read") {
      if (req.after === session.rev && !req.before)
        return call.fulfill({
          json: { id: session.id, rev: session.rev, unchanged: true },
        });
      if (session === handoff)
        return call.fulfill({
          json: {
            ...handoff,
            approval: "",
            ...(handoff.rev === 1
              ? { starter: "Starter task", items: [] }
              : {
                  items: [{ id: 1, kind: "user", text: changes.at(-1).text }],
                }),
          },
        });
      const result = req.before
        ? [{ id: 1, kind: "user", text: "First message" }]
        : req.id === id
          ? items
          : [{ id: 1, kind: "tool", text: "<strong>Checking…</strong>" }];
      return call.fulfill({
        json: {
          ...session,
          items: result,
          ...(session === current && agents.length ? { agents } : {}),
          approval: session.status === "approval" ? "echo <example>" : "",
        },
      });
    }
    changes.push(req);
    if (req.op === "new") {
      current.choice = req.choice;
      return call.fulfill({ json: { id } });
    }
    if (req.op === "send") {
      session.choice = req.choice;
      session.yolo = req.yolo === true;
    }
    session.rev++;
    session.status = req.op === "send" ? "running" : "idle";
    return call.fulfill({ json: { ok: true } });
  });
  await p.setViewportSize({ width: 1280, height: 800 });
  await p.goto("http://127.0.0.1:" + process.argv[2] + "/");
  const open = p.locator('#nav [data-do="sessions"]');
  await open.waitFor();
  const pick = (key) =>
    p.locator(`#board-sessions [data-do=sessions-pick][data-id="${key}"]`);
  const card = p.locator('#list [data-do=open][data-id="97"]');
  await pick(id).waitFor();
  assert.ok(await card.isVisible());
  await p.locator("#search").fill("check links");
  assert.ok(await pick(other).isVisible());
  assert.ok(await pick(id).isHidden());
  await p.locator("#search").clear();
  assert.ok(await pick(id).isVisible());
  assert.equal(refreshes, 0, "Listing sessions needs no model catalog");
  // Check the narrowest fixed rail, where centered text used to wrap and
  // shift both lines of History & terminal away from the icon.
  for (const width of [1041, 1280]) {
    await p.setViewportSize({ width, height: 800 });
    const alignment = await p.locator("#nav").evaluate((nav) => {
      const geometry = (action) => {
        const row = nav.querySelector('[data-do="' + action + '"]');
        const icon = row.querySelector("svg");
        const range = document.createRange();
        range.selectNodeContents(icon.nextSibling);
        return {
          lines: range.getClientRects().length,
          left: range.getBoundingClientRect().left,
          height: row.getBoundingClientRect().height,
        };
      };
      return [geometry("sessions"), geometry("codex")];
    });
    assert.equal(alignment[0].lines, 1);
    assert.deepEqual(alignment[1], alignment[0], "Sidebar at " + width);
  }
  await open.click();
  const work = p.locator("#sessions"),
    log = work.locator("#session-log"),
    draft = work.locator("textarea");
  const click = (name) =>
    work.locator('[data-do="sessions-' + name + '"]').click();
  const create = work.locator("#session-create");
  const initial = create.locator("#session-initial");
  const next = work.locator("#session-next");
  const route = work.locator("#session-route");
  const summary = route.locator(":scope > summary");
  const send = work.locator("#session-send .primary");
  const permission = work.locator("#session-yolo");
  const risk = work.locator("#session-risk");
  const modes = (area) =>
    area
      .locator("select")
      .evaluateAll((elements) =>
        Object.fromEntries(elements.map((el) => [el.name, el.value])),
      );
  const refresh = async () => {
    const button = work.locator('[data-do="sessions-refresh"]:visible');
    await button.click();
    await button.and(p.locator(":enabled")).waitFor();
  };
  await initial.locator("select").first().waitFor();
  assert.deepEqual(await modes(initial), standard);
  assert.match(await create.locator(".session-weekly").innerText(), /72%/);
  assert.match(await create.locator(".session-reset").innerText(), /UTC/);
  await create.locator("[name=project]").selectOption("Other");
  assert.deepEqual(await modes(initial), ultra);
  await create.locator("[name=project]").selectOption(project);
  assert.deepEqual(await modes(initial), standard);
  assert.ok(
    await initial.locator('[value="ultrafast"]').evaluate((el) => el.disabled),
  );
  await initial.locator("[name=effort]").selectOption("high");
  await initial.locator("[name=speed]").selectOption("fast");
  assert.deepEqual(await modes(initial), fast);
  await work.locator("#session-create input").fill(current.title);
  await create.locator("button.primary").click();
  await log.locator(".session-entry").first().waitFor();
  assert.deepEqual(changes, [
    { op: "new", project, title: current.title, choice: fast },
  ]);
  const bottom = () =>
    log.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop < 2);
  assert.ok(await bottom());
  await draft.fill("first draft");
  await summary.click();
  assert.deepEqual(await modes(next), fast);
  await route.locator("#session-permission summary").click();
  assert.ok(!(await permission.isChecked()));
  await permission.check();
  assert.ok(await risk.isVisible());
  // Tasks and conversations share one board. Returning to a session restores
  // the draft but never the permission to run unrestricted commands.
  assert.equal(await p.locator("dialog[open]").count(), 0);
  await card.click();
  await work.waitFor({ state: "hidden" });
  await p.locator("#detail h2").filter({ hasText: task.title }).waitFor();
  await pick(id).click();
  await work.locator("#session-status").getByText("Ready").waitFor();
  assert.equal(await draft.inputValue(), "first draft");
  assert.ok(!(await permission.isChecked()));
  await summary.click();
  await route.locator("#session-permission summary").click();
  await permission.check();
  await pick(other).click();
  await work.locator("#session-access pre").waitFor();
  assert.ok(!(await permission.isChecked()));
  assert.ok(await risk.isHidden());
  assert.deepEqual(await modes(next), ultra);
  assert.equal(
    await work.locator("#session-access pre").textContent(),
    "echo <example>",
  );
  assert.equal(await log.locator("strong").count(), 1);
  assert.equal(await draft.inputValue(), "");
  await draft.fill("other draft");
  await click("deny");
  await work.locator("#session-access").waitFor({ state: "hidden" });
  assert.deepEqual(changes.at(-1), { op: "deny", id: other, rev: 12 });
  await p.setViewportSize({ width: 320, height: 700 });
  await work.locator("#session-select").selectOption(id);
  await work.locator("#session-status").getByText("Ready").waitFor();
  assert.equal(await draft.inputValue(), "first draft");
  await summary.click();
  assert.deepEqual(await modes(next), fast);
  await next.locator("[name=model]").selectOption(ultra.model);
  assert.deepEqual(await modes(next), { ...standard, model: ultra.model });
  await next.locator("[name=effort]").selectOption("max");
  await next.locator("[name=speed]").selectOption("ultrafast");
  assert.deepEqual(await modes(next), ultra);
  assert.ok(await route.evaluate((el) => el.scrollWidth <= el.clientWidth));
  offers.models = [models[0]];
  await refresh();
  assert.ok(await send.isDisabled());
  assert.match(
    await route.locator(".session-mode-note").innerText(),
    /Unavailable/,
  );
  offers.models = models;
  await refresh();
  assert.deepEqual(await modes(next), ultra);
  assert.ok(!(await permission.isChecked()));
  assert.equal(await draft.inputValue(), "first draft");
  await summary.click();
  assert.ok(
    await log.evaluate(
      (el) =>
        el.scrollWidth <= el.clientWidth && el.scrollHeight > el.clientHeight,
    ),
  );
  await work.locator("#session-send .primary").click();
  await work.locator("#session-status").getByText("Working").waitFor();
  assert.deepEqual(changes.at(-1), {
    op: "send",
    id,
    rev: 1,
    text: "first draft",
    choice: ultra,
  });
  assert.equal(await draft.inputValue(), "");
  await summary.click();
  assert.match(await work.locator("#session-current").innerText(), /Ultrafast/);
  await next.locator("[name=model]").selectOption(standard.model);
  assert.deepEqual(await modes(next), standard);
  assert.ok(await send.isHidden());
  const beforeOpen = refreshes;
  await click("close");
  await work.waitFor({ state: "hidden" });
  assert.equal(current.status, "running");
  await p.locator('button[data-do="menu"].mobile').click();
  const refreshed = p.waitForResponse(
    (r) =>
      r.url().endsWith("/api/sessions") &&
      r.request().postDataJSON().op === "options",
  );
  await open.click();
  await refreshed;
  await work.locator("#session-status").getByText("Working").waitFor();
  assert.ok(refreshes > beforeOpen);
  assert.deepEqual(await modes(next), standard);
  await log.evaluate((el) => {
    el.scrollTop = 100;
  });
  items.push({ kind: "assistant", id: 32, text: "Live update" });
  current.rev++;
  await log.getByText("Live update").waitFor();
  assert.ok(await log.evaluate((el) => Math.abs(el.scrollTop - 100) < 2));
  const anchor = await log.locator("[data-anchor]").first().textContent();
  items.splice(0, 10);
  current.rev++;
  await work.locator("#session-pages").waitFor();
  assert.equal(
    await log.locator("[data-anchor]").first().textContent(),
    anchor,
  );
  assert.ok(await log.evaluate((el) => Math.abs(el.scrollTop - 100) < 2));
  assert.ok(await draft.isVisible());
  await click("earlier");
  await log.getByText("First message").waitFor();
  assert.equal(await draft.isVisible(), false);
  await work.locator("#session-pages [data-do=sessions-latest]").click();
  await log.getByText("Live update").waitFor();
  assert.ok(await bottom());
  items.push({ kind: "tool", id: 33, text: "Completed · " + long + long });
  current.rev++;
  await log.locator("details").waitFor();
  assert.ok(await bottom());
  await checkAgentMap(p, current, agents, items, task);
  const stopRev = current.rev;
  await click("stop");
  await work.locator("#session-status").getByText("Ready").waitFor();
  assert.deepEqual(changes.at(-1), { op: "stop", id, rev: stopRev });
  assert.deepEqual(await modes(next), standard);
  await work.locator("#session-select").selectOption(other);
  assert.equal(await draft.inputValue(), "other draft");

  // The first prompt is an editable suggestion. A deliberate empty draft
  // survives a return visit in the same tab just like any other edit.
  const starter = work.locator("#session-starter");
  const select = work.locator("#session-select");
  await select.selectOption(handoff.id);
  await starter.waitFor();
  assert.equal(await draft.inputValue(), "Starter task");
  await draft.fill("");
  await select.selectOption(other);
  await work.locator("#session-title").getByText("Check links").waitFor();
  assert.equal(await draft.inputValue(), "other draft");
  await select.selectOption(handoff.id);
  await work.locator("#session-title").getByText(handoff.title).waitFor();
  assert.equal(await draft.inputValue(), "");
  assert.equal(changes.length, 4);
  await draft.fill("Edited prompt");
  await summary.click();
  offline = true;
  await refresh();
  assert.match(
    await route.locator(".session-mode-note").innerText(),
    /Catalog unavailable/,
  );
  assert.ok(await send.isEnabled());
  assert.ok(await route.locator("#session-permission").isHidden());
  offline = false;
  offers.weekly.available = false;
  await refresh();
  assert.match(
    await route.locator(".session-weekly").last().innerText(),
    /unavailable/,
  );
  await route.locator("#session-permission summary").click();
  await permission.check();
  assert.match(await risk.innerText(), /Unrestricted/);
  await summary.click();
  assert.equal(await draft.inputValue(), "Edited prompt");
  await send.click();
  await log.getByText("Edited prompt").waitFor();
  assert.ok(await starter.isHidden());
  assert.deepEqual(changes.at(-1), {
    op: "send",
    id: handoff.id,
    rev: 1,
    text: "Edited prompt",
    choice: standard,
    yolo: true,
  });
  assert.match(await risk.innerText(), /now/);
  await p.keyboard.press("Escape");
  await work.waitFor({ state: "hidden" });
  await work
    .locator("#session-yolo:not(:checked)")
    .waitFor({ state: "attached" });
  assert.equal(changes.length, 5);
  // A private fork has separate, read-only consent. The catalog request
  // carries no draft, and no terminal permissions follow a mode selection.
  const child = "55555555-5555-5555-5555-555555555555";
  const token = "a".repeat(64);
  const messages = [];
  await p.route("**/api/codex", (call) => {
    const req = call.request().postDataJSON();
    const thread = { id: child, project, title: "My fork", canSend: true };
    if (req.op === "list") return call.fulfill({ json: { threads: [thread] } });
    if (req.op === "turns")
      return call.fulfill({ json: { ...thread, turns: [] } });
    messages.push(req);
    return call.fulfill({
      json:
        req.op === "prepare"
          ? { id: child, token }
          : { id: child, turn: "44444444-4444-4444-4444-444444444444" },
    });
  });
  const fork = p.locator("#codex");
  const command = (action) =>
    fork.locator('[data-do="codex-' + action + '"]').click();
  await p.locator('button[data-do="menu"].mobile').click();
  await p.locator('#nav [data-do="codex"]').click();
  await command("thread");
  await command("write");
  const question = "Explain one earlier decision.";
  await fork.locator("#codex-message").fill(question);
  offers.models = [];
  await command("options");
  await fork.getByText(/No available models/).waitFor();
  assert.ok(await fork.locator('[data-do="codex-preview"]').isDisabled());
  assert.deepEqual(messages, []);
  offers.models = models;
  await command("options");
  const picker = fork.locator("#codex-modes");
  await picker.waitFor();
  assert.deepEqual(await modes(picker), standard);
  assert.equal(await fork.locator("input[type=checkbox]").count(), 0);
  await picker.locator("[name=model]").selectOption(ultra.model);
  await picker.locator("[name=speed]").selectOption("ultrafast");
  await picker.locator("[name=effort]").selectOption("max");
  assert.equal(await fork.locator("#codex-message").inputValue(), question);
  assert.deepEqual(messages, []);
  await command("preview");
  await fork.getByText("GPT-6.2 Astra · Max · Ultrafast · read-only").waitFor();
  assert.deepEqual(messages, [{ op: "prepare", id: child }]);
  await command("send");
  await fork.getByText("Turn started").waitFor();
  assert.deepEqual(messages.at(-1), {
    op: "send",
    id: child,
    token,
    text: question,
    choice: ultra,
  });
  await command("close");
  console.log(
    "Sessions, model defaults, weekly usage, command permissions, drafts, mobile paging and read-only fork modes passed",
  );
}

// A subagent can finish and emit its final usage while its parent is still
// working. Keep both visible, and the command fold open throughout the stream.
async function checkAgentMap(p, current, agents, items, task) {
  const log = p.locator("#session-log");
  const node = (id) =>
    p.locator(`#agent-map [data-do=agent-focus][data-id="${id}"]`);
  const row = (id) => log.locator(`[data-anchor="${id}"]`);
  const lead = {
    id: 0,
    parent: 0,
    status: "running",
    name: "Lead",
    model: current.choice.model,
    output: 100,
    elapsed: 8000,
  };
  agents.push(
    lead,
    { ...lead, id: 1, name: "Scout <em data-unsafe>", output: 0, elapsed: 0 },
    {
      ...lead,
      id: 2,
      parent: 1,
      name: "Editor",
      status: "pending",
      output: 0,
      elapsed: 0,
    },
  );
  current.children = 2;
  const tool = {
    id: 34,
    epoch: 2,
    at: 4100,
    kind: "tool",
    agent: 1,
    text: "Completed · npm test",
    detail: "<b data-unsafe>All passed</b>",
  };
  const reply = {
    id: 35,
    epoch: 2,
    at: 4300,
    kind: "assistant",
    agent: 1,
    text: "Two files",
  };
  items.push(tool, reply);
  current.rev++;
  await node(1).waitFor();
  assert.match(await node(0).innerText(), /12\.5\s*tok\/s/);
  assert.doesNotMatch(await node(2).innerText(), /\d\s*tok\/s|Infinity|NaN/);
  assert.equal(await p.locator("#agent-map [data-unsafe]").count(), 0);
  await node(1).click();
  await p.locator("#agent-inspect").filter({ hasText: "Scout" }).waitFor();
  assert.ok(await row(32).isHidden());
  const fold = row(34).locator("details[data-seq]");
  assert.ok(!(await fold.evaluate((el) => el.open)));
  await fold.locator("summary").click();
  assert.ok((await fold.innerText()).includes(tool.detail));
  assert.equal(await log.locator("[data-unsafe]").count(), 0);

  // The browser asks only for changes since its latest rendered snapshot.
  const unchanged = await p.waitForResponse((r) => {
    if (!r.url().endsWith("/api/sessions")) return false;
    const req = r.request().postDataJSON();
    return (
      req.op === "read" && req.id === current.id && req.after === current.rev
    );
  });
  assert.equal((await unchanged.json()).unchanged, true);
  Object.assign(agents[1], { status: "completed", output: 55, elapsed: 5000 });
  reply.text += " checked.";
  items.push({
    id: 36,
    epoch: 2,
    at: 8131,
    kind: "assistant",
    text: "Parent still working.",
  });
  current.rev++;
  await row(35).filter({ hasText: reply.text }).waitFor();
  assert.equal(await row(35).count(), 1);
  assert.match(await node(1).innerText(), /11(?:\.0)?\s*tok\/s/);
  assert.ok(await fold.evaluate((el) => el.open));
  assert.ok(await row(36).isHidden());
  assert.equal(await p.locator("#session-status").innerText(), "Working");
  for (const width of [1280, 390, 320]) {
    await p.setViewportSize({ width, height: 700 });
    const fits = await p
      .locator("#sessions, #session-log, #agent-inspect")
      .evaluateAll((els) =>
        els.every(
          (el) => el.clientWidth > 0 && el.scrollWidth <= el.clientWidth + 1,
        ),
      );
    assert.ok(fits, "Agent drill-down fits at " + width);
  }
  await p.setViewportSize({ width: 1280, height: 780 });
  const pin = p.locator("[data-do=sessions-pin]");
  await pin.click();
  await p.locator("#list .row").first().click();
  await p.locator("#detail h2").filter({ hasText: task.title }).waitFor();
  assert.ok(await row(35).isVisible());
  const pane = p.locator("#sessions");
  const start = await pane.boundingBox();
  const detail = await p.locator("#detail").boundingBox();
  assert.ok(start.x >= detail.x + detail.width - 1);
  assert.ok(start.width >= 400 && detail.width >= 400);
  const original = await row(35).elementHandle();
  reply.text += " Test passed.";
  current.rev++;
  await row(35).filter({ hasText: reply.text }).waitFor();
  assert.ok(await original.evaluate((el) => el.isConnected));
  task.rev = 2;
  task.stage = "Working";
  // Board refresh runs every four seconds, longer than the suite default.
  await p
    .locator("#list h3")
    .filter({ hasText: "Working" })
    .waitFor({ timeout: 9000 });
  assert.ok(await fold.evaluate((el) => el.open));
  await pin.click();
  await p.setViewportSize({ width: 390, height: 700 });
  await p.locator("#agent-toggle").click();
  assert.ok(await node(0).isHidden());
  await p.locator("#agent-toggle").click();
  await node(0).click();
  await row(36).waitFor();
  assert.ok(await row(35).isHidden());
  await node("all").click();
  assert.ok((await row(35).isVisible()) && (await row(36).isVisible()));
}
