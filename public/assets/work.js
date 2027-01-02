// Payments, merchant clients and their webhooks.
import { api, ask, button, can, confirmThen, el, facts, form, input, money, notice, pager, paymentStatus, showToast, state, table, when } from "./core.js?v=d3-3";
import { deliveryDetails } from "./attention.js?v=d3-3";

const reload = () => window.dispatchEvent(new Event("refresh"));
const STATUSES = ["PENDING", "SUCCESS", "FAILED", "CANCELLED", "TIMEOUT"];
const filters = { page: 1 };

function query(extra = {}) {
  return new URLSearchParams(Object.entries({ ...filters, ...extra }).filter(([, v]) => v !== "" && v !== undefined)).toString();
}

async function prompt(clients) {
  // One key per dialog prevents duplicate prompts on retry.
  const key = crypto.randomUUID();
  const box = el("dialog", { class: "mpesa-dialog", "aria-labelledby": "mpesa-title", onclose: () => box.remove() });
  const close = el("button", { type: "button", class: "mpesa-close", "aria-label": "Close", onclick: () => box.close() }, "×");
  const content = form([
    { name: "client_id", label: "Client", options: clients.filter((c) => c.status === "active").map((c) => [c.id, c.name]), required: true },
    { name: "phone", label: "Customer phone", type: "tel", required: true },
    { name: "amount", label: "Amount", type: "number", min: 1, max: 250000, required: true },
    { name: "reference", label: "Your reference", required: true, maxlength: 95 },
  ], "Send prompt", async (v) => {
    const phone = normaliseLocalPhone(v.phone);
    if (!/^[17]\d{8}$/.test(phone)) throw new Error("Enter a valid Kenyan mobile number.");
    v.phone = "254" + phone;
    v.client_id = Number(v.client_id);
    await api("POST", "/transactions", v, { headers: { "Idempotency-Key": key } });
    box.close();
    showToast({ title: "STK prompt sent", description: "The customer has not paid yet. Refresh to see the result." });
    reload();
  }, [el("button", { type: "button", class: "plain", onclick: () => box.close() }, "Cancel")]);
  content.classList.add("mpesa-form");
  if (!clients.some((c) => c.status === "active")) {
    content.querySelector('button[type="submit"]').disabled = true;
    content.querySelector(".row").before(el("p", { class: "muted" }, "An active client is required to send a prompt."));
  }
  const phone = content.elements.phone;
  phone.addEventListener("input", () => {
    const value = phone.value.replace(/[\s()-]/g, "");
    if (/^(?:\+?254|0)[17]\d{8}$/.test(value)) phone.value = normaliseLocalPhone(value);
  });
  phone.autocomplete = "tel-national";
  phone.inputMode = "tel";
  content.elements.amount.step = "1";
  for (const [name, prefix, placeholder] of [["phone", "+254", "7XX XXX XXX"], ["amount", "KSh", "1,000"], ["reference", "DASH-", "INV-1042"]]) {
    const control = content.elements[name];
    control.placeholder = placeholder;
    const group = el("span", { class: "mpesa-input-group" });
    control.replaceWith(group);
    group.append(el("span", { class: "mpesa-prefix", "aria-hidden": "true" }, prefix), control);
  }
  if (state.me.environment === "sandbox") {
    content.querySelector(".row").before(el("p", { class: "mpesa-sandbox-note" }, "Test STK push · Check the selected client’s sandbox configuration before sending."));
  }
  box.append(el("div", { class: "mpesa-header" }, el("div", {}, el("h2", { id: "mpesa-title" }, "Send an M-Pesa prompt"),
    el("p", { class: "muted" }, "Trigger an STK push to your customer’s phone.")), close), content);
  document.body.append(box);
  box.showModal();
}

function normaliseLocalPhone(value) {
  return value.replace(/[\s()-]/g, "").replace(/^(?:\+?254|0)/, "");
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
  search.classList.add("payment-filters");
  const filtered = ["status", "client_id", "date_from", "date_to", "q"].some((key) => filters[key]);
  const clear = () => {
    for (const key of ["status", "client_id", "date_from", "date_to", "q"]) delete filters[key];
    filters.page = 1;
    reload();
  };
  const headings = ["Receipt / ID", "Customer", "Amount", "Status", "Date"];
  const rows = data.items.map((t) => {
    const id = t.receipt_number || "#" + t.id;
    return el("tr", {},
      el("td", {}, can("transactions.view_details") ? el("a", { href: "#payments/" + t.id }, id) : id,
        el("small", { class: "payment-secondary" }, t.merchant_reference)),
      el("td", {}, t.phone, el("small", { class: "payment-secondary" }, t.client)),
      el("td", { class: "num" }, money(t.amount)), el("td", {}, paymentStatus(t.status)), el("td", {}, when(t.created_at)));
  });
  if (!rows.length) {
    const empty = el("div", { class: "payments-empty" },
      el("span", { class: "payment-empty-icon", "aria-hidden": "true" }, el("span", { class: "icon icon-receipt-text" })),
      el("h2", {}, filtered ? "No matching payments" : "No payments yet"),
      el("p", { class: "muted" }, filtered ? "Try changing or clearing your filters." : "Payments will appear here when a customer completes a prompt."),
      filtered ? button("Clear filters", clear) : can("payments.initiate") && button(state.me.environment === "sandbox" ? "Send a test prompt" : "Send a prompt", () => prompt(clients), ""));
    rows.push(el("tr", {}, el("td", { colSpan: headings.length, class: "payment-empty-cell" }, empty)));
  }
  const pages = Math.max(1, Math.ceil(data.total / data.per_page));
  const go = (page) => { filters.page = page; reload(); };
  const footer = el("div", { class: "payment-pagination" },
    el("span", { class: "muted" }, `${data.total} in total`),
    el("div", { class: "payment-page-controls" },
      el("span", { class: "muted" }, `Page ${data.page} of ${pages}`),
      el("button", { type: "button", class: "plain", disabled: data.page <= 1, onclick: () => go(data.page - 1) }, "Previous"),
      el("button", { type: "button", class: "plain", disabled: data.page >= pages, onclick: () => go(data.page + 1) }, "Next")));
  return [el("h1", {}, "Payments"),
    el("div", { class: "page-actions" }, can("payments.initiate") && button("Send a prompt", () => prompt(clients), ""),
      can("transactions.export") && button("Export CSV", download)),
    el("section", { class: "payments-card", "aria-label": "Payments list" }, search,
      el("div", { class: "payment-table-scroll" }, el("table", {},
        el("thead", {}, el("tr", {}, headings.map((h) => el("th", { scope: "col", class: h === "Amount" ? "num" : "" }, h)))),
        el("tbody", {}, rows))), footer)];
}

export async function payment(id, returnTo = "payments") {
  const t = await api("GET", "/transactions/" + id);
  const close = () => { location.hash = returnTo; };
  const unknown = t.status === "UNKNOWN" || (t.status === "PENDING" && t.request_status === "UNKNOWN");
  const card = (title, ...content) => el("section", { class: "payment-detail-card" }, el("h3", {}, title), ...content);
  const rows = (pairs) => {
    const list = el("dl", { class: "payment-detail-facts" });
    for (const [label, value, copy] of pairs) {
      if (value === null || value === undefined || value === "") continue;
      list.append(el("div", { class: "payment-detail-row" }, el("dt", {}, label),
        el("dd", {}, el("span", {}, value), copy && copyValue(String(value), "Copy", true))));
    }
    return list;
  };
  const timeline = [["Payment created", t.created_at]];
  if (t.confirmed_at) timeline.push(["Outcome confirmed", t.confirmed_at]);
  const events = el("ol", { class: "payment-event-list" }, ...timeline.filter(([, time]) => time).map(([label, time]) =>
    el("li", {}, el("span", { class: "payment-event-dot", "aria-hidden": "true" }),
      el("div", {}, el("strong", {}, label), el("time", { dateTime: time }, when(time))))));
  const panel = el("dialog", { class: "payment-detail-panel", "aria-labelledby": "payment-detail-title",
    oncancel: (event) => { event.preventDefault(); close(); } });
  const receipt = t.status === "SUCCESS" && el("a", { class: "detail-action", href: "/payment-receipt/" + id,
    target: "_blank", rel: "noopener" }, "Print receipt");
  panel.append(el("div", { class: "payment-detail-header" },
    el("div", { class: "detail-header-top" }, el("span", { class: "muted" }, "Payment details"),
      el("button", { type: "button", class: "detail-close plain", "aria-label": "Close payment details", onclick: close }, "×")),
    el("div", { class: "detail-amount-row" }, el("h2", { id: "payment-detail-title" }, money(t.amount)),
      paymentStatus(unknown ? "UNKNOWN" : t.status)),
    el("p", { class: "detail-reference" }, t.receipt_number || t.merchant_reference || "#" + t.id),
    el("div", { class: "detail-actions" }, receipt, button("Refresh", reload))));
  const body = el("div", { class: "payment-detail-body" });
  if (unknown || t.status === "FAILED" || t.status === "PENDING") {
    const message = unknown ? "The outcome is not yet known. Do not send this payment again."
      : t.status === "FAILED" ? (t.outcome_reason || "The payment failed. Review the details before trying again.")
        : "Confirmation is pending. Check the outcome before sending another payment.";
    body.append(el("div", { class: "detail-notice" + (t.status === "FAILED" && !unknown ? " detail-notice-danger" : ""), role: "note" }, message));
  }
  body.append(card("Payment information", rows([["Client", t.client], ["Customer phone", t.phone],
    ["Merchant reference", t.merchant_reference, true], ["Account reference", t.account_reference],
    ["Receipt", t.receipt_number, true], ["Outcome", t.outcome_reason]])), card("Timeline", events));
  if (can("clients.view")) {
    const webhook = card("Webhook deliveries", el("p", { class: "muted", role: "status" }, "Loading deliveries"));
    body.append(webhook);
    api("GET", `/transactions/${id}/deliveries`).then((items) => {
      const content = items.length ? el("ul", { class: "detail-deliveries" }, ...items.map((d) =>
        el("li", {}, el("strong", {}, d.event), el("span", {}, d.status + " · " + d.attempts + " attempts"))))
        : el("p", { class: "muted" }, "No webhook deliveries recorded for this payment.");
      webhook.replaceChildren(el("h3", {}, "Webhook deliveries"), content,
        el("a", { href: "#clients/" + t.client_id }, "Open client webhook settings"));
    }).catch(() => webhook.replaceChildren(el("h3", {}, "Webhook deliveries"),
      el("p", { class: "error" }, "Could not load deliveries. Refresh to try again.")));
  }
  body.append(el("details", { class: "payment-detail-card technical-details" }, el("summary", {}, "Technical details"),
    rows([["Payment ID", t.id, true], ["Request status", t.request_status], ["Result code", t.result_code],
      ["Provider message", t.result_description || t.error_message], ["Checkout request", t.checkout_request_id, true],
      ["Environment", t.environment], ["Last changed", when(t.updated_at)]])));
  panel.append(body);
  return panel;
}

function copyValue(value, label = "Copy", withIcon = false) {
  const content = () => withIcon ? [el("span", { class: "icon icon-copy", "aria-hidden": "true" }), label] : [label];
  const node = el("button", { type: "button", class: "plain credential-copy", onclick: async () => {
    try {
      await navigator.clipboard.writeText(value);
      node.textContent = "Copied!";
      showToast({ variant: "success", title: "Copied to clipboard" });
    } catch {
      node.textContent = "Copy failed";
      showToast({ variant: "error", title: "Copy failed", description: "Select and copy the value manually." });
    }
    setTimeout(() => { node.replaceChildren(...content()); }, 2000);
  } }, ...content());
  node.setAttribute("aria-live", "polite");
  return node;
}

function maskedKey(value) {
  const match = /^((?:sk|mk)_(?:test|live)_)/.exec(value);
  return (match ? match[1] : "") + "••••••••••••" + value.slice(-4);
}

function revealCredential(title, subtitle, fields, environment) {
  const box = el("dialog", { class: "credential-dialog", "aria-labelledby": "credential-title" });
  const preventUnload = (event) => { event.preventDefault(); event.returnValue = ""; };
  const ack = el("input", { type: "checkbox" });
  const done = el("button", { type: "button", disabled: true, onclick: () => {
    box.close();
    window.removeEventListener("beforeunload", preventUnload);
    box.remove();
    reload();
  } }, "Done");
  ack.addEventListener("change", () => { done.disabled = !ack.checked; });
  const rows = fields.filter(([, value]) => value).map(([label, value, secret]) => {
    const code = el("code", {}, secret ? maskedKey(value) : value);
    let visible = false;
    const toggle = el("button", { type: "button", class: "plain", onclick: () => {
      visible = !visible;
      code.textContent = visible ? value : maskedKey(value);
      toggle.textContent = visible ? "Hide" : "Show";
      toggle.setAttribute("aria-pressed", String(visible));
    }, "aria-pressed": "false" }, "Show");
    return el("div", { class: "credential-field" }, el("strong", {}, label),
      el("div", { class: "credential-row" }, code, secret && toggle, copyValue(value)));
  });
  box.addEventListener("cancel", (event) => event.preventDefault());
  box.append(el("div", { class: "credential-heading" }, el("h2", { id: "credential-title" }, title),
    environment && el("span", { class: "client-env" }, environment)), el("p", { class: "muted" }, subtitle),
    el("p", { class: "credential-warning" }, "Save the secret securely now. It will not be shown again after you close this window."),
    ...rows, el("label", { class: "check credential-ack" }, ack, "I have copied and stored this secret securely"), done);
  document.body.append(box);
  window.addEventListener("beforeunload", preventUnload);
  box.showModal();
}

function newClient() {
  const environment = state.me.environment;
  const box = el("dialog", { class: "client-dialog", "aria-labelledby": "new-client-title" });
  let busy = false;
  const close = () => { if (!busy) box.close(); };
  const closeButton = el("button", { type: "button", class: "mpesa-close", "aria-label": "Close", onclick: close }, "×");
  const cancel = el("button", { type: "button", class: "plain", onclick: close }, "Cancel");
  const content = form([{ name: "name", label: "Name", required: true, maxlength: 150 },
    { name: "website_url", label: "Website" }], "Create client", async (values) => {
    const website = values.website_url?.trim();
    if (website) {
      const url = new URL("https://" + website.replace(/^https:\/\//i, ""));
      if (!url.hostname || url.username || url.password || /\s/.test(website) || /^http:/i.test(website)) {
        throw new Error("Enter a valid HTTPS website address.");
      }
      values.website_url = url.href;
    } else delete values.website_url;
    busy = true;
    closeButton.disabled = cancel.disabled = true;
    try {
      const c = await api("POST", "/clients", { ...values, environment });
      busy = false;
      box.close();
      revealCredential("Client created", c.name + " is ready for API requests.",
        [["Client ID", c.api_key_id, false], ["Secret API key", c.api_secret, true]], c.environment);
    } finally {
      busy = false;
      closeButton.disabled = cancel.disabled = false;
    }
  }, [cancel]);
  content.classList.add("mpesa-form", "client-form");
  content.elements.name.placeholder = "e.g. Acme Checkout KE";
  const website = content.elements.website_url;
  website.placeholder = "pay.yourdomain.co.ke";
  website.maxLength = 247;
  const label = website.parentElement;
  label.firstChild.textContent = "Website";
  const group = el("span", { class: "mpesa-input-group" });
  website.replaceWith(group);
  group.append(el("span", { class: "mpesa-prefix", "aria-hidden": "true" }, "https://"), website);
  label.prepend(el("span", { class: "optional-tag" }, "Optional"));
  content.querySelector(".row").before(el("p", { class: "mpesa-sandbox-note" },
    `Creating a client immediately generates a ${environment === "sandbox" ? "Sandbox" : "Live"} API key pair.`));
  box.addEventListener("cancel", (event) => { if (busy) event.preventDefault(); });
  box.addEventListener("close", () => box.remove());
  box.append(el("div", { class: "mpesa-header" }, el("div", {}, el("h2", { id: "new-client-title" }, "New client"),
    el("p", { class: "muted" }, `Generate ${environment === "sandbox" ? "sandbox" : "live"} API credentials for a merchant integration.`)), closeButton), content);
  document.body.append(box);
  box.showModal();
}

let clientPage = 1;
export async function clients() {
  const data = await api("GET", `/clients?per_page=100&page=${clientPage}`);
  const create = () => newClient();
  const nodes = [el("h1", {}, "Clients"), el("p", { class: "clients-subtitle muted" },
    "Manage merchant applications, API keys, and webhook endpoints."),
    el("div", { class: "page-actions" }, can("clients.create") && button("New client", create, ""))];
  if (!data.items.length) {
    nodes.push(el("section", { class: "clients-empty" },
      el("span", { class: "client-empty-mark", "aria-hidden": "true" }, el("span", { class: "icon icon-code-xml" })),
      el("h2", {}, "No merchant clients yet"), el("p", { class: "muted" },
        state.me.environment === "sandbox" ? "Create a client to generate your sandbox API keys and start triggering M-Pesa STK pushes."
          : "Create a client to generate live API credentials for your merchant integration."),
      can("clients.create") && button("+ Create your first client", create, "")));
  } else {
    nodes.push(el("div", { class: "client-cards" }, data.items.map((c) => el("article", { class: "client-card" },
      el("div", { class: "client-card-heading" }, el("h2", {}, el("a", { href: "#clients/" + c.id }, c.name)),
        el("span", { class: "client-env" }, c.environment === "sandbox" ? "SANDBOX" : "LIVE")),
      el("p", { class: "muted" }, "API key ID"), el("div", { class: "credential-row" }, el("code", {}, maskedKey(c.api_key_id)), copyValue(c.api_key_id, "Copy", true)),
      el("div", { class: "client-card-footer" }, el("span", { class: "muted" }, c.status),
        el("a", { class: "button-link", href: "#clients/" + c.id }, "Configure"))))));
    if (data.total > data.per_page) nodes.push(pager(data, (page) => { clientPage = page; reload(); }));
  }
  return nodes;
}

export async function client(id) {
  const [c, hook] = await Promise.all([api("GET", "/clients/" + id), api("GET", `/clients/${id}/webhook`)]);
  const base = "/clients/" + id;
  const act = (label, question, path, body, style) => button(label, async () => {
    await confirmThen(question, label, () => api("POST", base + path, body));
    reload();
  }, style);
  const rotate = (path, what) => button("New " + what, async () => {
    const result = await ask("New " + what, [{ name: "keep", label: "The old one", options:
      [["yes", "Keeps working for 24 hours"], ["no", "Stops now"]] }], "Create it",
    (v) => api("POST", base + path, { keep_old_secret: v.keep === "yes" }));
    showToast({ variant: "success", title: "New credential created" });
    revealCredential("New " + what, "Store the new credential securely.",
      [[result.api_secret ? "Secret API key" : "Signing secret", result.api_secret || result.signing_secret, true]], c.environment);
  });
  const edit = () => ask("Edit client", [{ name: "name", label: "Name", value: c.name, required: true },
    { name: "website_url", label: "Website", value: c.website_url }], "Save", (v) => api("PATCH", base, v)).then(reload);
  const setAddress = () => ask("Webhook address", [{ name: "url", label: "Address", type: "url", required: true,
    value: hook && hook.url, maxlength: 500 }], "Save and turn on", async (v) => {
    const saved = await api("PUT", base + "/webhook", v);
    if (saved.signing_secret) revealCredential("Webhook signing secret", "Store this credential securely.",
      [["Signing secret", saved.signing_secret, true]], c.environment);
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
    el("h2", {}, "Webhook")];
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
  await deliveries(base, c.name));
  return nodes;
}

async function deliveries(base, clientName) {
  const box = el("div");
  let status = "", page = 1;
  const detail = (d) => deliveryDetails({ ...d, client_id: base.split("/").pop(), client: clientName });
  const draw = async () => {
    const data = await api("GET", `${base}/webhook/deliveries?page=${page}` + (status ? "&status=" + status : ""));
    const select = input({ name: "status", label: "Delivery status", value: status,
      options: [["", "Any"], ...["PENDING", "DELIVERED", "FAILED", "EXHAUSTED"].map((s) => [s, s])] });
    select.addEventListener("change", (e) => { status = e.target.value; page = 1; draw().catch((x) => notice(x.message)); });
    box.replaceChildren(select, table(["Event", "Status", "Tries", "Last answer", "Created", ""], data.items.map((d) => [
      button(d.event, () => detail(d)), d.status, d.attempts, d.last_http_status || d.last_error || "", when(d.created_at),
      can("clients.update") && ["DELIVERED", "EXHAUSTED"].includes(d.status)
        ? button("Resend", async () => {
          await api("POST", `${base}/webhook/deliveries/${d.id}/resend`);
          showToast({ variant: "success", title: "Delivery queued" });
          await draw();
        }) : ""]),
    "Nothing has been sent yet."), pager(data, (n) => { page = n; draw().catch((x) => notice(x.message)); }));
  };
  await draw();
  return box;
}
