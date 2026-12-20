const state = {
  csrf: "", user: null, lastDeletedTask: null, conversationRendered: false,
  chatSending: false, sessionVersion: 0, conversationVersion: 0,
  conversationRequest: 0, authAttempt: 0,
};
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

function toast(message, error = false) {
  const box = $("#toast");
  box.textContent = message;
  box.classList.toggle("error", error);
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { box.hidden = true; }, 4500);
}

class StaleSessionError extends Error {
  constructor() { super("stale UI session"); this.name = "StaleSessionError"; }
}

// Central session guard: version defaults to the session current at
// call time, so a response landing after sign-out/account switch
// throws before the handler can paint/toast/reset/write state.
// Multi-step handlers pass their captured version to every call, so
// step 2 is refused pre-send instead of going out under the new
// account's cookie+CSRF. version=null is the auth bypass only:
// login/signup//api/me establish the session and are guarded by the
// auth-attempt sequence instead.
async function api(path, { method = "GET", body, headers = {} } = {},
                   version = state.sessionVersion) {
  if (version !== null && version !== state.sessionVersion) throw new StaleSessionError();
  const options = { method, credentials: "same-origin", headers: { ...headers } };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  if (method !== "GET" && state.csrf) options.headers["X-Rex-CSRF"] = state.csrf;
  const response = await fetch(path, options);
  if (version !== null && version !== state.sessionVersion) throw new StaleSessionError();
  let data = {};
  try { data = await response.json(); } catch { /* static/download responses are not API calls */ }
  if (!response.ok) throw new Error(data.detail || `Request failed (${response.status})`);
  return data;
}

function toastError(error) {
  if (error instanceof StaleSessionError) return;
  toast(error.message, true);
}

// Every sign-out / account switch bumps the UI session version. Async
// work captures the version it started in and must re-check it before
// touching the UI, so a late response from the previous account can
// never paint into the next account's page. Pending/composer state is
// reset here too, not left for the stale request's finally-block.
function invalidateUiSession() {
  const ml=$("#memory-list"); if(ml) ml.replaceChildren();
  state.sessionVersion += 1;
  state.conversationVersion += 1;
  state.conversationRequest += 1;
  state.conversationRendered = false;
  state.chatSending = false;
  $("#chat-log").replaceChildren();
  // A pasted backup is the previous user's full plaintext: it must not
  // survive sign-out/account switch in the DOM for the next account.
  $("#restore-form")?.reset();
  const input = $("#chat-input");
  input.value = "";
  input.style.height = "auto";
  const form = $("#chat-form");
  form.removeAttribute("aria-busy");
  $("button[type=submit]", form).disabled = false;
  clearOwnerUi();
}

// Defense in depth: the previous account's lists/outputs/forms must
// not sit in the hidden dashboard for the next account to see while
// its loadAll() is still in flight.
const OWNER_LISTS = ["#memory-list", "#goal-list", "#task-list",
  "#notification-list", "#approval-list", "#file-list",
  "#long-task-list", "#audit-list", "#brief-outbox-list"];
const OWNER_OUTPUTS = ["#follow-up-output", "#briefing-output",
  "#tool-output", "#file-search-results", "#quiet-status",
  "#brief-schedule-status", "#notification-count",
  "#conversation-status", "#model-privacy-status",
  "#model-privacy-disclosure", "#user-name"];
const OWNER_FORMS = ["#memory-form", "#goal-form", "#task-form",
  "#brief-schedule-form", "#notification-preferences-form",
  "#long-task-form", "#tool-form", "#approval-form", "#file-form",
  "#file-search-form", "#restore-form"];
function clearOwnerUi() {
  OWNER_LISTS.forEach((selector) => $(selector)?.replaceChildren());
  OWNER_OUTPUTS.forEach((selector) => { const node = $(selector); if (node) node.textContent = ""; });
  OWNER_FORMS.forEach((selector) => $(selector)?.reset());
  const approvalId = $("#tool-approval-id"); if (approvalId) approvalId.value = "";
  // Privacy consent is per user: never show the previous user's opt-in.
  const optIn = $("#model-privacy-opt-in");
  if (optIn) { optIn.checked = false; optIn.disabled = true; }
  ["#model-privacy-sensitive", "#model-privacy-resend",
   "#model-privacy-revoke"].forEach((selector) => {
    const node = $(selector); if (node) node.disabled = true;
  });
  state.modelPrivacyDisclosureVersion = 0;
  state.lastDeletedTask = null;
  $("#undo-deleted-button").hidden = true;
  const box = $("#toast"); box.hidden = true; clearTimeout(toast.timer);
}

function showAuth() {
  state.csrf = "";
  state.user = null;
  state.lastDeletedTask = null;
  // A different user may sign in next on this page: never leave the
  // previous user's chat visible, and allow their saved turns to render.
  invalidateUiSession();
  $("#undo-deleted-button").hidden = true;
  $("#dashboard").hidden = true;
  $("#auth-panel").hidden = false;
}

function showDashboard(data) {
  // Signing in (including switching accounts without a page reload)
  // starts a fresh UI session: stale async work is invalidated and
  // the previous account's chat/composer state is cleared.
  invalidateUiSession();
  state.csrf = data.csrf;
  state.user = data.user;
  $("#auth-panel").hidden = true;
  $("#dashboard").hidden = false;
  $("#user-name").textContent = data.user?.name || "";
  const encrypted = data.backup_encrypted === true;
  $("#backup-mode-tag").textContent = encrypted ? "AES-256-GCM" : "open JSON";
  $("#backup-mode-hint").textContent = encrypted
    ? "التصدير مشفر AES-256-GCM بمفتاح البيئة فقط؛ لا يدخل المفتاح إلى المتصفح. الاستعادة تقبل النسخ المشفرة فقط بعد التأكيد، والنسخة الملصقة فيها بياناتك كاملة فلا تتركها على جهاز مشترك."
    : "التصدير الحالي JSON مفتوح للتوافق. لتفعيل التشفير عند الراحة اضبط REX_STORAGE_KEY بمفتاح عالي العشوائية؛ لا تضع المفتاح في المستودع.";
}

function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function emptyList(container, message) {
  container.replaceChildren(element("p", "empty", message));
}

function actionButton(label, handler, className = "text-button") {
  const button = element("button", className, label);
  button.type = "button";
  button.addEventListener("click", async () => {
    const version = state.sessionVersion;
    button.disabled = true;
    try { await handler(); } catch (error) { toastError(error); }
    finally { if (version === state.sessionVersion) button.disabled = false; }
  });
  return button;
}

function formatDate(epoch, timeZone = "Asia/Damascus") {
  if (!epoch) return "—";
  try {
    return new Intl.DateTimeFormat("ar", { timeZone, dateStyle: "medium", timeStyle: "short" })
      .format(new Date(epoch * 1000));
  } catch { return new Date(epoch * 1000).toISOString(); }
}

function formValues(form) {
  return Object.fromEntries(new FormData(form).entries());
}

async function loadConversation() {
  const version = state.sessionVersion;
  const conversationVersion = state.conversationVersion;
  const request = ++state.conversationRequest;
  let data;
  try {
    data = await api("/api/conversation");
  } catch (error) {
    if (error instanceof StaleSessionError) return;
    throw error;
  }
  // Paint only the newest restore request from the current session and
  // history generation: a response started before a history clear (or
  // before a newer restore) must never repaint cleared/stale rows or
  // status, even within the same signed-in session.
  if (version !== state.sessionVersion ||
      conversationVersion !== state.conversationVersion ||
      request !== state.conversationRequest) return;
  $("#conversation-enabled").checked = data.enabled;
  $("#conversation-status").textContent = data.enabled
    ? `سياق المحادثة محفوظ محلياً · ${data.items.length} رسائل محفوظة (الحد ${data.max_turns}). يُحذف السياق المحفوظ تلقائياً بعد 30 يوماً.`
    : `سياق المحادثة غير محفوظ افتراضياً · ${data.items.length} رسائل محفوظة. يُحذف السياق المحفوظ تلقائياً بعد 30 يوماً.`;
  $("#clear-conversation").disabled = data.items.length === 0;
  if (!state.conversationRendered) {
    // Saved turns render once per sign-in. Later refreshes must not
    // duplicate them or wipe unsaved in-session messages.
    state.conversationRendered = true;
    data.items.forEach((item) =>
      appendMessage(item.content, item.role === "user" ? "user" : "assistant", true));
  }
}

async function loadModelPrivacy() {
  const version = state.sessionVersion;
  let data;
  try {
    data = await api("/api/model-privacy");
  } catch (error) {
    if (error instanceof StaleSessionError) return;
    throw error;
  }
  if (version !== state.sessionVersion) return;
  state.modelPrivacyDisclosureVersion = data.disclosure_version;
  $("#model-privacy-disclosure").textContent = data.disclosure_ar;
  $("#model-privacy-provider").textContent = data.provider;
  $("#model-privacy-leaves").textContent = (data.what_leaves_ar || []).join("، ");
  $("#model-privacy-never").textContent = (data.never_leaves_ar || []).join("، ");
  const item = data.item || {};
  const stale = item.opt_in &&
    item.disclosure_version < data.disclosure_version;
  $("#model-privacy-opt-in").checked = Boolean(item.opt_in) && !stale;
  $("#model-privacy-opt-in").disabled = false;
  $("#model-privacy-sensitive").value = item.sensitive_mode || "block";
  $("#model-privacy-sensitive").disabled = false;
  $("#model-privacy-resend").checked = item.allow_fallback_resend !== false;
  $("#model-privacy-resend").disabled = false;
  $("#model-privacy-revoke").disabled = !item.opt_in;
  $("#model-privacy-status").textContent = stale
    ? "تغيّر إفصاح الخصوصية. النموذج الحي موقوف حتى توافق على النسخة الجديدة."
    : item.opt_in
      ? "النموذج الحي مفعّل بموافقتك. فيك تلغيها أي وقت."
      : "النموذج الحي مطفي. كل شي محلي.";
}

async function saveModelPrivacy(optIn) {
  const version = state.sessionVersion;
  await api("/api/model-privacy", { method: "PATCH", body: {
    opt_in: optIn,
    disclosure_version: state.modelPrivacyDisclosureVersion || 0,
    sensitive_mode: $("#model-privacy-sensitive").value,
    allow_fallback_resend: $("#model-privacy-resend").checked,
  } });
  if (version !== state.sessionVersion) return;
  await loadModelPrivacy();
}

function memorySourceLabel(source) {
  return { user: "قلتها إنت", chat: "من المحادثة", import: "من استيراد", system: "من النظام" }[source] || source || "غير معروف";
}
function memoryConfidenceLabel(confidence) {
  const value = Number(confidence);
  if (!Number.isFinite(value)) return "غير معروفة";
  if (value >= 0.8) return "عالية";
  if (value >= 0.5) return "متوسطة";
  return "منخفضة";
}
function memoryDateLabel(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString("ar-SY", { day: "numeric", month: "long", year: "numeric" });
}
function memoryProvenance(row) {
  const details = element("details", "occurrence-details");
  details.append(element("summary", "", "ليش بتعرف هالشي؟"));
  const lines = [
    `المصدر: ${memorySourceLabel(row.source)} · الثقة: ${memoryConfidenceLabel(row.confidence)}`,
    `التصنيف: ${row.category || "—"} · الأصل: ${row.origin || "—"} · عدد التصحيحات: ${row.revision ?? 0}`,
    `الموافقة على الاستخدام المحلي: ${row.consent === false ? "مسحوبة" : "موجودة"}`,
  ];
  const when = memoryDateLabel(row.updated_at || row.created_at);
  if (when) lines.push(`آخر تحديث: ${when}`);
  if (row.person) lines.push(`الشخص المرتبط: ${row.person}`);
  lines.forEach((line) => details.append(element("div", "item-meta", line)));
  return details;
}

async function loadMemories() {
  const version = state.sessionVersion;
  const data = await api("/api/memories");
  if (version !== state.sessionVersion) return;
  const list = $("#memory-list");
  if (!data.items.length) return emptyList(list, "لا توجد ذاكرة محفوظة.");
  list.replaceChildren(...data.items.map((row) => {
    const card = element("div", "item");
    const top = element("div", "item-top");
    top.append(element("span", "item-title", row.memory_key));
    const actions = element("div", "item-actions");
    const path = `/api/memories/${encodeURIComponent(row.memory_key)}`;
    actions.append(
      actionButton("تصحيح", async () => {
        const value = window.prompt("القيمة الجديدة", row.value);
        if (value === null || value === row.value) return;
        const derivatives = await api(`${path}/derivatives`).catch(() => ({ items: [] }));
        const active = (derivatives.items || []).filter((item) => item.status !== "needs_review").length;
        const diff = `قبل: «${row.value}»\nبعد: «${value}»\nرح يصير ${active} عنصر مرتبط «بحاجة مراجعة». فيك تتراجع بعد الحفظ إذا ما تغيّر شي بعدها. تأكيد التصحيح؟`;
        if (!window.confirm(diff)) return;
        await api(path, { method: "PATCH", body: { value } });
        await Promise.all([loadMemories(), loadAudit()]);
        toast("تم تصحيح الذاكرة وحفظ النسخة السابقة");
      }),
      actionButton("السجل", async () => {
        const history = await api(`${path}/history`);
        const details = element("details", "occurrence-details");
        details.open = true;
        details.append(element("summary", "", `سجل التصحيح (${history.items.length})`));
        const entries = element("div", "item-list");
        history.items.forEach((entry) => {
          const snapshot = entry.after_snapshot || entry.before_snapshot;
          entries.append(element("div", "item-meta",
            `${entry.action} · ${entry.created_at} · ${snapshot?.value || "—"}${entry.undone_at ? " · تم التراجع" : ""}`));
          if (entry.action === "corrected" && !entry.undone_at) {
            entries.append(actionButton("تراجع عن هذا التصحيح", async () => {
              await api(`/api/memories/history/${entry.id}/undo`, { method: "POST", body: {} });
              await Promise.all([loadMemories(), loadAudit()]);
              toast("تم التراجع عن التصحيح");
            }));
          }
        });
        details.append(entries);
        card.append(details);
      }),
      actionButton("حذف", async () => {
        const version = state.sessionVersion;
        const preview = await api(`${path}/deletion-preview`, {}, version);
        const disclosure = preview.disclosure || `رح تنحذف الذاكرة «${row.value}» و${preview.derivative_count || 0} عنصر مرتبط رح يتعطّل. بيبقى سجل تدقيق بلا نص الذاكرة، وما في استرجاع.`;
        if (!window.confirm(`${disclosure} حذف نهائي؟`)) return;
        await api(`${path}?confirm=true&expected_version=${encodeURIComponent(preview.expected_version)}`, { method: "DELETE" }, version);
        await Promise.all([loadMemories(), loadAudit(), loadTasks(), loadNotifications()]);
        toast("أُزيلت الذاكرة الحية؛ سجل التاريخ محفوظ محلياً");
      }, "text-button danger-text"),
    );
    top.append(actions);
    card.append(top, element("div", "item-meta", row.value));
    card.append(element("div", "item-meta", `المصدر: ${memorySourceLabel(row.source)} · الثقة: ${memoryConfidenceLabel(row.confidence)}`));
    card.append(memoryProvenance(row));
    return card;
  }));
}

async function refreshTaskViews() {
  await Promise.all([loadTasks(), loadNotifications(), loadAudit()]);
}

function occurrenceDetails(row) {
  const details = element("details", "occurrence-details");
  details.append(element("summary", "", "الوقائع الفردية"));
  details.addEventListener("toggle", async () => {
    if (!details.open || details.dataset.loaded) return;
    try {
      const data = await api(`/api/tasks/${encodeURIComponent(row.id)}/occurrences`);
      const list = element("div", "item-list");
      data.items.forEach((occurrence) => {
        const item = element("div", "item");
        item.append(element("div", "item-meta", `${formatDate(occurrence.due_at, row.timezone)} · ${occurrence.status}`));
        const actions = element("div", "item-actions");
        if (["pending", "fired"].includes(occurrence.status)) {
          const path = `/api/tasks/${encodeURIComponent(row.id)}/occurrences/${encodeURIComponent(occurrence.occurrence_key)}`;
          actions.append(actionButton("إنجاز الوقعة", async () => {
            await api(`${path}/complete`, { method: "POST", body: {} });
            await refreshTaskViews();
          }));
          actions.append(actionButton("تأجيل الوقعة", async () => {
            const current = new Date(occurrence.due_at * 1000).toISOString();
            const value = window.prompt("الموعد الجديد بصيغة ISO", current);
            if (value === null) return;
            const date = new Date(value);
            if (Number.isNaN(date.getTime())) throw new Error("موعد غير صحيح");
            await api(`${path}/reschedule`, { method: "POST", body: { due_at: date.toISOString() } });
            await refreshTaskViews();
          }));
          actions.append(actionButton("إلغاء الوقعة", async () => {
            await api(`${path}/cancel`, { method: "POST", body: {} });
            await refreshTaskViews();
          }, "text-button danger-text"));
        }
        item.append(actions);
        list.append(item);
      });
      details.append(list);
      details.dataset.loaded = "true";
    } catch (error) { toastError(error); }
  });
  return details;
}

async function loadGoals() {
  const version = state.sessionVersion;
  const data = await api("/api/goals");
  if (version !== state.sessionVersion) return;
  const list = $("#goal-list");
  if (!data.items.length) return emptyList(list, "ما في أهداف محفوظة هلق.");
  list.replaceChildren(...data.items.map((row) => {
    const card = element("div", "item");
    const top = element("div", "item-top");
    top.append(element("span", "item-title", row.title));
    const actions = element("div", "item-actions");
    if (row.status === "active") {
      actions.append(actionButton("إكمال", async () => {
        await api(`/api/goals/${encodeURIComponent(row.id)}/complete`, { method: "POST", body: {} });
        await Promise.all([loadGoals(), loadAudit()]);
        toast("تم إكمال الهدف");
      }));
    }
    actions.append(actionButton("حذف", async () => {
      await api(`/api/goals/${encodeURIComponent(row.id)}`, { method: "DELETE" });
      await Promise.all([loadGoals(), loadAudit()]);
      toast("تم حذف الهدف");
    }, "text-button danger-text"));
    top.append(actions);
    const target = row.target_at ? ` · ${formatDate(row.target_at)}` : "";
    card.append(top, element("div", "item-meta", `${row.status} · ${row.progress}%${target}`));
    if (row.description) card.append(element("p", "", row.description));
    return card;
  }));
}

async function loadTasks() {
  const version = state.sessionVersion;
  const params = new URLSearchParams();
  const listName = $("#task-list-filter")?.value.trim();
  const sort = $("#task-sort")?.value || "due";
  if (listName) params.set("list_name", listName);
  params.set("sort", sort);
  if ($("#task-overdue")?.checked) params.set("overdue", "true");
  const data = await api(`/api/tasks?${params.toString()}`);
  if (version !== state.sessionVersion) return;
  const list = $("#task-list");
  if (!data.items.length) return emptyList(list, "لا توجد مهام مطابقة.");
  list.replaceChildren(...data.items.map((row) => {
    const card = element("div", "item");
    const top = element("div", "item-top");
    top.append(element("span", "item-title", row.title));
    const actions = element("div", "item-actions");
    if (["pending", "fired"].includes(row.status)) {
      actions.append(actionButton("إنجاز", async () => {
        const version = state.sessionVersion;
        const occurrenceData = await api(`/api/tasks/${encodeURIComponent(row.id)}/occurrences`, {}, version);
        const occurrence = occurrenceData.items.find((item) => ["pending", "fired"].includes(item.status));
        if (!occurrence) throw new Error("لا توجد وقعة قابلة للإنجاز");
        await api(`/api/tasks/${encodeURIComponent(row.id)}/occurrences/${encodeURIComponent(occurrence.occurrence_key)}/complete`, {
          method: "POST", body: {},
        }, version);
        await refreshTaskViews();
      }));
    }
    actions.append(actionButton("تراجع", async () => {
      await api(`/api/tasks/${encodeURIComponent(row.id)}/undo`, { method: "POST", body: {} });
      await refreshTaskViews();
      toast("تم التراجع عن الإجراء الأخير");
    }));
    actions.append(actionButton("حذف", async () => {
      await api(`/api/tasks/${encodeURIComponent(row.id)}`, { method: "DELETE" });
      state.lastDeletedTask = row.id;
      $("#undo-deleted-button").hidden = false;
      await refreshTaskViews();
    }, "text-button danger-text"));
    top.append(actions);
    card.append(top);
    const repeat = row.repeat_minutes ? ` · تكرار كل ${row.repeat_minutes} دقيقة` : "";
    const recurrence = row.recurrence === "daily" ? " · يومي محلي" : row.recurrence === "weekly" ? " · أسبوعي محلي" : "";
    card.append(element("div", "item-meta", `${formatDate(row.due_at, row.timezone || "Asia/Damascus")} · ${row.status}${repeat}${recurrence} · ${row.timezone || "Asia/Damascus"}`));
    card.append(element("div", "item-meta", `القائمة: ${row.list_name} · الأولوية: ${row.priority}${row.rank_reason ? ` · سبب الترتيب: ${row.rank_reason}` : ""}`));
    card.append(occurrenceDetails(row));
    return card;
  }));
}

async function loadFollowUp() {
  const data = await api("/api/follow-up?days=7");
  const output = $("#follow-up-output");
  output.replaceChildren(element("p", "item-meta", `متأخرات محلية: ${data.counts.tasks} مهام · ${data.counts.reminders} إشعارات · live: false`));
  [...data.tasks, ...data.reminders].forEach((row) => {
    output.append(element("div", "item", `${row.title} · ${formatDate(row.due_at)}`));
  });
}

function minutesToTime(minutes) {
  if (minutes === null || minutes === undefined) return "";
  return `${String(Math.floor(minutes / 60)).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;
}

async function loadNotificationPreferences() {
  const data = await api("/api/notification-preferences");
  const row = data.item;
  const form = $("#notification-preferences-form");
  form.elements.timezone.value = row.timezone;
  form.elements.quiet_enabled.checked = row.quiet_enabled;
  form.elements.quiet_start.value = minutesToTime(row.quiet_start) || "22:00";
  form.elements.quiet_end.value = minutesToTime(row.quiet_end) || "06:00";
  $("#quiet-status").textContent = data.quiet.quiet
    ? `الوقت الهادئ مفعّل؛ سيتم الإفراج عن التذكيرات المؤجلة: ${formatDate(data.quiet.deliver_at)}`
    : "الوقت الهادئ غير مفعّل حالياً.";
}

async function loadNotifications() {
  const data = await api("/api/notifications");
  $("#notification-count").textContent = `${data.unread_count} unread`;
  const list = $("#notification-list");
  if (!data.items.length) return emptyList(list, "لا توجد إشعارات محلية بعد.");
  list.replaceChildren(...data.items.map((row) => {
    const card = element("div", "item");
    const top = element("div", "item-top");
    top.append(element("span", "item-title", row.title));
    const actions = element("div", "item-actions");
    if (["unread", "snoozed"].includes(row.status)) {
      const select = element("select");
      select.setAttribute("aria-label", "مدة التأجيل");
      [5, 15, 30, 60].forEach((minutes) => {
        const option = element("option", "", `${minutes} دقيقة`);
        option.value = String(minutes);
        select.append(option);
      });
      actions.append(select);
      actions.append(actionButton("تأجيل", async () => {
        await api(`/api/notifications/${encodeURIComponent(row.id)}/snooze`, {
          method: "POST", body: { minutes: Number(select.value) },
        });
        await Promise.all([loadNotifications(), loadAudit()]);
        toast("تم تأجيل الإشعار محلياً");
      }, "secondary"));
    }
    if (row.status === "unread") {
      actions.append(actionButton("مقروء", async () => {
        await api(`/api/notifications/${encodeURIComponent(row.id)}/read`, {
          method: "POST", body: {},
        });
        await Promise.all([loadNotifications(), loadAudit()]);
      }));
    }
    top.append(actions);
    card.append(top);
    const statusLabel = row.status === "unread" ? "غير مقروء" : row.status === "snoozed" ? "مؤجل" : "مقروء";
    card.append(element("div", "item-meta", `${statusLabel} · الموعد الأصلي: ${formatDate(row.original_due_at)}`));
    if (row.status === "snoozed") {
      card.append(element("div", "item-meta", `التأجيل حتى: ${formatDate(row.due_at)}`));
    }
    if (row.history?.length) {
      const details = element("details");
      details.append(element("summary", "", `سجل الإشعار (${row.history.length})`));
      row.history.forEach((event) => details.append(element("div", "item-meta", `${event.action} · ${formatDate(event.created_at)}`)));
      card.append(details);
    }
    return card;
  }));
}

async function loadApprovals() {
  const data = await api("/api/approvals");
  const list = $("#approval-list");
  if (!data.items.length) return emptyList(list, "لا توجد بطاقات موافقة.");
  list.replaceChildren(...data.items.map((row) => {
    const card = element("div", "item");
    const preview = row.preview || {};
    const effective = row.effective_status || row.status;
    card.append(element("div", "item-title", preview.title || row.action));
    if (preview.effect) card.append(element("p", "", preview.effect));
    if (preview.target?.label) card.append(element("div", "item-meta", `الهدف: ${preview.target.label}`));
    (preview.arguments || []).forEach((arg) => {
      card.append(element("div", "item-meta", `${arg.label}: ${String(arg.value ?? "")}`));
    });
    const findings = preview.review_outcome?.findings || [];
    card.append(element("div", "item-meta",
      `نتيجة المراجعة: ${preview.review_outcome?.decision || "needs_approval"}${findings.length ? " · " + findings.join(" · ") : ""}`));
    const mins = Math.ceil((row.expires_in_seconds || 0) / 60);
    card.append(element("div", "item-meta",
      `الحالة: ${effective} · تنتهي خلال ${mins} دقيقة (${formatDate(row.expires_at)})`));
    const details = element("details");
    details.append(element("summary", "", "الحمولة الدقيقة"));
    details.append(element("pre", "", JSON.stringify(row.payload, null, 2)));
    card.append(details);
    card.append(element("div", "item-meta", `بصمة الحمولة: ${row.payload_hash.slice(0, 16)}…`));
    const actions = element("div", "item-actions");
    if (effective === "pending") {
      actions.append(actionButton("موافقة", async () => {
        await api(`/api/approvals/${encodeURIComponent(row.id)}/approve`, { method: "POST", body: {} });
        await loadApprovals(); await loadAudit();
        toast("تمت الموافقة؛ التحقق من الحمولة عند التنفيذ");
      }, "secondary"));
    }
    if (effective === "approved") {
      actions.append(actionButton("تنفيذ محاكاة", async () => {
        const result = await api(`/api/approvals/${encodeURIComponent(row.id)}/execute`, {
          method: "POST", body: { payload: row.payload },
        });
        toast(result.simulation ? "اكتمل التنفيذ المحاكي فقط" : "تم التنفيذ");
        await loadApprovals(); await loadAudit();
      }, "primary"));
    }
    if (["pending", "approved", "expired"].includes(effective) && row.status !== "rejected") {
      actions.append(actionButton("رفض", async () => {
        await api(`/api/approvals/${encodeURIComponent(row.id)}/reject`, { method: "POST", body: {} });
        await loadApprovals(); await loadAudit(); toast("تم الرفض");
      }, "text-button"));
    }
    card.append(actions);
    return card;
  }));
}

async function loadAudit() {
  const version = state.sessionVersion;
  const data = await api("/api/audit");
  if (version !== state.sessionVersion) return;
  const list = $("#audit-list");
  list.replaceChildren(element("p", "item-meta", data.verified ? "السلسلة موقعة ومتحقق منها" : "تحذير: سلسلة التدقيق غير سليمة"));
  data.items.slice().reverse().forEach((row) => {
    list.append(element("div", "item", `#${row.id} ${row.event} · ${row.hash.slice(0, 12)}…`));
  });
}

function fileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("تعذر قراءة الملف"));
    reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
    reader.readAsDataURL(file);
  });
}

function showExtractedFile(card, result) {
  const output = element("div", "item-list");
  result.segments.forEach((segment) => {
    const passage = element("div", "item");
    passage.append(
      element("div", "item-meta", segment.locator),
      element("p", "", segment.text),
    );
    output.append(passage);
  });
  if (!result.segments.length) output.append(element("p", "empty", "لا يوجد نص مستخرج."));
  card.append(output);
}

async function loadFiles() {
  const data = await api("/api/files");
  const list = $("#file-list");
  if (!data.items.length) return emptyList(list, "لا توجد ملفات.");
  list.replaceChildren(...data.items.map((row) => {
    const card = element("div", "item");
    const top = element("div", "item-top");
    top.append(element("span", "item-title", row.name));
    const actions = element("div", "item-actions");
    actions.append(
      actionButton("تحليل", async () => {
        const result = await api(`/api/files/${encodeURIComponent(row.id)}/analyse`, {
          method: "POST", body: {},
        });
        const analysis = element("pre", "item", JSON.stringify(result, null, 2));
        analysis.style.whiteSpace = "pre-wrap";
        card.append(analysis);
        await loadAudit();
      }),
      actionButton("عرض واستخراج", async () => {
        const result = await api(`/api/files/${encodeURIComponent(row.id)}/extract`, {
          method: "POST", body: {},
        });
        showExtractedFile(card, result);
      }),
      actionButton("تلخيص", async () => {
        const result = await api(`/api/files/${encodeURIComponent(row.id)}/summarise`, {
          method: "POST", body: {},
        });
        const summary = element("pre", "item", JSON.stringify(result, null, 2));
        summary.style.whiteSpace = "pre-wrap";
        card.append(summary);
      }),
      actionButton("حذف", async () => {
        await api(`/api/files/${encodeURIComponent(row.id)}`, { method: "DELETE" });
        await loadFiles();
      }, "text-button danger-text"),
    );
    top.append(actions);
    const structure = [
      row.overview?.page_count !== undefined ? `${row.overview.page_count} صفحات` : "",
      row.overview?.sheet_count !== undefined ? `${row.overview.sheet_count} أوراق` : "",
      row.overview?.paragraph_count !== undefined ? `${row.overview.paragraph_count} فقرات` : "",
    ].filter(Boolean).join(" · ");
    card.append(top, element("div", "item-meta", `${row.format} · ${row.size_bytes} بايت${structure ? ` · ${structure}` : ""} · ${row.safety_status}`));
    return card;
  }));
}

async function loadLongTasks() {
  const data = await api("/api/long-tasks");
  const list = $("#long-task-list");
  if (!data.items.length) return emptyList(list, "لا توجد مهام طويلة.");
  const toolResponses = await Promise.all(data.items.map((row) =>
    api(`/api/long-tasks/${encodeURIComponent(row.id)}/tools`)
  ));
  list.replaceChildren(...data.items.map((row, index) => {
    const card = element("div", "item");
    const top = element("div", "item-top");
    top.append(element("span", "item-title", row.title));
    const actions = element("div", "item-actions");
    const runAction = async (action) => {
      const result = await api(`/api/long-tasks/${encodeURIComponent(row.id)}/${action}`, {
        method: "POST", body: {},
      });
      if (action === "advance") {
        toast(result.tool ? "تم تنفيذ أداة قراءة محلية" : result.applied ? "تمت خطوة محاكاة واحدة" : "تمت استعادة خطوة مسجلة مسبقاً");
      }
      await Promise.all([loadLongTasks(), loadAudit()]);
    };
    if (["pending", "paused", "interrupted"].includes(row.status)) {
      actions.append(actionButton(row.status === "pending" ? "بدء" : "استئناف", () => runAction("start"), "secondary"));
    }
    if (row.status === "running") {
      actions.append(actionButton("إيقاف مؤقت", () => runAction("pause")));
      if (row.current_step < row.total_steps) {
        actions.append(actionButton("خطوة التالية", () => runAction("advance"), "primary"));
      }
    }
    if (!["completed", "cancelled"].includes(row.status)) {
      actions.append(actionButton("إلغاء", () => runAction("cancel"), "text-button danger-text"));
    }
    top.append(actions);
    card.append(top);
    card.append(element("div", "item-meta", `الحالة: ${row.status} · التقدم: ${row.current_step}/${row.total_steps}`));
    const nextStep = row.steps[row.current_step];
    if (nextStep) card.append(element("div", "item-meta", `الخطوة التالية: ${nextStep}`));
    const tools = toolResponses[index].items;
    if (tools.length) {
      const details = element("details", "occurrence-details");
      details.append(element("summary", "", `أدوات القراءة (${tools.length})`));
      tools.forEach((tool) => {
        details.append(element("div", "item-meta", `الخطوة ${tool.step_index + 1}: ${tool.tool} · ${tool.status}`));
        if (tool.result) {
          const output = element("pre", "item-meta", JSON.stringify(tool.result, null, 2));
          output.style.whiteSpace = "pre-wrap";
          details.append(output);
        }
      });
      card.append(details);
    }
    return card;
  }));
}

function renderBriefing(data) {
  const output = $("#briefing-output");
  output.replaceChildren();
  output.append(element("p", "briefing-meta", `الاكتمال: ${data.completeness} · ${data.generated_at}`));
  if (data.proactive?.length) {
    const urgent = element("div", "briefing-section");
    urgent.append(element("h4", "", "إجراءات مقترحة محلياً"));
    const list = element("ul");
    data.proactive.forEach((item) => list.append(element("li", "", item.text)));
    urgent.append(list);
    output.append(urgent);
  }
  data.sections.forEach((section) => {
    const card = element("div", "briefing-section");
    card.append(element("h4", "", section.title));
    if (section.items.length) {
      const list = element("ul");
      section.items.forEach((item) => {
        let text = item.title || item.subject || item.name || item.id;
        if (item.start) text += ` — ${item.start}`;
        else if (item.due_local) text += ` — ${item.due_local}`;
        else if (item.sender) text += ` — ${item.sender}`;
        list.append(element("li", "", text));
      });
      card.append(list);
    } else {
      card.append(element("p", "empty", "لا توجد عناصر متاحة في هذا المصدر."));
    }
    if (section.warning) card.append(element("p", "briefing-warning", section.warning));
    card.append(element("p", "briefing-meta", `الحالة: ${section.status} · live: false`));
    output.append(card);
  });
  if (data.non_actions.length) {
    const notes = element("div", "briefing-section");
    notes.append(element("h4", "", "حدود هذا الملخص"));
    const list = element("ul");
    data.non_actions.forEach((note) => list.append(element("li", "", note)));
    notes.append(list);
    output.append(notes);
  }
}

async function loadBriefSchedule() {
  const [schedule, outbox] = await Promise.all([
    api("/api/briefs/schedule"), api("/api/briefs/outbox"),
  ]);
  const item = schedule.item;
  const form = $("#brief-schedule-form");
  form.elements.enabled.checked = item.enabled;
  form.elements.interval_minutes.value = item.interval_minutes;
  const next = item.next_at ? ` · القادم: ${formatDate(item.next_at)}` : "";
  const quiet = schedule.quiet?.quiet ? " · الوقت الهادئ مفعّل" : "";
  $("#brief-schedule-status").textContent = item.enabled
    ? `الجدولة المحلية مفعّلة كل ${item.interval_minutes} دقيقة${next}${quiet}`
    : `الجدولة المحلية متوقفة${next}${quiet}`;
  const list = $("#brief-outbox-list");
  if (!outbox.items.length) return emptyList(list, "لا يوجد سجل ملخصات.");
  list.replaceChildren(...outbox.items.map((row) => element(
    "div", "item", `${row.status} · ${formatDate(row.due_at)}${row.claimed_at ? ` · طُلب ${formatDate(row.claimed_at)}` : ""}`
  )));
}

async function loadAll() {
  try {
    await Promise.all([loadMemories(), loadConversation(), loadGoals(), loadTasks(), loadNotifications(), loadNotificationPreferences(), loadLongTasks(), loadApprovals(), loadAudit(), loadFiles(), loadFollowUp(), loadBriefSchedule(), loadModelPrivacy()]);
  } catch (error) {
    if (error instanceof StaleSessionError) return;
    throw error;
  }
}

function appendMessage(text, role, restored = false) {
  const log = $("#chat-log");
  const node = element("div", `message ${role}`, text);
  // Restored saved-history rows are tagged so clearing saved history
  // removes exactly those rows and keeps current unsaved messages.
  if (restored) node.dataset.restored = "true";
  log.append(node);
  log.scrollTop = log.scrollHeight;
  return node;
}

async function initAuth() {
  const attempt = ++state.authAttempt;
  try {
    const data = await api("/api/me", {}, null);
    if (attempt !== state.authAttempt) return;
    showDashboard(data);
    await loadAll();
  } catch {
    if (attempt !== state.authAttempt) return;
    showAuth();
  }
}

function bindAuth(formId, path) {
  $(formId).addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = $("button[type=submit]", form);
    const attempt = ++state.authAttempt;
    button.disabled = true;
    try {
      const data = await api(path, { method: "POST", body: formValues(form) }, null);
      if (attempt !== state.authAttempt) return;
      showDashboard(data);
      form.reset();
      await loadAll();
      toast("مرحباً بك في Rex V1");
    } catch (error) {
      if (attempt === state.authAttempt) toastError(error);
    } finally {
      if (attempt === state.authAttempt) button.disabled = false;
    }
  });
}

function bindForms() {
  bindAuth("#login-form", "/api/auth/login");
  bindAuth("#signup-form", "/api/auth/signup");

  $("#logout-button").addEventListener("click", async () => {
    const version = state.sessionVersion;
    try { await api("/api/auth/logout", { method: "POST", body: {} }, version); }
    catch (error) { if (error instanceof StaleSessionError) return; /* local logout still clears UI */ }
    if (version === state.sessionVersion) showAuth();
  });
  $("#refresh-button").addEventListener("click", () => loadAll().catch((error) => toastError(error)));
  ["#task-list-filter", "#task-sort", "#task-overdue"].forEach((selector) => {
    $(selector).addEventListener("change", () => loadTasks().catch((error) => toastError(error)));
  });
  $("#task-list-filter").addEventListener("input", () => loadTasks().catch((error) => toastError(error)));
  $("#follow-up-button").addEventListener("click", () => loadFollowUp().catch((error) => toastError(error)));
  $("#undo-deleted-button").addEventListener("click", async () => {
    if (!state.lastDeletedTask) return;
    try {
      await api(`/api/tasks/${encodeURIComponent(state.lastDeletedTask)}/undo`, { method: "POST", body: {} });
      state.lastDeletedTask = null;
      $("#undo-deleted-button").hidden = true;
      await loadAll();
      toast("تمت استعادة المهمة المحذوفة");
    } catch (error) { toastError(error); }
  });

  $("#conversation-enabled").addEventListener("change", async (event) => {
    const checkbox = event.currentTarget;
    const enabled = checkbox.checked;
    const version = state.sessionVersion;
    try {
      await api("/api/conversation/preferences", { method: "PATCH", body: { enabled, max_turns: 20 } });
      if (version !== state.sessionVersion) return;
      await loadConversation();
      if (version !== state.sessionVersion) return;
      toast(enabled ? "تم تفعيل حفظ سياق المحادثة محلياً" : "تم إيقاف حفظ سياق جديد؛ المحفوظ يبقى حتى حذفه");
    } catch (error) {
      if (version !== state.sessionVersion) return;
      checkbox.checked = !enabled;
      toastError(error);
    }
  });
  const modelPrivacyChanged = async () => {
    const version = state.sessionVersion;
    try {
      await saveModelPrivacy($("#model-privacy-opt-in").checked);
      if (version !== state.sessionVersion) return;
      toast($("#model-privacy-opt-in").checked
        ? "تم تفعيل النموذج الحي بموافقتك"
        : "تم إطفاء النموذج الحي؛ كل شي محلي");
    } catch (error) {
      if (version !== state.sessionVersion) return;
      toastError(error);
      loadModelPrivacy().catch(() => {});
    }
  };
  $("#model-privacy-opt-in").addEventListener("change", modelPrivacyChanged);
  $("#model-privacy-sensitive").addEventListener("change", modelPrivacyChanged);
  $("#model-privacy-resend").addEventListener("change", modelPrivacyChanged);
  $("#model-privacy-revoke").addEventListener("click", async () => {
    if (!window.confirm("إلغاء موافقة النموذج الحي؟ بيضل الوضع المحلي شغال.")) return;
    $("#model-privacy-opt-in").checked = false;
    await modelPrivacyChanged();
  });

  $("#clear-conversation").addEventListener("click", async () => {
    if (!window.confirm("هل تريد حذف سياق المحادثة المحفوظ لهذا المستخدم؟")) return;
    const version = state.sessionVersion;
    let clearVersion;
    try {
      await api("/api/conversation", { method: "DELETE" });
      if (version !== state.sessionVersion) return;
      // Start a new history generation before reloading: any restore
      // response started before this clear is now stale and cannot
      // repaint the cleared rows/status in this same session.
      state.conversationVersion += 1;
      clearVersion = state.conversationVersion;
      // Remove only the restored saved-history rows; current unsaved
      // in-session messages stay visible.
      $$('#chat-log [data-restored="true"]').forEach((node) => node.remove());
      await loadConversation();
      if (version !== state.sessionVersion ||
          clearVersion !== state.conversationVersion) return;
      toast("تم حذف سياق المحادثة المحلي");
    } catch (error) {
      if (version !== state.sessionVersion ||
          (clearVersion !== undefined &&
           clearVersion !== state.conversationVersion)) return;
      toastError(error);
    }
  });

  const chatInput = $("#chat-input");
  const resizeChatInput = () => {
    chatInput.style.height = "auto";
    chatInput.style.height = `${Math.min(chatInput.scrollHeight, 160)}px`;
  };
  chatInput.addEventListener("input", resizeChatInput);
  chatInput.addEventListener("keydown", (event) => {
    // Enter sends; Shift+Enter inserts a newline. IME composition
    // (event.isComposing / keyCode 229) must never trigger a send.
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      $("#chat-form").requestSubmit();
    }
  });

  $("#chat-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const input = $("#chat-input");
    const text = input.value.trim();
    if (!text || state.chatSending) return;
    const version = state.sessionVersion;
    state.chatSending = true;
    const button = $("button[type=submit]", form);
    button.disabled = true;
    form.setAttribute("aria-busy", "true");
    appendMessage(text, "user");
    input.value = "";
    resizeChatInput();
    const pending = appendMessage("عم فكّر…", "assistant pending");
    try {
      let data;
      try {
        data = await api("/api/chat", { method: "POST", body: { text } });
      } catch (error) {
        // A failure from a previous account must not restore its draft,
        // paint an error, or toast into the current account's page.
        if (version !== state.sessionVersion) return;
        pending.remove();
        // Never lose the draft on failure: restore it unless the user has
        // already typed something new while waiting.
        if (!input.value) { input.value = text; resizeChatInput(); }
        appendMessage(error.message, "assistant");
        toastError(error);
        return;
      }
      if (version !== state.sessionVersion) return;
      pending.remove();
      appendMessage(data.text, "assistant");
      // Send success is separate from the post-send refresh: a refresh
      // failure never restores the sent text as a draft or paints a
      // send error for a message that was actually delivered.
      try {
        await Promise.all([loadMemories(), loadConversation(), loadGoals(), loadTasks(), loadAudit()]);
      } catch {
        if (version === state.sessionVersion) {
          toast("انبعتت الرسالة، بس تحديث القوائم فشل", true);
        }
      }
    } finally {
      // Only the session that started the send resets its pending
      // state; a stale finally must not unlock the new account's form.
      if (version === state.sessionVersion) {
        state.chatSending = false;
        button.disabled = false;
        form.removeAttribute("aria-busy");
      }
    }
  });

  $("#memory-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    try {
      await api("/api/memories", { method: "POST", body: {
        ...values,
        person: values.person || null,
        source_turn: values.source_turn || null,
        consent: values.consent === "on",
      } });
      form.reset();
      $("#memory-form [name=source]").value = "user";
      $("#memory-form [name=category]").value = "fact";
      $("#memory-form [name=origin]").value = "stated";
      $("#memory-form [name=consent]").checked = true;
      await Promise.all([loadMemories(), loadAudit()]);
      toast("تم حفظ الذاكرة");
    } catch (error) { toastError(error); }
  });

  $("#goal-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    try {
      await api("/api/goals", { method: "POST", body: {
        title: values.title,
        description: values.description || "",
        target_at: values.target_at ? new Date(values.target_at).toISOString() : null,
      } });
      form.reset();
      await Promise.all([loadGoals(), loadAudit()]);
      toast("تم حفظ الهدف");
    } catch (error) { toastError(error); }
  });

  $("#task-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    const date = new Date(values.due_at);
    if (Number.isNaN(date.getTime())) return toast("اختر موعداً صحيحاً", true);
    let repeatMinutes = Number(values.repeat_minutes || 0);
    const recurrence = values.recurrence || null;
    if (recurrence === "daily" && repeatMinutes === 0) repeatMinutes = 1440;
    if (recurrence === "weekly" && repeatMinutes === 0) repeatMinutes = 10080;
    try {
      await api("/api/tasks", { method: "POST", body: {
        title: values.title,
        due_at: date.toISOString(),
        repeat_minutes: repeatMinutes,
        recurrence,
        timezone: values.timezone,
        list_name: values.list_name || "personal",
        priority: Number(values.priority || 0),
        idempotency_key: values.idempotency_key || null,
      } });
      form.reset();
      await Promise.all([loadTasks(), loadFollowUp(), loadAudit()]);
      toast("تمت إضافة المهمة");
    } catch (error) { toastError(error); }
  });

  $("#briefing-button").addEventListener("click", async () => {
    const button = $("#briefing-button");
    button.disabled = true;
    try {
      const scenario = $("#briefing-scenario").value;
      const data = await api("/api/briefing", { method: "POST", body: { scenario } });
      renderBriefing(data);
      await loadAudit();
      toast("تم إنشاء ملخص تجريبي مع تسمية الحدود");
    } catch (error) { toastError(error); } finally { button.disabled = false; }
  });

  $("#proactive-brief-button").addEventListener("click", async () => {
    const button = $("#proactive-brief-button");
    button.disabled = true;
    try {
      const data = await api("/api/briefs/proactive", { method: "POST", body: {} });
      renderBriefing(data);
      await loadAudit();
      toast("تم إنشاء ملخصك الشخصي المحلي");
    } catch (error) { toastError(error); } finally { button.disabled = false; }
  });

  $("#brief-schedule-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    try {
      await api("/api/briefs/schedule", { method: "PATCH", body: {
        enabled: form.elements.enabled.checked,
        interval_minutes: Number(form.elements.interval_minutes.value),
        next_at: null,
      } });
      await loadBriefSchedule();
      toast("تم حفظ الجدولة المحلية");
    } catch (error) { toastError(error); }
  });
  $("#claim-briefs-button").addEventListener("click", async () => {
    try {
      const data = await api("/api/briefs/claim", { method: "POST", body: {} });
      if (data.items.length) {
        renderBriefing(data.items[0].brief);
        toast(`تم طلب ${data.items.length} ملخص محلي`);
      } else if (data.deferred.length) {
        toast(`تم تأجيل الملخص حتى ${formatDate(data.deferred[0].deliver_at)}`);
      } else {
        toast("لا توجد ملخصات مستحقة");
      }
      await Promise.all([loadBriefSchedule(), loadAudit()]);
    } catch (error) { toastError(error); }
  });
  $("#clear-brief-outbox-button").addEventListener("click", async () => {
    if (!window.confirm("هل تريد حذف سجل الملخصات المحلية؟")) return;
    try {
      await api("/api/briefs/outbox", { method: "DELETE" });
      await loadBriefSchedule();
      toast("تم حذف سجل الملخصات");
    } catch (error) { toastError(error); }
  });

  $("#claim-button").addEventListener("click", async () => {
    try {
      const data = await api("/api/reminders/claim", { method: "POST", body: {} });
      const deferred = data.deferred?.length || 0;
      if (deferred) {
        toast(`تم تأجيل ${deferred} تذكير حتى ${formatDate(data.deferred[0].deliver_at)}`);
      } else {
        toast(data.notifications.length ? `وصل ${data.notifications.length} إشعار محلي` : "لا توجد تذكيرات مستحقة");
      }
      await Promise.all([loadTasks(), loadNotifications(), loadNotificationPreferences(), loadAudit()]);
    } catch (error) { toastError(error); }
  });

  $("#notification-preferences-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    try {
      await api("/api/notification-preferences", {
        method: "POST",
        body: {
          timezone: values.timezone,
          quiet_enabled: form.elements.quiet_enabled.checked,
          quiet_start: values.quiet_start || null,
          quiet_end: values.quiet_end || null,
        },
      });
      await Promise.all([loadNotificationPreferences(), loadNotifications(), loadAudit()]);
      toast("تم حفظ تفضيلات الإشعارات");
    } catch (error) { toastError(error); }
  });

  $("#long-task-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    const steps = values.steps.split("\n").map((step) => step.trim()).filter(Boolean);
    let toolArguments = null;
    const toolStep = Number(values.tool_step || 0);
    if (values.tool_name) {
      try { toolArguments = JSON.parse(values.tool_arguments || "{}"); } catch { return toast("معاملات الأداة JSON غير صحيحة", true); }
      if (!toolArguments || Array.isArray(toolArguments) || typeof toolArguments !== "object") return toast("معاملات الأداة يجب أن تكون كائناً", true);
      if (!Number.isInteger(toolStep) || toolStep < 0 || toolStep >= steps.length) return toast("رقم خطوة الأداة غير صحيح", true);
    }
    const version = state.sessionVersion;
    try {
      const created = await api("/api/long-tasks", { method: "POST", body: { title: values.title, steps } }, version);
      if (values.tool_name) {
        await api(`/api/long-tasks/${encodeURIComponent(created.item.id)}/tools`, { method: "POST", body: {
          step_index: toolStep, tool: values.tool_name, arguments: toolArguments,
        } }, version);
      }
      form.reset();
      $("#long-task-form [name=steps]").value = "تحضير البيانات\nتنفيذ خطوة محاكاة\nمراجعة النتيجة";
      $("#long-task-form [name=tool_step]").value = "0";
      $("#long-task-form [name=tool_name]").value = "";
      $("#long-task-form [name=tool_arguments]").value = '{"query":"اللغة"}';
      await Promise.all([loadLongTasks(), loadAudit()]);
      toast("تمت إضافة المهمة الطويلة" + (values.tool_name ? " وأداة القراءة" : ""));
    } catch (error) { toastError(error); }
  });

  $("#tool-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    let args;
    try { args = JSON.parse(values.arguments); } catch { return toast("معاملات الأداة JSON غير صحيحة", true); }
    if (!args || Array.isArray(args) || typeof args !== "object") return toast("معاملات الأداة يجب أن تكون كائناً", true);
    try {
      const data = await api("/api/tools/execute", { method: "POST", body: {
        tool: values.tool, arguments: args, approval_id: values.approval_id || null,
      } });
      const output = $("#tool-output");
      output.replaceChildren(element("pre", "item", JSON.stringify(data, null, 2)));
      $("#tool-output pre").style.whiteSpace = "pre-wrap";
      if (data.approval_required) {
        $("#tool-approval-id").value = data.approval.id;
        await loadApprovals();
        toast("تم إنشاء بطاقة موافقة؛ اعتمدها ثم أعد تنفيذ الأداة");
      } else {
        $("#tool-approval-id").value = "";
        await Promise.all([loadTasks(), loadGoals(), loadApprovals(), loadAudit()]);
        toast("تم تنفيذ الأداة محلياً");
      }
    } catch (error) { toastError(error); }
  });

  $("#approval-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    let payload;
    try { payload = JSON.parse(values.payload); } catch { return toast("الحمولة JSON غير صحيحة", true); }
    if (!payload || Array.isArray(payload) || typeof payload !== "object") return toast("الحمولة يجب أن تكون كائناً", true);
    try {
      await api("/api/approvals", { method: "POST", body: { action: values.action, payload } });
      await Promise.all([loadApprovals(), loadAudit()]);
      toast("تم إنشاء بطاقة الموافقة");
    } catch (error) { toastError(error); }
  });

  $("#file-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const version = state.sessionVersion;
    try {
      const values = formValues(form);
      const selected = values.upload instanceof File && values.upload.name ? values.upload : null;
      delete values.upload;
      if (selected) {
        values.name = selected.name;
        values.mime = selected.type || "application/octet-stream";
        values.content = await fileAsBase64(selected);
        values.content_encoding = "base64";
      } else {
        values.content_encoding = "utf8";
      }
      const created = await api("/api/files", { method: "POST", body: values }, version);
      const overview = created.overview || {};
      const counts = [overview.page_count, overview.sheet_count, overview.paragraph_count]
        .filter((value) => value !== undefined).join(" · ");
      form.reset();
      $("#file-form [name=mime]").value = "text/plain";
      await Promise.all([loadFiles(), loadAudit()]);
      toast(`تمت إضافة الملف الآمن${counts ? ` · ${counts}` : ""}`);
    } catch (error) { toastError(error); }
  });

  $("#file-search-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const query = $("#file-search-form [name=q]").value.trim();
    if (!query) return;
    try {
      const data = await api(`/api/search?q=${encodeURIComponent(query)}`);
      const fileResults = data.results.filter((row) => row.source === "file");
      const output = $("#file-search-results");
      output.replaceChildren(...fileResults.map((row) => {
        const card = element("div", "item");
        card.append(
          element("div", "item-title", row.title),
          element("div", "item-meta", `${row.citation || "file"} · ${row.permission_scope || "owner_only"}`),
          element("p", "", row.snippet),
        );
        return card;
      }));
      if (!fileResults.length) emptyList(output, "لا توجد نتائج داخل ملفاتك.");
    } catch (error) { toastError(error); }
  });

  $("#restore-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = formValues(form);
    let data;
    try { data = JSON.parse(values.data); } catch { return toast("نسخة الاحتياطي JSON غير صحيحة", true); }
    if (!values.confirm) return toast("يلزم تأكيد الاستبدال", true);
    const session = state.sessionVersion;
    try {
      await api("/api/restore", { method: "POST", body: { data, confirm: true } });
      if (session !== state.sessionVersion) return;
      form.reset();
      await loadAll();
      toast("تمت استعادة البيانات لهذا المستخدم فقط");
    } catch (error) { toastError(error); }
  });
}

function registerWorker() {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("./sw.js").catch(() => {
    // The app remains fully usable without offline caching.
  });
}

bindForms();
registerWorker();
initAuth();
