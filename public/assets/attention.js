import { api, button, can, el, money, showToast, when } from "./core.js?v=d3-3";

export function updateAttentionCount(data) {
  const total = data.counts.unknown + data.counts.overdue + (data.failed_webhooks || 0);
  document.querySelectorAll(".attention-nav-count").forEach((badge) => {
    badge.hidden = !total;
    badge.textContent = total > 99 ? "99+" : String(total);
    badge.setAttribute("aria-label", total + " items need attention");
  });
}

function age(value) {
  const minutes = Math.max(0, Math.floor((Date.now() - new Date(value).getTime()) / 60000));
  if (!Number.isFinite(minutes)) return when(value);
  if (minutes < 1) return "Less than a minute";
  if (minutes < 60) return minutes + " min";
  if (minutes < 1440) return Math.floor(minutes / 60) + " hr";
  return Math.floor(minutes / 1440) + " days";
}

function summary(label, count, tone, symbol, hint, category, select) {
  return el("button", { type: "button", class: "attention-summary attention-" + tone,
    "aria-pressed": "false", onclick: () => select(category) },
    el("span", { class: "attention-summary-label" }, el("span", { "aria-hidden": "true" }, symbol), label),
    el("strong", {}, count), el("small", {}, hint));
}

export async function deliveryDetails(delivery) {
  const base = `/clients/${delivery.client_id}/webhook/deliveries/${delivery.id}`;
  const data = await api("GET", base + "/inspect");
  const dialog = el("dialog", { class: "payment-detail-panel inspector-panel", "aria-labelledby": "attention-delivery-title",
    onclose: () => dialog.remove() });
  const copy = (text) => button("Copy", async () => {
    await navigator.clipboard.writeText(text);
    showToast({ variant: "success", title: "Copied" });
  });
  const code = (title, text) => el("section", { class: "payment-detail-card inspector-code" },
    el("div", { class: "detail-header-top" }, el("h3", {}, title), text && copy(text)),
    el("pre", {}, el("code", {}, text || "No response body was captured for this delivery.")));
  const fields = [["Client", delivery.client], ["Event", data.event], ["Attempts", data.attempts],
    ["HTTP status", data.last_http_status], ["Last error", data.last_error], ["Created", when(data.created_at)]];
  const history = data.history.length ? el("ul", { class: "detail-deliveries" }, ...data.history.map((a) =>
    el("li", {}, el("strong", {}, a.result), el("span", {}, [a.http_status && "HTTP " + a.http_status,
      a.duration_ms + " ms", when(a.created_at)].filter(Boolean).join(" · "))))) : el("p", { class: "muted" }, "No attempts recorded.");
  const retry = can("clients.update") && ["EXHAUSTED", "DELIVERED"].includes(data.status) &&
    button(data.status === "DELIVERED" ? "Resend delivery" : "Retry delivery", async () => {
    await api("POST", base + "/resend");
    dialog.close();
    showToast({ variant: "success", title: "Delivery queued", description: "The webhook worker will attempt delivery." });
    window.dispatchEvent(new Event("refresh"));
  }, "");
  dialog.append(el("div", { class: "payment-detail-header" },
    el("div", { class: "detail-header-top" }, el("span", { class: "muted" }, "Webhook inspector"),
      el("button", { type: "button", class: "detail-close plain", "aria-label": "Close inspector", onclick: () => dialog.close() }, "×")),
    el("h2", { id: "attention-delivery-title" }, data.event_id || "Delivery #" + data.id)),
  el("div", { class: "payment-detail-body" },
    el("section", { class: "payment-detail-card" }, el("h3", {}, "Delivery metadata"),
      el("dl", { class: "payment-detail-facts" }, ...fields.filter(([, v]) => v !== null && v !== undefined)
        .map(([label, value]) => el("div", { class: "payment-detail-row" }, el("dt", {}, label), el("dd", {}, value)))),
      el("p", { class: "muted" }, data.signature_header + ": signed value not retained"),
      el("a", { href: "#clients/" + delivery.client_id, onclick: () => dialog.close() }, "Open client settings")),
    code("Request payload", data.payload), code("Last endpoint response", data.response),
    el("section", { class: "payment-detail-card" }, el("h3", {}, "Attempt history"), history)),
  el("div", { class: "inspector-footer" }, button("Close", () => dialog.close()), retry));
  document.body.append(dialog);
  dialog.showModal();
}

let activeFilter = null;

export async function attention() {
  const data = await api("GET", "/transactions/attention");
  if (activeFilter === "webhook" && data.failed_webhooks === null) activeFilter = null;
  updateAttentionCount(data);
  const list = el("section", { class: "attention-section" });
  const cards = [];
  const refresh = () => window.dispatchEvent(new Event("refresh"));
  const select = (category) => {
    activeFilter = activeFilter === category ? null : category;
    renderList();
  };
  cards.push(summary("Unknown", data.counts.unknown, "warning", "⚠", "Outcome unconfirmed", "unknown", select),
    summary("Overdue", data.counts.overdue, "gold", "◷", "Pending past 10 minutes", "overdue", select));
  if (data.failed_webhooks !== null) cards.push(summary("Failed webhooks", data.failed_webhooks, "danger", "✕",
    "Delivery attempts exhausted", "webhook", select));
  const clearFilter = button("Show all", () => { activeFilter = null; renderList(); });
  const clear = el("section", { class: "attention-clear" }, el("span", { "aria-hidden": "true" }, "✓"),
    el("div", {}, el("h2", {}, "All clear"), el("p", {}, data.failed_webhooks === null
      ? "No payments currently need attention." : "No payments or webhook deliveries currently need attention.")));
  const items = [];
  for (const p of data.payments) {
    const category = p.attention_reason;
    const actions = [];
    if (can("transactions.view_details")) actions.push(el("a", { href: "#payments/" + p.id }, "View payment"));
    if (p.can_requery && can("payments.initiate") && can("transactions.view_details")) {
      actions.push(button("Request requery", async () => {
        const result = await api("POST", "/transactions/" + p.id + "/requery");
        showToast({ title: result.already_scheduled ? "Requery already scheduled" : "Requery queued",
          description: "The payment worker will check the outcome." });
        refresh();
      }));
    }
    items.push({ category, node: el("div", { class: "exception-row" },
      el("div", { class: "exception-main" }, el("div", { class: "exception-heading" },
        el("span", { class: "attention-issue " + (category === "unknown" ? "issue-warning" : "issue-gold") },
          category === "unknown" ? "⚠ Unknown" : "◷ Overdue"),
        el("strong", {}, p.merchant_reference || "#" + p.id), el("span", {}, money(p.amount))),
      el("p", { class: "muted" }, p.client + " · " + p.phone + " · " + age(p.created_at) +
        (category === "unknown" ? " · Do not resend" : " · Confirmation pending"))),
      el("div", { class: "exception-actions" }, ...actions)) });
  }
  for (const d of data.webhook_deliveries) {
    items.push({ category: "webhook", node: el("div", { class: "exception-row" },
      el("div", { class: "exception-main" }, el("div", { class: "exception-heading" },
        el("span", { class: "attention-issue issue-danger" }, "✕ Failed webhook"), el("strong", {}, d.event)),
        el("p", { class: "muted" }, d.client + " · " + d.attempts + " attempts · " + age(d.created_at))),
      el("div", { class: "exception-actions" }, button("Inspect delivery", () => deliveryDetails(d)))) });
  }
  function renderList() {
    cards.forEach((card, i) => card.setAttribute("aria-pressed", String(
      ["unknown", "overdue", "webhook"][i] === activeFilter)));
    clearFilter.hidden = !activeFilter;
    const visible = items.filter((item) => !activeFilter || item.category === activeFilter);
    const total = activeFilter === "unknown" ? data.counts.unknown : activeFilter === "overdue" ? data.counts.overdue
      : activeFilter === "webhook" ? data.failed_webhooks : data.counts.unknown + data.counts.overdue + (data.failed_webhooks || 0);
    list.replaceChildren(el("div", { class: "attention-list-header" }, el("h2", {}, "Actionable items"),
      el("span", { class: "muted" }, visible.length + (visible.length === 1 ? " item" : " items"))),
      ...(visible.length ? visible.map((item) => item.node) : [el("p", { class: "muted attention-empty-section" },
        "No items in this category.")]),
      ...(total > visible.length ? [el("p", { class: "muted attention-empty-section" },
        "Showing " + visible.length + " of " + total + " items. The list is limited to the oldest 100 per type.")] : []));
  }
  renderList();
  const allClear = !data.counts.unknown && !data.counts.overdue && !data.failed_webhooks;
  return [el("h1", {}, "Needs attention"), el("p", { class: "attention-subtitle muted" },
    "Review payments and webhook deliveries that need a closer look."),
    el("div", { class: "attention-summaries", role: "group", "aria-label": "Filter by issue" }, ...cards),
    el("div", { class: "attention-filter-actions" }, clearFilter), allClear ? clear : list];
}
