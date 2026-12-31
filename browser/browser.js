// Browser plumbing shared by the Blood pages. UTF-8 event headers and raw
// response bytes go in, a batch of DOM and I/O commands comes out.
export async function mount(url, { surface, timeout } = {}) {
  const { instance } = await WebAssembly.instantiateStreaming(fetch(url));
  const wasm = instance.exports;
  wasm.__wasm_call_ctors?.();
  const handle = wasm.open_page();
  const encoder = new TextEncoder();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  function buffer(length, use) {
    const n = Math.max(length, 1);
    const ptr = wasm.blood_alloc(n, 16) >>> 0;
    if (!ptr) throw Error("WebAssembly buffer unavailable");
    try {
      return use(ptr);
    } finally {
      wasm.blood_free(ptr, n);
    }
  }
  function run(event, data) {
    const header = encoder.encode(JSON.stringify(event));
    const length = buffer(header.length + data.length, (ptr) => {
      // Allocating or invoking Wasm can grow memory. Never retain old views.
      const view = new Uint8Array(
        wasm.memory.buffer,
        ptr,
        header.length + data.length,
      );
      view.set(header);
      view.set(data, header.length);
      return (
        wasm.step_page(
          handle,
          ptr,
          header.length,
          ptr + header.length,
          data.length,
        ) >>> 0
      );
    });
    if (!length) throw Error("WebAssembly event rejected");
    return buffer(length, (ptr) => {
      if (wasm.read_page(handle, ptr, length) !== length)
        throw Error("WebAssembly read failed");
      return JSON.parse(
        decoder.decode(new Uint8Array(wasm.memory.buffer, ptr, length)),
      );
    });
  }

  async function request(id, path, body) {
    let status = 0,
      bytes;
    try {
      const destination = new URL(path, location.href);
      if (destination.origin !== location.origin)
        throw Error("Invalid destination");
      const response = await fetch(destination, {
        mode: "same-origin",
        redirect: "error",
        cache: "no-store",
        signal: timeout ? AbortSignal.timeout(timeout) : undefined,
        ...(body && {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Relay": "1" },
          body,
        }),
      });
      bytes = new Uint8Array(await response.arrayBuffer());
      status = response.status;
    } catch {
      // The model owns error messages, retry handling and pending forms.
    }
    dispatch({ op: "response", id, status }, bytes);
  }
  // Snapshots hold geometry and open folds, never text or user input.
  const positions = new Map(),
    computed = new WeakMap(),
    timers = new Map();
  const clock = new Intl.DateTimeFormat([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  function remember(el, key, margin) {
    const { top, bottom } = el.getBoundingClientRect();
    const row =
      el.scrollTop &&
      [...el.querySelectorAll("[data-anchor]")].find((r) => {
        const bounds = r.getBoundingClientRect();
        return bounds.bottom > top && bounds.top < bottom;
      });
    const folds = new Map();
    for (const d of el.querySelectorAll("details[data-seq]")) {
      const pre = d.open && d.querySelector("pre");
      folds.set(d.dataset.seq, {
        open: d.open,
        x: pre?.scrollLeft,
        y: pre?.scrollTop,
      });
    }
    positions.set(key, {
      bottom:
        margin && el.scrollHeight - el.scrollTop - el.clientHeight <= +margin,
      folds,
      top: el.scrollTop,
      anchor: row?.dataset?.anchor,
      offset: row && row.getBoundingClientRect().top - top,
    });
  }
  function restore(el, key) {
    const state = positions.get(key);
    positions.delete(key);
    if (!state) return;
    for (const d of el.querySelectorAll("details[data-seq]")) {
      const saved = state.folds.get(d.dataset.seq);
      if (!saved) continue;
      d.open = saved.open;
      const pre = d.open && d.querySelector("pre");
      if (pre) pre.scrollTo(saved.x || 0, saved.y || 0);
    }
    const row =
      state.anchor &&
      el.querySelector('[data-anchor="' + CSS.escape(state.anchor) + '"]');
    if (state.bottom) {
      el.scrollTop = el.scrollHeight;
      return;
    }
    el.scrollTop = row
      ? el.scrollTop +
        row.getBoundingClientRect().top -
        el.getBoundingClientRect().top -
        state.offset
      : state.top;
  }
  function replace(node, html, keep) {
    const active = node.contains(document.activeElement)
      ? document.activeElement
      : null;
    const id = active?.id;
    const fold = active?.closest("details[data-seq]")?.dataset.seq;
    const start = active?.selectionStart,
      end = active?.selectionEnd,
      direction = active?.selectionDirection;
    node.innerHTML = html;
    for (const el of node.querySelectorAll("time[data-time]")) {
      const timestamp = Number(el.dataset.time) * 1000;
      if (Number.isFinite(+new Date(timestamp)))
        el.textContent = clock.format(timestamp);
    }
    if (!keep) return;
    const target = id
      ? node.querySelector("#" + CSS.escape(id))
      : fold &&
        node.querySelector(
          'details[data-seq="' + CSS.escape(fold) + '"] summary',
        );
    if (!target) return;
    target.focus({ preventScroll: true });
    if (start != null) target.setSelectionRange(start, end, direction);
  }
  function timer(key, ms, repeat) {
    clearTimeout(timers.get(key));
    timers.delete(key);
    if (+ms > 0)
      timers.set(
        key,
        (repeat ? setInterval : setTimeout)(
          () => dispatch({ op: "timer", id: key }),
          +ms,
        ),
      );
  }
  function unsaved(e) {
    e.preventDefault();
    e.returnValue = true;
  }
  function dispatch(event, bytes = new Uint8Array(), source) {
    event.hash = location.hash;
    event.width = innerWidth;
    event.hidden = document.hidden;
    event.selecting = !getSelection()?.isCollapsed;
    event.modal = !!document.querySelector("dialog[open]");
    if (event.op === "response" && event.modal) {
      const pane = document.querySelector("dialog[open] [data-follow-margin]");
      if (pane)
        event.scrolledBack =
          pane.scrollHeight - pane.scrollTop - pane.clientHeight >
          +pane.dataset.followMargin;
    }
    for (const { op, at, key, value } of run(event, bytes)) {
      if (op === "fetch") request(key, at, value);
      else if (op === "surface" && surface) surface(value, dispatch);
      else if (op === "prevent") source?.preventDefault();
      else if (op === "dirty") {
        if (value === "true") window.addEventListener("beforeunload", unsaved);
        else window.removeEventListener("beforeunload", unsaved);
      } else if (op === "timer" || op === "interval")
        timer(key, value, op === "interval");
      else if (op === "bookmark")
        history.replaceState(null, "", location.pathname + value);
      else if (op === "forget") key ? positions.delete(key) : positions.clear();
      else if (op === "store") {
        try {
          localStorage.setItem(key, value);
        } catch {}
      } else if (op === "navigate") {
        const url = new URL(value, location.href);
        if (url.origin === location.origin) location.assign(url);
      } else
        for (const node of document.querySelectorAll(at)) {
          switch (op) {
            case "text":
              node.textContent = value;
              break;
            case "clock":
              node.textContent = value + clock.format(new Date());
              break;
            case "html":
            case "patch":
              replace(node, value, op === "patch");
              break;
            case "memo":
              if (computed.get(node) !== value) {
                computed.set(node, value);
                replace(node, value, true);
              }
              break;
            case "remember":
              remember(node, key, value);
              break;
            case "restore":
              restore(node, key);
              break;
            case "jump":
              node.scrollIntoView({ block: value || "start" });
              break;
            case "detach":
              node.remove();
              break;
            case "before":
              node.insertAdjacentHTML("afterbegin", value);
              break;
            case "append":
              node.insertAdjacentHTML("beforeend", value);
              break;
            case "value":
              node.value = value;
              break;
            case "attr":
              node.setAttribute(key, value);
              break;
            case "remove":
              node.removeAttribute(key);
              break;
            case "flag":
              node.toggleAttribute(key, value === "true");
              break;
            case "class":
              node.classList.toggle(key, value === "true");
              break;
            case "checked":
              node.checked = value === "true";
              break;
            case "focus":
              node.focus();
              break;
            case "open":
              node.showModal();
              break;
            case "close":
              node.close();
              break;
            case "scroll":
              node.scrollTop = Number(value);
              break;
            case "select": {
              const full = node.value;
              node.value = full.slice(0, Number(value));
              const top = node.scrollHeight;
              node.value = full;
              node.setSelectionRange(Number(value), Number(key));
              node.scrollTop =
                top > node.clientHeight ? top - node.clientHeight / 3 : 0;
              break;
            }
            case "align": {
              const target = node.querySelector(value);
              if (target && node.clientHeight)
                node.scrollTop =
                  target.offsetTop - Math.min(86, node.clientHeight * 0.2);
              break;
            }
            case "reveal": {
              const bounds = node.getBoundingClientRect();
              if (
                bounds.height &&
                bounds.bottom + Number(key) >
                  node.closest(value).getBoundingClientRect().bottom
              )
                node.scrollIntoView({ block: "start" });
              break;
            }
            case "current":
              if (node.hash === value) node.setAttribute("aria-current", key);
              else node.removeAttribute("aria-current");
              break;
            default:
              throw Error("Unknown browser command");
          }
        }
    }
  }

  for (const op of [
    "input",
    "change",
    "click",
    "keydown",
    "submit",
    "cancel",
    "toggle",
    "close",
  ]) {
    document.addEventListener(
      op,
      (event) => {
        const { target } = event;
        if (
          op === "keydown" &&
          (event.metaKey || event.ctrlKey || event.altKey || event.isComposing)
        )
          return;
        if (
          op === "toggle" &&
          !target.matches("details[data-action],details[id]")
        )
          return;
        const node =
          op === "click"
            ? target.closest("a,button,[data-action]:not(details)")
            : target;
        if (!node) return;
        if (op === "submit") event.preventDefault();
        dispatch(
          {
            op,
            id: node.id,
            name: node.name,
            value: typeof node.value === "string" ? node.value : "",
            checked: op === "toggle" ? node.open : node.checked,
            cls: node.getAttribute("class") || "",
            typing: node.matches("input,textarea,select"),
            repeat: event.repeat,
            meta: { ...node.closest("[data-owner]")?.dataset, ...node.dataset },
            form: node.form?.id,
            fields:
              op === "submit"
                ? Object.fromEntries(new FormData(node))
                : undefined,
            link: node.hash,
            key: event.submitter?.id || event.key,
            random:
              op === "submit" && node.hasAttribute("data-random")
                ? Array.from(crypto.getRandomValues(new Uint8Array(16)))
                : undefined,
          },
          undefined,
          event,
        );
      },
      ["cancel", "toggle", "close"].includes(op),
    );
  }
  for (const op of ["resize", "hashchange"])
    window.addEventListener(op, () => dispatch({ op }));
  document.addEventListener("visibilitychange", () =>
    dispatch({ op: "visibility" }),
  );
  dispatch({ op: "init", meta: document.documentElement.dataset });
}
