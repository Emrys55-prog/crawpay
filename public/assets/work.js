// Payments, merchant clients and their webhooks.
import { api, ask, button, can, confirmThen, el, facts, form, input, money, notice, pager, secretBox, state, table, when } from "./core.js";

const reload = () => window.dispatchEvent(new Event("refresh"));
const STATUSES = ["PENDING", "SUCCESS", "FAILED", "CANCELLED", "TIMEOUT"];
const filters = { page: 1 };

function query(extra = {}) {
  return new URLSearchParams(Object.entries({ ...filters, ...extra }).filter(([, v]) => v !== "" && v !== undefined)).toString();
}

async function prompt(clients) {
  // One key per dialog: pressing Send twice cannot prompt the customer twice.
  const key = crypto.randomUUID();
  await ask("Send an M-Pesa prompt", [
    { name: "client_id", label: "Client", options: clients.filter((c) => c.status === "active").map((c) => [c.id, c.name]), required: true },
    { name: "phone", label: "Customer phone", type: "tel", required: true },
    { name: "amount", label: "Amount in whole shillings", type: "number", required: true },
    { name: "reference", label: "Your reference (DASH- is added)", required: true, maxlength: 95 },
  ], "Send prompt", async (v) => {
    v.client_id = Number(v.client_id);
    await api("POST", "/transactions", v, { headers: { "Idempotency-Key": key } });
  });
  notice("Prompt sent. The customer has not paid yet; refresh to see the result.");
  reload();
}

async function download() {
  const response = await api("GET", "/transactions/export?" + query({ page: "" }), undefined, { raw: true });
  const link = el("a", { href: URL.createObjectURL(await response.blob()), download: "payments.csv" });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export async function payments() {
  const [data, clients] = await Promise.all([api("GET", "/transactions?" + query()), api("GET", "/transactions/clients")]);
  const search = form([
    { name: "status", label: "Status", options: [["", "Any"], ...STATUSES.map((s) => [s, s])], value: filters.status || "" },
    { name: "client_id", label: "Client", options: [["", "Any"], ...clients.map((c) => [c.id, c.name])], value: filters.client_id || "" },
    { name: "date_from", label: "From", type: "date", value: filters.date_from },
    { name: "date_to", label: "To", type: "date", value: filters.date_to },
    { name: "q", label: "Receipt, reference or ID", value: filters.q, maxlength: 100 },
    { name: "newest", label: "Order", options: [["true", "Newest first"], ["false", "Oldest first"]], value: filters.newest || "true" },
  ], "Search", async (v) => {
    Object.assign(filters, { status: "", client_id: "", date_from: "", date_to: "", q: "" }, v, { page: 1 });
    reload();
  });
  search.classList.add("row");
  return [el("h1", {}, "Payments"),
    el("div", { class: "row" }, can("payments.initiate") && button("Send a prompt", () => prompt(clients), ""),
      can("transactions.export") && button("Export CSV", download)),
    search,
    table(["When", "Client", "Reference", "Phone", "Amount", "Status", "Receipt"], data.items.map((t) => [
      can("transactions.view_details") ? el("a", { href: "#payments/" + t.id }, when(t.created_at)) : when(t.created_at),
      t.client, t.merchant_reference, t.phone, money(t.amount), t.status, t.receipt_number || ""]),
    "No payments match. Clear a filter or send a prompt."),
    pager(data, (page) => { filters.page = page; reload(); })];
}

export async function payment(id) {
  const t = await api("GET", "/transactions/" + id);
  return [el("p", {}, el("a", { href: "#payments" }, "All payments")), el("h1", {}, money(t.amount) + " " + t.status),
    facts([["ID", t.id], ["Client", t.client], ["Merchant reference", t.merchant_reference],
      ["Account reference", t.account_reference], ["Phone", t.phone], ["Receipt", t.receipt_number],
      ["Request", t.request_status], ["Outcome", t.outcome_reason], ["Result code", t.result_code],
      ["Safaricom said", t.result_description || t.error_message], ["Checkout request", t.checkout_request_id],
      ["Started", when(t.created_at)], ["Confirmed", when(t.confirmed_at)], ["Last changed", when(t.updated_at)]])];
}

export async function clients() {
  const data = await api("GET", "/clients?per_page=100");
  const created = el("div");
  const add = () => ask("New client", [{ name: "name", label: "Name", required: true, maxlength: 150 },
    { name: "website_url", label: "Website (optional)", maxlength: 255 }], "Create client", async (v) => {
    const c = await api("POST", "/clients", { ...v, environment: state.me.environment });
    created.replaceChildren(el("p", {}, "Key ID: ", el("code", {}, c.api_key_id)), secretBox("API secret", c.api_secret));
  });
  return [el("h1", {}, "Clients"), el("div", { class: "row" }, can("clients.create") && button("New client", add, "")), created,
    table(["Name", "Key ID", "Status", "Last used"], data.items.map((c) => [
      el("a", { href: "#clients/" + c.id }, c.name), el("code", {}, c.api_key_id), c.status, when(c.last_used_at) || "Never"]),
    "No clients yet. Create one to get an API key.")];
}

export async function client(id) {
  const [c, hook] = await Promise.all([api("GET", "/clients/" + id), api("GET", `/clients/${id}/webhook`)]);
  const base = "/clients/" + id;
  const shown = el("div");
  const act = (label, question, path, body, style) => button(label, async () => {
    await confirmThen(question, label, () => api("POST", base + path, body));
    reload();
  }, style);
  const rotate = (path, what) => button("New " + what, async () => {
    const result = await ask("New " + what, [{ name: "keep", label: "The old one", options:
      [["yes", "Keeps working for 24 hours"], ["no", "Stops now"]] }], "Create it",
    (v) => api("POST", base + path, { keep_old_secret: v.keep === "yes" }));
    shown.replaceChildren(secretBox("New " + what, result.api_secret || result.signing_secret));
  });
  const edit = () => ask("Edit client", [{ name: "name", label: "Name", value: c.name, required: true },
    { name: "website_url", label: "Website", value: c.website_url }], "Save", (v) => api("PATCH", base, v)).then(reload);
  const setAddress = () => ask("Webhook address", [{ name: "url", label: "Address", type: "url", required: true,
    value: hook && hook.url, maxlength: 500 }], "Save and turn on", async (v) => {
    const saved = await api("PUT", base + "/webhook", v);
    if (saved.signing_secret) notice("Copy this signing secret now, it is not shown again: " + saved.signing_secret);
  }).then(reload);
  const nodes = [el("p", {}, el("a", { href: "#clients" }, "All clients")), el("h1", {}, c.name),
    facts([["Key ID", c.api_key_id], ["Status", c.status], ["Website", c.website_url], ["Secret changed", when(c.credentials_rotated_at)],
      ["Old secret works until", when(c.old_secret_expires_at)], ["Last used", when(c.last_used_at)]]),
    el("div", { class: "row" },
      can("clients.update") && button("Edit", edit),
      can("clients.update") && (c.status === "active" ? act("Disable", "Disable this client?", "/disable", undefined, "danger")
        : act("Enable", "Enable this client?", "/enable")),
      can("clients.revoke_credentials") && rotate("/rotate-secret", "API secret"),
      can("clients.revoke_credentials") && c.old_secret_expires_at && act("Stop old secret", "Stop the old secret now?", "/revoke-old-secret", undefined, "danger")),
    shown, el("h2", {}, "Webhook")];
  if (!hook) {
    nodes.push(el("p", { class: "muted" }, "No address yet. Set one to be told when payments finish."),
      can("clients.update") ? button("Set address", setAddress, "") : "");
    return nodes;
  }
  nodes.push(facts([["Address", hook.url], ["State", hook.is_active ? "On" : "Off"], ["Why it is off", hook.disabled_reason],
    ["Old secret works until", when(hook.old_secret_expires_at)]]),
  can("clients.update") && el("div", { class: "row" }, button("Change address", setAddress),
    hook.is_active ? act("Turn off", "Turn the webhook off?", "/webhook/disable", undefined, "danger")
      : act("Turn on", "Turn the webhook on?", "/webhook/enable"),
    rotate("/webhook/rotate-secret", "signing secret"),
    hook.old_secret_expires_at && act("Stop old signing secret", "Stop the old signing secret now?", "/webhook/revoke-old-secret", undefined, "danger"),
    hook.is_active && button("Send test", async () => { await api("POST", base + "/webhook/test"); reload(); })),
  await deliveries(base));
  return nodes;
}

async function deliveries(base) {
  const box = el("div");
  let status = "", page = 1;
  const detail = async (d) => {
    const full = await api("GET", `${base}/webhook/deliveries/${d.id}`);
    notice(`${full.event}: ${full.status}\n\nSent body: ${full.payload}\n\nAttempts: ` + (full.history.map((a) =>
      `${when(a.created_at)} ${a.result} ${a.http_status || ""} ${a.duration_ms} ms`).join("; ") || "none yet"));
  };
  const draw = async () => {
    const data = await api("GET", `${base}/webhook/deliveries?page=${page}` + (status ? "&status=" + status : ""));
    const select = input({ name: "status", label: "Delivery status", value: status,
      options: [["", "Any"], ...["PENDING", "DELIVERED", "FAILED", "EXHAUSTED"].map((s) => [s, s])] });
    select.addEventListener("change", (e) => { status = e.target.value; page = 1; draw().catch((x) => notice(x.message)); });
    box.replaceChildren(select, table(["Event", "Status", "Tries", "Last answer", "Created", ""], data.items.map((d) => [
      button(d.event, () => detail(d)), d.status, d.attempts, d.last_http_status || d.last_error || "", when(d.created_at),
      can("clients.update") && ["DELIVERED", "EXHAUSTED"].includes(d.status)
        ? button("Resend", async () => { await api("POST", `${base}/webhook/deliveries/${d.id}/resend`); await draw(); }) : ""]),
    "Nothing has been sent yet."), pager(data, (n) => { page = n; draw().catch((x) => notice(x.message)); }));
  };
  await draw();
  return box;
}
