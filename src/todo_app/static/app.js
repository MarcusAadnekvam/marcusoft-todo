import { change, onChange, start, state, sync } from "/store.js";

const $ = (id) => document.getElementById(id);
const itemDialog = $("item-dialog");
const listDialog = $("list-dialog");
const phone = matchMedia("(max-width: 799.98px)"); // same as in style.css

let currentId = null;
let dragging = false;
let swiping = false;
let toStart = true; // scroll to where the list starts the next time we draw
try { currentId = localStorage.getItem("list"); } catch { /* starts on the first list */ }

const lists = () => state.lists.filter((list) => !list.deleted);
const current = () => lists().find((list) => list.id === currentId) || lists()[0];
const itemsIn = (list) => state.items.filter((item) => item.list_id === list.id && !item.deleted);
const editItem = (id, fields) => ({ type: "item", id, fields });
const editList = (id, fields) => ({ type: "list", id, fields });

function select(id) {
  currentId = id;
  try { localStorage.setItem("list", id); } catch { /* not remembered */ }
  $("add-text").value = "";
  toStart = true;
  render();
}

// --- Drawing -------------------------------------------------------------

function element(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

// Same format as the date field: YYYY-MM-DD in local time.
const today = () => new Date().toLocaleDateString("sv");

function dueLabel(due) {
  const date = new Date(`${due}T12:00`);
  const days = Math.round((date - new Date(`${today()}T12:00`)) / 86400000);
  if (days === 0) return "Today";
  if (days === 1) return "Tomorrow";
  if (days === -1) return "Yesterday";
  const year = date.getFullYear() === new Date().getFullYear() ? undefined : "numeric";
  return date.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year });
}

function row(item) {
  const box = element("input", { type: "checkbox", checked: item.done });
  box.dataset.focus = `tick-${item.id}`;
  box.setAttribute("aria-label", item.text);
  box.addEventListener("change", () => change([editItem(item.id, { done: box.checked })]));

  const text = element("button", { type: "button", className: "text" },
    element("span", { textContent: item.text }));
  text.dataset.focus = `text-${item.id}`;
  text.setAttribute("aria-label", `Edit ${item.text}`);
  text.addEventListener("click", () => openItem(item));
  if (item.due) {
    const late = !item.done && item.due < today();
    text.append(element("span", {
      className: late ? "due late" : "due",
      textContent: late ? `Overdue: ${dueLabel(item.due)}` : dueLabel(item.due),
    }));
  }
  if (item.note) text.append(element("span", { className: "note", textContent: item.note }));

  const node = element("li", {}, text, element("label", { className: "tick" }, box));
  node.dataset.id = item.id;
  if (!item.done) {
    const handle = element("button", { type: "button", className: "handle" });
    handle.dataset.focus = `move-${item.id}`;
    handle.setAttribute("aria-label", `Move ${item.text}. Drag, or use the arrow keys`);
    handle.addEventListener("pointerdown", (event) => drag(event, node, handle));
    handle.addEventListener("keydown", (event) => {
      if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
      event.preventDefault();
      const other = event.key === "ArrowUp" ? node.previousElementSibling : node.nextElementSibling;
      if (!other) return;
      if (event.key === "ArrowUp") node.after(other);
      else node.before(other);
      savePosition(node);
    });
    node.prepend(handle);
  }
  return node;
}

function render() {
  if (dragging || swiping) return;
  const focused = document.activeElement?.dataset?.focus;
  const list = current();

  $("lists").replaceChildren(...lists().map((entry) => {
    const open = itemsIn(entry).filter((item) => !item.done).length;
    const button = element("button", { type: "button" },
      element("span", { textContent: entry.name }));
    if (open) button.append(element("span", { className: "count", textContent: open }));
    button.dataset.focus = `list-${entry.id}`;
    if (entry === list) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => select(entry.id));
    return button;
  }));
  const tab = $("lists").querySelector("[aria-current]");
  if (toStart && tab) {
    // Not scrollIntoView: with the phone keyboard open, it moves the whole page.
    const nav = document.querySelector("nav");
    const [box, around] = [tab.getBoundingClientRect(), nav.getBoundingClientRect()];
    nav.scrollLeft += box.left + box.width / 2 - around.left - around.width / 2;
  }

  const scroller = $("items");
  const scrolled = scroller.scrollTop;
  const items = list ? itemsIn(list) : [];
  const open = items.filter((item) => !item.done);
  const done = items.filter((item) => item.done);
  $("title").textContent = list ? list.name : "Todo";
  $("add").hidden = $("edit-list").hidden = !list;
  $("new-list").hidden = !state.loaded;
  $("open").replaceChildren(...open.map(row));
  $("done").replaceChildren(...done.map(row));
  $("done-section").hidden = !done.length;
  $("done-title").textContent = `${list?.kind === "shopping" ? "In the basket" : "Done"} (${done.length})`;

  $("empty").hidden = open.length > 0;
  if (!state.loaded) {
    $("empty").textContent = state.status === "syncing"
      ? "Fetching your lists…"
      : state.status === "login" ? "Log in to fetch your lists."
      : "Connect to the server once to fetch your lists. After that, the app works offline.";
  } else if (!list) {
    $("empty").textContent = "You have no lists. Create one to get started.";
  } else {
    $("empty").textContent = done.length ? "Everything is ticked off." : "Nothing here yet.";
  }

  // On a phone this counts from the bottom, where the list starts. What is below
  // a ticked item stays still. On a wide screen this does nothing.
  scroller.scrollTop = toStart ? 0 : scrolled;
  if (list) toStart = false;

  const unsent = state.unsent ? `, ${state.unsent} unsent` : "";
  $("status").textContent = {
    syncing: "",
    ok: "",
    offline: `Offline${unsent}`,
    login: `Logged out${unsent}. `,
    denied: `No access${unsent}`,
    error: `Sync failed${unsent}`,
  }[state.status];
  if (state.status === "login") {
    const link = document.createElement("a");
    link.href = "/login";
    link.textContent = "Log in to sync";
    $("status").append(link);
  }

  renderSuggestions();
  if (focused && !document.activeElement?.dataset?.focus) {
    document.querySelector(`[data-focus="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }
}

// --- Adding --------------------------------------------------------------

function add(text) {
  const list = current();
  text = text.trim();
  if (!list || !text) return;
  const last = itemsIn(list).at(-1); // also ticked ones, so unticking keeps the order
  $("add-text").value = "";
  toStart = true;
  change([editItem(crypto.randomUUID(), { list_id: list.id, text, pos: last ? last.pos + 1 : 0 })]);
}

// Things bought before that match what is being typed, most frequent first.
function renderSuggestions() {
  const typed = $("add-text").value.trim().toLowerCase();
  const list = current();
  const found = new Map();
  if (typed && list?.kind === "shopping") {
    const open = new Set();
    for (const item of state.items) {
      if (item.list_id !== list.id) continue;
      const key = item.text.toLowerCase();
      if (!item.done && !item.deleted) open.add(key);
      if (!item.done || !key.includes(typed)) continue;
      found.set(key, { text: item.text, count: (found.get(key)?.count || 0) + 1 });
    }
    open.forEach((key) => found.delete(key));
  }
  const starts = (key) => (key.startsWith(typed) ? 0 : 1);
  const best = [...found].sort(([a, x], [b, y]) =>
    starts(a) - starts(b) || y.count - x.count || a.localeCompare(b)).slice(0, 5);
  $("suggestions").replaceChildren(...best.map(([, { text }]) => {
    const button = element("button", { type: "button", textContent: text });
    // Keeps focus in the field, so the phone keyboard stays open.
    button.addEventListener("pointerdown", (event) => event.preventDefault());
    button.addEventListener("click", () => add(text));
    return button;
  }));
}

$("add").addEventListener("submit", (event) => {
  event.preventDefault();
  add($("add-text").value);
  $("add-text").focus();
});
$("add-text").addEventListener("input", renderSuggestions);

// --- Moving --------------------------------------------------------------

function savePosition(node) {
  const position = (sibling) => state.items.find((item) => item.id === sibling?.dataset.id)?.pos;
  const above = position(node.previousElementSibling);
  const below = position(node.nextElementSibling);
  let pos;
  if (above === undefined && below === undefined) return;
  if (above === undefined) pos = below - 1;
  else if (below === undefined) pos = above + 1;
  else pos = (above + below) / 2;
  if ((above === undefined || above < pos) && (below === undefined || pos < below)) {
    change([editItem(node.dataset.id, { pos })]);
  } else {
    // No room left between the two neighbours: number the whole list again.
    change([...node.parentNode.children].map((child, index) =>
      editItem(child.dataset.id, { pos: index })));
  }
}

function drag(event, node, handle) {
  if (event.button !== 0 || dragging) return;
  event.preventDefault();
  handle.focus({ preventScroll: true });
  dragging = true;
  handle.setPointerCapture(event.pointerId);
  node.classList.add("dragging");
  let moved = false;

  // The neighbours move, never the dragged row: taking that out of the page
  // would end the drag.
  const move = ({ clientY }) => {
    for (let other; (other = node.previousElementSibling);) {
      const box = other.getBoundingClientRect();
      if (clientY >= box.top + box.height / 2) break;
      node.after(other);
      moved = true;
    }
    for (let other; (other = node.nextElementSibling);) {
      const box = other.getBoundingClientRect();
      if (clientY <= box.top + box.height / 2) break;
      node.before(other);
      moved = true;
    }
    // The list scrolls on a phone, the whole page on a wide screen.
    const box = $("items").getBoundingClientRect();
    const step = clientY < Math.max(0, box.top) + 60 ? -12
      : clientY > Math.min(innerHeight, box.bottom) - 60 ? 12 : 0;
    $("items").scrollBy(0, step);
    scrollBy(0, step);
  };
  const stop = ({ type }) => {
    handle.removeEventListener("pointermove", move);
    handle.removeEventListener("pointerup", stop);
    handle.removeEventListener("pointercancel", stop);
    node.classList.remove("dragging");
    dragging = false;
    if (moved && type === "pointerup") savePosition(node);
    else render();
  };
  handle.addEventListener("pointermove", move);
  handle.addEventListener("pointerup", stop);
  handle.addEventListener("pointercancel", stop);
}

// --- Swiping between lists -----------------------------------------------

// Only on a phone. The style sheet leaves sideways movement there to us, and the
// browser cancels the pointer when it scrolls up or down instead.
const page = document.querySelector("main");
page.addEventListener("pointerdown", (event) => {
  if (!phone.matches || event.pointerType !== "touch" || !event.isPrimary) return;
  if (event.target.closest(".handle, #add")) return;
  const { pointerId, clientX: startX, clientY: startY, timeStamp: startTime } = event;
  const all = lists();
  const index = all.indexOf(current());
  const content = $("items");
  let dx = 0;
  const next = () => all[index - Math.sign(dx)];

  const move = (moved) => {
    if (moved.pointerId !== pointerId) return;
    dx = moved.clientX - startX;
    if (!swiping) {
      const dy = moved.clientY - startY;
      if (Math.hypot(dx, dy) < 10) return;
      if (Math.abs(dx) < Math.abs(dy) * 1.5) return stop(moved);
      swiping = true;
      page.setPointerCapture(pointerId);
    }
    // Moves less when there is no list on that side.
    content.style.transform = `translateX(${next() ? dx : dx / 4}px)`;
  };
  const stop = (ended) => {
    if (ended.pointerId !== pointerId) return;
    page.removeEventListener("pointermove", move);
    page.removeEventListener("pointerup", stop);
    page.removeEventListener("pointercancel", stop);
    if (!swiping) return;
    swiping = false;
    const from = content.style.transform;
    content.style.transform = "";
    const far = Math.abs(dx) > page.clientWidth / 4;
    const quick = Math.abs(dx) > 30 && Math.abs(dx) / (ended.timeStamp - startTime) > 0.4;
    const target = ended.type === "pointerup" && (far || quick) ? next() : undefined;
    if (target) select(target.id);
    else render(); // shows what changed while swiping
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    content.animate(target
      ? [{ transform: `translateX(${-Math.sign(dx) * 120}px)`, opacity: 0 }, { transform: "none", opacity: 1 }]
      : [{ transform: from }, { transform: "none" }], { duration: 180, easing: "ease-out" });
  };
  page.addEventListener("pointermove", move);
  page.addEventListener("pointerup", stop);
  page.addEventListener("pointercancel", stop);
});

// --- Deleting with undo --------------------------------------------------

let toastTimer;
function toast(message, undo) {
  const [text, button] = $("toast").children;
  text.textContent = message;
  button.hidden = !undo;
  button.onclick = () => {
    $("toast").hidden = true;
    undo();
  };
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 7000);
}

function removeItems(items, message) {
  change(items.map((item) => editItem(item.id, { deleted: true })));
  toast(message, () => change(items.map((item) => editItem(item.id, { deleted: false }))));
}

$("clear").addEventListener("click", () => {
  const done = itemsIn(current()).filter((item) => item.done);
  removeItems(done, `Cleared ${done.length} ${done.length === 1 ? "item" : "items"}`);
});

// --- Dialogs -------------------------------------------------------------

const contents = (dialog) => JSON.stringify([...new FormData(dialog.querySelector("form"))]);
let unedited;

for (const dialog of [itemDialog, listDialog]) {
  dialog.querySelector("[data-close]").addEventListener("click", () => dialog.close(""));
  dialog.addEventListener("click", (event) => {
    // Outside the window. On a phone, a tap there is also how you hide the
    // keyboard, so it must not throw away what was just written.
    if (event.target === dialog && contents(dialog) === unedited) dialog.close("");
  });
}

function open(dialog, { save, remove }) {
  const form = dialog.querySelector("form");
  dialog.returnValue = "";
  form.onsubmit = (event) => {
    const field = form.elements.text || form.elements.name;
    if (field.value.trim()) return save(form.elements);
    event.preventDefault();
    field.value = "";
    field.reportValidity();
  };
  dialog.querySelector("[data-delete]").onclick = () => {
    dialog.close("");
    remove();
  };
  unedited = contents(dialog);
  dialog.showModal();
}

function openItem(item) {
  const fields = itemDialog.querySelector("form").elements;
  fields.text.value = item.text;
  fields.due.value = item.due || "";
  fields.note.value = item.note || "";
  $("due-field").hidden = current().kind !== "todo";
  open(itemDialog, {
    save: ({ text, due, note }) => {
      // Only what was edited, so a change from another device is not undone.
      const changed = {};
      if (text.value.trim() !== item.text) changed.text = text.value.trim();
      if ((due.value || null) !== item.due) changed.due = due.value || null;
      // Items saved on the device before there were notes have no note at all.
      if (note.value.trim() !== (item.note || "")) changed.note = note.value.trim() || null;
      if (Object.keys(changed).length) change([editItem(item.id, changed)]);
    },
    remove: () => removeItems([item], `Deleted “${item.text}”`),
  });
}

function openList(list) {
  $("list-heading").textContent = list ? "Edit list" : "New list";
  listDialog.querySelector("[data-delete]").hidden = !list;
  const fields = listDialog.querySelector("form").elements;
  fields.name.value = list?.name || "";
  fields.kind.value = list?.kind || "todo";
  open(listDialog, {
    save: ({ name, kind }) => {
      if (list) {
        const changed = {};
        if (name.value.trim() !== list.name) changed.name = name.value.trim();
        if (kind.value !== list.kind) changed.kind = kind.value;
        if (Object.keys(changed).length) change([editList(list.id, changed)]);
        return;
      }
      const id = crypto.randomUUID();
      const pos = Math.max(0, ...lists().map((entry) => entry.pos)) + 1;
      change([editList(id, { name: name.value.trim(), kind: kind.value, pos })])
        .then(() => select(id));
    },
    remove: () => {
      change([editList(list.id, { deleted: true })]);
      toast(`Deleted “${list.name}”`, () => change([editList(list.id, { deleted: false })])
        .then(() => select(list.id)));
    },
  });
}

$("new-list").addEventListener("click", () => openList(null));
$("edit-list").addEventListener("click", () => openList(current()));

// --- Starting and syncing ------------------------------------------------

addEventListener("refused", ({ detail }) =>
  toast(`The server refused ${detail.length === 1 ? "a change" : `${detail.length} changes`}: ${detail[0].reason}`));
addEventListener("online", sync);
addEventListener("focus", sync);
setInterval(() => { if (!document.hidden) sync(); }, 20000);

onChange(render);
try {
  await start();
  sync();
  navigator.storage?.persist?.();
} catch (problem) {
  console.error(problem);
  $("empty").hidden = false;
  $("empty").textContent = "This browser won't let the app store data. Private windows often block it.";
}

if ("serviceWorker" in navigator) {
  const hadWorker = Boolean(navigator.serviceWorker.controller);
  let updated = false;
  const registration = navigator.serviceWorker.register("/sw.js").catch(() => null);
  navigator.serviceWorker.addEventListener("controllerchange", () => { updated = hadWorker; });
  document.addEventListener("visibilitychange", async () => {
    if (document.hidden) return;
    // Take a new version when returning to the app, never in the middle of something.
    const busy = $("add-text").value || itemDialog.open || listDialog.open;
    if (updated && !busy) location.reload();
    else {
      sync();
      (await registration)?.update().catch(() => {});
    }
  });
}
