// Overview, users, roles, organization, audit log, account, and the Super Admin screens.
import { api, ask, button, can, confirmThen, el, facts, form, money, notice, pager, paymentStatus, state, table, when } from "./core.js?v=d8-1";

const reload = () => window.dispatchEvent(new Event("refresh"));
const after = (promise) => promise.then(reload);
const link = (data) => notice(data.setup_token
  ? `Emailed. For testing only: ${location.origin}/link#setup=${data.setup_token}`
  : "A link to set the password was emailed to them.");
let auditPage = 1, orgPage = 1, orgSearch = "";

let overviewPeriod = "last_7_days";
const periods = [["today", "Today", 1], ["last_7_days", "7 days", 7], ["last_30_days", "30 days", 30]];
const overviewIcon = (name) => el("span", { class: "icon icon-" + name, "aria-hidden": "true" });

function svg(tag, attrs, text = "") {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  if (text) node.textContent = text;
  return node;
}

function activityChart(days) {
  if (!days.length || !days.some((d) => d.total > 0)) {
    return el("div", { class: "empty-chart" }, el("div", { class: "empty-chart-grid", "aria-hidden": "true" }),
      el("span", { class: "empty-chart-axis", "aria-hidden": "true" }, "KSh 0"), el("div", { class: "empty-chart-caption" },
      el("strong", {}, "No successful payments yet"), el("span", {}, "Payment activity will appear here.")));
  }
  const chart = svg("svg", { viewBox: "0 0 700 220", class: "activity-chart", role: "img",
    "aria-label": "Successful payment amounts by day. Daily values are available below." });
  const max = Math.max(...days.map((d) => d.total));
  const left = 100, right = 688, top = 12, bottom = 184;
  const compact = new Intl.NumberFormat("en-KE", { notation: "compact", maximumFractionDigits: 1 });
  for (let i = 0; i <= 4; i++) {
    const y = bottom - (bottom - top) * i / 4;
    chart.append(svg("line", { x1: left, y1: y, x2: right, y2: y, class: "chart-grid" }),
      svg("text", { x: left - 8, y: y + 4, "text-anchor": "end", class: "chart-label" },
        "KSh " + compact.format(max * i / 4)));
  }
  const step = (right - left) / days.length;
  const width = Math.min(40, step * .65);
  const labelEvery = Math.max(1, Math.ceil(days.length / 5));
  days.forEach((day, i) => {
    const x = left + step * (i + .5);
    const height = (bottom - top) * day.total / max;
    const bar = svg("rect", { x: x - width / 2, y: bottom - height, width, height, rx: 3, class: "chart-bar" });
    bar.append(svg("title", {}, `${day.period}: ${money(day.total)}`));
    chart.append(bar);
    if (i % labelEvery === 0) chart.append(svg("text", { x, y: 207, "text-anchor": "middle", class: "chart-label" },
      new Date(day.period + "T12:00:00Z").toLocaleDateString("en-KE", { day: "numeric", month: "short", timeZone: "UTC" })));
  });
  return el("div", {}, el("div", { class: "chart-visual", tabindex: "0", role: "region", "aria-label": "Payment activity chart" }, chart), el("details", { class: "chart-data" }, el("summary", {}, "View daily values"),
    table(["Day", "Successful payments", "Amount"], days.map((d) => [d.period, d.successful, money(d.total)]), "No data.")));
}

function comparison(value, previous, rate = false) {
  if (value === null || previous === null) return "No comparison available";
  if (rate) {
    const change = Math.round((value - previous) * 10) / 10;
    return `${change > 0 ? "↑" : change < 0 ? "↓" : "→"} ${Math.abs(change)} pp vs previous period`;
  }
  if (!previous) return "No previous activity";
  const change = Math.round((value - previous) / previous * 1000) / 10;
  return `${change > 0 ? "↑" : change < 0 ? "↓" : "→"} ${Math.abs(change)}% vs previous period`;
}

function setupCard(setup) {
  const steps = [["credentials", "M-Pesa credentials", "Connect your M-Pesa account.", "#organization", can("payments.configure") && can("organization.view")],
    ["client", "Merchant client", "Create a client for your integration.", "#clients", can("clients.view")],
    ["webhook", "Webhook", "Receive payment status updates.", "#clients", can("clients.view")],
    ["first_payment", "First successful payment", "Confirm your first payment.", "#payments", can("transactions.view")]];
  const count = steps.filter(([key]) => setup.steps[key]).length;
  const list = el("ul", { class: "setup-steps" }, steps.map(([key, label, description, href, allowed]) => {
    const done = setup.steps[key];
    const row = el(allowed ? "a" : "div", { class: "setup-step", ...(allowed ? { href } : {}) },
      el("span", { class: done ? "step-done" : "step-pending", "aria-hidden": "true" }, done ? "✓" : "○"),
      el("span", { class: "step-copy" }, el("strong", {}, label), el("small", {}, description)),
      el("span", { class: "step-state" }, done ? "Complete" : "To do"),
      allowed && el("span", { class: "step-arrow", "aria-hidden": "true" }, "→"));
    return el("li", {}, row);
  }));
  const heading = el("div", { class: "overview-section-heading" }, el("h2", {}, "Setup checklist"),
    el("span", { class: "muted" }, `${count} of 4 complete`));
  return el("section", { class: "overview-panel setup-panel" }, heading,
    el("p", { class: "section-description" }, "Complete these steps to prepare your organization."),
    el("progress", { max: 4, value: count, "aria-label": "Setup progress" }),
    setup.complete ? el("details", {}, el("summary", {}, "Setup complete · Show steps"), list) : list);
}

async function simulatePayment() {
  const clients = (await api("GET", "/transactions/clients")).filter((client) => client.status === "active");
  if (!clients.length) { notice("Create an active merchant client before simulating a payment."); return; }
  const key = crypto.randomUUID();
  await ask("Simulate test payment", [
    { name: "client_id", label: "Sandbox client", options: clients.map((c) => [c.id, c.name]), required: true },
    { name: "amount", label: "Amount in KSh", type: "number", value: 10, min: 1, max: 250000, required: true },
  ], "Simulate payment", async (values) => {
    await api("POST", "/transactions/simulate", { client_id: Number(values.client_id), amount: values.amount },
      { headers: { "Idempotency-Key": key } });
  }, "Creates a sandbox record and may trigger a sandbox webhook. No M-Pesa prompt is sent.");
  reload();
}

export async function overview() {
  const [summary, daily, recent, setup] = await Promise.all([
    api("GET", "/reports/overview"), api("GET", "/reports/takings?group=day"),
    api("GET", "/transactions?per_page=5&newest=true"),
    can("organization.view") ? api("GET", "/organization/setup") : Promise.resolve(null),
  ]);
  const metrics = el("div", { class: "overview-metrics" });
  const chart = el("section", { class: "overview-panel" });
  const selectors = el("div", { class: "period-selector", role: "group", "aria-label": "Overview period" });
  const render = () => {
    const [, label, days] = periods.find(([key]) => key === overviewPeriod);
    const figures = summary[overviewPeriod];
    const items = [["Successful amount", "total", true, false, "wallet", "Amount received"],
      ["Successful payments", "successful", false, false, "check", "Completed successfully"],
      ["Payment attempts", "attempts", false, false, "activity", "All payment requests"],
      ["Success rate", "success_rate", false, true, "percent", "Of finished payments"]];
    metrics.replaceChildren(...items.map(([name, key, currency, rate, icon, hint]) => {
      const value = figures[key];
      const hasBaseline = figures.previous[key] !== null && (rate || figures.previous[key] !== 0);
      return el("section", { class: "overview-metric" }, el("div", { class: "metric-heading" }, el("h2", {}, name),
        el("span", { class: "metric-icon" }, overviewIcon(icon))),
        el("p", { class: "metric-value" }, value === null ? "—" : currency ? money(value) : rate ? value + "%" : value),
        el("p", { class: "metric-comparison" }, hasBaseline && value !== null ? comparison(value, figures.previous[key], rate) : hint));
    }));
    chart.replaceChildren(el("div", { class: "overview-section-heading" }, el("h2", {}, "Payment activity"),
      el("span", { class: "muted" }, label + " · Successful amount")), activityChart(daily.slice(-days)));
    for (const control of selectors.children) control.setAttribute("aria-pressed", String(control.dataset.period === overviewPeriod));
  };
  for (const [key, label] of periods) selectors.append(el("button", { type: "button", class: "period-button",
    "data-period": key, onclick: () => { overviewPeriod = key; render(); } }, label));
  render();
  const payments = recent.items.length ? table(["When", "Reference", "Amount", "Status"], recent.items.map((t) => [
    when(t.created_at), can("transactions.view_details") ? el("a", { href: "#payments/" + t.id }, t.merchant_reference) : t.merchant_reference,
    money(t.amount), paymentStatus(t.status)]), "No payments yet.") : el("div", { class: "payments-empty" },
      el("span", { class: "empty-icon" }, overviewIcon("receipt-text")), el("strong", {}, "No payments yet"),
      el("p", {}, "Your latest payment records will appear here."),
      state.me.simulation_available && can("payments.initiate") && button("Simulate test payment", simulatePayment, ""));
  return [el("h1", {}, "Overview"), selectors, metrics, setup && setupCard(setup), chart,
    el("section", { class: "overview-panel" }, el("div", { class: "overview-section-heading" }, el("h2", {}, "Recent payments"),
      el("a", { href: "#payments" }, "View all")), payments)];
}

export async function platformHome() {
  const o = await api("GET", "/platform/overview");
  return [el("h1", {}, "Platform"), el("h2", {}, "Organizations"),
    facts(Object.entries(o.organizations)), el("h2", {}, "Waiting for you"),
    facts([["Live account requests", o.waiting.live_requests], ["Recovery requests", o.waiting.recovery],
      ["Deletion requests", o.waiting.deletion]]), el("p", {}, el("a", { href: "#requests" }, "Open requests"))];
}

function teamTable(headings, rows, empty) {
  const node = table(headings, rows, empty);
  node.classList.add("team-table");
  return node;
}

function teamBadge(text, tone, dot = false) {
  return el("span", { class: "team-badge team-badge-" + tone },
    dot && el("span", { class: "team-badge-dot", "aria-hidden": "true" }), text);
}

export async function users() {
  const [list, roles] = await Promise.all([api("GET", "/users"),
    can("roles.view") ? api("GET", "/roles") : Promise.resolve([])]);
  const checks = (selected) => roles.map((r) => el("label", { class: "check" },
    el("input", { type: "checkbox", value: r.id, checked: selected.includes(r.id) }), r.name));
  const add = () => after(ask("New user", [{ name: "name", label: "Name", required: true, maxlength: 150 },
    { name: "email", label: "Email", type: "email", required: true },
    ...(can("roles.assign") ? [{ name: "role", label: "Role", options: [["", "None yet"], ...roles.map((r) => [r.id, r.name])] }] : [])],
  "Create user", async (v) => {
    link(await api("POST", "/users", { name: v.name, email: v.email, role_ids: v.role ? [Number(v.role)] : [] }));
  }));
  const setRoles = (u) => {
    const boxes = checks(u.roles.map((r) => r.id));
    const dialog = el("dialog", { onclose: () => dialog.remove() }, el("h2", {}, "Roles for " + u.name), boxes,
      el("div", { class: "row" }, button("Save roles", async () => {
        const ids = boxes.map((b) => b.firstChild).filter((i) => i.checked).map((i) => Number(i.value));
        await api("PUT", `/users/${u.id}/roles`, { role_ids: ids });
        dialog.close(); reload();
      }, ""), button("Cancel", async () => dialog.close())));
    document.body.append(dialog);
    dialog.showModal();
  };
  const confirmed = (label, question, action) => button(label, () => after(confirmThen(question, label, action)));
  return [el("h1", {}, "Users"), el("p", { class: "team-subtitle muted" }, "Manage workspace members and their access."),
    el("div", { class: "page-actions" }, can("users.create") && button("New user", add, "")),
    teamTable(["Name", "Email", "Status", "Roles", "Actions"], list.map((u) => {
      const mine = u.id === state.me.user.id;
      return [u.name, u.email, el("div", { class: "team-badges" }, teamBadge(u.status, u.status === "active" ? "active" : "muted", true),
        !u.password_set && teamBadge("Password pending", "muted")),
        el("div", { class: "team-badges" }, ...u.roles.map((r) => teamBadge(r.name, "role"))),
        el("div", { class: "team-actions" },
          can("users.update") && button("Rename", () => after(ask("Rename", [{ name: "name", label: "Name", value: u.name, required: true }],
            "Save", (v) => api("PATCH", "/users/" + u.id, v)))),
          !mine && can("roles.assign") && can("roles.view") && button("Roles", async () => setRoles(u)),
          !mine && can("users.disable") && can("users.update") && confirmed(u.status === "active" ? "Disable" : "Enable",
            `${u.status === "active" ? "Disable" : "Enable"} ${u.email}?`,
            () => api("PATCH", "/users/" + u.id, { status: u.status === "active" ? "disabled" : "active" })),
          !mine && can("users.update") && button("Send password link", async () => link(await api("POST", `/users/${u.id}/setup-link`))),
          !mine && can("users.update") && confirmed("Reset authenticator", `Reset the authenticator of ${u.email}?`,
            () => api("POST", `/users/${u.id}/reset-mfa`)))];
    }), "No users.")];
}

const permissionGroups = [
  ["Payments & M-Pesa", ["payments", "transactions"]],
  ["Developers & API", ["clients"]],
  ["Team & Roles", ["users", "roles"]],
  ["Organization & Audit", ["organization", "audit_logs"]],
];

function roleBuilder(role, permissions) {
  const dialog = el("dialog", { class: "role-builder", "aria-labelledby": "role-builder-title" });
  const name = el("input", { name: "name", value: role.name || "", maxLength: 100, placeholder: "e.g. Finance Operator", required: true });
  const error = el("span", { id: "role-name-error", class: "role-name-error", role: "alert", hidden: true }, "Please enter a role name before saving.");
  name.setAttribute("aria-describedby", "role-name-error");
  const counter = el("span", { class: "team-badge team-badge-role", "aria-live": "polite" });
  const message = el("p", { class: "error", role: "alert" });
  const save = el("button", { type: "submit" }, "Save role");
  const cancel = el("button", { type: "button", class: "plain", onclick: () => dialog.close() }, "Cancel");
  const checks = [];
  const groups = [];
  let busy = false;
  const update = () => {
    counter.textContent = `${checks.filter((c) => c.checked).length} of ${permissions.length} selected`;
    for (const { controls, toggle } of groups) {
      const available = controls.filter((c) => !c.disabled);
      const all = available.length > 0 && available.every((c) => c.checked);
      toggle.textContent = all ? "Clear all" : "Select all";
      toggle.setAttribute("aria-pressed", String(all));
    }
  };
  const groupList = permissionGroups.map(([title, prefixes]) => [title, permissions.filter((p) => prefixes.includes(p.name.split(".")[0]))]);
  const known = new Set(groupList.flatMap(([, items]) => items.map((p) => p.name)));
  const other = permissions.filter((p) => !known.has(p.name));
  if (other.length) groupList.push(["Other permissions", other]);
  const cards = groupList.filter(([, items]) => items.length).map(([title, items]) => {
    const controls = items.map((p) => {
      const reserved = p.name === "organization.delete";
      const held = can(p.name);
      const control = el("input", { type: "checkbox", value: p.name, checked: Boolean(role.permissions?.includes(p.name)),
        disabled: reserved || !held, onchange: update });
      checks.push(control);
      return { control, label: el("label", { class: "permission-item" }, control,
        el("span", {}, p.description, (reserved || !held) && el("small", { class: "muted" }, reserved ? " · Client Admin only" : " · Not in your access"))) };
    });
    const inputs = controls.map((c) => c.control);
    const toggle = el("button", { type: "button", class: "permission-toggle", disabled: !inputs.some((c) => !c.disabled), onclick: () => {
      const available = inputs.filter((c) => !c.disabled);
      const value = !available.every((c) => c.checked);
      available.forEach((c) => { c.checked = value; });
      update();
    } }, "Select all");
    groups.push({ controls: inputs, toggle });
    return el("fieldset", { class: "permission-group" }, el("legend", {}, title),
      el("div", { class: "permission-group-actions" }, toggle), ...controls.map((c) => c.label));
  });
  const form = el("form", { noValidate: true, onsubmit: async (event) => {
    event.preventDefault();
    if (busy) return;
    if (!name.value.trim()) {
      name.setAttribute("aria-invalid", "true");
      error.hidden = false;
      name.focus();
      return;
    }
    busy = true;
    save.disabled = cancel.disabled = true;
    message.textContent = "";
    try {
      const body = { name: name.value.trim(), permissions: checks.filter((c) => c.checked).map((c) => c.value) };
      await (role.id ? api("PATCH", "/roles/" + role.id, body) : api("POST", "/roles", body));
      dialog.close();
      reload();
    } catch (e) { message.textContent = e.message; }
    finally { busy = false; save.disabled = cancel.disabled = false; }
  } }, el("label", { class: "role-name-field" }, "Role name", name, error),
    el("div", { class: "permission-grid" }, ...cards), message, el("div", { class: "role-builder-footer" }, cancel, save));
  name.addEventListener("input", () => { if (name.value.trim()) { name.removeAttribute("aria-invalid"); error.hidden = true; } });
  dialog.addEventListener("cancel", (event) => { if (busy) event.preventDefault(); });
  dialog.addEventListener("close", () => dialog.remove());
  dialog.append(el("div", { class: "role-builder-heading" }, el("div", {},
    el("h2", { id: "role-builder-title" }, role.id ? "Edit " + role.name : "New role"),
    el("p", { class: "muted" }, "Define a custom access profile for workspace team members.")), counter), form);
  update();
  document.body.append(dialog);
  dialog.showModal();
  name.focus();
}

export async function roles() {
  const [list, permissions] = await Promise.all([api("GET", "/roles"), api("GET", "/permissions")]);
  const edit = (role) => roleBuilder(role, permissions);
  return [el("h1", {}, "Roles"), el("p", { class: "team-subtitle muted" }, "Manage role permissions for your workspace."),
    el("div", { class: "page-actions" }, can("roles.create") && button("New role", async () => edit({}), "")),
    teamTable(["Role", "Permissions", "Actions"], list.map((r) => [r.name, teamBadge(`${(r.permissions || []).length} permissions`, "muted"), r.is_system ?
      el("span", { class: "team-badge team-badge-muted" }, el("span", { class: "icon icon-lock", "aria-hidden": "true" }), "Built-in") :
      el("div", { class: "team-actions" }, can("roles.update") && button("Edit", async () => edit(r)),
        can("roles.delete") && button("Delete", () => after(confirmThen(`Delete ${r.name}?`, "Delete", () => api("DELETE", "/roles/" + r.id))), "danger"))]),
    "No roles.")];
}

function settingsCard(title, description, action, body, extra = "") {
  return el("section", { class: "settings-card " + extra },
    el("div", { class: "settings-card-top" }, el("div", {}, el("h2", {}, title),
      el("p", { class: "muted" }, description)), action), body);
}

function settingsDialog(title, description, fields, submit, action, decorate, badge) {
  const dialog = el("dialog", { class: "settings-dialog", "aria-label": title });
  let busy = false;
  const close = () => { if (!busy) dialog.close(); };
  const closeButton = el("button", { type: "button", class: "mpesa-close", "aria-label": "Close", onclick: close }, "×");
  const cancel = el("button", { type: "button", class: "plain", onclick: close }, "Cancel");
  const content = form(fields, submit, async (values) => {
    busy = true;
    closeButton.disabled = cancel.disabled = true;
    try {
      await action(values);
      dialog.close();
      reload();
    } finally { busy = false; closeButton.disabled = cancel.disabled = false; }
  }, [cancel]);
  decorate(content);
  dialog.addEventListener("cancel", (event) => { if (busy) event.preventDefault(); });
  dialog.addEventListener("close", () => dialog.remove());
  dialog.append(el("div", { class: "mpesa-header" }, el("div", {},
    el("div", { class: "settings-title-line" }, el("h2", {}, title), badge && el("span", { class: "client-env" }, badge)),
    el("p", { class: "muted" }, description)), closeButton), content);
  document.body.append(dialog);
  dialog.showModal();
  content.querySelector("input, select")?.focus();
}

function editContacts(org) {
  settingsDialog("Edit contacts", "Primary administrative contacts for workspace alerts.", [
    { name: "contact_email", label: "Email", type: "email", value: org.contact_email, required: true },
    { name: "contact_phone", label: "Phone", type: "tel" },
  ], "Save contacts", async (values) => {
    const phone = (values.contact_phone || "").replace(/[\s()-]/g, "").replace(/^(?:\+?254|0)/, "");
    if (phone && !/^[17]\d{8}$/.test(phone)) throw new Error("Enter a valid Kenyan mobile number.");
    if (phone) values.contact_phone = "+254" + phone;
    else delete values.contact_phone;
    if (values.clear_phone) values.contact_phone = null;
    delete values.clear_phone;
    await api("PATCH", "/organization", values);
  }, (content) => {
    const email = content.elements.contact_email;
    const emailGroup = el("span", { class: "mpesa-input-group" });
    email.replaceWith(emailGroup);
    emailGroup.append(el("span", { class: "mpesa-prefix", "aria-hidden": "true" },
      el("span", { class: "icon icon-mail" })), email);
    const phone = content.elements.contact_phone;
    const phoneGroup = el("span", { class: "mpesa-input-group" });
    phone.replaceWith(phoneGroup);
    phoneGroup.append(el("span", { class: "mpesa-prefix", "aria-hidden": "true" }, "+254"), phone);
    phone.placeholder = org.contact_phone ? "Leave blank to keep current phone" : "712 345 678";
    phone.inputMode = "tel";
    if (org.contact_phone) content.querySelector(".row").before(el("label", { class: "check" },
      el("input", { type: "checkbox", name: "clear_phone", value: "yes" }), "Remove current phone"));
  });
}

function editCredentials(found, environment) {
  const secret = (name, label) => ({ name, label, type: "password", required: true, autocomplete: "new-password" });
  settingsDialog("M-Pesa credentials", "Configure your Safaricom Daraja keys and receiving shortcode.", [
    { name: "shortcode", label: "Shortcode", value: found?.shortcode, required: true, maxlength: 10 },
    { name: "transaction_type", label: "Type", value: found?.transaction_type, options: [["CustomerPayBillOnline", "Paybill"], ["CustomerBuyGoodsOnline", "Buy goods (Till)"]] },
    { name: "till_number", label: "Receiving till or shortcode", value: found?.till_number, required: true, maxlength: 10 },
    secret("consumer_key", "Consumer key"), secret("consumer_secret", "Consumer secret"), secret("passkey", "Passkey"),
  ], "Save credentials", (values) => api("PUT", "/organization/credentials/" + environment, values), (content) => {
    content.classList.add("credentials-form");
    const grid = el("div", { class: "credentials-grid" });
    for (const name of ["shortcode", "transaction_type", "till_number", "consumer_key", "consumer_secret", "passkey"]) {
      const input = content.elements[name];
      const label = input.parentElement;
      if (name === "shortcode" || name === "till_number") {
        input.inputMode = "numeric";
        input.pattern = "[0-9]{5,10}";
        input.placeholder = "e.g. 174379";
      }
      if (input.type === "password") {
        input.placeholder = "Paste " + label.firstChild.textContent;
        const group = el("span", { class: "mpesa-input-group secret-input-group" });
        input.replaceWith(group);
        const fieldName = label.firstChild.textContent;
        const toggle = el("button", { type: "button", class: "secret-toggle", "aria-label": "Show " + fieldName, onclick: () => {
          const show = input.type === "password";
          input.type = show ? "text" : "password";
          toggle.replaceChildren(el("span", { class: "icon icon-" + (show ? "eye-off" : "eye"), "aria-hidden": "true" }));
          toggle.setAttribute("aria-label", (show ? "Hide " : "Show ") + fieldName);
        } }, el("span", { class: "icon icon-eye", "aria-hidden": "true" }));
        group.append(input, toggle);
      }
      if (name === "till_number") label.classList.add("full-field");
      grid.append(label);
    }
    content.prepend(grid);
    content.querySelector(".row").before(el("p", { class: "mpesa-sandbox-note" },
      `Enter Safaricom Daraja ${environment === "sandbox" ? "Sandbox" : "Live"} credentials. Secrets are encrypted at rest.`));
  }, environment === "sandbox" ? "SANDBOX" : "LIVE");
}

export async function organization() {
  const stack = el("div", { class: "settings-stack" });
  const environment = state.me.environment;
  if (can("organization.view")) {
    const o = await api("GET", "/organization");
    const pairs = [["Name", o.name], ["Reference", o.reference], ["Contact email", o.contact_email],
      ["Contact phone", o.contact_phone ? "••• " + o.contact_phone.slice(-3) : null],
      ["Status", teamBadge(o.status[0].toUpperCase() + o.status.slice(1), o.status === "active" ? "active" : "muted", true)]];
    const details = el("dl", { class: "settings-details" }, ...pairs.filter(([, v]) => v).flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));
    stack.append(settingsCard("Organization profile", "Core workspace identity and primary administrative contact.",
      can("organization.update") && button("Edit contacts", () => editContacts(o)), details));
  }
  if (can("payments.view")) {
    const found = await api("GET", "/organization/credentials/" + environment).catch((e) => {
      if (e.status === 404) return null; throw e; });
    const title = el("span", { class: "settings-title-line" }, "M-Pesa credentials", teamBadge(found ? "Configured" : "Not configured", found ? "active" : "muted"));
    const details = found && el("dl", { class: "settings-details" }, ...[["Shortcode", found.shortcode], ["Till", found.till_number],
      ["Type", found.transaction_type], ["Consumer key", found.consumer_key_hint], ["Changed", when(found.updated_at)]].filter(([, v]) => v)
      .flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));
    stack.append(settingsCard(title, "Connect your Safaricom Daraja Consumer Key, Consumer Secret, Shortcode, and Passkey to enable STK push payments.",
      can("payments.configure") && button(found ? "Replace credentials" : "Add credentials", () => editCredentials(found, environment), ""), details));
  }
  if (can("organization.delete")) {
    const [recovery, deletion] = await Promise.all([api("GET", "/organization/recovery-requests"), api("GET", "/organization/deletion")]);
    const pending = recovery.filter((r) => r.state === "pending").length;
    const title = el("span", { class: "settings-title-line" }, "Account recovery requests", teamBadge(`${pending} pending`, "muted"));
    const requests = recovery.length ? table(["Email", "State", "Releases", "Action"], recovery.map((r) => [r.email, r.state,
      when(r.release_at), button("Cancel request", async () => { await api("POST", `/organization/recovery-requests/${r.id}/cancel`); reload(); }, "danger")]))
      : el("p", { class: "settings-empty muted" }, "No active account recovery requests for this workspace.");
    stack.append(settingsCard(title, "Review account recovery requests from team members.", null, requests));
    const open = deletion && ["requested", "confirmed", "started"].includes(deletion.state);
    const action = open ? button("Cancel or restore", () => after(confirmThen("Keep this organization?", "Cancel or restore", () => api("DELETE", "/organization/deletion"))))
      : button("Request deletion", () => after(ask("Request deletion", [{ name: "confirm", label: "Type: delete org", required: true }],
        "Request deletion", (v) => api("POST", "/organization/deletion", v))), "danger");
    stack.append(settingsCard("Delete this organization", open ? `Deletion request state: ${deletion.state}.`
      : "Start a formal written deletion request for this workspace and its data.", action, null, "settings-danger"));
  }
  return [el("h1", {}, "Organization"), el("p", { class: "team-subtitle muted" }, "Manage your workspace profile and settings."), stack];
}

export async function audit() {
  const data = await api("GET", "/audit-log?page=" + auditPage);
  const actionBadge = (action) => {
    const tone = /\.(succeeded|verified)$/.test(action) ? "success" : /\.failed$/.test(action) ? "danger"
      : /\.(created|enrolled)$/.test(action) ? "gold" : "neutral";
    return el("span", { class: "audit-badge audit-" + tone }, action);
  };
  const blank = () => el("span", { class: "audit-blank", "aria-label": "No value" }, "—");
  const rows = data.items.map((a) => [el("span", { class: "audit-time" }, when(a.created_at)),
    a.by_platform ? "Platform administrator" : a.user_email || "System", actionBadge(a.action),
    a.resource_type ? `${a.resource_type} ${a.resource_id ?? ""}`.trim() : blank(),
    a.details && Object.keys(a.details).length ? JSON.stringify(a.details) : blank(),
    a.ip_address ? el("span", { class: "audit-address" }, a.ip_address) : blank()]);
  const pages = Math.max(1, Math.ceil(data.total / data.per_page));
  const go = (page) => { auditPage = page; reload(); };
  const footer = el("div", { class: "payment-pagination" }, el("span", { class: "muted" }, `${data.total} in total`),
    el("div", { class: "payment-page-controls" }, el("span", { class: "muted" }, `Page ${data.page} of ${pages}`),
      el("button", { type: "button", class: "plain", disabled: data.page <= 1, onclick: () => go(data.page - 1) }, "Previous"),
      el("button", { type: "button", class: "plain", disabled: data.page >= pages, onclick: () => go(data.page + 1) }, "Next")));
  return [el("h1", {}, "Audit log"), el("p", { class: "team-subtitle muted" }, "Review activity in your workspace."),
    el("section", { class: "audit-card", "aria-label": "Audit events" },
      table(["When", "Who", "Action", "On", "Details", "Address"], rows, "Nothing recorded yet."), footer)];
}

function passwordToggle(label) {
  const input = label.querySelector("input");
  const fieldName = label.firstChild.textContent;
  const wrapper = el("div", { class: "account-field" });
  input.id = "account-" + input.name;
  input.remove();
  label.htmlFor = input.id;
  label.replaceWith(wrapper);
  const group = el("span", { class: "mpesa-input-group secret-input-group" });
  const toggle = el("button", { type: "button", class: "secret-toggle", "aria-label": "Show " + fieldName, onclick: () => {
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    toggle.replaceChildren(el("span", { class: "icon icon-" + (show ? "eye-off" : "eye"), "aria-hidden": "true" }));
    toggle.setAttribute("aria-label", (show ? "Hide " : "Show ") + fieldName);
  } }, el("span", { class: "icon icon-eye", "aria-hidden": "true" }));
  group.append(input, toggle);
  wrapper.append(label, group);
}

function showRecoveryCodes(codes) {
  const dialog = el("dialog", { class: "credential-dialog", "aria-label": "Save recovery codes" });
  const preventUnload = (event) => { event.preventDefault(); event.returnValue = ""; };
  const check = el("input", { type: "checkbox" });
  const done = el("button", { type: "button", disabled: true, onclick: () => {
    dialog.close(); window.removeEventListener("beforeunload", preventUnload); dialog.remove();
  } }, "Done");
  check.addEventListener("change", () => { done.disabled = !check.checked; });
  const copy = el("button", { type: "button", class: "plain", onclick: async () => {
    try { await navigator.clipboard.writeText(codes.join("\n")); copy.textContent = "Copied"; }
    catch { copy.textContent = "Copy failed — select the codes below"; }
  } }, "Copy codes");
  dialog.addEventListener("cancel", (event) => event.preventDefault());
  dialog.append(el("h2", {}, "Save recovery codes"), el("p", { class: "credential-warning" },
    "Previous codes no longer work. Save these securely now. They will not be shown again."),
    el("div", { class: "secret recovery-code-list" }, codes.map((code) => el("code", {}, code))), copy,
    el("label", { class: "check credential-ack" }, check, "I have saved these recovery codes securely"), done);
  document.body.append(dialog);
  window.addEventListener("beforeunload", preventUnload);
  dialog.showModal();
}

function manageRecoveryCodes() {
  return ask("Regenerate recovery codes", [
    { name: "password", label: "Current password", type: "password", required: true },
    { name: "code", label: "Fresh authenticator code", required: true, maxlength: 6, autocomplete: "one-time-code" },
  ], "Regenerate codes", (values) => api("POST", "/auth/mfa/recovery-codes", values),
  "This invalidates all existing recovery codes. Enter your password and a fresh code to continue.")
    .then((result) => showRecoveryCodes(result.recovery_codes));
}

export async function account(enrol) {
  const passwordForm = form([
      { name: "current_password", label: "Current password", type: "password", required: true },
      { name: "new_password", label: "New password", type: "password", required: true, autocomplete: "new-password" }],
    "Change password", async (v) => {
      state.csrf = (await api("POST", "/auth/change-password", v)).csrf_token;
      passwordForm.reset();
      notice("Password changed. Other sessions were signed out.");
    });
  passwordForm.classList.add("account-password-form");
  passwordForm.elements.new_password.minLength = 15;
  passwordForm.elements.current_password.placeholder = "Enter current password";
  passwordForm.elements.new_password.placeholder = "Enter new passphrase";
  passwordForm.querySelectorAll("label").forEach(passwordToggle);
  const authTitle = el("span", { class: "settings-title-line" }, "Authenticator (2FA)",
    teamBadge(state.me.mfa_enrolled ? "Enabled" : "Not enabled", state.me.mfa_enrolled ? "active" : "muted", true));
  return [el("h1", {}, "Account"), el("p", { class: "team-subtitle muted" }, "Manage your account security."),
    el("div", { class: "settings-stack" },
      settingsCard("Account profile", "Your signed-in account.", null,
        el("dl", { class: "settings-details" }, el("dt", {}, "Name"), el("dd", {}, state.me.user.name),
          el("dt", {}, "Email"), el("dd", {}, state.me.user.email))),
      settingsCard("Change password", "Use a strong passphrase of at least 15 characters.", null, passwordForm),
      settingsCard(authTitle, state.me.mfa_enrolled ? "Time-based one-time passwords are active on your account."
        : "Set up an authenticator app for an additional layer of account security.",
      state.me.mfa_enrolled ? button("Regenerate recovery codes", manageRecoveryCodes) : button("Set up authenticator", enrol, "")))];
}

export async function organizations(id) {
  if (id) return oneOrganization(id);
  const data = await api("GET", "/platform/organizations?" + new URLSearchParams(orgSearch ? { q: orgSearch, page: orgPage } : { page: orgPage }));
  const search = form([{ name: "q", label: "Search by name", value: orgSearch }], "Search", async (v) => { orgSearch = v.q || ""; orgPage = 1; reload(); });
  const add = () => after(ask("Register organization", [{ name: "name", label: "Organization name", required: true },
    { name: "contact_email", label: "Organization email", type: "email", required: true },
    { name: "admin_name", label: "Administrator name", required: true },
    { name: "admin_email", label: "Administrator email", type: "email", required: true }], "Register",
  async (v) => link(await api("POST", "/platform/organizations", v))));
  return [el("h1", {}, "Organizations"), can("organizations.create") && button("Register organization", add, ""), search,
    table(["Name", "Email", "Status", "Set up"], data.items.map((o) => [el("a", { href: "#orgs/" + o.id }, o.name),
      o.contact_email, o.status, o.setup_complete ? "Yes" : "Not yet"]), "No organizations match."),
    pager(data, (page) => { orgPage = page; reload(); })];
}

async function oneOrganization(id) {
  const o = await api("GET", "/platform/organizations/" + id);
  const base = "/platform/organizations/" + id;
  return [el("p", {}, el("a", { href: "#orgs" }, "All organizations")), el("h1", {}, o.name),
    facts([["Status", o.status], ["Contact email", o.contact_email], ["Contact phone", o.contact_phone], ["Reference", o.reference],
      ["Registered", when(o.created_at)]]),
    el("div", { class: "row" },
      can("organizations.update") && button("Edit", () => after(ask("Edit organization", [
        { name: "name", label: "Name", value: o.name, required: true },
        { name: "contact_email", label: "Email", type: "email", value: o.contact_email, required: true }], "Save", (v) => api("PATCH", base, v)))),
      can("organizations.suspend") && o.status === "active" && button("Suspend", () => after(ask("Suspend " + o.name,
        [{ name: "reason", label: "Reason", required: true }], "Suspend", (v) => api("POST", base + "/suspend", v))), "danger"),
      can("organizations.suspend") && o.status === "suspended" && button("Reactivate", () => after(confirmThen("Reactivate?", "Reactivate",
        () => api("POST", base + "/reactivate")))),
      can("organizations.create") && !o.setup_complete && button("Invite administrator", () => ask("Invite administrator", [
        { name: "name", label: "Name", required: true }, { name: "email", label: "Email", type: "email", required: true }], "Invite",
      async (v) => link(await api("POST", base + "/admin-invite", v)))))];
}

export async function requests() {
  const [live, recovery, deletion] = await Promise.all(["live", "recovery", "deletion"]
    .map((k) => api("GET", `/platform/${k}-requests`)));
  const written = { name: "written_reference", label: "Reference of the written request", required: true };
  const post = (path) => (v) => api("POST", "/platform/" + path, v);
  const asking = (label, title, fields, path, style) => button(label, () => after(ask(title, fields, label, post(path))), style);
  return [el("h1", {}, "Requests"), el("h2", {}, "Live accounts"),
    table(["Organization", "Administrator", "Asked", ""], live.map((r) => [r.organization_name, r.admin_email, when(r.created_at),
      can("organizations.create") && el("div", { class: "row" },
        button("Approve", () => after(confirmThen("Create " + r.organization_name + "?", "Approve",
          async () => link(await api("POST", `/platform/live-requests/${r.id}/approve`))))),
        asking("Reject", "Reject request", [{ name: "reason", label: "Reason", required: true }], `live-requests/${r.id}/reject`, "danger"))]), "None waiting."),
    el("h2", {}, "Account recovery"),
    table(["Organization", "Account", "Asked", ""], recovery.map((r) => [r.organization, r.email, when(r.created_at),
      can("organizations.update") && asking("Approve", "Approve recovery", [written], `recovery-requests/${r.id}/approve`)]), "None waiting."),
    el("h2", {}, "Deletion"),
    table(["Organization", "State", "Asked", ""], deletion.map((r) => [r.organization, r.state, when(r.created_at),
      can("organizations.confirm_deletion") && r.state === "requested" && el("div", { class: "row" },
        asking("Confirm", "Confirm deletion", [written, { name: "message", label: "Message to the organization", type: "textarea", required: true }],
          `deletion-requests/${r.id}/confirm`, "danger"),
        asking("Reject", "Reject deletion", [{ name: "reason", label: "Reason", required: true }], `deletion-requests/${r.id}/reject`))]), "None waiting.")];
}
