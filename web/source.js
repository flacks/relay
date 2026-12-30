"use strict";
// One private download per visit. Browsing and search stay local. Only Ask sends a question to the selected model.
const $ = (s) => document.querySelector(s);
function node(tag, text, cls) {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
}
function link(text, href, cls) {
  const a = node("a", text, cls);
  a.href = href;
  return a;
}
function highlight(target, line, q) {
  const offset = q ? line.toLowerCase().indexOf(q) : -1;
  if (offset < 0) target.textContent = line;
  else
    target.append(
      line.slice(0, offset),
      node("mark", line.slice(offset, offset + q.length)),
      line.slice(offset + q.length),
    );
}
function drawer(open) {
  document.body.classList.toggle("browsing", open);
  $("#toggle").setAttribute("aria-expanded", String(open));
  $("#toggle").textContent = open ? "Close" : "Browse";
}
// Preserve the original text. Search marks take precedence over token colors.
function paint(row, line, language, q) {
  if (!language || (q && line.toLowerCase().includes(q))) {
    highlight(row, line, q);
    return;
  }
  if (line.trimStart().startsWith(language === "py" ? "#" : "//")) {
    row.append(node("span", line, "comment"));
    return;
  }
  let start = 0;
  const tokens =
    /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:fn|let|if|else|pub|return|def|elif|for|while|from|import|in|true|false|True|False|None|const|function|struct|namespace|continue|break|async|await|try|catch|except|with|class|assert|raise)\b/g;
  for (const match of line.matchAll(tokens)) {
    const token = match[0];
    row.append(
      line.slice(start, match.index),
      node("span", token, /^["']/.test(token) ? "literal" : "keyword"),
    );
    start = match.index + token.length;
  }
  row.append(line.slice(start));
}

function show({ revision, files, routes, history: commits }) {
  const paths = new Map(files.map((f) => [f.path, f.text]));
  const prefix = "#" + revision + "/";
  const goto = (path, n = 1) =>
    prefix + "file/" + encodeURIComponent(path) + "/" + n;
  const step = (r, i = 0) => prefix + "guide/" + (r + 1) + "/" + (i + 1);
  const query = $("#query"),
    items = $("#items"),
    code = $("#source");
  let path = "",
    line = 1,
    log = false;
  $("#revision").textContent = revision.slice(0, 9);
  $("#revision").title = revision;
  $("#toggle").onclick = () => {
    const opening = !document.body.classList.contains("browsing");
    if (opening && !$("#inquiry").hidden) tab(false);
    drawer(opening);
  };

  function markCurrent() {
    for (const a of items.querySelectorAll("a")) {
      const current =
        a.hash === goto(path, line) ||
        (a.classList.contains("filelink") && a.hash === goto(path));
      if (current) a.setAttribute("aria-current", "location");
      else a.removeAttribute("aria-current");
    }
  }
  function list() {
    items.replaceChildren();
    if (log) {
      items.append(node("p", "Paths open the pinned revision.", "hint"));
      for (const c of commits) {
        const group = node("details");
        const head = node("summary");
        head.append(node("code", c.oid.slice(0, 9)), node("span", c.title));
        group.append(head);
        for (const file of c.paths)
          if (paths.has(file)) group.append(link(file, goto(file), "filelink"));
        items.append(group);
      }
    } else {
      const q = query.value.trim().toLowerCase();
      let count = 0,
        prior = null,
        hits = 0;
      for (const f of files) {
        const dir = f.path.slice(0, f.path.lastIndexOf("/") + 1);
        const matches = [];
        if (q) {
          const lines = f.text.split("\n");
          for (let i = 0; i < lines.length; i++) {
            if (!lines[i].toLowerCase().includes(q)) continue;
            if (++hits > 80) continue;
            const a = link(null, goto(f.path, i + 1), "result");
            const excerpt = node("span");
            const at = lines[i].toLowerCase().indexOf(q);
            highlight(
              excerpt,
              lines[i].slice(Math.max(0, at - 36), at + q.length + 75),
              q,
            );
            a.append(node("small", i + 1), excerpt);
            matches.push(a);
          }
          if (!matches.length && !f.path.toLowerCase().includes(q)) continue;
        } else if (prior !== dir) {
          items.append(node("h3", dir || "Root"));
          prior = dir;
        }
        const a = link(null, goto(f.path), "filelink");
        const label = node("span");
        highlight(label, q ? f.path : f.path.slice(dir.length), q);
        a.append(label);
        items.append(a, ...matches);
        count++;
      }
      if (!count)
        items.append(node("p", "No matching files or lines.", "hint"));
      else if (hits > 80)
        items.prepend(
          node("p", "Showing 80 lines. Refine your search for more.", "hint"),
        );
    }
    markCurrent();
  }
  function tab(history, asking = false) {
    log = history;
    $("#files").setAttribute("aria-pressed", String(!log && !asking));
    $("#log").setAttribute("aria-pressed", String(log));
    $("#ask-tab").setAttribute("aria-pressed", String(asking));
    $("#inquiry").hidden = !asking;
    query.hidden = log || asking;
    items.hidden = asking;
    if (asking) return;
    list();
    items.scrollTop = 0;
  }
  $("#files").onclick = () => tab(false);
  $("#log").onclick = () => tab(true);
  query.oninput = () => {
    list();
    items.scrollTop = 0;
  };
  items.onclick = (e) => {
    const a = e.target.closest("a");
    if (a?.hash === location.hash) open();
    else if (a) drawer(false);
  };
  document.addEventListener("keydown", (e) => {
    if ($("#task-dialog")?.open) return;
    if (e.key === "Escape") drawer(false);
    if (
      e.key === "/" &&
      e.target !== query &&
      e.target !== question &&
      !e.ctrlKey &&
      !e.metaKey &&
      !e.altKey
    ) {
      e.preventDefault();
      if ($("#toggle").offsetWidth) drawer(true);
      tab(false);
      query.focus();
    }
  });

  const form = $("#question-form"),
    question = $("#question"),
    status = $("#ask-status"),
    answer = $("#ask-result"),
    focus = $("#focus-line");
  const send = $("#ask-send");
  let catalog, selection, loading;
  async function askTab() {
    tab(false, true);
    if (!answer.childNodes.length && !question.disabled) question.focus();
    if (selection || loading) return;
    loading = true;
    const picker = $("#ask-provider");
    picker.textContent = "Loading models…";
    try {
      const res = await fetch("/api/providers");
      if (!res.ok) throw Error();
      catalog = await res.json();
      selection = Providers.mount(picker, catalog, null, send, true);
    } catch {
      picker.textContent = "Couldn’t load models. Open Ask to retry.";
    } finally {
      loading = false;
    }
  }
  question.oninput = () => {
    const original = answer.querySelector("strong");
    if (original)
      original.hidden = question.value.trim() === original.textContent;
  };
  $("#ask-tab").onclick = askTab;
  $("#ask-mobile").onclick = () => {
    drawer(true);
    askTab();
  };
  $("#clear-ask").onclick = () => {
    question.value = "";
    focus.checked = false;
    answer.replaceChildren();
    status.textContent = "";
    question.focus();
  };
  answer.onclick = (e) => {
    const a = e.target.closest("a");
    if (a?.hash === location.hash) open();
    else if (a) drawer(false);
  };
  function offerTask(data, citations) {
    // Keep the task tied to this answer even if the draft or selected line changes.
    answer.append($("#task-template").content.cloneNode(true));
    const dialog = $("#task-dialog"),
      title = $("#task-title"),
      create = $("#task-create"),
      cancel = $("#task-cancel"),
      error = $("#task-error"),
      launch = $("#create-task");
    const refs = [...citations.keys()];
    let key;
    title.value = data.question
      .replace(/\s+/g, " ")
      .slice(0, title.maxLength)
      .replace(/[\uD800-\uDBFF]$/, "");
    $("#task-provider").textContent =
      "Ready · " + Providers.summary(catalog, data) + " · Read only";
    $("#task-revision").textContent = data.revision.slice(0, 9);
    $("#task-question").textContent = data.question;
    if (data.path)
      $("#task-refs").append(
        node("code", "Selected · " + data.path + ":" + data.line),
      );
    for (const range of new Set(citations.values()))
      $("#task-refs").append(node("code", range));
    // A narrow screen hides the source drawer. The modal must outlive a resize.
    launch.onclick = () => {
      document.body.append(dialog);
      dialog.showModal();
    };
    dialog.onclose = () => {
      if (!dialog.open) dialog.remove();
    };
    cancel.onclick = () => dialog.close();
    dialog.oncancel = (e) => {
      if (create.disabled) e.preventDefault();
    };
    $("#task-form").onsubmit = async (e) => {
      e.preventDefault();
      if (create.disabled) return;
      const text = title.value.trim().replace(/\s+/g, " ");
      if (!text) {
        error.textContent = "Enter a task title.";
        title.focus();
        return;
      }
      error.textContent = "";
      create.disabled = cancel.disabled = title.disabled = true;
      try {
        key ??= crypto.randomUUID();
        const res = await fetch("/api/action", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Relay": "1" },
          body: JSON.stringify({
            op: "from-source",
            text,
            query: data,
            refs,
            key,
          }),
        });
        const result = await res.json();
        if (!res.ok && result.error) {
          error.textContent = result.error;
          return;
        }
        if (!res.ok || !Number.isSafeInteger(result.id) || result.id < 1)
          throw Error();
        dialog.close();
        launch.textContent = "Open task";
        launch.onclick = () =>
          location.assign("/#task/" + result.id + "/activity");
        launch.onclick();
      } catch {
        error.textContent = "Couldn’t confirm task creation. Retry to check.";
      } finally {
        create.disabled = cancel.disabled = title.disabled = false;
      }
    };
  }
  form.onsubmit = async (e) => {
    e.preventDefault();
    const text = question.value.trim();
    if (e.submitter !== send || send.disabled || !selection?.() || !text)
      return;
    const data = { revision, question: text, ...selection() };
    data.expectedLive = Providers.expectedLive(catalog, data);
    if (focus.checked && !$("#focus-option").hidden)
      Object.assign(data, { path, line });
    if (new TextEncoder().encode(text).length > 1000) {
      status.textContent = "Shorten the question to 1,000 bytes.";
      return;
    }
    const lock = (v) => {
      for (const el of form.elements) el.disabled = v;
    };
    lock(true);
    answer.replaceChildren();
    status.textContent =
      "Checking this revision with " + Providers.name(data) + "…";
    try {
      const res = await fetch("/api/source/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Relay": "1" },
        body: JSON.stringify(data),
      });
      const result = await res.json();
      if (!res.ok) {
        status.textContent = result.error || "No answer received.";
        return;
      }
      if (result.revision !== revision) throw Error();
      if (!result.points.length) {
        status.textContent = result.sources.length
          ? "The excerpts didn’t answer this. Try a function name or include a line."
          : "No matching code. Try a function name or include a line.";
        return;
      }
      status.textContent =
        (result.simulated ? "Simulation · " : "") +
        Providers.summary(catalog, data) +
        " · " +
        revision.slice(0, 9);
      answer.append(node("strong", text));
      question.oninput();
      const citations = new Map();
      for (const p of result.points) {
        const block = node("section");
        const statement = node("p");
        const tokens = p.text.split("`");
        if (tokens.length % 2)
          tokens.forEach((t, i) =>
            statement.append(i % 2 ? node("code", t) : t),
          );
        else statement.textContent = p.text;
        block.append(statement);
        for (const id of p.refs) {
          const ref = result.sources[id - 1];
          const range =
            ref.first === ref.last
              ? String(ref.first)
              : ref.first + "–" + ref.last;
          const a = link(
            ref.path + ":" + range,
            goto(ref.path, ref.first) + "-" + ref.last,
            "citation",
          );
          citations.set(id, a.textContent);
          a.title = "Inspect the cited source";
          block.append(a);
        }
        answer.append(block);
      }
      answer.append(
        node("small", "Check the cited lines before relying on the answer."),
      );
      if (citations.size) offerTask(data, citations);
    } catch {
      status.textContent =
        "Couldn’t load this answer. Check the connection and retry.";
    } finally {
      lock(false);
      const bounds = status.getBoundingClientRect();
      if (
        bounds.height &&
        bounds.bottom + 60 > $("#inquiry").getBoundingClientRect().bottom
      )
        status.scrollIntoView({ block: "start" });
    }
  };

  function guide(r, i) {
    const { steps } = routes[r],
      here = steps[i];
    $("#stops").classList.toggle("compact", steps.length > 7);
    $("#stops").replaceChildren(
      ...steps.map((s, k) => {
        const a = link(null, step(r, k), "stop");
        if (i === k) a.setAttribute("aria-current", "step");
        a.title = s.name + " · " + s.path;
        a.append(
          node("b", String(k + 1).padStart(2, "0")),
          node("strong", s.name),
          node("small", s.path),
        );
        return a;
      }),
    );
    $("#which").textContent = here.name;
    $("#why").textContent = here.note;
    $("#prev").disabled = i === 0;
    $("#next").disabled = i + 1 === steps.length;
    $("#prev").onclick = () => (location.hash = step(r, i - 1));
    $("#next").onclick = () => (location.hash = step(r, i + 1));
    return here;
  }
  function open() {
    drawer(false);
    const hash = location.hash || step(0);
    const parts = hash.split("/");
    const r = Number(parts[2]) - 1,
      i = Number(parts[3]) - 1;
    const valid = hash.startsWith(prefix) && parts.length === 4;
    const isGuide = valid && parts[1] === "guide" && routes[r]?.steps[i];
    $("#guides").replaceChildren(
      ...routes.map((route, index) => {
        const a = link(route.name, step(index), "route");
        if (isGuide && index === r) a.setAttribute("aria-current", "true");
        return a;
      }),
    );
    $("#map").hidden = !isGuide;
    $("#notice").hidden = true;
    let end;
    if (isGuide) ({ path, line } = guide(r, i));
    else {
      path =
        valid && parts[1] === "file"
          ? files.find((f) => encodeURIComponent(f.path) === parts[2])?.path
          : "";
      const range = /^([1-9][0-9]*)(?:-([1-9][0-9]*))?$/.exec(parts[3]);
      line = Number(range?.[1]);
      end = Number(range?.[2] || line);
    }
    const text = paths.get(path);
    const lines = text?.split("\n") || [];
    if (lines.at(-1) === "") lines.pop();
    end ??= line;
    $("#focus-option").hidden = true;
    focus.checked = false;
    if (
      !Number.isInteger(line) ||
      line < 1 ||
      end < line ||
      end > lines.length ||
      end - line >= 20
    ) {
      $("#notice").hidden = false;
      $("#notice").textContent =
        "This link does not match the loaded snapshot. Choose a walkthrough or open a file.";
      $("#path").textContent = "Source unavailable";
      $("#line").removeAttribute("href");
      $("#line").textContent = $("#size").textContent = "";
      code.replaceChildren();
      markCurrent();
      return;
    }
    $("#focus-option").hidden = false;
    $("#focus-label").textContent = "Include " + path + ":" + line;
    $("#path").textContent = path;
    $("#line").href = goto(path, line);
    $("#line").textContent = "L" + line + (end > line ? "–" + end : "");
    if (end > line) $("#line").href = goto(path, line) + "-" + end;
    for (const a of answer.querySelectorAll("a")) {
      if (a.hash === location.hash) a.setAttribute("aria-current", "location");
      else a.removeAttribute("aria-current");
    }
    $("#line").title = "Direct link to this line";
    $("#size").textContent = lines.length + " lines";
    const q =
      log || isGuide || !$("#inquiry").hidden
        ? ""
        : query.value.trim().toLowerCase();
    const fragment = document.createDocumentFragment();
    const language = path.match(/\.(blood|py|c?js)$/)?.[1];
    for (const [index, value] of lines.entries()) {
      const row = node("span", null, index + 1 === line ? "target" : "");
      if (index + 1 > line && index + 1 <= end) row.className = "cited";
      row.dataset.line = index + 1;
      paint(row, value, language, q);
      const gutter = link(null, goto(path, index + 1), "gutter");
      gutter.dataset.line = index + 1;
      gutter.setAttribute("aria-label", "Link to line " + (index + 1));
      gutter.tabIndex = index + 1 === line ? 0 : -1;
      row.prepend(gutter);
      fragment.append(row);
      if (index + 1 < lines.length) fragment.append("\n");
    }
    code.replaceChildren(fragment);
    align();
    markCurrent();
  }
  function align() {
    const target = code.querySelector(".target");
    if (target && code.clientHeight)
      code.scrollTop = target.offsetTop - Math.min(86, code.clientHeight * 0.2);
  }
  window.addEventListener("resize", align);
  list();
  open();
  window.addEventListener("hashchange", open);
}
fetch("/api/source")
  .then((r) => {
    if (!r.ok) throw Error();
    return r.json();
  })
  .then(show)
  .catch(() => {
    $("#path").textContent = "Snapshot unavailable. Reopen the board to retry.";
  });
