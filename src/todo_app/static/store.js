// Local copy of the lists, plus a queue of changes the server has not seen.
// Every change is saved on the device first, so the app works the same offline.

export const state = {
  lists: [],
  items: [],
  unsent: 0,
  loaded: false, // has ever synced on this device
  status: "syncing", // syncing | ok | offline | login | denied | error
};

const BATCH = 50; // with the longest notes, this must fit in MAX_BODY on the server
const STORES = ["lists", "items", "queue", "meta"];
const listeners = new Set();
const channel = new BroadcastChannel("todo");
let db;

export const onChange = (fn) => listeners.add(fn);
const notify = () => listeners.forEach((fn) => fn());

const result = (request) => new Promise((resolve, reject) => {
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});

const finished = (tx) => new Promise((resolve, reject) => {
  tx.oncomplete = () => resolve();
  tx.onabort = tx.onerror = () => reject(tx.error);
});

export async function start() {
  const request = indexedDB.open("todo", 1);
  request.onupgradeneeded = () => {
    request.result.createObjectStore("lists", { keyPath: "id" });
    request.result.createObjectStore("items", { keyPath: "id" });
    request.result.createObjectStore("queue", { autoIncrement: true });
    request.result.createObjectStore("meta");
  };
  db = await result(request);
  // Another window changed something.
  channel.onmessage = reload;
  await reload();
}

async function reload() {
  const tx = db.transaction(STORES);
  const [lists, items, unsent, epoch] = await Promise.all([
    result(tx.objectStore("lists").getAll()),
    result(tx.objectStore("items").getAll()),
    result(tx.objectStore("queue").count()),
    result(tx.objectStore("meta").get("epoch")),
  ]);
  const order = (a, b) => a.pos - b.pos || (a.id < b.id ? -1 : 1);
  Object.assign(state, {
    lists: lists.sort(order), items: items.sort(order), unsent, loaded: Boolean(epoch),
  });
  notify();
}

async function patch(tx, op) {
  const table = tx.objectStore(op.type === "list" ? "lists" : "items");
  const blank = op.type === "list"
    ? { id: op.id, deleted: false }
    : { id: op.id, deleted: false, done: false, due: null, note: null };
  table.put({ ...((await result(table.get(op.id))) || blank), ...op.fields });
}

/** changes: [{ type: "list" | "item", id, fields }] */
export async function change(changes) {
  if (!changes.length) return;
  const tx = db.transaction(STORES, "readwrite");
  const done = finished(tx);
  for (const { type, id, fields } of changes) {
    const op = { op_id: crypto.randomUUID(), type, id, fields };
    tx.objectStore("queue").add(op);
    await patch(tx, op);
  }
  await done;
  await reload();
  channel.postMessage("changed");
  sync();
}

let running = false;
let again = false;

export async function sync() {
  if (running) {
    again = true;
    return;
  }
  running = true;
  try {
    do {
      again = false;
      // One window at a time, so two windows never send the same queue at once.
      await navigator.locks.request("todo-sync", exchange);
    } while (again);
    state.status = "ok";
  } catch (problem) {
    state.status = problem.status || "error";
    if (!problem.status) console.error(problem);
  } finally {
    running = false;
  }
  notify();
}

const failure = (status) => Object.assign(new Error(status), { status });

async function post(body) {
  let response;
  try {
    response = await fetch("/api/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Todo-App": "1",
        // Makes Cloudflare answer 401 when the login has expired, not redirect.
        "X-Requested-With": "XMLHttpRequest" },
      redirect: "manual",
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(15000),
    });
    // The proxy in front answers 502 itself when the app is not running.
    if (response.status >= 502 && response.status <= 504) throw failure("offline");
    if (response.ok) return await response.json();
  } catch {
    throw failure("offline");
  }
  if (response.status === 401 || response.type === "opaqueredirect") throw failure("login");
  throw failure(response.status === 403 ? "denied" : "error");
}

async function exchange() {
  let more = true;
  while (more) {
    const read = db.transaction(["queue", "meta"]);
    const [keys, ops, epoch, rev] = await Promise.all([
      result(read.objectStore("queue").getAllKeys(null, BATCH)),
      result(read.objectStore("queue").getAll(null, BATCH)),
      result(read.objectStore("meta").get("epoch")),
      result(read.objectStore("meta").get("rev")),
    ]);
    const answer = await post({ epoch: epoch ?? null, since: rev ?? 0, ops });
    const refused = answer.rejected.length > 0;

    const tx = db.transaction(STORES, "readwrite");
    const done = finished(tx);
    const [lists, items, queue, meta] = STORES.map((name) => tx.objectStore(name));
    keys.forEach((key) => queue.delete(key));
    if (answer.reset) {
      lists.clear();
      items.clear();
    }
    answer.lists.forEach((row) => lists.put(row));
    answer.items.forEach((row) => items.put(row));
    // After a refused change our copy is wrong, so ask for everything again.
    meta.put(refused ? "start-over" : answer.epoch, "epoch");
    meta.put(answer.rev, "rev");
    // Changes made while waiting for the answer go back on top.
    const waiting = await result(queue.getAll());
    for (const op of waiting) await patch(tx, op);
    await done;

    if (refused) {
      console.error("Refused changes", answer.rejected);
      dispatchEvent(new CustomEvent("refused", { detail: answer.rejected }));
    }
    if (ops.length || answer.reset || answer.lists.length || answer.items.length) {
      await reload();
      channel.postMessage("changed");
    }
    more = waiting.length > 0 || refused;
  }
}
