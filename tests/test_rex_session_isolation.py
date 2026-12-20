"""Chat session-isolation behaviour (fictional data, real app.js in Node).

Merged #80 (conversation restore) and #81 (pending/draft) must not let
one account's late async response paint into another account's page:
stale restore/send results are rejected, pending/composer reset on
sign-out/account switch, clearing saved history removes only restored
rows, and a post-send refresh failure never restores sent text as draft.
Post-send refresh and history-clear confirmations re-check the session
after every await, and same-session restore responses must respect the
latest history clear and the newest restore request.
"""
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "rex" / "static"


def test_session_isolation_behaviour():
    node = shutil.which("node")
    if not node:
        return  # behaviour execution needs Node; static contracts still apply
    script = r"""
const fs = require("fs"), vm = require("vm");
const app = fs.readFileSync(process.argv[1], "utf8");

class El {
  constructor(tag) {
    this.tag = tag; this.children = []; this.parent = null;
    this.dataset = {}; this.style = {}; this.attrs = {};
    this.listeners = {}; this._qs = {}; this.className = "";
    this.textContent = ""; this.value = ""; this.disabled = false;
    this.hidden = false; this.checked = false;
    this.scrollHeight = 10; this.scrollTop = 0;
    this.classList = { toggle: () => {}, add: () => {}, remove: () => {} };
  }
  append(...nodes) { for (const n of nodes) { n.parent = this; this.children.push(n); } }
  replaceChildren(...nodes) {
    for (const c of this.children) c.parent = null;
    this.children = []; this.append(...nodes);
  }
  remove() {
    if (this.parent) {
      this.parent.children = this.parent.children.filter((c) => c !== this);
      this.parent = null;
    }
  }
  addEventListener(type, fn) { (this.listeners[type] ??= []).push(fn); }
  setAttribute(k, v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  querySelector(sel) { return this._qs[sel] ??= new El("button"); }
  querySelectorAll() {
    return this.children.filter((c) => c.dataset && c.dataset.restored === "true");
  }
  requestSubmit() {}
  reset() {}
}

let routes = {};
const resp = (data, ok = true) =>
  Promise.resolve({ ok, status: ok ? 200 : 500, json: async () => data });
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
};
const flush = async () => { for (let i = 0; i < 5; i++) await new Promise(setImmediate); };
function assert(cond, label) { if (!cond) throw new Error("FAIL " + label); console.log("PASS " + label); }

async function load() {
  routes = { "/api/me": () => Promise.reject(new Error("signed out")) };
  const els = {};
  const document = {
    querySelector: (sel) => els[sel] ??= new El("div"),
    querySelectorAll: (sel) => document.querySelector("#chat-log").querySelectorAll(sel),
    createElement: (tag) => new El(tag),
  };
  const fetchImpl = (path, opts = {}) => {
    const key = (opts.method || "GET") + " " + path;
    const route = routes[key] || routes[path];
    if (!route) return Promise.reject(new Error("no route " + key));
    return typeof route === "function" ? route(opts) : route;
  };
  const sandbox = {
    document, navigator: {}, console, setTimeout, clearTimeout, Intl, URL,
    window: { confirm: () => true, prompt: () => null },
    fetch: fetchImpl,
    FormData: class { entries() { return []; } },
  };
  vm.createContext(sandbox);
  vm.runInContext(app, sandbox);
  await flush();
  const form = document.querySelector("#chat-form");
  return {
    ctx: sandbox, els, form, el: (sel) => document.querySelector(sel),
    log: document.querySelector("#chat-log"),
    input: document.querySelector("#chat-input"),
    button: form.querySelector("button[type=submit]"),
    texts: () => document.querySelector("#chat-log").children.map((c) => c.textContent),
    submit: () => form.listeners.submit[0]({ preventDefault() {}, currentTarget: form }),
  };
}
function refreshRoutes() {
  routes["GET /api/memories"] = () => resp({ items: [] });
  routes["GET /api/conversation"] = () =>
    resp({ enabled: false, items: [], max_turns: 20 });
  routes["GET /api/goals"] = () => resp({ items: [] });
  routes["GET /api/tasks"] = () => resp({ items: [] });
  routes["GET /api/audit"] = () => resp({ items: [], verified: true });
}
const signIn = (h, name) => h.ctx.showDashboard({ csrf: "x", user: { name } });

(async () => {
  // 1. Stale conversation restore paints nothing after sign-out;
  //    the next account's own restore still renders, tagged restored.
  let h = await load();
  signIn(h, "A");
  const restore = deferred();
  routes["GET /api/conversation"] = () => restore.promise;
  const restorePromise = h.ctx.loadConversation();
  h.ctx.showAuth();
  restore.resolve({ ok: true, json: async () => ({
    enabled: true, max_turns: 20,
    items: [{ role: "user", content: "A fictional secret" }],
  }) });
  await restorePromise;
  assert(h.log.children.length === 0, "stale restore rejected");
  assert(h.el("#conversation-status").textContent === "", "stale restore status untouched");
  signIn(h, "B");
  routes["GET /api/conversation"] = () => resp({
    enabled: true, max_turns: 20,
    items: [{ role: "assistant", content: "B fictional saved" }],
  });
  await h.ctx.loadConversation();
  assert(h.texts().join() === "B fictional saved", "next account restore renders");
  assert(h.log.children[0].dataset.restored === "true", "restored row tagged");

  // 2. Clearing saved history removes only restored rows.
  h = await load();
  signIn(h, "A");
  routes["GET /api/conversation"] = () => resp({
    enabled: true, max_turns: 20,
    items: [
      { role: "user", content: "saved one" },
      { role: "assistant", content: "saved two" },
    ],
  });
  await h.ctx.loadConversation();
  h.ctx.appendMessage("unsaved current", "user");
  h.ctx.appendMessage("unsaved reply", "assistant");
  routes["DELETE /api/conversation"] = () => resp({});
  routes["GET /api/conversation"] = () =>
    resp({ enabled: true, items: [], max_turns: 20 });
  await h.el("#clear-conversation").listeners.click[0]({});
  assert(h.texts().join("|") === "unsaved current|unsaved reply",
    "clear keeps unsaved messages");

  // 3. Send success + refresh failure: reply stays, sent text is
  //    never restored as draft, no send-error bubble.
  h = await load();
  signIn(h, "A");
  refreshRoutes();
  routes["GET /api/memories"] = () => resp({ detail: "refresh boom" }, false);
  routes["POST /api/chat"] = () => resp({ text: "reply fictional" });
  h.input.value = "hello fictional";
  await h.submit();
  assert(h.texts().join("|") === "hello fictional|reply fictional",
    "refresh failure keeps delivered reply");
  assert(h.input.value === "", "sent text not restored as draft");
  assert(h.button.disabled === false && !h.form.attrs["aria-busy"],
    "pending reset after refresh failure");

  // 4. Stale send success after account switch paints nothing and
  //    keeps the new account's draft; pending/composer were reset.
  h = await load();
  signIn(h, "A");
  const send = deferred();
  routes["POST /api/chat"] = () => send.promise;
  h.input.value = "A text";
  const sendPromise = h.submit();
  assert(h.button.disabled === true && h.form.attrs["aria-busy"] === "true",
    "pending state while sending");
  h.ctx.showAuth();
  assert(h.log.children.length === 0 && h.input.value === "" &&
    h.button.disabled === false && !h.form.attrs["aria-busy"],
    "sign-out resets pending and composer");
  signIn(h, "B");
  h.input.value = "B draft";
  send.resolve({ ok: true, json: async () => ({ text: "A reply" }) });
  await sendPromise;
  assert(h.log.children.length === 0, "stale send success rejected");
  assert(h.input.value === "B draft", "new account draft untouched");

  // 5. Stale send failure restores no draft and paints no error.
  h = await load();
  signIn(h, "A");
  const fail = deferred();
  routes["POST /api/chat"] = () => fail.promise;
  h.input.value = "A text";
  const failPromise = h.submit();
  h.ctx.showAuth();
  signIn(h, "B");
  h.input.value = "B draft";
  fail.resolve({ ok: false, status: 500, json: async () => ({ detail: "A fail" }) });
  await failPromise;
  assert(h.log.children.length === 0, "stale send failure rejected");
  assert(h.input.value === "B draft", "stale failure restores no draft");

  // 6. A stale finally must not unlock the new account's in-flight send.
  h = await load();
  signIn(h, "A");
  const first = deferred(), second = deferred();
  routes["POST /api/chat"] = () => first.promise;
  h.input.value = "A text";
  const firstPromise = h.submit();
  h.ctx.showAuth();
  signIn(h, "B");
  routes["POST /api/chat"] = () => second.promise;
  refreshRoutes();
  h.input.value = "B text";
  const secondPromise = h.submit();
  assert(h.button.disabled === true, "new send pending");
  first.resolve({ ok: true, json: async () => ({ text: "A reply" }) });
  await firstPromise;
  assert(h.button.disabled === true && h.form.attrs["aria-busy"] === "true",
    "stale finally does not unlock new send");
  second.resolve({ ok: true, json: async () => ({ text: "B reply" }) });
  await secondPromise;
  assert(h.texts().join("|") === "B text|B reply", "new account send completes");
  assert(h.button.disabled === false, "pending reset after new send");

  // 7. A same-session restore started before a history clear must not
  //    repaint cleared rows or stale status after the clear.
  h = await load();
  signIn(h, "A");
  h.ctx.appendMessage("unsaved current", "user");
  const preClearRestore = deferred();
  routes["GET /api/conversation"] = () => preClearRestore.promise;
  const preClearPromise = h.ctx.loadConversation();
  routes["DELETE /api/conversation"] = () => resp({});
  const clearLoad = deferred();
  routes["GET /api/conversation"] = () => clearLoad.promise;
  const clearPromise = h.el("#clear-conversation").listeners.click[0]({});
  await flush();
  preClearRestore.resolve({ ok: true, json: async () => ({
    enabled: true, max_turns: 20,
    items: [{ role: "user", content: "cleared fictional saved" }],
  }) });
  await preClearPromise;
  await flush();
  assert(h.texts().join("|") === "unsaved current",
    "pre-clear restore cannot reappear");
  clearLoad.resolve({ ok: true, json: async () => ({
    enabled: true, items: [], max_turns: 20,
  }) });
  await clearPromise;
  assert(h.el("#conversation-status").textContent.includes("0") &&
    h.el("#clear-conversation").disabled === true,
    "clear status survives stale restore");

  // 8. Only the newest same-session restore request may paint.
  h = await load();
  signIn(h, "A");
  const oldRestore = deferred(), newRestore = deferred();
  routes["GET /api/conversation"] = () => oldRestore.promise;
  const oldRestorePromise = h.ctx.loadConversation();
  routes["GET /api/conversation"] = () => newRestore.promise;
  const newRestorePromise = h.ctx.loadConversation();
  newRestore.resolve({ ok: true, json: async () => ({
    enabled: true, items: [], max_turns: 20,
  }) });
  await newRestorePromise;
  oldRestore.resolve({ ok: true, json: async () => ({
    enabled: true, max_turns: 20,
    items: [{ role: "assistant", content: "old fictional restore" }],
  }) });
  await oldRestorePromise;
  assert(h.log.children.length === 0, "older restore request rejected");
  assert(h.el("#conversation-status").textContent.includes("0"),
    "newest restore status kept");

  // 9. Post-send refresh responses from the previous account paint
  //    nothing after an account switch.
  h = await load();
  signIn(h, "A");
  refreshRoutes();
  const refreshMemories = deferred(), refreshGoals = deferred();
  const refreshTasks = deferred(), refreshAudit = deferred();
  routes["GET /api/memories"] = () => refreshMemories.promise;
  routes["GET /api/goals"] = () => refreshGoals.promise;
  routes["GET /api/tasks?sort=due"] = () => refreshTasks.promise;
  routes["GET /api/audit"] = () => refreshAudit.promise;
  routes["POST /api/chat"] = () => resp({ text: "A fictional reply" });
  h.input.value = "A fictional text";
  const refreshSendPromise = h.submit();
  await flush();
  h.ctx.showAuth();
  signIn(h, "B");
  h.input.value = "B draft";
  refreshMemories.resolve({ ok: true, json: async () => ({ items: [{
    memory_key: "A fictional memory", value: "A value", confidence: 1,
    source: "user", category: "fact", origin: "stated", revision: 1,
  }] }) });
  refreshGoals.resolve({ ok: true, json: async () => ({ items: [{
    id: "a-goal", title: "A fictional goal", status: "active", progress: 0,
  }] }) });
  refreshTasks.resolve({ ok: true, json: async () => ({ items: [{
    id: "a-task", title: "A fictional task", status: "pending",
    due_at: 0, timezone: "Asia/Damascus", list_name: "A", priority: 1,
  }] }) });
  refreshAudit.resolve({ ok: true, json: async () => ({
    verified: true,
    items: [{ id: 1, event: "A fictional event", hash: "0123456789abcdef" }],
  }) });
  await refreshSendPromise;
  assert(h.el("#memory-list").children.length === 0 &&
    h.el("#goal-list").children.length === 0 &&
    h.el("#task-list").children.length === 0 &&
    h.el("#audit-list").children.length === 0,
    "stale post-send refresh paints nothing");
  assert(h.input.value === "B draft",
    "stale post-send refresh keeps new draft");

  // 10. History-clear confirmation re-checks the session after the
  //     post-clear reload await.
  h = await load();
  signIn(h, "A");
  routes["GET /api/conversation"] = () => resp({
    enabled: true, max_turns: 20,
    items: [{ role: "user", content: "A fictional saved" }],
  });
  await h.ctx.loadConversation();
  routes["DELETE /api/conversation"] = () => resp({});
  const clearReload = deferred();
  routes["GET /api/conversation"] = () => clearReload.promise;
  const clearConfirmPromise = h.el("#clear-conversation").listeners.click[0]({});
  await flush();
  h.ctx.showAuth();
  signIn(h, "B");
  h.el("#toast").textContent = "B toast";
  h.el("#conversation-status").textContent = "B status";
  clearReload.resolve({ ok: true, json: async () => ({
    enabled: true, items: [], max_turns: 20,
  }) });
  await clearConfirmPromise;
  assert(h.el("#toast").textContent === "B toast",
    "stale clear confirmation toast rejected");
  assert(h.el("#conversation-status").textContent === "B status",
    "stale clear reload status rejected");

  // 11. A stale history-clear failure paints no error after switch.
  h = await load();
  signIn(h, "A");
  const clearFailure = deferred();
  routes["DELETE /api/conversation"] = () => clearFailure.promise;
  const clearFailurePromise = h.el("#clear-conversation").listeners.click[0]({});
  await flush();
  h.ctx.showAuth();
  signIn(h, "B");
  h.el("#toast").textContent = "B toast";
  clearFailure.resolve({
    ok: false, status: 500, json: async () => ({ detail: "A clear fail" }),
  });
  await clearFailurePromise;
  assert(h.el("#toast").textContent === "B toast",
    "stale clear failure toast rejected");

  // 12. Conversation preference confirmation also re-checks the
  //     session after awaiting before reloading or toasting.
  h = await load();
  signIn(h, "A");
  const preference = deferred();
  routes["PATCH /api/conversation/preferences"] = () => preference.promise;
  const checkbox = h.el("#conversation-enabled");
  checkbox.checked = true;
  const preferencePromise = checkbox.listeners.change[0]({ currentTarget: checkbox });
  await flush();
  h.ctx.showAuth();
  signIn(h, "B");
  checkbox.checked = false;
  h.el("#toast").textContent = "B toast";
  h.el("#conversation-status").textContent = "B status";
  routes["GET /api/conversation"] = () => resp({
    enabled: true, max_turns: 20,
    items: [{ role: "user", content: "A fictional saved" }],
  });
  preference.resolve({ ok: true, json: async () => ({}) });
  await preferencePromise;
  assert(h.el("#toast").textContent === "B toast" &&
    h.el("#conversation-status").textContent === "B status",
    "stale preference confirmation rejected");
  assert(checkbox.checked === false && h.log.children.length === 0,
    "stale preference paints nothing");

  console.log("session-isolation behaviour ok");
})().catch((error) => { console.error(error); process.exit(1); });
"""
    result = subprocess.run(
        [node, "-e", script, str(STATIC / "app.js")],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout.count("PASS ") == 29, result.stdout
    assert "session-isolation behaviour ok" in result.stdout
