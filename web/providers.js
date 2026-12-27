"use strict";

// The catalog is authoritative. Changing models resets costly modes, and an
// unavailable assignment always needs a new explicit choice.
const Providers = (() => {
  const names = { openai: "OpenAI", strata: "Strata", subq: "SubQ" };
  const name = (t) => names[t.worker] || t.worker;
  const label = (v) =>
    v === "xhigh" ? "Extra high" : v.charAt(0).toUpperCase() + v.slice(1);
  const key = (t) => t.worker + "|" + t.model;
  const find = (catalog, t) => catalog.models.find((m) => key(m) === key(t));
  const expectedLive = (catalog, t) => find(catalog, t)?.live === true;
  const effort = (t) => t.effort || (t.worker === "openai" ? "medium" : "");
  const speed = (t) => t.speed || "standard";
  const summary = (catalog, t) =>
    [
      find(catalog, t)?.label || t.model,
      label(effort(t)),
      speed(t) === "standard" && !effort(t) ? "" : label(speed(t)),
    ]
      .filter(Boolean)
      .join(" · ");

  function route(catalog, t) {
    const m = find(catalog, t);
    if (!m) return "Unavailable";
    return m.live ? (t.worker === "strata" ? "Local" : "Cloud") : "Simulation";
  }

  function describe(root, catalog, t, asking = false) {
    const m = t && find(catalog, t);
    const valid =
      m &&
      (m.efforts.length ? m.efforts.includes(effort(t)) : !effort(t)) &&
      m.speeds.includes(speed(t));
    const message = document.createElement("div");
    message.className = "provider-route";
    root.replaceChildren(message);
    if (!valid) {
      message.textContent = "Unavailable. Choose another model or mode.";
      return false;
    }
    const title = document.createElement("strong");
    title.textContent = name(t) + " · " + route(catalog, t);
    message.append(title);
    const content = asking
      ? "Your question and up to 8 code excerpts"
      : "Task context and code";
    message.append(
      !m.live
        ? "No external call."
        : t.worker === "strata"
          ? content + " stay local."
          : content + " go to " + name(t) + ".",
    );
    if (speed(t) !== "standard" || ["max", "ultra"].includes(effort(t))) {
      const hint = document.createElement("span");
      hint.className = "provider-usage";
      hint.textContent = "May use more of your allowance.";
      message.append(hint);
    }
    return true;
  }

  function mount(root, catalog, initial, button, asking = false) {
    root.innerHTML = `
      <label>Model<select name="model" required></select></label>
      <label>Effort<select name="effort"></select></label>
      <label>Speed<select name="speed"></select></label>
      <div class="provider-info" aria-live="polite"></div>`;
    const [model, reasoning, tier] = root.querySelectorAll("select");
    const info = root.querySelector(".provider-info");
    const seed = initial || catalog.default;
    let selected;
    for (const m of catalog.models) model.add(new Option(m.label, key(m)));
    if (!find(catalog, seed)) model.add(new Option("Choose a model…", ""), 0);
    model.value = key(seed);
    if (!model.value) model.value = "";
    function configure(control, options, value) {
      control.replaceChildren(...options.map((v) => new Option(label(v), v)));
      control.parentElement.hidden = options.length < 2;
      if (options.includes(value)) control.value = value;
    }
    function update() {
      const m = catalog.models.find((x) => key(x) === model.value);
      selected = m && {
        worker: m.worker,
        model: m.model,
        effort: reasoning.value,
        speed: tier.value,
      };
      button.disabled = !describe(info, catalog, selected, asking);
      if (asking)
        button.textContent = selected ? "Ask " + name(selected) : "Ask";
    }
    function choose(first) {
      const m = catalog.models.find((x) => key(x) === model.value);
      configure(reasoning, m?.efforts || [], first ? effort(seed) : "medium");
      configure(tier, m?.speeds || [], first ? speed(seed) : "standard");
      update();
    }
    model.onchange = () => choose(false);
    reasoning.onchange = tier.onchange = update;
    choose(true);
    return () => selected;
  }
  return { name, route, summary, expectedLive, describe, mount };
})();
