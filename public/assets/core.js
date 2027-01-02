// Shared helpers. Text from the server only ever reaches the page as text nodes: no innerHTML anywhere.
export const state = { csrf: null, me: null, onSignedOut: () => {}, lastRequest: Date.now() };

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false)
    .map((c) => (c instanceof Node ? c : String(c))));
  return node;
}

export class ApiError extends Error {
  constructor(status, body) {
    super(body.message || "Something went wrong. Try again.");
    this.status = status;
    this.code = body.error?.code;
    this.fields = body.error?.details;
  }
}

async function send(method, path, body, headers) {
  const init = { method, headers: { ...headers }, credentials: "same-origin" };
  if (state.csrf && method !== "GET") init.headers["X-CSRF-Token"] = state.csrf;
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  if (path !== "/auth/session-time") state.lastRequest = Date.now();  // it does not renew the session
  return fetch("/api/v1" + path, init);
}

// Returns the response's data. Asks for the password and repeats once when the server wants it fresh.
export async function api(method, path, body, { headers, raw, retried } = {}) {
  const response = await send(method, path, body, headers);
  if (response.ok && raw) return response;
  const result = await response.json().catch(() => ({}));
  if (response.ok) return result.data;
  const error = new ApiError(response.status, result);
  if (error.code === "PASSWORD_CONFIRMATION_REQUIRED" && !retried) {
    await ask("Confirm your password", [{ name: "password", label: "Password", type: "password", required: true }],
      "Confirm", (v) => api("POST", "/auth/confirm-password", v));
    return api(method, path, body, { headers, raw, retried: true });
  }
  if (response.status === 401 && error.code === "UNAUTHENTICATED") state.onSignedOut();
  error.data = result.data;
  throw error;
}

export function input(f) {
  let control;
  if (f.options) {
    control = el("select", { name: f.name }, f.options.map(([v, t]) => el("option", { value: v }, t)));
  } else {
    control = el(f.type === "textarea" ? "textarea" : "input", { name: f.name, required: f.required });
    if (f.type && f.type !== "textarea") control.type = f.type;
    if (f.maxlength) control.maxLength = f.maxlength;
    if (f.min !== undefined) control.min = f.min;
    if (f.max !== undefined) control.max = f.max;
    control.autocomplete = f.autocomplete || (f.type === "password" ? "current-password" : "off");
  }
  if (f.value !== undefined && f.value !== null) control.value = f.value;
  return el("label", {}, f.label, control);
}

// A form that never navigates: the script sends it, and errors appear under it.
export function form(fields, submitLabel, action, extra = []) {
  const message = el("p", { class: "error", role: "alert" });
  const button = el("button", { type: "submit" }, submitLabel);
  const node = el("form", {
    onsubmit: async (event) => {
      event.preventDefault();
      if (button.disabled) return;
      button.disabled = true;
      message.textContent = "";
      const values = Object.fromEntries(new FormData(node));
      for (const f of fields) {
        if (values[f.name] === "" && !f.required) delete values[f.name];
        else if (f.type === "number") values[f.name] = Number(values[f.name]);
      }
      try {
        await action(values);
      } catch (error) {
        const detail = Array.isArray(error.fields) ? " " + error.fields.map((e) => e.message || e.msg).join(" ") : "";
        message.textContent = error.message + detail;
        if (error.code === "STK_PUSH_FAILED") {
          showToast({ variant: "error", title: "M-Pesa request failed", description: error.message });
        }
      }
      button.disabled = false;
    },
  }, fields.map(input), el("div", { class: "row" }, button, extra), message);
  return node;
}

export function ask(title, fields, submitLabel, action, description = "") {
  // A second dialog (password) may open over the first, so each call makes its own.
  return new Promise((resolve, reject) => {
    let done = false;
    const box = el("dialog", { onclose: () => { box.remove(); if (!done) reject(new Error("Cancelled.")); } });
    box.append(el("h2", {}, title), ...(description ? [el("p", { class: "muted" }, description)] : []), form(fields, submitLabel, async (v) => {
      const result = await action(v);
      done = true;
      box.close();
      resolve(result);
    }, [el("button", { type: "button", class: "plain", onclick: () => box.close() }, "Cancel")]));
    document.body.append(box);
    box.showModal();
  });
}

export function button(label, action, style = "plain") {
  const node = el("button", { type: "button", class: style, onclick: async () => {
    node.disabled = true;
    try { await action(); } catch (error) {
      if (error.message !== "Cancelled.") showToast({ variant: "error", title: "Action failed", description: error.message });
    }
    node.disabled = false;
  } }, label);
  return node;
}

export function notice(text) {
  const box = el("dialog", { onclose: () => box.remove() }, el("p", {}, text),
    el("button", { type: "button", onclick: () => box.close() }, "Close"));
  document.body.append(box);
  box.showModal();
}

export function showToast({ title, description = "", variant = "gold", duration = 4000 }) {
  const tone = ["success", "gold", "error"].includes(variant) ? variant : "gold";
  const dialogs = document.querySelectorAll("dialog[open]");
  const host = dialogs.length ? dialogs[dialogs.length - 1] : document.body;
  let container = host.querySelector(".toast-container");
  if (!container) {
    container = el("div", { class: "toast-container" });
    host.append(container);
  }
  const toast = el("div", { class: "toast toast-" + tone, role: tone === "error" ? "alert" : "status" });
  let timer;
  const dismiss = () => {
    clearTimeout(timer);
    toast.remove();
    if (!container.childElementCount) container.remove();
  };
  toast.append(el("span", { class: "toast-badge", "aria-hidden": "true" }, { success: "✓", gold: "◆", error: "!" }[tone]),
    el("div", { class: "toast-content" }, el("strong", {}, title), description && el("p", {}, description)),
    el("button", { type: "button", class: "toast-close", "aria-label": "Dismiss notification", onclick: dismiss }, "×"));
  container.append(toast);
  if (duration > 0) timer = setTimeout(dismiss, duration);
}

export const confirmThen = (question, label, action) => ask(question, [], label, action);

export function table(headings, rows, empty) {
  if (!rows.length) return el("p", { class: "muted" }, empty);
  const numeric = (heading) => /^(amount|total|takings)$/i.test(heading);
  return el("div", { class: "scroll" }, el("table", {},
    el("thead", {}, el("tr", {}, headings.map((h) => el("th", { class: numeric(h) ? "num" : "" }, h)))),
    el("tbody", {}, rows.map((cells) => el("tr", {}, cells.map((c, i) =>
      el("td", { class: numeric(headings[i]) ? "num" : "" }, c)))))));
}

export function paymentStatus(status) {
  const labels = {
    SUCCESS: ["Paid", "✓", "success"], PENDING: ["Pending", "…", "warning"],
    FAILED: ["Failed", "✕", "danger"], CANCELLED: ["Cancelled", "⊘", "muted"],
    TIMEOUT: ["Timed out", "◷", "muted"],
  };
  const [label, symbol, tone] = labels[status] || ["Unknown: do not resend", "…", "warning"];
  return el("span", { class: "status status-" + tone }, symbol + " " + label);
}

export const facts = (pairs) => el("dl", {}, pairs.filter(([, v]) => v !== null && v !== undefined && v !== "")
  .flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]));

export function pager(data, go) {
  const pages = Math.max(1, Math.ceil(data.total / data.per_page));
  return el("div", { class: "row" },
    el("button", { type: "button", class: "plain", disabled: data.page <= 1, onclick: () => go(data.page - 1) }, "Previous"),
    el("span", { class: "muted" }, `Page ${data.page} of ${pages}, ${data.total} in total`),
    el("button", { type: "button", class: "plain", disabled: data.page >= pages, onclick: () => go(data.page + 1) }, "Next"));
}

export const when = (value) => value ? new Date(/Z|\+/.test(value) ? value : value + "Z")
  .toLocaleString("en-KE", { timeZone: "Africa/Nairobi", dateStyle: "medium", timeStyle: "short" }) : "";
export const money = (n) => "KSh " + Number(n).toLocaleString("en-KE");
export const can = (permission) => state.me.permissions.includes(permission);

export function secretBox(label, value) {
  return el("div", { class: "secret" }, el("p", {}, `${label}. It is shown only now.`), el("code", {}, value),
    el("div", { class: "row" }, button("Copy", () => navigator.clipboard.writeText(value))));
}
