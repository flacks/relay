"use strict";
// This reader never sends a document or a search term to a worker.
const $ = (s) => document.querySelector(s);
const input = $("#search"),
  filter = $("#category"),
  results = $("#results");
const refs = $("#references"),
  page = $("#page"),
  content = $("#content");
const catalog = new Map();
let revision,
  searchId = 0,
  readId = 0,
  timer,
  category = "",
  selected;
function node(tag, text = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}
function count(n, noun) {
  return n + " " + noun + (n === 1 ? "" : noun === "match" ? "es" : "s");
}
async function request(path = "", params) {
  const response = await fetch(
    "/api/library" + path,
    params && {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Relay": "1" },
      signal: AbortSignal.timeout(30000),
      body: JSON.stringify({ revision, ...params }),
    },
  );
  const data = await response.json();
  if (!response.ok)
    throw Error(data.error || "Library unavailable. Reload to retry.");
  if (params && path !== "/commit" && data.revision !== revision)
    throw Error("Library changed. Reload to see the new revision.");
  return data;
}

function pathButton(path, label = path) {
  const b = node("button", label);
  b.dataset.path = path;
  return b;
}
function markCurrent() {
  for (const b of results.querySelectorAll("button")) {
    if (b.dataset.id === selected?.id && b.dataset.path === selected.path)
      b.setAttribute("aria-current", "true");
    else b.removeAttribute("aria-current");
  }
}
function valid(skill, path) {
  return skill && (path === "SKILL.md" || skill.references.includes(path));
}
function render(rows, total, query) {
  const hits = document.createDocumentFragment();
  let last;
  for (const { id, path = "SKILL.md", line, snippet } of rows) {
    const skill = catalog.get(id);
    if (!valid(skill, path)) continue;
    if (!query && !category && last !== skill.category) {
      last = skill.category;
      hits.append(node("h3", last));
    }
    const b = pathButton(path, "");
    b.dataset.id = id;
    b.append(node("strong", skill.name));
    if (query) b.append(node("small", path + " · " + line));
    b.append(
      node(
        "span",
        query && snippet && snippet !== "---" ? snippet : skill.description,
      ),
    );
    b.onclick = () => openFile(skill, path, { line });
    hits.append(b);
  }
  $("#status").textContent = !total
    ? "No matches"
    : rows.length < total
      ? rows.length + " of " + total
      : count(total, query ? "match" : "skill");
  results.replaceChildren(hits);
  results.scrollTop = 0;
  markCurrent();
}
function search(now = false) {
  clearTimeout(timer);
  const ticket = ++searchId,
    query = input.value.trim();
  filter.disabled = !!query;
  filter.value = query ? "" : category;
  if (!query) {
    const rows = [...catalog.values()].filter(
      (s) => !category || s.category === category,
    );
    render(rows, rows.length);
    return;
  }
  results.replaceChildren();
  $("#status").textContent = "Searching…";
  timer = setTimeout(
    async () => {
      try {
        const data = await request("/search", { query });
        if (ticket === searchId) render(data.hits, data.total, query);
      } catch (e) {
        if (ticket === searchId) $("#status").textContent = e.message;
      }
    },
    now ? 0 : 240,
  );
}

// Interpret only local links from the manifest. Leave HTML and arbitrary URLs inert.
function prose(row, line, skill) {
  let start = 0;
  for (const token of line.matchAll(
    /\[([^\]\n]{1,240})\]\(([^)\n]+)\)|`([^`\n]+)`/g,
  )) {
    const path = (token[2] || token[3]).replace(/^\.\//, "");
    row.append(line.slice(start, token.index));
    if (valid(skill, path)) row.append(pathButton(path, token[1] || path));
    else row.append(token[3] ? node("code", token[3]) : token[0]);
    start = token.index + token[0].length;
  }
  row.append(line.slice(start));
}
function display(text, skill, line, last = line) {
  const fragment = document.createDocumentFragment();
  const lines = text.split(/\r?\n/);
  const end = lines[0] === "---" ? lines.indexOf("---", 1) : -1;
  const first = lines.findIndex((s, i) => i > end && s.trim());
  const heading = lines[first]?.match(/^# (.+)/);
  const title = node("h2", heading ? heading[1] : skill.name);
  title.id = "name";
  if (heading) {
    title.dataset.line = first + 1;
    if (first + 1 === line) title.className = "match";
  }
  fragment.append(title);
  if (selected.path === "SKILL.md" && skill.description) {
    const purpose = node("p", skill.description);
    purpose.id = "purpose";
    fragment.append(purpose);
  }
  const meta = node("details");
  if (end > 0) {
    meta.append(node("summary", "Metadata"));
    meta.open = !!line && line <= end + 1;
    fragment.append(meta);
  }
  let fence = "";
  for (const [i, value] of lines.entries()) {
    if (heading && i === first) continue;
    const row = node("div");
    row.dataset.line = i + 1;
    if (i <= end) {
      row.textContent = value;
      meta.append(row);
    } else {
      const marker = value.match(/^\s*(```|~~~)/)?.[1];
      if (marker || fence) {
        row.className = "literal";
        row.textContent = value;
        if (marker && (!fence || marker === fence)) fence = fence ? "" : marker;
      } else {
        const heading = value.match(/^#{1,6} (.+)/);
        if (heading) row.className = "heading";
        prose(row, heading ? heading[1] : value, skill);
      }
      fragment.append(row);
    }
    if (i + 1 >= line && i + 1 <= last) row.classList.add("match");
  }
  content.replaceChildren(fragment);
  page.focus();
  page.scrollTop = 0;
  $("#content .match")?.scrollIntoView({ block: "center" });
}

async function openFile(skill, path, { line, last, lesson } = {}) {
  if (!valid(skill, path)) return;
  const ticket = ++readId,
    searchTicket = searchId;
  selected = { id: skill.id, path };
  $("#file-actions").hidden = true;
  document.body.classList.add("reading");
  $("#welcome").hidden = true;
  $("#tools").hidden = page.hidden = false;
  $("#guide").disabled = path === "SKILL.md";
  $("#file").textContent = skill.id + (path === "SKILL.md" ? "" : " / " + path);
  refs.open = false;
  refs.hidden = !skill.references.length;
  refs.querySelector("summary").textContent =
    "References · " + skill.references.length;
  refs
    .querySelector("div")
    .replaceChildren(
      ...skill.references.map((p) =>
        pathButton(p, p.slice("references/".length)),
      ),
    );
  content.replaceChildren();
  page.scrollTop = 0;
  markCurrent();
  const message = $("#reader-error");
  message.classList.remove("saved");
  message.textContent = "Opening…";
  try {
    const [data, proposal] = await Promise.all([
      request("/read", { id: skill.id, path }),
      lesson && request("/lesson", { ...lesson, id: skill.id }),
    ]);
    if (ticket !== readId) return;
    if (data.id !== skill.id || data.path !== path)
      throw Error("File changed. Reload to retry.");
    if (lesson) {
      // A delayed draft must never pull the user away from a new search.
      if (
        searchTicket !== searchId ||
        !document.body.classList.contains("reading")
      ) {
        message.textContent = "Draft canceled. Reopen it from Learning.";
        return;
      }
      if (
        proposal.id !== skill.id ||
        proposal.accepted !== lesson.accepted ||
        !Number.isSafeInteger(proposal.line) ||
        !proposal.text.split("\n")[proposal.line - 1]?.startsWith("- ") ||
        frontMatter(proposal.text) !== frontMatter(data.text)
      )
        throw Error("Draft changed. Choose a skill again in Learning.");
    }
    message.textContent = "";
    original = data.text;
    $("#file-actions").hidden = !editable;
    display(data.text, skill, line, last);
    if (lesson)
      edit(proposal.text, null, {
        source: lesson,
        project: proposal.project,
        line: proposal.line,
      });
  } catch (e) {
    if (ticket === readId) message.textContent = e.message;
  }
}
function back() {
  document.body.classList.remove("reading");
  refs.open = false;
  (results.querySelector("[aria-current]") || input).focus();
}
$("#back").onclick = back;
$("#reader").onclick = (e) => {
  const b = e.target.closest("button[data-path]");
  if (b) openFile(catalog.get(selected.id), b.dataset.path);
};
input.oninput = () => search();
filter.onchange = () => {
  category = filter.value;
  search();
};
document.onkeydown = (e) => {
  if (editor.open || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "Enter" && e.target === input) search(true);
  if (e.key === "/" && e.target !== input) {
    e.preventDefault();
    back();
    input.focus();
  } else if (e.key === "Escape" && e.target !== input) {
    if (refs.open) refs.open = false;
    else back();
  }
};
function updateCatalog(data) {
  revision = data.revision;
  editable = data.editable === true;
  $(".library header small").textContent = editable
    ? "Local · main"
    : "Read only";
  $("#revision").textContent = revision.slice(0, 9);
  $("#revision").title = revision;
  catalog.clear();
  filter.replaceChildren(filter.options[0]);
  const groups = new Set();
  let total = 0;
  for (const skill of data.skills) {
    catalog.set(skill.id, skill);
    total += skill.references.length;
    groups.add(skill.category);
  }
  for (const name of groups) filter.append(node("option", name));
  $("#total").textContent =
    count(catalog.size, "skill") + " · " + count(total, "reference");
  input.disabled = false;
  search();
}
request()
  .then((data) => {
    updateCatalog(data);
    if (location.hash.startsWith("#lesson/")) {
      const match =
        /^#lesson\/([1-9]\d*)\/(\d+)\/([1-9]\d*)\/([0-9a-f]{40})\/([^/]+\/[^/]+)$/.exec(
          location.hash,
        );
      if (!match || !match.slice(1, 4).map(Number).every(Number.isSafeInteger))
        throw Error("Invalid draft. Choose a skill again in Learning.");
      const [, lesson, rev, accepted, saved, id] = match;
      if (!editable || saved !== revision || !catalog.has(id))
        throw Error("Library changed. Choose a skill again in Learning.");
      return openFile(catalog.get(id), "SKILL.md", {
        lesson: {
          lesson: Number(lesson),
          rev: Number(rev),
          accepted: Number(accepted),
        },
      });
    }
    const link = /^#guide\/([0-9a-f]{40})\/([^/]+\/[^/]+)\/(\d+)-(\d+)$/.exec(
      location.hash,
    );
    if (!link) return;
    const [, saved, id, first, last] = link;
    if (saved !== revision || !catalog.has(id)) {
      $("#status").textContent =
        "Library changed. See the saved excerpt in the task.";
      return;
    }
    return openFile(catalog.get(id), "SKILL.md", {
      line: Number(first),
      last: Number(last),
    });
  })
  .catch((e) => {
    $("#status").textContent = e.message;
  });

// Only the reviewed text and its matching token may leave the review screen.
const editor = $("#editor"),
  draft = $("#draft"),
  diff = $("#diff"),
  versions = $("#versions"),
  statusLine = $("#edit-status");
let editable, original, mode, busy, token, lessonDraft;

function frontMatter(text) {
  if (selected.path !== "SKILL.md") return "";
  return (
    text.match(/^[ \t]*---[ \t]*\n(?:[^\n]*\n)*?---[ \t]*(?:\n|$)/)?.[0] || ""
  );
}
function changed() {
  const dirty = draft.value !== original;
  window.onbeforeunload = dirty
    ? (e) => {
        e.preventDefault();
        e.returnValue = true;
      }
    : null;
  const meta = frontMatter(original);
  const blocked = frontMatter(draft.value) !== meta;
  statusLine.textContent = blocked
    ? "Undo the changes to the metadata first."
    : "";
  $("#preview").disabled =
    blocked || !dirty || !draft.value.slice(meta.length).trim();
}
draft.oninput = changed;

function showMode(next) {
  mode = next;
  const [title, hint, buttons] = {
    edit: [
      lessonDraft ? "Draft from Learning" : "Edit Markdown",
      lessonDraft
        ? `${lessonDraft.project} · ${count(lessonDraft.source.accepted, "approved review")}. Check that the rule applies beyond this project and remove private details.`
        : frontMatter(original)
          ? "Edit the body below the metadata block."
          : "",
      ["cancel-edit", "preview"],
    ],
    review: [
      "Review changes",
      "Commit this file locally on main. Nothing will be pushed.",
      ["commit", "revise"],
    ],
    discard: [
      "Discard changes?",
      "This draft exists only in this window.",
      ["stay", "discard"],
    ],
    history: ["File history", "", ["cancel-edit"]],
  }[mode];
  editor.dataset.mode = mode;
  $("#edit-title").textContent = title;
  $("#edit-file").textContent = selected.id + "/" + selected.path;
  statusLine.textContent = "";
  $("#edit-hint").textContent = hint;
  draft.hidden = mode !== "edit";
  diff.hidden = mode !== "review";
  versions.hidden = mode !== "history";
  for (const b of $("#edit-actions").children)
    b.hidden = !buttons.includes(b.id);
  if (!editor.open) editor.showModal();
  if (!draft.hidden) {
    changed();
    draft.focus();
  } else if (!diff.hidden) {
    diff.scrollTop = 0;
    diff.focus();
  } else $("#" + buttons[0]).focus();
}

function closeEdit() {
  window.onbeforeunload = null;
  editor.close();
  draft.value = "";
  diff.replaceChildren();
  versions.replaceChildren();
  token = null;
  lessonDraft = null;
}
function cancelEdit() {
  if (busy) return;
  if (mode === "review" || mode === "discard") showMode("edit");
  else if (mode === "edit" && draft.value !== original) showMode("discard");
  else closeEdit();
}
$("#stay").onclick =
  $("#revise").onclick =
  $("#cancel-edit").onclick =
    cancelEdit;
$("#discard").onclick = closeEdit;
editor.oncancel = (e) => {
  e.preventDefault();
  cancelEdit();
};

async function perform(label, action) {
  if (busy) return;
  busy = true;
  draft.readOnly = true;
  const buttons = [...editor.querySelectorAll("button:enabled:not([hidden])")];
  for (const b of buttons) b.disabled = true;
  statusLine.textContent = label;
  try {
    await action();
  } catch (e) {
    statusLine.textContent =
      mode === "review" && e.name !== "Error"
        ? "Commit not confirmed. Copy your draft before reloading to check."
        : e.message;
  } finally {
    busy = draft.readOnly = false;
    for (const b of buttons) b.disabled = false;
  }
}

function edit(text, commit, proposal) {
  lessonDraft = proposal;
  const meta = frontMatter(original);
  draft.value = meta + text.slice(frontMatter(text).length);
  showMode("edit");
  if (commit) $("#edit-title").textContent = "Restore " + commit.slice(0, 9);
  if (proposal) {
    // Measure the wrapped prefix in the actual editor, including on narrow screens.
    const value = draft.value;
    const lines = value.split("\n");
    const i = proposal.line - 1;
    const start = i ? lines.slice(0, i).join("\n").length + 1 : 0;
    draft.value = value.slice(0, start);
    const top = draft.scrollHeight;
    draft.value = value;
    draft.setSelectionRange(start, start + lines[i].length);
    draft.scrollTop =
      top > draft.clientHeight ? top - draft.clientHeight / 3 : 0;
  } else draft.setSelectionRange(meta.length, meta.length);
}
$("#edit").onclick = () => edit(original);
$("#history").onclick = () => {
  showMode("history");
  perform("Loading…", async () => {
    const data = await request("/history", selected);
    statusLine.textContent = "";
    data.versions.forEach(({ commit, date }, i) => {
      const row = node(i ? "button" : "div", date);
      row.append(
        node("code", commit.slice(0, 9)),
        node("span", i ? "Load draft" : "Current"),
      );
      if (i) {
        row.dataset.commit = commit;
        row.onclick = () =>
          perform("Loading…", async () => {
            const data = await request("/version", { ...selected, commit });
            edit(data.text, commit);
          });
      }
      versions.append(row);
    });
    $("#edit-hint").textContent =
      data.versions.length < 2
        ? "No earlier versions."
        : "Review a draft before restoring." +
          (frontMatter(original) ? " Current metadata stays in place." : "");
    versions.querySelector("button")?.focus();
  });
};

function changeRequest() {
  return { ...selected, text: draft.value, lesson: lessonDraft?.source };
}
$("#preview").onclick = () =>
  perform("Preparing diff…", async () => {
    const data = await request("/preview", changeRequest());
    token = data.token;
    // Group adjacent lines so a large deletion stays one selectable block.
    const lines = data.diff.split("\n");
    const kind = (i) =>
      i < 2
        ? "file"
        : { "+": "ins", "-": "del", "@": "hunk" }[lines[i][0]] || "";
    diff.replaceChildren();
    for (let i = 0; i < lines.length;) {
      const start = i,
        cls = kind(i);
      i++;
      while (i < lines.length && kind(i) === cls) i++;
      const block = node("div", lines.slice(start, i).join("\n"));
      block.className = cls;
      diff.append(block);
    }
    showMode("review");
  });
$("#commit").onclick = () =>
  perform("Committing…", async () => {
    const text = draft.value;
    const data = await request("/commit", { ...changeRequest(), token });
    closeEdit();
    updateCatalog(data);
    original = text;
    display(text, catalog.get(selected.id));
    $("#reader-error").classList.add("saved");
    $("#reader-error").textContent =
      "Committed " + revision.slice(0, 9) + " locally on main.";
  });
