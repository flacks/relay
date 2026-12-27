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
    const viewport = async (width, height = 844) => {
      await p.setViewportSize({ width, height });
      const over = await p.evaluate(() =>
        Array.from(
          document.querySelectorAll(
            "body,header,main,#list,.intro,.bar,.buttons,article,footer,.tabs,.outcome,.proposed",
          ),
        )
          .filter((el) => el.clientWidth && el.scrollWidth > el.clientWidth + 1)
          .map((el) => el.tagName + el.className),
      );
      assert.deepEqual(over, [], String(width) + "px " + over.join(","));
    };
    await p.locator(".row").first().click();
    for (const w of [
      320, 360, 390, 500, 768, 790, 791, 850, 1024, 1041, 1280, 1650,
    ])
      await viewport(w);
    await viewport(390);
    await button("Review →").click();
    await button("Enable skill").click();
    await button("Preview memory-mcp").click();
    await p.locator("#memory").filter({ hasText: "store_memory" }).waitFor();
    await p
      .locator("#rule")
      .fill("Match the viewport width to an available parent.");
    await button("Save edit").click();
    await button("Enable skill").waitFor();
    await p.getByRole("button", { name: /Open source/ }).click();
    await button("Accept review").click();
    await button("Mark done").click();
    await button("Follow up").click();
    await p.locator("#fields textarea").fill("Investigate narrow clock");
    await button("Create fork").click();
    await button("Context").click();
    await button("Include matches").click();
    await button("Exclude").waitFor();
    assert.match(await p.locator("article pre").innerText(), /Selected memory/);
    await button("Assign").click();
    await p.locator("#fields select").selectOption("openai|gpt-6.3-astra");
    await p.locator("#submit").click();
    await p.locator(".facts").filter({ hasText: "OpenAI" }).waitFor();
    await button("Start worker").click();
    await button("Start").click();
    await p.waitForFunction(async () =>
      (await (await fetch("/api/board")).json()).some(
        (t) => t.title === "Investigate narrow clock" && t.stage === "Review",
      ),
    );
    await p.reload();
    await p
      .locator(".row")
      .filter({ hasText: "Investigate narrow clock" })
      .click();
    await p
      .locator(".outcome")
      .filter({ hasText: "Simulated response" })
      .waitFor();
    await button("Back").click();
    await p.locator(".row").filter({ hasText: "Archived discussion" }).click();
    await button("Search history").click();
    await p.locator("#fields input").fill("DECISION");
    await button("Search").click();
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
    console.log(
      "Desktop, mobile, fork, skill, memory, cloud fixture, approval, search and paging passed",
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
